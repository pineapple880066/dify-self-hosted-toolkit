from __future__ import annotations

import base64
import io
import uuid

import httpx
from app.main import Settings, _normalize_markdown, create_app
from fastapi.testclient import TestClient
from pypdf import PdfWriter

KEY = "a" * 64
HEADERS = {"X-API-Key": KEY}


def test_settings_default_matches_compose_service(monkeypatch) -> None:
    monkeypatch.delenv("MINERU_BASE_URL", raising=False)
    assert Settings.from_env().mineru_base_url == "http://mineru-engine:8000"


def pdf_bytes(pages: int = 1) -> bytes:
    output = io.BytesIO()
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=595, height=842)
    writer.write(output)
    return output.getvalue()


def client_for(handler, image_handler=None, **settings_overrides) -> TestClient:
    image_upload_enabled = settings_overrides.get("image_upload_enabled", False)
    settings = Settings(
        api_key=KEY,
        max_pdf_pages=settings_overrides.get("max_pdf_pages", 10),
        max_pdf_bytes=settings_overrides.get("max_pdf_bytes", 1024 * 1024),
        max_markdown_chars=settings_overrides.get("max_markdown_chars", 10000),
        sync_timeout_seconds=5,
        request_timeout_seconds=5,
        image_upload_enabled=image_upload_enabled,
        image_uploader_key="b" * 64 if image_upload_enabled else "",
        max_extracted_images=settings_overrides.get("max_extracted_images", 10),
        max_extracted_image_bytes=1024 * 1024,
        max_extracted_images_total_bytes=2 * 1024 * 1024,
    )
    app = create_app(
        settings,
        httpx.MockTransport(handler),
        httpx.MockTransport(image_handler) if image_handler is not None else None,
    )
    return TestClient(app)


def test_health_requires_key_and_reports_limits() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/health"
        return httpx.Response(200, json={"status": "healthy", "version": "3.4.4"})

    with client_for(handler) as client:
        assert client.get("/v1/health").status_code == 401
        response = client.get("/v1/health", headers=HEADERS)
    assert response.status_code == 200
    assert response.json()["mineru"]["version"] == "3.4.4"


def test_rejects_non_pdf_and_page_overflow_before_upstream() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        raise AssertionError("upstream must not be called")

    with client_for(handler, max_pdf_pages=1) as client:
        bad = client.post(
            "/v1/jobs",
            headers=HEADERS,
            files={"file": ("bad.pdf", b"not a pdf", "application/pdf")},
        )
        too_many = client.post(
            "/v1/jobs",
            headers=HEADERS,
            files={"file": ("two.pdf", pdf_bytes(2), "application/pdf")},
        )
    assert bad.status_code == 400
    assert bad.json()["error"]["code"] == "invalid_pdf"
    assert too_many.status_code == 413
    assert too_many.json()["error"]["code"] == "too_many_pages"


def test_sync_parse_normalizes_markdown() -> None:
    task_id = str(uuid.uuid4())

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/file_parse"
        assert b'name="backend"' in request.content
        assert b"pipeline" in request.content
        return httpx.Response(
            200,
            json={
                "task_id": task_id,
                "version": "3.4.4",
                "results": {"sample": {"md_content": "# Parsed\n\nHello"}},
            },
        )

    with client_for(handler) as client:
        response = client.post(
            "/v1/parse",
            headers=HEADERS,
            files={"file": ("sample.pdf", pdf_bytes(), "application/pdf")},
            data={"parse_method": "txt"},
        )
    assert response.status_code == 200
    assert response.json()["markdown"] == "# Parsed\n\nHello"
    assert response.json()["pages"] == 1
    assert response.json()["job_id"] == task_id
    assert response.json()["markdown_normalizations"] == {
        "heading_levels": 0,
        "list_markers": 0,
        "paragraph_joins": 0,
    }


def test_markdown_structure_is_normalized_for_chunking() -> None:
    source = """# Document

## 四、AI 应用安全规范

【AI 输入安全】

## 【AI 输出管理】

\\- First control

• Second control

## 4.2 Baselines

## I. INTRODUCTION

## A. Two-Pass Aggregation

## C. Confidence Assessment

Stereo matching stores disparities together in an image, which is known as the

disparity map used by the next stage.

```text
\\- literal code

lowercase code
```
"""

    normalized, changes = _normalize_markdown(source)

    assert "### 【AI 输入安全】" in normalized
    assert "### 【AI 输出管理】" in normalized
    assert "- First control" in normalized
    assert "- Second control" in normalized
    assert "### 4.2 Baselines" in normalized
    assert "## I. INTRODUCTION" in normalized
    assert "### A. Two-Pass Aggregation" in normalized
    assert "### C. Confidence Assessment" in normalized
    assert (
        "which is known as the disparity map used by the next stage."
        in normalized
    )
    assert "\\- literal code\n\nlowercase code" in normalized
    assert changes == {
        "heading_levels": 5,
        "list_markers": 2,
        "paragraph_joins": 1,
    }


