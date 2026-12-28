#!/usr/bin/env bash
# Set up skyard-mcp: user, sudoers rule, internal network, host.nft; enable only with mcp.env
# The SSH link for Hermes stays in this release (release B); this only adds the MCP server.
MCP_USER=skyard-mcp
MCP_HOME="${SKYARD_MCP_HOME:-/var/lib/skyard-mcp}"
SUDOERS="${SKYARD_SUDOERS:-/etc/sudoers.d/skyard}"
HOST_NFT="${SKYARD_HOST_NFT:-/etc/nftables.d/host.nft}"
MCP_ENV="${SKYARD_MCP_ENV:-/etc/skyard/secrets/mcp.env}"
DOCKER="${SKYARD_DOCKER:-docker}"
VISUDO="${SKYARD_VISUDO:-visudo}"
SYSTEMCTL="${SKYARD_SYSTEMCTL:-systemctl}"
NFT="${SKYARD_NFT:-nft}"
MCP_NET=skyard-mcp
MCP_SUBNET=172.31.1.0/24
MCP_GATEWAY=172.31.1.1
MCP_BRIDGE=br-skyard-mcp
MCP_SUDO_LINE="skyard-mcp ALL=(root) NOPASSWD: /opt/skyard/bin/skyard-gate"

# --- user and home -----------------------------------------------------------
if ! id "$MCP_USER" >/dev/null 2>&1; then
  NOLOGIN=$(command -v nologin || echo /bin/false)
  USERADD="${SKYARD_USERADD:-useradd}"
  "$USERADD" --system --home-dir "$MCP_HOME" --no-create-home --shell "$NOLOGIN" "$MCP_USER"
  echo "created user $MCP_USER (home $MCP_HOME, no login shell)"
else
  echo "user $MCP_USER exists"
fi
install -d -m 700 "$MCP_HOME"
UID_N=$(id -u "$MCP_USER")
GID_N=$(id -g "$MCP_USER")
chown "$UID_N:$GID_N" "$MCP_HOME"

# --- sudoers: only the gate, never full skyard -------------------------------
install -d -m 755 "$(dirname "$SUDOERS")"
TMP=$(mktemp)
if [ -f "$SUDOERS" ]; then
  grep -vE '^[[:space:]]*skyard-mcp[[:space:]]+' "$SUDOERS" > "$TMP" || true
else
  echo "# skyard: these users run the CLI as root without a password (it re-runs itself via sudo)." > "$TMP"
fi
printf '%s\n' "$MCP_SUDO_LINE" >> "$TMP"
if ! "$VISUDO" -cqf "$TMP"; then
  rm -f "$TMP"
  echo "generated sudoers file is invalid; left $SUDOERS alone" >&2
  exit 1
fi
install -m 440 "$TMP" "$SUDOERS"
rm -f "$TMP"
echo "$SUDOERS: $MCP_USER may run /opt/skyard/bin/skyard-gate only"

# --- internal network --------------------------------------------------------
if "$DOCKER" network inspect "$MCP_NET" >/dev/null 2>&1; then
  GOT=$("$DOCKER" network inspect --format '{{.Driver}}|{{.Internal}}|{{range .IPAM.Config}}{{.Subnet}}|{{.Gateway}}{{end}}|{{index .Options "com.docker.network.bridge.name"}}|{{index .Options "com.docker.network.bridge.enable_icc"}}' "$MCP_NET")
  WANT="bridge|true|$MCP_SUBNET|$MCP_GATEWAY|$MCP_BRIDGE|false"
  if [ "$GOT" != "$WANT" ]; then
    echo "network $MCP_NET exists but differs from the expected configuration:" >&2
    echo "  got:  $GOT" >&2
    echo "  want: $WANT" >&2
    exit 1
  fi
  echo "network $MCP_NET exists"
