#!/usr/bin/env python3
"""Generate the ARTEX appliance OVF, manifest and OVA (tar) from the provisioned VMDK."""
from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import tarfile
from pathlib import Path


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--appliance-dir", required=True)
    parser.add_argument("--work", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--disk-gb", type=int, default=100)
    parser.add_argument("--version", default="1.0.0")
    parser.add_argument("--artex-version", default="0.7.3")
    args = parser.parse_args()

    appliance = Path(args.appliance_dir)
    work = Path(args.work)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    vmdk = work / "artex-appliance-disk1.vmdk"
    if not vmdk.is_file():
        raise SystemExit(f"missing VMDK: {vmdk}")
    template = (appliance / "ovf" / "artex-appliance.ovf.template").read_text(encoding="utf-8")
    ovf_text = (
        template.replace("@@DISK_FILE@@", "artex-appliance-disk1.vmdk")
        .replace("@@DISK_SIZE_BYTES@@", str(vmdk.stat().st_size))
        .replace("@@DISK_CAPACITY_GB@@", str(args.disk_gb))
        .replace("@@APPLIANCE_VERSION@@", args.version)
        .replace("@@ARTEX_VERSION@@", args.artex_version)
    )
    stage = work / "ova-stage"
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)
    ovf = stage / "artex-appliance.ovf"
    ovf.write_text(ovf_text, encoding="utf-8")
    ovf_sha = sha256(ovf)
    vmdk_sha = sha256(vmdk)
    mf = stage / "artex-appliance.mf"
    mf.write_text(
        f"SHA256(artex-appliance.ovf)= {ovf_sha}\n"
        f"SHA256(artex-appliance-disk1.vmdk)= {vmdk_sha}\n",
        encoding="utf-8",
    )
    sums = stage / "SHA256SUMS"
    sums.write_text(
        f"{ovf_sha}  artex-appliance.ovf\n"
        f"{vmdk_sha}  artex-appliance-disk1.vmdk\n"
        f"{sha256(mf)}  artex-appliance.mf\n",
        encoding="utf-8",
    )

    ova_name = f"artex-appliance-{args.version}-amd64.ova"
    ova = out / ova_name
    with tarfile.open(ova, "w", format=tarfile.USTAR_FORMAT) as tf:
        tf.add(ovf, arcname="artex-appliance.ovf")
        tf.add(mf, arcname="artex-appliance.mf")
        tf.add(vmdk, arcname="artex-appliance-disk1.vmdk")
        tf.add(sums, arcname="SHA256SUMS")
    print(f"OVA: {ova} ({ova.stat().st_size} bytes)")
    print(f"OVF sha256: {ovf_sha}")
    print(f"VMDK sha256: {vmdk_sha}")

    # Unpacked directory for ESXi Host Client / Proxmox import.
    unpacked = out / f"artex-appliance-{args.version}"
    if unpacked.exists():
        shutil.rmtree(unpacked)
    unpacked.mkdir(parents=True)
    shutil.copy2(ovf, unpacked / "artex-appliance.ovf")
    shutil.copy2(mf, unpacked / "artex-appliance.mf")
    shutil.copy2(sums, unpacked / "SHA256SUMS")
    try:
        os.link(vmdk, unpacked / "artex-appliance-disk1.vmdk")
    except OSError:
        shutil.copy2(vmdk, unpacked / "artex-appliance-disk1.vmdk")
    # Seed ISO helper and example are optional for Proxmox deployments.
    for name in ("make-seed-iso.sh", "ovf-env.example.xml"):
        src = appliance / "scripts" / name
        if src.is_file():
            shutil.copy2(src, unpacked / name)
    readme = Path(args.appliance_dir).parent / "README.md"
    if readme.is_file():
        shutil.copy2(readme, unpacked / "README.md")
    # Top-level checksum file for the deliverables.
    top = out / "SHA256SUMS"
    lines = []
    for path in sorted([ova, unpacked / "artex-appliance-disk1.vmdk"]):
        if path.is_file():
            lines.append(f"{sha256(path)}  {path.relative_to(out)}")
    top.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Unpacked: {unpacked}")
    print(f"Checksums: {top}")


if __name__ == "__main__":
    main()
