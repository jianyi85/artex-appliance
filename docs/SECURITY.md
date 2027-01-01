# Security hardening

> ARTEX is intended only for authorized security testing and research. See the [full disclaimer](../DISCLAIMER.md).

Applied by default during provisioning and re-applied on first boot:

- SSH drop-in `99-artex.conf`: `PermitRootLogin no`, `PasswordAuthentication no`, `AuthenticationMethods publickey`, `AllowUsers artex-admin`, modern key exchange/ciphers/MACs. The drop-in is validated with `sshd -t`; invalid settings are reverted.
- UFW: default inbound deny; allows `22/tcp` and `8787/tcp`; outgoing allowed. Hardening writes `DEFAULT_INPUT_POLICY="DROP"`, `DEFAULT_OUTPUT_POLICY="ACCEPT"`, `DEFAULT_FORWARD_POLICY="DROP"`, `IPV6="yes"` and `ENABLED=yes` directly to `/etc/default/ufw` and `/etc/ufw/ufw.conf`, and inserts managed allow blocks for 22/8787 into `user.rules` and `user6.rules`. It does not call the `ufw` CLI, so repeated runs are idempotent and do not duplicate rules; `ufw.service` applies the persisted rules at boot.
- sysctl drop-in: ptrace scope, kptr/dmesg restrictions, ASLR, protected links/fifos/regular files, IPv4/IPv6 redirect/source-route hardening, TCP syncookies. User namespaces are deliberately **not** disabled because ARTEX's sandbox needs them.
- `pwquality`: minlen 12, minclass 2, enforcing.
- Unattended security updates enabled, automatic reboot disabled (an appliance running tasks should not reboot itself).
- `cloud-init` and `snapd` removed; legacy `snapd`/getty services disabled.
- Compose security: `no-new-privileges:true` on ARTEX, `runner-net` and `capture-net` internal, ARTEX not attached to `egress-net`, capture proxy bound to `127.0.0.1:8788`.
- Appliance state (`/var/lib/artex-appliance`) is mode 0700; `.env`, `config.json`, keys and backups are 0600.

**SSH is key-only by default.** If you do not provide `artex.ssh_public_key`, SSH login is not available until you add a key through the console (menu 4) or a seed/Ovf property. Root SSH login is disabled; use `artex-admin`.