def test_markdown_normalizer_keeps_top_label_and_completed_paragraphs() -> None:
    source = """【公开资料】

# Title

The first paragraph is complete.

lowercase text intentionally starts a new paragraph.
"""

    normalized, changes = _normalize_markdown(source)

    assert normalized == source.strip()
    assert changes == {
        "heading_levels": 0,
        "list_markers": 0,
        "paragraph_joins": 0,
    }


def test_async_submit_and_completed_result() -> None:
    task_id = str(uuid.uuid4())

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/tasks":
            return httpx.Response(
                202,
                json={"task_id": task_id, "status": "pending", "queued_ahead": 0},
            )
        if request.url.path == f"/tasks/{task_id}":
            return httpx.Response(200, json={"task_id": task_id, "status": "completed"})
        if request.url.path == f"/tasks/{task_id}/result":
            return httpx.Response(
                200,
                json={
                    "version": "3.4.4",
                    "results": {"sample": {"md_content": "ready"}},
                },
            )
        raise AssertionError(f"unexpected request: {request.method} {request.url.path}")

    with client_for(handler) as client:
        submitted = client.post(
            "/v1/jobs",
            headers=HEADERS,
            files={"file": ("sample.pdf", pdf_bytes(), "application/pdf")},
        )
        result = client.get(f"/v1/jobs/{task_id}", headers=HEADERS)
    assert submitted.status_code == 200
    assert submitted.json()["ready"] is False
    assert result.status_code == 200
    assert result.json()["ready"] is True
    assert result.json()["markdown"] == "ready"


def test_pending_result_does_not_fetch_markdown() -> None:
    task_id = str(uuid.uuid4())

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == f"/tasks/{task_id}"
        return httpx.Response(
            200,
            json={"task_id": task_id, "status": "processing", "queued_ahead": 0},
        )

    with client_for(handler) as client:
        response = client.get(f"/v1/jobs/{task_id}", headers=HEADERS)
    assert response.status_code == 200
    assert response.json()["ready"] is False
    assert "markdown" not in response.json()


def test_dify_routes_return_plain_values_and_markdown_file() -> None:
    task_id = str(uuid.uuid4())

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/tasks":
            return httpx.Response(202, json={"task_id": task_id, "status": "pending"})
        if request.url.path == f"/tasks/{task_id}":
            return httpx.Response(200, json={"task_id": task_id, "status": "completed"})
        if request.url.path == f"/tasks/{task_id}/result":
            return httpx.Response(
                200,
                json={
                    "version": "3.4.4",
                    "results": {"测试报告.pdf": {"md_content": "# Direct Markdown"}},
                },
            )
        raise AssertionError(f"unexpected request: {request.method} {request.url.path}")

    with client_for(handler) as client:
        submitted = client.post(
            "/dify/jobs",
            headers=HEADERS,
            files={"file": ("sample.pdf", pdf_bytes(), "application/pdf")},
        )
        status = client.get(f"/dify/jobs/{task_id}/status", headers=HEADERS)
        markdown = client.get(f"/dify/jobs/{task_id}/markdown", headers=HEADERS)
        unauthorized_file = client.get(f"/dify/jobs/{task_id}/file")
        markdown_file = client.get(f"/dify/jobs/{task_id}/file", headers=HEADERS)
    assert submitted.text == task_id
    assert submitted.headers["content-type"].startswith("text/plain")
    assert status.text == "COMPLETED"
    assert markdown.text == "# Direct Markdown"
    assert markdown.headers["content-type"].startswith("text/markdown")
    assert unauthorized_file.status_code == 401
    assert markdown_file.content == b"# Direct Markdown"
    assert markdown_file.headers["content-type"].startswith("application/octet-stream")
    assert (
        "filename*=UTF-8''%E6%B5%8B%E8%AF%95%E6%8A%A5%E5%91%8A.md"
        in markdown_file.headers["content-disposition"]
    )


