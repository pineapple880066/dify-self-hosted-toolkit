from __future__ import annotations

import logging
import os
import re
import secrets
import uuid
from collections.abc import Callable
from typing import Any

from fastapi import Depends, FastAPI, Header, Request
from fastapi.responses import JSONResponse

from app import __version__
from app.config import Settings
from app.errors import AppError
from app.models import (
    ContextRequest,
    FileListRequest,
    FileReadRequest,
    SearchRequest,
    SkillOpenRequest,
)
from app.repository import SkillRepository

REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
MAX_REQUEST_BYTES = 32 * 1024


def create_app(
    settings: Settings | None = None, repository: SkillRepository | None = None
) -> FastAPI:
    os.umask(0o077)
    active_settings = settings or Settings.from_env()
    logging.basicConfig(
        level=getattr(logging, active_settings.log_level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    active_repository = repository or SkillRepository(active_settings)

    app = FastAPI(
        title="Skill Directory Service",
        description="Read-only access to typed SKILL.md packages and reference files",
        version=__version__,
        docs_url="/docs",
        redoc_url=None,
    )

    @app.middleware("http")
    async def request_safety(request: Request, call_next: Callable[..., Any]):
        supplied_id = request.headers.get("X-Request-ID", "")
        request_id = supplied_id if REQUEST_ID_PATTERN.fullmatch(supplied_id) else uuid.uuid4().hex
        request.state.request_id = request_id
        content_length = request.headers.get("content-length")
        if content_length and content_length.isdigit() and int(content_length) > MAX_REQUEST_BYTES:
            return JSONResponse(
                status_code=413,
                content={
                    "ok": False,
                    "error": {"code": "request_too_large", "message": "Request body is too large"},
                    "request_id": request_id,
                },
            )
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    def require_api_key(
        x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    ) -> str:
        if not x_api_key or not secrets.compare_digest(x_api_key, active_settings.api_key):
            raise AppError(401, "invalid_api_key", "A valid X-API-Key is required")
        return "read"

    @app.exception_handler(AppError)
    async def app_error_handler(request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "ok": False,
                "error": {"code": exc.code, "message": exc.message},
                "request_id": request.state.request_id,
            },
        )

    @app.exception_handler(Exception)
    async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
        logging.getLogger("skill_directory.api").exception(
            "Unhandled request failure request_id=%s error=%s",
            request.state.request_id,
            type(exc).__name__,
        )
        return JSONResponse(
            status_code=500,
            content={
                "ok": False,
                "error": {
                    "code": "internal_error",
                    "message": "Internal service error; inspect logs",
                },
                "request_id": request.state.request_id,
            },
        )

    @app.get("/healthz", include_in_schema=False)
    def service_health() -> dict[str, object]:
        return {"ok": True, "service": "skill-directory", "version": __version__}

    @app.get("/v1/health", operation_id="skill_health", tags=["skill-directory"])
    def skill_health(
        request: Request,
        _key: str = Depends(require_api_key),
    ) -> dict[str, object]:
        return {"request_id": request.state.request_id, **active_repository.health()}

    @app.get("/v1/skills", operation_id="skill_list", tags=["skill-directory"])
    def skill_list(
        request: Request,
        _key: str = Depends(require_api_key),
    ) -> dict[str, object]:
        return {"ok": True, "request_id": request.state.request_id, **active_repository.catalog()}

    @app.post("/v1/files", operation_id="skill_list_files", tags=["skill-directory"])
    def skill_list_files(
        payload: FileListRequest,
        request: Request,
        _key: str = Depends(require_api_key),
    ) -> dict[str, object]:
        return {
            "ok": True,
            "request_id": request.state.request_id,
            **active_repository.list_files(payload.skill, payload.prefix),
        }

    @app.post("/v1/open", operation_id="skill_open", tags=["skill-directory"])
    def skill_open(
        payload: SkillOpenRequest,
        request: Request,
        _key: str = Depends(require_api_key),
    ) -> dict[str, object]:
        return {
            "ok": True,
            "request_id": request.state.request_id,
            **active_repository.open_skill(payload.skill, payload.max_lines),
        }

    @app.post("/v1/read", operation_id="skill_read_file", tags=["skill-directory"])
    def skill_read_file(
        payload: FileReadRequest,
        request: Request,
        _key: str = Depends(require_api_key),
    ) -> dict[str, object]:
        return {
            "ok": True,
            "request_id": request.state.request_id,
            **active_repository.read_file(
                payload.skill, payload.path, payload.start_line, payload.max_lines
            ),
        }

    @app.post("/v1/search", operation_id="skill_search", tags=["skill-directory"])
    def skill_search(
        payload: SearchRequest,
        request: Request,
        _key: str = Depends(require_api_key),
    ) -> dict[str, object]:
        return {
            "ok": True,
            "request_id": request.state.request_id,
            **active_repository.search(payload.query, payload.skill, payload.limit),
        }

    @app.post("/v1/context", operation_id="skill_get_context", tags=["skill-directory"])
    def skill_get_context(
        payload: ContextRequest,
        request: Request,
        _key: str = Depends(require_api_key),
    ) -> dict[str, object]:
        return {
            "ok": True,
            "request_id": request.state.request_id,
            **active_repository.get_context(
                query=payload.query,
                skill=payload.skill,
                max_chars=payload.max_chars,
                max_sources=payload.max_sources,
                max_skills=payload.max_skills,
            ),
        }

    return app


app = create_app()