else
  if ! python3 - "$DOCKER" "$MCP_SUBNET" <<'PY'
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
    echo "$MCP_SUBNET is already used by another Docker network; free it or set up skyard-mcp by hand" >&2
    exit 1
  fi
  ROUTE=""
  if command -v ip >/dev/null 2>&1; then
    ROUTE=$(ip -4 route show "$MCP_SUBNET" 2>/dev/null || true)
  fi
  if [ -n "$ROUTE" ]; then
    echo "$MCP_SUBNET is already routed on the host; free it before creating $MCP_NET" >&2
    exit 1
  fi
  "$DOCKER" network create --driver bridge --internal \
    --subnet "$MCP_SUBNET" --gateway "$MCP_GATEWAY" \
    -o com.docker.network.bridge.name="$MCP_BRIDGE" \
    -o com.docker.network.bridge.enable_icc=false "$MCP_NET" >/dev/null
  echo "created network $MCP_NET ($MCP_SUBNET, bridge $MCP_BRIDGE, internal, no traffic between containers)"
fi

# --- host.nft: allow 8765 from br-skyard-mcp only ----------------------------
MCP_NFT_ACCEPT='iifname "br-skyard-mcp" ip daddr 172.31.1.1 tcp dport 8765 accept'
MCP_NFT_DROP='iifname "br-skyard-mcp" drop'
if [ ! -f "$HOST_NFT" ]; then
  echo "no $HOST_NFT: nothing to do"
elif grep -q 'br-skyard-mcp' "$HOST_NFT"; then
  echo "$HOST_NFT already has the skyard-mcp rules"
else
  NEW=$(mktemp)
  RESULT=$(python3 - "$HOST_NFT" "$NEW" <<'PY'
import re, sys
src, dst = sys.argv[1], sys.argv[2]
text = open(src).read()
pat = re.compile(r'^(\s*)iifname\s+"br-hermes"\s+ip\s+protocol\s+tcp\s+tcp\s+dport\s+22\s+accept\b')
out, done = [], False
for line in text.splitlines(keepends=True):
    out.append(line)
    m = pat.match(line)
    if m and not done:
        ind = m.group(1)
        out.append(f'{ind}iifname "br-skyard-mcp" ip daddr 172.31.1.1 tcp dport 8765 accept   # skyard-mcp -> MCP API (IPv4)\n')
        out.append(f'{ind}iifname "br-skyard-mcp" drop                                        # nothing else from skyard-mcp\n')
        done = True
if not done:
    print("UNEXPECTED")
    sys.exit(0)
open(dst, "w").write("".join(out))
print("added br-skyard-mcp accept/drop")
PY
)
  case "$RESULT" in
    UNEXPECTED|"")
      echo "$HOST_NFT doesn't look like the template here, so it's left alone. Add these lines yourself:"
      echo "  $MCP_NFT_ACCEPT   # before: iifname { \"docker0\", \"br-*\" } accept"
      echo "  $MCP_NFT_DROP"
      rm -f "$NEW" ;;
    *)
      CHECK=$(mktemp)
      if "$NFT" -c -f "$NEW" 2>"$CHECK"; then
        cp -p "$HOST_NFT" "$HOST_NFT.0.46.bak"
        cat "$NEW" > "$HOST_NFT"
        echo "$HOST_NFT: $RESULT (old file: $HOST_NFT.0.46.bak)"
        if "$SYSTEMCTL" is-active --quiet host-firewall.service 2>/dev/null; then
          "$SYSTEMCTL" reload host-firewall.service && echo "host-firewall reloaded"
        fi
      else
        echo "the changed $HOST_NFT didn't pass nft -c, so it's left alone:"
        sed 's/^/  /' "$CHECK"
        echo "Add these lines yourself:"
        echo "  $MCP_NFT_ACCEPT   # before: iifname { \"docker0\", \"br-*\" } accept"
        echo "  $MCP_NFT_DROP"
      fi
      rm -f "$CHECK" "$NEW" ;;
  esac
fi

# --- enable the service only when its token file exists ----------------------
if [ -f "$MCP_ENV" ]; then
  "$SYSTEMCTL" daemon-reload
  "$SYSTEMCTL" enable --now skyard-mcp.service
  ACTIVE=$("$SYSTEMCTL" is-active skyard-mcp.service 2>/dev/null || true)
  echo "skyard-mcp.service: ${ACTIVE:-active}"
else
  echo "skyard-mcp.service is installed but not enabled: create $MCP_ENV with"
  echo "  SKYARD_MCP_TOKEN=<output of: openssl rand -hex 32>  (mode 600, owned by root)"
  echo "then: sudo systemctl enable --now skyard-mcp.service"
fi
