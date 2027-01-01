"""ARTEX appliance interactive console (tty1 and serial ttyS0)."""
from __future__ import annotations

import getpass
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

from . import auth, backup, bootstrap, compose, config as cfgmod, health, system, update
from .util import log, run

PLAIN = "--plain" in sys.argv or os.environ.get("ARTEX_CONSOLE_PLAIN") == "1"
USER = "root"
LOGIN_ATTEMPTS = 0


def clear():
    if PLAIN:
        print("\n" + "=" * 72)
    else:
        print("\033[2J\033[H", end="")
        sys.stdout.flush()


def pause(msg="Press Enter to continue..."):
    try:
        input(msg)
    except EOFError:
        pass


def _read_secret(prompt):
    """Read a password from the console tty without echoing it.

    ``getpass`` prefers /dev/tty, which can point at a different terminal than
    the serial console owned by this service. Use the stdin fd directly so the
    password is hidden on both tty1 and ttyS0.
    """
    try:
        import termios
    except ImportError:
        return getpass.getpass(prompt)
    if not sys.stdin.isatty():
        return input(prompt)
    fd = sys.stdin.fileno()
    try:
        old = termios.tcgetattr(fd)
        new = old[:]
        new[3] &= ~termios.ECHO
        termios.tcsetattr(fd, termios.TCSAFLUSH, new)
    except termios.error:
        return input(prompt)
    sys.stdout.write(prompt)
    sys.stdout.flush()
    try:
        line = sys.stdin.readline()
        if line == "":
            raise EOFError
    finally:
        termios.tcsetattr(fd, termios.TCSAFLUSH, old)
        sys.stdout.write("\n")
        sys.stdout.flush()
    return line.rstrip("\n")


def ask(label, default="", required=False, secret=False):
    while True:
        suffix = f" [{default}]" if default else ""
        prompt = f"{label}{suffix}: "
        try:
            if secret:
                value = _read_secret(prompt)
            else:
                value = input(prompt)
        except EOFError:
            return default
        value = value.strip()
        if value == "":
            value = default
        if value == "" and required:
            print("  This value is required.")
            continue
        return value


def ask_yes(label, default="n"):
    value = ask(f"{label} (y/N)", default=default)
    return value.lower() in ("y", "yes")


def ask_password(label, required=True):
    while True:
        pw = ask(label, required=required, secret=True)
        if not pw:
            if not required:
                return ""
            continue
        confirm = ask(label + " (confirm)", secret=True)
        if pw != confirm:
            print("  Passwords do not match. Try again.")
            continue
        return pw


def header(title):
    clear()
    print("=" * 72)
    print(f"  ARTEX OVA Appliance Console — {title}")
    print("=" * 72)
    print()


def _host_ip():
    try:
        out = run(["hostname", "-I"]).stdout.strip()
        if out:
            return out.split()[0]
    except Exception:
        pass
    return "127.0.0.1"


def _stack_state_text():
    p = compose.compose("ps", timeout=30)
    if p.returncode != 0:
        return (p.stderr or p.stdout or "stack status unavailable").strip()
    lines = [line for line in (p.stdout or "").splitlines() if line.strip()]
    return "\n".join(lines[:20]) if lines else "no containers running"


def _stack_start():
    if system.systemd_running():
        p = run(["systemctl", "start", "artex-stack.service"])
        if p.returncode != 0:
            return False, p.stderr.strip()[:500]
        return True, "stack started"
    p = compose.stack_up(pull="never")
    return (p.returncode == 0), (p.stderr.strip()[-500:] if p.returncode != 0 else "stack started")


def _stack_stop():
    if system.systemd_running():
        p = run(["systemctl", "stop", "artex-stack.service"])
        if p.returncode != 0:
            return False, p.stderr.strip()[:500]
        return True, "stack stopped"
    p = compose.stack_down()
    return (p.returncode == 0), (p.stderr.strip()[-500:] if p.returncode != 0 else "stack stopped")


def _stack_restart():
    if system.systemd_running():
        p = run(["systemctl", "restart", "artex-stack.service"])
        if p.returncode != 0:
            return False, p.stderr.strip()[:500]
        return True, "stack restarted"
    compose.stack_down()
    p = compose.stack_up(pull="never")
    return (p.returncode == 0), (p.stderr.strip()[-500:] if p.returncode != 0 else "stack restarted")


