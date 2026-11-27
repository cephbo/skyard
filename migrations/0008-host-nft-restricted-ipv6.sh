#!/usr/bin/env bash
# host.nft: drop skyard-restricted and IPv6 from containers (your copy, edited carefully)
# /etc/nftables.d/host.nft is yours, so update.sh never replaces it. This makes exactly the two
# changes of 0.32.0, and only if the old lines are there: br-skyard-r joins the drop set of
# skyard's networks, and an IPv6 drop goes before the blanket accept of container bridges.
# The result must pass `nft -c`; the old file stays next to it. Anything unexpected: the file
# is left alone and the two lines are printed for you to add.
F=${SKYARD_HOST_NFT:-/etc/nftables.d/host.nft}
[ -f "$F" ] || { echo "no $F: nothing to do"; exit 0; }
NEW=$(mktemp)
trap 'rm -f "$NEW"' EXIT

RESULT=$(python3 - "$F" "$NEW" <<'PY'
import re, sys
src, dst = sys.argv[1], sys.argv[2]
text = open(src).read()
has_r = "br-skyard-r" in text
has_v6 = re.search(r"nfproto\s+ipv6", text) is not None
if has_r and has_v6:
    print("NOTHING")
    sys.exit(0)
drop = re.compile(r'^(\s*)iifname\s*\{\s*"br-hermes"\s*,\s*"br-skyard"\s*\}\s*drop\b')
accept = re.compile(r'^(\s*)iifname\s*\{\s*"docker0"\s*,\s*"br-\*"\s*\}\s*accept\b')
out, changed = [], []
for line in text.splitlines(keepends=True):
    if not has_r and drop.match(line):
        line = drop.sub(r'\1iifname { "br-hermes", "br-skyard", "br-skyard-r" } drop', line, count=1)
        changed.append("br-skyard-r added to the drop set")
        has_r = True
    m = accept.match(line)
    if m and not has_v6:
        out.append(f'{m.group(1)}iifname {{ "docker0", "br-*" }} meta nfproto ipv6 drop   '
                   "# containers -> host over IPv6: nothing\n")
        changed.append("IPv6 drop before the container accept")
        has_v6 = True
    out.append(line)
if not (has_r and has_v6):
    print("UNEXPECTED")
    sys.exit(0)
open(dst, "w").write("".join(out))
print("; ".join(changed))
PY
)

show_lines() {
  echo "Add these two lines to $F yourself (see the repo's nftables/host.nft), then:"
  echo "  sudo nft -c -f $F && sudo systemctl reload host-firewall"
  echo '    iifname { "br-hermes", "br-skyard", "br-skyard-r" } drop   # replaces the line without br-skyard-r'
  echo '    iifname { "docker0", "br-*" } meta nfproto ipv6 drop       # just before: iifname { "docker0", "br-*" } accept'
}

case "$RESULT" in
  NOTHING)
    echo "$F already has both lines" ;;
  UNEXPECTED|"")
    echo "$F doesn't look like the template here, so it's left alone."
    show_lines ;;
  *)
    CHECK=$(mktemp)
    if nft -c -f "$NEW" 2>"$CHECK"; then
      cp -p "$F" "$F.0.32.bak"
      cat "$NEW" > "$F"   # keeps the file's owner and mode
      echo "$F: $RESULT (old file: $F.0.32.bak)"
      if systemctl is-active --quiet host-firewall.service 2>/dev/null; then
        systemctl reload host-firewall.service && echo "host-firewall reloaded"
      fi
    else
      echo "the changed $F didn't pass nft -c, so it's left alone:"
      sed 's/^/  /' "$CHECK"
      show_lines
    fi
    rm -f "$CHECK" ;;
esac
exit 0
