# Release and deliverables

## GitHub repository and release

Source, tests, README, previews and build scripts are in this repository:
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

The [release notes](https://github.com/jianyi85/artex-appliance/releases/tag/v1.0.0) include the original upload rejection message for the whole OVA.