def status_screen():
    header("Status")
    cfg = cfgmod.load_config() or dict(cfgmod.DEFAULT_CONFIG)
    ip = _host_ip()
    print(f"Hostname      : {cfg.get('hostname')}")
    print(f"Timezone      : {cfg.get('timezone')}")
    print(f"ARTEX version : {cfg.get('artex_version')} (image tag {cfg.get('image_tag')})")
    print(f"Appliance     : {cfg.get('appliance_version')}")
    print(f"WebUI         : http://{ip}:{cfg.get('webui_port', 8787)}")
    print(f"Worker count  : {cfg.get('worker_count')}")
    print(f"Worker memory : {cfg.get('worker_memory_mib')} MiB")
    if cfg.get("heavy_worker_memory_mib"):
        print(f"Heavy worker  : {cfg.get('heavy_worker_memory_mib')} MiB, concurrency {cfg.get('heavy_task_concurrency')}")
    print(f"WebUI ready   : {health.wait_health(timeout=5, interval=1, cfg=cfg)}")
    print()
    print("Containers:")
    print(_stack_state_text())
    if cfg.get("last_update"):
        lu = cfg["last_update"]
        print(f"\nLast update   : ARTEX {lu.get('artex_version')} ({lu.get('type')}) at {lu.get('at')}")
    pause()


def network_screen():
    header("Network & Hostname")
    cfg = cfgmod.load_config() or dict(cfgmod.DEFAULT_CONFIG)
    net = cfg.get("network", {})
    hostname = ask("Hostname", cfg.get("hostname", "artex-appliance"), required=True)
    iface = ask("Network interface (empty = auto-detect)", net.get("interface", ""))
    ip_cidr = ask("IP address/CIDR (empty = DHCP)", net.get("ip_cidr", ""))
    gateway = ask("Gateway (empty for DHCP)", net.get("gateway", ""))
    new = cfgmod.load_config() or dict(cfgmod.DEFAULT_CONFIG)
    new["hostname"] = hostname
    new["network"] = {"interface": iface, "ip_cidr": ip_cidr, "gateway": gateway}
    errors = cfgmod.validate_config(new)
    if errors:
        print("\nValidation errors:\n  " + "\n  ".join(errors))
        pause()
        return
    try:
        system.apply_hostname(new)
        system.apply_network(new)
        cfgmod.save_config(new)
        print("\nNetwork and hostname applied. Existing SSH sessions may be interrupted.")
    except Exception as e:
        print(f"\nApply failed: {e}")
    pause()


def time_screen():
    header("Timezone, NTP & DNS")
    cfg = cfgmod.load_config() or dict(cfgmod.DEFAULT_CONFIG)
    tz = ask("Timezone (IANA name)", cfg.get("timezone", "UTC"), required=True)
    ntp = ask("NTP servers (comma-separated)", ",".join(cfg.get("ntp_servers", [])), required=True)
    dns = ask("DNS servers (comma-separated)", ",".join(cfg.get("dns_servers", [])), required=True)
    new = cfgmod.load_config() or dict(cfgmod.DEFAULT_CONFIG)
    new["timezone"] = tz
    new["ntp_servers"] = cfgmod.parse_csv(ntp)
    new["dns_servers"] = cfgmod.parse_csv(dns)
    errors = cfgmod.validate_config(new)
    if errors:
        print("\nValidation errors:\n  " + "\n  ".join(errors))
        pause()
        return
    try:
        system.apply_timezone(new)
        system.apply_ntp(new)
        system.apply_dns(new)
        system.apply_network(new)
        cfgmod.save_config(new)
        print("\nTimezone, NTP and DNS applied.")
    except Exception as e:
        print(f"\nApply failed: {e}")
    pause()


