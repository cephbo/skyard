#!/usr/bin/env bash
# Convert skyard.toml and every project.toml into sections ([agent], [review], ...)
# skyard setup converts the files (update.sh already ran it before the restarts); running it
# again here shows that everything is in the new layout and keeps the step in the record.
"$SKYARD" setup
for f in /etc/skyard/skyard.toml.0.29.bak /etc/skyard/projects/*/project.toml.0.29.bak; do
    [ -e "$f" ] && echo "backup of the old file: $f"
done
grep -q '^\[review\]' /etc/skyard/skyard.toml && \
    echo "check [review] model in /etc/skyard/skyard.toml: reviews need it, ideally another model family than [agent] model"
exit 0
