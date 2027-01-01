#!/usr/bin/env python3
"""Unit and structural tests for the ARTEX OVA appliance."""
from __future__ import annotations

import copy
import gzip
import hashlib
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest import mock
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "appliance" / "lib"))

from artexlib import backup, config, console_app, images, ovf, system, update  # noqa: E402


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


class ConfigTests(unittest.TestCase):
    def base_cfg(self):
        cfg = copy.deepcopy(config.DEFAULT_CONFIG)
        cfg["hostname"] = "artex-test"
        cfg["timezone"] = "UTC"
        cfg["network"] = {
            "interface": "ens33",
            "ip_cidr": "10.0.2.15/24",
            "gateway": "10.0.2.2",
        }
        cfg["ssh_public_keys"] = ["ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestKey user@example"]
        return cfg

    def base_secrets(self):
        return {
            "root_password": "Correct-Horse-Battery-9",
            "admin_password": "",
            "webui_password": "Correct-Horse-Battery-9",
        }

    def test_valid_config(self):
        errors = config.validate_config(self.base_cfg(), self.base_secrets())
        self.assertEqual(errors, [])

    def test_static_ip_requires_gateway(self):
        cfg = self.base_cfg()
        cfg["network"]["gateway"] = ""
        errors = config.validate_config(cfg)
        self.assertTrue(any("gateway is required" in e for e in errors), errors)

    def test_gateway_family_mismatch(self):
        cfg = self.base_cfg()
        cfg["network"]["gateway"] = "2001:db8::1"
        errors = config.validate_config(cfg)
        self.assertTrue(any("same address family" in e for e in errors), errors)

    def test_dhcp_no_gateway_is_valid(self):
        cfg = self.base_cfg()
        cfg["network"] = {"interface": "", "ip_cidr": "", "gateway": ""}
        self.assertEqual(config.validate_config(cfg), [])

    def test_invalid_hostname(self):
        for bad in ("-bad", "bad-", "bad host", "bad_host", ""):
            cfg = self.base_cfg()
            cfg["hostname"] = bad
            self.assertTrue(config.validate_config(cfg), bad)

    def test_network_interface_validation(self):
        cfg = self.base_cfg()
        for bad in ("ens33\n  evil: true", "ens 33", "-ens33", "ens33:1", "a" * 16):
            cfg["network"]["interface"] = bad
            errors = config.validate_config(cfg)
            self.assertTrue(any("network interface" in e for e in errors), (bad, errors))
        cfg["network"]["interface"] = "ens33.100"
        self.assertEqual(config.validate_config(cfg), [])

    def test_password_policy(self):
        self.assertEqual(config.validate_password("Correct-Horse-Battery-9", "pw"), [])
        self.assertTrue(config.validate_password("short", "pw"))
        self.assertTrue(config.validate_password("alllowercaseletters", "pw"))
        self.assertTrue(config.validate_password("Correct-Horse-Battery-9" * 4, "pw"))

    def test_webui_password_can_be_single_class(self):
        self.assertEqual(config.validate_password("correcthorsebattery9", "WebUI", False), [])

    def test_ssh_key_validation(self):
        self.assertEqual(config.validate_ssh_keys(["ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITest user@host"]), [])
        self.assertTrue(config.validate_ssh_keys(["not-a-key"]))
        self.assertTrue(config.validate_ssh_keys(["ssh-ed25519"]))
        self.assertTrue(config.validate_ssh_keys(["ssh-ed25519 bad\nkey"]))

    def test_worker_bounds(self):
        cfg = self.base_cfg()
        cfg["worker_count"] = 0
        cfg["worker_memory_mib"] = 100
        errors = config.validate_config(cfg)
        self.assertTrue(any("worker_count" in e for e in errors), errors)
        self.assertTrue(any("worker_memory_mib" in e for e in errors), errors)

    def test_properties_to_config(self):
        props = {
            "artex.hostname": "artex-test",
            "artex.timezone": "Europe/Berlin",
            "artex.ntp_servers": "pool.ntp.org,time.cloudflare.com",
            "artex.dns_servers": "10.0.2.3,1.1.1.1",
            "artex.network_interface": "ens33",
            "artex.ip_address": "10.0.2.15/24",
            "artex.gateway": "10.0.2.2",
            "artex.root_password": "Correct-Horse-Battery-9",
            "artex.admin_password": "",
            "artex.webui_password": "Correct-Horse-Battery-9",
            "artex.ssh_public_key": "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITest user@example",
            "artex.worker_count": "2",
            "artex.worker_memory_mib": "1024",
            "artex.heavy_worker_memory_mib": "4096",
            "artex.heavy_task_concurrency": "2",
            "artex.mcp_memory_budget_mib": "2048",
            "artex.llm_provider": "openai",
            "artex.llm_model": "gpt-test",
            "artex.llm_base_url": "https://example.invalid/v1",
            "artex.llm_api_key": "test-key",
            "artex.anthropic_api_key": "",
            "artex.openai_api_key": "sk-test",
            "artex.webui_bind_addr": "0.0.0.0",
            "artex.image_tag": "0.7.3",
        }
        cfg, secrets = config.properties_to_config(props)
        self.assertEqual(cfg["hostname"], "artex-test")
        self.assertEqual(cfg["timezone"], "Europe/Berlin")
        self.assertEqual(cfg["ntp_servers"], ["pool.ntp.org", "time.cloudflare.com"])
        self.assertEqual(cfg["dns_servers"], ["10.0.2.3", "1.1.1.1"])
        self.assertEqual(cfg["network"]["interface"], "ens33")
        self.assertEqual(cfg["network"]["ip_cidr"], "10.0.2.15/24")
        self.assertEqual(cfg["network"]["gateway"], "10.0.2.2")
        self.assertEqual(cfg["worker_count"], 2)
        self.assertEqual(cfg["worker_memory_mib"], 1024)
        self.assertEqual(cfg["heavy_worker_memory_mib"], 4096)
        self.assertEqual(cfg["heavy_task_concurrency"], 2)
        self.assertEqual(cfg["mcp_memory_budget_mib"], 2048)
        self.assertEqual(cfg["llm"]["provider"], "openai")
        self.assertEqual(cfg["llm"]["model"], "gpt-test")
        self.assertEqual(cfg["llm"]["base_url"], "https://example.invalid/v1")
        self.assertTrue(cfg["llm_api_key_set"])
        self.assertTrue(cfg["openai_api_key_set"])
        self.assertFalse(cfg["anthropic_api_key_set"])
        self.assertEqual(secrets["admin_password"], secrets["root_password"])
        self.assertEqual(secrets["llm_api_key"], "test-key")
        self.assertEqual(cfg["image_tag"], "0.7.3")
        self.assertEqual(cfg["artex_version"], "0.7.3")
        self.assertEqual(cfg["artex_tag"], "v0.7.3")
        self.assertEqual(config.validate_config(cfg, secrets), [])

    def test_properties_to_config_updates_artex_tag_when_image_tag_overridden(self):
        cfg, _ = config.properties_to_config({"artex.image_tag": "0.8.0"})
        self.assertEqual(cfg["image_tag"], "0.8.0")
        self.assertEqual(cfg["artex_version"], "0.8.0")
        self.assertEqual(cfg["artex_tag"], "v0.8.0")


