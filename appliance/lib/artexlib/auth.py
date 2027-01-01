"""Console account authentication and password changes (root-owned appliance console)."""
from __future__ import annotations

import ctypes
import hmac
import os
import shutil
from pathlib import Path

from .util import log, run

_ALLOWED_USERS = ("root", "artex-admin")

try:
    _libcrypt = ctypes.CDLL("libcrypt.so.1")
except OSError:
    try:
        _libcrypt = ctypes.CDLL("libcrypt.so")
    except OSError:
        _libcrypt = None

if _libcrypt is not None:
    _libcrypt.crypt.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
    _libcrypt.crypt.restype = ctypes.c_char_p


def get_shadow_hash(username: str):
    if username not in _ALLOWED_USERS:
        return None
    try:
        with open("/etc/shadow", "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                parts = line.rstrip("\n").split(":")
                if len(parts) >= 2 and parts[0] == username:
                    h = parts[1]
                    if not h or h in ("!", "*", "!!") or h.startswith("!"):
                        return None
                    return h
    except OSError:
        return None
    return None


def _crypt_verify(password: str, stored: str) -> bool:
    if _libcrypt is not None:
        try:
            result = _libcrypt.crypt(password.encode("utf-8"), stored.encode("utf-8"))
            if result is None:
                return False
            return hmac.compare_digest(result.decode("utf-8", errors="replace"), stored)
        except Exception:
            return False
    try:
        import crypt  # type: ignore

        return hmac.compare_digest(crypt.crypt(password, stored), stored)
    except Exception:
        return False


def verify_password(username: str, password: str) -> bool:
    if not username or not password:
        return False
    stored = get_shadow_hash(username)
    if not stored:
        return False
    return _crypt_verify(password, stored)


def change_password(username: str, new_password: str):
    if username not in _ALLOWED_USERS:
        raise ValueError(f"unsupported account: {username}")
    if "\n" in new_password or "\r" in new_password:
        raise ValueError("password must not contain newlines")
    p = run(["chpasswd"], input_text=f"{username}:{new_password}\n")
    if p.returncode != 0:
        raise RuntimeError(f"chpasswd failed: {p.stderr.strip()[:500]}")
    log(f"password changed for {username}")


def add_ssh_key(key: str):
    home = Path("/home/artex-admin")
    ssh_dir = home / ".ssh"
    ssh_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    auth = ssh_dir / "authorized_keys"
    existing = ""
    if auth.is_file():
        existing = auth.read_text(encoding="utf-8")
    keys = [line.strip() for line in existing.splitlines() if line.strip()]
    if key.strip() not in keys:
        keys.append(key.strip())
    auth.write_text("\n".join(keys) + "\n", encoding="utf-8")
    os.chmod(auth, 0o600)
    if shutil.which("chown"):
        run(["chown", "-R", "artex-admin:artex-admin", str(ssh_dir)], check=False)
    log("SSH public key added for artex-admin")


def list_ssh_keys():
    auth = Path("/home/artex-admin/.ssh/authorized_keys")
    if not auth.is_file():
        return []
    return [line.strip() for line in auth.read_text(encoding="utf-8").splitlines() if line.strip()]
