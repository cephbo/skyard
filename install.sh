#!/usr/bin/env bash
# install.sh - set up skyard on a host from scratch: Arch Linux, Debian 13 or Ubuntu 24.04.
# Safe to re-run: every step checks what is already there, and existing configs are never
# overwritten.
#
#   sudo ./install.sh
#
# Settings come from /etc/skyard/install.conf (copy install.conf.example there, then
# edit it). Variables set in the command environment override the file once, e.g.:
#   sudo SKYARD_APP_DOMAIN=apps.example.com SKYARD_ROUTER=caddy ./install.sh
#
# Options (in install.conf, or as environment variables):
#   SKYARD_ADMIN=alice           users who may run skyard without a password (space-separated;
#                                default: the user who called sudo)
#   SKYARD_APP_DOMAIN=apps.example.com   where apps live (<project>.<domain>, staging.<project>...);
#                                needs a wildcard DNS record *.<domain> pointing at this host or your edge
#   SKYARD_ROUTER=caddy          also set up the router (Caddy in Docker, /var/lib/docker/compose/router)
#   SKYARD_TLS_EMAIL=me@example.com  the router gets its own certificates (Let's Encrypt, ports 80
#                                and 443); without it, an edge proxy in front does TLS and forwards to :8080
#   SKYARD_EDGE_IP=10.0.0.3      that edge proxy's address (the router trusts its X-Forwarded-* headers)
#   SKYARD_VPN_IF=tailscale0     the VPN interface the host firewall trusts (host.nft `VPN`)
#   SKYARD_HERMES=1              also set up the "hermes" user for the Hermes link (default: 1 if
#                                that user exists already, else 0)
#   SKYARD_HERMES_PUBKEY=...     Hermes' public key (the key itself, or a path to the .pub file)
#   SKYARD_HERMES_NET=172.31.0.0/24   Hermes' compose network (allowed to SSH in)
#   SKYARD_AGENT_SUBNET=172.30.0.0/24 subnet of the coding agents' network (skyard-net)
#   SKYARD_ROUTER_DIR=/var/lib/docker/compose/caddy   compose dir of the router Caddy, if it exists
#   SKYARD_GVISOR=0              skip gVisor: build nothing, use Docker's default runtime (runc)
#   SKYARD_HOST_FIREWALL=1       also enable the nftables host firewall (only after you adjusted
#                                /etc/nftables.d/host.nft; default: install it, don't enable it)
#   SKYARD_GVISOR_KEY_FPR=...    override the pinned gVisor apt key fingerprint
set -Eeuo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# Fingerprint of gVisor's apt signing key (https://gvisor.dev/archive.key), checked before use:
# "The gVisor Authors <gvisor-bot@google.com>", created 2021-07-13 (gVisor replaced its expired
# key that day). Checked against gvisor.dev on 2026-11-28.
GVISOR_KEY_FPR="6F1DF85E3A71C24918E727D56FC6D554E32BD943"

say()  { printf '\033[1m==> %s\033[0m\n' "$*"; }
note() { printf '    %s\n' "$*"; }
warn() { printf '\033[33mwarn\033[0m %s\n' "$*"; }
die()  { printf '\033[31merror\033[0m %s\n' "$*" >&2; exit 1; }
trap 'die "install.sh stopped at line $LINENO. Fix the problem and run it again; finished steps are skipped."' ERR

[ "$(id -u)" -eq 0 ] || die "run as root: sudo ./install.sh"

# --- Install settings --------------------------------------------------------
CONF="${SKYARD_INSTALL_CONF:-/etc/skyard/install.conf}"
[ -f "$CONF" ] || die "no install config at $CONF. Copy $REPO/install.conf.example there
       (sudo install -d /etc/skyard && sudo cp $REPO/install.conf.example $CONF),
       edit it, then run this again."
if [ "$(stat -c %u "$CONF")" != 0 ] || [ -n "$(find "$CONF" -maxdepth 0 -perm /022)" ]; then
  die "$CONF must be owned by root and not writable by others (edit it with sudoedit)."
fi
CONFIG_KEYS=(
  SKYARD_ADMIN SKYARD_APP_DOMAIN SKYARD_ROUTER SKYARD_TLS_EMAIL SKYARD_EDGE_IP
  SKYARD_VPN_IF SKYARD_HERMES SKYARD_HERMES_PUBKEY SKYARD_HERMES_NET
  SKYARD_AGENT_SUBNET SKYARD_ROUTER_DIR SKYARD_GVISOR SKYARD_HOST_FIREWALL
  SKYARD_GVISOR_KEY_FPR
)
missing=()
for k in "${CONFIG_KEYS[@]}"; do
  grep -qE "^[[:space:]]*(export[[:space:]]+)?${k}=" "$CONF" || missing+=("$k")
