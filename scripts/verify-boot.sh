#!/usr/bin/env bash
# Boot-test the ARTEX appliance image inside the artex-qemu container.
#
# Usage:
#   bash build/verify-boot.sh boot      # copy raw image, start QEMU, wait, run checks
#   bash build/verify-boot.sh check     # run checks against the currently running guest
#
# Environment overrides:
#   ARTEX_QEMU_CONTAINER (default artex-qemu)
#   ARTEX_BOOT_LOG (default build/boot-test.log)
#   ARTEX_BOOT_TIMEOUT (default 1800 seconds)
#   ARTEX_TEST_PROPS (default build/work/test-seed/props.env)
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
CONTAINER="${ARTEX_QEMU_CONTAINER:-artex-qemu}"
CTR_ROOT="/appliance"
RAW="$CTR_ROOT/build/work/artex-appliance.raw"
DISK="$CTR_ROOT/build/work/test-disk.raw"
SEED="$CTR_ROOT/build/work/test-seed/seed.iso"
KEY="$CTR_ROOT/build/work/test-seed/id_ed25519"
PROPS="${ARTEX_TEST_PROPS:-$ROOT_DIR/build/work/test-seed/props.env}"
LOG="${ARTEX_BOOT_LOG:-$ROOT_DIR/build/boot-test.log}"
SERIAL_LOG="${ARTEX_SERIAL_LOG:-$CTR_ROOT/build/work/serial-boot.log}"
SSH_PORT="${ARTEX_SSH_PORT:-2222}"
WEB_PORT="${ARTEX_WEB_PORT:-8787}"
BOOT_TIMEOUT="${ARTEX_BOOT_TIMEOUT:-1800}"
MODE="${1:-boot}"

if [ ! -f "$PROPS" ]; then
  echo "missing test properties file: $PROPS" >&2
  exit 1
fi
PASSWORD="$(sed -n 's/^artex\.root_password=//p' "$PROPS" | head -1)"
if [ -z "$PASSWORD" ]; then
  echo "no artex.root_password in $PROPS" >&2
  exit 1
fi

mkdir -p "$(dirname "$LOG")"
exec >> "$LOG" 2>&1
echo "# ARTEX appliance boot validation"
echo "# timestamp: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
echo "# mode: $MODE"

kill_qemu() {
  docker exec "$CONTAINER" bash -c '
    for p in $(ps -eo pid,stat,comm | awk "\$2 ~ /^[SRD]/ && \$3 ~ /^qemu-system/ {print \$1}"); do
      kill -9 "$p" 2>/dev/null || true
    done
    sleep 1
  ' >/dev/null 2>&1 || true
}

start_qemu() {
  kill_qemu
  docker exec "$CONTAINER" bash -c "
    cp --sparse=always '$RAW' '$DISK'
    cd '$CTR_ROOT/build/work'
    rm -f serial-boot.log qemu.log
    qemu-system-x86_64 -machine pc -accel tcg,thread=multi -cpu qemu64 \
      -m 2048 -smp 2 \
      -drive file='$DISK',format=raw,if=ide,index=0 \
      -cdrom '$SEED' -boot order=c,menu=off \
      -netdev user,id=net0,hostfwd=tcp:127.0.0.1:$SSH_PORT-:22,hostfwd=tcp:127.0.0.1:$WEB_PORT-:8787 \
      -device e1000,netdev=net0 -display none \
      -serial file:$CTR_ROOT/build/work/serial-boot.log -monitor none -name artex-test \
      > '$CTR_ROOT/build/work/qemu.log' 2>&1 &
    echo \"qemu pid=\$!\"
  "
  echo "# waiting up to ${BOOT_TIMEOUT}s for ARTEX readiness..."
  local deadline=$(( $(date +%s) + BOOT_TIMEOUT ))
  while [ "$(date +%s)" -lt "$deadline" ]; do
    if docker exec "$CONTAINER" bash -c "curl -fsS -m 5 http://127.0.0.1:$WEB_PORT/api/ready 2>/dev/null" | grep -q '"ready":true'; then
      echo "# ARTEX ready after $((BOOT_TIMEOUT - (deadline - $(date +%s))))s"
      return 0
    fi
    sleep 10
  done
  echo "# timed out waiting for readiness; serial log tail:"
  docker exec "$CONTAINER" bash -c "tail -60 '$CTR_ROOT/build/work/serial-boot.log' | tr -d '\000' | sed 's/\x1b\[[0-9;]*m//g'"
  return 1
}

guest_ssh() {
  docker exec "$CONTAINER" bash -c "cd '$CTR_ROOT/build/work/test-seed'; ssh -i id_ed25519 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o ConnectTimeout=20 -p $SSH_PORT artex-admin@127.0.0.1 '$1'"
}

