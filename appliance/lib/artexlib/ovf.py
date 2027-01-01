"""Read deploy-time OVF properties from VMware or a seed ISO."""
from __future__ import annotations

import os
import shutil
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from . import config as cfgmod
from .util import read_text, run

OVF_ENV_NS = "http://schemas.dmtf.org/ovf/environment/1"


def _local(tag):
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def parse_ovf_env(xml_text: str):
    if not xml_text or not xml_text.strip():
        return {}
    try:
        root = ET.fromstring(xml_text.strip())
    except ET.ParseError:
        return {}
    if _local(root.tag) != "Environment":
        return {}
    props = {}
    for elem in root.iter():
        if _local(elem.tag) != "Property":
            continue
        key = None
        value = None
        for attr, val in elem.attrib.items():
            local = _local(attr)
            if local == "key":
                key = val
            elif local == "value":
                value = val
        if key is not None:
            props[key] = value if value is not None else ""
    return props


def _read_seed_iso():
    """Find a CD-ROM labelled 'OVF ENV' and read ovf-env.xml from it."""
    candidates = (
        "/dev/cdrom",
        "/dev/sr0",
        "/dev/sr1",
        "/dev/hdc",
        "/dev/disk/by-label/OVF ENV",
    )
    if not shutil.which("blkid") and not any(os.path.exists(p) for p in candidates):
        return None
    # blkid -L returns the device path for the filesystem label.
    dev = None
    if shutil.which("blkid"):
        p = run(["blkid", "-L", "OVF ENV"])
        if p.returncode == 0:
            dev = p.stdout.strip().splitlines()[0].strip() if p.stdout.strip() else None
    if not dev:
        for candidate in candidates:
            if os.path.exists(candidate):
                dev = candidate
                break
    if not dev:
        return None
    tmp = tempfile.mkdtemp(prefix="artex-ovf-")
    try:
        p = run(["mount", "-o", "ro", "-t", "iso9660", dev, tmp])
        if p.returncode != 0:
            p = run(["mount", "-o", "ro", dev, tmp])
        if p.returncode != 0:
            return None
        for name in ("ovf-env.xml", "OVF-ENV/ovf-env.xml"):
            path = Path(tmp) / name
            if path.is_file():
                return parse_ovf_env(path.read_text(encoding="utf-8"))
        return None
    finally:
        run(["umount", tmp])
        try:
            os.rmdir(tmp)
        except OSError:
            pass


def read_ovf_env():
    """Return (properties, source). Empty properties means no deploy-time source."""
    path = cfgmod.ovf_env_file()
    if path.is_file():
        props = parse_ovf_env(read_text(path))
        if props:
            return props, "state"

    # VMware vSphere/ESXi passes ProductSection properties via guestinfo.ovfEnv.
    if os.path.exists("/usr/bin/vmtoolsd") or os.path.exists("/usr/sbin/vmtoolsd"):
        p = run(["vmtoolsd", "--cmd", "info-get guestinfo.ovfEnv"])
        if p.returncode == 0:
            props = parse_ovf_env(p.stdout)
            if props:
                return props, "vmtoolsd"

    props = _read_seed_iso()
    if props:
        return props, "seed-iso"

    return {}, "none"


def property_descriptions():
    """Metadata used by the OVF template and documentation."""
    return [
        ("artex.hostname", "string", "artex-appliance", "Appliance hostname (DNS label, max 63 chars)"),
        ("artex.timezone", "string", "UTC", "IANA timezone, e.g. Europe/Berlin or UTC"),
        ("artex.ntp_servers", "string", "pool.ntp.org", "Comma-separated NTP servers"),
        ("artex.dns_servers", "string", "1.1.1.1,9.9.9.9", "Comma-separated DNS servers"),
        ("artex.network_interface", "string", "", "Guest NIC name; empty auto-detects the first non-loopback NIC"),
        ("artex.ip_address", "string", "", "Static IPv4/IPv6 CIDR, e.g. 192.168.1.50/24; empty uses DHCP"),
        ("artex.gateway", "string", "", "Default gateway for a static address; empty for DHCP"),
        ("artex.root_password", "password", "", "Root console password (required; at least 12 characters, 2 classes)"),
        ("artex.admin_password", "password", "", "artex-admin console/SSH-account password; empty uses root password"),
        ("artex.webui_password", "password", "", "ARTEX WebUI admin password (required; at least 12 characters)"),
        ("artex.ssh_public_key", "string", "", "Optional OpenSSH public key(s) for artex-admin (newline or semicolon separated)"),
        ("artex.worker_count", "string", "3", "Concurrent ARTEX worker agents (1-64)"),
        ("artex.worker_memory_mib", "string", "2048", "Memory limit per standard worker in MiB (512-32768)"),
        ("artex.heavy_worker_memory_mib", "string", "", "Optional heavy worker memory limit in MiB (> standard, <=32768)"),
        ("artex.heavy_task_concurrency", "string", "", "Optional maximum concurrent heavy tasks"),
        ("artex.mcp_memory_budget_mib", "string", "", "Optional resident Docker MCP memory budget in MiB"),
        ("artex.llm_provider", "string", "", "Optional LLM provider, e.g. anthropic, openai, bedrock-gateway"),
        ("artex.llm_model", "string", "", "Optional default LLM model"),
        ("artex.llm_base_url", "string", "", "Optional OpenAI-compatible endpoint URL"),
        ("artex.llm_api_key", "password", "", "Optional generic LLM API key (ARTEX_LLM_API_KEY)"),
        ("artex.anthropic_api_key", "password", "", "Optional Anthropic API key (ANTHROPIC_API_KEY)"),
        ("artex.openai_api_key", "password", "", "Optional OpenAI API key (OPENAI_API_KEY)"),
        ("artex.webui_bind_addr", "string", "0.0.0.0", "WebUI listen address (default all interfaces)"),
        ("artex.image_tag", "string", "0.7.3", "ARTEX release tag baked into this appliance; normally leave unchanged"),
    ]
