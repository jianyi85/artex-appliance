# ARTEX OVA Appliance

> **Security disclaimer:** ARTEX is a red-team / security-research tool intended only for authorized security testing and research on systems you own or are permitted to test. It is a legitimate tool for defenders and researchers, but it can be misused; unauthorized access or unethical hacking is prohibited and may be illegal. The author/publisher takes no responsibility for how the tool is used. See [DISCLAIMER.md](../../DISCLAIMER.md) for the full disclaimer.

This directory builds a self-contained ARTEX appliance for VMware (vSphere/ESXi, Workstation/Fusion) and Proxmox VE. It is **not an official ARTEX OVA**: ARTEX upstream ships ZIP builds, SBOM and checksums, not an OVA. The appliance packages upstream **ARTEX v0.7.3** from [BaaRai/ARTEX](https://github.com/BaaRai/ARTEX) without modifying its application code, on **Ubuntu 26.04 LTS Minimal (amd64)**.

- ARTEX version: `0.7.3` (tag `v0.7.3`, image revision `13afe834033e8f46014b60936cf97fd27581476d`)
- Appliance version: `1.0.0`
- Base OS: Ubuntu 26.04 LTS Minimal cloud image, amd64, converted to a streamOptimized VMDK
- ARTEX images baked in: `artex`, `artex-runner`, `artex-worker`, `artex-egress-proxy`, plus PostgreSQL 16 Alpine

## VM Console Preview

The appliance boots to a text console on `tty1` and serial `ttyS0`. These screenshots are live captures from the appliance's serial console:

![ARTEX OVA Appliance console — boot and login](../../out/artex-console-preview-boot.png)

![ARTEX OVA Appliance console — main menu](../../out/artex-console-preview-main.png)

The interactive preview, including additional source-derived mockups, is in [`../../out/artex-console-preview.html`](../../out/artex-console-preview.html).

## GitHub repository and release

Source, tests, README, previews and build scripts are in the private repository:
https://github.com/jianyi85/artex-appliance

The v1.0.0 release publishes the OVA and offline bundle:
https://github.com/jianyi85/artex-appliance/releases/tag/v1.0.0

GitHub's per-release-asset limit rejects files of 2 GiB or more, so the 3.13 GB OVA and 2.30 GB offline bundle are split into two `.part` files each. Download all four `.part` files plus `SHA256SUMS.parts`, `SHA256SUMS.originals` and `reassemble.py` from the release into one directory, then run:

```bash
python3 reassemble.py
```

The script verifies each part's SHA256, concatenates the parts, and verifies the reassembled file's SHA256 against the original checksum. The unpacked VMDK is inside the OVA and is not uploaded separately. The `build/` and `.chrome-tmp/` folders are excluded from the repository.

## Deliverables

| File | Purpose |
| --- | --- |
| `out/artex-appliance-1.0.0-amd64.ova` | OVA for VMware vSphere/ESXi, Workstation/Fusion, Proxmox VE import |
| `out/artex-appliance-1.0.0/` | Unpacked OVF/VMDK/MF/SHA256SUMS for ESXi Host Client and Proxmox |
| `out/artex-appliance-update-1.0.0-artex-0.7.3.tar.gz` | Offline update bundle (fallback when GitHub/GHCR is unreachable) |
| `out/SHA256SUMS` | Checksums for the OVA and offline bundle |
| `out/artex-console-preview.html` | Self-contained VM console preview (boot/login, main menu and status are live serial-log excerpts; other screens are source-derived mockups) |
| `out/artex-console-preview-boot.png` | Screenshot of the boot/login preview screen |
| `out/artex-console-preview-main.png` | Screenshot of the main-menu preview screen |

The OVA is a standard `ustar` tar containing `artex-appliance.ovf`, `artex-appliance.mf`, `artex-appliance-disk1.vmdk` and `SHA256SUMS`. The disk is 100 GiB, sparse and compressed inside the VMDK.

## VM sizing

| Tier | vCPU | RAM | Disk | Notes |
| --- | --- | --- | --- | --- |
| Minimum | 2 | 8 GiB | 60 GiB | Small lab/test; reduce worker count and memory in OVF properties |
| Recommended | 4 | 16 GiB | 100 GiB | OVF default; normal ARTEX use with 3 workers |
| Production | 8 | 32 GiB | 200 GiB | More concurrent workers/heavy tasks; resize disk and run `artex-growroot.sh` on first boot |

The OVF descriptor carries `4 vCPU / 16384 MiB / 100 GiB` and a SCSI disk + E1000 NIC, matching the OVF hardware. VMware and Proxmox read CPU/memory/disk from the OVF/OVA; adjust them after import if you need a different tier. If you grow the virtual disk, the appliance's `artex-growroot.service` expands partition 1 and the ext4 root filesystem on boot (requires `cloud-guest-utils`/`growpart`, installed).

## Deploy

### VMware vSphere / ESXi

1. Upload the OVA in the Host Client or use `ovftool`:
   ```bash
   ovftool --accept-license --powerOn out/artex-appliance-1.0.0-amd64.ova \
     'vsphere://user:pass@vc.example.com/Datacenter/vm/artex-appliance'
   ```
   `--powerOn` is optional; you can configure OVF properties first.
2. Set the deploy-time OVF properties (hostname, timezone, NTP, DNS, static IP/CIDR + gateway, root/admin password, WebUI admin password, optional SSH key, worker and LLM settings).
3. Power on. The first boot applies the properties, loads the baked images, starts ARTEX, sets the WebUI admin password, and starts the text console on `tty1` and serial `ttyS0`.
4. Open `https://<vm-address>:8787` and log in as `ARTEX` with the WebUI password you supplied. The console on `tty1` (vCenter/ESXi console) or serial `ttyS0` is the recovery and administration interface.

### VMware Workstation / Fusion

Import the OVA. Workstation/Fusion generally does not expose OVF properties the way vSphere does; if no properties are found, the appliance starts the interactive first-run wizard on the console. Enter the same settings there.

### Proxmox VE

Proxmox VE 8.2+ can import an OVA/OVF directly (Storage with `Import` content, or `qm importovf`). Proxmox does **not** automatically supply OVF runtime properties, so use one of these:

- **First-run wizard:** start the VM; if no seed ISO is attached, the console wizard asks for all required settings.
- **Seed ISO:** create an ISO labelled `OVF ENV` containing `ovf-env.xml`, attach it as a CD-ROM, and boot. Example:
  ```bash
  cat > props.env <<'EOF'
  artex.hostname=artex-test
  artex.timezone=UTC
  artex.ntp_servers=pool.ntp.org
  artex.dns_servers=1.1.1.1,9.9.9.9
  artex.ip_address=192.168.1.50/24
  artex.gateway=192.168.1.1
  artex.root_password=Change-This-Password-1
  artex.admin_password=Change-This-Password-1
  artex.webui_password=Change-This-Password-1
  artex.ssh_public_key='ssh-ed25519 AAAA... user@example'
  artex.worker_count=3
  artex.worker_memory_mib=2048
  EOF
  bash appliance/scripts/make-seed-iso.sh -o seed.iso props.env
  ```
  Then attach `seed.iso` to the VM as a CD-ROM (e.g. `qm set <vmid> --ide2 <storage>:iso/seed.iso`), boot, and remove it after first boot. `make-seed-iso.sh` needs `genisoimage`, `xorriso` or `mkisofs`.
- **CLI import:** `qm importovf <vmid> /path/to/artex-appliance.ovf <storage>` after extracting the OVA; then attach the seed ISO or use the console wizard.

## First boot

`artex-firstboot.service` runs once (`ConditionPathExists=!/var/lib/artex-appliance/config.json`). It reads deploy-time properties from, in order:

1. `/var/lib/artex-appliance/ovf-env.xml` (if pre-staged)
2. VMware Tools `guestinfo.ovfEnv` via `vmtoolsd`
3. A CD-ROM filesystem labelled `OVF ENV` containing `ovf-env.xml`

If properties are found, it validates them, applies hostname/timezone/NTP/DNS/network/passwords/SSH keys and hardening, writes `/var/lib/artex-appliance/.env`, loads the baked images, starts the Compose stack, initializes the ARTEX WebUI password using the setup token in the ARTEX logs, applies `worker_count`, and marks the appliance initialized. On failure, `/var/lib/artex-appliance/firstboot-error.txt` records the error and the console wizard can retry.

If no properties are found, first boot leaves the stack unconfigured and the interactive console wizard runs on `tty1`/`ttyS0`.

## Console

`artex-console-tty1.service` and `artex-console-ttyS0.service` provide the same line-based interactive console on the VGA console and serial port. `getty@tty1` and `serial-getty@ttyS0` are masked so the appliance owns those consoles. Both services start after `artex-firstboot.service`. Log in with `root` or `artex-admin`; menu items cover status, network/hostname, timezone/NTP/DNS, passwords/SSH keys, service control/logs, updates/backups, shell, and reboot/shutdown.

BIOS and UEFI GRUB both use `console=tty0 console=ttyS0,115200n8` and serial output at 115200 baud. The Ubuntu cloud image's `50-cloudimg-settings.cfg` is removed so `/etc/default/grub` controls the console; its `40-force-partuuid.cfg` is retained with the root partition PARTUUID. Provisioning generates a real initrd (`initrd.img-7.0.0-48-generic`, loaded together with `microcode.cpio`) containing the AHCI and SCSI drivers needed for UEFI SATA and VMware/Proxmox disks (`ahci`, `mptspi`, `mptsas`, `mpt3sas`, `vmw_pvscsi`, `sym53c8xx`, `nvme`, `usb-storage`). The built-in `ata_piix`, `sd_mod`, `scsi_mod` and `virtio_blk` drivers cover BIOS IDE and virtio disks.

Serial interactive login (root login, status dashboard, return to the main menu, and logout back to the login prompt) was verified on both BIOS and UEFI boots. The password prompt disables echo on the console tty itself (`_read_secret` uses `termios` on the stdin fd), so passwords are not echoed on `tty1` or `ttyS0`.

`out/artex-console-preview.html` is a self-contained interactive preview of the console (10 screens). Boot/login, main menu and status are live excerpts from the serial boot logs; the other screens are reconstructed from `console_app.py` and labelled as mockups. The appliance console itself is plain text: 72-character `=` headers, numbered menus, and no ANSI colour in `console_app.py`. Systemd boot colours come from the OS boot log. The preview's VM Console bar is preview chrome, not part of the appliance console, and it shows the raw text stream rather than an 80-column terminal wrap. Password input is hidden on the console, so those prompts are shown without echo.

## Security hardening

Applied by default during provisioning and re-applied on first boot:

- SSH drop-in `99-artex.conf`: `PermitRootLogin no`, `PasswordAuthentication no`, `AuthenticationMethods publickey`, `AllowUsers artex-admin`, modern key exchange/ciphers/MACs. The drop-in is validated with `sshd -t`; invalid settings are reverted.
- UFW: default inbound deny; allows `22/tcp` and `8787/tcp`; outgoing allowed. Hardening writes `DEFAULT_INPUT_POLICY="DROP"`, `DEFAULT_OUTPUT_POLICY="ACCEPT"`, `DEFAULT_FORWARD_POLICY="DROP"`, `IPV6="yes"` and `ENABLED=yes` directly to `/etc/default/ufw` and `/etc/ufw/ufw.conf`, and inserts managed allow blocks for 22/8787 into `user.rules` and `user6.rules`. It does not call the `ufw` CLI, so repeated runs are idempotent and do not duplicate rules; `ufw.service` applies the persisted rules at boot.
- sysctl drop-in: ptrace scope, kptr/dmesg restrictions, ASLR, protected links/fifos/regular files, IPv4/IPv6 redirect/source-route hardening, TCP syncookies. User namespaces are deliberately **not** disabled because ARTEX's sandbox needs them.
- `pwquality`: minlen 12, minclass 2, enforcing.
- Unattended security updates enabled, automatic reboot disabled (an appliance running tasks should not reboot itself).
- `cloud-init` and `snapd` removed; legacy `snapd`/getty services disabled.
- Compose security: `no-new-privileges:true` on ARTEX, `runner-net` and `capture-net` internal, ARTEX not attached to `egress-net`, capture proxy bound to `127.0.0.1:8788`.
- Appliance state (`/var/lib/artex-appliance`) is mode 0700; `.env`, `config.json`, keys and backups are 0600.

**SSH is key-only by default.** If you do not provide `artex.ssh_public_key`, SSH login is not available until you add a key through the console (menu 4) or a seed/Ovf property. Root SSH login is disabled; use `artex-admin`.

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

## Build

The build is offline and does not require booting a build VM. On an ARM Mac, Docker Desktop runs the `linux/amd64` provisioning container through x86_64 emulation; the OVA assembly (VMDK conversion, OVF, manifest, tar) is file-level and runs on the host. The only x86_64-heavy step is boot validation with QEMU TCG.

Prerequisites:

- Docker with a privileged `linux/amd64` builder container (Ubuntu 26.04) for `provision.sh`
- Host `qemu-img` (Docker Desktop bundles one at `/Applications/Docker.app/Contents/MacOS/qemu-img`) and Python 3
- Network access to Ubuntu archives and GHCR to build the image cache/bundle

Steps:

```bash
# 1. Provision the raw disk in a privileged linux/amd64 container.
#    Example container: docker run -d --name artex-provision --platform linux/amd64 \
#      --privileged -v "$PWD/artex-appliance:/appliance" ubuntu:26.04 sleep infinity
docker exec artex-provision bash /appliance/scripts/provision.sh

# 2. Build the OVA and unpacked directory on the host.
bash artex-appliance/scripts/build-ova.sh

# 3. Build the offline update bundle on the host (requires host Docker with baked images).
bash artex-appliance/scripts/make-bundle.sh
```

The provisioned disk is `build/work/artex-appliance.raw` (100 GiB sparse). `build-ova.sh` converts it to `build/work/artex-appliance-disk1.vmdk` with `qemu-img convert -f raw -O vmdk -o subformat=streamOptimized,adapter_type=lsilogic,compat6=on -c`, generates the OVF from `appliance/ovf/artex-appliance.ovf.template`, writes `artex-appliance.mf` and `SHA256SUMS`, and creates the OVA with Python's `tarfile` in USTAR format.

### Memory and native x86_64 CI fallback

The appliance build was done with about 4 GiB available: offline provisioning and OVA assembly are not memory-heavy. Boot validation uses QEMU TCG with a 2 GiB guest; if that is too slow or runs out of memory, use a native x86_64 GitHub Actions runner (or an x86_64 Linux host) to boot-test and build the AMD64 artifacts. GitHub Actions requires enabling the GitHub app/credentials; it is not used for this build.

## Verification

Unit/structural tests live in `tests/test_appliance.py`:

```bash
cd artex-appliance && python3 -m unittest -v tests/test_appliance.py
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

### Build notes and limitations

- This is a community-packaged appliance, not an official ARTEX release. ARTEX is AGPL-3.0; upstream source is unmodified.
- The OVF exposes 24 deploy-time properties (all required credentials plus optional SSH key, worker, MCP and LLM settings). `artex.root_password` and `artex.webui_password` are required; `artex.admin_password` falls back to the root password.
- Static IP requires a gateway; DHCP requires no gateway. The first non-loopback NIC is auto-detected when `artex.network_interface` is empty.
- The appliance's WebUI password initialization depends on ARTEX printing its setup token in `docker compose logs artex`. If the stack is already initialized with a different password, first boot reports an error and the console wizard can be used to reconcile.
- Online updates need outbound HTTPS to `api.github.com`, `raw.githubusercontent.com` and `ghcr.io`. Offline bundles are the fallback for air-gapped environments.
- Proxmox import does not inject OVF runtime properties; use a seed ISO or the first-run wizard. OVF property injection on Proxmox/Workstation was not tested.
- VMware Workstation/Fusion may not expose OVF properties; use the first-run wizard.
- SSH is key-only by default; provide a key in the OVF property or via the console.
- UEFI and VMware/Proxmox SCSI boot require the generated initrd. The Ubuntu cloud image's initrdless boot path does not include AHCI/SCSI drivers; provisioning installs `initramfs-tools`, retains the root PARTUUID pin, and generates `initrd.img-7.0.0-48-generic` with `ahci`, `mptspi`, `mptsas`, `mpt3sas`, `vmw_pvscsi`, `sym53c8xx`, `nvme` and `usb-storage`, loaded together with `microcode.cpio`. Built-in `ata_piix`, `sd_mod`, `scsi_mod` and `virtio_blk` cover BIOS IDE and virtio disks.
- The disk image's root filesystem is 98.9 GiB inside the 100 GiB disk. The baked image archive is about 2.2 GiB compressed, the OVA is about 3.13 GB, and the offline bundle is about 2.30 GB.
- Boot validation used QEMU TCG (x86_64 emulation on an ARM Mac) with a 2 GiB guest; first boot took about 17–19 minutes per guest. No OOM was observed. A native x86_64 host or CI runner is faster if available.
- The online update test was an artificial tag downgrade, not a real older-release upgrade; see Verification.
- The offline update test used a same-version bundle and did not exercise data restoration (`backup_include_data=false`).
- The console preview is a design reference: boot/login, main menu and status are live excerpts; the other screens are reconstructed from source and labelled mockups. The real console uses plain text with 72-character `=` headers and no ANSI colour.
