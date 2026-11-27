#!/usr/bin/env bash
# install.sh - set up skyard on an Arch Linux host, from scratch. Safe to re-run:
# every step checks what is already there, and existing configs are never overwritten.
#
#   sudo ./install.sh
#
# Options (environment variables):
#   SKYARD_ADMIN=alice              users who may run skyard without a password (space-separated;
#                                default: the user who called sudo)
#   SKYARD_HERMES=1              also set up the "hermes" user for the Hermes link (default: 1)
#   SKYARD_HERMES_PUBKEY=...     Hermes' public key (the key itself, or a path to the .pub file)
#   SKYARD_HERMES_NET=172.31.0.0/24   Hermes' compose network (allowed to SSH in)
#   SKYARD_AGENT_SUBNET=172.30.0.0/24 subnet of the coding agents' network (skyard-net)
#   SKYARD_ROUTER_DIR=/var/lib/docker/compose/caddy   compose dir of the router Caddy, if it exists
#   SKYARD_GVISOR=0              skip gVisor: build nothing, use Docker's default runtime (runc)
#   SKYARD_HOST_FIREWALL=1       also enable the nftables host firewall (only after you adjusted
#                                /etc/nftables.d/host.nft; default: install it, don't enable it)
set -Eeuo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ADMINS="${SKYARD_ADMIN:-${SUDO_USER:-}}"
HERMES="${SKYARD_HERMES:-1}"
HERMES_NET="${SKYARD_HERMES_NET:-172.31.0.0/24}"
AGENT_SUBNET="${SKYARD_AGENT_SUBNET:-172.30.0.0/24}"
ROUTER_DIR="${SKYARD_ROUTER_DIR:-}"
GVISOR="${SKYARD_GVISOR:-1}"

say()  { printf '\033[1m==> %s\033[0m\n' "$*"; }
note() { printf '    %s\n' "$*"; }
warn() { printf '\033[33mwarn\033[0m %s\n' "$*"; }
die()  { printf '\033[31merror\033[0m %s\n' "$*" >&2; exit 1; }
trap 'die "install.sh stopped at line $LINENO. Fix the problem and run it again; finished steps are skipped."' ERR

[ "$(id -u)" -eq 0 ] || die "run as root: sudo ./install.sh"
command -v pacman >/dev/null || die "this script is for Arch Linux (pacman not found)"
[ -f "$REPO/bin/skyard" ] || die "run it from the skyard repo (bin/skyard not found next to install.sh)"
if [ -d /opt/agents ] || [ -d /etc/agents ]; then
  die "found an old 'agents' setup (/opt/agents or /etc/agents); this installer only sets up new hosts"
fi

