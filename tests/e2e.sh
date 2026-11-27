#!/usr/bin/env bash
# End-to-end test on a real host: real Docker, gVisor, Caddy, the proxies and the firewall.
# It creates a throwaway project and takes it through the whole path:
#
#   init -> staging (v1) -> prod (v1) -> headless agent run -> preview (v2)
#        -> merge (review gate) -> staging (v2) -> prod (v2) -> rollback prod and staging (v1)
#
# plus a network probe from a container on the restricted network (gVisor): no direct
# internet, the LLM proxy answers and filters paths, the egress proxy wants its token and
# allows only the allowlist. At the end the project is removed (rm -y), unless --keep.
#
# Prod deploys and the prod rollback need your approval: three pushes come to your phone.
# --no-prod skips them (staging is rolled back instead). The agent run costs a few cents.
#
#   sudo tests/e2e.sh [--model <model>] [--no-prod] [--keep]
set -Eeuo pipefail

MODEL="" PROD=1 KEEP=0
while [ $# -gt 0 ]; do
    case "$1" in
        --model) MODEL="$2"; shift 2 ;;
        --no-prod) PROD=0; shift ;;
        --keep) KEEP=1; shift ;;
        *) echo "usage: sudo $0 [--model <model>] [--no-prod] [--keep]" >&2; exit 2 ;;
    esac
done
[ "$(id -u)" -eq 0 ] || { echo "run it as root: sudo $0" >&2; exit 2; }

SK=/opt/skyard/bin/skyard
P="e2e-$(date +%m%d%H%M%S)"
STATE=/var/lib/skyard
WORK=$(mktemp -d)
step=0 failed="" current=""
B=$'\e[1m' G=$'\e[32m' R=$'\e[31m' N=$'\e[0m'

log() { current="$*"; printf '\n%s[%d] %s%s\n' "$B" "$((step += 1))" "$*" "$N"; }
ok() { printf '%s  ok%s %s\n' "$G" "$N" "$*"; }
fail() { printf '%s  FAILED%s %s\n' "$R" "$N" "$*"; failed="$failed\n  - $*"; return 1; }

cleanup() {
    rc=$?
    if [ "$KEEP" -eq 0 ] && [ -d "/etc/skyard/projects/$P" ]; then
        printf '\nRemoving %s ...\n' "$P"
        "$SK" rm "$P" -y >/dev/null 2>&1 || echo "  could not remove it: sudo skyard rm $P -y"
    elif [ "$KEEP" -eq 1 ]; then
        printf '\nKept %s. Remove it with: sudo skyard rm %s -y\n' "$P" "$P"
    fi
    rm -rf "$WORK"
    if [ -n "$failed" ] || [ "$rc" -ne 0 ]; then
        printf '\n%sStopped at step %d (%s).%s%b\n' "$R" "$step" "$current" "$N" "$failed"
        exit 1
    fi
    printf '\n%sAll end-to-end steps passed.%s\n' "$G" "$N"
    exit "$rc"
}
trap cleanup EXIT
trap 'printf "%s  FAILED%s line %s: %s\n" "$R" "$N" "$LINENO" "$BASH_COMMAND" >&2' ERR

# json <file-or-> <python expression on d>
json() { python3 -c 'import json,sys; d=json.load(open(sys.argv[1]) if sys.argv[1]!="-" else sys.stdin); print(eval(sys.argv[2]))' "$@"; }

# serves <deployment> <text>: the deployment's web container answers with the text.
serves() {
    local inst=$1 want=$2 c body
    c=$(json "$STATE/$P/instances/$inst.json" 'd["containers"]["web"]')
    body=$(docker exec "$c" python3 -c "import os, urllib.request as u; print(u.urlopen('http://127.0.0.1:' + os.environ['PORT'] + '/').read().decode())")
    if grep -q "$want" <<<"$body"; then ok "$inst serves '$want'"; else fail "$inst should serve '$want'"; fi
}

# gated <command...>: runs a skyard command; when it stops for a review, waits for the review
# and tries again.
gated() {
    local out id
    for _ in 1 2 3; do
        if out=$("$SK" "$@" 2>&1); then printf '%s\n' "$out"; return 0; fi
        printf '%s\n' "$out"
        id=$(grep -o 'skyard wait [0-9a-z-]*' <<<"$out" | head -1 | cut -d' ' -f3)
        [ -n "$id" ] || return 1
        echo "  waiting for review $id ..."
        "$SK" wait "$id" -t 1200 >/dev/null || { "$SK" status "$id" >&2 || true; return 1; }
    done
    return 1
}