done
if [ ${#missing[@]} -gt 0 ]; then
  die "$CONF is incomplete; missing: ${missing[*]}
       Compare it with $REPO/install.conf.example."
fi
bash -n "$CONF" || die "$CONF has a shell syntax error"
declare -A ENV_OVERRIDE=()
for k in "${CONFIG_KEYS[@]}"; do
  [ -n "${!k+x}" ] && ENV_OVERRIDE[$k]="${!k}"
done
# shellcheck disable=SC1090
. "$CONF"
for k in "${!ENV_OVERRIDE[@]}"; do
  printf -v "$k" '%s' "${ENV_OVERRIDE[$k]}"
done
unset ENV_OVERRIDE

ADMINS="${SKYARD_ADMIN:-${SUDO_USER:-}}"
if id hermes >/dev/null 2>&1; then HERMES="${SKYARD_HERMES:-1}"; else HERMES="${SKYARD_HERMES:-0}"; fi
APP_DOMAIN="${SKYARD_APP_DOMAIN:-}"
ROUTER="${SKYARD_ROUTER:-}"
TLS_EMAIL="${SKYARD_TLS_EMAIL:-}"
EDGE_IP="${SKYARD_EDGE_IP:-127.0.0.1}"
VPN_IF="${SKYARD_VPN_IF:-tailscale0}"
HERMES_NET="${SKYARD_HERMES_NET:-172.31.0.0/24}"
AGENT_SUBNET="${SKYARD_AGENT_SUBNET:-172.30.0.0/24}"
ROUTER_DIR="${SKYARD_ROUTER_DIR:-}"
GVISOR="${SKYARD_GVISOR:-1}"
# shellcheck disable=SC1091
. /etc/os-release
case " ${ID:-} ${ID_LIKE:-} " in
  *" arch "*)   DISTRO=arch ;;
  *" debian "*|*" ubuntu "*) DISTRO=debian ;;
  *) die "this script knows Arch Linux, Debian 13 and Ubuntu 24.04 (found: ${PRETTY_NAME:-unknown})" ;;
esac
[ -z "$ROUTER" ] || [ "$ROUTER" = caddy ] || die "SKYARD_ROUTER: only \"caddy\" (or leave it out)"
[ -z "$TLS_EMAIL" ] || [ "$ROUTER" = caddy ] || die "SKYARD_TLS_EMAIL needs SKYARD_ROUTER=caddy"
[ -z "$APP_DOMAIN" ] || [[ "$APP_DOMAIN" =~ ^[a-z0-9]([a-z0-9.-]*[a-z0-9])?\.[a-z]{2,}$ ]] || die "SKYARD_APP_DOMAIN: not a domain"
# These end up in firewall rules and in authorized_keys: only plain addresses and networks.
IPV4='(25[0-5]|2[0-4][0-9]|1?[0-9]?[0-9])(\.(25[0-5]|2[0-4][0-9]|1?[0-9]?[0-9])){3}'
is_ip()   { [[ "$1" =~ ^${IPV4}$ ]] || [[ "$1" =~ ^[0-9A-Fa-f:]{2,39}$ && "$1" == *:* ]]; }
is_cidr() { [[ "$1" =~ ^${IPV4}/([0-9]|[12][0-9]|3[0-2])$ ]]; }
is_ip "$EDGE_IP"        || die "SKYARD_EDGE_IP: not an IP address ($EDGE_IP)"
[[ "$VPN_IF" =~ ^[A-Za-z0-9._-]{1,15}$ ]] || die "SKYARD_VPN_IF: not an interface name ($VPN_IF)"
is_cidr "$HERMES_NET"   || die "SKYARD_HERMES_NET: not an IPv4 network like 172.31.0.0/24 ($HERMES_NET)"
is_cidr "$AGENT_SUBNET" || die "SKYARD_AGENT_SUBNET: not an IPv4 network like 172.30.0.0/24 ($AGENT_SUBNET)"
[ -z "$TLS_EMAIL" ] || [[ "$TLS_EMAIL" =~ ^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$ ]] || die "SKYARD_TLS_EMAIL: not an email address"
[ -f "$REPO/bin/skyard" ] || die "run it from the skyard repo (bin/skyard not found next to install.sh)"
if [ -d /opt/agents ] || [ -d /etc/agents ]; then
  die "found an old 'agents' setup (/opt/agents or /etc/agents); this installer only sets up new hosts"
