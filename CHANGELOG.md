# Changelog

What changed in each version of skyard. Update a host with `git pull && sudo ./update.sh`: it
installs the files and runs the one-time migrations each version needs. **Breaking** marks
what you may have to change yourself (scripts, habits); there are no aliases for old names.

## 0.47.1

- The commented reference config is now the file `skyard.toml.example` (installed as
  `/opt/skyard/skyard.toml.example`), and the installer copies it to `/etc/skyard/skyard.toml`
  on a new host instead of embedding it in the CLI.

## 0.47.0

- `skyard doctor` only runs `docker system df` (Docker's images, containers and volumes, and the
  unused-images warning) when `[doctor] disk_usage = true` is set in `skyard.toml`. It is off by
  default, since it is slow on HDDs; free space and skyard's directory sizes are always shown.

## 0.46.2

- `skyard-autodeploy.service` and `skyard-approvals.service` use `KillMode=process`, so the
  workers they start survive the oneshot exiting or the service restarting. Before, the
  autodeploy timer killed its staging deploy worker every 5 minutes, left the run as stale and
  started another one.

## 0.46.1

- `skyard doctor` no longer hangs on `docker system df` (or other docker checks): the disk
  report and doctor's command checks now time out and report a warning instead.

## 0.46.0

- An MCP interface (Streamable HTTP) at `skyard-mcp`, added alongside the SSH link: Hermes and
  Open WebUI reach skyard with a bearer token through `skyard-gate` (see `docs/mcp.md`).
  Migration 0012 sets up the user, sudo rule, network and host firewall lines; the new skill is
  installed at `/opt/skyard/mcp/SKILL.md`.
- `skyard projects --json` prints `{name, branch, model}` objects.
- `skyard request --json <command…>` prints the request ID and queue state.
- `skyard requests [<id>]` shows one request in any state (without its body); `--json` has
  `id`, `title`, `status`, `display`, `deploy`, `exit_code`, `result`, `expires`.
- `skyard request --json` and `skyard approve --json` also include the request's `title` and
  exact `display` command.
- The MCP tools cover the gate's commands and all approvable requests, with strict schemas,
  bounded results and no request bodies. `skyard-gate` now has a root mode using argv (for MCP)
  and keeps its SSH mode.
