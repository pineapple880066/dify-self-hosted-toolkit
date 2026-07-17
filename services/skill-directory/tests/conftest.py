from __future__ import annotations

import os
import zipfile
from pathlib import Path

import pytest

IMPORT_ROOT = Path("/tmp/dify-skill-directory-import-test")
IMPORT_ROOT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    {
        "SKILL_DIRECTORY_API_KEY": "a" * 64,
        "SKILLS_ROOT": str(IMPORT_ROOT),
    }
)

from app.config import Settings  # noqa: E402


@pytest.fixture
def skills_root(tmp_path: Path) -> Path:
    root = tmp_path / "skills"
    root.mkdir()
    with zipfile.ZipFile(root / "hr-guide.zip", "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "SKILL.md",
            """---
name: hr-guide
description: HR policies and employee systems
version: V1.0.0
---
# HR Guide

Read references/index.md first.
""",
        )
        archive.writestr("references/index.md", "# Index\n\nSee attendance.md for 考勤。\n")
        archive.writestr(
            "references/attendance.md", "# 考勤\n\n标准工作时间是 9:00-18:00。\n第二行。\n"
        )
        archive.writestr("images/chart.png", b"\x89PNG\r\n\x1a\n")
    return root


@pytest.fixture
def settings(skills_root: Path) -> Settings:
    return Settings(
        api_key="a" * 64,
        skills_root=skills_root,
        max_package_entries=100,
        max_package_uncompressed_bytes=1024 * 1024,
        max_entry_bytes=256 * 1024,
        max_compression_ratio=200,
        max_read_lines=400,
        max_response_chars=60000,
        max_list_files=500,
        max_search_results=20,
        log_level="INFO",
    )
