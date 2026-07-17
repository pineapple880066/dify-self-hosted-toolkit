from __future__ import annotations

import asyncio
import base64
import binascii
import io
import os
import re
import secrets
import uuid
from collections import OrderedDict
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Annotated, Any, Literal
from urllib.parse import quote, unquote

import httpx
from fastapi import Depends, FastAPI, File, Form, Header, Query, Request, UploadFile
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from pypdf import PdfReader

from app import __version__

ParseMethod = Literal["auto", "txt", "ocr"]
OcrLanguage = Literal[
    "ch",
    "ch_server",
    "korean",
    "ta",
    "te",
    "ka",
    "th",
    "el",
    "arabic",
    "east_slavic",
    "cyrillic",
    "devanagari",
]
TERMINAL_STATUSES = {"completed", "failed"}
IMAGE_MIME_EXTENSIONS = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
}
DATA_IMAGE_PATTERN = re.compile(
    r"^data:(image/(?:jpeg|png|webp|gif));base64,(.+)$",
    re.IGNORECASE | re.DOTALL,
)
MARKDOWN_IMAGE_PATTERN = re.compile(
    r"(?P<prefix>!\[[^\]]*\]\()"
    r"(?P<target><[^>\n]+>|[^)\s]+)"
    r"(?P<suffix>(?:\s+[\"'][^\"']*[\"'])?\))"
)
HTML_IMAGE_PATTERN = re.compile(
    r"(?P<prefix><img\b[^>]*\bsrc=[\"'])"
    r"(?P<target>[^\"']+)"
    r"(?P<suffix>[\"'])",
    re.IGNORECASE,
)
MARKDOWN_FENCE_PATTERN = re.compile(r"^\s*(?P<marker>`{3,}|~{3,})")
ESCAPED_LIST_MARKER_PATTERN = re.compile(
    r"^(?P<indent>[ \t]*)\\(?P<marker>[-*+])(?P<space>[ \t]+)"
)
BULLET_GLYPH_PATTERN = re.compile(
    r"^(?P<indent>[ \t]*)[•●▪◦‣⁃](?P<space>[ \t]+)"
)
BRACKET_SUBHEADING_PATTERN = re.compile(
    r"^(?:#{2,6}\s+)?(?P<title>【[^】\n]{1,80}】)\s*$"
)
DECIMAL_SUBHEADING_PATTERN = re.compile(
    r"^#{2,6}\s+(?P<number>\d+(?:\.\d+)+)(?P<rest>\s+.+)$"
)
LETTER_SUBHEADING_PATTERN = re.compile(
    r"^#{2,6}\s+(?P<label>[A-Z]\.)(?P<rest>\s+.+)$"
)
RESULT_CACHE_MAX_ENTRIES = 128


def _positive_int(name: str, default: int, minimum: int = 1) -> int:
    raw = os.getenv(name, str(default))
    try:
        value = int(raw)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be an integer") from exc
    if value < minimum:
        raise RuntimeError(f"{name} must be at least {minimum}")
    return value


def _positive_float(name: str, default: float, minimum: float = 0.1) -> float:
    raw = os.getenv(name, str(default))
    try:
        value = float(raw)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be a number") from exc
    if value < minimum:
        raise RuntimeError(f"{name} must be at least {minimum}")
    return value


def _boolean(name: str, default: bool) -> bool:
    raw = os.getenv(name, str(default)).strip().lower()
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    raise RuntimeError(f"{name} must be true or false")


@dataclass(frozen=True)
class Settings:
    api_key: str
    mineru_base_url: str = "http://mineru-engine:8000"
    max_pdf_bytes: int = 15 * 1024 * 1024
    max_pdf_pages: int = 10
    max_markdown_chars: int = 2_000_000
    sync_timeout_seconds: float = 1800.0
    request_timeout_seconds: float = 30.0
    image_upload_enabled: bool = False
    image_uploader_base_url: str = "http://image-uploader:8080"
    image_uploader_key: str = ""
    max_extracted_images: int = 50
    max_extracted_image_bytes: int = 20 * 1024 * 1024
    max_extracted_images_total_bytes: int = 50 * 1024 * 1024

    @classmethod
    def from_env(cls) -> Settings:
        api_key = os.getenv("MINERU_TOOL_API_KEY", "")
        if len(api_key) < 32:
            raise RuntimeError("MINERU_TOOL_API_KEY must contain at least 32 characters")
        base_url = os.getenv("MINERU_BASE_URL", "http://mineru-engine:8000").rstrip("/")
        if not base_url.startswith("http://"):
            raise RuntimeError("MINERU_BASE_URL must use an internal http:// URL")
        image_upload_enabled = _boolean("IMAGE_UPLOAD_ENABLED", False)
        image_uploader_base_url = os.getenv(
            "IMAGE_UPLOADER_URL",
            "http://image-uploader:8080",
        ).rstrip("/")
        image_uploader_key = os.getenv("IMAGE_UPLOADER_API_KEY", "")
        if image_upload_enabled:
            if not image_uploader_base_url.startswith("http://"):
                raise RuntimeError(
                    "IMAGE_UPLOADER_URL must use an internal http:// URL"
                )
            if len(image_uploader_key) < 32:
                raise RuntimeError(
                    "IMAGE_UPLOADER_API_KEY must contain at least 32 characters"
                )
        return cls(
            api_key=api_key,
            mineru_base_url=base_url,
            max_pdf_bytes=_positive_int("MAX_PDF_BYTES", 15 * 1024 * 1024),
            max_pdf_pages=_positive_int("MAX_PDF_PAGES", 10),
            max_markdown_chars=_positive_int("MAX_MARKDOWN_CHARS", 2_000_000),
            sync_timeout_seconds=_positive_float(
                "MINERU_SYNC_TIMEOUT_SECONDS", 1800.0
            ),
            request_timeout_seconds=_positive_float(
                "MINERU_REQUEST_TIMEOUT_SECONDS", 30.0
            ),
            image_upload_enabled=image_upload_enabled,
            image_uploader_base_url=image_uploader_base_url,
            image_uploader_key=image_uploader_key,
            max_extracted_images=_positive_int("MAX_EXTRACTED_IMAGES", 50),
            max_extracted_image_bytes=_positive_int(
                "MAX_EXTRACTED_IMAGE_BYTES", 20 * 1024 * 1024
            ),
            max_extracted_images_total_bytes=_positive_int(
                "MAX_EXTRACTED_IMAGES_TOTAL_BYTES", 50 * 1024 * 1024
            ),
        )


