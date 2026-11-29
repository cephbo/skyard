#!/usr/bin/env bash
# The cost ledger forgets removed projects: drop the lines of those already gone
# skyard rm removes a project's lines from now on; this removes the ones left by earlier
# removals (e.g. every e2e run's project).
"$SKYARD" costs --prune
