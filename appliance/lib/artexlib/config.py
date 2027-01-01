"""Configuration, paths and .env handling for the ARTEX appliance."""
from __future__ import annotations

import ipaddress
import json
import os
import re
import secrets
import time
from pathlib import Path

try:
    from zoneinfo import ZoneInfo
except Exception:  # pragma: no cover
    ZoneInfo = None

from .util import atomic_write, parse_csv, parse_lines, read_text, timestamp

DEFAULT_APPLIANCE_DIR = "/opt/artex-appliance"
DEFAULT_STATE_DIR = "/var/lib/artex-appliance"

APPLIANCE_VERSION = "1.0.0"
ARTEX_VERSION = "0.7.3"
ARTEX_TAG = "v0.7.3"
ARTEX_REPO = "BaaRai/ARTEX"

DEFAULT_CONFIG = {
    "schema_version": 1,
    "appliance_version": APPLIANCE_VERSION,
    "artex_version": ARTEX_VERSION,
    "artex_tag": ARTEX_TAG,
    "image_tag": ARTEX_VERSION,
    "hostname": "artex-appliance",
    "timezone": "UTC",
    "ntp_servers": ["pool.ntp.org"],
    "dns_servers": ["1.1.1.1", "9.9.9.9"],
    "network": {"interface": "", "ip_cidr": "", "gateway": ""},
    "ssh_public_keys": [],
    "worker_count": 3,
    "worker_memory_mib": 2048,
    "heavy_worker_memory_mib": None,
    "heavy_task_concurrency": None,
    "mcp_memory_budget_mib": None,
    "llm": {"provider": "", "model": "", "base_url": ""},
    "llm_api_key_set": False,
    "anthropic_api_key_set": False,
    "openai_api_key_set": False,
    "webui_bind_addr": "0.0.0.0",
    "webui_port": 8787,
    "initialized": False,
    "webui_password_set": False,
    "backup_include_data": False,
    "created_at": "",
    "updated_at": "",
    "last_update": None,
}


def appliance_dir() -> Path:
    return Path(os.environ.get("ARTEX_APPLIANCE_DIR", DEFAULT_APPLIANCE_DIR))


def state_dir() -> Path:
    return Path(os.environ.get("ARTEX_APPLIANCE_STATE_DIR", DEFAULT_STATE_DIR))


def config_file() -> Path:
    return state_dir() / "config.json"


def env_file() -> Path:
    return state_dir() / ".env"


def compose_file() -> Path:
    return appliance_dir() / "compose" / "docker-compose.ghcr.yml"


def overlay_file() -> Path:
    return appliance_dir() / "compose" / "appliance-overlay.yml"


def backup_dir() -> Path:
    return state_dir() / "backups"


def update_dir() -> Path:
    return state_dir() / "updates"


def log_dir() -> Path:
    return state_dir() / "logs"


def ovf_env_file() -> Path:
    return state_dir() / "ovf-env.xml"


def baked_images_tar() -> Path:
    return appliance_dir() / "images" / "images.tar.gz"


def ensure_state_dirs():
    for p in (state_dir(), backup_dir(), update_dir(), log_dir()):
        p.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(p, 0o700)
        except OSError:
            pass


def load_config(path=None):
    p = Path(path) if path else config_file()
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    cfg.update(data)
    # nested defaults
    for key in ("network", "llm"):
        merged = dict(DEFAULT_CONFIG[key])
        if isinstance(data.get(key), dict):
            merged.update(data[key])
        cfg[key] = merged
    return cfg


