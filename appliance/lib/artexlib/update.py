"""Online GHCR updates (primary) and offline update bundles (fallback)."""
from __future__ import annotations

import json
import hashlib
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import backup, compose, config as cfgmod, health, images
from .util import atomic_write, ensure_dir, log, read_text, run, sha256_file, timestamp

GITHUB_API_LATEST = "https://api.github.com/repos/BaaRai/ARTEX/releases/latest"
GITHUB_RAW = "https://raw.githubusercontent.com/BaaRai/ARTEX"
EXPECTED_SERVICES = ("postgres", "artex", "artex-runner", "artex-worker", "artex-egress-proxy")
REQUIRED_BUNDLE_FILES = (
    "manifest.json",
    "docker-compose.ghcr.yml",
    ".env.example",
    "appliance.tar.gz",
    "images.tar.gz",
)


def normalize_version(tag: str) -> str:
    return str(tag).strip().lstrip("v")


def version_key(v: str):
    m = re.match(r"^v?(\d+)\.(\d+)\.(\d+)(?:[-.]?(.*))?$", str(v).strip())
    if not m:
        return (0, 0, 0, "")
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(4) or "")


def _http_get(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": "artex-appliance/1.0", "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status, resp.read()


def fetch_latest_release():
    try:
        status, raw = _http_get(GITHUB_API_LATEST, timeout=30)
        if status != 200:
            return None, f"GitHub releases API returned {status}"
        data = json.loads(raw.decode("utf-8"))
        tag = data.get("tag_name")
        if not tag:
            return None, "GitHub releases API returned no tag"
        return {
            "tag": tag,
            "version": normalize_version(tag),
            "html_url": data.get("html_url", ""),
            "published_at": data.get("published_at", ""),
            "name": data.get("name", ""),
        }, None
    except Exception as e:
        return None, f"GitHub releases API request failed: {e}"


def fetch_raw(url, timeout=60):
    try:
        status, raw = _http_get(url, timeout=timeout)
        if status == 200:
            return raw.decode("utf-8"), None
        return None, f"HTTP {status} for {url}"
    except urllib.error.HTTPError as e:
        return None, f"HTTP {e.code} for {url}"
    except Exception as e:
        return None, f"request failed for {url}: {e}"


def fetch_compose_for_tag(tag: str):
    candidates = [tag]
    if not tag.startswith("v"):
        candidates.append("v" + tag)
    errors = []
    for candidate in candidates:
        url = f"{GITHUB_RAW}/{candidate}/docker-compose.ghcr.yml"
        text, err = fetch_raw(url)
        if text is not None:
            return text, candidate, None
        errors.append(err)
    return None, None, "; ".join(errors)


def fetch_env_example_for_tag(tag: str):
    candidates = [tag]
    if not tag.startswith("v"):
        candidates.append("v" + tag)
    for candidate in candidates:
        url = f"{GITHUB_RAW}/{candidate}/.env.example"
        text, err = fetch_raw(url)
        if text is not None:
            return text, None
    return "", None


def check_online():
    cfg = cfgmod.load_config() or dict(cfgmod.DEFAULT_CONFIG)
    current = normalize_version(cfg.get("image_tag", cfgmod.ARTEX_VERSION))
    latest, err = fetch_latest_release()
    if err:
        return {"ok": False, "error": err, "current": current}
    latest_ver = latest["version"]
    available = version_key(latest_ver) > version_key(current)
    return {
        "ok": True,
        "current": current,
        "latest": latest_ver,
        "latest_tag": latest["tag"],
        "html_url": latest["html_url"],
        "published_at": latest["published_at"],
        "update_available": available,
    }


def validate_compose_text(text: str):
    errors = []
    if not text or "services:" not in text:
        return ["compose file has no services section"]
    # required services
    for svc in EXPECTED_SERVICES:
        if not re.search(rf"^\s{{2}}{re.escape(svc)}:\s*$", text, re.M):
            errors.append(f"missing required service: {svc}")
    # image provenance
    for repo in ("artex", "artex-runner", "artex-worker", "artex-egress-proxy"):
        block = _service_block(text, repo)
        pat = (
            rf"^\s+image:\s*['\"]?ghcr\.io/baarai/{re.escape(repo)}"
            rf"(?::\$\{{ARTEX_IMAGE_TAG[^}}]*\}}|:[0-9A-Za-z._-]+)['\"]?\s*(?:#.*)?$"
        )
        if not block or not re.search(pat, block, re.M):
            errors.append(f"service image for {repo} is not from ghcr.io/baarai/{repo}")
    # postgres digest pin
    if not re.search(r"image:\s*['\"]?postgres:16-alpine@sha256:[0-9a-f]{64}", text):
        errors.append("postgres image is not digest-pinned (postgres:16-alpine@sha256:...)")
    # security settings
    if "no-new-privileges:true" not in text:
        errors.append("artex security_opt no-new-privileges:true is missing")
    if "/var/run/docker.sock" not in text:
        errors.append("runner Docker socket mount is missing")
    if not re.search(r"profiles:\s*\[\s*['\"]build-only['\"]\s*\]", text):
        errors.append("worker/egress-proxy build-only profile is missing")
    if not re.search(r"runner-net:\s*\n\s+internal:\s*true", text):
        errors.append("runner-net must be internal")
    if not re.search(r"capture-net:\s*\n\s+(?:name:[^\n]*\n\s+)?internal:\s*true", text):
        # upstream capture-net has name/driver/internal; accept internal anywhere in block
        m = re.search(r"^\s{2}capture-net:\s*\n((?:\s{4}.*\n)+)", text, re.M)
        if not m or "internal: true" not in m.group(1):
            errors.append("capture-net must be internal")
    # artex service must not be attached to egress-net
    block = _service_block(text, "artex")
    if block:
        if _artex_attached_to_egress_net(block):
            errors.append("artex service must not be attached to egress-net")
        if "./data:/app/data" not in block:
            errors.append("artex ./data:/app/data mount is missing")
        if "./keys:/app/keys" not in block:
            errors.append("artex ./keys:/app/keys mount is missing")
    else:
        errors.append("could not parse artex service block")
    # port bindings: WebUI via ARTEX_BIND_ADDR, capture proxy loopback only
    if "ARTEX_BIND_ADDR" not in text or ":8787:8787" not in text:
        errors.append("WebUI port binding via ARTEX_BIND_ADDR is missing")
    if "127.0.0.1:8788:8788" not in text:
        errors.append("capture proxy port is not bound to loopback")
    return errors


def _artex_attached_to_egress_net(block: str) -> bool:
    """Return True when an artex service networks value references egress-net."""
    lines = block.splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"^    networks:\s*(.*)$", line)
        if not m:
            continue
        inline = m.group(1).split("#", 1)[0].strip()
        if inline:
            return re.search(r"(?<![\w-])egress-net(?![\w-])", inline) is not None
        for value_line in lines[i + 1:]:
            if not value_line.strip():
                continue
            if not value_line.startswith("      "):
                break
            content = value_line.split("#", 1)[0]
            if re.search(r"(?<![\w-])egress-net(?![\w-])", content):
                return True
        return False
    return False


