#!/usr/bin/env python3
"""Build an offline ARTEX appliance update bundle (tar.gz)."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import tarfile
import time
from pathlib import Path


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _exclude_appliance_images(ti):
    parts = ti.name.split("/")
    if "images" in parts[1:]:
        return None
    if "__pycache__" in parts or ti.name.endswith((".pyc", ".pyo")):
        return None
    return ti


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True)
    parser.add_argument("--work", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--version", default="1.0.0")
    parser.add_argument("--artex-version", default="0.7.3")
    args = parser.parse_args()

    root = Path(args.root)
    appliance = root / "appliance"
    work = Path(args.work)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    images_tar = work / "images.tar.gz"
    baked_manifest = work / "baked-images.json"
    if not images_tar.is_file():
        raise SystemExit(f"missing baked image archive: {images_tar}")
    if not baked_manifest.is_file():
        raise SystemExit(f"missing baked image manifest: {baked_manifest}")

    baked = json.loads(baked_manifest.read_text(encoding="utf-8"))
    image_tag = baked.get("image_tag", args.artex_version)
    artex_tag = baked.get("artex_tag", "v" + image_tag)
    postgres_id = (baked.get("images", {}).get("postgres:16-alpine", {}) or {}).get("id", "")

    stage = work / "bundle-stage"
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)

    compose = appliance / "compose" / "docker-compose.ghcr.yml"
    env_example = appliance / "env" / "artex.env.example"
    shutil.copy2(compose, stage / "docker-compose.ghcr.yml")
    shutil.copy2(env_example, stage / ".env.example")
    shutil.copy2(images_tar, stage / "images.tar.gz")

    appliance_archive = stage / "appliance.tar.gz"
    with tarfile.open(appliance_archive, "w:gz", compresslevel=1) as tf:
        tf.add(appliance, arcname="appliance", filter=_exclude_appliance_images)

    manifest = {
        "schema_version": 1,
        "appliance_version": args.version,
        "artex_version": image_tag,
        "artex_tag": artex_tag,
        "image_tag": image_tag,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "compose_sha256": sha256(stage / "docker-compose.ghcr.yml"),
        "images_tar_sha256": sha256(stage / "images.tar.gz"),
        "postgres_image_id": postgres_id,
        "images": baked.get("images", {}),
    }
    manifest_path = stage / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    # SHA256SUMS covers every file in the bundle, including manifest.json.
    sum_lines = []
    for path in sorted(stage.iterdir(), key=lambda p: p.name):
        if path.is_file() and path.name != "SHA256SUMS":
            sum_lines.append(f"{sha256(path)}  {path.name}")
    (stage / "SHA256SUMS").write_text("\n".join(sum_lines) + "\n", encoding="utf-8")

    bundle_name = f"artex-appliance-update-{args.version}-artex-{image_tag}.tar.gz"
    bundle = out / bundle_name
    order = [
        "manifest.json",
        "SHA256SUMS",
        "docker-compose.ghcr.yml",
        ".env.example",
        "appliance.tar.gz",
        "images.tar.gz",
    ]
    print(f"Creating offline bundle {bundle} (this can take a few minutes)...")
    with tarfile.open(bundle, "w:gz", compresslevel=1) as tf:
        for name in order:
            tf.add(stage / name, arcname=name)
    print(f"Bundle: {bundle} ({bundle.stat().st_size} bytes)")

    sums = out / "SHA256SUMS"
    lines = []
    if sums.is_file():
        lines = [ln for ln in sums.read_text(encoding="utf-8").splitlines() if ln.strip()]
    lines = [ln for ln in lines if not ln.endswith("  " + bundle_name)]
    lines.append(f"{sha256(bundle)}  {bundle_name}")
    sums.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Checksums: {sums}")


if __name__ == "__main__":
    main()