class SystemConfigTests(unittest.TestCase):
    def test_generated_netplan_has_network_root_and_static_address(self):
        cfg = copy.deepcopy(config.DEFAULT_CONFIG)
        cfg["network"] = {"interface": "ens33", "ip_cidr": "10.0.2.15/24", "gateway": "10.0.2.2"}
        cfg["dns_servers"] = ["10.0.2.3"]
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(system, "ETC", Path(tmp)), mock.patch.dict(
                os.environ, {"ARTEX_APPLIANCE_SKIP_NETPLAN_APPLY": "1"}
            ):
                system.apply_network(cfg)
            text = (Path(tmp) / "netplan" / "01-artex.yaml").read_text(encoding="utf-8")
        lines = text.splitlines()
        self.assertEqual(lines[1], "network:")
        self.assertEqual(lines[2], "  version: 2")
        self.assertIn("  ethernets:\n    ens33:\n", text)
        self.assertIn("      dhcp4: false\n      dhcp6: false\n      addresses:\n        - 10.0.2.15/24\n", text)
        self.assertIn("      routes:\n        - to: default\n          via: 10.0.2.2\n", text)
        self.assertIn("      nameservers:\n        addresses:\n          - 10.0.2.3\n", text)

    def test_generated_netplan_dhcp(self):
        cfg = copy.deepcopy(config.DEFAULT_CONFIG)
        cfg["network"] = {"interface": "ens33", "ip_cidr": "", "gateway": ""}
        cfg["dns_servers"] = ["10.0.2.3"]
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(system, "ETC", Path(tmp)), mock.patch.dict(
                os.environ, {"ARTEX_APPLIANCE_SKIP_NETPLAN_APPLY": "1"}
            ):
                system.apply_network(cfg)
            text = (Path(tmp) / "netplan" / "01-artex.yaml").read_text(encoding="utf-8")
        self.assertIn("      dhcp4: true\n      dhcp6: false\n      dhcp4-overrides:\n        use-dns: false\n", text)
        self.assertIn("      nameservers:\n        addresses:\n          - 10.0.2.3\n", text)

    def test_apply_network_rejects_invalid_interface(self):
        cfg = copy.deepcopy(config.DEFAULT_CONFIG)
        cfg["network"] = {"interface": "ens33\n  evil: true", "ip_cidr": "", "gateway": ""}
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(system, "ETC", Path(tmp)), mock.patch.dict(
                os.environ, {"ARTEX_APPLIANCE_SKIP_NETPLAN_APPLY": "1"}
            ):
                with self.assertRaises(RuntimeError) as ctx:
                    system.apply_network(cfg)
        self.assertIn("network interface", str(ctx.exception))

    def test_chrony_config_uses_supported_leapseclist(self):
        cfg = copy.deepcopy(config.DEFAULT_CONFIG)
        cfg["ntp_servers"] = ["pool.ntp.org"]
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(system, "ETC", Path(tmp)), mock.patch.object(
                system, "systemd_running", return_value=False
            ):
                system.apply_ntp(cfg)
            text = (Path(tmp) / "chrony" / "chrony.conf").read_text(encoding="utf-8")
        self.assertIn("server pool.ntp.org iburst", text)
        self.assertIn("leapseclist /usr/share/zoneinfo/leap-seconds.list", text)
        self.assertNotIn("leapsfile", text)

    def test_firstboot_unit_does_not_wait_on_docker(self):
        unit = (ROOT / "appliance/systemd/artex-firstboot.service").read_text(encoding="utf-8")
        unit_header = unit.split("[Service]", 1)[0]
        self.assertNotIn("docker.service", unit_header)
        self.assertIn("After=network.target artex-growroot.service", unit_header)


