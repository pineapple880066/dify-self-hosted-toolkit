from __future__ import annotations

import hashlib
import logging
import os
import re
import stat
import unicodedata
import zipfile
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from typing import Protocol

import yaml

from app.config import Settings
from app.errors import AppError, SkillPackageError

LOGGER = logging.getLogger("skill_directory.repository")
SKILL_NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
TOOL_NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
RESOURCE_NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
TEXT_EXTENSIONS = frozenset({".md", ".txt", ".json", ".yaml", ".yml", ".csv", ".tsv", ".xml"})
AUTOMATION_EXTENSIONS = frozenset(
    {
        ".py",
        ".sh",
        ".bash",
        ".zsh",
        ".js",
        ".mjs",
        ".cjs",
        ".ts",
        ".ps1",
        ".bat",
        ".cmd",
        ".exe",
        ".jar",
        ".bin",
    }
)
SKILL_TYPE_ALIASES = {
    "knowledge": "knowledge",
    "reference": "knowledge",
    "documentation": "knowledge",
    "docs": "knowledge",
    "workflow": "workflow",
    "procedure": "workflow",
    "process": "workflow",
    "hybrid": "hybrid",
    "mixed": "hybrid",
}
RISK_LEVELS = frozenset({"low", "medium", "high"})
ADAPTER_CONFIG_NAME = "_skill_adapters.yaml"
IGNORED_ARCHIVE_PREFIXES = ("__MACOSX/",)
SEARCH_WORD_PATTERN = re.compile(r"[a-z0-9][a-z0-9._/+:-]*|[\u3400-\u9fff]+")
QUERY_STOP_PHRASES = (
    "请帮我",
    "麻烦帮我",
    "我想知道",
    "请问",
    "告诉我",
    "怎么样",
    "怎样",
    "怎么",
    "如何",
    "什么",
    "哪些",
    "是否",
    "可以",
    "一下",
    "关于",
    "相关",
)
ENGLISH_QUERY_STOP_WORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "can",
        "for",
        "how",
        "i",
        "in",
        "is",
        "me",
        "of",
        "on",
        "please",
        "tell",
        "the",
        "to",
        "what",
        "which",
    }
)


def _normalized_search_text(value: str) -> str:
    return unicodedata.normalize("NFKC", value).casefold()


def _search_tokens(value: str, *, query: bool) -> set[str]:
    normalized = _normalized_search_text(value)
    if query:
        for phrase in QUERY_STOP_PHRASES:
            normalized = normalized.replace(phrase, " ")

    tokens: set[str] = set()
    for part in SEARCH_WORD_PATTERN.findall(normalized):
        if re.fullmatch(r"[a-z0-9][a-z0-9._/+:-]*", part):
            if len(part) >= 2 and (not query or part not in ENGLISH_QUERY_STOP_WORDS):
                tokens.add(part)
            continue
        if len(part) == 1:
            continue
        for size in range(2, min(4, len(part)) + 1):
            tokens.update(part[index : index + size] for index in range(len(part) - size + 1))
    return tokens


def _relevance_score(query_text: str, query_tokens: set[str], candidate: str) -> int:
    if not candidate.strip():
        return 0
    normalized_candidate = _normalized_search_text(candidate)
    candidate_tokens = _search_tokens(candidate, query=False)
    shared = query_tokens & candidate_tokens
    score = sum(min(len(token), 8) ** 2 for token in shared)

    compact_query = re.sub(r"[\W_]+", "", query_text, flags=re.UNICODE)
    compact_candidate = re.sub(r"[\W_]+", "", normalized_candidate, flags=re.UNICODE)
    if len(compact_query) >= 2 and compact_query in compact_candidate:
        score += 200 + min(len(compact_query), 50) * 4
    return score


@dataclass(frozen=True)
class FileRecord:
    path: str
    size_bytes: int
    backend_key: str

    @property
    def readable(self) -> bool:
        return PurePosixPath(self.path).suffix.lower() in TEXT_EXTENSIONS


class Backend(Protocol):
    def read_bytes(self, record: FileRecord) -> bytes: ...


@dataclass(frozen=True)
class SkillPackage:
    name: str
    description: str
    version: str | None
    skill_type: str
    type_source: str
    required_tools: tuple[str, ...]
    permission_resource: str | None
    risk_level: str
    entrypoint: str
    has_automation_assets: bool
    configuration_warnings: tuple[str, ...]
    source_name: str
    source_type: str
    files: dict[str, FileRecord]
    backend: Backend


def _safe_relative_path(value: str, *, allow_empty: bool = False) -> str:
    if "\x00" in value:
        raise AppError(400, "invalid_path", "Path contains a null byte")
    normalized = value.replace("\\", "/").strip()
    if not normalized and allow_empty:
        return ""
    if not normalized:
        raise AppError(400, "invalid_path", "Path is required")
    if normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized):
        raise AppError(400, "invalid_path", "Absolute paths are not allowed")
    parts = [part for part in normalized.split("/") if part not in {"", "."}]
    if not parts or any(part == ".." for part in parts):
        raise AppError(400, "invalid_path", "Parent path traversal is not allowed")
    return "/".join(parts)


