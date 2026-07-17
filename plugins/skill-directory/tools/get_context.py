from __future__ import annotations

import json
from collections.abc import Generator
from typing import Any

from client import SkillDirectoryClient
from dify_plugin import Tool
from dify_plugin.entities.tool import ToolInvokeMessage


class GetContextTool(Tool):
    def _invoke(
        self, tool_parameters: dict[str, Any]
    ) -> Generator[ToolInvokeMessage, None, None]:
        query = str(tool_parameters.get("query") or "").strip()
        if not query:
            raise ValueError("query is required")
        skill = str(tool_parameters.get("skill") or "").strip() or None
        request = {
            "query": query,
            "skill": skill,
            "max_chars": int(tool_parameters.get("max_chars") or 16000),
            "max_sources": int(tool_parameters.get("max_sources") or 8),
            "max_skills": int(tool_parameters.get("max_skills") or 2),
        }
        payload = SkillDirectoryClient(self.runtime.credentials).post(
            "/v1/context", request
        )
        context = payload.get("context")
        if not isinstance(context, str):
            raise ValueError("Skill Directory response did not include context")

        selected_skills = payload.get("selected_skills") or []
        sources = payload.get("sources") or []
        yield self.create_variable_message("context", context)
        yield self.create_variable_message(
            "sufficient_context", bool(payload.get("sufficient_context"))
        )
        yield self.create_variable_message(
            "retrieval_mode", str(payload.get("retrieval_mode") or "")
        )
        yield self.create_variable_message(
            "retrieval_model_calls", int(payload.get("retrieval_model_calls") or 0)
        )
        yield self.create_variable_message(
            "selected_skills_json",
            json.dumps(selected_skills, ensure_ascii=False),
        )
        yield self.create_variable_message(
            "sources_json", json.dumps(sources, ensure_ascii=False)
        )
        yield self.create_json_message(payload)
        yield self.create_text_message(context)
