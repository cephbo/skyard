# Working on skyard

Read README.md first: it explains the components, data flows and network limits.

## Working agreements

- Discuss new features and design changes with the owner before implementing them.
  Bug fixes inside an agreed design are fine.
- Keep the CLI simple and conventional. Compose small commands through IDs and `skyard wait`;
  don't add options that chain commands (a `--then-run` was tried and rejected).
- Commit in small, sensible steps. Bump `VERSION` in `lib/skyard/core.py` with every CLI change,
  and add the change to `CHANGELOG.md`.
- Run `tests/run.sh` and `tests/check.sh` before committing. run.sh: scenario scripts with a
  fake docker (it re-runs itself with sudo and tests a root-owned copy); read their output in `tests/out/`, since a pass only means
  nothing crashed. check.sh: ruff, pyright (basic) and ShellCheck; keep it at zero findings,
  and add type hints where pyright can't infer a type (`die()` is `NoReturn`).
- Changes to containers, networking, the firewall, the proxies or deploys: ask the owner to run
  `sudo tests/e2e.sh` on the host, since the fake docker can't show those.
- Instructions for the owner: compose, never `docker run`; zsh; as root on the host.

## Invariants: don't break these

- **No root for agents.** Agent, build and app containers run unprivileged, with `--cap-drop=ALL`
  and `no-new-privileges`, and never get the Docker socket.
- **Never run git as root inside an agent workspace.** The agent controls its `.git/config`
  (`core.fsmonitor`, `core.pager`, …). Work on workspaces only through `sandbox_sh` (uid 1000,
  no network). Commits leave a workspace only as git bundles, which are checked before import.
- **Session locks:** a headless run (and rebase, drop, prune) holds the session lock exclusively;
  each process attached to a session container (pi, editor, shell) holds it shared. Taking and
  giving back these locks, and starting and stopping the container, happen under `session_gate`,
  so whoever leaves last stops the container without racing someone who arrives.
- **A session container left in tmux counts as in use:** `lock_session` refuses while it runs,
  even with nobody attached. `leave_session` keeps it while skyard's own tmux sessions exist: all
  named `skyard-*` (`TMUX_PREFIX`: skyard-pi, -edit, -shell). Ones the agent starts for servers
  (`dev` or any other name) don't count. A detached pi's run has status `detached` until the
  container stops;
  `skyard prune` (timer) stops it after `sessions.detached_timeout_minutes`, `skyard close` at once.
- **The dev server is the project's `sessions.dev_command`** (owner's `project.toml`, or adopted from
  deploy-setup's `DEV_COMMAND:` line unless the owner set another), started only with
  `--dev-server`, in the tmux session `dev`. skyard knows no stacks.
- **Dev servers stay private unless shared:** published on `127.0.0.1` only, plus the VPN address,
  where `sbin/firewall` drops everything into `br-skyard` except `SKYARD-SHARE` rules from
  `tailscale0`. A container always starts unshared.
- **Editor data is per workstation and project** (`/var/lib/skyard/editor/<ws>/<project>`,
  writable by the container user), never shared between projects: an agent could plant code in
  plugins that then runs in your editor, and it must stay inside that project's sandbox. Neovim
  and lazygit are pinned with checksums in `EDITOR_TOOLS`.
- **No Docker embedded DNS:** under gVisor, `127.0.0.11` is unreachable, and `--dns` doesn't
  change resolv.conf on a user-defined network. Every container gets `resolv_conf(cfg)`; app
  services get `--ip` and `--add-host` for their siblings (`service_addresses`).
- **Sessions are the unit:** branch `skyard/<id>` (old sessions: `agent/<id>`; always go through
  `branch_ref`/`agent_branches`, never hard-code a prefix), runs `<id>-<n>` (`next_run_id`), preview
  `preview-<id>`. Session prefixes are resolved by `normalize_refs` after parsing (`-s`, `session`,
  `target`) and `resolve_run_ref`/`resolve_run_args` for logs/status/wait/stop.
