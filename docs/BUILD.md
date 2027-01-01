# Build from source

Run these commands from the repository root.

The build is offline and does not require booting a build VM. On an ARM Mac, Docker Desktop runs the `linux/amd64` provisioning container through x86_64 emulation; the OVA assembly (VMDK conversion, OVF, manifest, tar) is file-level and runs on the host. The only x86_64-heavy step is boot validation with QEMU TCG.

Prerequisites:

- Docker with a privileged `linux/amd64` builder container (Ubuntu 26.04) for `provision.sh`
- Host `qemu-img` (Docker Desktop bundles one at `/Applications/Docker.app/Contents/MacOS/qemu-img`) and Python 3
- Network access to Ubuntu archives and GHCR to build the image cache/bundle

Steps:

```bash
# 1. Provision the raw disk in a privileged linux/amd64 container.
#    Example container:
docker run -d --name artex-provision --platform linux/amd64 \
  --privileged -v "$PWD:/appliance" ubuntu:26.04 sleep infinity
docker exec artex-provision bash /appliance/scripts/provision.sh

# 2. Build the OVA and unpacked directory on the host.
bash scripts/build-ova.sh

# 3. Build the offline update bundle on the host (requires host Docker with baked images).
bash scripts/make-bundle.sh
```

The provisioned disk is `build/work/artex-appliance.raw` (100 GiB sparse). `build-ova.sh` converts it to `build/work/artex-appliance-disk1.vmdk` with `qemu-img convert -f raw -O vmdk -o subformat=streamOptimized,adapter_type=lsilogic,compat6=on -c`, generates the OVF from `appliance/ovf/artex-appliance.ovf.template`, writes `artex-appliance.mf` and `SHA256SUMS`, and creates the OVA with Python's `tarfile` in USTAR format.

### Memory and native x86_64 CI fallback

The appliance build was done with about 4 GiB available: offline provisioning and OVA assembly are not memory-heavy. Boot validation uses QEMU TCG with a 2 GiB guest; if that is too slow or runs out of memory, use a native x86_64 GitHub Actions runner (or an x86_64 Linux host) to boot-test and build the AMD64 artifacts. GitHub Actions requires enabling the GitHub app/credentials; it is not used for this build.
