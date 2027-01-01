#!/usr/bin/env python3
"""Wait for ARTEX and initialize its WebUI password on first boot."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))

from artexlib import init  # noqa: E402


def main():
    if os.geteuid() != 0:
        print("artex-init must run as root", file=sys.stderr)
        return 1
    password_file = None
    args = sys.argv[1:]
    if "--password-file" in args:
        idx = args.index("--password-file")
        if idx + 1 >= len(args):
            print("--password-file requires a path", file=sys.stderr)
            return 2
        password_file = args[idx + 1]
    try:
        init.boot_init(password_file=password_file)
        return 0
    except Exception as e:
        print(f"initialization failed: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
