from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from app.errors import ConfigurationError


def _required(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value or value.startswith("CHANGE_ME"):
        raise ConfigurationError(f"Missing required environment variable: {name}")
    return value


def _integer(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except ValueError as exc:
        raise ConfigurationError(f"{name} must be an integer") from exc
    if not minimum <= value <= maximum:
        raise ConfigurationError(f"{name} must be between {minimum} and {maximum}")
    return value


@dataclass(frozen=True)
class Settings:
    api_key: str
    skills_root: Path
    max_package_entries: int
    max_package_uncompressed_bytes: int
    max_entry_bytes: int
    max_compression_ratio: int
    max_read_lines: int
    max_response_chars: int
    max_list_files: int
    max_search_results: int
    log_level: str

    @classmethod
    def from_env(cls) -> Settings:
        api_key = _required("SKILL_DIRECTORY_API_KEY")
        if len(api_key) < 32:
            raise ConfigurationError(
                "SKILL_DIRECTORY_API_KEY must contain at least 32 characters"
            )

        skills_root = Path(_required("SKILLS_ROOT"))
        if not skills_root.is_absolute():
            raise ConfigurationError("SKILLS_ROOT must be an absolute path")
        if not skills_root.is_dir():
            raise ConfigurationError(f"SKILLS_ROOT is not a directory: {skills_root}")

        return cls(
            api_key=api_key,
            skills_root=skills_root,
            max_package_entries=_integer("MAX_PACKAGE_ENTRIES", 1000, 1, 10000),
            max_package_uncompressed_bytes=_integer(
                "MAX_PACKAGE_UNCOMPRESSED_BYTES", 64 * 1024 * 1024, 1024, 512 * 1024 * 1024
            ),
            max_entry_bytes=_integer("MAX_ENTRY_BYTES", 8 * 1024 * 1024, 1024, 64 * 1024 * 1024),
            max_compression_ratio=_integer("MAX_COMPRESSION_RATIO", 200, 1, 10000),
            max_read_lines=_integer("MAX_READ_LINES", 400, 1, 2000),
            max_response_chars=_integer("MAX_RESPONSE_CHARS", 60000, 1000, 250000),
            max_list_files=_integer("MAX_LIST_FILES", 500, 1, 5000),
            max_search_results=_integer("MAX_SEARCH_RESULTS", 20, 1, 100),
            log_level=os.getenv("LOG_LEVEL", "INFO").strip().upper(),
        )
