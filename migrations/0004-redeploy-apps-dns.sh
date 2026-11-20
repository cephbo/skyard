#!/usr/bin/env bash
# Restart the deployed apps, so they resolve names under gVisor (own resolv.conf, fixed IPs)
"$SKYARD" redeploy --all --yes \
  || echo "Some apps didn't restart (see above); they keep running as before. Fix them, then: skyard redeploy --all"
