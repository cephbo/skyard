#!/usr/bin/env bash
# Switch the global runtime to gVisor (runsc), if it is installed and starts
CONF=/etc/skyard/skyard.toml
if ! grep -qE '^runtime[[:space:]]*=[[:space:]]*"runc"' "$CONF"; then
  echo "runtime in $CONF is not \"runc\": left as it is"
  exit 0
fi

path=$(docker info --format '{{json .Runtimes}}' \
  | python3 -c 'import json,sys; print(json.load(sys.stdin).get("runsc", {}).get("path", ""))')
path=$(command -v "$path" 2>/dev/null || echo "$path")
if [ -z "$path" ] || [ ! -f "$(dirname "$path")/gvisor-bin/gvisor_sentry" ] \
   || ! "$path" --network=none "do" true >/dev/null 2>&1; then
  echo "gVisor is not installed or doesn't start, so skyard keeps runtime = \"runc\"."
  echo "To switch later: install it (README, section gVisor), then set runtime = \"runsc\""
  echo "in $CONF and check with: skyard doctor"
  exit 0
fi

sed -i -E 's|^runtime[[:space:]]*=[[:space:]]*"runc".*$|runtime = "runsc"           # gVisor (packaging/gvisor); "runc" = Docker'"'"'s default runtime|' "$CONF"
echo "runtime = \"runsc\" in $CONF: new agent runs and builds use gVisor."
echo "Deployed apps switch with their next deploy, or now: skyard redeploy <project> <target>"
if grep -lE '^runtime[[:space:]]*=' /etc/skyard/projects/*/project.toml 2>/dev/null | grep -q .; then
  echo "These projects set their own runtime and keep it:"
  grep -lE '^runtime[[:space:]]*=' /etc/skyard/projects/*/project.toml | sed 's|^|  |'
fi