- **No aliases:** the owner has no scripts depending on the CLI; rename commands outright.
- **Deployments** (staging, prod, `preview-<id>`) are the running things; a deploy job is a run with
  `kind = deploy`. `deployment_ref` turns `<project> <target>` into one for logs/status.
- **Domains:** every deployment's address comes from `instance_domain`. A project's own `domain`
  (`[deploy] domain`, project.toml only) moves prod alone; staging and previews stay under
  `app_domain` on purpose (unreviewed code off prod's site). Services get `APP_URL` (after
  `--env-file`, so it wins); `SKYARD_ENV` names are never "missing" from the env.
- **pi's conversation files are agent-writable:** read them only through `read_jsonl`/`pi_messages`
  (no links, size caps, active branch along parentId) and print agent text through `clean_text`.
  Unknown entry types are skipped, never an error.
- **No secrets in agent containers:** the model key lives only in `skyard-llm-proxy`
  (`agent_access`, `ensure_proxies`). Never pass `env_file` to an agent container again; new
  providers need an entry in `LLM_UPSTREAMS`. Files skyard writes into the agent-writable pi
  folder go through `write_pi_models`-style replace-don't-follow writes.
- **Egress allowlist:** agents of such projects run on `skyard-restricted` (bridge `br-skyard-r`);
  `sbin/firewall` drops everything from it except `SKYARD-ALLOW`, which `allow_set` fills with
  the proxies' addresses. The egress proxy (`EGRESS_PROXY_PY`) is standard library only.
- **Review gate:** `review_gate` before merge and prod; a review is keyed by its commit range;
  anything but `pass` blocks; `--skip-review` needs an OTP (at a terminal) or comes from an
  approved request (`SKYARD_APPROVED`, set by `run_command`). Review workers inherit their lock
  from `start_review`, which is how `run_is_stale` sees them.
- **Previews follow commits** (`maybe_preview`): after every run with new commits (interactive
  too) and when a session container stops with new commits; skipped if the preview already runs
  that commit or its last deploy of it failed.
- **skyard's own status lines go through `say()`** (blank line before a group, coloured label,
  bold; plain without a terminal or with NO_COLOR), so they stand out after pi, Neovim or a shell.
- **Unfinished means not merged** (`session_merged`: `meta["merged"]` from merge, an ancestor of the
  base branch, or a branch removed after commits). Lists show unfinished by default; `prune`
  never removes a session with unmerged commits.
- **The bare repo is the source of truth**: hooks off (`core.hooksPath=/dev/null`), fsck on,
  no non-fast-forward pushes and no deletions.
