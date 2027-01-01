"""Baked ARTEX image loading, GHCR pulls and image-label verification."""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from . import config as cfgmod
from .util import log, read_text, run

ARTEX_REPO = "BaaRai/ARTEX"
ARTEX_IMAGE_REPOS = (
    "artex",
    "artex-runner",
    "artex-worker",
    "artex-egress-proxy",
)
POSTGRES_TAG = "postgres:16-alpine"


def expected_artex_images(image_tag: str):
    return [f"ghcr.io/baarai/{repo}:{image_tag}" for repo in ARTEX_IMAGE_REPOS]


def image_exists(ref: str) -> bool:
    return run(["docker", "image", "inspect", ref], timeout=60).returncode == 0


def inspect_image(ref: str):
    p = run(["docker", "image", "inspect", ref], timeout=60)
    if p.returncode != 0:
        return None
    try:
        data = json.loads(p.stdout)
        return data[0] if isinstance(data, list) else data
    except Exception:
        return None


def image_labels(ref: str):
    info = inspect_image(ref)
    if not info:
        return {}
    labels = (info.get("Config") or {}).get("Labels") or {}
    return labels


def image_repo_digests(ref: str):
    info = inspect_image(ref)
    if not info:
        return []
    return info.get("RepoDigests") or []


def postgres_tag_image_id():
    info = inspect_image(POSTGRES_TAG)
    return info.get("Id", "") if info else ""


def load_baked_manifest():
    """Return the baked image manifest, or {} when it is absent."""
    path = cfgmod.appliance_dir() / "images" / "images.manifest.json"
    try:
        data = json.loads(read_text(path))
    except Exception:
        return {}
    if isinstance(data, dict) and isinstance(data.get("images"), dict):
        return data
    return {}


def verify_image_ids(manifest, image_tag=None, require_manifest=False):
    """Verify loaded image IDs against the baked manifest, when available."""
    errors = []
    entries = manifest.get("images", {}) if manifest else {}
    if not entries:
        if require_manifest:
            errors.append("baked image manifest is missing or has no image entries")
        return errors
    for ref, expected in entries.items():
        if image_tag and ref.startswith("ghcr.io/baarai/") and not ref.endswith(":" + image_tag):
            continue
        info = inspect_image(ref)
        got = info.get("Id", "") if info else ""
        expected_id = expected.get("id", "") if isinstance(expected, dict) else ""
        if not expected_id:
            errors.append(f"baked image manifest has no image ID for {ref}")
            continue
        if not got:
            errors.append(f"image missing after load: {ref}")
        elif expected_id and got != expected_id:
            errors.append(f"image ID mismatch for {ref}: got {got}, expected {expected_id}")
    return errors


def load_baked_images(image_tag: str, force=False):
    """Load the baked image tarball when the required images are not present."""
    tar = cfgmod.baked_images_tar()
    needed = expected_artex_images(image_tag) + [POSTGRES_TAG]
    if not force and all(image_exists(ref) for ref in needed):
        log("baked ARTEX images already loaded")
    else:
        if not tar.is_file():
            log(f"baked image archive not found: {tar}", "ERROR")
            return False
        log(f"loading baked ARTEX images from {tar} (this can take a few minutes)")
        p = run(["docker", "load", "-i", str(tar)], timeout=3600)
        if p.returncode != 0:
            log(f"docker load failed: {p.stderr.strip()[:1000]}", "ERROR")
            return False
        missing = [ref for ref in needed if not image_exists(ref)]
        if missing:
            log(f"baked images missing after load: {', '.join(missing)}", "ERROR")
            return False
    manifest = load_baked_manifest()
    label_errors = verify_artex_image_labels(image_tag, require_repo_digest=False)
    label_errors += verify_image_ids(manifest, image_tag, require_manifest=True)
    if label_errors:
        log("baked image verification failed: " + "; ".join(label_errors), "ERROR")
        return False
    log("baked ARTEX images loaded")
    return True


def extract_postgres_image(compose_text: str) -> str | None:
    # Find the postgres service image. Upstream pins a digest.
    for m in re.finditer(r"^\s{2}postgres:\s*$", compose_text, re.M):
        tail = compose_text[m.end() :]
        # service block ends at the next two-space service key
        end = re.search(r"^\s{2}[A-Za-z0-9_-]+:\s*$", tail, re.M)
        block = tail[: end.start()] if end else tail
        im = re.search(r"^\s+image:\s*['\"]?([^'\"\s#]+)", block, re.M)
        if im:
            return im.group(1)
    return None