# --- 1. Packages ---------------------------------------------------------------
say "Packages"
pkgs=()
command -v git      >/dev/null || pkgs+=(git)
command -v python3  >/dev/null || pkgs+=(python)
command -v docker   >/dev/null || pkgs+=(docker)
docker compose version >/dev/null 2>&1 || pkgs+=(docker-compose)
command -v nft      >/dev/null || pkgs+=(nftables)
command -v iptables >/dev/null || pkgs+=(iptables-nft)
command -v sudo     >/dev/null || pkgs+=(sudo)
command -v sshd     >/dev/null || pkgs+=(openssh)
command -v chattr   >/dev/null || pkgs+=(e2fsprogs)
if [ ${#pkgs[@]} -gt 0 ]; then
  pacman -S --needed --noconfirm "${pkgs[@]}"
else
  note "all there"
fi
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' || die "python 3.11+ needed (tomllib)"
systemctl enable --now docker.service >/dev/null
docker info >/dev/null 2>&1 || die "docker is not running"

# --- 1b. gVisor --------------------------------------------------------------------
# Agent, build and app containers run under gVisor (runtime = "runsc"). The AUR packages lack
# its sidecar binaries, so we build our own package from packaging/gvisor (see its PKGBUILD).
if [ "$GVISOR" = 1 ]; then
  say "gVisor"
  want=$(sed -n 's/^pkgver=//p' "$REPO/packaging/gvisor/PKGBUILD")
  have=$(pacman -Q gvisor-local 2>/dev/null | awk '{print $2}' | cut -d- -f1)
  if [ "$have" = "$want" ]; then
    note "gvisor-local $have installed"
  else
    for p in gvisor gvisor-bin gvisor-git; do
      if pacman -Q "$p" >/dev/null 2>&1; then
        die "remove the AUR package $p first, it lacks gVisor's sidecar binaries: pacman -Rns $p"
      fi
    done
    builder="${SUDO_USER:-}"
    if [ -z "$builder" ] || [ "$builder" = root ]; then
      die "makepkg needs a normal user: run install.sh with sudo from your account (or SKYARD_GVISOR=0 to skip gVisor)"
    fi
    pacman -S --needed --noconfirm base-devel >/dev/null
    build=$(mktemp -d)
    install -m 644 "$REPO/packaging/gvisor/PKGBUILD" "$build/PKGBUILD"
    chown -R "$builder" "$build"
    (cd "$build" && sudo -u "$builder" makepkg --noconfirm) | sed 's/^/    /'
    pacman -U --noconfirm "$build"/gvisor-local-*.pkg.tar.zst >/dev/null
    rm -rf "$build"
    note "gvisor-local $want installed"
  fi
  if ! docker info --format '{{json .Runtimes}}' | grep -q '"runsc"'; then
    runsc install >/dev/null 2>&1
    systemctl restart docker.service
    note "registered runsc with Docker (the default runtime stays runc)"
  fi
  runsc --network=none "do" true >/dev/null 2>&1 || die "gVisor doesn't start: try sudo runsc --network=none do true"
  note "gVisor starts"
fi

# --- 2. Files ------------------------------------------------------------------
say "Files in /opt/skyard"
install -d -m 755 /opt/skyard/bin /opt/skyard/sbin /opt/skyard/hermes/bin /opt/skyard/hermes/skills/skyard
install -m 755 -o root -g root "$REPO/bin/skyard" "$REPO/bin/skyard-gate" /opt/skyard/bin/
install -d -m 755 -o root -g root /opt/skyard/lib /opt/skyard/lib/skyard
install -m 644 -o root -g root "$REPO"/lib/skyard/*.py /opt/skyard/lib/skyard/
install -m 755 -o root -g root "$REPO/sbin/firewall" /opt/skyard/sbin/firewall
install -m 755 -o root -g root "$REPO/hermes/skyard" /opt/skyard/hermes/bin/skyard
install -m 644 -o root -g root "$REPO/hermes/SKILL.md" /opt/skyard/hermes/skills/skyard/SKILL.md
ln -sfn /opt/skyard/bin/skyard /usr/local/bin/skyard
install -d -m 755 /usr/local/share/zsh/site-functions /etc/bash_completion.d
/opt/skyard/bin/skyard completion zsh >/usr/local/share/zsh/site-functions/_skyard
/opt/skyard/bin/skyard completion bash >/etc/bash_completion.d/skyard
note "skyard $(/opt/skyard/bin/skyard --version 2>/dev/null | awk '{print $2}') -> /usr/local/bin/skyard"

# --- 3. Layout, group, global config ---------------------------------------------
say "Directories and config"
/opt/skyard/bin/skyard setup | sed 's/^/    /'
if [ "$GVISOR" != 1 ] && grep -qE '^runtime[[:space:]]*=[[:space:]]*"runsc"' /etc/skyard/skyard.toml; then
  sed -i -E 's|^runtime[[:space:]]*=[[:space:]]*"runsc".*$|runtime = "runc"            # Docker'"'"'s default runtime; "runsc" = gVisor (packaging/gvisor)|' /etc/skyard/skyard.toml
  note "[agent] runtime = \"runc\" in /etc/skyard/skyard.toml (SKYARD_GVISOR=0)"
fi

# --- 4. Network for the coding agents -------------------------------------------------
say "Docker network skyard-net"
if docker network inspect skyard-net >/dev/null 2>&1; then
  note "exists"
else
  docker network create --driver bridge --subnet "$AGENT_SUBNET" \
    -o com.docker.network.bridge.name=br-skyard \
    -o com.docker.network.bridge.enable_icc=false skyard-net >/dev/null
  note "created ($AGENT_SUBNET, bridge br-skyard, no traffic between containers)"
fi

# --- 5. systemd units -----------------------------------------------------------
say "systemd units"
install -m 644 "$REPO/systemd/skyard-firewall.service" "$REPO/systemd/skyard-autodeploy.service" \
  "$REPO/systemd/skyard-autodeploy.timer" "$REPO/systemd/host-firewall.service" \
  "$REPO/systemd/skyard-approvals.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now skyard-firewall.service >/dev/null 2>&1
systemctl restart skyard-firewall.service
systemctl enable --now skyard-autodeploy.timer >/dev/null 2>&1
systemctl enable --now skyard-approvals.service >/dev/null 2>&1
note "skyard-firewall: active, skyard-autodeploy.timer and skyard-approvals: enabled"

# --- 6. Host firewall (nftables) ------------------------------------------------------
say "Host firewall"
install -d -m 755 /etc/nftables.d
if [ -f /etc/nftables.d/host.nft ]; then
  note "/etc/nftables.d/host.nft exists, left as it is"
else
  install -m 644 "$REPO/nftables/host.nft" /etc/nftables.d/host.nft
  note "installed /etc/nftables.d/host.nft (adjust LAN, VPN, EDGE before enabling it)"
fi
if [ "${SKYARD_HOST_FIREWALL:-0}" = 1 ]; then
  nft -c -f /etc/nftables.d/host.nft
  if systemctl is-enabled --quiet nftables.service 2>/dev/null; then
    systemctl disable --now nftables.service
    nft delete table inet filter 2>/dev/null || true
  fi
  systemctl enable --now host-firewall.service >/dev/null 2>&1
  systemctl reload host-firewall.service
  note "host-firewall: active"
elif ! systemctl is-active --quiet host-firewall.service; then
  note "not enabled yet. When host.nft fits your machine:"
  note "  nft -c -f /etc/nftables.d/host.nft && systemctl enable --now host-firewall"
fi

# --- 7. sudo ---------------------------------------------------------------------
say "sudo rules"
users=()
for u in $ADMINS; do id "$u" >/dev/null 2>&1 && users+=("$u") || warn "user $u does not exist, skipped"; done
[ "$HERMES" = 1 ] && users+=(hermes)
if [ ${#users[@]} -gt 0 ]; then
  tmp=$(mktemp)
  {
    echo "# skyard: these users run the CLI as root without a password (it re-runs itself via sudo)."
    for u in "${users[@]}"; do printf '%-8s ALL=(root) NOPASSWD: /opt/skyard/bin/skyard\n' "$u"; done
  } >"$tmp"
  visudo -cqf "$tmp" || die "generated sudoers file is invalid"
  install -m 440 -o root -g root "$tmp" /etc/sudoers.d/skyard
  rm -f "$tmp"
  note "/etc/sudoers.d/skyard: ${users[*]}"
else
  warn "no admin user given (SKYARD_ADMIN); only root can run skyard"
fi

# --- 8. Hermes link ----------------------------------------------------------------
if [ "$HERMES" = 1 ]; then
  say "Hermes user"
  if ! id hermes >/dev/null 2>&1; then
    useradd --system --create-home --home-dir /home/hermes --shell /bin/sh hermes
    note "created user hermes (no password; SSH key only, forced to skyard-gate)"
  fi
  home=$(getent passwd hermes | cut -d: -f6)
  install -d -m 700 -o hermes -g hermes "$home/.ssh"
  ak="$home/.ssh/authorized_keys"
  key="${SKYARD_HERMES_PUBKEY:-}"
  [ -n "$key" ] && [ -f "$key" ] && key=$(cat "$key")
  if [ -n "$key" ]; then
    case "$key" in ssh-ed25519\ *|ssh-rsa\ *|ecdsa-*) ;; *) die "SKYARD_HERMES_PUBKEY is not an SSH public key";; esac
    line="restrict,from=\"$HERMES_NET\",command=\"/opt/skyard/bin/skyard-gate\" $key"
    if [ -f "$ak" ] && grep -qF "$(echo "$key" | awk '{print $2}')" "$ak"; then
      note "key already in $ak"
    else
      echo "$line" >>"$ak"
      note "added Hermes' key to $ak"
    fi
    chown hermes:hermes "$ak"; chmod 600 "$ak"
  elif ! grep -q skyard-gate "$ak" 2>/dev/null; then
    note "no key yet. Generate one inside Hermes, then re-run with SKYARD_HERMES_PUBKEY=<key or .pub file>"
  fi
  if grep -qiE '^\s*AllowUsers' /etc/ssh/sshd_config /etc/ssh/sshd_config.d/*.conf 2>/dev/null \
     && ! grep -qiE '^\s*AllowUsers.*\bhermes\b' /etc/ssh/sshd_config /etc/ssh/sshd_config.d/*.conf 2>/dev/null; then
    warn "sshd has an AllowUsers line without hermes: add hermes there and reload sshd"
  fi
fi

# --- 9. Agent image and router ----------------------------------------------------------
say "Agent image"
image=$(python3 -c '
import tomllib,sys
try: c=tomllib.load(open("/etc/skyard/skyard.toml","rb"))
except Exception: c={}
print(c.get("agent",{}).get("image","ghcr.io/hambn/pi-agent:ubuntu-browser"))')
docker image inspect "$image" >/dev/null 2>&1 && note "$image present" || docker pull -q "$image"

if [ -n "$ROUTER_DIR" ]; then
  say "Router"
  [ -d "$ROUTER_DIR/caddy" ] || die "$ROUTER_DIR/caddy does not exist"
  install -d -m 755 "$ROUTER_DIR/caddy/skyard"
  note "$ROUTER_DIR/caddy/skyard ready; set router_dir = \"$ROUTER_DIR\" in [deploy] of /etc/skyard/skyard.toml"
fi

# --- Done ------------------------------------------------------------------------------
# A new host has the current layout: later updates start from here (see update.sh).
"$REPO/update.sh" --mark-current

say "Check"
/opt/skyard/bin/skyard doctor || true
cat <<EOF

Next steps (see README.md for details):
  1. Put the OpenRouter key into /etc/skyard/secrets/openrouter.env (OPENROUTER_API_KEY=..., chmod 600)
  2. Edit /etc/skyard/skyard.toml: [deploy] app_domain, router_dir, router_service; [review] model; [notify.*]
  3. Add a project:  skyard init <name> --from <path or git URL>
  4. Deploys: skyard staging-login, skyard otp-setup, ntfy token in /etc/skyard/secrets/ntfy.env
EOF