def _service_block(text: str, service: str) -> str:
    """Return a top-level compose service block (body lines) or ''."""
    lines = text.splitlines()
    out = []
    inside = False
    for line in lines:
        if re.match(rf"^\s{{2}}{re.escape(service)}:\s*$", line):
            inside = True
            continue
        if inside:
            if line.strip() and not line.startswith("    "):
                break
            out.append(line)
    return "\n".join(out)


def validate_compose_config(compose_path, env_path, overlay_path=None):
    cmd = ["docker", "compose", "-f", str(compose_path)]
    if overlay_path:
        cmd += ["-f", str(overlay_path)]
    cmd += ["--env-file", str(env_path), "config"]
    p = run(cmd, timeout=90)
    if p.returncode != 0:
        return [f"compose config failed: {p.stderr.strip()[-1000:]}"]
    return []


def _stack_running():
    status, body = health.http_json("GET", "/api/health", timeout=5)
    return status == 200 and isinstance(body, dict) and body.get("ok") is True


def _check_free_space(required_bytes=None):
    if required_bytes is None:
        required_bytes = 8 * 1024**3
    free = shutil.disk_usage(cfgmod.state_dir()).free
    if free < required_bytes:
        return f"only {free // (1024**2)} MiB free; need at least {required_bytes // (1024**2)} MiB for update and rollback"
    return None


def _bundle_required_bytes(bundle: Path):
    size = bundle.stat().st_size
    # Extraction and docker load both need roughly the bundle size; keep a
    # 2 GiB reserve for the database dump and rollback copy.
    return max(8 * 1024**3, size * 2 + 2 * 1024**3)


