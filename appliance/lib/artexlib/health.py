"""ARTEX HTTP API helpers used during first boot and updates."""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request

from . import compose, config as cfgmod
from .util import log

SETUP_TOKEN_RE = re.compile(r"Setup token[^\n:]*:\s*([A-Za-z0-9._~-]+)")


def local_base_url(cfg=None):
    cfg = cfg or cfgmod.load_config() or cfgmod.DEFAULT_CONFIG
    bind = cfg.get("webui_bind_addr", "0.0.0.0")
    host = "127.0.0.1" if bind in ("0.0.0.0", "::", "", "[::]") else bind
    port = int(cfg.get("webui_port", 8787))
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    return f"http://{host}:{port}"


def http_json(method, path, body=None, token=None, timeout=15, base_url=None):
    url = (base_url or local_base_url()) + path
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                return resp.status, json.loads(raw) if raw else {}
            except json.JSONDecodeError:
                return resp.status, raw
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            return e.code, json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            return e.code, raw
    except Exception as e:
        return 0, str(e)


def wait_health(timeout=240, interval=2, cfg=None):
    deadline = time.time() + timeout
    last = ""
    while time.time() < deadline:
        status, body = http_json("GET", "/api/health", timeout=5, base_url=local_base_url(cfg))
        if status == 200 and isinstance(body, dict) and body.get("ok") is True:
            return True
        last = f"health status={status} body={body}"
        time.sleep(interval)
    log(f"ARTEX health check timed out after {timeout}s: {last}", "ERROR")
    return False


def wait_ready(timeout=240, interval=2, cfg=None):
    deadline = time.time() + timeout
    last = ""
    while time.time() < deadline:
        status, body = http_json("GET", "/api/ready", timeout=5, base_url=local_base_url(cfg))
        if status == 200 and isinstance(body, dict) and body.get("ready") is True:
            return True
        last = f"ready status={status} body={body}"
        time.sleep(interval)
    log(f"ARTEX readiness check timed out after {timeout}s: {last}", "ERROR")
    return False


def setup_token_from_logs():
    text = compose.compose_text("logs", "--no-color", "artex")
    matches = SETUP_TOKEN_RE.findall(text)
    if matches:
        return matches[-1]
    return None


def wait_setup_token(timeout=180, interval=3):
    deadline = time.time() + timeout
    while time.time() < deadline:
        token = setup_token_from_logs()
        if token:
            return token
        time.sleep(interval)
    return None


def auth_status(cfg=None):
    status, body = http_json("GET", "/api/auth/status", base_url=local_base_url(cfg))
    return status, body


def login(password, username="ARTEX", cfg=None):
    status, body = http_json(
        "POST",
        "/api/auth/login",
        body={"username": username, "password": password},
        base_url=local_base_url(cfg),
    )
    if status == 200 and isinstance(body, dict) and body.get("token"):
        return body["token"]
    return None


def init_webui(password, token=None, timeout=180, cfg=None):
    """Set the first ARTEX WebUI password. Returns (ok, message, session_token)."""
    status, body = auth_status(cfg)
    initialized = status == 200 and isinstance(body, dict) and body.get("initialized") is True
    if initialized:
        tok = login(password, cfg=cfg)
        if tok:
            return True, "already initialized", tok
        return False, "ARTEX WebUI is already initialized with a different password", None
    if not token:
        token = wait_setup_token(timeout=timeout)
    if not token:
        return False, "setup token not found in ARTEX logs", None
    status, body = http_json(
        "POST",
        "/api/auth/init",
        body={"password": password, "setup_token": token},
        base_url=local_base_url(cfg),
    )
    if status == 200:
        tok = login(password, cfg=cfg)
        if not tok:
            return False, "password was initialized but login failed", None
        return True, "initialized", tok
    # A concurrent init may have set the password; verify it is ours.
    if status == 403 and isinstance(body, dict) and "already set" in str(body.get("error", "")):
        tok = login(password, cfg=cfg)
        if tok:
            return True, "already initialized", tok
    return False, f"init failed: status={status} body={body}", None


def apply_workers(count, token, cfg=None):
    status, body = http_json(
        "PUT",
        "/api/settings",
        body={"workers": int(count)},
        token=token,
        base_url=local_base_url(cfg),
    )
    if status in (200, 201, 204):
        return True, "workers applied"
    return False, f"settings failed: status={status} body={body}"


def change_webui_password(old_password, new_password, cfg=None):
    tok = login(old_password, cfg=cfg)
    if not tok:
        return False, "current ARTEX WebUI password is incorrect"
    status, body = http_json(
        "POST",
        "/api/auth/change-password",
        body={"old_password": old_password, "new_password": new_password},
        token=tok,
        base_url=local_base_url(cfg),
    )
    if status == 200:
        return True, "WebUI password changed"
    return False, f"change-password failed: status={status} body={body}"


def health_authenticated(token, cfg=None):
    status, body = http_json("GET", "/api/health", token=token, base_url=local_base_url(cfg))
    if status == 200 and isinstance(body, dict):
        return body
    return None