def passwords_screen():
    header("Passwords & SSH Keys")
    print("[1] Change root console password")
    print("[2] Change artex-admin console password")
    print("[3] Change ARTEX WebUI admin password")
    print("[4] Add SSH public key for artex-admin")
    print("[5] Show SSH keys")
    print("[0] Back")
    choice = ask("Select", required=True)
    if choice == "1":
        pw = ask_password("New root password", required=True)
        errors = cfgmod.validate_password(pw, "root password", True)
        if errors:
            print("\n" + "\n".join(errors))
        else:
            try:
                auth.change_password("root", pw)
                print("\nRoot password changed.")
            except Exception as e:
                print(f"\nFailed: {e}")
    elif choice == "2":
        pw = ask_password("New artex-admin password", required=True)
        errors = cfgmod.validate_password(pw, "artex-admin password", True)
        if errors:
            print("\n" + "\n".join(errors))
        else:
            try:
                auth.change_password("artex-admin", pw)
                print("\nartex-admin password changed.")
            except Exception as e:
                print(f"\nFailed: {e}")
    elif choice == "3":
        old = ask("Current ARTEX WebUI password", required=True, secret=True)
        pw = ask_password("New ARTEX WebUI password", required=True)
        errors = cfgmod.validate_password(pw, "ARTEX WebUI password", False)
        if errors:
            print("\n" + "\n".join(errors))
        else:
            ok, msg = health.change_webui_password(old, pw)
            print(f"\n{'Success: ' + msg if ok else 'Failed: ' + msg}")
    elif choice == "4":
        key = ask("OpenSSH public key (single line)", required=True)
        errors = cfgmod.validate_ssh_keys([key])
        if errors:
            print("\n" + "\n".join(errors))
        else:
            try:
                auth.add_ssh_key(key)
                cfg = cfgmod.load_config() or dict(cfgmod.DEFAULT_CONFIG)
                keys = cfg.get("ssh_public_keys", [])
                if key not in keys:
                    keys.append(key)
                cfg["ssh_public_keys"] = keys
                cfgmod.save_config(cfg)
                print("\nSSH public key added for artex-admin.")
            except Exception as e:
                print(f"\nFailed: {e}")
    elif choice == "5":
        keys = auth.list_ssh_keys()
        if keys:
            for i, k in enumerate(keys, 1):
                print(f"{i}. {k}")
        else:
            print("No SSH public keys installed.")
    pause()


def service_screen():
    header("ARTEX Service Control & Logs")
    print("[1] Status")
    print("[2] Start")
    print("[3] Stop")
    print("[4] Restart")
    print("[5] Health and readiness")
    print("[6] Last 100 ARTEX log lines")
    print("[0] Back")
    choice = ask("Select", required=True)
    if choice == "1":
        print("\n" + _stack_state_text())
    elif choice in ("2", "3", "4"):
        fn = {"2": _stack_start, "3": _stack_stop, "4": _stack_restart}[choice]
        ok, msg = fn()
        print(f"\n{'OK: ' if ok else 'Failed: '}{msg}")
        if ok and choice in ("2", "4"):
            print(f"ARTEX ready: {health.wait_health(timeout=120, cfg=cfgmod.load_config())}")
    elif choice == "5":
        cfg = cfgmod.load_config() or dict(cfgmod.DEFAULT_CONFIG)
        hs, hb = health.http_json("GET", "/api/health", timeout=5, base_url=health.local_base_url(cfg))
        rs, rb = health.http_json("GET", "/api/ready", timeout=5, base_url=health.local_base_url(cfg))
        print(f"\n/api/health: {hs} {hb}\n/api/ready : {rs} {rb}")
    elif choice == "6":
        p = compose.compose("logs", "--tail=100", "--no-color", "artex", timeout=60)
        print("\n" + (p.stdout or "") + (p.stderr or ""))
    pause()


