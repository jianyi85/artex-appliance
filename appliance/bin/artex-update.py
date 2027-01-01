#!/usr/bin/env python3
"""ARTEX appliance update, backup and rollback CLI."""
import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))

from artexlib import backup, config as cfgmod, update  # noqa: E402


def require_root():
    if os.geteuid() != 0:
        print("this operation must run as root", file=sys.stderr)
        return False
    return True


def main():
    parser = argparse.ArgumentParser(description="ARTEX appliance update tool")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true", help="check GitHub for the latest ARTEX release")
    group.add_argument("--online", nargs="?", const="latest", metavar="TAG", help="install online GHCR update (default latest)")
    group.add_argument("--bundle", metavar="PATH", help="install an offline update bundle (.tar.gz)")
    group.add_argument("--rollback", nargs="?", const="latest", metavar="BACKUP", help="roll back to a backup (default latest pre-update)")
    group.add_argument("--backup", action="store_true", help="create a backup now")
    group.add_argument("--list-backups", action="store_true", help="list backups")
    group.add_argument("--status", action="store_true", help="show appliance status")
    group.add_argument("--os-update", action="store_true", help="apply Ubuntu point/security updates")
    parser.add_argument("--with-data", action="store_true", help="with --backup, include data/")
    args = parser.parse_args()

    if args.check:
        res = update.check_online()
        print(json.dumps(res, indent=2))
        return 0 if res.get("ok") else 1
    if args.status:
        cfg = cfgmod.load_config() or {}
        print(json.dumps({"config": cfg, "backups": backup.list_backups()}, indent=2, default=str))
        return 0
    if args.list_backups:
        for item in backup.list_backups():
            m = item["manifest"]
            print(f"{item['path']}  artex={m.get('artex_version')} reason={m.get('reason')} dump={m.get('dump')}")
        return 0
    if not require_root():
        return 1
    if args.online:
        tag = None if args.online == "latest" else args.online
        ok, msg = update.install_online(tag)
        print(msg)
        return 0 if ok else 1
    if args.bundle:
        ok, msg = update.install_bundle(args.bundle)
        print(msg)
        return 0 if ok else 1
    if args.rollback:
        target = None if args.rollback == "latest" else args.rollback
        ok, msg = update.rollback_to(target)
        print(msg)
        return 0 if ok else 1
    if args.backup:
        try:
            path = backup.create_backup("manual", with_data=args.with_data)
            print(f"backup created: {path}")
            return 0
        except Exception as e:
            print(f"backup failed: {e}", file=sys.stderr)
            return 1
    if args.os_update:
        ok, msg = update.os_update()
        print(msg)
        return 0 if ok else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
