FROM ubuntu:26.04
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates curl jq \
    qemu-utils qemu-system-x86 ovmf \
    gdisk parted e2fsprogs util-linux dosfstools \
    xorriso genisoimage \
    grub-common grub-pc-bin grub-efi-amd64-bin \
    python3 python3-minimal \
    socat expect iproute2 \
    && rm -rf /var/lib/apt/lists/*
