# Deployment and VM sizing

> This is a community-packaged appliance, not an official ARTEX OVA. See the [disclaimer](../DISCLAIMER.md).

Download the release from the [README quick start](../README.md#quick-start) first.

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

For console usage and maintenance, see [Operations](OPERATIONS.md).
