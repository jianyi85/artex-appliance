#!/usr/bin/env bash
# Offline provisioning of the Ubuntu 26.04 minimal cloud image.
# Runs inside a privileged linux/amd64 container; no build VM is booted.
set -euo pipefail

APPLIANCE_DIR="${ARTEX_APPLIANCE_DIR:-/appliance}"
WORK="$APPLIANCE_DIR/build/work"
CACHE="$APPLIANCE_DIR/build/cache"
RAW="$WORK/artex-appliance.raw"
ROOT="$WORK/rootfs"
BOOT="$ROOT/boot"
ESP="$ROOT/boot/efi"

ROOT_START=2324480
BOOT_START=2048
ESP_START=2107392
SECTOR=512

LOOP_ROOT=""
LOOP_BOOT=""
LOOP_ESP=""
LOOP_DISK=""

log() { printf '[provision] %s\n' "$*"; }
cleanup() {
  set +e
  for m in "$ROOT/dev" "$ROOT/sys" "$ROOT/proc" "$ESP" "$BOOT" "$ROOT"; do
    if [ -n "$m" ] && mountpoint -q "$m" 2>/dev/null; then
      umount -R "$m" 2>/dev/null || umount -l "$m" 2>/dev/null
    fi
  done
  for l in "$LOOP_ESP" "$LOOP_BOOT" "$LOOP_ROOT" "$LOOP_DISK"; do
    [ -n "$l" ] && losetup -d "$l" 2>/dev/null
  done
}
trap cleanup EXIT

[ -f "$CACHE/ubuntu-base.raw" ] || { echo "missing $CACHE/ubuntu-base.raw" >&2; exit 1; }
mkdir -p "$WORK"
cleanup
set -e
rm -rf "$ROOT"
mkdir -p "$ROOT"

log "copying base raw image to $RAW"
cp --sparse=always "$CACHE/ubuntu-base.raw" "$RAW"
qemu-img resize -f raw "$RAW" 100G
log "raw image resized to 100 GiB"

# Expand partition 1 (root) to the end of the disk; keep BOOT/BIOS/ESP intact.
GUID="$(sgdisk -i 1 "$RAW" | sed -n 's/^Partition unique GUID: //p' | head -1)"
sgdisk -e "$RAW"
sgdisk -d 1 "$RAW"
sgdisk -n "1:${ROOT_START}:0" "$RAW"
sgdisk -t 1:8304 "$RAW"
sgdisk -c 1:cloudimg-rootfs "$RAW"
if [ -n "$GUID" ]; then
  sgdisk -u "1:$GUID" "$RAW"
fi
sgdisk -p "$RAW" | sed -n '1,30p'

ROOT_END="$(sgdisk -i 1 "$RAW" | sed -n 's/^Last sector: \([0-9]*\).*/\1/p' | head -1)"
ROOT_SECTORS=$((ROOT_END - ROOT_START + 1))
BOOT_END="$(sgdisk -i 13 "$RAW" | sed -n 's/^Last sector: \([0-9]*\).*/\1/p' | head -1)"
BOOT_SECTORS=$((BOOT_END - BOOT_START + 1))
ESP_END="$(sgdisk -i 15 "$RAW" | sed -n 's/^Last sector: \([0-9]*\).*/\1/p' | head -1)"
ESP_SECTORS=$((ESP_END - ESP_START + 1))
LOOP_ROOT="$(losetup -f --show -o $((ROOT_START * SECTOR)) --sizelimit $((ROOT_SECTORS * SECTOR)) "$RAW")"
LOOP_BOOT="$(losetup -f --show -o $((BOOT_START * SECTOR)) --sizelimit $((BOOT_SECTORS * SECTOR)) "$RAW")"
LOOP_ESP="$(losetup -f --show -o $((ESP_START * SECTOR)) --sizelimit $((ESP_SECTORS * SECTOR)) "$RAW")"
LOOP_DISK="$(losetup -f --show "$RAW")"
log "loops: root=$LOOP_ROOT boot=$LOOP_BOOT esp=$LOOP_ESP disk=$LOOP_DISK"

e2fsck -f -y "$LOOP_ROOT" || true
resize2fs "$LOOP_ROOT"
mount "$LOOP_ROOT" "$ROOT"
mkdir -p "$BOOT" "$ESP"
mount "$LOOP_BOOT" "$BOOT"
mount "$LOOP_ESP" "$ESP"