def save_config(config, path=None):
    p = Path(path) if path else config_file()
    config = dict(config)
    config["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    if not config.get("created_at"):
        config["created_at"] = config["updated_at"]
    atomic_write(p, json.dumps(config, indent=2, sort_keys=True) + "\n", 0o600)
    return config


def _password_classes(pw: str):
    classes = 0
    if re.search(r"[a-z]", pw):
        classes += 1
    if re.search(r"[A-Z]", pw):
        classes += 1
    if re.search(r"[0-9]", pw):
        classes += 1
    if re.search(r"[^A-Za-z0-9]", pw):
        classes += 1
    return classes


def validate_password(pw: str, label: str, require_classes: bool = True):
    errors = []
    if not pw:
        return [f"{label} is required"]
    if "\n" in pw or "\r" in pw or any(ord(c) < 32 for c in pw):
        errors.append(f"{label} must not contain control characters or newlines")
    if len(pw) < 12:
        errors.append(f"{label} must be at least 12 characters")
    if len(pw.encode("utf-8")) > 72:
        errors.append(f"{label} must not exceed 72 bytes")
    if require_classes and _password_classes(pw) < 2:
        errors.append(
            f"{label} must contain at least two character classes (upper, lower, digit, symbol)"
        )
    return errors


def validate_hostname(name: str):
    if not name or len(name) > 63:
        return ["hostname must be 1-63 characters"]
    if not re.match(r"^[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?$", name):
        return ["hostname must contain only letters, digits and hyphens, and not start/end with a hyphen"]
    return []


def validate_timezone(tz: str):
    if not tz:
        return ["timezone is required"]
    if tz.startswith("/") or ".." in tz:
        return ["invalid timezone"]
    if ZoneInfo is not None:
        try:
            ZoneInfo(tz)
            return []
        except Exception:
            pass
    if not Path("/usr/share/zoneinfo", tz).is_file():
        return [f"unknown timezone: {tz}"]
    return []


def validate_ip(value: str, label: str):
    try:
        ipaddress.ip_address(value)
        return []
    except ValueError:
        return [f"{label} is not a valid IP address: {value}"]


def validate_cidr(value: str, label: str):
    try:
        ipaddress.ip_network(value, strict=False)
        return []
    except ValueError:
        return [f"{label} is not a valid CIDR: {value}"]


def validate_interface(name: str):
    if not name:
        return []
    if len(name) > 15:
        return ["network interface name must be at most 15 characters"]
    if not re.match(r"^[A-Za-z0-9][A-Za-z0-9._-]*$", name):
        return [
            "network interface name must contain only letters, digits, '.', '_' and '-', "
            "and must start with a letter or digit"
        ]
    return []


def validate_host_list(values, label: str):
    errors = []
    for value in values:
        if not value or any(ord(c) < 32 for c in value):
            errors.append(f"{label} contains an invalid entry")
            continue
        if re.search(r"\s", value):
            errors.append(f"{label} entry contains whitespace: {value}")
        elif value.startswith(("http://", "https://")):
            errors.append(f"{label} entry must be a hostname or IP, not a URL: {value}")
        elif not re.match(r"^[A-Za-z0-9.:_-]+$", value):
            errors.append(f"{label} entry is not a valid hostname or IP: {value}")
    return errors


def validate_ssh_keys(keys):
    errors = []
    allowed = (
        "ssh-ed25519",
        "ssh-rsa",
        "ecdsa-sha2-nistp256",
        "ecdsa-sha2-nistp384",
        "ecdsa-sha2-nistp521",
        "sk-ssh-ed25519@openssh.com",
        "sk-ecdsa-sha2-nistp256@openssh.com",
    )
    for key in keys:
        if any(ord(c) < 32 for c in key):
            errors.append("SSH public key contains control characters")
            continue
        parts = key.split()
        if len(parts) < 2 or parts[0] not in allowed:
            errors.append(f"unsupported or malformed SSH public key type: {parts[0] if parts else '(empty)'}")
    return errors


def validate_config(cfg, secrets=None):
    errors = []
    errors += validate_hostname(cfg.get("hostname", ""))
    errors += validate_timezone(cfg.get("timezone", ""))
    errors += validate_host_list(cfg.get("ntp_servers", []), "NTP servers")
    dns = cfg.get("dns_servers", [])
    for d in dns:
        errors += validate_ip(d, "DNS server")
    if not dns:
        errors.append("at least one DNS server is required")
    net = cfg.get("network", {})
    errors += validate_interface(net.get("interface", ""))
    ip_cidr = net.get("ip_cidr", "")
    gateway = net.get("gateway", "")
    if ip_cidr:
        errors += validate_cidr(ip_cidr, "IP address/CIDR")
        if not gateway:
            errors.append("gateway is required when a static IP address/CIDR is configured")
    if gateway:
        errors += validate_ip(gateway, "Gateway")
        if not ip_cidr:
            errors.append("gateway requires a static IP address/CIDR")
        elif not _same_family(ip_cidr, gateway):
            errors.append("gateway and IP address must use the same address family")
    if not isinstance(cfg.get("worker_count"), int) or not (1 <= cfg["worker_count"] <= 64):
        errors.append("worker_count must be an integer from 1 to 64")
    if not isinstance(cfg.get("worker_memory_mib"), int) or not (512 <= cfg["worker_memory_mib"] <= 32768):
        errors.append("worker_memory_mib must be an integer from 512 to 32768")
    heavy = cfg.get("heavy_worker_memory_mib")
    if heavy is not None:
        if not isinstance(heavy, int) or not (cfg["worker_memory_mib"] < heavy <= 32768):
            errors.append("heavy_worker_memory_mib must be an integer greater than worker_memory_mib and at most 32768")
    hc = cfg.get("heavy_task_concurrency")
    if hc is not None and (not isinstance(hc, int) or hc < 1):
        errors.append("heavy_task_concurrency must be a positive integer")
    mcp = cfg.get("mcp_memory_budget_mib")
    if mcp is not None and (not isinstance(mcp, int) or not (256 <= mcp <= 65536)):
        errors.append("mcp_memory_budget_mib must be an integer from 256 to 65536")
    bind = cfg.get("webui_bind_addr", "0.0.0.0")
    errors += validate_ip(bind, "WebUI bind address")
    if not isinstance(cfg.get("webui_port"), int) or not (1 <= cfg["webui_port"] <= 65535):
        errors.append("webui_port must be an integer from 1 to 65535")
    errors += validate_ssh_keys(cfg.get("ssh_public_keys", []))
    llm = cfg.get("llm", {})
    base_url = llm.get("base_url", "")
    if base_url and not base_url.startswith(("http://", "https://")):
        errors.append("LLM base URL must start with http:// or https://")
    if any(ord(c) < 32 for c in base_url):
        errors.append("LLM base URL contains control characters")
    if not re.match(r"^[A-Za-z0-9._-]+$", str(cfg.get("image_tag", ""))):
        errors.append("image_tag contains invalid characters")
    if secrets is not None:
        errors += validate_password(secrets.get("root_password", ""), "root password", True)
        errors += validate_password(secrets.get("admin_password", "") or secrets.get("root_password", ""), "appliance admin password", True)
        errors += validate_password(secrets.get("webui_password", ""), "ARTEX WebUI admin password", False)
    return errors


def _same_family(cidr, ip):
    try:
        return ipaddress.ip_network(cidr, strict=False).version == ipaddress.ip_address(ip).version
    except ValueError:
        return False


def parse_ssh_keys(value):
    if not value:
        return []
    keys = []
    for line in str(value).replace("\\n", "\n").splitlines():
        line = line.strip()
        if not line:
            continue
        # support semicolon separated keys on one line
        for part in line.split(";"):
            part = part.strip()
            if part:
                keys.append(part)
    return keys


def properties_to_config(props, base=None):
    """Map OVF properties to (config_without_secrets, secrets)."""
    props = dict(props or {})
    cfg = json.loads(json.dumps(base or DEFAULT_CONFIG))
    cfg["appliance_version"] = APPLIANCE_VERSION
    cfg["hostname"] = (props.get("artex.hostname") or cfg["hostname"]).strip()
    cfg["timezone"] = (props.get("artex.timezone") or cfg["timezone"]).strip()
    cfg["ntp_servers"] = parse_csv(props.get("artex.ntp_servers", "pool.ntp.org")) or ["pool.ntp.org"]
    cfg["dns_servers"] = parse_csv(props.get("artex.dns_servers", "1.1.1.1,9.9.9.9")) or ["1.1.1.1", "9.9.9.9"]
    cfg["network"] = {
        "interface": (props.get("artex.network_interface") or "").strip(),
        "ip_cidr": (props.get("artex.ip_address") or "").strip(),
        "gateway": (props.get("artex.gateway") or "").strip(),
    }
    cfg["ssh_public_keys"] = parse_ssh_keys(props.get("artex.ssh_public_key", ""))
    cfg["worker_count"] = _int_prop(props, "artex.worker_count", cfg["worker_count"])
    cfg["worker_memory_mib"] = _int_prop(props, "artex.worker_memory_mib", cfg["worker_memory_mib"])
    cfg["heavy_worker_memory_mib"] = _opt_int_prop(props, "artex.heavy_worker_memory_mib")
    cfg["heavy_task_concurrency"] = _opt_int_prop(props, "artex.heavy_task_concurrency")
    cfg["mcp_memory_budget_mib"] = _opt_int_prop(props, "artex.mcp_memory_budget_mib")
    cfg["webui_bind_addr"] = (props.get("artex.webui_bind_addr") or cfg["webui_bind_addr"]).strip()
    cfg["llm"] = {
        "provider": (props.get("artex.llm_provider") or "").strip(),
        "model": (props.get("artex.llm_model") or "").strip(),
        "base_url": (props.get("artex.llm_base_url") or "").strip(),
    }
    cfg["image_tag"] = (props.get("artex.image_tag") or cfg["image_tag"]).strip()
    cfg["artex_version"] = cfg["image_tag"]
    cfg["artex_tag"] = (
        "v" + cfg["image_tag"]
        if cfg["image_tag"].startswith(tuple("0123456789"))
        else cfg["image_tag"]
    )

    secrets = {
        "root_password": props.get("artex.root_password", "") or "",
        "admin_password": props.get("artex.admin_password", "") or "",
        "webui_password": props.get("artex.webui_password", "") or "",
        "anthropic_api_key": props.get("artex.anthropic_api_key", "") or "",
        "openai_api_key": props.get("artex.openai_api_key", "") or "",
        "llm_api_key": props.get("artex.llm_api_key", "") or "",
    }
    if not secrets["admin_password"]:
        secrets["admin_password"] = secrets["root_password"]
    cfg["llm_api_key_set"] = bool(secrets["llm_api_key"])
    cfg["anthropic_api_key_set"] = bool(secrets["anthropic_api_key"])
    cfg["openai_api_key_set"] = bool(secrets["openai_api_key"])
    return cfg, secrets


def _int_prop(props, key, default):
    raw = props.get(key)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        return int(str(raw).strip())
    except ValueError:
        return str(raw)


def _opt_int_prop(props, key):
    raw = props.get(key)
    if raw is None or str(raw).strip() == "":
        return None
    try:
        return int(str(raw).strip())
    except ValueError:
        return str(raw)


def read_env(path=None):
    p = Path(path) if path else env_file()
    values = {}
    for line in read_text(p).splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", k):
            continue
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
            v = v[1:-1]
        values[k] = v
    return values


def update_env(values, path=None, header=None):
    """Merge KEY=value updates into .env, preserving comments and other lines."""
    p = Path(path) if path else env_file()
    existing_lines = read_text(p).splitlines()
    remaining = dict(values)
    out = []
    for line in existing_lines:
        m = re.match(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$", line)
        if m and m.group(1) in remaining:
            key = m.group(1)
            val = remaining.pop(key)
            if val is None:
                continue
            out.append(f"{key}={val}")
        else:
            out.append(line)
    if remaining:
        if out and out[-1].strip() != "":
            out.append("")
        for key, val in remaining.items():
            if val is not None:
                out.append(f"{key}={val}")
    if not existing_lines and header:
        out = list(header) + out
    atomic_write(p, "\n".join(out) + "\n", 0o600)
    return p


def merge_env_defaults(example_text, path=None):
    """Add commented defaults for env keys that are not yet present."""
    p = Path(path) if path else env_file()
    existing = read_env(p)
    existing_text = read_text(p)
    out = []
    seen = set()
    for line in example_text.splitlines():
        raw = line.strip()
        if not raw:
            continue
        content = raw.lstrip("#").strip()
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", content)
        if not m:
            continue
        key = m.group(1)
        if key in existing or key in seen:
            continue
        seen.add(key)
        if key in existing_text:
            continue
        out.append("# " + content)
    if out:
        suffix = "\n# --- defaults merged from upstream .env.example ---\n" + "\n".join(out)
        atomic_write(p, existing_text.rstrip("\n") + suffix + "\n", 0o600)
    return p


def _random_secret(nbytes=24):
    return secrets.token_hex(nbytes)


def build_env_values(cfg, secrets=None, existing=None):
    """Return the managed .env values for an appliance configuration."""
    existing = dict(existing or {})
    secrets = dict(secrets or {})
    values = dict(existing)

    pg_pw = existing.get("POSTGRES_PASSWORD") or secrets.get("postgres_password") or _random_secret(24)
    runner_tok = existing.get("ARTEX_RUNNER_TOKEN") or secrets.get("runner_token") or _random_secret(24)
    values["POSTGRES_USER"] = "artex"
    values["POSTGRES_PASSWORD"] = pg_pw
    values["POSTGRES_DB"] = "artex"
    values["ARTEX_IMAGE_TAG"] = cfg.get("image_tag", ARTEX_VERSION)
    values["ARTEX_BIND_ADDR"] = cfg.get("webui_bind_addr", "0.0.0.0")
    values["ARTEX_RUNNER_TOKEN"] = runner_tok
    values["ARTEX_UPDATE_CHECK"] = "0"
    values["ARTEX_WORKER_MEMORY_MIB"] = str(cfg.get("worker_memory_mib", 2048))
    values["ARTEX_WORKER_HEAVY_MEMORY_MIB"] = (
        str(cfg["heavy_worker_memory_mib"]) if cfg.get("heavy_worker_memory_mib") is not None else ""
    )
    values["ARTEX_HEAVY_TASK_CONCURRENCY"] = (
        str(cfg["heavy_task_concurrency"]) if cfg.get("heavy_task_concurrency") is not None else ""
    )
    values["ARTEX_MCP_MEMORY_BUDGET_MIB"] = (
        str(cfg["mcp_memory_budget_mib"]) if cfg.get("mcp_memory_budget_mib") is not None else ""
    )

    llm = cfg.get("llm", {})
    values["ARTEX_LLM_PROVIDER"] = llm.get("provider", "")
    values["ARTEX_LLM_MODEL"] = llm.get("model", "")
    values["ARTEX_LLM_BASE_URL"] = llm.get("base_url", "")

    for key, secret_key in (
        ("ANTHROPIC_API_KEY", "anthropic_api_key"),
        ("OPENAI_API_KEY", "openai_api_key"),
        ("ARTEX_LLM_API_KEY", "llm_api_key"),
    ):
        if secrets.get(secret_key):
            values[key] = secrets[secret_key]
        elif key not in existing:
            values[key] = ""
    return values


def write_env(cfg, secrets=None, path=None, header=None):
    p = Path(path) if path else env_file()
    existing = read_env(p)
    values = build_env_values(cfg, secrets, existing)
    update_env(values, p, header=header)
    return values


def set_env_values(values, path=None):
    return update_env(values, Path(path) if path else env_file())


def header_lines():
    return [
        "# ARTEX appliance runtime configuration (mode 0600)",
        "# Generated by artex-firstboot; secrets are generated per appliance.",
        "",
    ]


def env_summary(cfg):
    """Non-secret configuration summary for logs."""
    return {
        "hostname": cfg.get("hostname"),
        "timezone": cfg.get("timezone"),
        "network": cfg.get("network"),
        "worker_count": cfg.get("worker_count"),
        "worker_memory_mib": cfg.get("worker_memory_mib"),
        "artex_version": cfg.get("artex_version"),
    }