class ConsoleSecretPromptTests(unittest.TestCase):
    def test_secret_prompt_disables_echo_and_restores(self):
        import io
        import termios

        old = [0, 0, 0, termios.ECHO | termios.ICANON, 0, 0, []]
        written = []

        def fake_tcgetattr(fd):
            self.assertEqual(fd, 99)
            return list(old)

        def fake_tcsetattr(fd, when, attrs):
            self.assertEqual(fd, 99)
            written.append((when, list(attrs)))

        class FakeTty:
            def isatty(self):
                return True

            def fileno(self):
                return 99

            def readline(self):
                return "s3cr3t\n"

        out = io.StringIO()
        with mock.patch.object(console_app.sys, "stdin", FakeTty()), \
             mock.patch.object(console_app.sys, "stdout", out), \
             mock.patch.object(termios, "tcgetattr", fake_tcgetattr), \
             mock.patch.object(termios, "tcsetattr", fake_tcsetattr):
            value = console_app._read_secret("Password: ")

        self.assertEqual(value, "s3cr3t")
        self.assertEqual(out.getvalue(), "Password: \n")
        self.assertEqual(len(written), 2)
        self.assertEqual(written[0][1][3] & termios.ECHO, 0)
        self.assertEqual(written[1][1][3] & termios.ECHO, termios.ECHO)


class UpdateTempDirTests(unittest.TestCase):
    def test_offline_bundle_extracts_under_update_dir_not_tmp(self):
        with tempfile.TemporaryDirectory() as tmp:
            bundle = Path(tmp) / "bundle.tar.gz"
            bundle.write_bytes(b"not a real bundle")
            with mock.patch.object(update.cfgmod, "load_config", return_value={"image_tag": "0.7.3"}), \
                 mock.patch.object(update, "_stack_running", return_value=True), \
                 mock.patch.object(update, "_check_free_space", return_value=None), \
                 mock.patch.object(update.cfgmod, "ensure_state_dirs"), \
                 mock.patch.object(update.cfgmod, "update_dir", return_value=Path(tmp)), \
                 mock.patch.object(update.tempfile, "mkdtemp", side_effect=RuntimeError("stop")) as mk:
                with self.assertRaises(RuntimeError):
                    update.install_bundle(bundle)
                self.assertEqual(mk.call_args.kwargs.get("dir"), tmp)
                self.assertTrue(mk.call_args.kwargs.get("prefix", "").startswith("artex-bundle-"))