fi

# --- 1. Packages ---------------------------------------------------------------
say "Packages ($PRETTY_NAME)"
pkgs=()
need() {   # need <command> <arch package> <debian package>
  command -v "$1" >/dev/null && return 0
  if [ "$DISTRO" = arch ]; then pkgs+=("$2"); else pkgs+=("$3"); fi
}
need git      git          git
need python3  python       python3
need docker   docker       docker.io
need nft      nftables     nftables
need iptables iptables-nft iptables
need sudo     sudo         sudo
need sshd     openssh      openssh-server
need chattr   e2fsprogs    e2fsprogs
need curl     curl         curl
if ! docker compose version >/dev/null 2>&1; then
  if [ "$DISTRO" = arch ]; then pkgs+=(docker-compose)
  elif apt-cache show docker-compose-v2 >/dev/null 2>&1; then pkgs+=(docker-compose-v2)   # Ubuntu
  else pkgs+=(docker-compose); fi                                                         # Debian
fi
if [ ${#pkgs[@]} -gt 0 ]; then
  note "installing: ${pkgs[*]}"
  if [ "$DISTRO" = arch ]; then
    pacman -S --needed --noconfirm "${pkgs[@]}"
  else
    apt-get update -qq
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq "${pkgs[@]}" >/dev/null
  fi
else
  note "all there"
fi
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' || die "python 3.11+ needed (tomllib)"
systemctl enable --now docker.service >/dev/null
docker info >/dev/null 2>&1 || die "docker is not running"
dver=$(docker version -f '{{.Server.Version}}' 2>/dev/null || echo 0)
[ "${dver%%.*}" -ge 25 ] 2>/dev/null || die "Docker $dver is too old: skyard needs 25 or newer (containers on several networks)"
note "Docker $dver"

# --- 1b. gVisor --------------------------------------------------------------------
# Agent, build and app containers run under gVisor (runtime = "runsc"). The AUR packages lack
# its sidecar binaries, so we build our own package from packaging/gvisor (see its PKGBUILD).
if [ "$GVISOR" = 1 ] && [ "$DISTRO" = debian ]; then
  say "gVisor"
  if command -v runsc >/dev/null; then
    note "runsc $(runsc --version 2>/dev/null | head -1 | awk '{print $3}') installed"
  else
    # gVisor's own apt repository (https://gvisor.dev/docs/user_guide/install/). Its key decides
    # what runs as the sandbox of everything, so it has to be the key we know, not just whatever
    # gvisor.dev serves today: its fingerprint is pinned here (SKYARD_GVISOR_KEY_FPR overrides).
    command -v gpg >/dev/null || DEBIAN_FRONTEND=noninteractive apt-get install -y -qq gnupg >/dev/null
    key=$(mktemp)
    curl -fsSL https://gvisor.dev/archive.key -o "$key"
    got=$(gpg --show-keys --with-colons "$key" 2>/dev/null | awk -F: '$1 == "fpr" {print $10; exit}')
    want="${SKYARD_GVISOR_KEY_FPR:-$GVISOR_KEY_FPR}"
    if [ -z "$want" ] || [ "$got" != "$want" ]; then
      rm -f "$key"
      die "gVisor's apt key has the fingerprint ${got:-?}, expected ${want:-(none pinned yet)}. Check it (gvisor.dev, a second network), then re-run with SKYARD_GVISOR_KEY_FPR=<fingerprint>"
    fi
    gpg --dearmor --yes -o /usr/share/keyrings/gvisor-archive-keyring.gpg "$key"
    rm -f "$key"
    echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/gvisor-archive-keyring.gpg] https://storage.googleapis.com/gvisor/releases release main" \
      >/etc/apt/sources.list.d/gvisor.list
    apt-get update -qq
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq runsc >/dev/null
    note "runsc installed from gVisor's apt repository (updates come with apt upgrade)"
  fi
fi
if [ "$GVISOR" = 1 ] && [ "$DISTRO" = arch ]; then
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
fi
if [ "$GVISOR" = 1 ]; then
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
install -d -m 755 /opt/skyard/bin /opt/skyard/sbin /opt/skyard/mcp /opt/skyard/hermes/bin /opt/skyard/hermes/skills/skyard
install -m 755 -o root -g root "$REPO/bin/skyard" "$REPO/bin/skyard-gate" "$REPO/bin/skyard-mcp" /opt/skyard/bin/
install -d -m 755 -o root -g root /opt/skyard/lib /opt/skyard/lib/skyard
install -m 644 -o root -g root "$REPO"/lib/skyard/*.py /opt/skyard/lib/skyard/
install -m 755 -o root -g root "$REPO/sbin/firewall" /opt/skyard/sbin/firewall
install -m 755 -o root -g root "$REPO/hermes/skyard" /opt/skyard/hermes/bin/skyard
install -m 644 -o root -g root "$REPO/hermes/SKILL.md" /opt/skyard/hermes/skills/skyard/SKILL.md
install -m 644 -o root -g root "$REPO/mcp/SKILL.md" /opt/skyard/mcp/SKILL.md
install -m 644 -o root -g root "$REPO/skyard.toml.example" /opt/skyard/skyard.toml.example
ln -sfn /opt/skyard/bin/skyard /usr/local/bin/skyard
install -d -m 755 /usr/local/share/zsh/site-functions /etc/bash_completion.d
/opt/skyard/bin/skyard completion zsh >/usr/local/share/zsh/site-functions/_skyard
/opt/skyard/bin/skyard completion bash >/etc/bash_completion.d/skyard
note "skyard $(/opt/skyard/bin/skyard --version 2>/dev/null | awk '{print $2}') -> /usr/local/bin/skyard"

# --- 3. Layout, group, global config ---------------------------------------------
say "Directories and config"
install -d -m 700 -o root -g root /etc/skyard
if [ ! -e /etc/skyard/skyard.toml ]; then
  install -m 600 -o root -g root "$REPO/skyard.toml.example" /etc/skyard/skyard.toml
  note "created /etc/skyard/skyard.toml from skyard.toml.example"
fi
/opt/skyard/bin/skyard setup | sed 's/^/    /'
if [ "$GVISOR" != 1 ] && grep -qE '^runtime[[:space:]]*=[[:space:]]*"runsc"' /etc/skyard/skyard.toml; then
  sed -i -E 's|^runtime[[:space:]]*=[[:space:]]*"runsc".*$|runtime = "runc"            # Docker'"'"'s default runtime; "runsc" = gVisor (packaging/gvisor)|' /etc/skyard/skyard.toml
  note "[agent] runtime = \"runc\" in /etc/skyard/skyard.toml (SKYARD_GVISOR=0)"
fi

if [ -n "$APP_DOMAIN" ]; then
  if grep -qE '^app_domain[[:space:]]*=' /etc/skyard/skyard.toml; then
    note "app_domain is already set in /etc/skyard/skyard.toml, left as it is"
  else
    sed -i -E "s|^#[[:space:]]*app_domain[[:space:]]*=.*$|app_domain = \"$APP_DOMAIN\"            # global only|" /etc/skyard/skyard.toml
    grep -q "^app_domain = \"$APP_DOMAIN\"" /etc/skyard/skyard.toml || die "couldn't set app_domain in /etc/skyard/skyard.toml"
    note "[deploy] app_domain = \"$APP_DOMAIN\""
  fi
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

# --- 4b. Network for the MCP server --------------------------------------------------
say "Docker network skyard-mcp"
if docker network inspect skyard-mcp >/dev/null 2>&1; then
  GOT=$(docker network inspect --format '{{.Driver}}|{{.Internal}}|{{range .IPAM.Config}}{{.Subnet}}|{{.Gateway}}{{end}}|{{index .Options "com.docker.network.bridge.name"}}|{{index .Options "com.docker.network.bridge.enable_icc"}}' skyard-mcp)
  WANT="bridge|true|172.31.1.0/24|172.31.1.1|br-skyard-mcp|false"
  [ "$GOT" = "$WANT" ] || die "network skyard-mcp already exists but differs (got: $GOT; want: $WANT)"
  note "exists"
else
  if ! python3 - docker 172.31.1.0/24 <<'PY'
import ipaddress, subprocess, sys
docker, want = sys.argv[1], ipaddress.ip_network(sys.argv[2])
r = subprocess.run([docker, "network", "ls", "--format", "{{.Name}}"], capture_output=True, text=True)
for name in r.stdout.split():
    q = subprocess.run([docker, "network", "inspect", "--format",
                        "{{range .IPAM.Config}}{{.Subnet}} {{end}}", name],
                       capture_output=True, text=True)
    for sub in q.stdout.split():
        try:
            net = ipaddress.ip_network(sub, strict=False)
        except ValueError:
            continue
        if net.overlaps(want):
            print(f"{name} uses {sub}", file=sys.stderr)
            sys.exit(1)
PY
  then
    die "172.31.1.0/24 is already used by another Docker network; free it before installing skyard-mcp"
  fi
  route=""
  if command -v ip >/dev/null 2>&1; then
    route=$(ip -4 route show 172.31.1.0/24 2>/dev/null || true)
  fi
  if [ -n "$route" ]; then
    die "172.31.1.0/24 is already routed on this host; free it before installing skyard-mcp"
  fi
  docker network create --driver bridge --internal \
    --subnet 172.31.1.0/24 --gateway 172.31.1.1 \
    -o com.docker.network.bridge.name=br-skyard-mcp \
    -o com.docker.network.bridge.enable_icc=false skyard-mcp >/dev/null
  note "created (172.31.1.0/24, bridge br-skyard-mcp, internal, no traffic between containers)"
fi

# --- 5. systemd units -----------------------------------------------------------
say "systemd units"
install -m 644 "$REPO/systemd/skyard-firewall.service" "$REPO/systemd/skyard-autodeploy.service" \
  "$REPO/systemd/skyard-autodeploy.timer" "$REPO/systemd/host-firewall.service" \
  "$REPO/systemd/skyard-approvals.service" "$REPO/systemd/skyard-mcp.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now skyard-firewall.service >/dev/null 2>&1
systemctl restart skyard-firewall.service
systemctl enable --now skyard-autodeploy.timer >/dev/null 2>&1
systemctl enable --now skyard-approvals.service >/dev/null 2>&1
note "skyard-firewall: active, skyard-autodeploy.timer and skyard-approvals: enabled; skyard-mcp unit installed"

# --- 6. Host firewall (nftables) ------------------------------------------------------
say "Host firewall"
install -d -m 755 /etc/nftables.d
if [ -f /etc/nftables.d/host.nft ]; then
  note "/etc/nftables.d/host.nft exists, left as it is"
else
  install -m 644 "$REPO/nftables/host.nft" /etc/nftables.d/host.nft
  lan=$(ip -o route show default 2>/dev/null | awk '{print $5; exit}')
  [[ "$lan" =~ ^[A-Za-z0-9._-]{1,15}$ ]] || lan=""
  [ -n "$lan" ] && sed -i -E "s|^define LAN  = \"[^\"]*\"|define LAN  = \"$lan\"|" /etc/nftables.d/host.nft
  [ "$EDGE_IP" != 127.0.0.1 ] && sed -i -E "s|^define EDGE = [^ ]+|define EDGE = $EDGE_IP|" /etc/nftables.d/host.nft
  sed -i -E "s|^define VPN  = \"[^\"]*\"|define VPN  = \"$VPN_IF\"|" /etc/nftables.d/host.nft
  # shellcheck disable=SC2016  # $LAN is nft's, not the shell's
  [ -n "$TLS_EMAIL" ] && sed -i -E 's|^#[[:space:]]*(iifname \$LAN tcp dport \{ 80, 443 \} accept.*)$|\t\t\1|' /etc/nftables.d/host.nft
  if ! ip link show "$VPN_IF" >/dev/null 2>&1; then   # no VPN: keep SSH open, or you lock yourself out
    # shellcheck disable=SC2016
    sed -i -E 's|^#[[:space:]]*(iifname \$LAN tcp dport 22 accept.*)$|\t\t\1|' /etc/nftables.d/host.nft
  fi
  note "installed /etc/nftables.d/host.nft (LAN = ${lan:-?}, VPN = $VPN_IF; check LAN, VPN, EDGE before enabling it)"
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
if ! id skyard-mcp >/dev/null 2>&1; then
  nologin=$(command -v nologin || echo /bin/false)
  useradd --system --home-dir /var/lib/skyard-mcp --no-create-home --shell "$nologin" skyard-mcp
  note "created user skyard-mcp (home /var/lib/skyard-mcp, no login shell)"
fi
install -d -m 700 -o skyard-mcp -g skyard-mcp /var/lib/skyard-mcp
users=()
for u in $ADMINS; do id "$u" >/dev/null 2>&1 && users+=("$u") || warn "user $u does not exist, skipped"; done
[ "$HERMES" = 1 ] && users+=(hermes)
tmp=$(mktemp)
{
  echo "# skyard: these users run the CLI as root without a password (it re-runs itself via sudo)."
  for u in "${users[@]}"; do printf '%-8s ALL=(root) NOPASSWD: /opt/skyard/bin/skyard\n' "$u"; done
  echo "# skyard-mcp runs only the gate (the MCP server's allowlist)."
  printf '%-8s ALL=(root) NOPASSWD: /opt/skyard/bin/skyard-gate\n' skyard-mcp
} >"$tmp"
visudo -cqf "$tmp" || die "generated sudoers file is invalid"
install -m 440 -o root -g root "$tmp" /etc/sudoers.d/skyard
rm -f "$tmp"
if [ ${#users[@]} -gt 0 ]; then
  note "/etc/sudoers.d/skyard: ${users[*]} (skyard), skyard-mcp (skyard-gate only)"
else
  warn "no admin user given (SKYARD_ADMIN); only root can run the CLI"
  note "/etc/sudoers.d/skyard: skyard-mcp (skyard-gate only)"
fi
if [ -f /etc/skyard/secrets/mcp.env ]; then
  systemctl enable --now skyard-mcp.service >/dev/null 2>&1
  note "skyard-mcp.service: enabled (token file present)"
else
  note "skyard-mcp.service: installed but not enabled; create /etc/skyard/secrets/mcp.env with SKYARD_MCP_TOKEN from 'openssl rand -hex 32' (mode 600, root), then: systemctl enable --now skyard-mcp.service (docs/mcp.md)"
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

if [ "$ROUTER" = caddy ]; then
  say "Router (Caddy)"
  rdir=/var/lib/docker/compose/router
  install -d -m 755 "$rdir" "$rdir/caddy" "$rdir/caddy/manual" "$rdir/caddy/skyard" "$rdir/caddy/tls"
  [ -f "$rdir/caddy/Caddyfile" ] || install -m 644 "$REPO/caddy/Caddyfile" "$rdir/caddy/Caddyfile"
  if [ ! -f "$rdir/compose.yml" ]; then
    install -m 644 "$REPO/caddy/compose.yml" "$rdir/compose.yml"
    printf 'SKYARD_EDGE_IP=%s\n' "$EDGE_IP" >"$rdir/.env"
  fi
  if [ -n "$TLS_EMAIL" ] && [ ! -f "$rdir/caddy/tls/global" ]; then
    # Certificates on demand, for the names the router has a site for (it asks itself first).
    cat >"$rdir/caddy/tls/global" <<EOF
email $TLS_EMAIL
on_demand_tls {
	ask http://127.0.0.1:8080/_router/tls-allowed
}
EOF
    cat >"$rdir/caddy/tls/sites" <<'EOF'
# HTTPS for every name the router knows: the sites on :8080 answer, with X-Forwarded-Proto https.
https:// {
	tls {
		on_demand
	}
	reverse_proxy 127.0.0.1:8080
}

http:// {
	redir https://{host}{uri} 308
}
EOF
    note "TLS: certificates from Let's Encrypt on demand ($TLS_EMAIL); ports 80 and 443 must reach this host"
  fi
  (cd "$rdir" && docker compose up -d --quiet-pull 2>&1 | sed 's/^/    /')
  sleep 2
  (cd "$rdir" && docker compose exec -T router caddy validate --config /etc/caddy/Caddyfile >/dev/null 2>&1) \
    || die "the router doesn't accept its Caddyfile: cd $rdir && docker compose exec router caddy validate --config /etc/caddy/Caddyfile"
  note "router running: $rdir (router_dir and router_service \"router\" are skyard's defaults)"
fi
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

Next steps (README.md, "Getting started"):
  1. Put the OpenRouter key into /etc/skyard/secrets/openrouter.env (OPENROUTER_API_KEY=..., chmod 600)
  2. Edit /etc/skyard/skyard.toml: [agent] model and [review] model (two different models)
  3. Add a project:  skyard init <name> --from <path or git URL>   (or --empty)
  4. Deploys: DNS *.<app_domain> to this host (or your edge), skyard staging-login, skyard otp-setup
  Optional: ntfy for approvals on your phone, Hermes (Telegram), Open WebUI, Tailscale for sharing dev servers
  MCP clients (Hermes, Open WebUI): docs/mcp.md; enable with /etc/skyard/secrets/mcp.env
EOF
