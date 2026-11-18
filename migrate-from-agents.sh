#!/usr/bin/env bash
# migrate-from-agents.sh - move an existing "agents" setup to "skyard" on the same host.
#
#   sudo ./migrate-from-agents.sh           dry run: checks everything, shows what it would do
#   sudo ./migrate-from-agents.sh --apply   does it (apps are down for a few minutes)
#
# What it does, in order:
#    1. checks: no runs or deploys in progress, nothing in the way
#    2. backs up configs and state to /root/skyard-migration-<time>.tar.gz
#    3. stops the autodeploy timer and the deployed apps
#    4. moves /etc, /srv, /var/lib, /var/log and /opt from agents to skyard
#    5. rewrites paths in the configs and the state files
#    6. renames the git group, installs the new CLI, gate, firewall and Hermes files
#    7. converts the sudo rule and Hermes' authorized_keys
#    8. replaces the agents-net network with skyard-net (same subnet, bridge br-skyard)
#    9. replaces the systemd units and firewall chains, updates /etc/nftables.d/host.nft
#   10. moves the generated router files and updates the router's Caddyfile and compose file
#   11. copies the apps' data volumes to their new names (the old ones are kept)
#   12. starts every app again from its current release, under the new names
#   13. removes the old app containers and networks of apps that came back up
#   14. updates and restarts Hermes, re-enables autodeploy, runs skyard doctor
#
# It stops at the first error. Fix the cause and run it again: finished steps are skipped.
set -Eeuo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APPLY=0
case "${1:-}" in
--apply) APPLY=1 ;;
"" | --dry-run) ;;
*)
  echo "usage: sudo $0 [--apply]" >&2
  exit 2
  ;;
esac
STAMP=$(date +%Y%m%d-%H%M%S)
HELPER_IMAGE="${SKYARD_HELPER_IMAGE:-alpine:3}"

step() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }
note() { printf '    %s\n' "$*"; }
warn() {
  printf '\033[33m    warn: %s\033[0m\n' "$*"
  WARNINGS+=("$*")
}
die() {
  printf '\033[31merror: %s\033[0m\n' "$*" >&2
  exit 1
}
WARNINGS=()
trap 'die "stopped at line $LINENO (exit $?). Fix the cause and run the script again; finished steps are skipped."' ERR

# act "description" command...: runs the command with --apply, otherwise only describes it.
act() {
  local desc=$1
  shift
  if ((APPLY)); then
    printf '    - %s\n' "$desc"
    "$@"
  else printf '    would: %s\n' "$desc"; fi
}

# compose_up DIR PROJECT "file1,file2" [SERVICE]: recreate with the same project and files as before.
compose_up() {
  local args=(--project-directory "$1" -p "$2") f
  IFS=',' read -ra fs <<<"$3"
  for f in "${fs[@]}"; do args+=(-f "$f"); done
  docker compose "${args[@]}" up -d --force-recreate ${4:+"$4"} >/dev/null
}

quiet() { "$@" >/dev/null; }

# Where things are right now (old place, or new place when resuming).
pick() { if [ -e "$2" ]; then echo "$2"; else echo "$1"; fi; } # pick OLD NEW

# --- 1. Checks -------------------------------------------------------------------
step "1. Checks"
[ "$(id -u)" -eq 0 ] || die "run as root: sudo $0"
for f in bin/skyard bin/skyard-gate sbin/firewall hermes/skyard hermes/SKILL.md \
  systemd/skyard-firewall.service systemd/skyard-autodeploy.service systemd/skyard-autodeploy.timer; do
  [ -f "$REPO/$f" ] || die "missing $REPO/$f; run this from the skyard repo"
done
command -v python3 >/dev/null && command -v docker >/dev/null || die "python3 and docker are needed"
docker info >/dev/null 2>&1 || die "docker is not running"

