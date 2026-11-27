#!/usr/bin/env bash
# Runs the scenario scripts against bin/skyard with a fake docker (no root, no Docker needed).
# Each script prints what happened; the output is kept in tests/out/<name>.txt for review.
# Usage: tests/run.sh [name...]     (default: all)
set -u
cd "$(dirname "$0")" || exit 1
export PATH="$PWD/fakebin:$PATH"
tmp=$(mktemp -d)
mkdir -p out
names=("$@")
[ ${#names[@]} -eq 0 ] && names=(test_sessions test_sessions_more test_sessions_github test_deploy test_hooks test_prod test_inherit test_v07 test_v08 test_v09 test_v13 test_v14 test_v15 test_v16 test_dns test_titles test_devserver test_ui test_v20 test_v22 test_v25 test_v26 test_v28 test_v30 test_v31 test_v33 test_v34 test_v35 test_v36 test_v37 test_v38)
fail=0
for n in "${names[@]}"; do
  export FAKE_DOCKER_STATE="$tmp/$n-docker.json"
  if python3 "$n.py" "$tmp/$n" >"out/$n.txt" 2>&1; then
    printf 'ok    %s\n' "$n"
  else
    printf 'FAIL  %s (see tests/out/%s.txt)\n' "$n" "$n"; tail -5 "out/$n.txt" | sed 's/^/      /'
    fail=1
  fi
done
chattr -R -a "$tmp" 2>/dev/null; rm -rf "$tmp"
exit $fail
