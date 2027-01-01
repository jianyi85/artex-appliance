"""ARTEX stack initialization: wait for health and set the first WebUI password."""
from __future__ import annotations

import os
import time
from pathlib import Path

from . import config as cfgmod, health
from .util import log, read_text

TEMP_PASSWORD_PATH = "/run/artex/webui-password"


def write_temp_password(password: str) -> Path:
    path = Path(TEMP_PASSWORD_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, password.encode("utf-8"))
    finally:
        os.close(fd)
    os.chmod(path, 0o600)
    return path


def remove_temp_password(path=None):
    p = Path(path or TEMP_PASSWORD_PATH)
    try:
        p.unlink()
    except OSError:
        pass


def boot_init(password_file=None):
    """Wait for the stack and initialize the WebUI password when a temp file is present."""
    cfg = cfgmod.load_config()
    if not cfg:
        log("no appliance configuration yet; skipping stack initialization")
        return True
    if not health.wait_health(timeout=300, cfg=cfg):
        raise RuntimeError("ARTEX health check failed")
    if not health.wait_ready(timeout=300, cfg=cfg):
        raise RuntimeError("ARTEX readiness check failed")

    p = Path(password_file) if password_file else Path(TEMP_PASSWORD_PATH)
    if p.is_file():
        password = read_text(p).strip()
        if not password:
            raise RuntimeError("temporary WebUI password file is empty")
        ok, msg, token = health.init_webui(password, cfg=cfg)
        if not ok:
            raise RuntimeError(f"ARTEX WebUI password initialization failed: {msg}")
        ok, msg = health.apply_workers(cfg.get("worker_count", 3), token, cfg=cfg)
        if not ok:
            raise RuntimeError(f"applying worker count failed: {msg}")
        cfg["webui_password_set"] = True
        cfg["initialized"] = True
        cfgmod.save_config(cfg)
        log("ARTEX WebUI password initialized and worker count applied")
        remove_temp_password(p)
        return True

    if cfg.get("initialized"):
        log("ARTEX stack is initialized")
    else:
        log("ARTEX stack is running but WebUI password is not initialized; use the console wizard", "WARN")
    return True