# approve <command...>: runs a skyard command that asks for approval, then waits for it.
approve() {
    local out id code
    out=$(gated "$@" --json) || { printf '%s\n' "$out"; fail "skyard $*"; }
    head -n -1 <<<"$out"   # the review gate's messages, if there was a review
    id=$(tail -n 1 <<<"$out" | json - 'd["request"]')
    printf '  %sRequest %s waits for your approval.%s\n' "$B" "$id" "$N"
    read -r -p "  Code from your authenticator (or Enter, then approve on your phone): " code </dev/tty
    if [ -n "$code" ]; then
        "$SK" approve "$id" "$code" -w || fail "approving $id with the code"
    fi
    if "$SK" wait "request:$id" -t 900 --json > "$WORK/req.json"; then ok "request $id approved"
    else cat "$WORK/req.json"; fail "request $id was not approved"; fi
}

log "host checks"
"$SK" --version
docker info --format '{{json .Runtimes}}' | grep -q runsc && ok "gVisor runtime" || fail "gVisor (runsc) is not a Docker runtime"
"$SK" doctor || fail "skyard doctor reports problems"

log "init $P from a seed repo"
seed="$WORK/seed"
mkdir -p "$seed"
cat > "$seed/deploy.toml" <<'EOF'
[services.web]
runtime = "python3.12"
start   = "python -m http.server $PORT --bind 0.0.0.0"
health  = "/"
EOF
echo '<h1>skyard e2e v1</h1>' > "$seed/index.html"
git -C "$seed" init -q -b main
git -C "$seed" -c user.name=e2e -c user.email=e2e@localhost add -A
git -C "$seed" -c user.name=e2e -c user.email=e2e@localhost commit -qm "v1"
# init clones as the user who ran sudo (their keys): give them the seed repo.
if [ -n "${SUDO_USER:-}" ] && [ "$SUDO_USER" != root ]; then
    chmod 711 "$WORK"
    chown -R "$SUDO_USER:" "$seed"
fi
"$SK" init "$P" --from "$seed"
"$SK" config "$P" set review true
"$SK" config "$P" set egress allowlist
"$SK" config "$P" set egress_allow example.com
ok "project created (review on, egress allowlist)"

log "network probe from the restricted network (before anything costs money)"
LLM_IP=$(docker inspect skyard-llm-proxy -f '{{(index .NetworkSettings.Networks "skyard-restricted").IPAddress}}')
EGR_IP=$(docker inspect skyard-egress-proxy -f '{{(index .NetworkSettings.Networks "skyard-restricted").IPAddress}}')
TOKEN=$(json "$STATE/egress/tokens.json" "d['$P']")
IMAGE=$("$SK" config "$P" | awk '$1 == "image" {print $3}' | tr -d '"')
cat > "$WORK/probe.py" <<'EOF'
import base64, os, socket, sys, urllib.error, urllib.request
bad = 0
def check(name, got, want):
    global bad
    good = want(got)
    print(("  ok " if good else "  FAILED ") + name + ("" if good else f"  (got: {got})"))
    bad += not good
def status(url):
    try:
        return urllib.request.urlopen(url, timeout=10).status
    except urllib.error.HTTPError as e:
        return e.code
    except Exception as e:
        return repr(e)
def connect(host, auth):
    try:
        s = socket.create_connection(("skyard-egress-proxy", 3128), timeout=10)
        hdr = f"CONNECT {host}:443 HTTP/1.1\r\nHost: {host}:443\r\n"
        if auth:
            hdr += "Proxy-Authorization: Basic " + base64.b64encode(auth.encode()).decode() + "\r\n"
        s.sendall((hdr + "\r\n").encode())
        line = s.recv(200).split(b"\r\n")[0].decode()
        s.close()
        return line
    except Exception as e:
        return repr(e)
def direct():
    try:
        socket.create_connection(("1.1.1.1", 443), timeout=5).close()
        return "connected"
    except OSError as e:
        return repr(e)