def backup_screen():
    header("Update & Backup")
    print("[1] Check for online ARTEX updates (BaaRai/ARTEX GitHub releases)")
    print("[2] Install online ARTEX update (GHCR images, primary)")
    print("[3] Install offline update bundle (.tar.gz, fallback)")
    print("[4] Create backup now")
    print("[5] List backups")
    print("[6] Roll back to a backup")
    print("[7] Apply Ubuntu point/security updates")
    print("[8] Reboot appliance")
    print("[0] Back")
    choice = ask("Select", required=True)
    if choice == "1":
        res = update.check_online()
        if not res.get("ok"):
            print(f"\nOnline check failed: {res.get('error')}")
        else:
            print(f"\nInstalled ARTEX: {res['current']}")
            print(f"Latest release  : {res['latest']} ({res.get('latest_tag')})")
            print(f"Update available: {res['update_available']}")
            if res.get("html_url"):
                print(f"Release page    : {res['html_url']}")
    elif choice == "2":
        res = update.check_online()
        if not res.get("ok"):
            print(f"\nOnline check failed: {res.get('error')}")
        elif not res["update_available"]:
            print(f"\nARTEX {res['current']} is already the latest release.")
        elif ask_yes(f"Update ARTEX {res['current']} to {res['latest']}? A backup will be created first", "n"):
            print("\nUpdating. Pulling images and creating a pre-upgrade backup; this may take several minutes...")
            ok, msg = update.install_online()
            print(f"\n{'Update succeeded: ' if ok else 'Update failed: '}{msg}")
    elif choice == "3":
        path = ask("Path to offline update bundle (.tar.gz)", required=True)
        if ask_yes(f"Apply offline bundle {path}? A backup will be created first", "n"):
            print("\nApplying offline bundle; this may take several minutes...")
            ok, msg = update.install_bundle(path)
            print(f"\n{'Update succeeded: ' if ok else 'Update failed: '}{msg}")
    elif choice == "4":
        with_data = ask_yes("Include the data/ directory in the backup archive?", "n")
        try:
            path = backup.create_backup("manual", with_data=with_data)
            print(f"\nBackup created: {path}")
        except Exception as e:
            print(f"\nBackup failed: {e}")
    elif choice == "5":
        items = backup.list_backups()
        if not items:
            print("\nNo backups found.")
        else:
            for i, item in enumerate(items, 1):
                m = item["manifest"]
                print(f"{i}. {item['name']}  ARTEX {m.get('artex_version')}  dump={m.get('dump')}  data={m.get('data')}  reason={m.get('reason')}")
    elif choice == "6":
        items = backup.list_backups()
        if not items:
            print("\nNo backups found.")
        else:
            print("\nBackups:")
            for i, item in enumerate(items, 1):
                print(f"{i}. {item['name']}  ARTEX {item['manifest'].get('artex_version')}")
            sel = ask("Backup number (empty = latest pre-update backup)", required=False)
            target = None
            if sel:
                try:
                    target = items[int(sel) - 1]["path"]
                except Exception:
                    print("\nInvalid selection.")
                    pause()
                    return
            else:
                latest = backup.latest_pre_update_backup() or backup.latest_backup()
                target = latest["path"] if latest else None
            if target and ask_yes(f"Roll back to {Path(target).name}? The stack will be restarted", "n"):
                ok, msg = update.rollback_to(target)
                print(f"\n{'Rollback succeeded: ' if ok else 'Rollback failed: '}{msg}")
    elif choice == "7":
        if ask_yes("Apply Ubuntu point/security updates now? This may take a while and may need a reboot", "n"):
            ok, msg = update.os_update()
            print(f"\n{'OK: ' if ok else 'Failed: '}{msg}")
    elif choice == "8":
        if ask_yes("Reboot the appliance now?", "n"):
            print("\nRebooting...")
            pause("Press Enter to reboot...")
            run(["systemctl", "reboot"])
            sys.exit(0)
    pause()


def shell_screen():
    header("Shell")
    print("Opening a login shell. Type 'exit' to return to the appliance console.")
    try:
        if USER == "root":
            subprocess.call(["bash", "-l"])
        else:
            subprocess.call(["su", "-", "artex-admin"])
    except Exception as e:
        print(f"Shell failed: {e}")
        pause()


def shutdown_screen():
    header("Reboot / Shutdown")
    print("[1] Reboot")
    print("[2] Shutdown")
    print("[0] Back")
    choice = ask("Select", required=True)
    if choice == "1" and ask_yes("Reboot the appliance now?", "n"):
        pause("Press Enter to reboot...")
        run(["systemctl", "reboot"])
        sys.exit(0)
    elif choice == "2" and ask_yes("Shut down the appliance now?", "n"):
        pause("Press Enter to shut down...")
        run(["systemctl", "poweroff"])
        sys.exit(0)
    pause()


def main_menu():
    while True:
        clear()
        cfg = cfgmod.load_config() or dict(cfgmod.DEFAULT_CONFIG)
        ip = _host_ip()
        print("=" * 72)
        print("  ARTEX OVA Appliance")
        print(f"  Host: {cfg.get('hostname')}   ARTEX: {cfg.get('artex_version')}   WebUI: http://{ip}:{cfg.get('webui_port', 8787)}")
        print(f"  Signed in as: {USER}")
        print("=" * 72)
        print()
        print("  1) Status dashboard")
        print("  2) Network & hostname")
        print("  3) Timezone, NTP & DNS")
        print("  4) Passwords & SSH keys")
        print("  5) ARTEX service control & logs")
        print("  6) Update & backup")
        print("  7) Open shell")
        print("  8) Reboot / shutdown")
        print("  0) Log out")
        print()
        choice = ask("Select", required=True)
        if choice == "1":
            status_screen()
        elif choice == "2":
            network_screen()
        elif choice == "3":
            time_screen()
        elif choice == "4":
            passwords_screen()
        elif choice == "5":
            service_screen()
        elif choice == "6":
            backup_screen()
        elif choice == "7":
            shell_screen()
        elif choice == "8":
            shutdown_screen()
        elif choice == "0":
            return
        else:
            print("Invalid selection.")
            pause()


