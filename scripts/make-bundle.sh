#!/usr/bin/env bash
# Build the offline update bundle from the baked image archive and appliance scripts.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
APPLIANCE_DIR="$ROOT_DIR/appliance"
WORK="$ROOT_DIR/build/work"
OUT="${ARTEX_OUT:-$ROOT_DIR/out}"
VERSION="$(cat "$APPLIANCE_DIR/VERSION")"
ARTEX_VERSION="$(cat "$APPLIANCE_DIR/ARTEX_VERSION")"

python3 "$ROOT_DIR/build/make-bundle.py" \
  --root "$ROOT_DIR" \
  --work "$WORK" \
  --out "$OUT" \
  --version "$VERSION" \
  --artex-version "$ARTEX_VERSION"
