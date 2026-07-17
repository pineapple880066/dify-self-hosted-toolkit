from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

SKILL_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$"


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SkillRequest(StrictModel):
    skill: str = Field(min_length=1, max_length=128, pattern=SKILL_PATTERN)


class FileListRequest(SkillRequest):
    prefix: str = Field(default="", max_length=512)


class SkillOpenRequest(SkillRequest):
    max_lines: int = Field(default=300, ge=1, le=2000)


class FileReadRequest(SkillRequest):
    path: str = Field(default="SKILL.md", min_length=1, max_length=512)
    start_line: int = Field(default=1, ge=1)
    max_lines: int = Field(default=200, ge=1, le=2000)


class SearchRequest(StrictModel):
    query: str = Field(min_length=1, max_length=200)
    skill: str | None = Field(default=None, max_length=128, pattern=SKILL_PATTERN)
    limit: int = Field(default=10, ge=1, le=100)


class ContextRequest(StrictModel):
    query: str = Field(min_length=1, max_length=500)
    skill: str | None = Field(default=None, max_length=128, pattern=SKILL_PATTERN)
    max_chars: int = Field(default=16000, ge=2000, le=60000)
    max_sources: int = Field(default=8, ge=1, le=20)
    max_skills: int = Field(default=2, ge=1, le=5)
