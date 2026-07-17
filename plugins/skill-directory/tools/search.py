from __future__ import annotations

import json
from collections.abc import Generator
from typing import Any

from client import SkillDirectoryClient
from dify_plugin import Tool
from dify_plugin.entities.tool import ToolInvokeMessage


class SearchTool(Tool):
    def _invoke(
        self, tool_parameters: dict[str, Any]
    ) -> Generator[ToolInvokeMessage, None, None]:
        query = str(tool_parameters.get("query") or "").strip()
        if not query:
            raise ValueError("query is required")
        skill = str(tool_parameters.get("skill") or "").strip() or None
        payload = SkillDirectoryClient(self.runtime.credentials).post(
            "/v1/search",
            {
                "query": query,
                "skill": skill,
                "limit": int(tool_parameters.get("limit") or 10),
            },
        )
        matches = payload.get("matches") or payload.get("results") or []
        matches_json = json.dumps(matches, ensure_ascii=False, indent=2)
        yield self.create_variable_message("matches_json", matches_json)
        yield self.create_variable_message("match_count", len(matches))
        yield self.create_json_message(payload)
        yield self.create_text_message(matches_json)