class UpdateValidationTests(unittest.TestCase):
    def setUp(self):
        self.compose_text = (ROOT / "appliance" / "compose" / "docker-compose.ghcr.yml").read_text(encoding="utf-8")

    def _bundle_dir(self, tmp: Path, extra=None):
        files = {
            "manifest.json": b"{}\n",
            "docker-compose.ghcr.yml": self.compose_text.encode("utf-8"),
            ".env.example": b"ARTEX_IMAGE_TAG=0.7.3\n",
            "appliance.tar.gz": b"appliance",
            "images.tar.gz": b"images",
        }
        if extra:
            files.update(extra)
        for name, data in files.items():
            (tmp / name).write_bytes(data)
        lines = [f"{sha256_bytes(data)}  {name}" for name, data in sorted(files.items())]
        (tmp / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="utf-8")
        return files

    def test_offline_bundle_sha_rejects_path_traversal(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            self._bundle_dir(tmp)
            sums = tmp / "SHA256SUMS"
            sums.write_text(sums.read_text(encoding="utf-8") + f"{'0' * 64}  ../outside\n", encoding="utf-8")
            with self.assertRaises(RuntimeError) as ctx:
                update._verify_sha256sums(tmp, sums)
            self.assertIn("unsafe path", str(ctx.exception))

    def test_offline_bundle_sha_requires_all_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            self._bundle_dir(tmp)
            sums = tmp / "SHA256SUMS"
            lines = [ln for ln in sums.read_text(encoding="utf-8").splitlines() if not ln.endswith("  manifest.json")]
            sums.write_text("\n".join(lines) + "\n", encoding="utf-8")
            with self.assertRaises(RuntimeError) as ctx:
                update._verify_sha256sums(tmp, sums)
            self.assertIn("required bundle file not listed", str(ctx.exception))

    def test_offline_bundle_sha_rejects_unlisted_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            self._bundle_dir(tmp)
            (tmp / "extra.txt").write_text("extra", encoding="utf-8")
            with self.assertRaises(RuntimeError) as ctx:
                update._verify_sha256sums(tmp, tmp / "SHA256SUMS")
            self.assertIn("bundle file not listed", str(ctx.exception))

    def test_validate_manifest_checks_compose_hash_and_images(self):
        manifest = {
            "schema_version": 1,
            "image_tag": "0.7.3",
            "artex_tag": "v0.7.3",
            "compose_sha256": hashlib.sha256(self.compose_text.encode("utf-8")).hexdigest(),
            "images_tar_sha256": "a" * 64,
            "postgres_image_id": "sha256:" + "b" * 64,
            "images": {
                ref: {"id": "sha256:" + "c" * 64}
                for ref in images.expected_artex_images("0.7.3")
            },
        }
        manifest["images"]["postgres:16-alpine"] = {"id": manifest["postgres_image_id"]}
        self.assertEqual(update._validate_manifest(manifest, self.compose_text, "0.7.3"), [])
        tampered = dict(manifest)
        tampered["compose_sha256"] = "0" * 64
        errors = update._validate_manifest(tampered, self.compose_text, "0.7.3")
        self.assertTrue(any("compose_sha256" in e for e in errors), errors)
        missing_images = dict(manifest)
        missing_images["images"] = {}
        errors = update._validate_manifest(missing_images, self.compose_text, "0.7.3")
        self.assertTrue(any("no image ID entries" in e for e in errors), errors)

    def test_install_new_compose_does_not_downgrade_appliance_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "appliance.tar.gz"
            archive.write_bytes(b"appliance")
            saved = {}
            with mock.patch.object(update.cfgmod, "compose_file", return_value=Path(tmp) / "compose.yml"), \
                 mock.patch.object(update.cfgmod, "merge_env_defaults"), \
                 mock.patch.object(update.cfgmod, "set_env_values"), \
                 mock.patch.object(update, "atomic_write"), \
                 mock.patch.object(update.cfgmod, "load_config", return_value={"appliance_version": "1.0.0", "image_tag": "0.7.3"}), \
                 mock.patch.object(update.cfgmod, "save_config", side_effect=lambda c: saved.update(c)), \
                 mock.patch.object(update, "_appliance_archive_version", return_value="0.9.0"), \
                 mock.patch.object(update, "_install_appliance_archive") as install:
                cfg = update._install_new_compose(self.compose_text, "", "0.7.3", archive)
                self.assertFalse(install.called)
                self.assertEqual(cfg["appliance_version"], "1.0.0")
                self.assertEqual(saved["appliance_version"], "1.0.0")

    def test_offline_bundle_rejects_older_image_tag(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            bundle = tmp / "bundle.tar.gz"
            with tarfile.open(bundle, "w:gz") as tf:
                manifest = tmp / "manifest.json"
                manifest.write_text(json.dumps({"image_tag": "0.7.2"}), encoding="utf-8")
                tf.add(manifest, arcname="manifest.json")
                compose = tmp / "docker-compose.ghcr.yml"
                compose.write_text(self.compose_text, encoding="utf-8")
                tf.add(compose, arcname="docker-compose.ghcr.yml")
            with mock.patch.object(update.cfgmod, "load_config", return_value={"image_tag": "0.7.3"}), \
                 mock.patch.object(update, "_stack_running", return_value=True), \
                 mock.patch.object(update, "_check_free_space", return_value=None), \
                 mock.patch.object(update.cfgmod, "ensure_state_dirs"), \
                 mock.patch.object(update.cfgmod, "update_dir", return_value=tmp), \
                 mock.patch.object(update, "_verify_sha256sums", return_value=True), \
                 mock.patch.object(update, "_validate_manifest", return_value=[]):
                ok, msg = update.install_bundle(bundle)
                self.assertFalse(ok)
                self.assertIn("older than installed", msg)

    def test_hardening_does_not_use_ufw_default_cli(self):
        script = (ROOT / "appliance" / "bin" / "artex-hardening.sh").read_text(encoding="utf-8")
        self.assertNotRegex(script, r"(?m)^\s*ufw --force default")
        self.assertNotRegex(script, r"(?m)^\s*ufw --force enable")
        self.assertIn("DEFAULT_INPUT_POLICY", script)

    def test_hardening_ufw_writer_is_idempotent(self):
        script = (ROOT / "appliance" / "bin" / "artex-hardening.sh").read_text(encoding="utf-8")
        marker = 'python3 - "$file" "$chain" "$prefix" <<\'PY\''
        start = script.index(marker) + len(marker)
        end = script.index("\nPY\n", start)
        code = script[start:end]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "user.rules"
            path.write_text(
                "### RULES ###\n\n"
                "### tuple ### allow tcp 22 0.0.0.0/0 any 0.0.0.0/0 in\n"
                "-A ufw-user-input -p tcp --dport 22 -j ACCEPT\n"
                "# ARTEX appliance allow rules (managed)\n"
                "### tuple ### allow tcp 22 0.0.0.0/0 any 0.0.0.0/0 in\n"
                "-A ufw-user-input -p tcp --dport 22 -j ACCEPT\n"
                "### tuple ### allow tcp 8787 0.0.0.0/0 any 0.0.0.0/0 in\n"
                "-A ufw-user-input -p tcp --dport 8787 -j ACCEPT\n"
                "# ARTEX appliance allow rules end\n\n"
                "### END RULES ###\n",
                encoding="utf-8",
            )
            path.chmod(0o640)
            proc = subprocess.run(
                [sys.executable, "-", str(path), "ufw-user-input", "0.0.0.0"],
                input=code, capture_output=True, text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            out = path.read_text(encoding="utf-8")
            self.assertEqual(out.count("dport 22"), 1)
            self.assertEqual(out.count("dport 8787"), 1)
            self.assertEqual(out.count("# ARTEX appliance allow rules (managed)"), 1)
            self.assertEqual(out.count("# ARTEX appliance allow rules end"), 1)
            self.assertEqual(path.stat().st_mode & 0o777, 0o640)


class ImageVerificationTests(unittest.TestCase):
    def test_verify_image_ids_requires_manifest_entries(self):
        errors = images.verify_image_ids({}, "0.7.3", require_manifest=True)
        self.assertTrue(any("missing" in e or "no image entries" in e for e in errors), errors)
        errors = images.verify_image_ids(
            {"images": {"ghcr.io/baarai/artex:0.7.3": {}}}, "0.7.3", require_manifest=True
        )
        self.assertTrue(any("no image ID" in e for e in errors), errors)

    def test_verify_postgres_image_rejects_empty_repo_digests(self):
        digest = "sha256:" + "a" * 64
        with mock.patch.object(images, "inspect_image", return_value={"Id": "sha256:" + "b" * 64, "RepoDigests": []}):
            errors = images.verify_postgres_image(f"postgres:16-alpine@{digest}")
        self.assertTrue(any("digest mismatch" in e for e in errors), errors)


class BackupTests(unittest.TestCase):
    def test_verify_sql_dump_streams_valid_and_rejects_invalid(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            good = tmp / "good.sql.gz"
            with gzip.open(good, "wb") as f:
                f.write(b"CREATE TABLE t (id integer);\n")
            self.assertTrue(backup.verify_sql_dump(good))
            empty = tmp / "empty.sql.gz"
            with gzip.open(empty, "wb") as f:
                f.write(b"   \n")
            with self.assertRaises(RuntimeError):
                backup.verify_sql_dump(empty)
            bad = tmp / "bad.sql.gz"
            bad.write_bytes(b"not gzip")
            with self.assertRaises(RuntimeError):
                backup.verify_sql_dump(bad)

    def test_backup_file_verification_detects_tampering(self):
        with tempfile.TemporaryDirectory() as tmp:
            bdir = Path(tmp)
            dump = bdir / "dump.sql.gz"
            with gzip.open(dump, "wb") as f:
                f.write(b"CREATE TABLE t (id integer);\n")
            manifest = {"files": {"dump.sql.gz": sha256_file(dump)}}
            backup._verify_backup_files(bdir, manifest)
            dump.write_bytes(b"tampered")
            with self.assertRaises(RuntimeError) as ctx:
                backup._verify_backup_files(bdir, manifest)
            self.assertIn("checksum mismatch", str(ctx.exception))

    def test_restore_rejects_bad_checksum_before_stack_down(self):
        with tempfile.TemporaryDirectory() as tmp:
            bdir = Path(tmp)
            dump = bdir / "dump.sql.gz"
            with gzip.open(dump, "wb") as f:
                f.write(b"CREATE TABLE t (id integer);\n")
            manifest = {
                "dump": True,
                "appliance": False,
                "files": {"dump.sql.gz": "0" * 64},
            }
            (bdir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            with mock.patch.object(backup.compose, "stack_down") as down:
                with self.assertRaises(RuntimeError) as ctx:
                    backup.restore_backup(bdir, verify=True)
                self.assertIn("checksum mismatch", str(ctx.exception))
                self.assertFalse(down.called)

    def test_restore_rejects_missing_dump_before_stack_down(self):
        with tempfile.TemporaryDirectory() as tmp:
            bdir = Path(tmp)
            manifest = {"dump": True, "appliance": False, "files": {}}
            (bdir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            with mock.patch.object(backup.compose, "stack_down") as down:
                with self.assertRaises(RuntimeError) as ctx:
                    backup.restore_backup(bdir, verify=False)
                self.assertIn("dump.sql.gz is missing", str(ctx.exception))
                self.assertFalse(down.called)

    def test_restore_backup_restores_postgres_tag(self):
        with tempfile.TemporaryDirectory() as tmp:
            bdir = Path(tmp)
            dump = bdir / "dump.sql.gz"
            with gzip.open(dump, "wb") as f:
                f.write(b"CREATE TABLE t (id integer);\n")
            appliance_archive = bdir / "appliance.tar.gz"
            appliance_archive.write_bytes(b"archive")
            manifest = {
                "schema_version": 1,
                "artex_version": "0.7.3",
                "dump": True,
                "appliance": True,
                "postgres_image_id": "sha256:" + "b" * 64,
                "files": {
                    "dump.sql.gz": sha256_file(dump),
                    "appliance.tar.gz": sha256_file(appliance_archive),
                },
            }
            (bdir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            completed = subprocess.CompletedProcess([], 0, "", "")
            with mock.patch.object(backup.compose, "stack_down"), \
                 mock.patch.object(backup.compose, "stack_up", return_value=completed), \
                 mock.patch.object(backup, "_restore_appliance_archive"), \
                 mock.patch.object(backup, "_restore_file"), \
                 mock.patch.object(backup, "_restore_archive"), \
                 mock.patch.object(backup, "_restore_database", return_value=True), \
                 mock.patch.object(backup.images, "inspect_image", return_value={"Id": manifest["postgres_image_id"]}), \
                 mock.patch.object(backup, "run", return_value=completed) as run:
                restored = backup.restore_backup(bdir, verify=True)
                self.assertEqual(restored["artex_version"], "0.7.3")
                run.assert_called_once_with(
                    ["docker", "tag", manifest["postgres_image_id"], images.POSTGRES_TAG],
                    timeout=60,
                )

    def test_restore_database_failure_keeps_existing_database(self):
        with tempfile.TemporaryDirectory() as tmp:
            dump = Path(tmp) / "dump.sql.gz"
            with gzip.open(dump, "wb") as f:
                f.write(b"CREATE TABLE t (id integer);\n")
            completed = subprocess.CompletedProcess([], 0, "", "")
            class FakeProc:
                def __init__(self):
                    self.stdin = mock.MagicMock()
                    self.stdout = mock.MagicMock()
                    self.stderr = mock.MagicMock()
                    self.stderr.read.return_value = b"restore failed"
                def wait(self):
                    return 1
                def kill(self):
                    pass
            with mock.patch.object(backup.compose, "compose", return_value=completed) as compose, \
                 mock.patch.object(backup, "_wait_postgres", return_value=True), \
                 mock.patch.object(backup.subprocess, "Popen", return_value=FakeProc()), \
                 mock.patch.object(backup.compose, "compose_cmd", return_value=["docker", "compose"]):
                with self.assertRaises(RuntimeError) as ctx:
                    backup._restore_database(dump, "artex", "artex")
            self.assertIn("pg_restore failed", str(ctx.exception))
            sqls = [str(call.args[-1]) for call in compose.call_args_list if call.args]
            self.assertFalse(any("ALTER DATABASE" in sql for sql in sqls))
            self.assertFalse(any('DROP DATABASE IF EXISTS "artex"' in sql for sql in sqls))
            self.assertTrue(any('DROP DATABASE IF EXISTS "artex_restore_tmp"' in sql for sql in sqls))


class OvfTests(unittest.TestCase):
    def test_parse_ovf_env(self):
        xml = """<?xml version="1.0" encoding="UTF-8"?>
        <Environment xmlns="http://schemas.dmtf.org/ovf/environment/1"
                     xmlns:ovf="http://schemas.dmtf.org/ovf/environment/1">
          <PropertySection>
            <Property ovf:key="artex.hostname" ovf:value="artex-test"/>
            <Property ovf:key="artex.root_password" ovf:value="Correct-Horse-Battery-9"/>
            <Property ovf:key="artex.ip_address" ovf:value="10.0.2.15/24"/>
          </PropertySection>
        </Environment>"""
        props = ovf.parse_ovf_env(xml)
        self.assertEqual(props["artex.hostname"], "artex-test")
        self.assertEqual(props["artex.root_password"], "Correct-Horse-Battery-9")
        self.assertEqual(props["artex.ip_address"], "10.0.2.15/24")

    def test_parse_prefixed_environment(self):
        xml = """<oe:Environment xmlns:oe="http://schemas.dmtf.org/ovf/environment/1"
                              xmlns:ovf="http://schemas.dmtf.org/ovf/environment/1">
          <oe:PropertySection><oe:Property ovf:key="artex.hostname" ovf:value="x"/></oe:PropertySection>
        </oe:Environment>"""
        self.assertEqual(ovf.parse_ovf_env(xml), {"artex.hostname": "x"})

    def test_parse_invalid(self):
        self.assertEqual(ovf.parse_ovf_env(""), {})
        self.assertEqual(ovf.parse_ovf_env("<not-environment/>"), {})
        self.assertEqual(ovf.parse_ovf_env("<Environment>"), {})

    def test_template_properties_match_descriptions(self):
        template = ROOT / "appliance" / "ovf" / "artex-appliance.ovf.template"
        root = ET.parse(template).getroot()
        keys = []
        for elem in root.iter():
            local = elem.tag.rsplit("}", 1)[-1]
            if local == "Property":
                for attr, val in elem.attrib.items():
                    if attr.rsplit("}", 1)[-1] == "key":
                        keys.append(val)
        described = [k for k, *_ in ovf.property_descriptions()]
        self.assertEqual(len(keys), 24)
        self.assertEqual(set(keys), set(described))

    def test_template_xml_parses_and_placeholders_exist(self):
        template = ROOT / "appliance" / "ovf" / "artex-appliance.ovf.template"
        text = template.read_text(encoding="utf-8")
        root = ET.fromstring(text)
        local_root = root.tag.rsplit("}", 1)[-1]
        self.assertEqual(local_root, "Envelope")
        for placeholder in ("@@DISK_FILE@@", "@@DISK_SIZE_BYTES@@", "@@DISK_CAPACITY_GB@@",
                            "@@APPLIANCE_VERSION@@", "@@ARTEX_VERSION@@"):
            self.assertIn(placeholder, text)


class ComposeValidationTests(unittest.TestCase):
    def setUp(self):
        self.text = (ROOT / "appliance" / "compose" / "docker-compose.ghcr.yml").read_text(encoding="utf-8")

    def test_upstream_v073_compose_is_accepted(self):
        self.assertEqual(update.validate_compose_text(self.text), [])

    def test_egress_net_comment_is_not_a_false_positive(self):
        # Upstream has a comment mentioning egress-net inside the artex block.
        self.assertIn("The panel stays off egress-net", self.text)
        self.assertEqual(update.validate_compose_text(self.text), [])

    def test_artex_attached_to_egress_net_is_rejected(self):
        modified = self.text.replace("      - capture-net\n", "      - capture-net\n      - egress-net\n", 1)
        errors = update.validate_compose_text(modified)
        self.assertTrue(any("egress-net" in e for e in errors), errors)

    def test_missing_security_opt_is_rejected(self):
        modified = self.text.replace('      - "no-new-privileges:true"\n', "")
        errors = update.validate_compose_text(modified)
        self.assertTrue(any("no-new-privileges" in e for e in errors), errors)

    def test_postgres_must_be_digest_pinned(self):
        modified = self.text.replace("image: postgres:16-alpine@sha256:", "image: postgres:16-alpine # sha256:")
        errors = update.validate_compose_text(modified)
        self.assertTrue(any("digest-pinned" in e for e in errors), errors)

    def test_missing_service_is_rejected(self):
        modified = self.text.replace("  artex-worker:\n", "  artex-worker-renamed:\n", 1)
        errors = update.validate_compose_text(modified)
        self.assertTrue(any("artex-worker" in e for e in errors), errors)

    def test_required_services_present(self):
        for svc in update.EXPECTED_SERVICES:
            self.assertIn(svc, self.text)
            self.assertRegex(self.text, rf"(?m)^  {re.escape(svc)}:\s*$")


class BuildArtifactTests(unittest.TestCase):
    def test_make_ova_with_fake_vmdk(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            work = tmp / "work"
            out = tmp / "out"
            work.mkdir()
            vmdk = work / "artex-appliance-disk1.vmdk"
            vmdk.write_bytes(b"VMDK test payload " * 128)
            subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "scripts" / "make-ova.py"),
                    "--appliance-dir", str(ROOT / "appliance"),
                    "--work", str(work),
                    "--out", str(out),
                    "--disk-gb", "100",
                    "--version", "1.0.0",
                    "--artex-version", "0.7.3",
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            ova = out / "artex-appliance-1.0.0-amd64.ova"
            self.assertTrue(ova.is_file())
            with tarfile.open(ova, "r:") as tf:
                names = tf.getnames()
                self.assertEqual(names[:2], ["artex-appliance.ovf", "artex-appliance.mf"])
                self.assertIn("artex-appliance-disk1.vmdk", names)
                self.assertIn("SHA256SUMS", names)
                ovf_text = tf.extractfile("artex-appliance.ovf").read().decode("utf-8")
                self.assertNotIn("@@", ovf_text)
                root = ET.fromstring(ovf_text)
                self.assertEqual(root.tag.rsplit("}", 1)[-1], "Envelope")
                mf_text = tf.extractfile("artex-appliance.mf").read().decode("utf-8")
                sums_text = tf.extractfile("SHA256SUMS").read().decode("utf-8")
                self.assertIn("SHA256(artex-appliance.ovf)=", mf_text)
                self.assertIn("SHA256(artex-appliance-disk1.vmdk)=", mf_text)
                self.assertIn("  artex-appliance.ovf", sums_text)
                self.assertIn("  artex-appliance-disk1.vmdk", sums_text)
            unpacked = out / "artex-appliance-1.0.0"
            self.assertTrue((unpacked / "artex-appliance.ovf").is_file())
            self.assertTrue((unpacked / "artex-appliance-disk1.vmdk").is_file())
            self.assertEqual((unpacked / "artex-appliance-disk1.vmdk").read_bytes(), vmdk.read_bytes())
            # top-level SHA256SUMS must match the OVA bytes
            top = (out / "SHA256SUMS").read_text(encoding="utf-8")
            self.assertIn(f"{sha256_file(ova)}  artex-appliance-1.0.0-amd64.ova", top)

    def test_seed_iso_script_builds_iso_with_expected_label(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            props = tmp / "props.env"
            props.write_text(
                "artex.hostname=artex-test\n"
                "artex.ip_address=10.0.2.15/24\n"
                "artex.gateway=10.0.2.2\n"
                "artex.root_password=Correct-Horse-Battery-9\n",
                encoding="utf-8",
            )
            iso = tmp / "seed.iso"
            # Skip if no ISO builder is available (macOS host); the builder runs in Linux containers.
            script = ROOT / "appliance" / "scripts" / "make-seed-iso.sh"
            proc = subprocess.run(["bash", str(script), "-o", str(iso), str(props)], capture_output=True, text=True)
            if proc.returncode != 0 and "no ISO builder" in proc.stderr:
                self.skipTest("no genisoimage/xorriso/mkisofs on host")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertTrue(iso.is_file())


if __name__ == "__main__":
    unittest.main()