def pull_images(image_tag: str, compose_text: str | None = None):
    """Pull the four ARTEX images and the compose-pinned PostgreSQL image."""
    errors = []
    for repo in ARTEX_IMAGE_REPOS:
        ref = f"ghcr.io/baarai/{repo}:{image_tag}"
        log(f"pulling {ref}")
        p = run(["docker", "pull", "--platform", "linux/amd64", ref], timeout=3600)
        if p.returncode != 0:
            errors.append(f"pull failed for {ref}: {p.stderr.strip()[-500:]}")
    pg_ref = extract_postgres_image(compose_text or "") if compose_text else None
    if not pg_ref:
        pg_ref = "postgres:16-alpine@sha256:e7642ac3e515e24afb33f63eb6a21f3326e4c0ae6110129f5ef206ee48502c93"
    log(f"pulling {pg_ref}")
    p = run(["docker", "pull", "--platform", "linux/amd64", pg_ref], timeout=1800)
    if p.returncode != 0:
        errors.append(f"pull failed for {pg_ref}: {p.stderr.strip()[-500:]}")
    else:
        # Make the overlay's tag point at the compose-pinned digest image.
        digest = pg_ref.split("@", 1)[1] if "@" in pg_ref else None
        info = inspect_image(pg_ref)
        if info:
            image_id = info.get("Id", "")
            p2 = run(["docker", "tag", image_id, POSTGRES_TAG], timeout=60)
            if p2.returncode != 0:
                errors.append(f"tag failed for {POSTGRES_TAG}: {p2.stderr.strip()[-300:]}")
            elif digest:
                digests = image_repo_digests(POSTGRES_TAG)
                if not any(digest in d for d in digests):
                    errors.append(f"postgres tag {POSTGRES_TAG} does not resolve to pinned digest {digest}")
        else:
            errors.append(f"postgres image not found after pull: {pg_ref}")
    if errors:
        return False, "; ".join(errors)
    return True, "images pulled"


def _normalize_version(v: str) -> str:
    return str(v).strip().lstrip("v")


def verify_artex_image_labels(image_tag: str, require_repo_digest: bool = True):
    errors = []
    expected = _normalize_version(image_tag)
    for repo in ARTEX_IMAGE_REPOS:
        ref = f"ghcr.io/baarai/{repo}:{image_tag}"
        labels = image_labels(ref)
        if not labels:
            errors.append(f"missing image or labels: {ref}")
            continue
        ver = labels.get("org.opencontainers.image.version", "")
        rev = labels.get("org.opencontainers.image.revision", "")
        source = labels.get("org.opencontainers.image.source", "")
        title = labels.get("org.opencontainers.image.title", "")
        if _normalize_version(ver) != expected:
            errors.append(f"{ref}: image version label is {ver!r}, expected {expected!r}")
        if not rev or not re.match(r"^[0-9a-f]{40}$", rev):
            errors.append(f"{ref}: image revision label is missing or not a git commit")
        if source != f"https://github.com/{ARTEX_REPO}":
            errors.append(f"{ref}: image source label is {source!r}, expected https://github.com/{ARTEX_REPO}")
        if "artex" not in title.lower():
            errors.append(f"{ref}: image title label does not identify ARTEX")
        digests = image_repo_digests(ref)
        if digests:
            if not any(d.startswith("ghcr.io/baarai/") for d in digests):
                errors.append(f"{ref}: repo digest is not from ghcr.io/baarai")
        elif require_repo_digest:
            errors.append(f"{ref}: no GHCR repo digest recorded")
    return errors


def verify_postgres_image(pg_ref: str | None = None):
    errors = []
    if pg_ref and "@" in pg_ref:
        digest = pg_ref.split("@", 1)[1]
        info = inspect_image(pg_ref)
        if info is None:
            # After tag, the digest may only appear in RepoDigests.
            digests = image_repo_digests(POSTGRES_TAG)
            if not digests or not any(digest in d for d in digests):
                errors.append(f"postgres digest {digest} not present")
        else:
            digests = info.get("RepoDigests") or []
            if not digests or not any(digest in d for d in digests):
                errors.append(f"postgres digest mismatch: {digests}")
    elif not image_exists(POSTGRES_TAG):
        errors.append(f"postgres image {POSTGRES_TAG} not present")
    return errors


def verify_images(image_tag: str, compose_text: str, require_repo_digest: bool = True):
    errors = verify_artex_image_labels(image_tag, require_repo_digest=require_repo_digest)
    errors += verify_postgres_image(extract_postgres_image(compose_text))
    return errors


def save_images(out_tar_gz, image_tag: str):
    """Save the appliance image set as a gzip-compressed docker archive."""
    refs = expected_artex_images(image_tag) + [POSTGRES_TAG]
    cmd = ["docker", "save", "--platform", "linux/amd64"] + refs
    out = Path(out_tar_gz)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("wb") as fh:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        gzip_proc = subprocess.Popen(["gzip", "-1"], stdin=proc.stdout, stdout=fh)
        proc.stdout.close()
        gzip_proc.communicate()
        err = proc.stderr.read().decode(errors="replace")
        rc = proc.wait()
        gzip_proc.wait()
    if rc != 0:
        raise RuntimeError(f"docker save failed: {err[-1000:]}")
    return out
