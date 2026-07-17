from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

import httpx


class AdapterError(RuntimeError):
    pass


def normalize_base_url(value: str) -> str:
    candidate = value.strip().rstrip("/")
    parsed = urlsplit(candidate)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise AdapterError("Base URL must be an absolute http:// or https:// URL")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise AdapterError("Base URL must not contain credentials, a query, or a fragment")
    return candidate


class MineruAdapterClient:
    def __init__(self, credentials: dict[str, Any], timeout: float = 540.0):
        self.base_url = normalize_base_url(str(credentials.get("base_url", "")))
        self.api_key = str(credentials.get("api_key", "")).strip()
        if not self.api_key:
            raise AdapterError("API key is required")
        self.timeout = timeout

    def health(self) -> dict[str, Any]:
        return self._request_json("GET", "/v1/health", timeout=30.0)

    def parse_pdf(
        self,
        *,
        filename: str,
        content: bytes,
        parse_method: str,
        language: str,
        formula_enable: bool,
        table_enable: bool,
    ) -> dict[str, Any]:
        return self._request_json(
            "POST",
            "/v1/parse",
            files={"file": (filename, content, "application/pdf")},
            data={
                "parse_method": parse_method,
                "language": language,
                "formula_enable": str(formula_enable).lower(),
                "table_enable": str(table_enable).lower(),
            },
            timeout=self.timeout,
        )

    def _request_json(
        self,
        method: str,
        path: str,
        *,
        timeout: float,
        **kwargs: Any,
    ) -> dict[str, Any]:
        try:
            with httpx.Client(timeout=timeout, trust_env=False) as client:
                response = client.request(
                    method,
                    f"{self.base_url}{path}",
                    headers={"X-API-Key": self.api_key},
                    **kwargs,
                )
        except httpx.HTTPError as exc:
            raise AdapterError(f"MinerU adapter request failed: {exc}") from exc

        try:
            payload = response.json()
        except ValueError as exc:
            raise AdapterError(
                f"MinerU adapter returned HTTP {response.status_code} with invalid JSON"
            ) from exc

        if response.is_error:
            error = payload.get("error") if isinstance(payload, dict) else None
            message = error.get("message") if isinstance(error, dict) else None
            raise AdapterError(
                str(message or f"MinerU adapter returned HTTP {response.status_code}")
            )
        if not isinstance(payload, dict):
            raise AdapterError("MinerU adapter returned an invalid JSON object")
        return payload