- **The gate allows only listed flags per command** (`FLAGS` in `bin/skyard-gate`), and
  everything else is refused. argparse abbreviations stay off (`allow_abbrev`), or `--pur`
  would slip past the gate as `--purge`. Its mode is chosen only by `os.geteuid()`: SSH
  (non-root) reads `SSH_ORIGINAL_COMMAND` and runs the CLI through sudo; MCP (root, only via
  `skyard-mcp`'s sudo rule) takes argv, rejects NUL, values starting with `-` and requires
  `run` to use exactly `-p -`, sets `SKYARD_ACTOR=mcp` and execs the CLI directly.
- **The MCP server is unprivileged and only runs the gate.** `bin/skyard-mcp` runs as
  `skyard-mcp`, never root, listens only on `172.31.1.1:8765` on the internal `skyard-mcp`
  network, checks one bearer token from `mcp.env`, and never logs tokens, codes or prompts.
  The sudoers rule names only `/opt/skyard/bin/skyard-gate`. Tools are in
  `lib/skyard/mcp_tools.py` (not in `PARTS`); they validate strict schemas, build argv lists
  (never a shell), pass prompts on stdin, never kill commands and shape results without
  request bodies.
- **Three tiers of commands:**
  - free for agents (MCP): the commands in the gate's `FLAGS`, exposed through the tool table
    in `lib/skyard/mcp_tools.py`
  - with approval: `skyard request …`, checked by `validate_command`, which rebuilds the argv
    from parsed values. The gate passes `request` through unchanged, so validation there must
    stay strict.
  - host only: `rm`, `env set/unset`, `auth add/remove`, `staging-login`, `otp-*`, `setup`.
    These are too final, or would put a secret through the chat.
- **`init` via an agent only from `https://github.com/…` or `--empty`.** A local path would let
  it clone any repo on the host.
- **One active approval request at a time.** A code always belongs to the push the owner saw
  last; a new prod request replaces older ones of the same project. When an active request is
  rejected, expires or is superseded without a code, `not_before_step` in the OTP state makes
  codes from that 30-second step count as already used. MCP agents may only approve or reject
  their own requests and are refused before checking the code after 3 failures.
- **Secrets stay on the host.** The TOTP secret, ntfy token and MCP bearer token are read only
  by the CLI/service that needs them. Agents never see the TOTP/ntfy secrets, and no value or
  password ever goes through chat.
- **Previews run unreviewed code**: they live in the app pool (`10.234.0.0/16`, internet only)
  and get the staging values. `deploy.env_inherit` gives them prod values, which is why it warns.
- **Login exemptions** (web app manifests) apply only to files that exist in the static site,
  never to the SPA fallback or a backend route.

## Decisions worth knowing

- **Standard library only, one namespace.** `bin/skyard` is a small loader: it runs the parts
  in `lib/skyard/` (listed in `PARTS`, in order) in its own namespace, so they behave like one
  file and tests can patch anything on the module. Run as root, it refuses parts that aren't
  root's or are writable by others. It re-runs itself through `sudo` with its real path, which
  must match `/etc/sudoers.d/skyard`. Where things live:
  - `core` (config, helpers, Docker basics), `editor`, `conversation` (pi's files), `access`
    (agent mounts, LLM proxy, egress), `session_containers`, `sessions`, `github`, `runs`,
    `review`, `notify`;
  - `deploy`: the deployment engine. Starting, checking, routing and stopping deployments goes
    through it, so another backend (a second server, Podman, Kubernetes) replaces this part;
  - `cmd_*`: the commands; `ui`; `approvals`; `logins`; `cli` (completion, parser, `main`).
  - `mcp_tools.py` is loaded only by `bin/skyard-mcp`, not in `PARTS` (no server imports);
    `update.sh` lists it separately so it restarts `skyard-mcp` instead of the CLI.
  - A new part goes into `PARTS` (order matters only for code that runs at load time, such as
    default arguments and constants), and into `install.sh`'s copy (update.sh picks up
    `lib/skyard/*.py` by itself).
- **Names:**
  - `skyard` is the system, the CLI and the directories (`/etc`, `/srv`, `/var/lib`,
    `/var/log`, `/opt`).
  - Command names follow `<area>-<verb>` (`otp-setup`, `deploy-setup`).
  - The `hermes` user keeps its name (until the SSH link is removed): the audit log has to
    tell the owner's actions from Hermes'; the MCP identity is actor `mcp` and its service user
    is `skyard-mcp`.
- **Firewalls:**
  - Two layers: `sbin/firewall` (iptables, containers, `skyard-firewall.service`) and
    `nftables/host.nft` (the host's inbound policy, `host-firewall.service`). Both allow
    `172.31.1.1:8765` only from `br-skyard-mcp` and drop the rest of that bridge and all its
    forwarding.
  - The host unit is not `skyard-*` because it protects the machine, not skyard. It doesn't use
    `nftables.service`, because Arch's default config runs `flush ruleset`, which wipes Docker's
    rules.
- **Deploys:**
  - App containers are started with `docker run`, because the blue/green switch needs it.
  - Router files are rendered self-contained (they don't use the owner's Caddy snippets).
  - Prod reuses the staging release; it is rebuilt only for `build_env`.
  - Only `staging.env` exists, no `preview.env`.
  - Backends live under `/api`.
  - Node builds get pnpm and yarn through corepack.
- **`update.sh`:**
  - It installs changed files from its `FILES` table and runs the follow-ups.
  - It never touches templates (`host.nft`, `caddy/*`, `hermes/compose.yml`, `workstation/*`;
    the workstation has its own `workstation/install.sh`).
  - Host changes beyond that go into `migrations/`.
- **gVisor:**
  - The global `runtime` (default `runsc`) applies to agent, build and app containers alike;
    projects can fall back to `runc` in `project.toml`.
  - It comes from `packaging/gvisor` (package `gvisor-local`): the AUR packages lack the
    `gvisor-bin/` sidecars that `runsc` needs. `update.sh` treats the PKGBUILD as a template;
    `install.sh` builds it. `skyard doctor` checks the runtime and the sidecars.
- **Dropped:** `ControlMaster` lives only in the workstation wrapper, not globally.

## Releases

- Every CLI change bumps `VERSION` in `lib/skyard/core.py`: patch for fixes, minor for features
  or breaking changes. Commit subject `skyard X.Y.Z: what changed`.
- `CHANGELOG.md` gets an entry at the top, in the same words as the commit. Breaking changes go
  under **Breaking** with what to do; there are no aliases for old names.
- A breaking change that needs anything on existing hosts (a renamed setting, a replaced
  container) ships with a migration in `migrations/`, so `update.sh` is all the owner runs.
- Tag the release commit: `git tag -a vX.Y.Z -m "skyard X.Y.Z"` (the owner pushes tags).

## Checklists

- **Reviewer:** pi runs with `REVIEWER_PI_FLAGS` (no context files, no project `.pi/`, no
  extensions/skills, read-only tools) and reads the diff from `/review`, written by root with
  hooks, external diff and textconv off. Don't give it a shell or the repo's instructions back.
- **pi's folder** is reset by `reset_pi_dir` before every container start (sessions/ and
  `PI_SETTINGS_KEPT` only). A new pi setting is kept only if it can't load code or change trust.

- **New setting:** a default in `DEFAULTS` (the internal name the code reads), its place in
  `CONFIG_SCHEMA` (`section.key`), a commented line in `GLOBAL_TEMPLATE`, and `GLOBAL_ONLY` or
  `PROJECT_ONLY` if it belongs in one file. Settable with `skyard config`: also `CONFIG_KEYS`
  and its check in `config_value`. Renaming or moving a key is breaking: convert existing files
  (as `migrate_config_file` does) and say so in CHANGELOG.md.

- **New CLI flag:** add it to the gate's `FLAGS` if agents may use it, to the matching tool's
  schema/handler/argv builder in `lib/skyard/mcp_tools.py`, and to the README's short-option
  table if it has a short form. Completion picks it up by itself.
- **New approvable command:** extend `APPROVABLE` and `validate_command`, the gate if it is
  direct too, the `request_change`/`request_admin` tool in `lib/skyard/mcp_tools.py`, the
  skill (`mcp/SKILL.md`), the README and the tests.
- **New file installed on the host:** add an entry to `FILES` in `update.sh` and to
  `install.sh`.
- **Existing hosts need a one-time step** (enable a unit, rename a key, redeploy): add
  `migrations/NNNN-*.sh`. It must be safe to run twice; see `migrations/README.md`.
- **New Neovim or lazygit release:** version, URL and sha256 in `EDITOR_TOOLS`, checked against
  the project's published checksums. Hosts install it at the next session container start.
- **New gVisor release:** new `pkgver` and checksum in `packaging/gvisor/PKGBUILD` (its header
  says how). Hosts rebuild it themselves; `update.sh` points them to it.
- **Changed agent behaviour:** update `mcp/SKILL.md` (`update.sh` restarts Hermes and says
  Open WebUI needs a manual refresh); keep `hermes/SKILL.md` in sync while the legacy SSH link
  exists. Hermes picks skills by their description.