def login_screen():
    global LOGIN_ATTEMPTS, USER
    while True:
        header("Login")
        print("Log in with root or artex-admin credentials.")
        username = ask("Username", "root", required=True)
        password = ask("Password", required=True, secret=True)
        if auth.verify_password(username, password):
            LOGIN_ATTEMPTS = 0
            USER = username
            return True
        LOGIN_ATTEMPTS += 1
        print("\nInvalid username or password.")
        if LOGIN_ATTEMPTS >= 5:
            print("Too many failed attempts. Waiting 30 seconds...")
            time.sleep(30)
            LOGIN_ATTEMPTS = 0
        pause("Press Enter to try again...")


def wizard_screen():
    while True:
        header("First-Run Configuration")
        err = bootstrap.firstboot_error()
        if err:
            print(f"Previous automatic first-boot attempt reported:\n  {err}\n")
        print("No deploy-time configuration was found. Enter the appliance settings.")
        print("Defaults are shown in brackets; press Enter to accept.\n")
        props = {}
        props["artex.hostname"] = ask("Hostname", "artex-appliance", required=True)
        props["artex.timezone"] = ask("Timezone (IANA)", "UTC", required=True)
        props["artex.ntp_servers"] = ask("NTP servers (comma-separated)", "pool.ntp.org", required=True)
        props["artex.dns_servers"] = ask("DNS servers (comma-separated)", "1.1.1.1,9.9.9.9", required=True)
        props["artex.network_interface"] = ask("Network interface (empty = auto-detect)", "")
        props["artex.ip_address"] = ask("IP address/CIDR (empty = DHCP)", "")
        props["artex.gateway"] = ask("Gateway (empty for DHCP)", "")
        root_pw = ask_password("Root console password (12+ chars, 2 character classes)", required=True)
        props["artex.root_password"] = root_pw
        props["artex.admin_password"] = ask_password("artex-admin password (empty = root password)", required=False)
        props["artex.webui_password"] = ask_password("ARTEX WebUI admin password (12+ chars)", required=True)
        props["artex.ssh_public_key"] = ask("SSH public key for artex-admin (optional)", "")
        props["artex.worker_count"] = ask("Concurrent ARTEX workers", "3", required=True)
        props["artex.worker_memory_mib"] = ask("Standard worker memory in MiB", "2048", required=True)
        if ask_yes("Configure optional heavy-worker, MCP and LLM settings now?", "n"):
            props["artex.heavy_worker_memory_mib"] = ask("Heavy worker memory in MiB (optional)", "")
            props["artex.heavy_task_concurrency"] = ask("Maximum concurrent heavy tasks (optional)", "")
            props["artex.mcp_memory_budget_mib"] = ask("Docker MCP memory budget in MiB (optional)", "")
            props["artex.llm_provider"] = ask("LLM provider (optional)", "")
            props["artex.llm_model"] = ask("LLM model (optional)", "")
            props["artex.llm_base_url"] = ask("LLM base URL (optional)", "")
            props["artex.llm_api_key"] = ask("Generic LLM API key (optional)", secret=True)
            props["artex.anthropic_api_key"] = ask("Anthropic API key (optional)", secret=True)
            props["artex.openai_api_key"] = ask("OpenAI API key (optional)", secret=True)

        cfg, secrets = cfgmod.properties_to_config(props)
        errors = cfgmod.validate_config(cfg, secrets)
        if errors:
            print("\nConfiguration errors:\n  " + "\n  ".join(errors))
            pause("Press Enter to re-enter the configuration...")
            continue
        print("\nApplying configuration and starting ARTEX. This can take several minutes...")
        bootstrap.clear_firstboot_error()
        try:
            bootstrap.apply_configuration(cfg, secrets, source="console-wizard")
            print("\nConfiguration applied successfully.")
            print(f"ARTEX WebUI: http://{_host_ip()}:{cfg.get('webui_port', 8787)}")
            pause("Press Enter to continue to login...")
            return
        except Exception as e:
            print(f"\nConfiguration failed: {e}")
            pause("Press Enter to retry...")


def run_console():
    if not cfgmod.load_config() or not (cfgmod.load_config() or {}).get("initialized"):
        wizard_screen()
    while True:
        login_screen()
        main_menu()
        USER = "root"


def main():
    try:
        run_console()
    except KeyboardInterrupt:
        print("\nInterrupted.")
    except EOFError:
        pass


if __name__ == "__main__":
    main()