ETC=$(pick /etc/agents /etc/skyard)
STATE=$(pick /var/lib/agents /var/lib/skyard)
[ -d "$ETC" ] || die "neither /etc/agents nor /etc/skyard exists: nothing to migrate (use install.sh)"
CONF="$ETC/agents.toml"
[ -f "$CONF" ] || CONF="$ETC/skyard.toml"
[ -f "$CONF" ] || die "no agents.toml or skyard.toml in $ETC"

for d in /etc/agents /srv/agents /var/lib/agents /var/log/agents /opt/agents; do
  new=${d/agents/skyard}
  if [ -e "$d" ] && [ -e "$new" ]; then die "both $d and $new exist; move or remove one of them first"; fi
  if [ -e "$d" ] && mountpoint -q "$d"; then die "$d is a mount point; change the mount to $new by hand first"; fi
done

# Settings from the config (with the built-in defaults).
read -r ROUTER_DIR ROUTER_SERVICE OLD_NET < <(
  python3 - "$CONF" <<'PY'
import sys, tomllib
c = tomllib.load(open(sys.argv[1], "rb"))
print(c.get("router_dir", "/var/lib/docker/compose/router"), c.get("router_service", "router"),
      c.get("network", "agents-net"))
PY
)
note "config: $CONF"
note "router: $ROUTER_DIR (service $ROUTER_SERVICE)"

# Nothing may be running: agent runs, builds, deploy jobs.
busy=$(
  python3 - "$STATE/runs" <<'PY'
import json, os, sys
d = sys.argv[1]
if os.path.isdir(d):
    for f in sorted(os.listdir(d)):
        if f.endswith(".json"):
            try:
                r = json.load(open(os.path.join(d, f)))
            except Exception:
                continue
            if r.get("status") == "running":
                print(r.get("run"), r.get("project"), r.get("task") or r.get("mode"))
PY
)
[ -z "$busy" ] || die "runs or deploys are still in progress (stop them or wait):
$busy"
if docker network inspect agents-net >/dev/null 2>&1; then
  n=$(docker network inspect agents-net -f '{{len .Containers}}')
  [ "$n" = 0 ] || die "$n container(s) still attached to agents-net (running agents?); stop them first"
fi
[ -z "$(docker ps -q --filter label=agents.build=1)" ] || die "a build is still running"

OLD_APPS=$(docker ps -aq --filter label=agents.deploy=1 | wc -l)
OLD_VOLS=$(docker volume ls -q --filter label=agents.deploy=1 | grep -c . || true)
note "old app containers: $OLD_APPS, old data volumes: $OLD_VOLS"

label() { docker inspect "$1" -f "{{index .Config.Labels \"$2\"}}"; }
HERMES_DIR=""
HERMES_FILES=""
HERMES_PROJECT=""
if docker inspect hermes >/dev/null 2>&1; then
  HERMES_DIR=$(label hermes com.docker.compose.project.working_dir)
  HERMES_FILES=$(label hermes com.docker.compose.project.config_files)
  HERMES_PROJECT=$(label hermes com.docker.compose.project)
  note "hermes: $HERMES_DIR ($HERMES_FILES)"
else
  warn "no container named hermes found; skipping the Hermes changes"
fi
ROUTER_FILES=""
ROUTER_PROJECT=""
rc=$(docker compose --project-directory "$ROUTER_DIR" ps -q "$ROUTER_SERVICE" 2>/dev/null | head -1 || true)
if [ -n "$rc" ]; then
  ROUTER_FILES=$(label "$rc" com.docker.compose.project.config_files)
  ROUTER_PROJECT=$(label "$rc" com.docker.compose.project)
  note "router compose: $ROUTER_FILES"
else
  warn "router container ($ROUTER_SERVICE in $ROUTER_DIR) not found; skipping the router changes"
fi

if ((APPLY == 0)); then
  note ""
  note "Dry run: nothing is changed. The steps below show what --apply would do."
fi

