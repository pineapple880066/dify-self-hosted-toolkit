from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def load_yaml(path: Path) -> dict:
    with path.open(encoding="utf-8") as handle:
        value = yaml.safe_load(handle)
    assert isinstance(value, dict), path
    return value


def test_openapi_documents_have_unique_operation_ids() -> None:
    for path in sorted((ROOT / "openapi").glob("*.yaml")):
        document = load_yaml(path)
        assert document["openapi"].startswith("3.0")
        operation_ids: list[str] = []
        for path_item in document.get("paths", {}).values():
            for method in ("get", "post", "put", "patch", "delete"):
                operation = path_item.get(method)
                if operation:
                    operation_ids.append(operation["operationId"])
        assert operation_ids
        assert len(operation_ids) == len(set(operation_ids)), path


def test_plugin_manifests_and_sources_exist() -> None:
    for plugin_dir in sorted((ROOT / "plugins").iterdir()):
        if not plugin_dir.is_dir():
            continue
        manifest = load_yaml(plugin_dir / "manifest.yaml")
        assert manifest["type"] == "plugin"
        assert manifest["verified"] is False
        assets_dir = plugin_dir / "_assets"
        assert (assets_dir / manifest["icon"]).is_file()
        for provider_path in manifest["plugins"]["tools"]:
            provider_file = plugin_dir / provider_path
            provider = load_yaml(provider_file)
            assert (plugin_dir / provider["extra"]["python"]["source"]).is_file()
            assert (assets_dir / provider["identity"]["icon"]).is_file()
            for tool_path in provider["tools"]:
                tool_file = plugin_dir / tool_path
                tool = load_yaml(tool_file)
                assert (plugin_dir / tool["extra"]["python"]["source"]).is_file()


def test_local_artifacts_are_ignored() -> None:
    ignore_rules = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert ".env" in ignore_rules
    assert ".DS_Store" in ignore_rules
    assert "__pycache__/" in ignore_rules
    assert "*.py[cod]" in ignore_rules
    assert "dist/" in ignore_rules
