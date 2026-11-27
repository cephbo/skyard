#!/usr/bin/env bash
# Restart the LLM and egress proxies with all their networks from the start (gVisor)
# Under gVisor, a network connected to a running container isn't seen inside it: the proxies
# didn't listen on the restricted network, so agents of allowlist projects and reviews got
# "connection refused". skyard setup starts them again, now with every network at docker run.
docker rm -f skyard-llm-proxy skyard-egress-proxy >/dev/null 2>&1 || true
"$SKYARD" setup >/dev/null
docker ps --filter label=skyard.proxy --format '{{.Names}}: {{.Status}}'