def test_dify_status_can_skip_long_polling() -> None:
    task_id = str(uuid.uuid4())

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == f"/tasks/{task_id}"
        return httpx.Response(200, json={"task_id": task_id, "status": "processing"})

    with client_for(handler) as client:
        response = client.get(
            f"/dify/jobs/{task_id}/status?wait_seconds=0",
            headers=HEADERS,
        )
    assert response.status_code == 200
    assert response.text == "PROCESSING"


def test_extracted_images_are_uploaded_rewritten_and_cached() -> None:
    task_id = str(uuid.uuid4())
    image_name = "figure 1.png"
    image_bytes = b"\x89PNG\r\n\x1a\nextracted-image"
    encoded_image = base64.b64encode(image_bytes).decode("ascii")
    result_fetches = 0
    uploads = 0

    def mineru_handler(request: httpx.Request) -> httpx.Response:
        nonlocal result_fetches
        if request.method == "POST" and request.url.path == "/tasks":
            assert b'name="return_images"' in request.content
            assert b"true" in request.content
            return httpx.Response(
                202,
                json={"task_id": task_id, "status": "pending"},
            )
        if request.url.path == f"/tasks/{task_id}":
            return httpx.Response(
                200,
                json={"task_id": task_id, "status": "completed"},
            )
        if request.url.path == f"/tasks/{task_id}/result":
            result_fetches += 1
            return httpx.Response(
                200,
                json={
                    "version": "3.4.4",
                    "results": {
                        "illustrated.pdf": {
                            "md_content": (
                                "# Illustrated\n\n"
                                "![Figure](images/figure%201.png)\n\n"
                                '<img src="./images/figure%201.png">'
                            ),
                            "images": {
                                image_name: f"data:image/png;base64,{encoded_image}",
                                "unused.png": f"data:image/png;base64,{encoded_image}",
                            },
                        }
                    },
                },
            )
        raise AssertionError(f"unexpected request: {request.method} {request.url.path}")

    def image_handler(request: httpx.Request) -> httpx.Response:
        nonlocal uploads
        assert request.method == "POST"
        assert request.url.path == "/api/upload"
        assert request.headers["x-upload-key"] == "b" * 64
        assert image_bytes in request.content
        assert f"mineru/{task_id}/figure 1.png".encode() in request.content
        uploads += 1
        return httpx.Response(
            200,
            json={
                "ok": True,
                "image": {
                    "stored_path": f"mineru/{task_id}/figure-1-abcd1234.png",
                    "url": (
                        "https://assets.example.com/mineru/"
                        f"{task_id}/figure-1-abcd1234.png"
                    ),
                },
            },
        )

    with client_for(
        mineru_handler,
        image_handler,
        image_upload_enabled=True,
    ) as client:
        submitted = client.post(
            "/dify/jobs",
            headers=HEADERS,
            files={"file": ("illustrated.pdf", pdf_bytes(), "application/pdf")},
        )
        markdown = client.get(
            f"/dify/jobs/{task_id}/markdown",
            headers=HEADERS,
        )
        markdown_file = client.get(
            f"/dify/jobs/{task_id}/file",
            headers=HEADERS,
        )

    expected_url = (
        "https://assets.example.com/mineru/"
        f"{task_id}/figure-1-abcd1234.png"
    )
    assert submitted.text == task_id
    assert f"![Figure]({expected_url})" in markdown.text
    assert f'<img src="{expected_url}">' in markdown.text
    assert markdown_file.content.decode("utf-8") == markdown.text
    assert uploads == 1
    assert result_fetches == 1


def test_missing_extracted_image_is_reported() -> None:
    task_id = str(uuid.uuid4())

    def mineru_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == f"/tasks/{task_id}":
            return httpx.Response(
                200,
                json={"task_id": task_id, "status": "completed"},
            )
        if request.url.path == f"/tasks/{task_id}/result":
            return httpx.Response(
                200,
                json={
                    "version": "3.4.4",
                    "results": {
                        "broken.pdf": {
                            "md_content": "![](images/missing.png)",
                            "images": {},
                        }
                    },
                },
            )
        raise AssertionError(f"unexpected request: {request.method} {request.url.path}")

    with client_for(
        mineru_handler,
        image_upload_enabled=True,
    ) as client:
        response = client.get(
            f"/dify/jobs/{task_id}/markdown",
            headers=HEADERS,
        )

    assert response.status_code == 502
    assert response.json()["error"]["code"] == "missing_extracted_image"