def _container_image_version(service="artex"):
    p = compose.compose("ps", "-q", service, timeout=60)
    if p.returncode != 0 or not p.stdout.strip():
        return None, f"container for {service} not found"
    cid = p.stdout.strip().splitlines()[0].strip()
    p = run(["docker", "inspect", cid, "--format", "{{.Config.Image}}"], timeout=60)
    if p.returncode != 0:
        return None, f"inspect container failed: {p.stderr.strip()[-300:]}"
    ref = p.stdout.strip()
    labels = images.image_labels(ref)
    return labels, None


def verify_running_version(expected_image_tag):
    errors = []
    labels, err = _container_image_version("artex")
    if err:
        errors.append(err)
    else:
        ver = normalize_version(labels.get("org.opencontainers.image.version", ""))
        if ver != normalize_version(expected_image_tag):
            errors.append(f"running artex image version {ver!r} != expected {expected_image_tag!r}")
        if labels.get("org.opencontainers.image.source") != "https://github.com/BaaRai/ARTEX":
            errors.append("running artex image is not from BaaRai/ARTEX")
    # runner should also be the matching image
    p = compose.compose("ps", "-q", "artex-runner", timeout=60)
    if p.returncode == 0 and p.stdout.strip():
        cid = p.stdout.strip().splitlines()[0].strip()
        r = run(["docker", "inspect", cid, "--format", "{{.Config.Image}}"], timeout=60)
        if r.returncode == 0:
            ref = r.stdout.strip()
            rlabels = images.image_labels(ref)
            rver = normalize_version(rlabels.get("org.opencontainers.image.version", ""))
            if rver != normalize_version(expected_image_tag):
                errors.append(f"running runner image version {rver!r} != expected {expected_image_tag!r}")
    return errors


def _appliance_archive_version(archive_path: Path):
    with tarfile.open(archive_path, "r:gz") as tf:
        for member in tf.getmembers():
            name = member.name
            if name.endswith("appliance/VERSION") and member.isfile():
                f = tf.extractfile(member)
                return f.read().decode("utf-8").strip() if f else ""
    return ""


def _install_appliance_archive(archive_path: Path):
    with tempfile.TemporaryDirectory(prefix="artex-appliance-stage-") as tmp:
        with tarfile.open(archive_path, "r:gz") as tf:
            tf.extractall(tmp, filter="data")
        src = Path(tmp) / "appliance"
        if not src.is_dir():
            raise RuntimeError("appliance archive does not contain an appliance/ directory")
        dst = cfgmod.appliance_dir()
        # Replace appliance content but keep the baked images directory.
        images_dir = dst / "images"
        for item in dst.iterdir():
            if item.name == "images":
                continue
            if item.is_dir():
                shutil.rmtree(item, ignore_errors=True)
            else:
                try:
                    item.unlink()
                except OSError:
                    pass
        for item in src.iterdir():
            target = dst / item.name
            if item.is_dir():
                shutil.copytree(item, target)
            else:
                shutil.copy2(item, target)
        log(f"appliance files updated from {archive_path.name}")
    return True


def _verify_offline_bundle_images(manifest, image_tag):
    errors = []
    entries = manifest.get("images")
    if not isinstance(entries, dict) or not entries:
        errors.append("offline bundle manifest has no image ID entries")
    pg_expected = manifest.get("postgres_image_id")
    if not pg_expected:
        errors.append("offline bundle manifest has no postgres_image_id")
    if not images.image_exists(images.POSTGRES_TAG):
        errors.append("postgres image postgres:16-alpine missing after bundle load")
    else:
        expected_id = pg_expected
        if expected_id:
            info = images.inspect_image(images.POSTGRES_TAG)
            got = info.get("Id", "") if info else ""
            if got != expected_id:
                errors.append("postgres image ID does not match the bundle manifest")
    # For loaded offline images the repo digest may not be recorded; the image
    # ID from the checksummed bundle manifest and the labels are the evidence.
    errors += images.verify_artex_image_labels(image_tag, require_repo_digest=False)
    errors += images.verify_image_ids(
        {"images": entries if isinstance(entries, dict) else {}},
        image_tag,
        require_manifest=True,
    )
    return errors


