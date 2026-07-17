from __future__ import annotations

from collections.abc import Generator
from typing import Any

from client import SkillDirectoryClient
from dify_plugin import Tool
from dify_plugin.entities.tool import ToolInvokeMessage


class OpenSkillTool(Tool):
    def _invoke(
        self, tool_parameters: dict[str, Any]
    ) -> Generator[ToolInvokeMessage, None, None]:
        skill = str(tool_parameters.get("skill") or "").strip()
        if not skill:
            raise ValueError("skill is required")
        payload = SkillDirectoryClient(self.runtime.credentials).post(
            "/v1/open",
            {
                "skill": skill,
                "max_lines": int(tool_parameters.get("max_lines") or 300),
            },
        )
        skill_meta = payload.get("skill") or {}
        instructions = payload.get("instructions") or {}
        content = instructions.get("content")
        if not isinstance(content, str):
            raise ValueError("Skill Directory response did not include instructions")
        yield self.create_variable_message("instructions", content)
        yield self.create_variable_message(
            "skill_type", str(skill_meta.get("skill_type") or "")
        )
        yield self.create_json_message(payload)
        yield self.create_text_message(content)