run_checks() {
  echo "== SSH key-only login =="
  guest_ssh "hostname; uptime" || { echo "FAIL: SSH login failed"; return 1; }

  echo "== Root SSH login must be rejected =="
  docker exec "$CONTAINER" bash -c "cd '$CTR_ROOT/build/work/test-seed'; timeout 15 ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o ConnectTimeout=8 -p $SSH_PORT root@127.0.0.1 id" 2>&1 | tee /tmp/artex-root-ssh.out || true
  if grep -q "Permission denied" /tmp/artex-root-ssh.out; then
    echo "PASS: root SSH login rejected"
  else
    echo "FAIL: root SSH login was not rejected"
    return 1
  fi

  echo "== Guest OS and hardening checks =="
  docker exec -i "$CONTAINER" bash -c "cd '$CTR_ROOT/build/work/test-seed'; ssh -i id_ed25519 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o ConnectTimeout=20 -p $SSH_PORT artex-admin@127.0.0.1 'sudo -S -p \"\" bash -s'" <<EOF
$PASSWORD
set -e
echo "hostname: \$(hostname)"
echo "timezone: \$(cat /etc/timezone)"
echo "network:"; ip -4 addr show | grep -E 'inet ' | grep -v 127.0.0.1 | head -3
echo "default route: \$(ip route | grep '^default')"
echo "netplan file: \$(ls -l /etc/netplan/01-artex.yaml)"
echo "netplan YAML:"; cat /etc/netplan/01-artex.yaml
echo "UFW status:"; ufw status verbose
echo "UFW user.rules allow rules:"; sed -n '/### RULES ###/,/### END RULES ###/p' /etc/ufw/user.rules
echo "sshd hardening:"; grep -E 'PermitRootLogin|PasswordAuthentication|PubkeyAuthentication|AllowUsers' /etc/ssh/sshd_config.d/99-artex.conf
echo "sshd -T key settings:"; sshd -T | grep -E 'permitrootlogin|passwordauthentication|pubkeyauthentication|allowusers'
echo "sysctl:"; sysctl kernel.yama.ptrace_scope kernel.kptr_restrict kernel.dmesg_restrict fs.suid_dumpable
echo "pwquality:"; grep -E 'minlen|minclass|enforcing' /etc/security/pwquality.conf
echo "services:"; systemctl is-active artex-firstboot.service artex-stack.service artex-init.service artex-console-tty1.service artex-console-ttyS0.service ufw.service chrony.service ssh.service docker.service
echo "firstboot error:"; cat /var/lib/artex-appliance/firstboot-error.txt 2>&1 || echo "none"
echo "containers:"; docker ps --format '{{.Names}} {{.Status}} {{.Image}}'
echo "loaded image IDs:"; docker images --digests --format '{{.Repository}}:{{.Tag}} {{.Digest}}' | sort
echo "baked manifest IDs:"; python3 -c 'import json; d=json.load(open("/opt/artex-appliance/images/images.manifest.json")); [print(k, v["id"]) for k,v in sorted(d["images"].items())]'
echo "cloud-init/snapd:"; command -v cloud-init || echo "cloud-init absent"; command -v snap || echo "snap absent"
EOF

  echo "== ARTEX API checks =="
  docker exec -i -e WEB_PORT="$WEB_PORT" -e TEST_PASSWORD="$PASSWORD" "$CONTAINER" bash -s <<'EOF'
set -e
BASE="http://127.0.0.1:${WEB_PORT}"
echo -n 'unauth health: '; curl -fsS -m 10 "$BASE/api/health"; echo
echo -n 'ready: '; curl -fsS -m 10 "$BASE/api/ready"; echo
echo -n 'auth status: '; curl -fsS -m 10 "$BASE/api/auth/status"; echo
LOGIN=$(curl -fsS -m 15 -X POST "$BASE/api/auth/login" -H 'Content-Type: application/json' \
  -d "{\"username\":\"ARTEX\",\"password\":\"${TEST_PASSWORD}\"}")
TOKEN=$(printf '%s' "$LOGIN" | python3 -c 'import json,sys; print(json.load(sys.stdin)["token"])')
echo "login token: ok (length ${#TOKEN})"
echo -n 'authenticated health: '; curl -fsS -m 10 -H "Authorization: Bearer $TOKEN" "$BASE/api/health"; echo
echo -n 'wrong password status: '; curl -sS -m 10 -o /dev/null -w '%{http_code}\n' \
  -X POST "$BASE/api/auth/login" -H 'Content-Type: application/json' \
  -d '{"username":"ARTEX","password":"wrong"}'
EOF

  echo "== Serial console boot log markers =="
  docker exec "$CONTAINER" bash -c "grep -aE 'Finished artex-firstboot|Started artex-console-ttyS0|ARTEX OVA Appliance Console|Reached target multi-user' '$SERIAL_LOG' | tail -10 | tr -d '\000' | sed 's/\x1b\[[0-9;]*m//g'"
}

case "$MODE" in
  boot)
    start_qemu
    run_checks
    ;;
  check)
    run_checks
    ;;
  *)
    echo "usage: $0 [boot|check]" >&2
    exit 2
    ;;
esac