- `install.sh`/`update.sh` set up the `skyard-mcp` user (sudo only for `skyard-gate`), the
  internal `skyard-mcp` network (`172.31.1.0/24`), the firewall rules and the shared skill
  `mcp/SKILL.md`; `skyard doctor` checks the MCP service, network, firewall and token file mode
  once `mcp.env` exists (and notes when MCP isn't set up).
- `docs/mcp.md` covers token/service, network, firewall, Hermes and Open WebUI setup, timeouts,
  token rotation and troubleshooting.

## 0.45.0

- Approval codes can no longer be moved to another request: when an active request is rejected,
  expires or is superseded without a code, codes from that 30-second step count as already used
  (they don't count as failed attempts). Wait for the next code.
- An MCP agent can only approve or reject requests it made itself; requests from the workstation
  are approved or rejected in ntfy or on the host.
- An MCP agent's `approve` is refused without checking the code after 3 consecutive wrong codes
  (the global lock stays at 5), so a looping model can't lock the owner out.

## 0.44.0 (2026-12-26): install.conf

- `install.sh` reads its settings from `/etc/skyard/install.conf` instead of requiring them on
  the command line. Copy `install.conf.example` there and edit it; the installer stops with a
  clear error if the file is missing or incomplete. Environment variables still override the
  file for one run.

## 0.43.0 (2026-12-26): generic defaults

- **Breaking:** `workstation/skyard` and `workstation/install.sh` no longer assume a default SSH
  host; set `SKYARD_SSH` (e.g. `export SKYARD_SSH=myserver`). Example names, domains and host
  values in the docs, tests and templates are generic.
- `install.sh` accepts `SKYARD_VPN_IF` (default `tailscale0`) for the host firewall's VPN
  interface; `nftables/host.nft` ships placeholder `LAN`/`EDGE` values that `install.sh` fills in.
- `hermes/compose.yml` publishes the dashboard on `127.0.0.1` by default
  (`SKYARD_HERMES_DASHBOARD_BIND` overrides it).

## 0.42.0 (2026-11-30): disk space

- `skyard images pin` (and `--pull`) removes the image versions it replaced, right after
  switching. Before, every update left the old versions behind (the agent image is several GB
  each). One a container still runs is kept, and `skyard prune --images` takes it later.
- `skyard doctor` shows where the disk goes: free space (a warning under 15%), Docker's images,
  containers and volumes with what's unused (a warning above 2 GB of unused images), and the
  size of skyard's repos, workspaces, releases, download caches, backups and state.
- A preview's release folders go when the preview goes, and an older one as soon as a newer
  build replaces it, instead of after 30 days.
- BACKLOG: costs as OpenRouter charges them (pi's per-run numbers count cached input in full).

## 0.41.3 (2026-11-29)

- `skyard rm` also removes the project's lines from the cost ledger, so removed projects (the
  e2e runs' ones, for a start) no longer show up in `skyard costs`. `skyard costs --prune`
  removes the lines of projects that are already gone; migration 0011 runs it once. What the
  OpenRouter key says it used still counts everything.

## 0.41.2 (2026-11-29)

- The OpenRouter key's limit: with a limit that resets (daily, weekly, monthly), `skyard
  doctor` and `skyard costs` compared the key's usage of all time with it. Now they show what's
  used in the current period, as OpenRouter counts it (`limit - limit_remaining`), e.g. "$0.12 of
  $1.00 used today (resets daily, 00:00 UTC; $0.48 in total)".
- `install.sh`: gVisor's apt key fingerprint is pinned (`6F1DF85E…E32BD943`, "The gVisor
  Authors", 2021-07-13), so the Debian/Ubuntu install no longer stops at that step.

## 0.41.1 (2026-11-28)

- Postgres: apps couldn't reach their server since 0.41.0 (connections timed out). The server's
  network is internal, and there Docker has no rule that lets replies through its
  no-traffic-between-containers rule, so the server's answers were dropped. `SKYARD-PG` now lets
  both directions of the server's port through, and the firewall checks it before handling
  replies. `update.sh` restarts the firewall; the next deploy adds the second rule.

## 0.41.0 (2026-11-28): the independent review's findings (R-1 to R-7)

- **R-1 (high) Tests can't be weakened by the session they gate.** The tests are main's
  `[test]` command, never the session's: a session that changes or removes `[test]` needs
  `--skip-tests` (an authenticator code). They run on the merge result (main's tip merged with
  the session's), so a result also belongs to main's tip: when main moves, they run again.
- **R-2 (high) Previews can't reach staging through the database network.** A Postgres server's
  network is now isolated (`icc=false`): its apps reach the server's port 5432 (a rule in the
  new firewall chain `SKYARD-PG`) and nothing else, so staging and the previews sharing the test
  server can't reach each other's containers. Migration 0010 redeploys the apps of projects
  with a Postgres server, which rebuilds their networks. `tests/e2e.sh` checks it.
- **R-3 (medium) The merge takes exactly what was checked.** One commit is checked and merged; a
  commit that lands meanwhile, or main moving, stops the merge. In GitHub mode, the merge API
  gets that commit too.
- **R-4 (medium) Separate download caches.** Staging and prod builds use
  `/srv/skyard/cache/<p>/release`, previews and tests `.../sessions`, so unreviewed code can't
  plant a package for a release build. A preview's build is its own release (`...-preview`),
  never reused for staging or prod. Migration 0009 empties the old shared cache.
- **R-5 (low) gVisor's apt key is pinned.** `install.sh` checks its fingerprint before using it,
  and stops if it isn't the pinned one (Debian/Ubuntu only).
- **R-6 (low)** `install.sh` checks `SKYARD_EDGE_IP`, `SKYARD_HERMES_NET`,
  `SKYARD_AGENT_SUBNET`, `SKYARD_TLS_EMAIL` and the detected interface before writing them into
  firewall rules and `authorized_keys`.
- **R-7 (low)** `DATABASE_URL` and the Postgres superuser's password go to containers through
  `--env-file`, not the command line (which every user on the host can read).
- CI: `.github/workflows/tests.yml` runs the static checks and the scenario tests on GitHub
  for every release tag, and by hand.

## 0.40.0 (2026-11-28): backups you can restore, prod watched, fix and maintenance runs

- `skyard backups <p>` lists prod's backups; `skyard restore <p> <backup>` puts one back into
  prod (data volumes and database): it backs up first, stops prod, restores, starts it again,
  and needs an authenticator code (`skyard request restore` for Hermes). One deploy's files now
  share one name. `[backups] copy_command` copies the backups elsewhere after each one (e.g.
  rsync to a NAS); `skyard backups <p> --copy` by hand.
- The autodeploy timer watches prod: after two failed health checks in a row it notifies
  (`prod_down`), and again when prod is back (`prod_up`); `skyard deployments` shows
  `unhealthy`. `[deploy] watch = false` per project turns it off.
- `skyard fix <p> <session>`: a run with the failed tests' output or the review's findings as
  its task. `[agent] auto_fix = N` starts up to N of them by themselves; never a merge.
- `[maintenance] every_days = N`: a headless maintenance run in a new session every N days
  (default task: update the dependencies); `skyard maintain <p>` starts one now. No new one
  while the last one has unmerged commits.
- Hermes may run `fix`, `maintain`, `backups`, and request `restore`.
- A headless run's starter no longer keeps the session lock after handing it to the worker
  (mattered once the timer and the review/test workers start runs).
- `tests/run.sh` works on a real machine: it re-runs itself with sudo and tests a root-owned copy
  of the repo (skyard refuses to load code that doesn't belong to root), and fakes `iptables`,
  `ip6tables`, `nft` and `systemctl` too, so the tests can't change the host's firewall. It
  only passed before where the checkout belonged to root and those commands didn't exist.
- Docs: installing a host moved from the README to `docs/install.md`, with separate steps for
  Arch and Debian/Ubuntu, a table of `install.sh`'s options, the router and TLS, and a checklist
  for trying it on a fresh VM. The README keeps a short version and "Deploying apps".

## 0.39.2 (2026-11-28)

- Tests before merge: a test run that was still running counted as dead (its worker holds the
  run's lock file, like a review's, but the check looked at the session's lock), so `skyard
  wait` and the merge called running tests failed. They only worked when they had finished
  before anyone looked.
- `tests/e2e.sh` shows the output when the planted change's tests fail.

## 0.39.1 (2026-11-27)

- Postgres: a new server counts as ready only once it answers over TCP. On its first start the
  image runs a temporary server on the socket alone and shuts it down again, and the first
  database was created right into that shutdown ("the database system is shutting down").
- `tests/e2e.sh`: when the code is accepted but the approved command fails (e.g. the prod
  deploy), the run stops there and says so, instead of asking for more codes (which then failed
  with "request ... is approved").

## 0.39.0 (2026-11-27): other hosts, other people

- `install.sh` also sets up Debian 13 and Ubuntu 24.04 hosts (apt, gVisor from its apt
  repository), next to Arch. It checks for Docker 25 or newer.
- `install.sh` can set up the router: `SKYARD_ROUTER=caddy` (Caddy in Docker, in skyard's default
  `router_dir`), with `SKYARD_TLS_EMAIL` getting its own Let's Encrypt certificates on demand
  (ports 80/443), or behind an edge proxy (`SKYARD_EDGE_IP`). `SKYARD_APP_DOMAIN` sets
  `app_domain`. A fresh `host.nft` gets the network interface, and keeps SSH open when there's
  no Tailscale.
- `caddy/Caddyfile` and `caddy/compose.yml` are generic now (service `router`, the edge's
  address from `.env`, optional `tls/` files). **Your router keeps working as it is**: update.sh
  will point at the changed examples; there's nothing you need to merge.
- Hermes, ntfy and Tailscale are optional: the `hermes` user is only created with
  `SKYARD_HERMES=1` (or when it exists), and `skyard doctor` warns instead of failing without
  ntfy. Its gVisor check accepts a `runsc` that starts without separate sidecar files.
- `host-firewall.service` calls `nft` without a path (`/usr/sbin` on Debian).
- README: Getting started for people new to skyard.

## 0.38.0 (2026-11-27): Postgres for apps that need it

- `[postgres]` in `deploy.toml` gives each deployment a database and `DATABASE_URL`: prod on
  its own server, staging and previews on a shared test server (a database and login each).
  The servers (`[apps] postgres_image`, default `postgres:17-alpine`) run in gVisor on an
  internal network without internet, which the app's containers join (`postgres:5432`).
- A preview's database starts as a copy of staging's; staging's is filled once by the app's
  `seed` command (made-up data), never from prod. Before every prod deploy, `pg_dump` writes a
  backup next to the volume backups (the newest `backup_keep`).
- `skyard db <project>` lists servers and databases; `skyard db <p> seed [--reset]`,
  `skyard db <p> psql [<instance>]`. Purging a deployment drops its database, `skyard rm`
  removes the servers.
- The deploy rules tell agents about `[postgres]`, `DATABASE_URL` and seed data.
- Pin the new image: `sudo skyard images pin --pull` (`skyard doctor` warns until then).
- `tests/e2e.sh`: the seed app needs its database to start, and staging gets seeded.

## 0.37.0 (2026-11-27): tests before merge

- A `[test]` section in `deploy.toml` (`runtime`, `command`, optional `dir`) makes `skyard
  merge` wait for the app's own tests: they run on the session branch's tip in a container like
  a build's (the runtime's build image, internet, the project's cache, no secrets), start by
  themselves after runs with commits, and must pass for exactly that tip. `--skip-tests`
  overrides with an authenticator code (`skyard request merge ... --skip-tests` for Hermes).
  Without `[test]`, merges go ahead with a note.
- `skyard test <project> <session> [-w]` runs a session's tests now (again).
- Sessions show `✗ tests` / `… testing`; `skyard runs -k test`; failing tests are notified
  (event `test_finished`). The deploy rules tell agents to add `[test]` when the project has
  tests, so `skyard deploy-setup --refresh` adds one.
- `tests/e2e.sh`: the seed app has a `[test]`, and the merge goes through both gates.

## 0.36.0 (2026-11-27): what a run was, what it cost, what happened to a session

- `skyard runs` has a KIND column: headless, interactive, review, deploy, redeploy or
  rollback, and `-k <kind>` lists only that kind (`--json` has a `kind` field). Deploy records
  now say which of the three they were. In `skyard ui` the runs list shows the kind and cost.
- `skyard ui`: a session's details show what its finished runs cost; a project's details the
  last 30 days (runs, and reviews apart).
- Sessions that go (`skyard drop`, or pruned after a merge) leave a line in
  `/var/lib/skyard/<p>/history.jsonl` with title, outcome, commits, cost, runs and pull
  request. `skyard sessions -a` lists them at the end, `skyard ui` with `a`, read-only.
- BACKLOG: another coding agent besides pi.

## 0.35.1 (2026-11-27)

- `skyard sync <project>` (no session): fetches main from GitHub and checks every session's
  pull request now, as the timer does every few minutes.
- `tests/e2e.sh`: a wrong or already used authenticator code asks again instead of ending the
  run (codes change every 30 seconds). It stops after 3, before skyard's lock at 5 failed
  attempts, and waits for the approval on the phone instead.

## 0.35.0 (2026-11-27): what needs merging, and a branch graph

- Pull requests merged on GitHub itself are noticed, also squash and rebase merges (their
  commits never appear in main, so such sessions stayed "unmerged" with all their commits
  forever). The timer (and `skyard sync`) asks GitHub about each open session's pull request and
  marks it merged at the PR's head commit; commits after that stay unmerged work.
- Sessions say what their branch needs: `+3 commits`, with review on also `✓ ready`,
  `✗ blocked` or `… reviewing`; `no commits`; `merged · open` for a merged session whose
  container is still running, listed last. In `skyard ui` coloured (bold, green, red, yellow,
  dimmed), in `skyard sessions` as the MERGE column (instead of STARTED and AHEAD).
- `skyard ui`: a Graph tab for projects: main and the session branches as `git log --graph`
  draws them (the last 200 commits), lines coloured per column, branch names with their
  session's title.

## 0.34.1 (2026-11-27)

- `skyard images pin --pull` shows what it's doing: "[2/9] <image>" before each pull, Docker's
  own progress bars at a terminal (one line per image with its time otherwise), and that
  ctrl+c is safe until the end. Each image is pulled once (a runtime's build and run image are
  often the same), the agent image first. Before, it pulled quietly and showed nothing for
  minutes while the multi-GB agent image downloaded.

## 0.34.0 (2026-11-27): newer images, without updating by themselves

- `skyard images check [--json]`: asks each registry (Docker Hub, ghcr.io, …; a HEAD request
  with an anonymous token, nothing pulled) which digest each tag points to now, and lists the
  images that have a newer one.
- The timer runs the check every `[images] check_days` (default 7, `0`: never) and tells Hermes
  once per new set of updates (event `images_update`, on the runs route). `skyard doctor` shows
  the last result.
- `skyard images pin --pull` shows the pi version change of the agent image.
- Nothing is applied by itself: updating stays `sudo skyard images pin --pull`, then
  `sudo tests/e2e.sh`.

## 0.33.2 (2026-11-27)

- Reviews work with the pi in your image: 0.31.0 passed flags from a newer pi (`--no-mcp`), and
  an older pi stops at an unknown option. skyard now asks the image's pi once (`pi --help`,
  kept per image) and passes only the flags it knows. What pi would load as instructions or
  config from the repo (`AGENTS.md`, `CLAUDE.md`, `.pi/`) is removed from the reviewer's
  checkout, so that holds with any pi version (the diff still shows changes to them). Read-only
  tools stay required: a pi without `--tools` gets no review, and the gate blocks.

## 0.33.1 (2026-11-27)

- Migration 0008 makes the two `host.nft` changes of 0.32.0 in your
  `/etc/nftables.d/host.nft`: only if the old lines are there, checked with `nft -c` before
  it's replaced, the old file kept as `host.nft.0.32.bak`, then host-firewall reloaded. A file
  that doesn't look like the template is left alone, and the two lines are printed.
- `skyard doctor`: a `host.nft` without them is a warning while `sbin/firewall` blocks IPv6
  (it's the second layer), and a failure only if neither does. When Hermes' webhook doesn't
  answer, doctor shows the Hermes container's state and its last log lines.

## 0.33.0 (2026-11-27): what the models cost (Phase 3)

- When a run ends (headless, interactive, review), skyard adds up the model calls pi recorded
  in its time window: tokens and the cost OpenRouter reported (rewound branches included).
  `skyard status` shows it (live while running), `skyard runs` has a COST column, run
  notifications a `cost` field.
- Finished runs go into `/var/lib/skyard/costs.jsonl`, kept after run records are pruned.
  `skyard costs [<project>] [--days N] [--json]`: per project, agents and reviews apart, plus
  what the OpenRouter key has used. Hermes may run it.
- Costs start with this version; runs before it have none.

## 0.32.0 (2026-11-27): fixes from the independent review

All seven findings (R-1 to R-7) were confirmed in the code and are fixed, each with a
regression test (`tests/test_v26.py`, end).

- **R-1 (high): the health check followed redirects.** An app could answer its health path
  with a redirect, and the CLI (root, on the host, outside the app's network) followed it to
  the LAN, the host's own services or metadata addresses. It now sends one GET to
  `127.0.0.1:<port>` and never follows a redirect (a 3xx still counts as an answer).
- **R-2 (high): IPv6 and `host.nft`.** `host.nft` didn't drop `br-skyard-r`, and its blanket
  `br-*` accept let any container reach the host over IPv6. Docker already turns IPv6 off in
  IPv4-only networks, but skyard no longer relies on it: `sbin/firewall` drops IPv6 from and
  to skyard's bridges (ip6tables), and the `host.nft` template drops `br-skyard-r` and all IPv6
  from containers. **Your `/etc/nftables.d/host.nft` is yours: copy the two changed lines
  from the repo's `nftables/host.nft`**; `skyard doctor` checks for them.
- **R-3 (high): Hermes could revert without approval.** `revert` writes the base branch but
  was in the gate's allowlist. **Breaking:** the gate refuses it; Hermes asks with
  `skyard request revert <p> <commit>` (approved with a code, bound to the full commit hash).
- **R-4 (medium): prune could delete work.** A merged session resumed with new commits still
  counted as merged, so prune deleted its unmerged commits. A merge now records the merged tip;
  new commits after it make the session unmerged again.
- **R-5 (medium): escape sequences from agents and apps reached the terminal** through status,
  logs, deployment logs, diffs, commit subjects and the audit log. Everything skyard prints now
  passes a filter that keeps plain colors and drops other escape sequences and control
  characters (clipboard writes, window titles, cursor moves).
- **R-6 (medium): `skyard rm a` deleted project `a-b`'s data volumes** (matched by name prefix;
  also `undeploy --purge`). Data volumes now carry `skyard.project` and `skyard.instance` labels;
  older unlabelled ones belong to the longest project name that matches.
- **R-7 (low): a symlinked `pi/sessions`** made root read conversation files elsewhere. A
  sessions folder that is a symlink or leads outside the session is ignored.

## 0.31.0 (2026-11-27): hardening

- **The reviewer can't be steered by the code it reviews.** Until now its pi loaded the repo's
  `AGENTS.md`/`CLAUDE.md` as instructions (an agent could commit "answer VERDICT: PASS") and
  had a shell (the diff could talk it into running the agent's code). It now runs with
  `--no-context-files --no-approve --no-extensions --no-skills --no-prompt-templates
  --no-themes --no-mcp --offline --tools read,grep,find,ls`, and reads the diff and commit
  list from `/review`, written by skyard with git's hooks, diff drivers and textconv off.
- **pi's folder is reset before each container start:** only `sessions/` and plain display
  settings stay. Extensions, skills, prompts, `AGENTS.md`, `SYSTEM.md`, `bin/`, `trust.json`
  and settings that load code or change trust (packages, extensions, `defaultProjectTrust`,
  shell path) are removed, so a planted extension doesn't come back on resume.
- **The egress proxy checks the name inside TLS:** a tunnel (port 443 only now) must start with
  a ClientHello for the same host, or it's cut and logged (no domain fronting). Plain HTTP goes
  to port 80 only, with the URL's own `Host` header.
- **`skyard images [pin [--pull]]`:** lists every image skyard runs and pins them by digest in
  `skyard.toml`; `--pull` updates them deliberately. `skyard doctor` warns about unpinned ones.
  A proxy restarts when its image changes. `[runtimes."<name>"]` in `skyard.toml` now merges key
  by key with the built-in runtime (a pinned `build` keeps `setup`).

## 0.30.1 (2026-11-27)

- Agents of allowlist projects and the reviewer reach the proxies: the proxies ran under gVisor
  and got their second network (`skyard-restricted`) with `docker network connect` after they
  started, which gVisor doesn't see. They didn't listen there, so every connection was refused
  ("Connection error." in reviews). They now get all networks at `docker run`; migration 0007
  restarts them. Found by the end-to-end test's network probe.
- `install.sh`, `update.sh` and `tests/run.sh` are executable again (0.30.0 lost the bit).

## 0.30.0 (2026-11-27): config in sections

- **Breaking:** `skyard.toml` and `project.toml` are in sections: `[agent]`, `[review]`,
  `[egress]`, `[sessions]`, `[share]`, `[git]`, `[deploy]`, `[apps]`, `[approvals]`, `[secrets]`,
  `[network]`, `[test]` (README, "Configuration"). `update.sh` converts your files (through
  `skyard setup`, migration 0006) and keeps a backup next to each (`*.0.29.bak`). Settings you
  never changed come from the new commented template.
- **Breaking:** `skyard config <p> set|unset` takes `section.key`: `review.enabled`,
  `review.model`, `agent.model`, `egress.mode`, `egress.allow` (a list now), `deploy.domain`,
  `sessions.dev_command`, … An old name says what it's called now. Hermes' skill knows.
- **Breaking:** the reviewer needs its own model, `[review] model`: with reviews on and no model,
  the gate refuses instead of quietly using the agent's model. The template sets
  `z-ai/glm-5.3-flash` (another model family than the agent's DeepSeek). `skyard doctor` shows
  both models and warns when they are the same.
- Unknown sections and keys, values of the wrong type, and global-only keys in a project
  (`[secrets]`, `[network]`, `[approvals]`, `[share]`, `[test]`, `app_domain`, …) are errors with
  a "did you mean" instead of being ignored. A project can no longer point at other secret files.
- `skyard config <p>` lists the settings in sections (`--json` too); `set` keeps comments.
- `[test]` in `skyard.toml`: what `tests/e2e.sh` runs by default (`prod`, `block_test`). The test
  uses your `[agent]` and `[review]` models (`--model`, `--review-model` override them), and a new
  step plants an obviously bad change (an API key, SQL built from input) that the reviewer must
  block. It also checked headless runs for status "ok" instead of "done".
- `update.sh` restarts the firewall, then runs `skyard setup`, then the other units, so they read
  converted files.

## 0.29.2 (2026-11-27)

- The proxies' firewall exceptions (SKYARD-ALLOW) are no longer flushed and refilled every time
  an agent starts: skyard compared them in a different order than `iptables -S` prints them.
  Running agents could lose the proxies for a moment.
- `tests/e2e.sh` probes the restricted network right after init, before anything costs money:
  under gVisor, and on failure under runc too and with diagnostics (Docker's firewall backend,
  br_netfilter, the network, the chains). It also checks pi's own way to the model: Node in the
  agent image, with the agents' proxy settings.

## 0.29.1 (2026-11-27)

- Reviews work: the reviewer's container passed `pi` to pi as an extra argument (the image's
  entrypoint is already pi), so every review ended with "the reviewer gave no answer". Found
  by the end-to-end test.
- A review without an answer now says why: its exit code and the end of what pi printed to
  stderr.
- Review notifications carry the fields of a run notification (`status`, `task`, `ahead`,
  `branch`), so the runs route's template no longer shows `{status}` and the like. Other events
  that fall back to the runs route (approval results) get them too, empty.
- `tests/e2e.sh` shows skyard's output when a step that needs a review or an approval fails,
  and stops after a failed review instead of starting new ones.

## 0.29.0 (2026-11-26)

- `tests/check.sh`: static checks with ruff, pyright (basic) and ShellCheck, at zero findings.
  `die()` is typed `NoReturn`, and a few hints help pyright. `gh_publish` now always returns
  a pair (callers already checked for a repo first).
- `tests/e2e.sh`: the end-to-end test for the host (real Docker, gVisor, proxies, firewall):
  init, staging, prod, a headless run, preview, merge through the review gate, rollbacks, and
  a network probe of the restricted network. See README, "Tests".
- `CHANGELOG.md` (this file) and a release process in AGENTS.md: version tags, breaking
  changes only with a migration.

## 0.28.0 (2026-11-26)

- `bin/skyard` is a small loader; the code lives in `lib/skyard/*.py`, 20 parts loaded in order
  into one namespace. Behaviour is unchanged. `deploy.py` holds the deployment engine.
- Run as root, the loader refuses parts (and their folders) that aren't root's or are writable
  by others.
- The `VERSION` constant said 0.26.2 in 0.27; fixed.

## 0.27 (2026-11-26)

- **Breaking:** the model proxy is now `skyard-llm-proxy`, its setting `llm_proxy` (was
  `model_proxy`). Migration 0005 replaces the container and renames the setting.
- `skyard prune` (without a project) removes stopped containers skyard started, and offers to
  remove unused images (untagged leftovers, older versions of skyard's own images); `--images`
  removes them without asking. The timer never removes images.

## 0.26.2 (2026-11-26)

- A run whose session was dropped no longer stays "running" forever: it counts as stale, and
  `drop` removes the session's run records.

## 0.26.1 (2026-11-26)

- `rename` and `rm` handle everything named after the project (releases, build cache, prod data
  backups, editor data, waiting requests, the egress token).
- `prune` keeps going when git fails for one session.
- An unsupported provider no longer hands agents the API key silently.

## 0.26 (2026-11-26): guards against a misled agent

- The model API key no longer enters agent containers: a proxy adds it to each request, and
  only model endpoints pass.
- Egress allowlist, per project (`egress = "allowlist"`, `egress_allow`): agents reach only the
  model proxy and an egress proxy for package registries, GitHub and the listed domains.
- AI review, per project (`review = true`): a separate reviewer must pass a change before merge
  and prod; `--skip-review` needs an authenticator code.
- **Breaking:** Hermes merges only through `skyard request merge`.

## 0.25.1 (2026-11-26)

- UI views no longer hang at "loading…"; conversations are read incrementally.
- No stray keys after Neovim or pi (a terminal's answer started interactive pi).
- `--version` completes.

## 0.25 (2026-11-26)

- `skyard logs <run>` shows pi's conversation in that run (`-a`, `--full`, `--thinking`,
  `--raw`), also for interactive runs.
- Interactive runs are named by your first message.

## 0.24 (2026-11-26)

- `skyard run <p> -p` without text opens Neovim for the prompt; `:wq` starts the headless run.
  `-p -` reads the prompt from stdin.

## 0.23 (2026-11-26)

- `skyard config <p> set domain example.com` puts the project's prod on its own domain.
- Every deployment gets `APP_URL`, its public address.

## 0.22 (2026-11-26)

- Interactive pi runs in tmux in the session container; `ctrl+s d` detaches, `skyard run <p> -s
  <id>` attaches again. The detach timeout defaults to 24 hours.
- Only skyard's own tmux sessions (`skyard-*`) keep a session container running; previews
  deploy after every commit.

## 0.21 (2026-11-22)

- **Breaking:** `skyard apps` is `skyard deployments`, `app-logs` is `logs <p> <deployment>`,
  `tidy` is gone.
- UI: a new keymap with menus, arrows only, a Keybindings dialog.

## 0.20 (2026-11-22)

- Sessions are the unit: branches `skyard/<session>`, runs `<session>-<n>`, unique ID prefixes
  everywhere. `sessions` and `runs` list unfinished work (`-a`: all).
- `skyard prune` removes finished work; `skyard ui`, a terminal UI.

## Before 0.20

See `git log`.