# --- 2. Backup -------------------------------------------------------------------
step "2. Backup"
BACKUP="/root/skyard-migration-$STAMP.tar.gz"
backup() {
  local items=()
  for p in /etc/agents /etc/skyard /var/lib/agents /var/lib/skyard /var/log/agents /var/log/skyard \
    /opt/agents /opt/skyard /etc/systemd/system/agents-* /etc/sudoers.d /etc/nftables.d \
    "$ROUTER_DIR/caddy" $ROUTER_FILES $HERMES_FILES; do
    [ -e "$p" ] && items+=("$p")
  done
  local home
  home=$(getent passwd hermes | cut -d: -f6 || true)
  [ -n "$home" ] && [ -f "$home/.ssh/authorized_keys" ] && items+=("$home/.ssh/authorized_keys")
  tar --ignore-failed-read -czf "$BACKUP" "${items[@]}" 2>/dev/null
  chmod 600 "$BACKUP"
  note "$BACKUP ($(du -h "$BACKUP" | cut -f1))"
}
act "back up configs, state, units, sudoers, router and Hermes files (not /srv: repos, workspaces, releases)" backup

# --- 3. Stop ---------------------------------------------------------------------
step "3. Stop autodeploy and the deployed apps"
for u in agents-autodeploy.timer agents-autodeploy.service; do
  if systemctl is-active --quiet "$u" 2>/dev/null; then act "stop $u" systemctl stop "$u"; fi
done
running=$(docker ps -q --filter label=agents.deploy=1)
if [ -n "$running" ]; then
  # shellcheck disable=SC2086
  act "stop $(echo "$running" | wc -l) app container(s) (kept until their app is back under the new names)" \
    quiet docker stop -t 20 $running
else
  note "no old app containers running"
fi

# --- 4. Directories ------------------------------------------------------------------
step "4. Move directories"
for d in /etc/agents /srv/agents /var/lib/agents /var/log/agents /opt/agents; do
  new=${d/agents/skyard}
  if [ -e "$d" ]; then act "mv $d $new" mv "$d" "$new"; else note "$new: done"; fi
done
if [ -f /etc/skyard/agents.toml ] || { ((APPLY == 0)) && [ -f /etc/agents/agents.toml ]; }; then
  act "rename agents.toml to skyard.toml" mv /etc/skyard/agents.toml /etc/skyard/skyard.toml
fi

# --- 5. Paths in configs and state ---------------------------------------------------------
step "5. Rewrite paths in configs and state"
rewrite_configs() {
  python3 - <<'PY'
import json, os, re, tomllib
PATHS = [("/etc/agents/", "/etc/skyard/"), ("/srv/agents/", "/srv/skyard/"),
         ("/var/lib/agents/", "/var/lib/skyard/"), ("/var/log/agents/", "/var/log/skyard/"),
         ("/opt/agents/", "/opt/skyard/")]
def fix(text):
    for a, b in PATHS:
        text = text.replace(a, b)
    return text.replace("the agents CLI", "the skyard CLI")
changed = 0
tomls = ["/etc/skyard/skyard.toml"] + [f"/etc/skyard/projects/{p}/project.toml"
                                       for p in sorted(os.listdir("/etc/skyard/projects"))
                                       if os.path.isfile(f"/etc/skyard/projects/{p}/project.toml")]
for path in tomls:
    old = open(path, encoding="utf-8").read()
    new = re.sub(r'^(\s*network\s*=\s*)"agents-net"', r'\1"skyard-net"', fix(old), flags=re.M)
    if path.endswith("skyard.toml") and not re.search(r"^\s*approval_ntfy_topic\s*=", new, re.M):
        # Keep the phone's subscription working; switch to skyard-approvals whenever you like.
        lines = new.splitlines()
        at = next((i for i, l in enumerate(lines) if l.lstrip().startswith("[")), len(lines))
        lines[at:at] = ["# Kept from the agents setup (your phone subscribes to it). New default: skyard-approvals.",
                        'approval_ntfy_topic = "skyard-approvals"', ""]
        new = "\n".join(lines) + "\n"
    if new != old:
        tomllib.loads(new)                      # refuse to write a broken file
        open(path + ".tmp", "w", encoding="utf-8").write(new)
        os.chmod(path + ".tmp", os.stat(path).st_mode & 0o777)
        os.replace(path + ".tmp", path)
        changed += 1
for root, _, files in os.walk("/var/lib/skyard"):
    for f in files:
        if f.endswith(".json"):
            p = os.path.join(root, f)
            try:
                old = open(p, encoding="utf-8").read()
            except (OSError, UnicodeDecodeError):
                continue
            new = fix(old)
            if new != old:
                json.loads(new)
                open(p + ".tmp", "w", encoding="utf-8").write(new)
                os.chmod(p + ".tmp", os.stat(p).st_mode & 0o777)
                os.replace(p + ".tmp", p)
                changed += 1
print(f"    {changed} file(s) updated")
PY
  # Release markers carry the CLI's name.
  if [ -d /srv/skyard/releases ]; then
    find /srv/skyard/releases -mindepth 3 -maxdepth 3 -name .agents-release.json \
      -execdir mv .agents-release.json .skyard-release.json \;
  fi
}
act "paths in skyard.toml, project.toml files and state files; release markers" rewrite_configs

