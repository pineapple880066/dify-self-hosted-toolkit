from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

import httpx


class DirectoryError(RuntimeError):
    pass


def normalize_base_url(value: str) -> str:
    candidate = value.strip().rstrip("/")
    parsed = urlsplit(candidate)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise DirectoryError("Base URL must be an absolute http:// or https:// URL")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise DirectoryError("Base URL must not contain credentials, a query, or a fragment")
    return candidate


class SkillDirectoryClient:
    def __init__(self, credentials: dict[str, Any], timeout: float = 60.0):
        self.base_url = normalize_base_url(str(credentials.get("base_url", "")))
        self.api_key = str(credentials.get("api_key", "")).strip()
        if not self.api_key:
            raise DirectoryError("API key is required")
        self.timeout = timeout

    def get(self, path: str) -> dict[str, Any]:
        return self._request("GET", path)

    def post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", path, json=payload)

    def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        try:
            with httpx.Client(timeout=self.timeout, trust_env=False) as client:
                response = client.request(
                    method,
                    f"{self.base_url}{path}",
                    headers={"X-API-Key": self.api_key},
                    **kwargs,
                )
        except httpx.HTTPError as exc:
            raise DirectoryError(f"Skill Directory request failed: {exc}") from exc

        try:
            payload = response.json()
        except ValueError as exc:
            raise DirectoryError(
                f"Skill Directory returned HTTP {response.status_code} with invalid JSON"
            ) from exc

        if response.is_error:
            error = payload.get("error") if isinstance(payload, dict) else None
            message = error.get("message") if isinstance(error, dict) else None
            raise DirectoryError(
                str(message or f"Skill Directory returned HTTP {response.status_code}")
            )
        if not isinstance(payload, dict):
            raise DirectoryError("Skill Directory returned an invalid JSON object")
        return payload
