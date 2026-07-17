#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PATTERN='(-----BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY-----|AKIA[0-9A-Z]{16}|github_pat_[A-Za-z0-9_]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|xox[baprs]-[A-Za-z0-9-]{20,}|sk-[A-Za-z0-9]{32,}|[a-z]+://[^/[:space:]]+:[^@[:space:]]+@|https?://(10\.[0-9]|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.))'

if rg -n --hidden --glob '!.git/**' --glob '!dist/**' --glob '!*.lock' \
  --pcre2 "$PATTERN" "$ROOT_DIR"; then
  echo "ERROR: possible secret or literal private-network URL found" >&2
  exit 1
fi

echo "No high-confidence secret patterns found."
