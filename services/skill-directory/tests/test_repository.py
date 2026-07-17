from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from app.errors import AppError
from app.repository import SkillRepository


def test_catalog_reads_skill_frontmatter(settings) -> None:
    result = SkillRepository(settings).catalog()

    assert result["count"] == 1
    assert result["skills"][0]["name"] == "hr-guide"
    assert result["skills"][0]["description"] == "HR policies and employee systems"
    assert result["skills"][0]["skill_type"] == "knowledge"
    assert result["skills"][0]["type_source"] == "inferred_document_only"
    assert result["skills"][0]["adapter_mode"] == "knowledge_lookup"
    assert result["skills"][0]["file_count"] == 4
    assert result["skills"][0]["readable_file_count"] == 3


def test_open_knowledge_skill_returns_read_only_policy(settings) -> None:
    result = SkillRepository(settings).open_skill("hr-guide", 50)

    assert result["skill"]["skill_type"] == "knowledge"
    assert result["adapter"]["mode"] == "knowledge_lookup"
    assert result["adapter"]["answer_policy"] == "content_only"
    assert result["adapter"]["tool_policy"] == "no_business_actions"
    assert result["adapter"]["local_code_execution"] == "blocked"
    assert "Read references/index.md first" in result["instructions"]["content"]


def test_workflow_skill_declares_tools_permission_and_entrypoint(
    settings, skills_root: Path
) -> None:
    with zipfile.ZipFile(
        skills_root / "onboarding.zip", "w", compression=zipfile.ZIP_DEFLATED
    ) as archive:
        archive.writestr(
            "SKILL.md",
            """---
name: onboarding
description: Controlled employee onboarding
skill_type: workflow
required_tools: [employee_lookup, account_create]
permission_resource: onboarding
risk_level: high
entrypoint: workflows/start.md
---
# Onboarding

Read workflows/start.md and follow it in order.
""",
        )
        archive.writestr(
            "workflows/start.md",
            "# Start\n\n1. Look up employee.\n2. Create account.\n",
        )

    result = SkillRepository(settings).open_skill("onboarding", 50)

    assert result["skill"]["skill_type"] == "workflow"
    assert result["skill"]["type_source"] == "frontmatter"
    assert result["skill"]["entrypoint"] == "workflows/start.md"
    assert result["skill"]["required_tools"] == ["employee_lookup", "account_create"]
    assert result["skill"]["permission_resource"] == "onboarding"
    assert result["skill"]["risk_level"] == "high"
    assert result["adapter"]["mode"] == "controlled_workflow"
    assert result["adapter"]["answer_policy"] == "execute_then_report"
    assert result["adapter"]["permission_check"]["required"] is True
    assert result["adapter"]["configuration_warnings"] == []


def test_adapter_sidecar_can_classify_unmodified_package(settings, skills_root: Path) -> None:
    (skills_root / "_skill_adapters.yaml").write_text(
        """version: 1
skills:
  hr-guide:
    skill_type: workflow
    required_tools: [hr_case_create]
    permission_resource: policy
    risk_level: medium
""",
        encoding="utf-8",
    )

    result = SkillRepository(settings).open_skill("hr-guide", 50)

    assert result["skill"]["skill_type"] == "workflow"
    assert result["skill"]["type_source"] == "adapter_override"
    assert result["skill"]["required_tools"] == ["hr_case_create"]
    assert result["skill"]["permission_resource"] == "policy"


def test_automation_assets_are_conservatively_inferred_as_hybrid(
    settings, skills_root: Path
) -> None:
    with zipfile.ZipFile(skills_root / "automation.zip", "w") as archive:
        archive.writestr(
            "SKILL.md",
            "---\nname: automation\ndescription: Undeclared automation\n---\n# Automation\n",
        )
        archive.writestr("scripts/run.py", "print('not executed')\n")

    result = SkillRepository(settings).open_skill("automation", 50)

    assert result["skill"]["skill_type"] == "hybrid"
    assert result["skill"]["type_source"] == "inferred_automation_assets"
    assert result["skill"]["has_automation_assets"] is True
    assert result["adapter"]["local_code_execution"] == "blocked"
    assert len(result["adapter"]["configuration_warnings"]) == 4


def test_list_and_paginated_read(settings) -> None:
    repository = SkillRepository(settings)

    listing = repository.list_files("hr-guide", "references")
    assert [item["path"] for item in listing["files"]] == [
        "references/attendance.md",
        "references/index.md",
    ]

    first = repository.read_file("hr-guide", "references/attendance.md", 1, 2)
    assert first["content"] == "# 考勤\n"
    assert first["has_more"] is True
    assert first["next_start_line"] == 3

    second = repository.read_file("hr-guide", "references/attendance.md", 3, 20)
    assert "9:00-18:00" in second["content"]
    assert second["has_more"] is False


def test_search_returns_paths_and_lines(settings) -> None:
    result = SkillRepository(settings).search("考勤", "hr-guide", 10)

    assert result["count"] == 2
    assert {item["path"] for item in result["results"]} == {
        "references/attendance.md",
        "references/index.md",
    }


def test_get_context_retrieves_prompt_ready_sources_without_model_calls(settings) -> None:
    result = SkillRepository(settings).get_context(
        query="请问考勤时间是几点",
        skill=None,
        max_chars=8000,
        max_sources=8,
        max_skills=2,
    )

    assert result["retrieval_mode"] == "deterministic_single_call_context"
    assert result["retrieval_model_calls"] == 0
    assert result["action_execution"] == "not_performed"
    assert result["sufficient_context"] is True
    assert result["selected_skills"][0]["name"] == "hr-guide"
    assert "9:00-18:00" in result["context"]
    assert any(
        source["path"] == "references/attendance.md" for source in result["sources"]
    )


def test_get_context_does_not_guess_when_nothing_matches(settings) -> None:
    result = SkillRepository(settings).get_context(
        query="量子火箭燃料配方",
        skill=None,
        max_chars=8000,
        max_sources=8,
        max_skills=2,
    )

    assert result["sufficient_context"] is False
    assert result["selected_skills"] == []
    assert "Do not invent an answer" in result["context"]


def test_binary_and_path_traversal_are_rejected(settings) -> None:
    repository = SkillRepository(settings)

    with pytest.raises(AppError, match="UTF-8 text"):
        repository.read_file("hr-guide", "images/chart.png", 1, 20)
    with pytest.raises(AppError, match="Parent path traversal"):
        repository.read_file("hr-guide", "../secret", 1, 20)


def test_invalid_zip_entry_is_skipped(settings, skills_root: Path) -> None:
    with zipfile.ZipFile(skills_root / "unsafe.zip", "w") as archive:
        archive.writestr("SKILL.md", "---\nname: unsafe\ndescription: unsafe\n---\n")
        archive.writestr("../outside.txt", "blocked")

    packages, errors = SkillRepository(settings).scan()

    assert set(packages) == {"hr-guide"}
    assert errors[0]["source"] == "unsafe.zip"
    assert "Parent path traversal" in errors[0]["error"]