def _verify_sha256sums(directory: Path, sums_path: Path):
    if not sums_path.is_file():
        raise RuntimeError("SHA256SUMS missing from bundle")
    errors = []
    entries = {}
    for line in sums_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        m = re.match(r"^([0-9a-fA-F]{64})\s+\*?(.+)$", line)
        if not m:
            errors.append(f"malformed SHA256SUMS line: {line}")
            continue
        expected, name = m.group(1).lower(), m.group(2).strip()
        parts = Path(name).parts
        if Path(name).is_absolute() or len(parts) != 1 or name in (".", "..") or ".." in parts:
            errors.append(f"unsafe path in SHA256SUMS: {name}")
            continue
        if name in entries:
            errors.append(f"duplicate SHA256SUMS entry: {name}")
            continue
        entries[name] = expected
        target = directory / name
        if target.is_symlink():
            errors.append(f"symlink not allowed in bundle: {name}")
            continue
        if not target.is_file():
            errors.append(f"bundle file missing: {name}")
            continue
        actual = sha256_file(target)
        if actual.lower() != expected:
            errors.append(f"SHA256 mismatch for {name}")
    for required in REQUIRED_BUNDLE_FILES:
        if required not in entries:
            errors.append(f"required bundle file not listed in SHA256SUMS: {required}")
    for item in directory.iterdir():
        if item.name == "SHA256SUMS":
            continue
        if item.is_symlink():
            errors.append(f"symlink not allowed in bundle: {item.name}")
        elif item.is_file() and item.name not in entries:
            errors.append(f"bundle file not listed in SHA256SUMS: {item.name}")
        elif item.is_dir():
            errors.append(f"unexpected directory in bundle: {item.name}")
    if errors:
        raise RuntimeError("; ".join(errors))
    return True


def _validate_manifest(manifest, compose_text, image_tag=None):
    errors = []
    if manifest.get("schema_version") != 1:
        errors.append("unsupported bundle manifest schema")
    manifest_tag = normalize_version(manifest.get("image_tag", ""))
    if not manifest_tag:
        errors.append("manifest has no image_tag")
    compose_match = re.search(r"ARTEX_IMAGE_TAG:-([0-9A-Za-z._-]+)", compose_text)
    compose_tag = normalize_version(compose_match.group(1)) if compose_match else ""
    if not compose_tag:
        errors.append("compose file has no default ARTEX_IMAGE_TAG")
    elif compose_tag != manifest_tag:
        errors.append("manifest image_tag does not match compose default ARTEX_IMAGE_TAG")
    if image_tag and normalize_version(image_tag) != manifest_tag:
        errors.append("manifest image_tag does not match expected image tag")
    artex_tag = str(manifest.get("artex_tag", ""))
    if not artex_tag.startswith("v") or normalize_version(artex_tag) != manifest_tag:
        errors.append("manifest artex_tag must be a v-prefixed tag matching image_tag")
    expected_compose_sha = hashlib.sha256(compose_text.encode("utf-8")).hexdigest()
    if manifest.get("compose_sha256") != expected_compose_sha:
        errors.append("manifest compose_sha256 does not match the bundle compose file")
    if not re.match(r"^[0-9a-f]{64}$", str(manifest.get("images_tar_sha256", ""))):
        errors.append("manifest images_tar_sha256 is missing or invalid")
    if not str(manifest.get("postgres_image_id", "")).startswith("sha256:"):
        errors.append("manifest postgres_image_id is missing or invalid")
    entries = manifest.get("images")
    if not isinstance(entries, dict) or not entries:
        errors.append("manifest has no image ID entries")
    else:
        for ref, entry in entries.items():
            if not isinstance(entry, dict) or not str(entry.get("id", "")).startswith("sha256:"):
                errors.append(f"manifest image entry {ref} has no valid image ID")
        if manifest_tag:
            expected_refs = images.expected_artex_images(manifest_tag) + [images.POSTGRES_TAG]
            for ref in expected_refs:
                if ref not in entries:
                    errors.append(f"manifest is missing image entry: {ref}")
    errors += validate_compose_text(compose_text)
    return errors