class ToolError(Exception):
    def __init__(self, status_code: int, code: str, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ValidatedPdf:
    filename: str
    content: bytes
    pages: int


@dataclass(frozen=True)
class ExtractedImage:
    source_name: str
    upload_name: str
    content_type: str
    content: bytes


@dataclass(frozen=True)
class UploadedImage:
    source_name: str
    stored_path: str
    url: str


def _safe_filename(filename: str | None) -> str:
    candidate = (filename or "document.pdf").replace("\\", "/")
    candidate = Path(candidate).name.replace("\x00", "").strip()
    if not candidate:
        candidate = "document.pdf"
    if not candidate.lower().endswith(".pdf"):
        raise ToolError(400, "pdf_required", "Only PDF files are accepted")
    return candidate[-180:]


def _markdown_filename(source: Any) -> str:
    candidate = str(source or "document").replace("\\", "/")
    candidate = Path(candidate).name.replace("\x00", "")
    candidate = "".join(character for character in candidate if character >= " ")
    candidate = candidate.strip(" .")
    lowered = candidate.lower()
    if lowered.endswith(".pdf") or lowered.endswith(".md"):
        candidate = candidate.rsplit(".", 1)[0].strip(" .")
    return f"{candidate[:170] or 'document'}.md"


def _inspect_pdf(filename: str, content: bytes, settings: Settings) -> ValidatedPdf:
    if not content.startswith(b"%PDF-"):
        raise ToolError(400, "invalid_pdf", "The uploaded file is not a valid PDF")
    try:
        reader = PdfReader(io.BytesIO(content), strict=False)
        if reader.is_encrypted:
            raise ToolError(
                400,
                "encrypted_pdf",
                "Encrypted or password-protected PDFs are not supported",
            )
        pages = len(reader.pages)
    except ToolError:
        raise
    except Exception as exc:
        raise ToolError(400, "invalid_pdf", "The PDF is damaged or unreadable") from exc
    if pages < 1:
        raise ToolError(400, "empty_pdf", "The PDF has no pages")
    if pages > settings.max_pdf_pages:
        raise ToolError(
            413,
            "too_many_pages",
            f"The PDF has {pages} pages; the current limit is {settings.max_pdf_pages}",
        )
    return ValidatedPdf(filename=filename, content=content, pages=pages)


async def _read_pdf(upload: UploadFile, settings: Settings) -> ValidatedPdf:
    filename = _safe_filename(upload.filename)
    try:
        content = await upload.read(settings.max_pdf_bytes + 1)
    finally:
        await upload.close()
    if len(content) > settings.max_pdf_bytes:
        limit_mib = settings.max_pdf_bytes / (1024 * 1024)
        raise ToolError(
            413,
            "file_too_large",
            f"The PDF exceeds the current {limit_mib:g} MiB limit",
        )
    return await asyncio.to_thread(_inspect_pdf, filename, content, settings)


def _multipart_data(
    pdf: ValidatedPdf,
    parse_method: ParseMethod,
    language: OcrLanguage,
    formula_enable: bool,
    table_enable: bool,
    return_images: bool,
) -> tuple[list[tuple[str, tuple[str, bytes, str]]], dict[str, str]]:
    files = [("files", (pdf.filename, pdf.content, "application/pdf"))]
    data = {
        "lang_list": language,
        "backend": "pipeline",
        "parse_method": parse_method,
        "formula_enable": str(formula_enable).lower(),
        "table_enable": str(table_enable).lower(),
        "image_analysis": "false",
        "return_md": "true",
        "return_middle_json": "false",
        "return_model_output": "false",
        "return_content_list": "false",
        "return_images": str(return_images).lower(),
        "response_format_zip": "false",
        "return_original_file": "false",
        "client_side_output_generation": "false",
        "start_page_id": "0",
        "end_page_id": str(pdf.pages - 1),
    }
    return files, data


def _upstream_detail(response: httpx.Response) -> str:
    try:
        payload = response.json()
    except ValueError:
        return response.text[:300] or "no response details"
    if isinstance(payload, dict):
        detail = payload.get("detail") or payload.get("message") or payload.get("error")
        if detail:
            return str(detail)[:300]
    return str(payload)[:300]


async def _request_json(
    app: FastAPI,
    method: str,
    path: str,
    *,
    expected: set[int],
    timeout: float,
    **kwargs: Any,
) -> tuple[int, dict[str, Any]]:
    client: httpx.AsyncClient = app.state.upstream
    try:
        response = await client.request(method, path, timeout=timeout, **kwargs)
    except httpx.TimeoutException as exc:
        raise ToolError(504, "mineru_timeout", "MinerU did not respond before timeout") from exc
    except httpx.HTTPError as exc:
        raise ToolError(502, "mineru_unavailable", "Cannot reach the MinerU service") from exc
    if response.status_code not in expected:
        raise ToolError(
            502,
            "mineru_upstream_error",
            f"MinerU returned HTTP {response.status_code}: {_upstream_detail(response)}",
        )
    try:
        payload = response.json()
    except ValueError as exc:
        raise ToolError(502, "invalid_mineru_response", "MinerU returned invalid JSON") from exc
    if not isinstance(payload, dict):
        raise ToolError(502, "invalid_mineru_response", "MinerU returned an invalid payload")
    return response.status_code, payload


def _safe_extracted_image_name(source_name: str, content_type: str, index: int) -> str:
    candidate = PurePosixPath(source_name.replace("\\", "/")).name
    stem = candidate.rsplit(".", 1)[0].strip(" .")[:120]
    return f"{stem or f'image-{index}'}{IMAGE_MIME_EXTENSIONS[content_type]}"


def _decode_extracted_images(
    document: dict[str, Any],
    settings: Settings,
    required_names: set[str],
) -> list[ExtractedImage]:
    raw_images = document.get("images")
    if raw_images is None:
        return []
    if not isinstance(raw_images, dict):
        raise ToolError(502, "invalid_mineru_result", "MinerU returned invalid images")

    available: dict[str, tuple[str, str]] = {}
    for source_name, data_uri in raw_images.items():
        if not isinstance(source_name, str) or not isinstance(data_uri, str):
            raise ToolError(
                502,
                "invalid_mineru_result",
                "MinerU returned an invalid extracted image",
            )
        normalized_name = PurePosixPath(source_name.replace("\\", "/")).name
        if normalized_name in available:
            raise ToolError(
                502,
                "invalid_mineru_result",
                f"MinerU returned duplicate image names: {normalized_name[:120]}",
            )
        available[normalized_name] = (source_name, data_uri)

    selected = [
        (normalized_name, *available[normalized_name])
        for normalized_name in sorted(required_names)
        if normalized_name in available
    ]
    if len(selected) > settings.max_extracted_images:
        raise ToolError(
            413,
            "too_many_extracted_images",
            (
                f"The Markdown references {len(selected)} images; "
                f"the current limit is {settings.max_extracted_images}"
            ),
        )

    decoded: list[ExtractedImage] = []
    total_bytes = 0
    for index, (normalized_name, source_name, data_uri) in enumerate(
        selected,
        start=1,
    ):
        match = DATA_IMAGE_PATTERN.fullmatch(data_uri)
        if match is None:
            raise ToolError(
                502,
                "invalid_mineru_image",
                f"MinerU returned an unsupported image: {source_name[:120]}",
            )
        content_type = match.group(1).lower()
        try:
            content = base64.b64decode(
                re.sub(r"\s+", "", match.group(2)),
                validate=True,
            )
        except (binascii.Error, ValueError) as exc:
            raise ToolError(
                502,
                "invalid_mineru_image",
                f"MinerU returned invalid image data: {source_name[:120]}",
            ) from exc
        if not content:
            raise ToolError(
                502,
                "invalid_mineru_image",
                f"MinerU returned an empty image: {source_name[:120]}",
            )
        if len(content) > settings.max_extracted_image_bytes:
            raise ToolError(
                413,
                "extracted_image_too_large",
                f"Extracted image is too large: {source_name[:120]}",
            )
        total_bytes += len(content)
        if total_bytes > settings.max_extracted_images_total_bytes:
            raise ToolError(
                413,
                "extracted_images_too_large",
                "The total size of extracted images exceeds the current limit",
            )
        decoded.append(
            ExtractedImage(
                source_name=normalized_name,
                upload_name=_safe_extracted_image_name(
                    source_name,
                    content_type,
                    index,
                ),
                content_type=content_type,
                content=content,
            )
        )
    return decoded


def _local_image_name(target: str) -> str | None:
    candidate = target[1:-1] if target.startswith("<") and target.endswith(">") else target
    candidate = unquote(candidate).replace("\\", "/")
    candidate = candidate.removeprefix("./")
    path = PurePosixPath(candidate)
    if len(path.parts) >= 2 and path.parts[-2] == "images":
        return path.name
    return None


def _rewrite_markdown_image_urls(
    markdown: str,
    image_urls: dict[str, str],
) -> tuple[str, set[str]]:
    unresolved: set[str] = set()

    def replace(match: re.Match[str]) -> str:
        target = match.group("target")
        source_name = _local_image_name(target)
        if source_name is None:
            return match.group(0)
        url = image_urls.get(source_name)
        if url is None:
            unresolved.add(source_name)
            return match.group(0)
        return f"{match.group('prefix')}{url}{match.group('suffix')}"

    markdown = MARKDOWN_IMAGE_PATTERN.sub(replace, markdown)
    markdown = HTML_IMAGE_PATTERN.sub(replace, markdown)
    return markdown, unresolved


def _referenced_local_image_names(markdown: str) -> set[str]:
    names: set[str] = set()
    for pattern in (MARKDOWN_IMAGE_PATTERN, HTML_IMAGE_PATTERN):
        for match in pattern.finditer(markdown):
            source_name = _local_image_name(match.group("target"))
            if source_name is not None:
                names.add(source_name)
    return names


def _fence_character(line: str) -> str | None:
    match = MARKDOWN_FENCE_PATTERN.match(line)
    if match is None:
        return None
    return match.group("marker")[0]


def _plain_prose_line(line: str) -> bool:
    stripped = line.strip()
    if not stripped:
        return False
    blocked_prefixes = (
        "#",
        "- ",
        "* ",
        "+ ",
        ">",
        "|",
        "```",
        "~~~",
        "$$",
        "![",
        "<table",
        "</table",
    )
    return not stripped.lower().startswith(blocked_prefixes)


def _should_join_soft_paragraph_break(previous: str, following: str) -> bool:
    previous_text = previous.strip()
    following_text = following.strip()
    if len(previous_text) < 60 or len(following_text) < 8:
        return False
    if not _plain_prose_line(previous_text) or not _plain_prose_line(
        following_text
    ):
        return False
    if re.search(r"[A-Za-z,-]$", previous_text) is None:
        return False
    return re.match(r"^[a-z]", following_text) is not None


def _merge_soft_paragraph_breaks(
    lines: list[str],
    normalizations: dict[str, int],
) -> list[str]:
    merged: list[str] = []
    fence_character: str | None = None
    index = 0
    while index < len(lines):
        line = lines[index]
        line_fence_character = _fence_character(line)
        if line_fence_character is not None:
            if fence_character is None:
                fence_character = line_fence_character
            elif fence_character == line_fence_character:
                fence_character = None
            merged.append(line)
            index += 1
            continue

        if (
            fence_character is None
            and not line.strip()
            and merged
            and index + 1 < len(lines)
            and (len(merged) == 1 or not merged[-2].strip())
            and (index + 2 >= len(lines) or not lines[index + 2].strip())
            and _should_join_soft_paragraph_break(
                merged[-1],
                lines[index + 1],
            )
        ):
            separator = "" if merged[-1].rstrip().endswith("-") else " "
            merged[-1] = (
                merged[-1].rstrip()
                + separator
                + lines[index + 1].lstrip()
            )
            normalizations["paragraph_joins"] += 1
            index += 2
            continue

        merged.append(line)
        index += 1
    return merged


def _normalize_markdown(markdown: str) -> tuple[str, dict[str, int]]:
    normalizations = {
        "heading_levels": 0,
        "list_markers": 0,
        "paragraph_joins": 0,
    }
    lines = (
        markdown.replace("\r\n", "\n")
        .replace("\r", "\n")
        .strip("\n")
        .split("\n")
    )
    normalized: list[str] = []
    fence_character: str | None = None
    parent_heading_seen = False

    for source_line in lines:
        line = source_line
        line_fence_character = _fence_character(line)
        if line_fence_character is not None:
            if fence_character is None:
                fence_character = line_fence_character
            elif fence_character == line_fence_character:
                fence_character = None
            normalized.append(line)
            continue
        if fence_character is not None:
            normalized.append(line)
            continue

        escaped_marker = ESCAPED_LIST_MARKER_PATTERN.match(line)
        if escaped_marker is not None:
            line = ESCAPED_LIST_MARKER_PATTERN.sub(
                (
                    escaped_marker.group("indent")
                    + escaped_marker.group("marker")
                    + escaped_marker.group("space")
                ),
                line,
                count=1,
            )
            normalizations["list_markers"] += 1
        else:
            bullet_marker = BULLET_GLYPH_PATTERN.match(line)
            if bullet_marker is not None:
                line = BULLET_GLYPH_PATTERN.sub(
                    bullet_marker.group("indent") + "- ",
                    line,
                    count=1,
                )
                normalizations["list_markers"] += 1

        bracket_heading = BRACKET_SUBHEADING_PATTERN.match(line)
        decimal_heading = DECIMAL_SUBHEADING_PATTERN.match(line)
        letter_heading = LETTER_SUBHEADING_PATTERN.match(line)
        if parent_heading_seen and bracket_heading is not None:
            replacement = f"### {bracket_heading.group('title')}"
            if replacement != line:
                line = replacement
                normalizations["heading_levels"] += 1
        elif decimal_heading is not None:
            heading_level = min(
                decimal_heading.group("number").count(".") + 2,
                6,
            )
            replacement = (
                f"{'#' * heading_level} "
                f"{decimal_heading.group('number')}"
                f"{decimal_heading.group('rest')}"
            )
            if replacement != line:
                line = replacement
                normalizations["heading_levels"] += 1
        elif letter_heading is not None:
            label = letter_heading.group("label")
            heading_text = letter_heading.group("rest").strip()
            roman_chapter = (
                label[0] in "IVXLCDM"
                and heading_text == heading_text.upper()
                and any(character.isalpha() for character in heading_text)
            )
            if not roman_chapter:
                replacement = (
                    f"### {label}"
                    f"{letter_heading.group('rest')}"
                )
                if replacement != line:
                    line = replacement
                    normalizations["heading_levels"] += 1

        if re.match(r"^##(?!#)\s+", line):
            parent_heading_seen = True
        normalized.append(line)

    normalized = _merge_soft_paragraph_breaks(normalized, normalizations)
    return "\n".join(normalized), normalizations


async def _rollback_uploaded_images(
    app: FastAPI,
    settings: Settings,
    images: list[UploadedImage],
) -> None:
    client: httpx.AsyncClient | None = app.state.image_uploader
    if client is None:
        return
    for image in reversed(images):
        with suppress(httpx.HTTPError):
            await client.delete(
                "/api/images",
                params={"stored_path": image.stored_path},
                headers={"X-Upload-Key": settings.image_uploader_key},
                timeout=settings.request_timeout_seconds,
            )


async def _upload_extracted_images(
    app: FastAPI,
    settings: Settings,
    images: list[ExtractedImage],
    group_id: str,
) -> list[UploadedImage]:
    if not images:
        return []
    client: httpx.AsyncClient | None = app.state.image_uploader
    if client is None:
        raise ToolError(
            503,
            "image_uploader_unavailable",
            "The image uploader is not configured",
        )

    uploaded: list[UploadedImage] = []
    try:
        for image in images:
            try:
                response = await client.post(
                    "/api/upload",
                    headers={"X-Upload-Key": settings.image_uploader_key},
                    data={
                        "relative_path": (
                            f"mineru/{group_id}/{image.upload_name}"
                        )
                    },
                    files={
                        "file": (
                            image.upload_name,
                            image.content,
                            image.content_type,
                        )
                    },
                    timeout=settings.request_timeout_seconds,
                )
            except httpx.TimeoutException as exc:
                raise ToolError(
                    504,
                    "image_upload_timeout",
                    "The extracted image upload timed out",
                ) from exc
            except httpx.HTTPError as exc:
                raise ToolError(
                    502,
                    "image_uploader_unavailable",
                    "Cannot reach the image uploader",
                ) from exc
            if response.status_code != 200:
                raise ToolError(
                    502,
                    "image_upload_failed",
                    (
                        f"Image uploader returned HTTP {response.status_code}: "
                        f"{_upstream_detail(response)}"
                    ),
                )
            try:
                payload = response.json()
                saved = payload["image"]
                stored_path = saved["stored_path"]
                url = saved["url"]
            except (ValueError, KeyError, TypeError) as exc:
                raise ToolError(
                    502,
                    "invalid_image_uploader_response",
                    "The image uploader returned an invalid response",
                ) from exc
            if not isinstance(stored_path, str) or not isinstance(url, str):
                raise ToolError(
                    502,
                    "invalid_image_uploader_response",
                    "The image uploader returned an invalid image URL",
                )
            uploaded.append(
                UploadedImage(
                    source_name=image.source_name,
                    stored_path=stored_path,
                    url=url,
                )
            )
    except ToolError:
        await _rollback_uploaded_images(app, settings, uploaded)
        raise
    return uploaded


async def _markdown_result(
    app: FastAPI,
    payload: dict[str, Any],
    settings: Settings,
    *,
    job_id: str | None,
    pages: int | None = None,
) -> dict[str, Any]:
    results = payload.get("results")
    if not isinstance(results, dict) or len(results) != 1:
        raise ToolError(502, "invalid_mineru_result", "MinerU did not return one document")
    filename, document = next(iter(results.items()))
    markdown = document.get("md_content") if isinstance(document, dict) else None
    if not isinstance(markdown, str):
        raise ToolError(502, "missing_markdown", "MinerU did not return Markdown content")
    if len(markdown) > settings.max_markdown_chars:
        raise ToolError(
            413,
            "markdown_too_large",
            "The generated Markdown is too large for the Dify tool response",
        )
    uploaded: list[UploadedImage] = []
    if settings.image_upload_enabled:
        if not isinstance(document, dict):
            raise ToolError(
                502,
                "invalid_mineru_result",
                "MinerU returned an invalid document result",
            )
        referenced_images = _referenced_local_image_names(markdown)
        images = _decode_extracted_images(
            document,
            settings,
            referenced_images,
        )
        group_id = job_id or uuid.uuid4().hex
        uploaded = await _upload_extracted_images(
            app,
            settings,
            images,
            group_id,
        )
        image_urls = {image.source_name: image.url for image in uploaded}
        markdown, unresolved = _rewrite_markdown_image_urls(markdown, image_urls)
        if unresolved:
            await _rollback_uploaded_images(app, settings, uploaded)
            unresolved_names = ", ".join(sorted(unresolved)[:5])
            raise ToolError(
                502,
                "missing_extracted_image",
                f"MinerU did not return image data for: {unresolved_names}",
            )
    markdown, normalizations = _normalize_markdown(markdown)
    if len(markdown) > settings.max_markdown_chars:
        if uploaded:
            await _rollback_uploaded_images(app, settings, uploaded)
        raise ToolError(
            413,
            "markdown_too_large",
            "The generated Markdown is too large for the Dify tool response",
        )
    result: dict[str, Any] = {
        "ok": True,
        "job_id": job_id,
        "status": "completed",
        "ready": True,
        "filename": filename,
        "mineru_version": payload.get("version"),
        "markdown_chars": len(markdown),
        "markdown": markdown,
        "images_uploaded": len(uploaded),
        "markdown_normalizations": normalizations,
    }
    if pages is not None:
        result["pages"] = pages
    return result


def _canonical_job_id(job_id: str) -> str:
    try:
        return str(uuid.UUID(job_id))
    except ValueError as exc:
        raise ToolError(400, "invalid_job_id", "The job id is invalid") from exc


async def _submit_job(
    app: FastAPI,
    settings: Settings,
    pdf: ValidatedPdf,
    parse_method: ParseMethod,
    language: OcrLanguage,
    formula_enable: bool,
    table_enable: bool,
) -> dict[str, Any]:
    files, data = _multipart_data(
        pdf,
        parse_method,
        language,
        formula_enable,
        table_enable,
        settings.image_upload_enabled,
    )
    _, payload = await _request_json(
        app,
        "POST",
        "/tasks",
        expected={202},
        timeout=settings.request_timeout_seconds,
        files=files,
        data=data,
    )
    job_id = payload.get("task_id")
    status = payload.get("status")
    if not isinstance(job_id, str) or not isinstance(status, str):
        raise ToolError(502, "invalid_mineru_response", "MinerU returned no task id")
    return {
        "ok": True,
        "job_id": job_id,
        "status": status,
        "ready": status in TERMINAL_STATUSES,
        "filename": pdf.filename,
        "pages": pdf.pages,
        "queued_ahead": payload.get("queued_ahead", 0),
        "poll_after_seconds": 5,
    }


async def _get_task_status(
    app: FastAPI,
    settings: Settings,
    job_id: str,
) -> tuple[str, str, dict[str, Any]]:
    canonical_id = _canonical_job_id(job_id)
    status_code, payload = await _request_json(
        app,
        "GET",
        f"/tasks/{canonical_id}",
        expected={200, 404},
        timeout=settings.request_timeout_seconds,
    )
    if status_code == 404:
        raise ToolError(404, "job_not_found", "The MinerU job was not found or expired")
    status = payload.get("status")
    if status not in {"pending", "processing", "completed", "failed"}:
        raise ToolError(
            502,
            "invalid_mineru_response",
            "MinerU returned an unknown task status",
        )
    return canonical_id, status, payload


async def _wait_for_task_status(
    app: FastAPI,
    settings: Settings,
    job_id: str,
    wait_seconds: int,
) -> tuple[str, str, dict[str, Any]]:
    canonical_id, status, payload = await _get_task_status(app, settings, job_id)
    if status in TERMINAL_STATUSES or wait_seconds == 0:
        return canonical_id, status, payload

    loop = asyncio.get_running_loop()
    deadline = loop.time() + wait_seconds
    while status not in TERMINAL_STATUSES:
        remaining = deadline - loop.time()
        if remaining <= 0:
            break
        await asyncio.sleep(min(2.0, remaining))
        canonical_id, status, payload = await _get_task_status(
            app, settings, canonical_id
        )
    return canonical_id, status, payload


async def _get_completed_markdown(
    app: FastAPI,
    settings: Settings,
    job_id: str,
) -> dict[str, Any]:
    canonical_id = _canonical_job_id(job_id)
    cached = app.state.result_cache.get(canonical_id)
    if cached is not None:
        app.state.result_cache.move_to_end(canonical_id)
        return cached

    lock = app.state.result_locks.setdefault(canonical_id, asyncio.Lock())
    async with lock:
        cached = app.state.result_cache.get(canonical_id)
        if cached is not None:
            app.state.result_cache.move_to_end(canonical_id)
            return cached

        canonical_id, status, payload = await _get_task_status(
            app,
            settings,
            canonical_id,
        )
        if status in {"pending", "processing"}:
            raise ToolError(409, "job_not_ready", "The MinerU job is not complete yet")
        if status == "failed":
            message = str(payload.get("error") or "MinerU failed to parse the PDF")[:500]
            raise ToolError(409, "parse_failed", message)
        _, result_payload = await _request_json(
            app,
            "GET",
            f"/tasks/{canonical_id}/result",
            expected={200},
            timeout=settings.request_timeout_seconds,
        )
        result = await _markdown_result(
            app,
            result_payload,
            settings,
            job_id=canonical_id,
        )
        app.state.result_cache[canonical_id] = result
        app.state.result_cache.move_to_end(canonical_id)
        while len(app.state.result_cache) > RESULT_CACHE_MAX_ENTRIES:
            expired_id, _ = app.state.result_cache.popitem(last=False)
            app.state.result_locks.pop(expired_id, None)
        return result


def create_app(
    settings: Settings | None = None,
    upstream_transport: httpx.AsyncBaseTransport | None = None,
    image_uploader_transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    active_settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        timeout = httpx.Timeout(
            connect=10.0,
            read=active_settings.request_timeout_seconds,
            write=60.0,
            pool=10.0,
        )
        app.state.upstream = httpx.AsyncClient(
            base_url=active_settings.mineru_base_url,
            timeout=timeout,
            follow_redirects=False,
            transport=upstream_transport,
        )
        app.state.image_uploader = None
        if active_settings.image_upload_enabled:
            app.state.image_uploader = httpx.AsyncClient(
                base_url=active_settings.image_uploader_base_url,
                timeout=timeout,
                follow_redirects=False,
                transport=image_uploader_transport,
            )
        try:
            yield
        finally:
            await app.state.upstream.aclose()
            if app.state.image_uploader is not None:
                await app.state.image_uploader.aclose()

    app = FastAPI(
        title="MinerU PDF to Markdown Adapter",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.state.settings = active_settings
    app.state.result_cache = OrderedDict()
    app.state.result_locks = {}

    @app.middleware("http")
    async def response_safety(request: Request, call_next: Callable[..., Any]):
        request_id = uuid.uuid4().hex
        request.state.request_id = request_id
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-store"
        return response

    def require_api_key(
        x_api_key: Annotated[str | None, Header(alias="X-API-Key")] = None,
    ) -> None:
        if not x_api_key or not secrets.compare_digest(
            x_api_key, active_settings.api_key
        ):
            raise ToolError(401, "invalid_api_key", "The API key is invalid")

    @app.exception_handler(ToolError)
    async def tool_error_handler(request: Request, exc: ToolError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "ok": False,
                "error": {"code": exc.code, "message": exc.message},
                "request_id": getattr(request.state, "request_id", None),
            },
        )

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> dict[str, Any]:
        return {"ok": True, "service": "mineru-adapter", "version": __version__}

    @app.get("/v1/health")
    async def service_health(_: None = Depends(require_api_key)) -> dict[str, Any]:
        _, payload = await _request_json(
            app,
            "GET",
            "/health",
            expected={200},
            timeout=active_settings.request_timeout_seconds,
        )
        return {
            "ok": payload.get("status") == "healthy",
            "service": "mineru-adapter",
            "version": __version__,
            "limits": {
                "max_pdf_bytes": active_settings.max_pdf_bytes,
                "max_pdf_pages": active_settings.max_pdf_pages,
                "max_markdown_chars": active_settings.max_markdown_chars,
                "max_extracted_images": active_settings.max_extracted_images,
            },
            "image_upload_enabled": active_settings.image_upload_enabled,
            "mineru": payload,
        }

    @app.post("/v1/parse")
    async def parse_pdf_sync(
        file: Annotated[UploadFile, File(description="PDF document")],
        parse_method: Annotated[ParseMethod, Form()] = "auto",
        language: Annotated[OcrLanguage, Form()] = "ch",
        formula_enable: Annotated[bool, Form()] = False,
        table_enable: Annotated[bool, Form()] = True,
        _: None = Depends(require_api_key),
    ) -> dict[str, Any]:
        pdf = await _read_pdf(file, active_settings)
        files, data = _multipart_data(
            pdf,
            parse_method,
            language,
            formula_enable,
            table_enable,
            active_settings.image_upload_enabled,
        )
        _, payload = await _request_json(
            app,
            "POST",
            "/file_parse",
            expected={200},
            timeout=active_settings.sync_timeout_seconds,
            files=files,
            data=data,
        )
        task_id = payload.get("task_id")
        return await _markdown_result(
            app,
            payload,
            active_settings,
            job_id=task_id if isinstance(task_id, str) else None,
            pages=pdf.pages,
        )

    @app.post("/v1/jobs")
    async def submit_pdf_job(
        file: Annotated[UploadFile, File(description="PDF document")],
        parse_method: Annotated[ParseMethod, Form()] = "auto",
        language: Annotated[OcrLanguage, Form()] = "ch",
        formula_enable: Annotated[bool, Form()] = False,
        table_enable: Annotated[bool, Form()] = True,
        _: None = Depends(require_api_key),
    ) -> dict[str, Any]:
        pdf = await _read_pdf(file, active_settings)
        return await _submit_job(
            app,
            active_settings,
            pdf,
            parse_method,
            language,
            formula_enable,
            table_enable,
        )

    @app.get("/v1/jobs/{job_id}")
    async def get_pdf_job(
        job_id: str,
        _: None = Depends(require_api_key),
    ) -> dict[str, Any]:
        canonical_id, status, payload = await _get_task_status(
            app, active_settings, job_id
        )
        if status in {"pending", "processing"}:
            return {
                "ok": True,
                "job_id": canonical_id,
                "status": status,
                "ready": False,
                "queued_ahead": payload.get("queued_ahead", 0),
                "poll_after_seconds": 5,
            }
        if status == "failed":
            return {
                "ok": False,
                "job_id": canonical_id,
                "status": "failed",
                "ready": True,
                "error": {
                    "code": "parse_failed",
                    "message": str(payload.get("error") or "MinerU failed to parse the PDF")[:500],
                },
            }
        return await _get_completed_markdown(
            app, active_settings, canonical_id
        )

    @app.post("/dify/jobs", response_class=PlainTextResponse)
    async def dify_submit_pdf_job(
        file: Annotated[UploadFile, File(description="PDF document")],
        parse_method: Annotated[ParseMethod, Form()] = "auto",
        language: Annotated[OcrLanguage, Form()] = "ch",
        formula_enable: Annotated[bool, Form()] = False,
        table_enable: Annotated[bool, Form()] = True,
        _: None = Depends(require_api_key),
    ) -> PlainTextResponse:
        pdf = await _read_pdf(file, active_settings)
        submitted = await _submit_job(
            app,
            active_settings,
            pdf,
            parse_method,
            language,
            formula_enable,
            table_enable,
        )
        return PlainTextResponse(submitted["job_id"])

    @app.get("/dify/jobs/{job_id}/status", response_class=PlainTextResponse)
    async def dify_get_pdf_job_status(
        job_id: str,
        wait_seconds: Annotated[
            int,
            Query(
                ge=0,
                le=30,
                description=(
                    "Long-poll for this many seconds before returning a non-terminal status"
                ),
            ),
        ] = 10,
        _: None = Depends(require_api_key),
    ) -> PlainTextResponse:
        _, status, _ = await _wait_for_task_status(
            app, active_settings, job_id, wait_seconds
        )
        return PlainTextResponse(status.upper())

    @app.get("/dify/jobs/{job_id}/markdown", response_class=PlainTextResponse)
    async def dify_get_pdf_job_markdown(
        job_id: str,
        _: None = Depends(require_api_key),
    ) -> PlainTextResponse:
        result = await _get_completed_markdown(app, active_settings, job_id)
        return PlainTextResponse(result["markdown"], media_type="text/markdown")

    @app.get("/dify/jobs/{job_id}/file", response_class=Response)
    async def dify_download_pdf_job_markdown(
        job_id: str,
        _: None = Depends(require_api_key),
    ) -> Response:
        result = await _get_completed_markdown(app, active_settings, job_id)
        filename = _markdown_filename(result["filename"])
        encoded_filename = quote(filename, safe="")
        return Response(
            content=result["markdown"].encode("utf-8"),
            media_type="application/octet-stream",
            headers={
                "Content-Disposition": (
                    "attachment; filename=\"document.md\"; "
                    f"filename*=UTF-8''{encoded_filename}"
                ),
            },
        )

    @app.post("/dify/parse", response_class=PlainTextResponse)
    async def dify_parse_pdf_sync(
        file: Annotated[UploadFile, File(description="PDF document")],
        parse_method: Annotated[ParseMethod, Form()] = "auto",
        language: Annotated[OcrLanguage, Form()] = "ch",
        formula_enable: Annotated[bool, Form()] = False,
        table_enable: Annotated[bool, Form()] = True,
        _: None = Depends(require_api_key),
    ) -> PlainTextResponse:
        pdf = await _read_pdf(file, active_settings)
        files, data = _multipart_data(
            pdf,
            parse_method,
            language,
            formula_enable,
            table_enable,
            active_settings.image_upload_enabled,
        )
        _, payload = await _request_json(
            app,
            "POST",
            "/file_parse",
            expected={200},
            timeout=active_settings.sync_timeout_seconds,
            files=files,
            data=data,
        )
        task_id = payload.get("task_id")
        result = await _markdown_result(
            app,
            payload,
            active_settings,
            job_id=task_id if isinstance(task_id, str) else None,
            pages=pdf.pages,
        )
        return PlainTextResponse(result["markdown"], media_type="text/markdown")

    return app


app = create_app()
