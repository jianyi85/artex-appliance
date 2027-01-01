#!/usr/bin/env bash
# Default OS hardening for the ARTEX appliance.
set -u

STATE_DIR="${ARTEX_APPLIANCE_STATE_DIR:-/var/lib/artex-appliance}"
log() { printf '[artex-hardening] %s\n' "$*"; }
systemd_running() { [ -d /run/systemd/system ] && command -v systemctl >/dev/null 2>&1; }

# 1. SSH: key-only for the artex-admin account, no root login, no password auth.
mkdir -p /etc/ssh/sshd_config.d
cat > /etc/ssh/sshd_config.d/99-artex.conf <<'SSHEOF'
# ARTEX appliance hardening
PermitRootLogin no
PasswordAuthentication no
KbdInteractiveAuthentication no
ChallengeResponseAuthentication no
PubkeyAuthentication yes
AuthenticationMethods publickey
AllowUsers artex-admin
PermitEmptyPasswords no
X11Forwarding no
MaxAuthTries 4
LoginGraceTime 30
ClientAliveInterval 300
ClientAliveCountMax 2
UsePAM yes
HostKeyAlgorithms ssh-ed25519,rsa-sha2-512,rsa-sha2-256,ecdsa-sha2-nistp256
PubkeyAcceptedAlgorithms ssh-ed25519,rsa-sha2-512,rsa-sha2-256,ecdsa-sha2-nistp256
Ciphers chacha20-poly1305@openssh.com,aes256-gcm@openssh.com,aes128-gcm@openssh.com
MACs hmac-sha2-512-etm@openssh.com,hmac-sha2-256-etm@openssh.com
SSHEOF
chmod 0644 /etc/ssh/sshd_config.d/99-artex.conf
if command -v sshd >/dev/null 2>&1; then
  # sshd -t requires the privilege-separation directory, which systemd creates
  # at runtime; create it explicitly so validation works in a chroot/image build.
  mkdir -p /run/sshd
  chmod 0755 /run/sshd
  if sshd -t >/dev/null 2>&1; then
    log "sshd configuration valid"
  else
    log "sshd configuration check failed; reverting hardening drop-in"
    rm -f /etc/ssh/sshd_config.d/99-artex.conf
  fi
fi
if systemd_running; then
  systemctl enable ssh.service >/dev/null 2>&1 || true
  systemctl restart ssh.service >/dev/null 2>&1 || systemctl restart sshd.service >/dev/null 2>&1 || true
fi

# 2. Host firewall: deny inbound except SSH and the WebUI.
# The ufw CLI cannot initialise iptables inside an unprivileged chroot, so the
# rules are persisted directly in the ufw rule files as well. This makes the
# firewall policy work even when provisioning runs without a running kernel.
ufw_write_rules_file() {
  local file="$1" chain="$2" prefix="$3"
  [ -f "$file" ] || return 0
  if command -v python3 >/dev/null 2>&1; then
    python3 - "$file" "$chain" "$prefix" <<'PY'
import re
import sys
path, chain, prefix = sys.argv[1:4]
try:
    with open(path, "r", encoding="utf-8") as f:
        text = f.read()
except OSError:
    sys.exit(0)
start = "# ARTEX appliance allow rules (managed)\n"
end = "# ARTEX appliance allow rules end\n"
while True:
    i = text.find(start)
    if i == -1:
        break
    j = text.find(end, i)
    if j == -1:
        break
    j += len(end)
    if text[j:j + 1] == "\n":
        j += 1
    text = text[:i] + text[j:]

# Remove any canonical allow rules for the ports managed below so repeated
# hardening runs stay idempotent even if a previous run left duplicates.
managed_tuple = re.compile(r"^### tuple ### allow tcp (22|8787) ")
managed_rule = re.compile(r"^-A ufw6?-user-input -p tcp --dport (22|8787) -j ACCEPT\s*$")
kept = []
for line in text.splitlines(keepends=True):
    if managed_tuple.match(line) or managed_rule.match(line.rstrip("\n")):
        continue
    kept.append(line)
text = "".join(kept)

block = (
    start
    + f"### tuple ### allow tcp 22 {prefix}/0 any {prefix}/0 in\n"
    + f"-A {chain} -p tcp --dport 22 -j ACCEPT\n"
    + f"### tuple ### allow tcp 8787 {prefix}/0 any {prefix}/0 in\n"
    + f"-A {chain} -p tcp --dport 8787 -j ACCEPT\n"
    + end
)
marker = "### END RULES ###\n"
if marker in text:
    text = text.replace(marker, block + "\n" + marker, 1)
else:
    commit = "COMMIT\n"
    if commit in text:
        text = text.replace(commit, block + "\n" + commit, 1)
    else:
        text = text.rstrip("\n") + "\n" + block
with open(path, "w", encoding="utf-8") as f:
    f.write(text)
PY
  fi
}

ufw_set_policy() {
  local file="$1" key="$2" value="$3"
  [ -f "$file" ] || return 0
  if grep -q "^${key}=" "$file"; then
    sed -i "s/^${key}=.*/${key}=${value}/" "$file"
  else
    printf '\n%s=%s\n' "$key" "$value" >> "$file"
  fi
}

