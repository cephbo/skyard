#!/usr/bin/env bash
# Postgres networks isolated (no app-to-app traffic): rebuild them by redeploying those apps
# A Postgres network from 0.38-0.40 let the deployments sharing a server reach each other's
# containers. A deploy now rebuilds such a network with icc=false (and a firewall rule to the
# server), so every deployment of a project with a Postgres server is deployed again.
projects=$(docker ps -a --filter label=skyard.postgres --format '{{.Label "skyard.project"}}' | sort -u)
[ -n "$projects" ] || { echo "no Postgres servers: nothing to do"; exit 0; }
for p in $projects; do
  echo "redeploying $p (its Postgres network is rebuilt isolated)"
  "$SKYARD" redeploy "$p" --all --yes || echo "  failed: run it again by hand: sudo skyard redeploy $p --all"
done
