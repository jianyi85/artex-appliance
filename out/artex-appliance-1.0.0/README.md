# ARTEX OVA Appliance

> **Security disclaimer:** ARTEX is a red-team / security-research tool intended only for authorized security testing and research on systems you own or are permitted to test. It is a legitimate tool for defenders and researchers, but it can be misused; unauthorized access or unethical hacking is prohibited and may be illegal. The author/publisher takes no responsibility for how the tool is used. See [DISCLAIMER.md](../../DISCLAIMER.md) for the full disclaimer.

A self-contained ARTEX appliance for VMware (vSphere/ESXi, Workstation/Fusion) and Proxmox VE. It packages upstream **ARTEX v0.7.3** from [BaaRai/ARTEX](https://github.com/BaaRai/ARTEX) without modifying its application code, on **Ubuntu 26.04 LTS Minimal (amd64)**.

**This is a community-packaged appliance, not an official ARTEX OVA.** ARTEX upstream ships ZIP builds, SBOM and checksums, not an OVA.

## VM Console Preview

The appliance boots to a text console on `tty1` and serial `ttyS0`. These screenshots are live captures from the appliance's serial console:

![ARTEX OVA Appliance console — boot and login](../../out/artex-console-preview-boot.png)

![ARTEX OVA Appliance console — main menu](../../out/artex-console-preview-main.png)

The interactive preview, including additional source-derived mockups, is in [`out/artex-console-preview.html`](../../out/artex-console-preview.html).

## Quick start

1. **Download the release:** https://github.com/jianyi85/artex-appliance/releases/tag/v1.0.0
   - GitHub's per-release-asset limit rejects files of 2 GiB or more, so the 3.13 GB OVA and 2.30 GB offline bundle are split into two `.part` files each.
   - Download all four `.part` files plus `SHA256SUMS.parts`, `SHA256SUMS.originals` and `reassemble.py` from the release into one directory, then run:
     ```bash
     python3 reassemble.py
     ```
   - The script verifies each part's SHA256, concatenates the parts, and verifies the reassembled file's SHA256 against the original checksum.
2. **Import the OVA** into VMware vSphere/ESXi, Workstation/Fusion, or Proxmox VE. See [Deployment and VM sizing](../../docs/DEPLOY.md) for platform-specific steps and VM sizing tiers.
3. **Configure and start:** set the deploy-time OVF properties, or use the first-run console wizard on `tty1`/`ttyS0`. Then open `https://<vm-address>:8787` and log in as `ARTEX`.

The unpacked VMDK is inside the OVA and is not uploaded separately. The `build/` and `.chrome-tmp/` folders are excluded from the repository.

## Documentation

- [Documentation index](../../docs/README.md)
- [Deployment and VM sizing](../../docs/DEPLOY.md)
- [Operations: console, updates, rollbacks and backups](../../docs/OPERATIONS.md)
- [Security hardening](../../docs/SECURITY.md)
- [Build from source](../../docs/BUILD.md)
- [Verification and tests](../../docs/VERIFICATION.md)
- [Limitations](../../docs/LIMITATIONS.md)
- [Release and deliverables](../../docs/RELEASE.md)
- [Full disclaimer](../../DISCLAIMER.md)

## At a glance

| Item | Value |
| --- | --- |
| ARTEX | `0.7.3` (tag `v0.7.3`, revision `13afe834033e8f46014b60936cf97fd27581476d`) |
| Appliance | `1.0.0` |
| Base OS | Ubuntu 26.04 LTS Minimal cloud image, amd64, converted to a streamOptimized VMDK |
| Disk | 100 GiB sparse, streamOptimized VMDK |
| Baked images | `artex`, `artex-runner`, `artex-worker`, `artex-egress-proxy`, plus PostgreSQL 16 Alpine |
| Repository | https://github.com/jianyi85/artex-appliance |

For the full build notes and known limitations, see [Build from source](../../docs/BUILD.md) and [Limitations](../../docs/LIMITATIONS.md).