def _install_new_compose(new_compose_text: str, env_example_text: str, image_tag: str, appliance_archive: Path | None = None):
    # Keep a root-owned staging copy; backup already holds the old compose/env.
    atomic_write(cfgmod.compose_file(), new_compose_text, 0o644)
    if env_example_text:
        cfgmod.merge_env_defaults(env_example_text)
    cfgmod.set_env_values({"ARTEX_IMAGE_TAG": image_tag, "ARTEX_UPDATE_CHECK": "0"})
    cur = cfgmod.load_config() or dict(cfgmod.DEFAULT_CONFIG)
    cur_ver = cur.get("appliance_version") or cfgmod.APPLIANCE_VERSION
    installed_new = False
    new_ver = ""
    if appliance_archive is not None and appliance_archive.is_file():
        new_ver = _appliance_archive_version(appliance_archive)
        if new_ver and version_key(new_ver) > version_key(cur_ver):
            _install_appliance_archive(appliance_archive)
            installed_new = True
        else:
            log(f"appliance archive version {new_ver!r} is not newer than {cur_ver!r}; scripts unchanged")
    cfg = cfgmod.load_config() or dict(cfgmod.DEFAULT_CONFIG)
    cfg["image_tag"] = image_tag
    cfg["artex_version"] = image_tag
    cfg["artex_tag"] = "v" + image_tag if image_tag[0].isdigit() else image_tag
    cfg["appliance_version"] = new_ver if installed_new else cur_ver
    cfgmod.save_config(cfg)
    return cfg


def _restore_postgres_tag(old_pg_id):
    if old_pg_id and images.image_exists(old_pg_id):
        run(["docker", "tag", old_pg_id, images.POSTGRES_TAG], timeout=60)


def _post_apply_verify(image_tag: str):
    if not health.wait_health(timeout=300):
        return False, "ARTEX health endpoint did not become ready"
    if not health.wait_ready(timeout=300):
        return False, "ARTEX readiness endpoint did not report ready"
    errs = verify_running_version(image_tag)
    if errs:
        return False, "; ".join(errs)
    return True, "ARTEX health, readiness and image labels verified"


def _rollback_after_failure(backup_path, reason):
    log(f"update failed ({reason}); attempting automatic rollback to {Path(backup_path).name}", "WARN")
    try:
        backup.restore_backup(backup_path, verify=True)
        if not health.wait_health(timeout=300) or not health.wait_ready(timeout=300):
            return False, "rollback started the stack but ARTEX health check failed"
        log("automatic rollback completed")
        return True, "automatic rollback completed"
    except Exception as e:
        log(f"automatic rollback failed: {e}", "ERROR")
        return False, f"automatic rollback failed: {e}"


def install_online(target_tag=None):
    """Fetch, validate, pull and apply the latest (or specified) ARTEX release."""
    if not cfgmod.load_config():
        return False, "appliance is not configured yet"
    if not _stack_running():
        return False, "ARTEX stack is not running; start it before updating"
    space_err = _check_free_space()
    if space_err:
        return False, space_err

    if target_tag:
        tag = target_tag
        # Fetch release metadata for the requested tag, if it exists.
        url = f"https://api.github.com/repos/BaaRai/ARTEX/releases/tags/{tag}"
        text, err = fetch_raw(url)
        if err:
            # Also try with a v prefix.
            if not tag.startswith("v"):
                text, err = fetch_raw(f"https://api.github.com/repos/BaaRai/ARTEX/releases/tags/v{tag}")
        if text:
            rel = json.loads(text)
            tag = rel.get("tag_name", tag)
    else:
        rel, err = fetch_latest_release()
        if err:
            return False, err
        tag = rel["tag"]

    image_tag = normalize_version(tag)
    cfg = cfgmod.load_config()
    if version_key(image_tag) <= version_key(cfg.get("image_tag", "")):
        return False, f"ARTEX {image_tag} is not newer than installed {cfg.get('image_tag')}"

    compose_text, used_tag, err = fetch_compose_for_tag(tag)
    if err:
        return False, f"could not fetch docker-compose.ghcr.yml for {tag}: {err}"
    env_example, _ = fetch_env_example_for_tag(used_tag)
    compose_errors = validate_compose_text(compose_text)
    if compose_errors:
        return False, "refusing update: upstream compose validation failed: " + "; ".join(compose_errors)

    # Candidate env validation before pulling or touching the running stack.
    stage_dir = cfgmod.update_dir() / f"online-{image_tag}-{timestamp()}"
    ensure_dir(stage_dir, 0o700)
    new_compose = stage_dir / "docker-compose.ghcr.yml"
    atomic_write(new_compose, compose_text, 0o600)
    candidate_env = stage_dir / "candidate.env"
    existing_env_text = read_text(cfgmod.env_file())
    candidate_text = existing_env_text
    if env_example:
        # Merge commented defaults only for validation; missing required vars will be caught by compose config.
        pass
    atomic_write(candidate_env, candidate_text, 0o600)
    syntax_errors = validate_compose_config(new_compose, candidate_env, cfgmod.overlay_file())
    if syntax_errors:
        return False, "refusing update: compose configuration is invalid: " + "; ".join(syntax_errors)

    log(f"preparing online update to ARTEX {image_tag} (release {used_tag})")
    old_pg_id = images.postgres_tag_image_id()
    ok, msg = images.pull_images(image_tag, compose_text)
    if not ok:
        _restore_postgres_tag(old_pg_id)
        return False, msg
    label_errors = images.verify_images(image_tag, compose_text)
    if label_errors:
        _restore_postgres_tag(old_pg_id)
        return False, "refusing update: image verification failed: " + "; ".join(label_errors)

    # Backup and transactional apply.
    try:
        backup_path = backup.create_backup(
            "pre-update", require_dump=True, postgres_image_id=old_pg_id
        )
    except Exception as e:
        return False, f"pre-update backup failed; update aborted: {e}"

    try:
        compose.stack_down()
        _install_new_compose(compose_text, env_example or "", image_tag, None)
        p = compose.stack_up(pull="never")
        if p.returncode != 0:
            raise RuntimeError(f"docker compose up failed: {p.stderr.strip()[-1000:]}")
        ok, msg = _post_apply_verify(image_tag)
        if not ok:
            raise RuntimeError(msg)
    except Exception as e:
        rb_ok, rb_msg = _rollback_after_failure(backup_path, str(e))
        if rb_ok:
            return False, f"update to {image_tag} failed ({e}); {rb_msg}"
        return False, f"update to {image_tag} failed ({e}); {rb_msg}"

    cfg = cfgmod.load_config()
    cfg["last_update"] = {
        "type": "online",
        "artex_version": image_tag,
        "artex_tag": used_tag,
        "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "backup": str(backup_path),
        "source": f"https://github.com/BaaRai/ARTEX/releases/tag/{used_tag}",
    }
    cfgmod.save_config(cfg)
    return True, f"updated to ARTEX {image_tag}; backup at {backup_path}"


