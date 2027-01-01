# Verification

Unit/structural tests live in `tests/test_appliance.py`. Run from the repository root:

```bash
python3 -m unittest -v tests/test_appliance.py
```

Result: 49 tests passed, 1 skipped (the seed ISO builder test is skipped when `genisoimage`/`xorriso`/`mkisofs` is unavailable, as on macOS). They cover OVF environment parsing, property-to-config mapping, password/hostname/network/worker validation, interface validation, `artex_tag` override, compose security/provenance validation against the v0.7.3 compose, offline bundle SHA/path checks, manifest hash checks, no `appliance_version` downgrade, older offline tag rejection, hardening idempotency, image ID manifest requirements, PostgreSQL digest checks, backup dump verification, tamper checks before `stack_down`, transactional database restore, PostgreSQL tag restore, console password echo-off, OVF template parsing/property parity, and OVA assembly with a synthetic VMDK.

Boot validation was performed in a privileged arm64 QEMU container with a 2 GiB x86_64 guest, a fresh copy of the provisioned disk, an `OVF ENV` seed ISO, and an SSH key. Both BIOS (`-machine pc`, IDE) and UEFI (`-machine q35`, OVMF pflash, SATA/AHCI) boots reached the console login with the generated initrd. Serial interactive login was exercised with `expect`: log in as `root`, open the status dashboard, return to the main menu, and log out to the login prompt. After first boot, both BIOS and UEFI guests passed:

- seed properties applied, baked images loaded, stack started, WebUI password initialized, no `firstboot-error.txt`
- SSH key-only login for `artex-admin`, root SSH rejected
- UFW active with one managed allow set for 22/8787 (IPv4 and IPv6), sshd hardening, sysctl and pwquality settings
- `/api/health`, `/api/ready`, `/api/auth/status`, login, authenticated health version `0.7.3`, and wrong-password `401`

The serial console password prompt was verified on the running BIOS guest with a direct serial socket client: the guest echoed the username but not the password. The console preview is in `out/artex-console-preview.html`; its boot/login, main menu and status screens are live excerpts, and its other screens are source-derived mockups.

The online GHCR update path was exercised by setting `config.json` to `0.7.2` while the baked images were `0.7.3`: `artex-update.py --online v0.7.3` pulled all four ARTEX images and the compose-pinned PostgreSQL digest, created a pre-update backup, applied, restarted, and passed health/ready/version checks. Because the configured tag was artificially older than the baked images, that backup recorded the baked PostgreSQL digest (`a21b89...`) rather than a running pre-upgrade digest; it is not a clean rollback point. A real upgrade from an older ARTEX release was not tested.

The offline update path was exercised with a same-version `0.7.3` bundle: the updater created a pre-update backup recording the running PostgreSQL digest (`e7642ac3...`), loaded the baked images, retagged PostgreSQL to the bundle digest, applied, and passed health/ready. `--rollback` restored the pre-offline config and PostgreSQL tag `e7642ac3...`, restored the dump transactionally, and passed health/ready. Data restoration (`backup_include_data=true`) was not exercised.
