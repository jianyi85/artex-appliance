# Operations

Console, updates, rollbacks and backups. For hardening details, see [Security hardening](SECURITY.md).

## Console

`artex-console-tty1.service` and `artex-console-ttyS0.service` provide the same line-based interactive console on the VGA console and serial port. `getty@tty1` and `serial-getty@ttyS0` are masked so the appliance owns those consoles. Both services start after `artex-firstboot.service`. Log in with `root` or `artex-admin`; menu items cover status, network/hostname, timezone/NTP/DNS, passwords/SSH keys, service control/logs, updates/backups, shell, and reboot/shutdown.

BIOS and UEFI GRUB both use `console=tty0 console=ttyS0,115200n8` and serial output at 115200 baud. The Ubuntu cloud image's `50-cloudimg-settings.cfg` is removed so `/etc/default/grub` controls the console; its `40-force-partuuid.cfg` is retained with the root partition PARTUUID. Provisioning generates a real initrd (`initrd.img-7.0.0-48-generic`, loaded together with `microcode.cpio`) containing the AHCI and SCSI drivers needed for UEFI SATA and VMware/Proxmox disks (`ahci`, `mptspi`, `mptsas`, `mpt3sas`, `vmw_pvscsi`, `sym53c8xx`, `nvme`, `usb-storage`). The built-in `ata_piix`, `sd_mod`, `scsi_mod` and `virtio_blk` drivers cover BIOS IDE and virtio disks.

Serial interactive login (root login, status dashboard, return to the main menu, and logout back to the login prompt) was verified on both BIOS and UEFI boots. The password prompt disables echo on the console tty itself (`_read_secret` uses `termios` on the stdin fd), so passwords are not echoed on `tty1` or `ttyS0`.

[`../out/artex-console-preview.html`](../out/artex-console-preview.html) is a self-contained interactive preview of the console (10 screens). Boot/login, main menu and status are live excerpts from the serial boot logs; the other screens are reconstructed from `console_app.py` and labelled as mockups. The appliance console itself is plain text: 72-character `=` headers, numbered menus, and no ANSI colour in `console_app.py`. Systemd boot colours come from the OS boot log. The preview's VM Console bar is preview chrome, not part of the appliance console, and it shows the raw text stream rather than an 80-column terminal wrap. Password input is hidden on the console, so those prompts are shown without echo.

## Updates

### Online GHCR updates (primary)

`artex-update.py --online [--tag vX.Y.Z]` (or console menu 6 → option 2) is the primary upgrade path:

1. Fetches the latest GitHub release (or a requested tag) from `BaaRai/ARTEX`.
2. Fetches that release's `docker-compose.ghcr.yml` and `.env.example`.
3. Validates the compose file (required services, image provenance, digest-pinned PostgreSQL, security settings, internal networks).
4. Validates the candidate environment with `docker compose config`.
5. Pulls the four ARTEX images from GHCR and the compose-pinned PostgreSQL digest, retags PostgreSQL to `postgres:16-alpine`, and verifies image labels/revisions/source and digests.
6. Creates a pre-update backup including a PostgreSQL dump (`require_dump=True`); aborts if the dump fails.
7. Stops the stack, installs the new compose/env defaults, starts with `--pull never`, and verifies `/api/health`, `/api/ready`, and the running ARTEX image version/source.
8. On failure, restores the pre-update backup and restarts the stack; database, keys, data and appliance scripts are restored.

`ARTEX_UPDATE_CHECK=0` in the appliance `.env`; ARTEX's own update banner is disabled.

**Verified exercise (not a real older-release upgrade):** with `config.json` set to `0.7.2` while the baked images were `0.7.3`, `artex-update.py --online v0.7.3` fetched the release compose/env, pulled all four ARTEX images and the compose-pinned PostgreSQL digest, created a pre-update backup, applied, restarted, and passed `/api/health`, `/api/ready` and version checks. Because the configured tag was artificially older than the baked images, that backup recorded the baked PostgreSQL digest (`a21b89...`) rather than a running pre-upgrade digest; it is not a clean rollback point. A real upgrade from an older ARTEX release was not available in this test.

### Offline update bundles (fallback)

`artex-update.py --bundle /path/to/artex-appliance-update-1.0.0-artex-0.7.3.tar.gz` (console menu 6 → option 3) is for air-gapped or GHCR-unreachable hosts. The bundle contains:

- `manifest.json` (schema 1, appliance/ARTEX versions, `postgres_image_id`, baked image IDs)
- `SHA256SUMS`
- `docker-compose.ghcr.yml` and `.env.example` from the release
- `appliance.tar.gz` (appliance scripts, excluding baked images)
- `images.tar.gz` (the five `linux/amd64` images)

The updater verifies SHA256SUMS and the manifest before loading images, verifies labels and image IDs, creates a pre-update backup, applies the bundle, starts the stack, and verifies health/version. On failure it rolls back automatically. A newer appliance script archive in the bundle replaces `/opt/artex-appliance` while preserving the baked images directory.

**Verified:** a same-version bundle (0.7.3) was installed from `/var/tmp/artex-update.tar.gz`; the updater created a pre-update backup recording the running PostgreSQL digest (`e7642ac3...`), loaded the baked images, retagged PostgreSQL to the bundle digest, applied the bundle, and passed health/ready. `--rollback` restored the pre-offline config (online update state) and PostgreSQL tag `e7642ac3...`, restored the dump transactionally, and passed health/ready. Unit tests cover older-bundle rejection and no `appliance_version` downgrade.

### Ubuntu OS updates

`artex-update.py --os-update` applies point/security updates with `apt-get upgrade` (non-interactive, keeping existing config), without auto-reboot.

### Rollback

`artex-update.py --rollback [backup-path]` restores the latest pre-update backup (or a chosen backup), starts the stack, and verifies health. Before stopping the stack it verifies the backup files against `manifest.json`, checks that `dump.sql.gz` is a valid dump, and confirms the recorded `postgres_image_id` exists locally. It then:

1. retags the recorded `postgres_image_id` as `postgres:16-alpine`;
2. replaces `/opt/artex-appliance` from `appliance.tar.gz` (preserving baked images) and restores `.env`, `compose.yml`, `overlay.yml`, `config.json` and `keys.tar.gz` (and `data.tar.gz` only when `restore_data=True` is passed to the library);
3. restores the dump into a temporary database (`artex_restore_tmp`), checks that the load completed, and only then renames it into place, keeping the old database until the swap succeeds;
4. starts the stack with `--pull never` and verifies health and the running version.

ARTEX's own schema migrations run automatically on start; a rollback to an older release restores the pre-upgrade dump before starting the old compose/images.

## Backups

`artex-backup.py create [--with-data]` (or console menu 6 → option 4) creates `/var/lib/artex-appliance/backups/<reason>-<timestamp>/` with:

- `dump.sql.gz` — `pg_dump` from the running PostgreSQL (required for pre-update backups)
- `keys.tar.gz` — ARTEX `./keys` (JWT/signing keys)
- `data.tar.gz` — ARTEX `./data` (only when requested)
- `env`, `compose.yml`, `overlay.yml`, `config.json`
- `appliance.tar.gz` — appliance scripts, excluding baked images
- `manifest.json` — versions, hashes, flags

Restore with `artex-backup.py restore <backup-path>` or `artex-update.py --rollback`. Backups are pruned to the most recent 8 by `prune_backups(keep=8)`; there is no `backup_keep` setting in `config.json`. Backups do not include the 2.2 GiB baked image archive; images are restored from the compose/bundle or re-pulled.