def install_bundle(bundle_path):
    """Apply an offline update bundle (tar.gz) and roll back on failure."""
    cfg = cfgmod.load_config()
    if not cfg:
        return False, "appliance is not configured yet"
    if not _stack_running():
        return False, "ARTEX stack is not running; start it before updating"

    bundle = Path(bundle_path)
    if not bundle.is_file():
        return False, f"offline bundle not found: {bundle}"
    space_err = _check_free_space(_bundle_required_bytes(bundle))
    if space_err:
        return False, space_err
    cfgmod.ensure_state_dirs()
    # Extract on the root filesystem, not /tmp: the guest's /tmp is a small
    # tmpfs and cannot hold the multi-gigabyte offline image archive.
    tmp = tempfile.mkdtemp(prefix="artex-bundle-", dir=str(cfgmod.update_dir()))
    try:
        try:
            with tarfile.open(bundle, "r:gz") as tf:
                tf.extractall(tmp, filter="data")
        except (tarfile.TarError, OSError) as e:
            return False, f"could not extract offline bundle: {e}"
        stage = Path(tmp)
        try:
            _verify_sha256sums(stage, stage / "SHA256SUMS")
        except Exception as e:
            return False, f"offline bundle checksum verification failed: {e}"
        manifest_path = stage / "manifest.json"
        if not manifest_path.is_file():
            return False, "offline bundle manifest.json missing"
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            return False, f"offline bundle manifest.json is invalid: {e}"
        compose_path = stage / "docker-compose.ghcr.yml"
        if not compose_path.is_file():
            return False, "offline bundle docker-compose.ghcr.yml missing"
        compose_text = compose_path.read_text(encoding="utf-8")
        image_tag = normalize_version(manifest.get("image_tag", ""))
        if not image_tag:
            return False, "offline bundle manifest has no image_tag"
        errors = _validate_manifest(manifest, compose_text, image_tag)
        if errors:
            return False, "refusing offline bundle: " + "; ".join(errors)
        installed_tag = normalize_version(cfg.get("image_tag", ""))
        if installed_tag and version_key(image_tag) < version_key(installed_tag):
            return False, f"offline bundle ARTEX {image_tag} is older than installed {installed_tag}"

        # Validate candidate env before loading images or touching the stack.
        candidate_env = stage / "candidate.env"
        atomic_write(candidate_env, read_text(cfgmod.env_file()), 0o600)
        syntax_errors = validate_compose_config(compose_path, candidate_env, cfgmod.overlay_file())
        if syntax_errors:
            return False, "refusing offline bundle: compose configuration is invalid: " + "; ".join(syntax_errors)

        images_tar = stage / "images.tar.gz"
        if not images_tar.is_file():
            return False, "offline bundle images.tar.gz missing"
        expected_images_sha = manifest.get("images_tar_sha256", "")
        actual_images_sha = sha256_file(images_tar)
        if actual_images_sha.lower() != expected_images_sha.lower():
            return False, "offline bundle images.tar.gz checksum does not match manifest"
        old_pg_id = images.postgres_tag_image_id()
        log(f"loading images from offline bundle for ARTEX {image_tag}")
        p = run(["docker", "load", "-i", str(images_tar)], timeout=3600)
        if p.returncode != 0:
            _restore_postgres_tag(old_pg_id)
            return False, f"docker load failed: {p.stderr.strip()[-1000:]}"
        img_errors = _verify_offline_bundle_images(manifest, image_tag)
        if img_errors:
            _restore_postgres_tag(old_pg_id)
            return False, "refusing offline bundle: image verification failed: " + "; ".join(img_errors)

        env_example = ""
        if (stage / ".env.example").is_file():
            env_example = (stage / ".env.example").read_text(encoding="utf-8")
        appliance_archive = stage / "appliance.tar.gz" if (stage / "appliance.tar.gz").is_file() else None

        try:
            backup_path = backup.create_backup(
                "pre-update", require_dump=True, postgres_image_id=old_pg_id
            )
        except Exception as e:
            return False, f"pre-upgrade backup failed; update aborted: {e}"

        try:
            compose.stack_down()
            _install_new_compose(compose_text, env_example, image_tag, appliance_archive)
            p = compose.stack_up(pull="never")
            if p.returncode != 0:
                raise RuntimeError(f"docker compose up failed: {p.stderr.strip()[-1000:]}")
            ok, msg = _post_apply_verify(image_tag)
            if not ok:
                raise RuntimeError(msg)
        except Exception as e:
            rb_ok, rb_msg = _rollback_after_failure(backup_path, str(e))
            if rb_ok:
                return False, f"offline update to {image_tag} failed ({e}); {rb_msg}"
            return False, f"offline update to {image_tag} failed ({e}); {rb_msg}"

        cfg = cfgmod.load_config()
        cfg["last_update"] = {
            "type": "offline",
            "artex_version": image_tag,
            "artex_tag": manifest.get("artex_tag", "v" + image_tag),
            "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "backup": str(backup_path),
            "bundle": str(bundle),
        }
        cfgmod.save_config(cfg)
        return True, f"offline update applied: ARTEX {image_tag}; backup at {backup_path}"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def rollback_to(backup_path=None):
    if not cfgmod.load_config():
        return False, "appliance is not configured yet"
    if backup_path is None:
        item = backup.latest_pre_update_backup() or backup.latest_backup()
        if not item:
            return False, "no backup found to roll back to"
        backup_path = item["path"]
    try:
        manifest = backup.restore_backup(backup_path, verify=True)
    except Exception as e:
        return False, f"rollback failed: {e}"
    if not health.wait_health(timeout=300) or not health.wait_ready(timeout=300):
        return False, "rollback restored files but ARTEX health check failed"
    return True, f"rolled back to backup {Path(backup_path).name} (ARTEX {manifest.get('artex_version')})"


def os_update():
    """Apply Ubuntu point/security updates in place (no automatic reboot)."""
    env = dict(os.environ)
    env["DEBIAN_FRONTEND"] = "noninteractive"
    env["NEEDRESTART_MODE"] = "a"
    log("running apt-get update")
    p = run(["apt-get", "update"], env=env, timeout=600)
    if p.returncode != 0:
        return False, f"apt-get update failed: {p.stderr.strip()[-1000:]}"
    log("running apt-get upgrade")
    p = run(["apt-get", "-y", "-o", "Dpkg::Options::=--force-confdef", "-o", "Dpkg::Options::=--force-confold", "upgrade"], env=env, timeout=3600)
    if p.returncode != 0:
        return False, f"apt-get upgrade failed: {p.stderr.strip()[-1000:]}"
    return True, "Ubuntu point/security updates applied; reboot to activate kernel/library updates"
