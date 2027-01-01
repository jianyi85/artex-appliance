# Limitations

Known caveats and unverified areas. This is a community-packaged appliance, not an official ARTEX OVA.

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
