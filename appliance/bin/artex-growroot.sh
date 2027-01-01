#!/usr/bin/env bash
# Grow the root partition/filesystem if the virtual disk was expanded.
set -euo pipefail

ROOT_SRC="$(findmnt -n -o SOURCE / 2>/dev/null || true)"
if [ -z "$ROOT_SRC" ]; then
  echo "artex-growroot: cannot find root source"
  exit 0
fi

DISK_NAME="$(lsblk -no PKNAME "$ROOT_SRC" 2>/dev/null | head -n1 || true)"
if [ -z "$DISK_NAME" ]; then
  echo "artex-growroot: root source $ROOT_SRC is not on a partitioned disk"
  exit 0
fi

DISK="/dev/$DISK_NAME"
PARTNUM="$(printf '%s' "$ROOT_SRC" | grep -oE '[0-9]+$' || true)"
if [ -z "$PARTNUM" ]; then
  echo "artex-growroot: cannot determine root partition number for $ROOT_SRC"
  exit 0
fi

if command -v sgdisk >/dev/null 2>&1; then
  sgdisk -e "$DISK" >/dev/null 2>&1 || true
fi

if command -v growpart >/dev/null 2>&1; then
  growpart "$DISK" "$PARTNUM" >/dev/null 2>&1 || true
else
  echo "artex-growroot: growpart not installed; skipping partition growth"
  exit 0
fi

if command -v resize2fs >/dev/null 2>&1; then
  resize2fs "$ROOT_SRC" >/dev/null 2>&1 || true
fi
echo "artex-growroot: checked root filesystem growth"
