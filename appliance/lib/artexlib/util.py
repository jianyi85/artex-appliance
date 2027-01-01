"""Small shared helpers for the ARTEX appliance."""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path


def which(name: str) -> str | None:
    return shutil.which(name)


def run(cmd, input_text=None, check=False, timeout=None, env=None, cwd=None):
    """Run a command, capturing text output."""
    return subprocess.run(
        cmd,
        input=input_text,
        text=True,
        capture_output=True,
        check=check,
        timeout=timeout,
        env=env,
        cwd=cwd,
    )


def run_ok(cmd, **kwargs) -> bool:
    try:
        return run(cmd, check=False, **kwargs).returncode == 0
    except Exception:
        return False


def run_stream(cmd, output_file, gzip=False, timeout=None):
    """Run a command and stream stdout to a file, optionally gzipped."""
    import gzip as gzip_mod

    if gzip:
        out = gzip_mod.open(output_file, "wb", compresslevel=1)
    else:
        out = open(output_file, "wb")
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        while True:
            chunk = proc.stdout.read(1024 * 1024)
            if not chunk:
                break
            out.write(chunk)
        err = proc.stderr.read()
        rc = proc.wait(timeout=timeout)
        if rc != 0:
            raise RuntimeError(
                f"command failed ({rc}): {' '.join(map(str, cmd))}\n{err.decode(errors='replace')[-2000:]}"
            )
    finally:
        out.close()


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def ensure_dir(path, mode=0o700):
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(p, mode)
    except OSError:
        pass
    return p


def atomic_write(path, data, mode=0o600):
    """Write data atomically with the given mode."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, str):
        data = data.encode("utf-8")
    tmp = p.with_name(f".{p.name}.tmp-{os.getpid()}-{int(time.time() * 1000)}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, p)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return p


def read_text(path, default=""):
    try:
        return Path(path).read_text(encoding="utf-8")
    except OSError:
        return default


def timestamp() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def log(msg, level="INFO"):
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] [{level}] {msg}"
    print(line, flush=True)


def is_root() -> bool:
    return os.geteuid() == 0


def parse_csv(value):
    if not value:
        return []
    if isinstance(value, (list, tuple)):
        return [str(v).strip() for v in value if str(v).strip()]
    parts = []
    for item in str(value).replace("\n", ",").split(","):
        item = item.strip()
        if item:
            parts.append(item)
    return parts


def parse_lines(value):
    if not value:
        return []
    if isinstance(value, (list, tuple)):
        return [str(v).strip() for v in value if str(v).strip()]
    return [line.strip() for line in str(value).splitlines() if line.strip()]


def human_bytes(n: int) -> str:
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if n < 1024 or unit == "TiB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{n} B"
        n /= 1024.0
    return f"{n:.1f} TiB"


def free_disk_bytes(path) -> int:
    try:
        return shutil.disk_usage(path).free
    except OSError:
        return 0


def die(msg, code=1):
    print(msg, file=sys.stderr, flush=True)
    raise SystemExit(code)
