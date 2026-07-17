from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import create_app
from app.repository import SkillRepository


def test_api_requires_key_and_reads_skill(settings) -> None:
    client = TestClient(create_app(settings, SkillRepository(settings)))

    unauthorized = client.get("/v1/skills")
    assert unauthorized.status_code == 401
    assert unauthorized.json()["error"]["code"] == "invalid_api_key"

    headers = {"X-API-Key": settings.api_key}
    catalog = client.get("/v1/skills", headers=headers)
    assert catalog.status_code == 200
    assert catalog.json()["skills"][0]["name"] == "hr-guide"

    read = client.post(
        "/v1/read",
        headers=headers,
        json={"skill": "hr-guide", "path": "SKILL.md", "start_line": 1, "max_lines": 50},
    )
    assert read.status_code == 200
    assert "Read references/index.md first" in read.json()["content"]

    opened = client.post(
        "/v1/open",
        headers=headers,
        json={"skill": "hr-guide", "max_lines": 50},
    )
    assert opened.status_code == 200
    assert opened.json()["skill"]["skill_type"] == "knowledge"
    assert opened.json()["adapter"]["answer_policy"] == "content_only"
    assert "Read references/index.md first" in opened.json()["instructions"]["content"]

    context = client.post(
        "/v1/context",
        headers=headers,
        json={"query": "考勤时间是几点", "max_chars": 8000},
    )
    assert context.status_code == 200
    assert context.json()["retrieval_model_calls"] == 0
    assert context.json()["selected_skills"][0]["name"] == "hr-guide"
    assert "9:00-18:00" in context.json()["context"]


def test_health_reports_package_count(settings) -> None:
    client = TestClient(create_app(settings, SkillRepository(settings)))
    response = client.get("/v1/health", headers={"X-API-Key": settings.api_key})

    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert response.json()["skill_count"] == 1
