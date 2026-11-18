# One-time update steps

`update.sh` installs changed files and runs the obvious follow-ups (daemon-reload, restarting
the firewall, `skyard router-sync`, restarting Hermes). Anything else a change needs on an
existing host goes here, as a script that runs once per host. For example:
- renaming a config key in `/etc/skyard/skyard.toml`
- enabling a new systemd unit
- redeploying the apps because the way containers are started changed

## Rules

- **Name:** `NNNN-what-it-does.sh`, numbered in order (`0001-…`, `0002-…`). They run sorted by
  name.
- **Line 2** is a comment with a one-line description; `update.sh` prints it.
- **Each script runs once per host.** `update.sh` records it in
  `/var/lib/skyard/update-state.json` after it succeeds. A fresh `install.sh` marks all existing
  ones as done, since a new host already has the current layout.
- **Make it safe to run twice anyway.** If a script fails halfway, the next `update.sh` runs it
  again from the start. A host whose state file is missing also runs everything.
- It runs as root with `bash -Eeuo pipefail`, after the new files are installed. The first
  error stops the update.
- Available: `$REPO` (this repo) and `$SKYARD` (`/opt/skyard/bin/skyard`).
- Never change a migration once it is committed: hosts that already ran it won't run it again.
  Add a new one instead.

## Example

```bash
#!/usr/bin/env bash
# Restart every deployed app, so the new container settings apply
for f in /var/lib/skyard/*/instances/*.json; do
  [ -e "$f" ] || continue
  project=$(basename "$(dirname "$(dirname "$f")")")
  "$SKYARD" redeploy "$project" "$(basename "$f" .json)" --yes --wait
done
```
