from typing import Any

from client import AdapterError, MineruAdapterClient
from dify_plugin import ToolProvider
from dify_plugin.errors.tool import ToolProviderCredentialValidationError


class MineruAdapterProvider(ToolProvider):
    def _validate_credentials(self, credentials: dict[str, Any]) -> None:
        try:
            payload = MineruAdapterClient(credentials).health()
            if payload.get("ok") is not True:
                raise AdapterError("MinerU adapter or upstream MinerU is not healthy")
        except Exception as exc:
            raise ToolProviderCredentialValidationError(str(exc)) from exc
