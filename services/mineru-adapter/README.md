# MinerU Adapter

This FastAPI service places a bounded, authenticated API in front of a self-hosted MinerU API.

It validates PDF signatures, file size, and page count; normalizes deterministic Markdown formatting; supports synchronous and asynchronous jobs; and optionally rewrites extracted image references through a separate image uploader.

## Required environment

| Variable | Purpose |
| --- | --- |
| `MINERU_TOOL_API_KEY` | Random API key with at least 32 characters |
| `MINERU_BASE_URL` | Internal MinerU API URL, normally `http://mineru-engine:8000` |
| `MAX_PDF_BYTES` | Maximum input size, default 15 MiB |
| `MAX_PDF_PAGES` | Maximum input pages, default 10 |
| `MAX_MARKDOWN_CHARS` | Maximum Markdown response size |

The service exposes no host port in the root Compose file. Dify reaches it as `http://mineru-adapter:8080` on the shared Docker network.

## API

- `GET /v1/health`: adapter and MinerU health
- `POST /v1/parse`: synchronous JSON result
- `POST /v1/jobs`: asynchronous task submission
- `GET /v1/jobs/{job_id}`: asynchronous status/result
- `/dify/*`: plain-text endpoints intended for OpenAPI custom tools

All `/v1/*` and `/dify/*` endpoints require `X-API-Key`. `/healthz` is an unauthenticated container health endpoint and returns no configuration or document data.

## Optional image uploader

Set `IMAGE_UPLOAD_ENABLED=true` only when a compatible internal uploader exists. The adapter uses:

- `POST /api/upload`, multipart fields `file` and `relative_path`, header `X-Upload-Key`
- JSON response `{"image":{"stored_path":"...","url":"..."}}`
- `DELETE /api/images?stored_path=...`, header `X-Upload-Key`, for rollback

Keep the uploader on a private network and validate paths independently. The adapter never accepts its URL from a Dify end user.