if command -v ufw >/dev/null 2>&1; then
  # Persist default policies directly. The ufw CLI rewrites user.rules while
  # enabled, which strips the managed markers and duplicates the allow rules.
  ufw_set_policy /etc/default/ufw DEFAULT_INPUT_POLICY '"DROP"'
  ufw_set_policy /etc/default/ufw DEFAULT_OUTPUT_POLICY '"ACCEPT"'
  ufw_set_policy /etc/default/ufw DEFAULT_FORWARD_POLICY '"DROP"'
  ufw_set_policy /etc/default/ufw IPV6 '"yes"'
  # Persist ENABLED=yes directly. Calling `ufw --force enable` here rewrites
  # user.rules from parsed tuples and would duplicate the managed allow rules
  # inserted below. ufw.service applies the persisted rules at boot.
  if [ -f /etc/ufw/ufw.conf ]; then
    if grep -q '^ENABLED=' /etc/ufw/ufw.conf; then
      sed -i 's/^ENABLED=.*/ENABLED=yes/' /etc/ufw/ufw.conf
    else
      printf '\nENABLED=yes\n' >> /etc/ufw/ufw.conf
    fi
  fi
  ufw_write_rules_file /etc/ufw/user.rules ufw-user-input 0.0.0.0
  ufw_write_rules_file /etc/ufw/user6.rules ufw6-user-input ::
  log "ufw configured: inbound deny; allow 22/tcp and 8787/tcp"
fi
if systemd_running; then
  systemctl restart ufw.service >/dev/null 2>&1 || true
fi

# 3. Kernel hardening (do not disable user namespaces: ARTEX sandbox needs them).
cat > /etc/sysctl.d/99-artex-hardening.conf <<'SYSCTLEOF'
kernel.yama.ptrace_scope = 1
kernel.kptr_restrict = 2
kernel.dmesg_restrict = 1
kernel.randomize_va_space = 2
fs.suid_dumpable = 0
fs.protected_hardlinks = 1
fs.protected_symlinks = 1
fs.protected_fifos = 2
fs.protected_regular = 2
net.ipv4.conf.all.rp_filter = 1
net.ipv4.conf.default.rp_filter = 1
net.ipv4.conf.all.accept_redirects = 0
net.ipv4.conf.default.accept_redirects = 0
net.ipv4.conf.all.send_redirects = 0
net.ipv4.conf.default.send_redirects = 0
net.ipv4.conf.all.accept_source_route = 0
net.ipv4.conf.default.accept_source_route = 0
net.ipv4.tcp_syncookies = 1
net.ipv6.conf.all.accept_redirects = 0
net.ipv6.conf.default.accept_redirects = 0
net.ipv6.conf.all.accept_source_route = 0
SYSCTLEOF
chmod 0644 /etc/sysctl.d/99-artex-hardening.conf
if command -v sysctl >/dev/null 2>&1; then
  sysctl --system >/dev/null 2>&1 || log "sysctl --system failed (container may lack privileges)"
fi

# 4. Password quality for local accounts.
if [ -d /etc/security ]; then
  cat > /etc/security/pwquality.conf <<'PWQEOF'
# ARTEX appliance password policy
minlen = 12
minclass = 2
dictcheck = 1
usercheck = 1
enforcing = 1
PWQEOF
  chmod 0644 /etc/security/pwquality.conf
  log "pwquality configured: minlen=12, minclass=2"
fi

# 5. Unattended security updates; never auto-reboot an appliance running tasks.
cat > /etc/apt/apt.conf.d/20auto-upgrades <<'APTEOF'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
APT::Periodic::Download-Upgradeable-Packages "1";
APT::Periodic::AutocleanInterval "7";
APTEOF
cat > /etc/apt/apt.conf.d/99-artex-unattended-upgrades <<'APTEOF'
Unattended-Upgrade::Automatic-Reboot "false";
Unattended-Upgrade::Automatic-Reboot-WithUsers "false";
Unattended-Upgrade::Remove-Unused-Dependencies "true";
APTEOF
chmod 0644 /etc/apt/apt.conf.d/20auto-upgrades /etc/apt/apt.conf.d/99-artex-unattended-upgrades
if systemd_running; then
  systemctl enable unattended-upgrades.service >/dev/null 2>&1 || true
  systemctl enable apparmor.service >/dev/null 2>&1 || true
fi

# 6. Disable unnecessary legacy services and console gettys handled by the appliance.
if systemd_running; then
  for unit in snapd.service snapd.socket serial-getty@ttyS0.service getty@tty1.service; do
    systemctl disable "$unit" >/dev/null 2>&1 || true
  done
fi

# 7. Protect appliance state.
if [ -d "$STATE_DIR" ]; then
  chmod 0700 "$STATE_DIR" 2>/dev/null || true
  [ -f "$STATE_DIR/.env" ] && chmod 0600 "$STATE_DIR/.env" 2>/dev/null || true
  [ -f "$STATE_DIR/config.json" ] && chmod 0600 "$STATE_DIR/config.json" 2>/dev/null || true
fi
log "hardening complete"
