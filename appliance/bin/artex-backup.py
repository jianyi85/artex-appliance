#!/usr/bin/env python3
"""ARTEX appliance backup helper."""
import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))

from artexlib import backup  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description="ARTEX appliance backup helper")
    parser.add_argument("--now", action="store_true")
    parser.add_argument("--with-data", action="store_true")
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--restore", metavar="BACKUP")
    args = parser.parse_args()
    if args.now:
        if os.geteuid() != 0:
            print("backup must run as root", file=sys.stderr)
            return 1
        path = backup.create_backup("manual", with_data=args.with_data)
        print(f"backup created: {path}")
        return 0
    if args.list:
        for item in backup.list_backups():
            print(item["path"])
        return 0
    if args.restore:
        if os.geteuid() != 0:
            print("restore must run as root", file=sys.stderr)
            return 1
        backup.restore_backup(args.restore, verify=True)
        print("restore completed")
        return 0
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
