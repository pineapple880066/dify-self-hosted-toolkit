from __future__ import annotations

from collections.abc import Generator
from pathlib import Path
from typing import Any

from client import MineruAdapterClient
from dify_plugin import Tool
from dify_plugin.entities.tool import ToolInvokeMessage


def _markdown_filename(filename: str) -> str:
    stem = Path(filename).stem.strip() or "document"
    return f"{stem}.md"


class PdfToMarkdownTool(Tool):
    def _invoke(
        self, tool_parameters: dict[str, Any]
    ) -> Generator[ToolInvokeMessage, None, None]:
        uploaded_file = tool_parameters.get("file")
        if uploaded_file is None:
            raise ValueError("A PDF file is required")

        filename = str(getattr(uploaded_file, "filename", "document.pdf"))
        content = getattr(uploaded_file, "blob", None)
        if not isinstance(content, bytes) or not content:
            raise ValueError("Dify did not provide readable file content")

        payload = MineruAdapterClient(self.runtime.credentials).parse_pdf(
            filename=filename,
            content=content,
            parse_method=str(tool_parameters.get("parse_method") or "auto"),
            language=str(tool_parameters.get("language") or "ch"),
            formula_enable=bool(tool_parameters.get("formula_enable", False)),
            table_enable=bool(tool_parameters.get("table_enable", True)),
        )
        markdown = payload.get("markdown")
        if not isinstance(markdown, str):
            raise ValueError("MinerU adapter response did not include Markdown")

        output_filename = _markdown_filename(str(payload.get("filename") or filename))
        pages = int(payload.get("pages") or 0)
        images_uploaded = int(payload.get("images_uploaded") or 0)

        yield self.create_variable_message("markdown", markdown)
        yield self.create_variable_message("filename", output_filename)
        yield self.create_variable_message("pages", pages)
        yield self.create_variable_message("images_uploaded", images_uploaded)
        yield self.create_variable_message(
            "job_id", str(payload.get("job_id") or "")
        )
        yield self.create_json_message(
            {
                "ok": True,
                "filename": output_filename,
                "pages": pages,
                "markdown_chars": len(markdown),
                "images_uploaded": images_uploaded,
                "job_id": payload.get("job_id"),
            }
        )
        yield self.create_blob_message(
            markdown.encode("utf-8"),
            meta={"filename": output_filename, "mime_type": "text/markdown"},
        )
        yield self.create_text_message(markdown)
