#!/usr/bin/env bash
# The model proxy is now skyard-llm-proxy (setting llm_proxy): replace the old container
docker rm -f skyard-model-proxy >/dev/null 2>&1 || true
for f in /etc/skyard/skyard.toml /etc/skyard/projects/*/project.toml; do
  [[ -f $f ]] && sed -i -E 's/^([[:space:]]*#?[[:space:]]*)model_proxy([[:space:]]*=)/\1llm_proxy\2/' "$f"
done
"$SKYARD" setup >/dev/null   # starts skyard-llm-proxy