# --- 6. Group and files ------------------------------------------------------------
step "6. Git group and program files"
if getent group agents >/dev/null; then
  if getent group skyard >/dev/null; then die "groups agents and skyard both exist; merge them by hand"; fi
  act "rename group agents to skyard (same gid, so file ownership stays)" groupmod -n skyard agents
else
  note "group skyard: done"
fi
install_files() {
  install -d -m 755 /opt/skyard/bin /opt/skyard/sbin /opt/skyard/hermes/bin /opt/skyard/hermes/skills/skyard
  install -m 755 -o root -g root "$REPO/bin/skyard" "$REPO/bin/skyard-gate" /opt/skyard/bin/
  install -m 755 -o root -g root "$REPO/sbin/firewall" /opt/skyard/sbin/firewall
  install -m 755 -o root -g root "$REPO/hermes/skyard" /opt/skyard/hermes/bin/skyard
  install -m 644 -o root -g root "$REPO/hermes/SKILL.md" /opt/skyard/hermes/skills/skyard/SKILL.md
  rm -f /opt/skyard/bin/agents /opt/skyard/bin/agents-gate /opt/skyard/hermes/bin/agents
  rm -rf /opt/skyard/hermes/skills/pi-agents
  ln -sfn /opt/skyard/bin/skyard /usr/local/bin/skyard
  for l in /usr/local/bin/agents /usr/bin/agents; do
    if [ -L "$l" ] && readlink "$l" | grep -q '/opt/agents/'; then rm -f "$l"; fi
  done
  /opt/skyard/bin/skyard setup >/dev/null
}
act "install skyard, skyard-gate, firewall, Hermes wrapper and skill; /usr/local/bin/skyard" install_files

