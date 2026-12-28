#!/usr/bin/env bash
# Runs the scenario scripts against bin/skyard with a fake docker: no Docker, no network, nothing
# on the host is touched (every path skyard uses points into a temporary directory).
# skyard itself only runs as root, and as root it only loads code that belongs to root, so this
# re-runs itself with sudo and tests a root-owned copy of the repo. The output is kept in
# tests/out/<name>.txt (owned by you) for review.
# Usage: tests/run.sh [name...]     (default: all)
set -u
if [ "$(id -u)" -ne 0 ]; then
  exec sudo "$0" "$@"
fi
here="$(cd "$(dirname "$0")" && pwd)"
tmp=$(mktemp -d)
# A root-owned copy, so the loader's ownership check passes (your checkout stays as it is).
mkdir "$tmp/repo"
tar -C "$here/.." --exclude=.git --exclude=tests/out --exclude=__pycache__ -cf - . | tar -C "$tmp/repo" -xf - --no-same-owner
chown -R root:root "$tmp/repo" && chmod -R go-w "$tmp/repo"
cd "$tmp/repo/tests" || exit 1
export PATH="$PWD/fakebin:$PATH"   # docker, iptables, ip6tables, nft, systemctl: fakes
owner="${SUDO_USER:-}"
unset SUDO_USER                     # so skyard doesn't add you to the skyard group again
mkdir -p out "$here/out"
names=("$@")
[ ${#names[@]} -eq 0 ] && names=(test_sessions test_sessions_more test_sessions_github test_deploy test_hooks test_prod test_inherit test_v07 test_v08 test_v09 test_v13 test_v14 test_v15 test_v16 test_dns test_titles test_devserver test_ui test_v20 test_v22 test_v25 test_v26 test_v28 test_v30 test_v31 test_v33 test_v34 test_v35 test_v36 test_v37 test_v38 test_v39 test_v45 test_v46_cli test_v46_gate test_v46_tools test_v46_mcp test_v46_install)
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
cp out/*.txt "$here/out/" 2>/dev/null
[ -n "$owner" ] && chown -R "$owner:" "$here/out"
chattr -R -a "$tmp" 2>/dev/null; rm -rf "$tmp"
exit $fail
