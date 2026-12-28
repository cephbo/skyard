#!/usr/bin/env bash
# Static checks: syntax, ruff (bugs and unused names), pyright (types, basic mode) and
# ShellCheck. A missing tool is skipped with a note, so this runs anywhere; install them with
#   pip install ruff pyright      and      apt install shellcheck
# The CLI's parts are joined in PARTS order first, the way bin/skyard runs them, so names
# defined in one part and used in another resolve.
set -u
cd "$(dirname "$0")/.." || exit 1
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
fail=0
step() { printf '\n== %s\n' "$1"; }
have() { command -v "$1" >/dev/null 2>&1 || { echo "skipped: $1 is not installed"; return 1; }; }

python3 - "$tmp/skyard.py" <<'EOF'
import re, sys
src = open("bin/skyard").read()
parts = re.search(r"PARTS = \((.*?)\)", src, re.S).group(1)
names = [p.strip().strip('"') for p in parts.split(",") if p.strip()]
open(sys.argv[1], "w").write("".join(open(f"lib/skyard/{n}.py").read() for n in names))
EOF
cp bin/skyard-gate "$tmp/skyard_gate.py"
cp bin/skyard-mcp "$tmp/skyard_mcp.py"
cp lib/skyard/mcp_tools.py "$tmp/mcp_tools.py"

step "executable scripts"
# every tracked file starting with #! must be executable (a copy can lose the bit)
bad=$(git ls-files 2>/dev/null | while read -r f; do
    [ -f "$f" ] && [ "$(head -c2 "$f")" = "#!" ] && [ ! -x "$f" ] && echo "$f"; done)
if [ -n "$bad" ]; then printf 'not executable: %s\n' $bad; fail=1; else echo ok; fi

step "syntax"
python3 -m py_compile "$tmp/skyard.py" "$tmp/skyard_gate.py" "$tmp/skyard_mcp.py" "$tmp/mcp_tools.py" bin/skyard && echo ok || fail=1

step "ruff"
if have ruff; then
    # F: unused or undefined names; E9: syntax; B: likely bugs. Ignored: zip() strictness,
    # raise-from style, unused loop variables, and closures over loop variables (used in
    # the same iteration here). The tests/*.py scenarios run inside the CLI's namespace, so
    # they are left out.
    ruff check --quiet --output-format concise --select E9,F,B --ignore B007,B023,B904,B905 \
        "$tmp/skyard.py" "$tmp/skyard_gate.py" "$tmp/skyard_mcp.py" "$tmp/mcp_tools.py" tests/fakebin/docker && echo ok || fail=1
fi

step "pyright (basic)"
if have pyright; then
    # Optional-access checks are off: values from JSON and from locks are checked at runtime.
    cat > "$tmp/pyrightconfig.json" <<'EOF'
{"pythonVersion": "3.11", "typeCheckingMode": "basic",
 "reportOptionalSubscript": false, "reportOptionalMemberAccess": false,
 "reportOptionalIterable": false}
EOF
    (cd "$tmp" && pyright -p pyrightconfig.json skyard.py skyard_gate.py skyard_mcp.py mcp_tools.py) | tail -n 20 \
        | grep -v '^No configuration\|^Assuming\|^Searching\|^Found [0-9]* source' ; \
        [ "${PIPESTATUS[0]}" -eq 0 ] || fail=1
fi

step "shellcheck"
if have shellcheck; then
    shellcheck -S warning install.sh update.sh sbin/firewall workstation/skyard workstation/install.sh \
        migrations/*.sh tests/run.sh tests/check.sh tests/e2e.sh && echo ok || fail=1
fi

echo
[ "$fail" -eq 0 ] && echo "All checks passed." || echo "Some checks failed."
exit "$fail"
