#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CLI="${DIFY_PLUGIN_CLI:-${1:-dify}}"
DIST_DIR="${DIST_DIR:-$ROOT_DIR/dist}"

if ! command -v "$CLI" >/dev/null 2>&1; then
  echo "ERROR: Dify CLI not found: $CLI" >&2
  echo "Set DIFY_PLUGIN_CLI or pass the executable path as the first argument." >&2
  exit 1
fi

mkdir -p "$DIST_DIR"

"$CLI" plugin package "$ROOT_DIR/plugins/mineru-adapter" \
  -o "$DIST_DIR/mineru-pdf-markdown-0.1.0.difypkg"
"$CLI" plugin package "$ROOT_DIR/plugins/skill-directory" \
  -o "$DIST_DIR/skill-directory-0.1.0.difypkg"

if command -v shasum >/dev/null 2>&1; then
  (cd "$DIST_DIR" && shasum -a 256 ./*.difypkg > SHA256SUMS)
else
  (cd "$DIST_DIR" && sha256sum ./*.difypkg > SHA256SUMS)
fi

echo "Packages written to $DIST_DIR"
