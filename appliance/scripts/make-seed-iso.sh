#!/usr/bin/env bash
# Build an OVF environment seed ISO for Proxmox VE or other hypervisors.
# Usage: make-seed-iso.sh [-o seed.iso] properties.env
# properties.env contains one artex.<property>=<value> per line.
set -euo pipefail

OUT="seed.iso"
while getopts ":o:h" opt; do
  case "$opt" in
    o) OUT="$OPTARG" ;;
    h) sed -n '2,5p' "$0"; exit 0 ;;
    *) echo "invalid option" >&2; exit 2 ;;
  esac
done
shift $((OPTIND - 1))
PROPS="${1:-}"
if [ -z "$PROPS" ] || [ ! -f "$PROPS" ]; then
  echo "usage: $0 [-o seed.iso] properties.env" >&2
  exit 2
fi

TMPDIR="$(mktemp -d)"
trap 'rm -rf "$TMPDIR"' EXIT
python3 - "$PROPS" "$TMPDIR/ovf-env.xml" <<'PY'
import sys
from pathlib import Path
from xml.sax.saxutils import quoteattr

props = {}
for raw in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines():
    line = raw.strip()
    if not line or line.startswith("#"):
        continue
    if "=" not in line:
        raise SystemExit(f"invalid property line (expected key=value): {line}")
    key, value = line.split("=", 1)
    key = key.strip()
    value = value.strip()
    if not key.startswith("artex."):
        raise SystemExit(f"property key must start with artex.: {key}")
    props[key] = value

out = [
    '<?xml version="1.0" encoding="UTF-8"?>',
    '<Environment xmlns="http://schemas.dmtf.org/ovf/environment/1"',
    '             xmlns:ovf="http://schemas.dmtf.org/ovf/environment/1">',
    '  <PropertySection>',
]
for key, value in props.items():
    out.append(f"    <Property ovf:key={quoteattr(key)} ovf:value={quoteattr(value)}/>")
out += ["  </PropertySection>", "</Environment>", ""]
Path(sys.argv[2]).write_text("\n".join(out), encoding="utf-8")
PY

if command -v genisoimage >/dev/null 2>&1; then
  genisoimage -quiet -V "OVF ENV" -o "$OUT" -J -R "$TMPDIR/ovf-env.xml"
elif command -v xorriso >/dev/null 2>&1; then
  xorriso -as mkisofs -quiet -V "OVF ENV" -o "$OUT" -J -R "$TMPDIR/ovf-env.xml"
elif command -v mkisofs >/dev/null 2>&1; then
  mkisofs -quiet -V "OVF ENV" -o "$OUT" -J -R "$TMPDIR/ovf-env.xml"
else
  echo "no ISO builder found (install genisoimage, xorriso or mkisofs)" >&2
  exit 1
fi
echo "seed ISO: $OUT"
