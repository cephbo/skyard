#!/usr/bin/env bash
# update.sh - bring an installed skyard host up to date with this repo.
#
#   cd ~/skyard && git pull && sudo ./update.sh
#
#   sudo ./update.sh --dry-run    show what would change, change nothing
#
# What it does:
#   1. installs every repo file whose installed copy differs (CLI, gate, firewall, Hermes files, units)
#   2. runs what those changes need: systemctl daemon-reload, restarting the affected units,
#      `skyard setup` and `skyard router-sync` after a CLI change, restarting Hermes after a skill change
#   3. runs new one-time steps from migrations/ (see migrations/README.md), each only once
#   4. tells you about changed templates it never touches itself (host.nft, the Caddy and Hermes
#      compose files, the workstation wrapper, the completion there, the gVisor package), with the
#      command to see the diff
#   5. records what it applied in /var/lib/skyard/update-state.json and runs `skyard doctor`
#
# It stops at the first error; fix the cause and run it again.
set -Eeuo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STATE_FILE=/var/lib/skyard/update-state.json
DRY=0
MARK=0
case "${1:-}" in
  "") ;;
  -n|--dry-run) DRY=1 ;;
  --mark-current) MARK=1 ;;   # used by install.sh: record the repo state, change nothing
  -h|--help) sed -n '2,18p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
  *) echo "usage: sudo $0 [--dry-run]" >&2; exit 2 ;;
esac

say()  { printf '\033[1m==> %s\033[0m\n' "$*"; }
note() { printf '    %s\n' "$*"; }
warn() { printf '\033[33m    warn: %s\033[0m\n' "$*"; }
die()  { printf '\033[31merror: %s\033[0m\n' "$*" >&2; exit 1; }
trap 'die "update.sh stopped at line $LINENO. Fix the cause and run it again."' ERR

[ "$(id -u)" -eq 0 ] || die "run as root: sudo $0"
[ -x /opt/skyard/bin/skyard ] || die "skyard is not installed here; use install.sh for a new host"
[ -f "$REPO/bin/skyard" ] || die "run it from the skyard repo"

# The repo usually belongs to your user; let root's git read it without trusting its hooks.
g() { git -C "$REPO" -c safe.directory="$REPO" -c core.fsmonitor=false "$@"; }
COMMIT=$(g rev-parse --short HEAD 2>/dev/null || echo unknown)
sha() { if [ -f "$1" ]; then sha256sum "$1" | cut -d' ' -f1; else echo none; fi; }

