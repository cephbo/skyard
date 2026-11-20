#!/usr/bin/env bash
# Restart the deployed apps, so they run under the runtime from skyard.toml (gVisor)
if ! grep -qE '^runtime[[:space:]]*=[[:space:]]*"runsc"' /etc/skyard/skyard.toml; then
  echo "skyard doesn't use gVisor on this host: apps left as they are"
  exit 0
fi
"$SKYARD" redeploy --all --yes \
  || echo "Some apps didn't restart (see above); they keep running as before. Fix them, then: skyard redeploy --all"