mount --rbind /dev "$ROOT/dev"
mount --rbind /sys "$ROOT/sys"
mount --bind /proc "$ROOT/proc"

# DNS for chroot apt: /etc/resolv.conf is a symlink into /run/systemd/resolve.
mkdir -p "$ROOT/run/systemd/resolve"
cp /etc/resolv.conf "$ROOT/run/systemd/resolve/stub-resolv.conf"

log "apt update in target rootfs"
chroot "$ROOT" env DEBIAN_FRONTEND=noninteractive HOME=/root PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
  apt-get -o Acquire::Retries=3 update -qq

log "installing appliance packages in target rootfs"
chroot "$ROOT" env DEBIAN_FRONTEND=noninteractive HOME=/root PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
  apt-get -y -qq --no-install-recommends install \
    open-vm-tools qemu-guest-agent \
    docker.io docker-compose-v2 docker-buildx \
    netplan.io \
    ufw libpam-pwquality cloud-guest-utils \
    chrony unattended-upgrades jq curl ca-certificates \
    openssh-server sudo grub-pc-bin grub-efi-amd64-bin initramfs-tools

log "removing cloud-init and snapd"
chroot "$ROOT" env DEBIAN_FRONTEND=noninteractive HOME=/root PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
  apt-get -y purge snapd cloud-init cloud-init-base >/dev/null 2>&1 || true
chroot "$ROOT" env DEBIAN_FRONTEND=noninteractive HOME=/root PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
  apt-get -y autoremove --purge >/dev/null 2>&1 || true
rm -rf "$ROOT/etc/cloud" "$ROOT/snap" "$ROOT/var/snap"
rm -f "$ROOT/etc/netplan/50-cloud-init.yaml" "$ROOT/etc/ssh/sshd_config.d/50-cloud-init.conf"

log "creating artex-admin account"
if ! chroot "$ROOT" id artex-admin >/dev/null 2>&1; then
  chroot "$ROOT" useradd -m -s /bin/bash -G sudo artex-admin
fi
chroot "$ROOT" usermod -s /bin/bash artex-admin

log "copying appliance files into /opt/artex-appliance"
mkdir -p "$ROOT/opt/artex-appliance"
cp -a "$APPLIANCE_DIR/appliance/." "$ROOT/opt/artex-appliance/"
mkdir -p "$ROOT/opt/artex-appliance/images"
cp "$WORK/images.tar.gz" "$ROOT/opt/artex-appliance/images/images.tar.gz"
cp "$WORK/baked-images.json" "$ROOT/opt/artex-appliance/images/images.manifest.json"
chmod 0700 "$ROOT/opt/artex-appliance/images"
chmod 0600 "$ROOT/opt/artex-appliance/images/images.tar.gz"
chmod 0600 "$ROOT/opt/artex-appliance/images/images.manifest.json"
find "$ROOT/opt/artex-appliance/bin" -type f \( -name '*.sh' -o -name '*.py' \) -exec chmod 0755 {} +

log "installing systemd units"
cp -a "$APPLIANCE_DIR/appliance/systemd/." "$ROOT/etc/systemd/system/"
for unit in \
  artex-growroot.service artex-firstboot.service artex-stack.service artex-init.service \
  artex-console-tty1.service artex-console-ttyS0.service \
  docker.service containerd.service ssh.service chrony.service \
  unattended-upgrades.service apparmor.service ufw.service \
  systemd-networkd.service systemd-resolved.service; do
  chroot "$ROOT" systemctl enable "$unit" >/dev/null 2>&1 || log "could not enable $unit"
done
chroot "$ROOT" systemctl disable systemd-timesyncd.service >/dev/null 2>&1 || true
chroot "$ROOT" systemctl mask getty@tty1.service serial-getty@ttyS0.service >/dev/null 2>&1 || true

log "generating SSH host keys"
chroot "$ROOT" ssh-keygen -A >/dev/null 2>&1 || true

log "applying default hardening inside image"
chroot "$ROOT" env ARTEX_APPLIANCE_STATE_DIR=/var/lib/artex-appliance \
  /opt/artex-appliance/bin/artex-hardening.sh 2>&1 | sed 's/^/  /' || true

log "setting default hostname and hosts"
printf 'artex-appliance\n' > "$ROOT/etc/hostname"
python3 - "$ROOT/etc/hosts" <<'PY'
import sys, re
p = sys.argv[1]
lines = open(p, encoding='utf-8').read().splitlines()
found = False
for i, line in enumerate(lines):
    if re.match(r'^127\.0\.1\.1\s+', line):
        lines[i] = '127.0.1.1 artex-appliance'
        found = True
