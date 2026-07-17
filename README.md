# Dify Self-Hosted Toolkit

Reusable, self-hosted integrations for Dify:

- a guarded MinerU PDF-to-Markdown HTTP adapter
- a typed, read-only `SKILL.md` directory service
- two native Dify tool plugins that accept normal workflow variables and files
- OpenAPI schemas for Dify Custom Tools when native plugins are unavailable

[中文说明](README.zh-CN.md)

This is an independent community project. It contains no company data, private configuration, model weights, or bundled MinerU source.

## Components

| Path | Purpose |
| --- | --- |
| `services/mineru-adapter` | Authenticated PDF validation, MinerU forwarding, job handling, Markdown normalization, optional image URL rewriting |
| `services/skill-directory` | Safe directory/ZIP discovery, typed skill policies, deterministic search and prompt-ready context |
| `plugins/mineru-adapter` | Native Dify file-input plugin that returns text, variables, and a `.md` file |
| `plugins/skill-directory` | Native Dify tools for context, catalog, open, search, and bounded reads |
| `openapi` | Equivalent Custom Tool schemas |
| `examples/skills` | Fictional, non-sensitive example skill |

## Request flow

```text
Dify workflow
  ├─ MinerU plugin ──> mineru-adapter ──> MinerU API/model
  └─ Skill plugin  ──> skill-directory ──> read-only SKILL.md mount
```

The HTTP services expose no host ports in the provided Compose file. Dify reaches them through an existing external Docker network.

## Requirements

- Docker Engine with Compose v2
- an existing self-hosted Dify Docker network
- Python 3.12 for local development
- approximately 25 GiB free disk for the CPU MinerU image, models, and working data
- at least 8 GiB memory recommended for the included CPU MinerU profile

The included MinerU runtime is CPU-oriented and intentionally limits concurrency to one conversion. Production GPU deployment and multi-worker scheduling are outside this repository's default profile.

## Quick start

1. Create local configuration:

```bash
cp .env.example .env
docker network ls --format '{{.Name}}'
openssl rand -hex 32
openssl rand -hex 32
```

Put the Dify network name and the two independently generated keys into `.env`. Never commit that file.

2. Build the services:

```bash
docker compose build mineru-engine mineru-adapter skill-directory
```

3. Download MinerU pipeline models into the named Docker volume:

```bash
docker compose run --rm --no-deps \
  -e MINERU_MODEL_SOURCE=modelscope \
  --entrypoint mineru-models-download \
  mineru-engine -s modelscope -m pipeline
```

Use `huggingface` in both places instead of `modelscope` when appropriate for your environment. Model downloads are governed by the upstream project and model licenses.

4. Start the services:

```bash
docker compose up -d
docker compose ps
```

To run only the directory service:

```bash
docker compose up -d skill-directory
```

## Install the native plugins

Install the current [Dify CLI](https://docs.dify.ai/en/develop-plugin/getting-started/cli), then package both plugins:

```bash
DIFY_PLUGIN_CLI=/path/to/dify ./scripts/package-plugins.sh
```

The packages and `SHA256SUMS` are written to `dist/`.

In Dify:

1. Open **Plugins**.
2. Select **Install Plugin > Via Local File**.
3. Install each `.difypkg`.
4. Configure the MinerU provider with `http://mineru-adapter:8080` and `MINERU_TOOL_API_KEY`.
5. Configure the Skill Directory provider with `http://skill-directory:8080` and `SKILL_DIRECTORY_API_KEY`.

The MinerU tool accepts a Dify `file` variable directly. The primary directory tool is `get_skill_context`; put it before one normal LLM node and pass the complete user request as `query`.

Self-hosted Dify may reject unsigned local packages when signature verification is enabled. Review the source and Dify's [local plugin guidance](https://docs.dify.ai/en/develop-plugin/publishing/marketplace-listing/release-by-file) before changing that operator-controlled setting.

## OpenAPI fallback

Import one of these under **Tools > Custom Tools** and configure `X-API-Key` authentication:

- `openapi/dify-mineru-pdf-to-markdown.yaml`
- `openapi/dify-skill-directory-tool.yaml`
- `openapi/dify-skill-context-fast.yaml`

Native plugins are preferred for PDF upload because Dify can pass the file object directly. The asynchronous OpenAPI endpoints remain useful for explicit submit/status/result workflows.

## Skill types

Declare `skill_type` in `SKILL.md` front matter:

- `knowledge`: retrieve and answer from source content
- `workflow`: return procedures; Dify owns authorization and tool execution
- `hybrid`: combine information retrieval with controlled workflow instructions

The directory service performs no LLM calls and executes no scripts. Authorization remains a separate Dify workflow concern and should run before protected content retrieval or actions.

## Development

Run tests in isolated environments because the two services intentionally pin different FastAPI versions:

```bash
python3.12 -m venv /tmp/mineru-adapter-venv
/tmp/mineru-adapter-venv/bin/pip install -r services/mineru-adapter/requirements-dev.txt ruff==0.12.8
PYTHONPATH=services/mineru-adapter /tmp/mineru-adapter-venv/bin/pytest services/mineru-adapter/tests

python3.12 -m venv /tmp/skill-directory-venv
/tmp/skill-directory-venv/bin/pip install -r services/skill-directory/requirements-dev.txt
PYTHONPATH=services/skill-directory /tmp/skill-directory-venv/bin/pytest services/skill-directory/tests
```

Metadata and disclosure checks:

```bash
python -m pytest tests
./scripts/check-secrets.sh
```

## Security and licenses

Read [SECURITY.md](SECURITY.md) before deployment. The original code in this repository is Apache-2.0. MinerU and all downloaded models and dependencies retain their own licenses and are not relicensed by this project; see [NOTICE](NOTICE).