def _safe_archive_path(value: str) -> str:
    try:
        return _safe_relative_path(value)
    except AppError as exc:
        raise SkillPackageError(exc.message) from exc


def _frontmatter(markdown: str) -> dict[str, object]:
    normalized = markdown.replace("\r\n", "\n")
    if not normalized.startswith("---\n"):
        return {}
    end = normalized.find("\n---\n", 4)
    if end < 0:
        raise SkillPackageError("SKILL.md has an unterminated YAML frontmatter block")
    try:
        parsed = yaml.safe_load(normalized[4:end]) or {}
    except yaml.YAMLError as exc:
        raise SkillPackageError(f"SKILL.md frontmatter is invalid YAML: {exc}") from exc
    if not isinstance(parsed, dict):
        raise SkillPackageError("SKILL.md frontmatter must be a mapping")
    return parsed


def _decode_text(data: bytes, path: str) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise AppError(
            415, "unsupported_text_encoding", f"File is not valid UTF-8 text: {path}"
        ) from exc


def _normalize_skill_type(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise SkillPackageError("skill_type must be a non-empty string")
    normalized = SKILL_TYPE_ALIASES.get(value.strip().casefold())
    if normalized is None:
        allowed = ", ".join(sorted({"knowledge", "workflow", "hybrid"}))
        raise SkillPackageError(f"Unsupported skill_type; expected one of: {allowed}")
    return normalized


def _normalize_required_tools(value: object) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        candidates = [value]
    elif isinstance(value, list):
        candidates = value
    else:
        raise SkillPackageError("required_tools must be a string or a list of strings")
    if len(candidates) > 32:
        raise SkillPackageError("required_tools cannot contain more than 32 items")
    tools: list[str] = []
    for candidate in candidates:
        if not isinstance(candidate, str):
            raise SkillPackageError("required_tools must contain only strings")
        tool = candidate.strip()
        if not TOOL_NAME_PATTERN.fullmatch(tool):
            raise SkillPackageError(f"Invalid required tool name: {tool}")
        if tool not in tools:
            tools.append(tool)
    return tuple(tools)


def _normalize_permission_resource(value: object) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise SkillPackageError("permission_resource must be a string")
    resource = value.strip()
    if not RESOURCE_NAME_PATTERN.fullmatch(resource):
        raise SkillPackageError(f"Invalid permission_resource: {resource}")
    return resource


def _normalize_risk_level(value: object, skill_type: str) -> str:
    if value is None or value == "":
        return "low" if skill_type == "knowledge" else "medium"
    if not isinstance(value, str) or value.strip().casefold() not in RISK_LEVELS:
        raise SkillPackageError("risk_level must be low, medium, or high")
    return value.strip().casefold()


def _has_automation_assets(files: dict[str, FileRecord]) -> bool:
    return any(
        record.path.startswith("scripts/")
        or PurePosixPath(record.path).suffix.casefold() in AUTOMATION_EXTENSIONS
        for record in files.values()
    )


def _configuration_warnings(
    *,
    skill_type: str,
    type_source: str,
    required_tools: tuple[str, ...],
    permission_resource: str | None,
    has_automation_assets: bool,
) -> tuple[str, ...]:
    warnings: list[str] = []
    if type_source == "inferred_automation_assets":
        warnings.append(
            "Skill type was inferred as hybrid from automation assets; "
            "declare skill_type explicitly"
        )
    if skill_type in {"workflow", "hybrid"} and not required_tools:
        warnings.append(
            "No required_tools are declared; the Agent must not invent or simulate business actions"
        )
    if skill_type in {"workflow", "hybrid"} and not permission_resource:
        warnings.append(
            "No permission_resource is declared; enforce an external permission gate before actions"
        )
    if has_automation_assets:
        warnings.append("Automation assets are present but execution is blocked by this service")
    return tuple(warnings)


class ZipBackend:
    def __init__(self, archive_path: Path) -> None:
        self.archive_path = archive_path

    def read_bytes(self, record: FileRecord) -> bytes:
        with zipfile.ZipFile(self.archive_path) as archive:
            return archive.read(record.backend_key)


class DirectoryBackend:
    def __init__(self, directory: Path) -> None:
        self.directory = directory

    def read_bytes(self, record: FileRecord) -> bytes:
        candidate = (self.directory / record.backend_key).resolve(strict=True)
        try:
            candidate.relative_to(self.directory.resolve(strict=True))
        except ValueError as exc:
            raise AppError(
                400, "invalid_path", "Resolved path escapes the Skill directory"
            ) from exc
        if candidate.is_symlink() or not candidate.is_file():
            raise AppError(400, "invalid_path", "Only regular files may be read")
        return candidate.read_bytes()


class SkillRepository:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def _metadata(
        self, backend: Backend, files: dict[str, FileRecord], fallback: str
    ) -> dict[str, object]:
        record = files.get("SKILL.md")
        if record is None:
            raise SkillPackageError("Package root must contain SKILL.md")
        if record.size_bytes > min(self.settings.max_entry_bytes, 1024 * 1024):
            raise SkillPackageError("SKILL.md exceeds the allowed size")
        text = _decode_text(backend.read_bytes(record), "SKILL.md")
        metadata = _frontmatter(text)
        name = str(metadata.get("name") or fallback).strip()
        if not SKILL_NAME_PATTERN.fullmatch(name):
            raise SkillPackageError(f"Invalid Skill name: {name}")
        description = str(metadata.get("description") or "").strip()
        if not description:
            first_heading = re.search(r"^#\s+(.+)$", text, flags=re.MULTILINE)
            description = first_heading.group(1).strip() if first_heading else name
        version_value = metadata.get("version")
        version = str(version_value).strip() if version_value is not None else None

        declared_skill_type = metadata.get("skill_type")
        legacy_type = metadata.get("type")
        if (
            declared_skill_type is not None
            and legacy_type is not None
            and _normalize_skill_type(declared_skill_type)
            != _normalize_skill_type(legacy_type)
        ):
            raise SkillPackageError("skill_type and type declarations conflict")
        declared_skill_type = (
            declared_skill_type if declared_skill_type is not None else legacy_type
        )
        has_automation_assets = _has_automation_assets(files)
        if declared_skill_type is None:
            skill_type = "hybrid" if has_automation_assets else "knowledge"
            type_source = (
                "inferred_automation_assets"
                if has_automation_assets
                else "inferred_document_only"
            )
        else:
            skill_type = _normalize_skill_type(declared_skill_type)
            type_source = "frontmatter"

        required_tools = _normalize_required_tools(metadata.get("required_tools"))
        if skill_type == "knowledge" and required_tools:
            raise SkillPackageError(
                "knowledge Skill cannot declare required_tools; use hybrid for mixed behavior"
            )
        permission_resource = _normalize_permission_resource(
            metadata.get("permission_resource")
        )
        risk_level = _normalize_risk_level(metadata.get("risk_level"), skill_type)
        entrypoint_value = metadata.get("entrypoint") or "SKILL.md"
        if not isinstance(entrypoint_value, str):
            raise SkillPackageError("entrypoint must be a string")
        try:
            entrypoint = _safe_relative_path(entrypoint_value)
        except AppError as exc:
            raise SkillPackageError(f"Invalid entrypoint: {exc.message}") from exc
        entrypoint_record = files.get(entrypoint)
        if entrypoint_record is None:
            raise SkillPackageError(f"Entrypoint does not exist: {entrypoint}")
        if not entrypoint_record.readable:
            raise SkillPackageError(f"Entrypoint must be readable UTF-8 text: {entrypoint}")

        return {
            "name": name,
            "description": description[:2000],
            "version": version,
            "skill_type": skill_type,
            "type_source": type_source,
            "required_tools": required_tools,
            "permission_resource": permission_resource,
            "risk_level": risk_level,
            "entrypoint": entrypoint,
            "has_automation_assets": has_automation_assets,
            "configuration_warnings": _configuration_warnings(
                skill_type=skill_type,
                type_source=type_source,
                required_tools=required_tools,
                permission_resource=permission_resource,
                has_automation_assets=has_automation_assets,
            ),
        }

    def _load_zip(self, archive_path: Path) -> SkillPackage:
        files_by_raw_path: dict[str, zipfile.ZipInfo] = {}
        total_bytes = 0
        with zipfile.ZipFile(archive_path) as archive:
            infos = archive.infolist()
            if len(infos) > self.settings.max_package_entries:
                raise SkillPackageError("Archive contains too many entries")
            for info in infos:
                raw = info.filename.replace("\\", "/")
                if info.is_dir() or raw.startswith(IGNORED_ARCHIVE_PREFIXES):
                    continue
                safe = _safe_archive_path(raw)
                mode = (info.external_attr >> 16) & 0xFFFF
                if mode and stat.S_ISLNK(mode):
                    raise SkillPackageError(f"Archive contains a symbolic link: {safe}")
                if info.file_size > self.settings.max_entry_bytes:
                    raise SkillPackageError(f"Archive entry exceeds size limit: {safe}")
                if info.file_size and info.compress_size == 0:
                    raise SkillPackageError(f"Archive entry has an invalid compressed size: {safe}")
                if (
                    info.compress_size
                    and info.file_size / info.compress_size > self.settings.max_compression_ratio
                ):
                    raise SkillPackageError(
                        f"Archive entry exceeds compression ratio limit: {safe}"
                    )
                if safe in files_by_raw_path:
                    raise SkillPackageError(f"Archive contains a duplicate path: {safe}")
                files_by_raw_path[safe] = info
                total_bytes += info.file_size
            if total_bytes > self.settings.max_package_uncompressed_bytes:
                raise SkillPackageError("Archive uncompressed size exceeds the package limit")

        skill_candidates = [
            name for name in files_by_raw_path if name == "SKILL.md" or name.endswith("/SKILL.md")
        ]
        if "SKILL.md" in files_by_raw_path:
            prefix = ""
        elif len(skill_candidates) == 1:
            prefix = skill_candidates[0][: -len("SKILL.md")]
            outside = [name for name in files_by_raw_path if not name.startswith(prefix)]
            if outside:
                raise SkillPackageError("Archive has files outside its single Skill root directory")
        else:
            raise SkillPackageError("Archive must contain exactly one root SKILL.md")

        files: dict[str, FileRecord] = {}
        for safe, info in files_by_raw_path.items():
            relative = safe[len(prefix) :] if prefix else safe
            if not relative:
                continue
            if relative in files:
                raise SkillPackageError(
                    f"Archive path collides after root normalization: {relative}"
                )
            files[relative] = FileRecord(relative, info.file_size, info.filename)

        backend = ZipBackend(archive_path)
        metadata = self._metadata(backend, files, archive_path.stem)
        return SkillPackage(
            **metadata,
            source_name=archive_path.name,
            source_type="zip",
            files=files,
            backend=backend,
        )

    def _load_directory(self, directory: Path) -> SkillPackage:
        root = directory.resolve(strict=True)
        files: dict[str, FileRecord] = {}
        total_bytes = 0
        entry_count = 0
        for current, directories, names in os.walk(root, followlinks=False):
            current_path = Path(current)
            for name in list(directories):
                if (current_path / name).is_symlink():
                    raise SkillPackageError(f"Skill directory contains a symbolic link: {name}")
            for name in names:
                candidate = current_path / name
                if candidate.is_symlink() or not candidate.is_file():
                    raise SkillPackageError(
                        f"Skill directory contains a non-regular file: {candidate.name}"
                    )
                relative = candidate.relative_to(root).as_posix()
                size = candidate.stat().st_size
                entry_count += 1
                total_bytes += size
                if entry_count > self.settings.max_package_entries:
                    raise SkillPackageError("Skill directory contains too many files")
                if size > self.settings.max_entry_bytes:
                    raise SkillPackageError(f"Skill file exceeds size limit: {relative}")
                if total_bytes > self.settings.max_package_uncompressed_bytes:
                    raise SkillPackageError("Skill directory size exceeds the package limit")
                files[relative] = FileRecord(relative, size, relative)

        backend = DirectoryBackend(root)
        metadata = self._metadata(backend, files, directory.name)
        return SkillPackage(
            **metadata,
            source_name=directory.name,
            source_type="directory",
            files=files,
            backend=backend,
        )

    def _adapter_overrides(self) -> dict[str, dict[str, object]]:
        config_path = self.settings.skills_root / ADAPTER_CONFIG_NAME
        if not config_path.exists():
            return {}
        if config_path.is_symlink() or not config_path.is_file():
            raise SkillPackageError(f"{ADAPTER_CONFIG_NAME} must be a regular file")
        if config_path.stat().st_size > 1024 * 1024:
            raise SkillPackageError(f"{ADAPTER_CONFIG_NAME} exceeds 1 MiB")
        try:
            payload = yaml.safe_load(config_path.read_text(encoding="utf-8-sig")) or {}
        except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
            raise SkillPackageError(f"Invalid {ADAPTER_CONFIG_NAME}: {exc}") from exc
        if not isinstance(payload, dict):
            raise SkillPackageError(f"{ADAPTER_CONFIG_NAME} must be a mapping")
        if payload.get("version", 1) != 1:
            raise SkillPackageError(f"{ADAPTER_CONFIG_NAME} version must be 1")
        overrides = payload.get("skills", {})
        if not isinstance(overrides, dict):
            raise SkillPackageError(f"{ADAPTER_CONFIG_NAME} skills must be a mapping")
        normalized: dict[str, dict[str, object]] = {}
        allowed_fields = {
            "skill_type",
            "required_tools",
            "permission_resource",
            "risk_level",
            "entrypoint",
        }
        for name, override in overrides.items():
            if not isinstance(name, str) or not SKILL_NAME_PATTERN.fullmatch(name):
                raise SkillPackageError(f"Invalid adapter override Skill name: {name}")
            if not isinstance(override, dict):
                raise SkillPackageError(f"Adapter override for {name} must be a mapping")
            unknown = sorted(set(override) - allowed_fields)
            if unknown:
                raise SkillPackageError(
                    f"Adapter override for {name} contains unknown fields: {', '.join(unknown)}"
                )
            normalized[name] = override
        return normalized

    def _apply_adapter_override(
        self, package: SkillPackage, override: dict[str, object]
    ) -> SkillPackage:
        skill_type = (
            _normalize_skill_type(override["skill_type"])
            if "skill_type" in override
            else package.skill_type
        )
        required_tools = (
            _normalize_required_tools(override["required_tools"])
            if "required_tools" in override
            else package.required_tools
        )
        if skill_type == "knowledge" and required_tools:
            raise SkillPackageError(
                "knowledge Skill cannot declare required_tools; use hybrid for mixed behavior"
            )
        permission_resource = (
            _normalize_permission_resource(override["permission_resource"])
            if "permission_resource" in override
            else package.permission_resource
        )
        risk_level = (
            _normalize_risk_level(override["risk_level"], skill_type)
            if "risk_level" in override
            else (
                _normalize_risk_level(None, skill_type)
                if "skill_type" in override
                else package.risk_level
            )
        )
        entrypoint_value = override.get("entrypoint", package.entrypoint)
        if not isinstance(entrypoint_value, str):
            raise SkillPackageError("entrypoint must be a string")
        try:
            entrypoint = _safe_relative_path(entrypoint_value)
        except AppError as exc:
            raise SkillPackageError(f"Invalid entrypoint: {exc.message}") from exc
        entrypoint_record = package.files.get(entrypoint)
        if entrypoint_record is None:
            raise SkillPackageError(f"Entrypoint does not exist: {entrypoint}")
        if not entrypoint_record.readable:
            raise SkillPackageError(f"Entrypoint must be readable UTF-8 text: {entrypoint}")
        type_source = "adapter_override" if "skill_type" in override else package.type_source
        return replace(
            package,
            skill_type=skill_type,
            type_source=type_source,
            required_tools=required_tools,
            permission_resource=permission_resource,
            risk_level=risk_level,
            entrypoint=entrypoint,
            configuration_warnings=_configuration_warnings(
                skill_type=skill_type,
                type_source=type_source,
                required_tools=required_tools,
                permission_resource=permission_resource,
                has_automation_assets=package.has_automation_assets,
            ),
        )

    def scan(self) -> tuple[dict[str, SkillPackage], list[dict[str, str]]]:
        packages: dict[str, SkillPackage] = {}
        errors: list[dict[str, str]] = []
        for candidate in sorted(
            self.settings.skills_root.iterdir(), key=lambda item: item.name.casefold()
        ):
            try:
                if candidate.is_file() and candidate.suffix.lower() == ".zip":
                    package = self._load_zip(candidate)
                elif candidate.is_dir() and (candidate / "SKILL.md").is_file():
                    package = self._load_directory(candidate)
                else:
                    continue
                if package.name in packages:
                    raise SkillPackageError(f"Duplicate Skill name: {package.name}")
                packages[package.name] = package
            except (OSError, zipfile.BadZipFile, SkillPackageError, AppError) as exc:
                LOGGER.warning("Skipping invalid Skill package %s: %s", candidate.name, exc)
                errors.append({"source": candidate.name, "error": str(exc)[:500]})

        try:
            overrides = self._adapter_overrides()
        except SkillPackageError as exc:
            errors.append({"source": ADAPTER_CONFIG_NAME, "error": str(exc)[:500]})
            return packages, errors
        for name, override in overrides.items():
            package = packages.get(name)
            if package is None:
                errors.append(
                    {
                        "source": ADAPTER_CONFIG_NAME,
                        "error": f"Adapter override references unknown Skill: {name}",
                    }
                )
                continue
            try:
                packages[name] = self._apply_adapter_override(package, override)
            except SkillPackageError as exc:
                errors.append(
                    {
                        "source": ADAPTER_CONFIG_NAME,
                        "error": f"Invalid adapter override for {name}: {exc}",
                    }
                )
        return packages, errors

    def _package(self, skill: str) -> SkillPackage:
        packages, _ = self.scan()
        try:
            return packages[skill]
        except KeyError as exc:
            raise AppError(404, "skill_not_found", f"Unknown Skill: {skill}") from exc

    def health(self) -> dict[str, object]:
        packages, errors = self.scan()
        return {
            "ok": not errors,
            "skills_root": self.settings.skills_root.name,
            "skill_count": len(packages),
            "invalid_package_count": len(errors),
            "invalid_packages": errors,
        }

    def _skill_summary(self, package: SkillPackage) -> dict[str, object]:
        return {
            "name": package.name,
            "description": package.description,
            "version": package.version,
            "skill_type": package.skill_type,
            "type_source": package.type_source,
            "adapter_mode": {
                "knowledge": "knowledge_lookup",
                "workflow": "controlled_workflow",
                "hybrid": "hybrid",
            }[package.skill_type],
            "instructions_path": "SKILL.md",
            "entrypoint": package.entrypoint,
            "required_tools": list(package.required_tools),
            "permission_resource": package.permission_resource,
            "risk_level": package.risk_level,
            "has_automation_assets": package.has_automation_assets,
            "configuration_warnings": list(package.configuration_warnings),
            "source_type": package.source_type,
            "source_name": package.source_name,
            "file_count": len(package.files),
            "readable_file_count": sum(record.readable for record in package.files.values()),
        }

    def _adapter_policy(self, package: SkillPackage) -> dict[str, object]:
        permission_required = package.permission_resource is not None
        base = {
            "mode": {
                "knowledge": "knowledge_lookup",
                "workflow": "controlled_workflow",
                "hybrid": "hybrid",
            }[package.skill_type],
            "local_code_execution": "blocked",
            "required_tools": list(package.required_tools),
            "permission_check": {
                "required": permission_required,
                "resource": package.permission_resource,
                "when": "before_reading" if package.skill_type == "knowledge" else "before_actions",
            },
            "configuration_warnings": list(package.configuration_warnings),
        }
        if package.skill_type == "knowledge":
            return {
                **base,
                "answer_policy": "content_only",
                "tool_policy": "no_business_actions",
                "required_sequence": [
                    "Use the SKILL.md instructions returned by skill_open",
                    "Locate relevant references with skill_list_files or skill_search",
                    "Read every source needed for the answer with skill_read_file",
                    "Answer only from the content actually read",
                ],
                "stop_conditions": [
                    "Permission is denied when permission_check.required is true",
                    "No relevant source content can be found",
                ],
            }
        if package.skill_type == "workflow":
            return {
                **base,
                "answer_policy": "execute_then_report",
                "tool_policy": "declared_mounted_tools_only",
                "required_sequence": [
                    "Use the SKILL.md instructions returned by skill_open",
                    "Read the declared entrypoint when it differs from SKILL.md",
                    "Pass the permission gate before any business action",
                    "Verify every required_tools item is mounted in the Dify Agent",
                    "Follow the workflow in order and use only mounted business tools",
                    "Report success only from observed tool results",
                ],
                "stop_conditions": [
                    "Permission is denied",
                    "A required tool is unavailable",
                    "Required input or confirmation is missing",
                    "A business tool reports failure",
                ],
            }
        return {
            **base,
            "answer_policy": "informational_or_execute",
            "tool_policy": "read_for_information_or_declared_mounted_tools_for_actions",
            "required_sequence": [
                "Use the SKILL.md instructions returned by skill_open",
                "Classify the request as informational or action-taking",
                "For informational requests, follow the knowledge_lookup sequence",
                "For action requests, pass permission and required-tool checks",
                "Use only mounted business tools and report observed results",
            ],
            "stop_conditions": [
                "Permission is denied for an action request",
                "A required tool is unavailable for an action request",
                "Required input or confirmation is missing",
                "No relevant source content can be found",
            ],
        }

    def catalog(self) -> dict[str, object]:
        packages, errors = self.scan()
        skills = [
            self._skill_summary(package)
            for package in sorted(packages.values(), key=lambda item: item.name.casefold())
        ]
        return {"count": len(skills), "skills": skills, "invalid_package_count": len(errors)}

    def open_skill(self, skill: str, max_lines: int) -> dict[str, object]:
        package = self._package(skill)
        instructions = self._read_package_file(package, "SKILL.md", 1, max_lines)
        return {
            "skill": self._skill_summary(package),
            "adapter": self._adapter_policy(package),
            "instructions": instructions,
        }

    def list_files(self, skill: str, prefix: str) -> dict[str, object]:
        package = self._package(skill)
        safe_prefix = _safe_relative_path(prefix, allow_empty=True)
        prefix_with_slash = f"{safe_prefix.rstrip('/')}/" if safe_prefix else ""
        matching = [
            record
            for name, record in sorted(package.files.items())
            if not safe_prefix or name == safe_prefix or name.startswith(prefix_with_slash)
        ]
        limited = matching[: self.settings.max_list_files]
        return {
            "skill": skill,
            "prefix": safe_prefix,
            "count": len(limited),
            "total_matching": len(matching),
            "truncated": len(limited) < len(matching),
            "files": [
                {"path": record.path, "size_bytes": record.size_bytes, "readable": record.readable}
                for record in limited
            ],
        }

    def read_file(
        self, skill: str, file_path: str, start_line: int, max_lines: int
    ) -> dict[str, object]:
        package = self._package(skill)
        return self._read_package_file(package, file_path, start_line, max_lines)

    def _read_package_file(
        self, package: SkillPackage, file_path: str, start_line: int, max_lines: int
    ) -> dict[str, object]:
        safe_path = _safe_relative_path(file_path)
        record = package.files.get(safe_path)
        if record is None:
            raise AppError(404, "file_not_found", f"Skill file not found: {safe_path}")
        if not record.readable:
            raise AppError(
                415, "binary_file_not_readable", "This tool only returns UTF-8 text files"
            )
        if max_lines > self.settings.max_read_lines:
            raise AppError(
                400, "max_lines_exceeded", f"max_lines cannot exceed {self.settings.max_read_lines}"
            )

        data = package.backend.read_bytes(record)
        text = _decode_text(data, safe_path)
        lines = text.splitlines()
        total_lines = len(lines)
        if start_line > max(total_lines, 1):
            raise AppError(
                416, "line_range_not_satisfiable", f"start_line exceeds total lines: {total_lines}"
            )

        selected: list[str] = []
        char_count = 0
        for line in lines[start_line - 1 : start_line - 1 + max_lines]:
            added = len(line) + (1 if selected else 0)
            if selected and char_count + added > self.settings.max_response_chars:
                break
            if not selected and len(line) > self.settings.max_response_chars:
                selected.append(line[: self.settings.max_response_chars])
                char_count = self.settings.max_response_chars
                break
            selected.append(line)
            char_count += added

        end_line = start_line + len(selected) - 1 if selected else start_line - 1
        has_more = end_line < total_lines
        return {
            "skill": package.name,
            "path": safe_path,
            "content": "\n".join(selected),
            "start_line": start_line,
            "end_line": end_line,
            "total_lines": total_lines,
            "has_more": has_more,
            "next_start_line": end_line + 1 if has_more else None,
            "sha256": hashlib.sha256(data).hexdigest(),
        }

    def search(self, query: str, skill: str | None, limit: int) -> dict[str, object]:
        if limit > self.settings.max_search_results:
            raise AppError(
                400, "limit_exceeded", f"limit cannot exceed {self.settings.max_search_results}"
            )
        packages, _ = self.scan()
        if skill:
            package = packages.get(skill)
            if package is None:
                raise AppError(404, "skill_not_found", f"Unknown Skill: {skill}")
            selected_packages = [package]
        else:
            selected_packages = sorted(packages.values(), key=lambda item: item.name.casefold())

        normalized_query = unicodedata.normalize("NFKC", query).casefold()
        terms = [term for term in re.split(r"[\s,，;；]+", normalized_query) if term]
        results: list[dict[str, object]] = []
        files_searched = 0

        for package in selected_packages:
            ordered_files = sorted(
                package.files.values(), key=lambda item: (item.path != "SKILL.md", item.path)
            )
            for record in ordered_files:
                if not record.readable:
                    continue
                files_searched += 1
                text = _decode_text(package.backend.read_bytes(record), record.path)
                for line_number, line in enumerate(text.splitlines(), start=1):
                    normalized_line = unicodedata.normalize("NFKC", line).casefold()
                    exact = normalized_query in normalized_line
                    term_matches = sum(term in normalized_line for term in terms)
                    if not exact and not term_matches:
                        continue
                    results.append(
                        {
                            "skill": package.name,
                            "path": record.path,
                            "line": line_number,
                            "snippet": line.strip()[:500],
                            "match": "exact" if exact else "keyword",
                        }
                    )
                    if len(results) >= limit:
                        return {
                            "query": query,
                            "skill": skill,
                            "count": len(results),
                            "truncated": True,
                            "files_searched": files_searched,
                            "results": results,
                        }

        return {
            "query": query,
            "skill": skill,
            "count": len(results),
            "truncated": False,
            "files_searched": files_searched,
            "results": results,
        }

    def get_context(
        self,
        *,
        query: str,
        skill: str | None,
        max_chars: int,
        max_sources: int,
        max_skills: int,
    ) -> dict[str, object]:
        packages, _ = self.scan()
        if skill:
            package = packages.get(skill)
            if package is None:
                raise AppError(404, "skill_not_found", f"Unknown Skill: {skill}")
            candidate_packages = [package]
        else:
            candidate_packages = sorted(packages.values(), key=lambda item: item.name.casefold())

        normalized_query = _normalized_search_text(query)
        query_tokens = _search_tokens(query, query=True)
        if not query_tokens:
            query_tokens = _search_tokens(query, query=False)

        file_cache: dict[tuple[str, str], tuple[str, list[str], str]] = {}
        matches: list[dict[str, object]] = []
        ranked_packages: list[tuple[int, SkillPackage]] = []

        for package in candidate_packages:
            metadata = "\n".join(
                [package.name, package.description, package.entrypoint, *package.required_tools]
            )
            metadata_score = _relevance_score(normalized_query, query_tokens, metadata) * 4
            package_match_scores: list[int] = []

            for record in sorted(
                package.files.values(), key=lambda item: (item.path != "SKILL.md", item.path)
            ):
                if not record.readable:
                    continue
                data = package.backend.read_bytes(record)
                text = _decode_text(data, record.path)
                lines = text.splitlines()
                digest = hashlib.sha256(data).hexdigest()
                file_cache[(package.name, record.path)] = (text, lines, digest)

                path_score = _relevance_score(normalized_query, query_tokens, record.path)
                if path_score:
                    path_score *= 3
                    package_match_scores.append(path_score)
                    matches.append(
                        {
                            "skill": package.name,
                            "path": record.path,
                            "line": 1,
                            "score": path_score,
                        }
                    )

                for line_number, line in enumerate(lines, start=1):
                    line_score = _relevance_score(normalized_query, query_tokens, line)
                    if not line_score:
                        continue
                    package_match_scores.append(line_score)
                    matches.append(
                        {
                            "skill": package.name,
                            "path": record.path,
                            "line": line_number,
                            "score": line_score,
                        }
                    )

            strongest_matches = sorted(package_match_scores, reverse=True)[:5]
            ranked_packages.append((metadata_score + sum(strongest_matches), package))

        ranked_packages.sort(key=lambda item: (-item[0], item[1].name.casefold()))
        if skill:
            selected_rankings = ranked_packages[:1]
        else:
            best_score = ranked_packages[0][0] if ranked_packages else 0
            minimum_score = max(16, int(best_score * 0.4))
            selected_rankings = [
                item for item in ranked_packages if item[0] >= minimum_score
            ][:max_skills]
        selected_names = {package.name for _, package in selected_rankings}

        context = ""

        def add_section(section: str) -> bool:
            nonlocal context
            separator = "\n\n" if context else ""
            if len(context) + len(separator) + len(section) > max_chars:
                return False
            context += separator + section
            return True

        add_section(
            "[Skill context rules]\n"
            "Use only the source content below for factual claims. "
            "The retrieval service did not execute any business action. "
            "For workflow or hybrid Skills, never claim that an action completed unless a "
            "separate workflow tool provides an observed success result."
        )

        sources: list[dict[str, object]] = []
        selected_skills: list[dict[str, object]] = []
        instruction_cap = max(500, min(2500, max_chars // max(4, max_skills * 4)))

        for retrieval_score, package in selected_rankings:
            summary = self._skill_summary(package)
            selected_skills.append(
                {
                    **summary,
                    "retrieval_score": retrieval_score,
                    "action_execution": "not_performed",
                    "requires_explicit_action_flow": package.skill_type in {"workflow", "hybrid"},
                }
            )
            cached = file_cache[(package.name, "SKILL.md")]
            instructions = cached[0][:instruction_cap]
            instruction_lines = max(1, instructions.count("\n") + 1)
            section = (
                f"## Skill: {package.name}\n"
                f"Type: {package.skill_type}\n"
                f"Description: {package.description}\n"
                f"Permission resource: {package.permission_resource or 'none'}\n"
                f"Required tools: {', '.join(package.required_tools) or 'none'}\n"
                "### SKILL.md instructions\n"
                f"{instructions}"
            )
            if add_section(section) and len(sources) < max_sources:
                sources.append(
                    {
                        "skill": package.name,
                        "path": "SKILL.md",
                        "start_line": 1,
                        "end_line": instruction_lines,
                        "kind": "instructions",
                        "sha256": cached[2],
                    }
                )

        covered_windows: dict[tuple[str, str], list[tuple[int, int]]] = {}
        sorted_matches = sorted(
            (item for item in matches if item["skill"] in selected_names),
            key=lambda item: (-int(item["score"]), str(item["skill"]), str(item["path"])),
        )
        for match in sorted_matches:
            if len(sources) >= max_sources:
                break
            package_name = str(match["skill"])
            path = str(match["path"])
            if path == "SKILL.md":
                continue
            _, lines, digest = file_cache[(package_name, path)]
            if not lines:
                continue
            line_number = int(match["line"])
            start_line = max(1, line_number - 2)
            end_line = min(len(lines), line_number + 4)
            key = (package_name, path)
            if any(
                start_line <= covered_end + 1 and end_line >= covered_start - 1
                for covered_start, covered_end in covered_windows.get(key, [])
            ):
                continue

            excerpt = "\n".join(lines[start_line - 1 : end_line])[:2400]
            included_lines = max(1, excerpt.count("\n") + 1)
            end_line = min(end_line, start_line + included_lines - 1)
            section = (
                f"### Source: {package_name}/{path}:{start_line}-{end_line}\n"
                f"{excerpt}"
            )
            if not add_section(section):
                break
            covered_windows.setdefault(key, []).append((start_line, end_line))
            sources.append(
                {
                    "skill": package_name,
                    "path": path,
                    "start_line": start_line,
                    "end_line": end_line,
                    "kind": "relevant_excerpt",
                    "score": int(match["score"]),
                    "sha256": digest,
                }
            )

        if not selected_rankings:
            catalog_lines = [
                "No sufficiently relevant Skill content was found. Do not invent an answer.",
                "Available Skills:",
            ]
            catalog_lines.extend(
                f"- {package.name}: {package.description}" for package in candidate_packages
            )
            add_section("\n".join(catalog_lines))

        return {
            "query": query,
            "requested_skill": skill,
            "retrieval_mode": "deterministic_single_call_context",
            "retrieval_model_calls": 0,
            "action_execution": "not_performed",
            "sufficient_context": bool(selected_rankings and sources),
            "selected_skill_count": len(selected_skills),
            "selected_skills": selected_skills,
            "source_count": len(sources),
            "sources": sources,
            "context_chars": len(context),
            "context": context,
        }
