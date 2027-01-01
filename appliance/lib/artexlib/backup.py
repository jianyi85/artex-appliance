"""Pre-upgrade backups and transactional restore for the ARTEX appliance."""
from __future__ import annotations

import gzip
import json
import os
import shutil
import subprocess
import tempfile
import time
import zlib
from pathlib import Path

from . import compose, config as cfgmod, images
from .util import atomic_write, ensure_dir, log, read_text, run, sha256_file, timestamp

MANIFEST = "manifest.json"


def _backup_name(reason: str):
    base = f"{reason}-{time.strftime('%Y%m%d-%H%M%S')}"
    parent = cfgmod.backup_dir()
    candidate = parent / base
    n = 1
    while candidate.exists():
        candidate = parent / f"{base}-{n}"
        n += 1
    return candidate


def _compose_exec_stdout(args):
    """Return a Popen whose stdout is the compose exec output."""
    return subprocess.Popen(
        compose.compose_cmd() + ["exec", "-T", "postgres"] + list(args),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


def verify_sql_dump(path: Path):
    try:
        with gzip.open(path, "rb") as f:
            total = 0
            while True:
                chunk = f.read(1024 * 1024)
                if not chunk:
                    break
                total += len(b"".join(chunk.split()))
    except (OSError, EOFError, zlib.error) as e:
        raise RuntimeError(f"backup dump is not a valid gzip file: {e}")
    if total < 16:
        raise RuntimeError("backup SQL dump is empty")
    return True


def dump_database(out_path: Path, user: str, db: str):
    """Stream pg_dump from the postgres service into a gzipped SQL file."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    proc = _compose_exec_stdout(["pg_dump", "-U", user, db])
    gz = gzip.open(out_path, "wb", compresslevel=1)
    try:
        while True:
            chunk = proc.stdout.read(1024 * 1024)
            if not chunk:
                break
            gz.write(chunk)
        err = proc.stderr.read().decode(errors="replace")
        rc = proc.wait()
        if rc != 0:
            raise RuntimeError(f"pg_dump failed ({rc}): {err[-800:]}")
    finally:
        gz.close()
    os.chmod(out_path, 0o600)
    verify_sql_dump(out_path)


def _copy_file(src: Path, dst: Path, mode=0o600):
    if not src.exists():
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    os.chmod(dst, mode)
    return True


def _archive_dir(src: Path, dst: Path, exclude=None):
    if not src.is_dir():
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["tar", "-czf", str(dst)]
    if exclude:
        cmd += ["--exclude", exclude]
    cmd += ["-C", str(src.parent), src.name]
    p = run(cmd, timeout=1800)
    if p.returncode != 0:
        raise RuntimeError(f"archive failed for {src}: {p.stderr.strip()[-500:]}")
    os.chmod(dst, 0o600)
    return True


def _file_hashes(directory: Path):
    out = {}
    for name in (
        "dump.sql.gz",
        "keys.tar.gz",
        "data.tar.gz",
        "appliance.tar.gz",
        "env",
        "compose.yml",
        "overlay.yml",
        "config.json",
    ):
        p = directory / name
        if p.is_file():
            out[name] = sha256_file(p)
    return out


def create_backup(reason="manual", with_data=None, require_dump=False, prune=True, postgres_image_id=None):
    cfgmod.ensure_state_dirs()
    cfg = cfgmod.load_config() or dict(cfgmod.DEFAULT_CONFIG)
    if with_data is None:
        with_data = bool(cfg.get("backup_include_data", False))
    bdir = _backup_name(reason)
    ensure_dir(bdir, 0o700)
    env = cfgmod.read_env()
    pg_user = env.get("POSTGRES_USER", "artex")
    pg_db = env.get("POSTGRES_DB", "artex")

    manifest = {
        "schema_version": 1,
        "reason": reason,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "appliance_version": cfg.get("appliance_version", cfgmod.APPLIANCE_VERSION),
        "artex_version": cfg.get("artex_version", cfgmod.ARTEX_VERSION),
        "image_tag": cfg.get("image_tag", cfgmod.ARTEX_VERSION),
        "artex_tag": cfg.get("artex_tag", cfgmod.ARTEX_TAG),
        "compose_sha256": sha256_file(cfgmod.compose_file()) if cfgmod.compose_file().is_file() else "",
        "postgres_image_id": postgres_image_id or images.postgres_tag_image_id(),
        "dump": False,
        "data": False,
    }

    # Database dump: only possible while postgres is running.
    try:
        dump_database(bdir / "dump.sql.gz", pg_user, pg_db)
        manifest["dump"] = True
    except Exception as e:
        try:
            (bdir / "dump.sql.gz").unlink(missing_ok=True)
        except OSError:
            pass
        if require_dump:
            raise RuntimeError(f"database dump failed: {e}")
        log(f"database dump skipped: {e}", "WARN")

    if (cfgmod.state_dir() / "keys").is_dir():
        _archive_dir(cfgmod.state_dir() / "keys", bdir / "keys.tar.gz")
    _copy_file(cfgmod.env_file(), bdir / "env", 0o600)
    _copy_file(cfgmod.compose_file(), bdir / "compose.yml", 0o600)
    _copy_file(cfgmod.overlay_file(), bdir / "overlay.yml", 0o600)
    _copy_file(cfgmod.config_file(), bdir / "config.json", 0o600)
    # Appliance scripts are small; exclude baked images so backups stay small.
    try:
        _archive_dir(cfgmod.appliance_dir(), bdir / "appliance.tar.gz", exclude="images")
        manifest["appliance"] = True
    except Exception as e:
        log(f"appliance script archive skipped: {e}", "WARN")
    if with_data and (cfgmod.state_dir() / "data").is_dir():
        _archive_dir(cfgmod.state_dir() / "data", bdir / "data.tar.gz")
        manifest["data"] = True

    manifest["files"] = _file_hashes(bdir)
    atomic_write(bdir / MANIFEST, json.dumps(manifest, indent=2, sort_keys=True) + "\n", 0o600)
    log(f"backup created: {bdir}")
    if prune:
        prune_backups()
    return bdir


def list_backups():
    parent = cfgmod.backup_dir()
    out = []
    if not parent.is_dir():
        return out
    for d in sorted(parent.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
        if not d.is_dir():
            continue
        manifest_path = d / MANIFEST
        if not manifest_path.is_file():
            continue
        try:
            m = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            m = {}
        out.append({"path": str(d), "name": d.name, "manifest": m})
    return out


def latest_backup():
    items = list_backups()
    return items[0] if items else None


def latest_pre_update_backup():
    for item in list_backups():
        if item["manifest"].get("reason") == "pre-update":
            return item
    return None


def prune_backups(keep=8):
    parent = cfgmod.backup_dir()
    if not parent.is_dir():
        return
    dirs = [d for d in parent.iterdir() if d.is_dir() and (d / MANIFEST).is_file()]
    dirs.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    for d in dirs[keep:]:
        log(f"pruning old backup {d.name}")
        shutil.rmtree(d, ignore_errors=True)


def _restore_file(src: Path, dst: Path, mode=0o600):
    if not src.is_file():
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    os.chmod(dst, mode)
    return True


def _restore_archive(src: Path, parent: Path):
    if not src.is_file():
        return False
    p = run(["tar", "-xzf", str(src), "-C", str(parent)], timeout=1800)
    if p.returncode != 0:
        raise RuntimeError(f"archive restore failed for {src}: {p.stderr.strip()[-500:]}")
    return True


def _restore_appliance_archive(src: Path, appliance_dir: Path):
    """Replace the appliance tree, preserving the baked images directory."""
    if not src.is_file():
        raise RuntimeError(f"appliance archive missing: {src}")
    stage = Path(tempfile.mkdtemp(prefix="artex-restore-appliance-", dir=str(appliance_dir.parent)))
    try:
        p = run(["tar", "-xzf", str(src), "-C", str(stage)], timeout=1800)
        if p.returncode != 0:
            raise RuntimeError(f"archive restore failed for {src}: {p.stderr.strip()[-500:]}")
        new_tree = stage / appliance_dir.name
        if not new_tree.is_dir():
            candidates = [d for d in stage.iterdir() if d.is_dir()]
            if len(candidates) != 1:
                raise RuntimeError("appliance archive does not contain an appliance/ directory")
            new_tree = candidates[0]
        for item in appliance_dir.iterdir():
            if item.name == "images":
                continue
            if item.is_dir():
                shutil.rmtree(item)
            else:
                item.unlink()
        for item in new_tree.iterdir():
            if item.name == "images":
                continue
            target = appliance_dir / item.name
            if item.is_dir():
                shutil.copytree(item, target)
            else:
                shutil.copy2(item, target)
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    return True


def _verify_backup_files(bdir: Path, manifest: dict):
    files = manifest.get("files")
    if not isinstance(files, dict) or not files:
        raise RuntimeError("backup manifest has no file checksums")
    for name, expected in files.items():
        target = bdir / name
        if not target.is_file():
            raise RuntimeError(f"backup file missing: {name}")
        actual = sha256_file(target)
        if actual.lower() != str(expected).lower():
            raise RuntimeError(f"backup file checksum mismatch: {name}")
    if manifest.get("appliance") and not (bdir / "appliance.tar.gz").is_file():
        raise RuntimeError("backup manifest says appliance=true but appliance.tar.gz is missing")
    if manifest.get("data") and not (bdir / "data.tar.gz").is_file():
        raise RuntimeError("backup manifest says data=true but data.tar.gz is missing")


def _quote_ident(name: str):
    return '"' + str(name).replace('"', '""') + '"'


def _wait_postgres(timeout=120):
    deadline = time.time() + timeout
    while time.time() < deadline:
        p = compose.compose("exec", "-T", "postgres", "pg_isready", "-U", "artex", "-d", "artex", timeout=20)
        if p.returncode == 0:
            return True
        time.sleep(2)
    return False


def _restore_database(dump_path: Path, pg_user: str, pg_db: str):
    """Restore a dump into a temporary database, then swap it in."""
    # Start only postgres, then recreate the database.
    p = compose.compose("up", "-d", "--pull", "never", "postgres", timeout=300)
    if p.returncode != 0:
        raise RuntimeError(f"starting postgres for restore failed: {p.stderr.strip()[-800:]}")
    if not _wait_postgres():
        raise RuntimeError("postgres did not become ready for restore")

    def psql_cmd(sql, timeout=120):
        return compose.compose(
            "exec", "-T", "postgres", "psql", "-v", "ON_ERROR_STOP=1",
            "-U", pg_user, "-d", "postgres", "-c", sql, timeout=timeout,
        )

    tmp_db = f"{pg_db}_restore_tmp"
    old_db = f"{pg_db}_restore_old"
    for name in (tmp_db, old_db):
        p = psql_cmd(f"DROP DATABASE IF EXISTS {_quote_ident(name)} WITH (FORCE);")
        if p.returncode != 0:
            raise RuntimeError(f"clearing temporary database {name} failed: {p.stderr.strip()[-800:]}")
    p = psql_cmd(f"CREATE DATABASE {_quote_ident(tmp_db)} OWNER {_quote_ident(pg_user)};")
    if p.returncode != 0:
        raise RuntimeError(f"creating restore database failed: {p.stderr.strip()[-800:]}")

    proc = subprocess.Popen(
        compose.compose_cmd() + ["exec", "-T", "postgres", "psql", "-v", "ON_ERROR_STOP=1", "-U", pg_user, "-d", tmp_db],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        with gzip.open(dump_path, "rb") as f:
            while True:
                chunk = f.read(1024 * 1024)
                if not chunk:
                    break
                proc.stdin.write(chunk)
        proc.stdin.close()
        err = proc.stderr.read().decode(errors="replace")
        rc = proc.wait()
    except Exception:
        proc.kill()
        proc.wait()
        psql_cmd(f"DROP DATABASE IF EXISTS {_quote_ident(tmp_db)} WITH (FORCE);")
        raise
    if rc != 0:
        psql_cmd(f"DROP DATABASE IF EXISTS {_quote_ident(tmp_db)} WITH (FORCE);")
        raise RuntimeError(f"pg_restore failed ({rc}): {err[-1000:]}")

    # Swap the restored database into place only after the dump loaded fully.
    p = psql_cmd(f"ALTER DATABASE {_quote_ident(pg_db)} RENAME TO {_quote_ident(old_db)};")
    if p.returncode != 0:
        psql_cmd(f"DROP DATABASE IF EXISTS {_quote_ident(tmp_db)} WITH (FORCE);")
        raise RuntimeError(f"renaming existing database failed: {p.stderr.strip()[-800:]}")
    p = psql_cmd(f"ALTER DATABASE {_quote_ident(tmp_db)} RENAME TO {_quote_ident(pg_db)};")
    if p.returncode != 0:
        psql_cmd(f"ALTER DATABASE {_quote_ident(old_db)} RENAME TO {_quote_ident(pg_db)};")
        psql_cmd(f"DROP DATABASE IF EXISTS {_quote_ident(tmp_db)} WITH (FORCE);")
        raise RuntimeError(f"renaming restored database failed: {p.stderr.strip()[-800:]}")
    p = psql_cmd(f"DROP DATABASE IF EXISTS {_quote_ident(old_db)} WITH (FORCE);")
    if p.returncode != 0:
        log(f"previous database copy {old_db} could not be dropped: {p.stderr.strip()[-500:]}", "WARN")
    return True


def restore_backup(backup_path, restore_data=False, verify=True):
    bdir = Path(backup_path)
    manifest_path = bdir / MANIFEST
    if not manifest_path.is_file():
        raise RuntimeError(f"backup manifest missing: {manifest_path}")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise RuntimeError(f"backup manifest is invalid: {e}")
    if verify:
        _verify_backup_files(bdir, manifest)
    dump_path = bdir / "dump.sql.gz"
    if manifest.get("dump"):
        if not dump_path.is_file():
            raise RuntimeError("backup manifest says dump=true but dump.sql.gz is missing")
        verify_sql_dump(dump_path)
    log(f"restoring backup {bdir.name} (ARTEX {manifest.get('artex_version')})")
    compose.stack_down()

    try:
        # Restore the PostgreSQL tag mapping before compose starts the stack.
        pg_id = manifest.get("postgres_image_id", "")
        if pg_id:
            if images.inspect_image(pg_id) is None:
                raise RuntimeError(f"backup postgres image {pg_id} is not present locally")
            p = run(["docker", "tag", pg_id, images.POSTGRES_TAG], timeout=60)
            if p.returncode != 0:
                raise RuntimeError(f"could not restore postgres image tag: {p.stderr.strip()[-300:]}")

        # Restore files. The appliance tree is replaced rather than merged.
        _restore_appliance_archive(bdir / "appliance.tar.gz", cfgmod.appliance_dir())
        _restore_file(bdir / "env", cfgmod.env_file(), 0o600)
        _restore_file(bdir / "compose.yml", cfgmod.compose_file(), 0o600)
        _restore_file(bdir / "overlay.yml", cfgmod.overlay_file(), 0o600)
        _restore_file(bdir / "config.json", cfgmod.config_file(), 0o600)
        _restore_archive(bdir / "keys.tar.gz", cfgmod.state_dir())
        if restore_data:
            _restore_archive(bdir / "data.tar.gz", cfgmod.state_dir())

        env = cfgmod.read_env()
        pg_user = env.get("POSTGRES_USER", "artex")
        pg_db = env.get("POSTGRES_DB", "artex")
        if manifest.get("dump"):
            _restore_database(dump_path, pg_user, pg_db)
            log("database restored from pre-upgrade dump")
        else:
            log("backup has no database dump; starting stack with existing database", "WARN")

        # Start the full stack with the restored images/compose.
        p = compose.stack_up(pull="never")
        if p.returncode != 0:
            raise RuntimeError(f"starting restored stack failed: {p.stderr.strip()[-1000:]}")
    except Exception:
        # Try to leave the appliance running with the restored files and the
        # existing database instead of leaving it stopped after a failed restore.
        try:
            compose.stack_up(pull="never")
        except Exception:
            pass
        raise
    return manifest
