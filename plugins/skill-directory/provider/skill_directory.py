from typing import Any

from client import DirectoryError, SkillDirectoryClient
from dify_plugin import ToolProvider
from dify_plugin.errors.tool import ToolProviderCredentialValidationError


class SkillDirectoryProvider(ToolProvider):
    def _validate_credentials(self, credentials: dict[str, Any]) -> None:
        try:
            payload = SkillDirectoryClient(credentials).get("/v1/health")
            if payload.get("ok") is not True:
                raise DirectoryError("Skill Directory is not healthy")
        except Exception as exc:
            raise ToolProviderCredentialValidationError(str(exc)) from exc
