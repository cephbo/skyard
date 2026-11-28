#!/usr/bin/env bash
# Build caches split in two: staging and prod no longer share one with previews and tests
# builds, .../sessions for previews and tests. The old cache, shared by all of them, may hold
# whatever a preview's or a test's code put there, so it goes; the next builds fill the new ones.

root=/srv/skyard/cache
[ -d "$root" ] || { echo "no $root: nothing to do"; exit 0; }
for d in "$root"/*/; do
  [ -d "$d" ] || continue
  find "$d" -mindepth 1 -maxdepth 1 ! -name release ! -name sessions -exec rm -rf {} +
  chown root:root "$d" && chmod 755 "$d"
  echo "emptied the old shared cache in $d"
done
