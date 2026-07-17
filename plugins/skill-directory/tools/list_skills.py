from __future__ import annotations

import json
from collections.abc import Generator
from typing import Any

from client import SkillDirectoryClient
from dify_plugin import Tool
from dify_plugin.entities.tool import ToolInvokeMessage


class ListSkillsTool(Tool):
    def _invoke(
        self, tool_parameters: dict[str, Any]
    ) -> Generator[ToolInvokeMessage, None, None]:
        del tool_parameters
        payload = SkillDirectoryClient(self.runtime.credentials).get("/v1/skills")
        skills = payload.get("skills") or []
        skills_json = json.dumps(skills, ensure_ascii=False, indent=2)
        yield self.create_variable_message("skills_json", skills_json)
        yield self.create_variable_message("skill_count", len(skills))
        yield self.create_json_message(payload)
        yield self.create_text_message(skills_json)
