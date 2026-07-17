# Skill Directory

This read-only FastAPI service scans local directories and ZIP packages containing `SKILL.md`. It exposes bounded list, open, search, read, and context operations for Dify.

The service distinguishes three declared skill types:

| Type | Intended behavior |
| --- | --- |
| `knowledge` | Retrieve evidence and answer only from read content |
| `workflow` | Return procedural instructions; a separate Dify workflow owns permission checks and actions |
| `hybrid` | Route informational requests to content and action requests to controlled workflow tools |

`POST /v1/context` is the primary path. It performs deterministic routing and text retrieval with zero model calls, then returns prompt-ready context and source metadata. The service does not execute scripts from skill packages.

## Required environment

| Variable | Purpose |
| --- | --- |
| `SKILL_DIRECTORY_API_KEY` | Random API key with at least 32 characters |
| `SKILLS_ROOT` | Absolute container path containing skill directories or ZIP files |

The root Compose file mounts `SKILLS_HOST_PATH` at `/skills` read-only and exposes no host port. Dify reaches the service as `http://skill-directory:8080` on the shared Docker network.

## Package format

```text
my-skill/
├── SKILL.md
└── references/
    └── guide.md
```

Recommended front matter:

```yaml
---
name: my-skill
description: What requests this skill handles.
version: 1.0.0
skill_type: knowledge
tags: [example, guide]
---
```

Only safe relative paths are accepted. ZIP traversal, symlinks, excessive compression ratios, oversized entries, and binary reads are rejected or excluded.
