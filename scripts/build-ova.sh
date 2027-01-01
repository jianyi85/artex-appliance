#!/usr/bin/env bash
# Build the ARTEX appliance OVA from the provisioned raw disk image.
# Run on the host (macOS/Linux) with qemu-img and Python 3 available.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
APPLIANCE_DIR="$ROOT_DIR/appliance"
WORK="$ROOT_DIR/build/work"
OUT="${ARTEX_OUT:-$ROOT_DIR/out}"
RAW="$WORK/artex-appliance.raw"
VMDK="$WORK/artex-appliance-disk1.vmdk"
VERSION="$(cat "$APPLIANCE_DIR/VERSION")"
ARTEX_VERSION="$(cat "$APPLIANCE_DIR/ARTEX_VERSION")"

QEMU_IMG="${QEMU_IMG:-}"
if [ -z "$QEMU_IMG" ]; then
  if command -v qemu-img >/dev/null 2>&1; then
    QEMU_IMG="$(command -v qemu-img)"
  elif [ -x /Applications/Docker.app/Contents/MacOS/qemu-img ]; then
    QEMU_IMG=/Applications/Docker.app/Contents/MacOS/qemu-img
  else
    echo "qemu-img not found; set QEMU_IMG or install qemu-utils" >&2
    exit 1
  fi
fi

if [ ! -f "$RAW" ]; then
  echo "provisioned raw image not found: $RAW" >&2
  echo "Run scripts/provision.sh inside the privileged linux/amd64 builder first." >&2
  exit 1
fi
mkdir -p "$OUT"
rm -f "$VMDK"

echo "Converting raw disk to streamOptimized VMDK (this can take a few minutes)..."
"$QEMU_IMG" convert -f raw -O vmdk \
  -o subformat=streamOptimized,adapter_type=lsilogic,compat6=on -c \
  "$RAW" "$VMDK"
"$QEMU_IMG" info "$VMDK" | sed -n '1,12p'

echo "Generating OVF, manifest, checksums and OVA..."
python3 "$ROOT_DIR/build/make-ova.py" \
  --appliance-dir "$APPLIANCE_DIR" \
  --work "$WORK" \
  --out "$OUT" \
  --disk-gb 100 \
  --version "$VERSION" \
  --artex-version "$ARTEX_VERSION"