check("no direct internet", direct(), lambda g: g != "connected")
check("LLM proxy: /api/v1/models answers 200", status("http://skyard-llm-proxy:8080/api/v1/models"), lambda g: g == 200)
check("LLM proxy: other paths get 403", status("http://skyard-llm-proxy:8080/api/v1/keys"), lambda g: g == 403)
auth = f"{os.environ['P']}:{os.environ['TOKEN']}"
check("egress proxy: no token, 407", connect("pypi.org", None), lambda g: " 407" in g)
check("egress proxy: pypi.org allowed", connect("pypi.org", auth), lambda g: " 200" in g)
check("egress proxy: egress_allow (example.com) allowed", connect("example.com", auth), lambda g: " 200" in g)
check("egress proxy: example.org refused", connect("example.org", auth), lambda g: " 200" not in g)
sys.exit(1 if bad else 0)
EOF
# probe <runtime>: the checks above from a container on the restricted network
probe() {
    docker run --rm --runtime "$1" --network skyard-restricted -v "$WORK/probe.py:/probe.py:ro" \
        --add-host "skyard-llm-proxy:$LLM_IP" --add-host "skyard-egress-proxy:$EGR_IP" \
        -e P="$P" -e TOKEN="$TOKEN" python:3.12-slim python3 /probe.py
}
# the way pi reaches the model: Node in the agent image, with the agent's proxy settings
agent_fetch() {
    local url="http://$P:$TOKEN@skyard-egress-proxy:3128"
    docker run --rm --runtime runsc --network skyard-restricted --entrypoint node \
        --add-host "skyard-llm-proxy:$LLM_IP" --add-host "skyard-egress-proxy:$EGR_IP" \
        -e HTTPS_PROXY="$url" -e HTTP_PROXY="$url" -e https_proxy="$url" -e http_proxy="$url" \
        -e NO_PROXY=skyard-llm-proxy,localhost,127.0.0.1 -e no_proxy=skyard-llm-proxy,localhost,127.0.0.1 \
        -e NODE_USE_ENV_PROXY=1 "$IMAGE" -e '
fetch("http://skyard-llm-proxy:8080/api/v1/models", {signal: AbortSignal.timeout(10000)})
  .then(r => { console.log("  node " + process.version + ": HTTP " + r.status); process.exit(r.status === 200 ? 0 : 1) })
  .catch(e => { console.log("  node " + process.version + ": " + (e.cause || e)); process.exit(1) })'
}
echo "gVisor (runsc), as agents run:"
if probe runsc; then
    ok "restricted network under gVisor"
else
    echo "the same with runc, to tell gVisor from the firewall:"
    probe runc || true
    echo "diagnostics:"
    docker info -f '  docker {{.ServerVersion}}, firewall backend: {{if .FirewallBackend}}{{.FirewallBackend.Driver}}{{else}}(not reported){{end}}' || true
    printf '  bridge-nf-call-iptables: %s\n' "$(cat /proc/sys/net/bridge/bridge-nf-call-iptables 2>/dev/null || echo 'br_netfilter not loaded')"
    docker network inspect skyard-restricted -f '  skyard-restricted: {{json .Options}} {{range .Containers}}{{.Name}}={{.IPv4Address}} {{end}}' || true
    iptables -S SKYARD-ALLOW | sed 's/^/  /' || true
    iptables -S DOCKER-USER | sed 's/^/  /' || true
    iptables -S FORWARD | sed 's/^/  /' || true
    iptables -S DOCKER-FORWARD 2>/dev/null | grep -- skyard-r | sed 's/^/  /' || true
    fail "network probe"
fi
echo "pi's way to the model (Node in $IMAGE, with the agent's proxy settings):"
agent_fetch && ok "agents reach the LLM proxy" || fail "agents can't reach the LLM proxy"

log "staging v1"
"$SK" deploy "$P" staging -w
serves staging "skyard e2e v1"

if [ "$PROD" -eq 1 ]; then
    log "prod v1 (approval)"
    approve deploy "$P" prod
    "$SK" wait "$P" prod -t 900 >/dev/null || true
    serves prod "skyard e2e v1"
fi

log "headless agent run"
"$SK" run "$P" -t "e2e change" ${MODEL:+-m "$MODEL"} --json -p \
    "In index.html, replace 'skyard e2e v1' with 'skyard e2e v2'. Change nothing else. Commit the change." \
    | tee "$WORK/run.json"
RUN=$(json "$WORK/run.json" 'd["run"]')
S=$(json "$WORK/run.json" 'd["session"]')
"$SK" wait "$RUN" -t 1200 --json > "$WORK/run-done.json" || true
[ "$(json "$WORK/run-done.json" 'd["status"]')" = ok ] && ok "run $RUN" \
    || { "$SK" logs "$RUN" | tail -n 30; fail "run $RUN did not finish ok"; }
[ -n "$("$SK" diff "$P" "$S" 2>/dev/null | grep '^+.*v2')" ] && ok "the branch has the change" \
    || fail "the session branch doesn't contain the change"

log "preview of the session"
"$SK" deploy "$P" "$S" -w || "$SK" wait "$P" "preview-$S" -t 900
serves "preview-$S" "skyard e2e v2"

log "merge (review gate)"
gated merge "$P" "$S" && ok "merged after a passing review" || fail "merge"

log "staging v2"
"$SK" deploy "$P" staging -w
serves staging "skyard e2e v2"

if [ "$PROD" -eq 1 ]; then
    log "prod v2 (review gate, approval)"
    approve deploy "$P" prod
    "$SK" wait "$P" prod -t 900 >/dev/null || true
    serves prod "skyard e2e v2"

    log "rollback prod (approval)"
    approve rollback "$P" prod
    "$SK" wait "$P" prod -t 900 >/dev/null || true
    serves prod "skyard e2e v1"
fi

log "rollback staging"
"$SK" rollback "$P" staging -w
serves staging "skyard e2e v1"

log "deployments"
"$SK" deployments "$P"