# --- What goes where ------------------------------------------------------------------
# repo path | installed path | mode | what a change needs (comma-separated)
#   cli          skyard setup + skyard router-sync (shell completion is refreshed whenever it differs)
#   reload       systemctl daemon-reload
#   restart:U    restart unit U (if it is running; skyard-firewall is started if it is not)
#   hermes       restart the Hermes container, so it reloads its skills
FILES=(
  "bin/skyard|/opt/skyard/bin/skyard|755|cli,restart:skyard-approvals.service"
  "bin/skyard-gate|/opt/skyard/bin/skyard-gate|755|restart:skyard-mcp.service"
  "bin/skyard-mcp|/opt/skyard/bin/skyard-mcp|755|restart:skyard-mcp.service"
  "lib/skyard/mcp_tools.py|/opt/skyard/lib/skyard/mcp_tools.py|644|restart:skyard-mcp.service"
  "sbin/firewall|/opt/skyard/sbin/firewall|755|restart:skyard-firewall.service"
  "hermes/skyard|/opt/skyard/hermes/bin/skyard|755|"
  "hermes/SKILL.md|/opt/skyard/hermes/skills/skyard/SKILL.md|644|hermes"
  "mcp/SKILL.md|/opt/skyard/mcp/SKILL.md|644|hermes,mcp-skill"
  "skyard.toml.example|/opt/skyard/skyard.toml.example|644|"
  "systemd/skyard-firewall.service|/etc/systemd/system/skyard-firewall.service|644|reload,restart:skyard-firewall.service"
  "systemd/skyard-autodeploy.service|/etc/systemd/system/skyard-autodeploy.service|644|reload"
  "systemd/skyard-autodeploy.timer|/etc/systemd/system/skyard-autodeploy.timer|644|reload,restart:skyard-autodeploy.timer"
  "systemd/host-firewall.service|/etc/systemd/system/host-firewall.service|644|reload"
  "systemd/skyard-approvals.service|/etc/systemd/system/skyard-approvals.service|644|reload,restart:skyard-approvals.service"
  "systemd/skyard-mcp.service|/etc/systemd/system/skyard-mcp.service|644|reload,restart:skyard-mcp.service"
)
# The CLI's code: every part in lib/skyard/ (bin/skyard loads them). mcp_tools.py is not a
# CLI part; it is listed above because only skyard-mcp loads it.
for f in "$REPO"/lib/skyard/*.py; do
  if [ "$(basename "$f")" = mcp_tools.py ]; then continue; fi
  FILES+=("lib/skyard/$(basename "$f")|/opt/skyard/lib/skyard/$(basename "$f")|644|cli,restart:skyard-approvals.service")
done
# Units added to systemd/ later, and not listed above, are installed with a daemon-reload
# and a note; a migration enables them if they should run.
for f in "$REPO"/systemd/*; do
  rel="systemd/$(basename "$f")"
  printf '%s\n' "${FILES[@]}" | grep -q "^$rel|" || FILES+=("$rel|/etc/systemd/system/$(basename "$f")|644|reload,new-unit")
done

# Templates: you keep your own copy of these, so they are never overwritten.
# repo path | where your copy usually is | what to do
TEMPLATES=(
  "nftables/host.nft|/etc/nftables.d/host.nft|merge into your copy, then: nft -c -f /etc/nftables.d/host.nft && systemctl reload host-firewall"
  "caddy/Caddyfile|<router_dir>/caddy/Caddyfile|merge into the router's Caddyfile, then reload the router"
  "caddy/compose.yml|<router_dir>/compose.yml|merge into the router's compose file, then: docker compose up -d"
  "hermes/compose.yml|Hermes' compose file|merge into Hermes' compose file, then: docker compose up -d"
  "workstation/skyard|the wrapper on your workstation|on your workstation, after git pull: ./workstation/install.sh"
  "workstation/install.sh|the installer on your workstation|on your workstation, after git pull: ./workstation/install.sh"
  "packaging/gvisor/PKGBUILD|the installed package gvisor-local (Arch)|as your user: cd packaging/gvisor && makepkg -si (Debian/Ubuntu: apt upgrade runsc)"
)

# --- State of the last update -------------------------------------------------------------
state_get() {   # state_get <python expression on s>
  python3 - "$STATE_FILE" "$1" <<'PY'
import json, sys
try:
    s = json.load(open(sys.argv[1]))
except (OSError, ValueError):
    s = {}
r = eval(sys.argv[2], {"s": s})
print("\n".join(r) if isinstance(r, list) else ("" if r is None else r))
PY
}
LAST_COMMIT=$(state_get 's.get("commit")')
mapfile -t APPLIED < <(state_get 's.get("migrations", [])')
mapfile -t MIGRATIONS < <(find "$REPO/migrations" -maxdepth 1 -type f -name '[0-9]*.sh' -printf '%f\n' 2>/dev/null | sort)

# state_patch <python dict expression>: merge keys into the state file. The expression sees
# env (the environment), lines(text) and now(); values are passed in through the environment.
state_patch() {
  python3 - "$STATE_FILE" "$1" <<'PY'
import json, os, sys, time
path, expr = sys.argv[1:3]
try:
    s = json.load(open(path))
except (OSError, ValueError):
    s = {}
lines = lambda v: [l for l in v.splitlines() if l]
s.update(eval(expr, {"env": os.environ, "lines": lines,
                     "now": lambda: time.strftime("%Y-%m-%dT%H:%M:%S%z")}))
os.makedirs(os.path.dirname(path), exist_ok=True)
with open(path + ".tmp", "w") as f:
    json.dump(s, f, indent=2, sort_keys=True)
os.chmod(path + ".tmp", 0o600)
os.replace(path + ".tmp", path)
PY
}
save_migrations() { MIG="$(printf '%s\n' "$@")" state_patch '{"migrations": sorted(lines(env["MIG"]))}'; }
save_pending()    { PEND="$(printf '%s\n' "$@")" state_patch '{"pending_actions": sorted(lines(env["PEND"]))}'; }
# The end of a successful update: remember the commit and the templates, nothing pending.
save_done() {
  TPL="$(for t in "${TEMPLATES[@]}"; do r=${t%%|*}; printf '%s\t%s\n' "$r" "$(sha "$REPO/$r")"; done)" \
  COMP="$(completion_sha)" COMMIT="$COMMIT" \
  state_patch '{"commit": env["COMMIT"], "updated": now(), "pending_actions": [], "completion": env["COMP"],
                "templates": dict(l.split("\t") for l in lines(env["TPL"]))}'
}
# The completion script your workstation got from the server: changes when commands or options do.
completion_sha() { /opt/skyard/bin/skyard completion zsh 2>/dev/null | sha256sum | cut -d' ' -f1; }   # the installed CLI (run as root, it only loads root-owned parts)

if ((MARK)); then
  save_migrations "${MIGRATIONS[@]}"
  save_done
  note "recorded repo state $COMMIT in $STATE_FILE (all current migrations count as done)"
  exit 0
fi

# --- 1. Changed files ----------------------------------------------------------------------
say "skyard update: ${LAST_COMMIT:-never recorded} -> $COMMIT$( ((DRY)) && echo '  (dry run)')"
if [ -n "$(g status --porcelain --untracked-files=no 2>/dev/null)" ]; then
  warn "the repo has uncommitted changes; they are installed as they are"
fi
old_version=$(/opt/skyard/bin/skyard --version 2>/dev/null | awk '{print $2}')

# Follow-ups of an earlier update that stopped before finishing are done again.
declare -A ACTIONS=()
mapfile -t carried < <(state_get 's.get("pending_actions", [])')
for a in "${carried[@]}"; do [ -n "$a" ] && ACTIONS[$a]=1; done
((${#ACTIONS[@]} == 0)) || note "redoing what the last, unfinished update left: ${!ACTIONS[*]}"

say "Files"
todo=()
for entry in "${FILES[@]}"; do
  IFS='|' read -r rel dest mode needs <<<"$entry"
  src="$REPO/$rel"
  [ -f "$src" ] || continue
  if [ "$(sha "$src")" = "$(sha "$dest")" ]; then
    # Same content: fix the mode silently if needed.
    ((DRY)) || [ "$(stat -c %a "$dest")" = "$mode" ] || chmod "$mode" "$dest"
    continue
  fi
  todo+=("$entry")
  if [ -e "$dest" ]; then note "update  $rel -> $dest"; else note "new     $rel -> $dest"; fi
  IFS=',' read -ra list <<<"$needs"
  for n in "${list[@]}"; do [ -n "$n" ] && ACTIONS[$n]=1; done
done
((${#todo[@]})) || note "all installed files are up to date"
if ((DRY == 0)); then
  # Remembered first, so a failure from here on doesn't lose a restart.
  ((${#ACTIONS[@]} == 0)) || save_pending "${!ACTIONS[@]}"
  for entry in "${todo[@]}"; do
    IFS='|' read -r rel dest mode _ <<<"$entry"
    install -D -m "$mode" -o root -g root "$REPO/$rel" "$dest"
  done
fi

# --- 2. What the changes need ---------------------------------------------------------------
act() {   # act "description" command...
  if ((DRY)); then note "would: $1"; else note "$1"; shift; "$@"; fi
}
if ((${#ACTIONS[@]})); then
  say "Applying"
  if [ -n "${ACTIONS[reload]:-}" ]; then act "systemctl daemon-reload" systemctl daemon-reload; fi
  # The firewall first (setup fills its chains), then setup: it converts config files to this
  # version's layout, which the other restarted units read.
  if [ -n "${ACTIONS[restart:skyard-firewall.service]:-}" ]; then
    act "restart skyard-firewall (container firewall rules)" systemctl restart skyard-firewall.service
  fi
  if [ -n "${ACTIONS[cli]:-}" ]; then
    act "skyard setup (directories, group, config for this version)" sh -c '/opt/skyard/bin/skyard setup >/dev/null'
  fi
  for key in "${!ACTIONS[@]}"; do
    case "$key" in
      restart:skyard-firewall.service) ;;
      restart:*)
        unit=${key#restart:}
        if systemctl is-active --quiet "$unit" || systemctl is-enabled --quiet "$unit" 2>/dev/null; then
          act "restart $unit" systemctl restart "$unit"
        else
          note "$unit is not enabled, not restarted"
        fi ;;
    esac
  done
  if [ -n "${ACTIONS[new-unit]:-}" ]; then
    note "new systemd unit(s) installed; they run once a migration or you enable them"
  fi
fi

# --- 3. One-time migrations -------------------------------------------------------------------
pending=()
for m in "${MIGRATIONS[@]}"; do
  printf '%s\n' "${APPLIED[@]}" | grep -qxF "$m" || pending+=("$m")
done
if ((${#pending[@]})); then
  say "Migrations"
  for m in "${pending[@]}"; do
    desc=$(sed -n '2s/^# \{0,1\}//p' "$REPO/migrations/$m")
    if ((DRY)); then
      note "would run: $m  ($desc)"
      continue
    fi
    note "$m  ($desc)"
    script="$REPO/migrations/$m"
    if ! env REPO="$REPO" SKYARD=/opt/skyard/bin/skyard bash -Eeuo pipefail "$script" 2>&1 | sed 's/^/      /'; then
      die "migration $m failed; fix the cause and run update.sh again (it runs $m again)"
    fi
    APPLIED+=("$m")
    save_migrations "${APPLIED[@]}"     # a later failure must not run this one twice
  done
fi

# Router files are rendered by the CLI: regenerate them after a CLI change
# (after migrations, which may have changed instances or config).
if [ -n "${ACTIONS[cli]:-}${ACTIONS[hermes]:-}" ]; then say "Finishing"; fi
if [ -n "${ACTIONS[cli]:-}" ]; then
  act "skyard router-sync (regenerate and reload the router files of deployed apps)" \
    sh -c '/opt/skyard/bin/skyard router-sync >/dev/null'
fi
if [ -n "${ACTIONS[hermes]:-}" ]; then
  if docker inspect hermes >/dev/null 2>&1; then
    act "restart Hermes (reloads the skyard skill)" sh -c 'docker restart hermes >/dev/null'
  else
    note "no container named hermes; restart Hermes yourself so it reloads the skill"
  fi
fi
if [ -n "${ACTIONS[mcp-skill]:-}" ]; then
  note "Open WebUI needs a manual refresh: paste /opt/skyard/mcp/SKILL.md into the model's instructions"
fi

# Shell completion is generated by the installed CLI; refresh it whenever it differs
# (a new CLI, or a host that never had it).
completions() {   # completions check|install
  local shell dest tmp out=1
  for shell in zsh bash; do
    case $shell in
      zsh) dest=/usr/local/share/zsh/site-functions/_skyard ;;
      bash) dest=/etc/bash_completion.d/skyard ;;
    esac
    tmp=$(mktemp)
    if /opt/skyard/bin/skyard completion "$shell" >"$tmp" 2>/dev/null && ! cmp -s "$tmp" "$dest"; then
      out=0
      [ "$1" = install ] && install -D -m 644 "$tmp" "$dest"
    fi
    rm -f "$tmp"
  done
  return $out
}
if completions check; then
  if ((DRY)); then note "would: refresh the zsh and bash completion"; else completions install; note "refreshed the zsh and bash completion (new shells pick it up)"; fi
fi

# --- 4. Templates ---------------------------------------------------------------------------------
notices=()
for t in "${TEMPLATES[@]}"; do
  IFS="|" read -r rel yours howto <<<"$t"
  old=$(state_get "s.get('templates', {}).get('$rel')")
  new=$(sha "$REPO/$rel")
  if [ -n "$old" ] && [ "$old" != "$new" ]; then
    notices+=("$rel changed. Your copy: $yours. To do: $howto")
    if [ -n "$LAST_COMMIT" ] && g cat-file -e "$LAST_COMMIT" 2>/dev/null; then
      notices+=("  see the change: git diff $LAST_COMMIT -- $rel")
    fi
  fi
done
old_comp=$(state_get 's.get("completion")')
if [ -n "$old_comp" ] && [ "$old_comp" != "$(completion_sha)" ]; then
  notices+=("Shell completion changed (new commands or options). On your workstation, refresh it:")
  notices+=("  ./workstation/install.sh")
fi
if ((${#notices[@]})); then
  say "Templates and your workstation (not touched; update by hand)"
  for n in "${notices[@]}"; do note "$n"; done
fi

# --- 5. Record and check -------------------------------------------------------------------------------
if ((DRY)); then
  say "Dry run: nothing was changed"
  exit 0
fi
save_done
new_version=$(/opt/skyard/bin/skyard --version 2>/dev/null | awk '{print $2}')
say "Done: skyard ${old_version:-?}$([ "$old_version" != "$new_version" ] && echo " -> $new_version"), repo $COMMIT"
/opt/skyard/bin/skyard doctor | grep -v '^ok ' || true