if not found:
    lines.append('127.0.1.1 artex-appliance')
open(p, 'w', encoding='utf-8').write('\n'.join(lines) + '\n')
PY

log "configuring GRUB for VGA and serial console (BIOS + UEFI)"
python3 - "$ROOT/etc/default/grub" <<'PY'
import sys, re
p = sys.argv[1]
text = open(p, encoding='utf-8').read()
lines = text.splitlines()
out = []
for line in lines:
    s = line.strip()
    if s.startswith('GRUB_CMDLINE_LINUX_DEFAULT='):
        out.append('GRUB_CMDLINE_LINUX_DEFAULT="console=tty0 console=ttyS0,115200n8"')
    elif s.startswith('GRUB_CMDLINE_LINUX='):
        out.append('GRUB_CMDLINE_LINUX=""')
    elif s.startswith('GRUB_TERMINAL=') or s.startswith('#GRUB_TERMINAL='):
        continue
    elif s.startswith('GRUB_SERIAL_COMMAND=') or s.startswith('#GRUB_SERIAL_COMMAND='):
        continue
    elif s.startswith('GRUB_TIMEOUT='):
        out.append('GRUB_TIMEOUT=3')
    elif s.startswith('GRUB_TIMEOUT_STYLE='):
        out.append('GRUB_TIMEOUT_STYLE=menu')
    else:
        out.append(line)
out += [
    'GRUB_TERMINAL="console serial"',
    'GRUB_SERIAL_COMMAND="serial --unit=0 --speed=115200 --word=8 --parity=no --stop=1"',
]
open(p, 'w', encoding='utf-8').write('\n'.join(out) + '\n')
PY

# The Ubuntu minimal cloud image already ships working BIOS (core.img in the
# GPT BIOS-boot partition) and UEFI (ESP) GRUB boot code. Preserve it; rebuilding
# core.img inside the chroot produced a non-booting image in testing.
log "keeping Ubuntu base image GRUB BIOS/UEFI boot code"

# The cloud image ships 50-cloudimg-settings.cfg, which overrides the serial
# console command line with console=tty1 console=ttyS0 and disables serial
# GRUB output. Remove it so /etc/default/grub controls the appliance console.
rm -f "$ROOT/etc/default/grub.d/50-cloudimg-settings.cfg"

# The cloud image ships 40-force-partuuid.cfg, which pins root=PARTUUID and
# makes GRUB try an initrdless boot with a fallback to the initrd. The base
# microcode.cpio has no disk drivers, so AHCI and VMware/Proxmox SCSI
# controllers are not detected. Keep the PARTUUID pin but build a real initrd
# with the storage drivers; GRUB will load microcode.cpio plus the initrd.
ROOT_PARTUUID="$(sgdisk -i 1 "$RAW" | sed -n 's/^Partition unique GUID: //p' | head -1 | tr 'A-F' 'a-f')"
if [ -z "$ROOT_PARTUUID" ]; then
  log "could not determine root partition PARTUUID"
  exit 1
fi
cat > "$ROOT/etc/default/grub.d/40-force-partuuid.cfg" <<EOF
# Force GRUB to use root=PARTUUID=... and fall back to the initrd if an
# initrdless boot fails. The generated initrd includes AHCI/SCSI storage
# drivers so the appliance boots on VMware/Proxmox SCSI and UEFI SATA.
GRUB_FORCE_PARTUUID=$ROOT_PARTUUID
EOF

log "generating initrd with storage drivers (AHCI, SCSI, VMware mptspi)"
if ! chroot "$ROOT" update-initramfs -c -k all >/tmp/update-initramfs.log 2>&1; then
  log "update-initramfs failed"
  sed 's/^/  /' /tmp/update-initramfs.log | tail -40
  exit 1
fi
sed 's/^/  /' /tmp/update-initramfs.log | tail -10

log "updating GRUB config"
chroot "$ROOT" update-grub >/tmp/update-grub.log 2>&1 || log "update-grub reported an error"
sed 's/^/  /' /tmp/update-grub.log | tail -10

log "cleaning up chroot artifacts"
rm -f "$ROOT/run/systemd/resolve/stub-resolv.conf" 2>/dev/null || true

sync
cleanup
trap - EXIT

log "provisioning complete: $RAW"
