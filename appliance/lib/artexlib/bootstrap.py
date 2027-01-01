"""First-boot and console-wizard configuration application."""
from __future__ import annotations

import os
import traceback
from pathlib import Path

from . import config as cfgmod, init, images, compose, system, ovf
from .util import atomic_write, log


def apply_configuration(cfg, secrets, source="ovf"):
    errors = cfgmod.validate_config(cfg, secrets)
    if errors:
        raise ValueError("configuration validation failed: " + "; ".join(errors))
    cfgmod.ensure_state_dirs()
    log(f"applying appliance configuration from {source}")
    system.apply_os_config(cfg, secrets)
    system.ensure_docker_running()
    cfgmod.write_env(cfg, secrets, header=cfgmod.header_lines())
    cfg["initialized"] = False
    cfg["webui_password_set"] = False
    cfg["created_at"] = cfg.get("created_at") or ""
    cfgmod.save_config(cfg)

    if not images.load_baked_images(cfg["image_tag"]):
        raise RuntimeError("baked ARTEX images could not be loaded")
    p = compose.stack_up(pull="never")
    if p.returncode != 0:
        raise RuntimeError(f"starting ARTEX stack failed: {p.stderr.strip()[-1000:]}")

    pw_path = init.write_temp_password(secrets["webui_password"])
    try:
        init.boot_init(password_file=str(pw_path))
    finally:
        init.remove_temp_password(pw_path)

    cfg = cfgmod.load_config()
    if cfg.get("webui_password_set"):
        cfg["initialized"] = True
        cfgmod.save_config(cfg)
    log("ARTEX appliance configuration applied and stack started")
    return cfg


def apply_properties(props, source="ovf"):
    cfg, secrets = cfgmod.properties_to_config(props)
    return apply_configuration(cfg, secrets, source=source)


def firstboot():
    cfg = cfgmod.load_config()
    if cfg and cfg.get("initialized"):
        log("appliance already initialized")
        return True
    props, source = ovf.read_ovf_env()
    if not props:
        log("no OVF properties found; console first-run wizard will handle configuration")
        return False
    try:
        apply_properties(props, source=source)
        return True
    except Exception as e:
        msg = f"first-boot configuration failed: {e}"
        log(msg, "ERROR")
        log(traceback.format_exc(), "DEBUG")
        try:
            cfgmod.ensure_state_dirs()
            atomic_write(cfgmod.state_dir() / "firstboot-error.txt", msg + "\n", 0o600)
        except OSError:
            pass
        raise


def clear_firstboot_error():
    try:
        (cfgmod.state_dir() / "firstboot-error.txt").unlink()
    except OSError:
        pass


def firstboot_error():
    p = cfgmod.state_dir() / "firstboot-error.txt"
    try:
        return p.read_text(encoding="utf-8").strip()
    except OSError:
        return ""