# --- 7. sudo and SSH -------------------------------------------------------------------
step "7. sudo rule and Hermes' authorized_keys"
mapfile -t OLD_SUDO < <(grep -lsF '/opt/agents/bin/agents' /etc/sudoers.d/* 2>/dev/null || true)
convert_sudo() {
  local tmp
  tmp=$(mktemp)
  for f in "${OLD_SUDO[@]}"; do
    sed -e 's#/opt/agents/bin/agents#/opt/skyard/bin/skyard#g' -e 's/\bagents CLI\b/skyard CLI/g' "$f"
  done >"$tmp"
  visudo -cqf "$tmp" || die "converted sudoers rules are invalid (left unchanged): $tmp"
  install -m 440 -o root -g root "$tmp" /etc/sudoers.d/skyard
  rm -f "$tmp" "${OLD_SUDO[@]}"
}
if [ ${#OLD_SUDO[@]} -gt 0 ]; then
  act "convert ${OLD_SUDO[*]} into /etc/sudoers.d/skyard" convert_sudo
else
  note "sudo: done (or no rule found)"
fi
HHOME=$(getent passwd hermes | cut -d: -f6 || true)
if [ -n "$HHOME" ] && grep -qsF '/opt/agents/bin/agents-gate' "$HHOME/.ssh/authorized_keys"; then
  act "point Hermes' key at /opt/skyard/bin/skyard-gate" \
    sed -i 's#/opt/agents/bin/agents-gate#/opt/skyard/bin/skyard-gate#g' "$HHOME/.ssh/authorized_keys"
else
  note "authorized_keys: done (or no hermes user)"
fi

# --- 8. Network ------------------------------------------------------------------------
step "8. Network for the coding agents"
if docker network inspect agents-net >/dev/null 2>&1; then
  SUBNET=$(docker network inspect agents-net -f '{{range .IPAM.Config}}{{.Subnet}}{{end}}')
  replace_net() {
    docker network rm agents-net >/dev/null
    docker network create --driver bridge --subnet "$SUBNET" \
      -o com.docker.network.bridge.name=br-skyard \
      -o com.docker.network.bridge.enable_icc=false skyard-net >/dev/null
  }
  act "replace agents-net with skyard-net ($SUBNET, bridge br-skyard)" replace_net
elif ! docker network inspect skyard-net >/dev/null 2>&1; then
  act "create skyard-net (172.30.0.0/24)" docker network create --driver bridge --subnet 172.30.0.0/24 \
    -o com.docker.network.bridge.name=br-skyard -o com.docker.network.bridge.enable_icc=false skyard-net
else
  note "skyard-net: done"
fi
[ "$OLD_NET" = agents-net ] || [ "$OLD_NET" = skyard-net ] || warn "your config uses network = \"$OLD_NET\"; left as it is"

# --- 9. Units and firewall -------------------------------------------------------------
step "9. systemd units and firewall"
replace_units() {
  for u in agents-autodeploy.timer agents-autodeploy.service agents-firewall.service; do
    systemctl disable --now "$u" >/dev/null 2>&1 || true
    rm -f "/etc/systemd/system/$u"
  done
  install -m 644 "$REPO/systemd/skyard-firewall.service" "$REPO/systemd/skyard-autodeploy.service" \
    "$REPO/systemd/skyard-autodeploy.timer" /etc/systemd/system/
  [ -f /etc/systemd/system/host-firewall.service ] || install -m 644 "$REPO/systemd/host-firewall.service" /etc/systemd/system/
  systemctl daemon-reload
  systemctl enable skyard-firewall.service >/dev/null 2>&1
  systemctl restart skyard-firewall.service # removes the AGENTS-* chains, adds SKYARD-*
}
act "replace agents-* units with skyard-*; firewall chains AGENTS-* -> SKYARD-*" replace_units
if [ -f /etc/nftables.d/host.nft ] && grep -q 'br-agents' /etc/nftables.d/host.nft; then
  fix_nft() {
    sed -i -e 's/br-agents/br-skyard/g' -e 's/agents gate/skyard-gate/g' /etc/nftables.d/host.nft
    nft -c -f /etc/nftables.d/host.nft
    if systemctl is-active --quiet host-firewall.service; then systemctl reload host-firewall.service; fi
  }
  act "host.nft: br-agents -> br-skyard, check, reload host-firewall" fix_nft
else
  note "host.nft: done (or not present)"
fi

# --- 10. Router ------------------------------------------------------------------------
step "10. Router"
if [ -n "$ROUTER_FILES" ]; then
  fix_router() {
    local c="$ROUTER_DIR/caddy"
    if [ -d "$c/agents" ]; then
      [ -e "$c/skyard" ] && die "$c/agents and $c/skyard both exist"
      mv "$c/agents" "$c/skyard"
    fi
    install -d -m 755 "$c/skyard"
    find "$c/skyard" -maxdepth 1 -type f -exec sed -i \
      -e 's#/srv/agents/releases#/srv/skyard/releases#g' -e 's/by the agents CLI/by the skyard CLI/' {} +
    if [ -f "$c/Caddyfile" ]; then
      sed -i -e 's#^\(\s*\)import agents/\*#\1import skyard/*#' \
        -e 's#agents/ (generated by the agents CLI)#skyard/ (generated by the skyard CLI)#' "$c/Caddyfile"
      grep -q 'import skyard/\*' "$c/Caddyfile" || warn "no 'import skyard/*' in $c/Caddyfile: add it by hand"
    fi
    local f
    IFS=',' read -ra files <<<"$ROUTER_FILES"
    for f in "${files[@]}"; do
      if [ -f "$f" ]; then sed -i 's#/srv/agents/releases#/srv/skyard/releases#g' "$f"; fi
    done
    compose_up "$ROUTER_DIR" "$ROUTER_PROJECT" "$ROUTER_FILES" "$ROUTER_SERVICE"
    sleep 2
    docker compose --project-directory "$ROUTER_DIR" exec -T "$ROUTER_SERVICE" \
      caddy validate --config /etc/caddy/Caddyfile >/dev/null 2>&1 || die "the router config does not validate; see: docker compose --project-directory $ROUTER_DIR logs $ROUTER_SERVICE"
  }
  act "caddy/agents -> caddy/skyard, 'import skyard/*' in the Caddyfile, releases mount in compose, recreate the router" fix_router
else
  note "skipped (router not found)"
fi

# --- 11. Data volumes ----------------------------------------------------------------------
step "11. Data volumes"
mapfile -t VOLS < <(docker volume ls -q --filter label=agents.deploy=1)
copy_volume() {
  local old=$1 new=$2
  docker image inspect "$HELPER_IMAGE" >/dev/null 2>&1 || docker pull -q "$HELPER_IMAGE" >/dev/null
  docker volume create --label skyard.deploy=1 "$new" >/dev/null
  if ! docker run --rm --network none -v "$old:/from:ro" -v "$new:/to" "$HELPER_IMAGE" \
    sh -c 'cp -a /from/. /to/'; then
    docker volume rm "$new" >/dev/null 2>&1 || true
    die "copying $old failed"
  fi
}
copied=0
for v in "${VOLS[@]}"; do
  [ -n "$v" ] || continue
  new="skyard-${v#agents-}"
  if docker volume inspect "$new" >/dev/null 2>&1; then continue; fi
  act "copy volume $v -> $new" copy_volume "$v" "$new"
  copied=$((copied + 1))
done
((copied)) || note "nothing to copy"

# --- 12. Apps -------------------------------------------------------------------------
step "12. Start the apps again under the new names"
mapfile -t INSTANCES < <(docker ps -a --filter label=agents.deploy=1 \
  --format '{{.Label "agents.project"}} {{.Label "agents.instance"}}' | sort -u)
FAILED=()
DONE=()
for line in "${INSTANCES[@]}"; do
  [ -n "$line" ] || continue
  read -r p inst <<<"$line"
  if ((APPLY)); then
    printf '    - %s %s: ' "$p" "$inst"
    if out=$(/opt/skyard/bin/skyard redeploy "$p" "$inst" --yes --wait 2>&1); then
      echo "running"
      DONE+=("$p $inst")
    else
      echo "FAILED"
      echo "$out" | tail -3 | sed 's/^/        /'
      FAILED+=("$p $inst")
    fi
  else
    printf '    would: skyard redeploy %s %s --yes --wait\n' "$p" "$inst"
  fi
done
((${#INSTANCES[@]})) || note "no apps with containers"
act "regenerate all router files (static-only sites included)" sh -c '/opt/skyard/bin/skyard router-sync >/dev/null'

# --- 13. Cleanup -----------------------------------------------------------------------
step "13. Remove old app containers and networks"
if ((APPLY == 0)); then
  for line in "${INSTANCES[@]}"; do
    [ -n "$line" ] && printf '    would: remove the old containers of %s once it runs under the new name\n' "$line"
  done
  for n in $(docker network ls --filter label=agents.deploy=1 --format '{{.Name}}'); do
    printf '    would: remove network %s once it is empty\n' "$n"
  done
fi
for line in "${DONE[@]}"; do
  read -r p inst <<<"$line"
  mapfile -t olds < <(docker ps -aq --filter label=agents.deploy=1 --filter "label=agents.project=$p" \
    --filter "label=agents.instance=$inst")
  if ((${#olds[@]})); then act "remove old containers of $p $inst" quiet docker rm -f "${olds[@]}"; fi
done
for n in $(docker network ls -q --filter label=agents.deploy=1); do
  if [ "$(docker network inspect "$n" -f '{{len .Containers}}')" = 0 ]; then
    act "remove network $(docker network inspect "$n" -f '{{.Name}}')" quiet docker network rm "$n"
  fi
done

# --- 14. Hermes, autodeploy, check -------------------------------------------------------------
step "14. Hermes, autodeploy, check"
if [ -n "$HERMES_FILES" ]; then
  fix_hermes() {
    local f
    IFS=',' read -ra files <<<"$HERMES_FILES"
    for f in "${files[@]}"; do
      [ -f "$f" ] || continue
      sed -i -e 's#agents-host:host-gateway#skyard-host:host-gateway#' \
        -e 's#/opt/agents/hermes/bin:/opt/agents/bin#/opt/skyard/hermes/bin:/opt/skyard/bin#' \
        -e 's#/opt/agents/hermes/skills/pi-agents:/opt/data/skills/pi-agents#/opt/skyard/hermes/skills/skyard:/opt/data/skills/skyard#' \
        -e 's#/opt/agents/#/opt/skyard/#g' -e 's#the agents CLI#the skyard CLI#g' "$f"
    done
    local vol
    vol=$(docker inspect hermes -f '{{range .Mounts}}{{if eq .Destination "/opt/data"}}{{.Name}}{{end}}{{end}}')
    if [ -n "$vol" ]; then
      docker image inspect "$HELPER_IMAGE" >/dev/null 2>&1 || docker pull -q "$HELPER_IMAGE" >/dev/null
      docker run --rm --network none -v "$vol:/d" "$HELPER_IMAGE" sh -c '
        rmdir /d/skills/pi-agents 2>/dev/null
        cd /d/.ssh 2>/dev/null || exit 0
        [ -f agents_ed25519 ] && [ ! -e skyard_ed25519 ] && mv agents_ed25519 skyard_ed25519
        [ -f agents_ed25519.pub ] && [ ! -e skyard_ed25519.pub ] && mv agents_ed25519.pub skyard_ed25519.pub
        exit 0'
    fi
    compose_up "$HERMES_DIR" "$HERMES_PROJECT" "$HERMES_FILES"
  }
  act "Hermes compose: skyard-host, /opt/skyard mounts, skill 'skyard'; SSH key -> skyard_ed25519; recreate" fix_hermes
fi
act "enable skyard-autodeploy.timer" systemctl enable --now skyard-autodeploy.timer

if ((APPLY == 0)); then
  step "Dry run finished"
  note "Nothing was changed. Run again with --apply to migrate."
  exit 0
fi

step "Check"
/opt/skyard/bin/skyard doctor || true

step "Done"
note "Backup: $BACKUP"
if ((${#FAILED[@]})); then
  printf '\033[31m    These apps did not come back up:\033[0m\n'
  for f in "${FAILED[@]}"; do note "  $f   (skyard app-logs $f; then: skyard redeploy $f)"; done
  note "  Their old containers are kept (stopped); 'docker start' on them brings back the old version."
fi
for w in "${WARNINGS[@]}"; do note "warn: $w"; done
leftover=$(docker volume ls -q --filter label=agents.deploy=1 | tr '\n' ' ')
cat <<EOF

    Left for you:
    - Old data volumes, kept as a fallback. Once the apps look right:
        docker volume rm $leftover
    - Your laptop: replace the agents wrapper with laptop/skyard from the repo.
    - Your own git checkouts on this host: git remote set-url agents /srv/skyard/git/<project>.git
    - Optional: ntfy topic skyard-approvals -> skyard-approvals (ntfy ACL, phone, skyard.toml),
      and Hermes' webhook routes pi-runs/pi-deploys -> skyard-runs/skyard-deploys ([notify] in skyard.toml).
EOF
