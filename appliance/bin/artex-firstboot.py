#!/usr/bin/env python3
"""Apply deploy-time OVF properties and start ARTEX on first boot."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))

from artexlib import bootstrap, ovf  # noqa: E402


def main():
    if os.geteuid() != 0:
        print("artex-firstboot must run as root", file=sys.stderr)
        return 1
    args = sys.argv[1:]
    if "--boot" in args or not args:
        try:
            bootstrap.firstboot()
            return 0
        except Exception as e:
            print(f"first-boot failed: {e}", file=sys.stderr)
            return 1
    if "--props-file" in args:
        idx = args.index("--props-file")
        if idx + 1 >= len(args):
            print("--props-file requires a path", file=sys.stderr)
            return 2
        path = Path(args[idx + 1])
        try:
            props = ovf.parse_ovf_env(path.read_text(encoding="utf-8"))
            if not props:
                print(f"no OVF properties found in {path}", file=sys.stderr)
                return 1
            bootstrap.apply_properties(props, source=f"props-file:{path}")
            return 0
        except Exception as e:
            print(f"apply failed: {e}", file=sys.stderr)
            return 1
    print("usage: artex-firstboot.py --boot | --props-file OVF_ENV.xml", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
