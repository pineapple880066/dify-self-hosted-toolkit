from __future__ import annotations

from collections.abc import Generator
from typing import Any

from client import SkillDirectoryClient
from dify_plugin import Tool
from dify_plugin.entities.tool import ToolInvokeMessage


class ReadFileTool(Tool):
    def _invoke(
        self, tool_parameters: dict[str, Any]
    ) -> Generator[ToolInvokeMessage, None, None]:
        skill = str(tool_parameters.get("skill") or "").strip()
        path = str(tool_parameters.get("path") or "SKILL.md").strip()
        if not skill or not path:
            raise ValueError("skill and path are required")
        payload = SkillDirectoryClient(self.runtime.credentials).post(
            "/v1/read",
            {
                "skill": skill,
                "path": path,
                "start_line": int(tool_parameters.get("start_line") or 1),
                "max_lines": int(tool_parameters.get("max_lines") or 200),
            },
        )
        content = payload.get("content")
        if not isinstance(content, str):
            raise ValueError("Skill Directory response did not include file content")
        yield self.create_variable_message("content", content)
        yield self.create_variable_message("path", str(payload.get("path") or path))
        yield self.create_json_message(payload)
        yield self.create_text_message(content)
