# skyard

Sandboxed coding agents in the cloud, and deploys of what they build.

skyard runs on one Linux host with Docker. Each project has a bare git repo as its source of
truth. Each session of a coding agent runs in its own locked-down container, on its own branch.
You work with it over SSH from your workstation, or through Hermes (Telegram) and Open WebUI
over the MCP server when you are on the road. Whatever the agents build can be deployed behind
a Caddy router: a preview per session, staging for `main`, and prod after an approval code from
your authenticator app.

- **Agents never get root on the host.** Containers run as uid 1000 with `--cap-drop=ALL` and
  `no-new-privileges`, under gVisor, so even a Linux kernel bug doesn't lead out of them. They
  can reach the internet, but not the host or your private networks.
  Branches leave a workspace only as git bundles, which are checked before they are imported.
- **Agents are limited to an allowlist.** MCP clients (Hermes and Open WebUI) use a bearer token
  to reach `skyard-mcp`, which runs unprivileged and may only run `skyard-gate` as root. The
  gate allows a fixed set of commands. Agents cannot set secrets: prod deploys and a few host
  commands (like setting up a new project) only run after a code from your authenticator.
- **Everything is logged.** Every action goes to `/var/log/skyard/audit.jsonl` (append-only).

What a change goes through: an agent writes it on a session branch → the app's tests and an AI
review (a second model) must pass → you merge → staging deploys by itself → prod after your
authenticator code, with a backup of its data first.

## Getting started

**You need:**

- a Linux host (a VM is fine) with **Arch Linux, Debian 13 or Ubuntu 24.04**, 4 GB RAM or
  more, and root;
- an **OpenRouter API key** (the agents' and the reviewer's models); set a spending limit on the
  key itself, skyard has none;
- for deploys, a **domain** with a wildcard DNS record `*.<app_domain>` pointing at the host
  (or at an edge proxy in front of it).

Optional, each on its own: **ntfy** (approval requests on your phone, answered with a code),
**Hermes** (an agent in Telegram that drives skyard for you), **Open WebUI** (a web chat with
the same MCP tools), **Tailscale** (share a dev server with someone), **GitHub** (mirror
projects, pull requests). Without them you work at the host.

**Install** (details, and Debian/Ubuntu notes, in [docs/install.md](docs/install.md)):

```zsh
git clone <this repo> ~/skyard && cd ~/skyard
sudo install -d /etc/skyard
sudo cp install.conf.example /etc/skyard/install.conf
sudoedit /etc/skyard/install.conf            # fill in the values you need; each has a comment
sudo ./install.sh
```

`install.sh` reads `/etc/skyard/install.conf` and refuses to run if it is missing or incomplete.
For a host without deploys, leave `SKYARD_APP_DOMAIN`, `SKYARD_ROUTER` and `SKYARD_TLS_EMAIL`
empty; leave `SKYARD_TLS_EMAIL` empty when an edge proxy in front does TLS. Environment variables
override the file for a single run (e.g. `sudo SKYARD_ROUTER=caddy ./install.sh`).

This sets up Docker, gVisor, the firewall, skyard itself, and a Caddy router that gets its own
certificates (ports 80 and 443 must reach the host).

**Then:**

```zsh
sudoedit /etc/skyard/secrets/openrouter.env     # OPENROUTER_API_KEY=sk-or-...
sudoedit /etc/skyard/skyard.toml                # [agent] model, [review] model: two different ones
skyard doctor                                   # what's still missing
skyard init myapp --empty                       # or: --from <path or git URL>
skyard run myapp -p "A small Flask app that shows a todo list"   # headless; or: skyard run myapp
skyard sessions myapp                           # what it did; skyard ui for the terminal UI
skyard staging-login && skyard otp-setup        # once, before the first deploy
skyard deploy-setup myapp                       # an agent writes deploy.toml; its preview deploys
skyard merge myapp <session>                    # staging follows; prod: skyard deploy myapp prod
```

## How it works

### Components

- **The `skyard` CLI** is the only part with power. It runs as root (it re-runs itself through
  `sudo`), keeps all state, and is the only thing that talks to Docker, the git repos, GitHub,
  the router, ntfy and Hermes' webhook. Everything else is either a client of the CLI or a
  container the CLI starts.
- **Clients.** You, over SSH through the VPN; the workstation wrapper just runs `skyard` on the
  host. Hermes (Telegram) and Open WebUI (web chat) share one bearer token and reach the
  standard Model Context Protocol server `skyard-mcp` over the internal `skyard-mcp` Docker
  network. It runs unprivileged as `skyard-mcp` and can only run `skyard-gate`, which passes an
  allowlisted subset of commands to the CLI (see [docs/mcp.md](docs/mcp.md)).
- **Projects.** Each project has a bare repo in `/srv/skyard/git`, the source of truth. In
  GitHub mode, it mirrors a GitHub repo, and the CLI pushes branches and opens and merges pull
  requests with a token only the CLI can read.
- **Agent containers**, one per session. Each session has its own clone (a workspace) on its own
  branch `skyard/<session>`. The agent runs as an unprivileged user in a container on
  `skyard-net`: internet access (package registries, docs), but no access to the host, the LAN,
  other containers, GitHub credentials or the model API key. Projects with
  `egress.mode = "allowlist"` run their agents on `skyard-restricted` instead, where the only
  reachable things are the two proxies below. An interactive session has one
  session container, which pi and anything else you open in it share, including the dev server
  (see [Interactive sessions](#interactive-sessions-and-the-dev-server)). A headless run gets a
  container of its own.
- **Two proxies** sit on both agent networks. `skyard-llm-proxy` (Caddy) holds the model API
  key and adds it to each request, so agents only ever get a dummy key, and it lets only model
  endpoints through. `skyard-egress-proxy` (a small Python CONNECT proxy) is the only way out of
  `skyard-restricted`: each project has its own token and its own list of domains (see
  [Guards against a misled agent](#guards-against-a-misled-agent)).
- **Reviewer containers** (`review.enabled`): pi with `[review] model`, on a clean read-only
  checkout, judging a change before it's merged or deployed to prod.
- **Builds and releases.** A deploy builds the project in a throwaway build container (also on
  `skyard-net`), following the `deploy.toml` the agent wrote. The result is an immutable release
  in `/srv/skyard/releases`.
- **App containers** run a release: read-only, unprivileged, each environment in its own network
  from the app pool (`10.234.0.0/16`), published only on `127.0.0.1`. Static parts are served
  straight from the release folder. Apps with a database also join their Postgres server's
  network, where they can reach the server's port and nothing else (staging and previews share
  a server, but not each other). Releases of staging and prod are built with their own download
  cache; previews and tests use another one, so unreviewed code can't plant a package there.
- **gVisor.** Agent, build and app containers run under gVisor (`[agent] runtime = "runsc"`), which gives
  each container its own kernel in user space instead of the host's. Escaping a container then
  takes a bug in gVisor and one in the host kernel. Other containers on the host (Hermes, the
  router, your own services) keep Docker's default runtime.
- **The router** is a Caddy container on the host (port 8080). The CLI writes one file per
  deployed app into its config and reloads it. The edge proxy in front of it (another machine)
  terminates TLS and forwards your app domains to the router.
- **Notifications.** The CLI sends signed webhooks to Hermes when a run or deploy ends, and
  Hermes relays them to Telegram. Approval requests go out as a push through ntfy, with a token
  Hermes never sees.
- **Approvals.** Prod deploys and a few host commands need a code from your authenticator. The
  requests wait in a queue, and only the oldest one is active and gets a push. You approve it by
  replying with the code in the ntfy topic, or through Hermes or the host
  (`skyard approve`). `skyard-approvals.service` reads the replies.
- **Background jobs.** `skyard-autodeploy.timer` deploys staging when `main` changed and cleans
  up what is finished (`skyard prune`: session containers left alone too long, merged sessions,
  old run records and releases).
  `skyard-firewall.service` keeps the container firewall rules in place, and
  `host-firewall.service` keeps the host's own inbound policy.

### Architecture

Solid arrows are commands and traffic; dotted ones are notifications.

```mermaid
flowchart TB
    workstation["You: workstation<br/>skyard wrapper"]
    phone["You: phone<br/>Telegram, ntfy, authenticator"]
    users["App users<br/>browser"]
    edge["Edge proxy<br/>separate machine, TLS"]
    openrouter["Model API<br/>OpenRouter"]
    github["GitHub<br/>repos, pull requests"]
    internet["Internet"]
    registries["Allowed domains<br/>npm, PyPI, Go, GitHub, egress.allow"]

    subgraph host["skyard host"]
        hermes["Hermes<br/>container"]
        gate["skyard-gate<br/>allowlist"]
        cli["skyard CLI<br/>root, all state"]
        ntfy["ntfy"]
        store[("repos, workspaces,<br/>releases, state, audit log")]
        router["Router<br/>Caddy :8080"]
        subgraph agentnet["skyard-net: internet, no host/LAN"]
            agent["Agent containers<br/>egress.mode = open"]
            build["Build containers"]
        end
        subgraph restricted["skyard-restricted: only the proxies"]
            ragent["Agent containers<br/>egress.mode = allowlist"]
        end
        reviewer["Reviewer containers<br/>read-only checkout,<br/>on the project's agent network"]
        subgraph proxies["Proxies, on both agent networks"]
            llmproxy["skyard-llm-proxy<br/>Caddy, holds the API key"]
            egressproxy["skyard-egress-proxy<br/>CONNECT proxy, per-project lists"]
        end
        subgraph apppool["App networks 10.234.0.0/16"]
            apps["App containers<br/>preview, staging, prod"]
        end
    end

    workstation -->|"SSH via VPN"| cli
    phone <-->|"Telegram"| hermes
    hermes -->|"MCP, bearer token,<br/>internal network"| mcp
    openwebui -->|"MCP, bearer token,<br/>internal network"| mcp
    mcp -->|"sudo, only skyard-gate"| gate
    gate -->|"allowed commands"| cli
    cli -.->|"webhooks: results"| hermes
    cli -.->|"approval request"| ntfy
    phone <-.->|"push, your reply"| ntfy
    ntfy -.->|"replies with codes"| cli
    cli --- store

    cli -->|"run sessions,<br/>collect bundles"| agent
    cli -->|"run sessions,<br/>collect bundles"| ragent
    cli -->|"review before<br/>merge and prod"| reviewer
    cli -->|"build releases"| build
    cli -->|"start, health check, switch"| apps
    cli -->|"site files, reload"| router
    cli -->|"push branches, PRs, merge"| github

    agent -->|"prompts, dummy key"| llmproxy
    ragent -->|"prompts, dummy key"| llmproxy
    reviewer -->|"prompts, dummy key"| llmproxy
    llmproxy -->|"adds the key"| openrouter
    agent -->|"packages, docs"| internet
    ragent -->|"HTTPS_PROXY, token"| egressproxy
    egressproxy -->|"ports 80/443,<br/>public addresses"| registries

    users -->|"HTTPS"| edge
    edge -->|"HTTP :8080"| router
    router -->|"127.0.0.1 ports"| apps
```

### Data flows

**1. A task becomes a branch.** You, or an MCP agent (Hermes/Open WebUI), run `skyard run myapp -p "…"`:
1. The CLI picks or creates a session and its workspace, and starts an agent container with the
   workspace mounted. The project's house rules (`AGENTS.md`, plus the deploy rules) are copied in.
2. The agent works, talking to the model API, and commits on `skyard/<session>`. If it needs a
   decision from you, it says so and the run ends as *blocked*.
3. When the run ends, the CLI packs the new commits into a git bundle, inside a container without
   network. It checks the bundle and fetches it into the bare repo. Nothing else from the
   workspace reaches the host's git.
4. In GitHub mode, the CLI pushes the branch to GitHub. Then it sends the result to Hermes, which
   tells you in Telegram.

**2. A branch becomes a preview.** After a headless run with new commits, or with
`skyard deploy myapp <session>`:
1. The CLI reads `deploy.toml` from the branch and builds each service in a build container, into
   a new release.
2. It starts the app containers, waits for their health checks, and only then switches the
   router file to the new containers. If anything fails, the old version keeps running.
3. The preview is live at `<session>.myapp.<app_domain>`, behind the staging login.

**3. Merging updates staging.** `skyard merge myapp <session>` merges the branch into `main` (in
GitHub mode, through a pull request) and removes the preview. The autodeploy timer notices the
new `main` and deploys `staging.myapp.<app_domain>` the same way.

**4. Prod needs your approval.** `skyard deploy myapp prod` (from you or an MCP agent):
1. The CLI queues an approval request. When it is the active one, a push through ntfy shows you
   what will change.
2. You reply with the code from your authenticator app in the ntfy topic, where
   `skyard-approvals.service` picks it up. Or you send it to the agent, which runs
   `skyard approve <request> <code>`, or run that on the host yourself.
3. The CLI checks the code against the secret only it holds. It backs up the app's data volumes,
   then deploys the release that staging runs, without rebuilding it.

The same goes for the host commands an MCP agent may ask for with `skyard request`:
- `init` from a GitHub URL, or empty
- `drop`
- `undeploy` of staging or prod
- `redeploy`
- `config set` and `config unset`
- `env inherit` and `env copy`
- `rename`

The push shows the exact command, and once you approve it, that command runs as it is. Codes
always go to the active request: if several requests come in at once, they wait in line, and
the next one gets its push once the active one is approved, rejected (reply `no`) or expired.

**5. A request reaches an app.** A browser asks for `myapp.<app_domain>`. The edge terminates TLS
(asking the router first whether that name exists, for on-demand certificates) and forwards to
the router on port 8080. The router serves static files from the release, or proxies to the app
container on its `127.0.0.1` port.

### Who can reach what

| From | Can reach | Cannot reach |
|---|---|---|
| Agent containers | the internet (with `egress.mode = "allowlist"`: only package registries, GitHub and listed domains), the LLM proxy | the host, LAN, VPN, other containers, the model API key, GitHub credentials |
| Build containers | the internet | the host, LAN, VPN, other containers, credentials |
| App containers | the internet, other services of the same environment | the host, LAN, VPN, other apps |
| Hermes and Open WebUI | the internet; the MCP server on `172.31.1.1:8765` over the `skyard-mcp` network | anything else on the host or LAN |
| `skyard-mcp` | `skyard-gate` through sudo | anything else on the host or LAN |
| VPN devices | a session's dev server, while it is shared (`skyard share`) | agent containers otherwise |
| Edge proxy | the router on port 8080 | anything else on the host |
| You | everything, through the VPN | |

### Guards against a misled agent

An agent reads web pages, issues and dependencies, any of which can carry instructions for it
(prompt injection), and `npm install` runs code nobody looked at. So skyard assumes an agent
can be misled, and limits what that can cost:

- **The model API key never enters an agent container.** A small proxy (`skyard-llm-proxy`,
  Caddy) on the agents' network holds it and adds it to each request; agents get a dummy key, and
  pi's `models.json` points at the proxy. The proxy only passes the model endpoints (not key
  management). Set a credit limit on the key at OpenRouter as well; `skyard doctor` warns
  without one. `[network] llm_proxy = false` turns the proxy off.
- **Optional egress allowlist** per project: `skyard config <p> set egress.mode allowlist`. Its
  agent containers then run on their own network (`skyard-restricted`), where the firewall lets
  them reach only the LLM proxy and an egress proxy (`skyard-egress-proxy`) that allows npm,
  PyPI, Go modules, GitHub and the domains in `egress.allow`
  (`skyard config <p> set egress.allow "api.stripe.com, .example.org"`). Tools find the proxy
  through `HTTPS_PROXY`; anything else simply can't connect. HTTPS goes only to port 443 and
  must start with a TLS handshake that names the same host, so a tool can't ask for an allowed
  name and then talk to another site on the same CDN (domain fronting); plain HTTP goes only to
  port 80, with the URL's own `Host`. Deploy builds keep normal internet access. Running session
  containers change with their next start.
- **Tests before merge**, when the app has them: a `[test]` section in `deploy.toml` names a
  runtime and a command (`pip install -r requirements.txt && python -m pytest -q`). The command
  is always **main's**, and it runs on **what the merge would write** (main's tip merged with the
  session's), in a container like a build's (the runtime's build image, internet, the sessions'
  download cache, no secrets, no app environment). So a session can't make its own gate pass:
  one that changes or removes `[test]` needs `--skip-tests` (an authenticator code), and a new
  commit on either side means a new run. Tests start by themselves after runs with commits;
  `skyard test <p> <session>` runs them again (`-w` waits). The merge then takes exactly the
  commit its checks judged: one that lands meanwhile stops it. Without `[test]` on main the
  merge goes ahead with a note. Failing tests are notified; sessions show `✗ tests` or
  `… testing`, and `skyard runs -k test` lists the runs.
- **AI review before merge and prod**, per project: `skyard config <p> set review.enabled true`. A
  separate reviewer (pi in its own container, on a clean read-only checkout, fresh context)
  looks at a change for security problems and bugs and ends with `VERDICT: PASS` or `BLOCK`.
  Reviews start by themselves after runs with commits and after staging deploys, so they're
  usually done by the time you merge; `skyard merge` and `skyard deploy <p> prod` need a
  passing review of exactly those commits. Anything else (BLOCK, no verdict, an error) blocks;
  `--skip-review` goes ahead anyway with an authenticator code (for prod, the approval code
  covers it). Follow a review like any run (`skyard logs <id>`, the Runs panel); its result
  is also notified. A reviewer can be fooled too, so it's a second pair of eyes, not a proof.
  The reviewer has its own model, `[review] model` in `skyard.toml`, required: without it the
  gate refuses instead of quietly using the agent's model. Pick another model family than the
  agent's, so the two don't share blind spots; `skyard doctor` warns when they're the same.
  Nothing in the reviewed code steers the reviewer's pi: it ignores the repo's `AGENTS.md`,
  `CLAUDE.md` and `.pi/` folder, loads no extensions or skills, and can only read files (no
  shell, so the diff can't talk it into running the agent's code). skyard writes the diff and
  the commit list for it into a read-only folder, with git's hooks, diff drivers and textconv off.
- **pi's own folder is reset before each container start.** pi loads extensions, skills,
  prompts, `AGENTS.md`, `SYSTEM.md`, helper programs and trusted folders from it, and the agent
  can write there. Before a session container or headless run starts, skyard keeps only the
  conversations (`sessions/`) and plain display settings, so whatever a misled agent planted
  doesn't come back when you resume the session.
- **Images pinned by digest.** `skyard images` lists every image skyard runs (agent, proxies,
  runtimes) and whether it's pinned; `skyard images pin` writes the digest of each image here
  into `skyard.toml` (`tag@sha256:…`), so a tag that moves (or is taken over) changes nothing
  until you decide. `skyard images pin --pull` fetches the newest image of each tag and pins
  those: the way to update (it shows pi's version change in the agent image), followed by
  `sudo tests/e2e.sh`. It removes the versions it replaced right after (an agent image is
  several GB each); one that a container still runs stays until `skyard prune --images`. `skyard images check` asks the registries whether there are newer
  images, without pulling anything; the timer does that every `[images] check_days` (7) and
  tells Hermes once per new set of updates, and `skyard doctor` shows the last result. Nothing
  is ever updated by itself.
- **Merges and reverts over MCP need an approval code.** Both write the base branch, so the
  gate runs neither; an agent asks with `request_change` (`merge`/`revert`), which you approve
  like a prod deploy. MCP agents can only approve or reject their own requests and are refused
  after 3 consecutive wrong codes.

## Configuration

`/etc/skyard/skyard.toml` holds the global settings, in sections; each project's
`/etc/skyard/projects/<name>/project.toml` uses the same sections and sets only what differs.
`skyard setup` writes a commented file with every key the first time. The full commented
reference is `skyard.toml.example` in the repo (installed as `/opt/skyard/skyard.toml.example`);
the installer copies it to `/etc/skyard/skyard.toml` on a new host.

| Section | What |
|---|---|
| `[agent]` | the coding agent: `model`, `provider`, `image`, `runtime`, limits, `timeout_minutes` |
| `[review]` | `enabled` (per project) and the reviewer's `model` (required for reviews) |
| `[egress]` | `mode` (`open` or `allowlist`) and `allow`, a list of extra domains (per project) |
| `[sessions]` | session containers: dev server (`dev_port`, `dev_command`, …), `tmux`, your git name there |
| `[share]` | `skyard share` over the VPN (global only) |
| `[git]` | name and email of commits the CLI makes; per project `branch` and `upstream` |
| `[deploy]` | `app_domain`, router, previews, staging, backups; per project `domain` |
| `[apps]` | limits of deployed app containers |
| `[approvals]` | ntfy address and topic, how long a request waits (global only) |
| `[secrets]` | every secret file skyard reads: `llm`, `github`, `ntfy`, `totp`, `staging_auth` (global only) |
| `[network]` | Docker networks, DNS for agents, the proxies (global only, except `llm_proxy`) |
| `[test]` | what `tests/e2e.sh` runs: `prod`, `block_test` (global only) |
| `[doctor]` | `disk_usage` (`docker system df` in `skyard doctor`, off by default; global only) |
| `[runtimes."<name>"]`, `[notify.runs]`, `[notify.deploys]`, `[notify.approvals]`, `[github]` | as before |

- **Strict:** an unknown section or key, a value of the wrong type, or a global-only key in a
  `project.toml` stops every command with the file and what's wrong ("unknown key
  review.modle (did you mean review.model?)"), instead of being ignored.
- **Per project from the command line:** `skyard config <p>` lists what a project ends up with
  (`--json` in the same sections); `skyard config <p> set|unset <section.key> [value]` changes
  `project.toml` and keeps its comments, e.g. `review.enabled true`, `agent.model <id>`,
  `egress.allow "a.com, .b.org"`, `deploy.domain example.com`.
- **From 0.29 and earlier:** files in the old flat layout are converted by `skyard setup`
  (which `update.sh` runs), with a backup next to each (`*.0.29.bak`). Keys that don't belong
  in a file are kept as comments at its end.

## Layout on the host

| Path | What |
|---|---|
| `/opt/skyard/bin/skyard` | the CLI (Python, standard library only); `/usr/local/bin/skyard` links to it |
| `/opt/skyard/bin/skyard-gate` | allowlist for agents (MCP root mode and legacy Hermes SSH) |
| `/opt/skyard/bin/skyard-mcp` | MCP server (`skyard-mcp.service`, user `skyard-mcp`) |
| `/opt/skyard/lib/skyard/mcp_tools.py` | MCP tool table, argument validation and result shaping |
| `/opt/skyard/mcp/SKILL.md` | shared skill for Hermes and Open WebUI |
| `/opt/skyard/sbin/firewall` | iptables rules for the containers (`skyard-firewall.service`) |
| `/opt/skyard/hermes/` | legacy wrapper, skill and example compose file for Hermes |
| `/etc/skyard/skyard.toml` | global settings; `projects/<name>/` per project; `secrets/` |
| `/srv/skyard/{git,workspaces,releases,cache,backups}` | repos, agent workspaces, built releases |
| `/var/lib/skyard/` | runs, sessions, deployed instances, approvals |
| `/var/log/skyard/audit.jsonl` | audit log |
| Docker | networks `skyard-net` (bridge `br-skyard`) and `skyard-mcp` (internal, bridge `br-skyard-mcp`, `172.31.1.0/24`); containers, networks and volumes named `skyard-…`, labels `skyard.*` |

## This repo

```
bin/skyard, bin/skyard-gate      CLI (a small loader), allowlist gate (MCP root mode + legacy SSH)
bin/skyard-mcp                   MCP server (Streamable HTTP, unprivileged)
lib/skyard/                      the CLI's code (deploy.py: the deployment engine) and mcp_tools.py
sbin/firewall                    container firewall (iptables)
systemd/                         skyard-firewall, skyard-autodeploy (timer), host-firewall, skyard-mcp
nftables/host.nft                host inbound policy (template, adjust before enabling)
mcp/SKILL.md                     shared skill for MCP clients (Hermes, Open WebUI)
hermes/skyard, hermes/SKILL.md   legacy Hermes wrapper/skill; hermes/compose.yml as an example
caddy/Caddyfile, caddy/compose.yml   router example (snippets: proxy, files, spa)
workstation/                     wrapper and its installer for your workstation (laptop, desktop)
packaging/gvisor/PKGBUILD        gVisor package (the AUR ones lack its sidecar binaries)
install.conf.example             install-time settings: copy to /etc/skyard/install.conf and edit
install.sh                       set up a host from scratch (Arch Linux, Debian 13, Ubuntu 24.04)
update.sh                        apply repo changes to an installed host
migrations/                      one-time steps that update.sh runs on existing hosts
tests/                           scenario scripts with a fake docker (run.sh), static checks
                                 (check.sh), end-to-end test on a real host (e2e.sh)
docs/install.md, docs/mcp.md, docs/architecture.puml   installing, MCP setup, architecture source
.github/workflows/tests.yml      the tests on GitHub, for release tags (and by hand)
CHANGELOG.md                     what changed in each version, and what to do when updating
```

## Install

[docs/install.md](docs/install.md): Arch Linux, Debian 13 and Ubuntu 24.04, the options of
`install.sh`, the router and TLS, what deploys need (logins, approvals, ntfy), gVisor, the host
firewall, MCP setup and Hermes. In short:

```zsh
git clone <this repo> ~/skyard && cd ~/skyard
sudo SKYARD_APP_DOMAIN=apps.example.com SKYARD_ROUTER=caddy SKYARD_TLS_EMAIL=me@example.com ./install.sh
```

## Deploying apps

What the host needs first (router, DNS, logins, approvals): [docs/install.md](docs/install.md#deploys).

Each project needs a `deploy.toml`, which describes its services. The agents know the format from
their house rules, which skyard adds to every run. To have one written for a project:

```zsh
skyard deploy-setup myapp         # an agent writes deploy.toml and .env.example, in a new session
skyard wait <run>                 # when it commits, the preview deploys by itself
skyard merge myapp <session>      # once the preview works; staging follows
```

When the project changes later (a new service, a different build), `skyard deploy-setup myapp
--refresh` lets the agent check the file against the code.

### Own domains

By default, every project's prod runs at `<project>.<app_domain>`. A project can have its own
domain for prod instead:

```zsh
skyard config myapp set deploy.domain myapp.example.com    # prod: https://myapp.example.com from its next deploy
skyard redeploy myapp prod                   # move it now (the old address goes away)
```

- **Only prod moves.** Staging and previews stay at `staging.myapp.<app_domain>` and
  `<session>.myapp.<app_domain>`, so code nobody has reviewed yet never runs on the same site
  as prod (where it could receive prod's cookies, or set cookies prod then trusts).
- **DNS and edge:** point the domain at your edge proxy and forward it to `<host>:8080`, like
  `*.<app_domain>`. With on-demand TLS, the same `ask` URL works: it allows any name skyard
  has a deployment for.
- The domain can't be under `app_domain` or used by another project. `skyard config myapp
  unset deploy.domain` goes back to the default.
- **`APP_URL`:** every deployment's services get their own public address as `APP_URL`
  (`https://staging.myapp.<app_domain>`, `https://myapp.example.com`, …), and the session container
  gets the dev server's (`http://localhost:<port>` on your computer). The agents' house rules
  say to read it at runtime instead of hard-coding a domain, to use relative URLs in frontends
  (a build goes from staging to prod unchanged), and to keep cookies on their exact host. When
  a third-party service allows only listed domains (OAuth redirects, API keys restricted by
  referrer), add the staging and preview names next to the prod domain.

### Databases

An app that needs a database says so in `deploy.toml` with `[postgres]` (it may be empty) and
reads `DATABASE_URL`. skyard runs at most two Postgres servers per project (`[apps]
postgres_image`, `postgres:17-alpine`), each in its own container (gVisor) on an internal
network without internet, which the app's containers join to reach it as `postgres`:

- **prod**: prod's database, nothing else. Before every prod deploy, `pg_dump` writes a backup
  to `/srv/skyard/backups/<p>/` (the newest `backup_keep`). A rollback doesn't roll back data.
- **test**: staging's database and one per preview, each with its own login (they can't open
  each other's). A preview's database starts as a copy of staging's, so it has data to show,
  and goes with the preview.
- **Example data, never prod data:** `seed` (a command, e.g. `python seed.py`) fills staging's
  database once, when it's new, in a container of a service (`seed_service`) with
  `DATABASE_URL` set. A failing seed is a warning; the app is deployed anyway.

```zsh
skyard db myapp                    # the servers and their databases
skyard db myapp seed [--reset]     # seed staging again (--reset: empty it first)
skyard db myapp psql [prod]        # psql on a database (default staging), at a terminal
```

The schema is the app's job (migrations at startup). Purging a deployment (`undeploy --purge`,
a dropped preview) drops its database; `skyard rm` removes the servers and their volumes.

### Backups and restore

Before every prod deploy, skyard backs up prod: each data volume (`tar.gz`) and its database
(`pg_dump`), into `/srv/skyard/backups/<p>/`, the newest `backup_keep` (5) of each. One deploy's
files share a name, `20261128-093000`: that's one backup.

```zsh
skyard backups myapp                        # the backups: when, what, how big
skyard restore myapp 20261128-093000        # put one back into prod (needs an authenticator code)
```

A restore backs up prod as it is first (so it can be undone the same way), stops prod's
containers, replaces the volumes and the database, and starts them again. It only ever goes
into prod: prod's data never goes to staging or previews. An MCP agent can ask for one with
`skyard request restore <p> <backup>`.

**Off the host:** `[backups] copy_command` in `/etc/skyard/skyard.toml` runs after each backup,
with `{dir}` (the project's backup directory) and `{project}`, e.g.
`copy_command = "rsync -a --delete {dir}/ nas:/backups/skyard/{project}/"`. A failing copy is a
warning in the deploy and a notification; `skyard backups <p> --copy` runs it by hand.

### Watching prod

The autodeploy timer (every 5 minutes) asks each prod's web services for their health path, on
the host, not through the router. After two failures in a row it notifies once (`prod_down`, to
the deploys route), and once more when the app answers again (`prod_up`); `skyard deployments`
shows it as `unhealthy` meanwhile. `[deploy] watch = false` turns it off for a project.

### Previews follow their sessions

With `deploy.auto_preview` (on by default), a session's preview follows its commits: it deploys after
every run that ends with new commits, interactive or headless, and when a session container
stops with commits from `edit` or `shell`. It is skipped if the preview already runs that commit,
or if its last deploy of that commit failed (deploy it by hand then: `skyard deploy myapp <session>`).

## Your workstation

On the machine you work from (laptop, desktop), one script sets up the `skyard` command and its
tab completion. Clone this repo there too, then:

```zsh
export SKYARD_SSH=myserver    # your SSH host for skyard (required)
./workstation/install.sh
```

It does four things:
1. It copies the wrapper to `~/.local/bin/skyard` (or `~/bin/skyard`).
2. It checks that the wrapper reaches the server over SSH, using the host in `SKYARD_SSH` (required; e.g. `export SKYARD_SSH=myserver`).
3. It writes the completion for zsh (`~/.zfunc/_skyard`), and for bash if bash-completion is
   installed.
4. It checks in a fresh zsh, with your real config, that the completion actually works. If it
   doesn't, it offers to add `fpath=(~/.zfunc $fpath)` to `~/.zshenv`, but only after you answer
   yes. zsh reads that file before `.zshrc`, so the line comes before `compinit` with any
   framework. Then it checks again.

After `git pull`, run the script again: it refreshes the wrapper and the completion.
`update.sh` on the server reminds you when that's needed.

How the wrapper behaves:
- **Commands run on the server.** `skyard` there works as if it were local. It requests a terminal
  only when you're at one, so `cat task.md | skyard run myapp -p -` works too.
- **One shared SSH connection** (`ControlMaster`). The first call connects, and the following ones
  reuse that connection for 10 minutes. This applies only to the wrapper, not to your other `ssh`
  sessions. `SKYARD_SSH_MUX=0` turns it off.
- **`skyard edit` copies your Neovim config** (`SKYARD_NVIM_CONFIG`, default `~/.config/nvim`)
  to the server with rsync first, so rsync is needed on both sides. Configs and plugins are kept
  apart per workstation (`SKYARD_WORKSTATION`, default the short hostname).
- **Dev servers are forwarded.** While an interactive `run` (or `edit`, `shell`) is open, the
  wrapper forwards the dev port of every running session container to the same port on your
  machine, so `http://localhost:<port>` works there. This needs the shared connection.
- **Tab completion covers more than commands and options:** project names, sessions, run IDs,
  deploy targets and pending approval requests. Values from the server are kept for 30 seconds
  (`SKYARD_COMPLETION_TTL`), so repeated Tabs don't ask it again.

On the server itself, `install.sh` and `update.sh` install the completion for zsh and bash.

## Updating

```zsh
cd ~/skyard && git pull
sudo ./update.sh --dry-run    # optional: see what would change
sudo ./update.sh
```

`update.sh` compares every file in the repo with its installed copy and only touches what changed:

| Changed in the repo | What update.sh does |
|---|---|
| `bin/skyard`, `lib/skyard/*.py` | installs them, runs `skyard setup` and `skyard router-sync`, refreshes the shell completion |
| `bin/skyard-gate`, `bin/skyard-mcp`, `lib/skyard/mcp_tools.py` | installs them, restarts `skyard-mcp` if active |
| `sbin/firewall` | installs it, restarts `skyard-firewall` |
| `hermes/SKILL.md` | installs it, restarts the Hermes container |
| `mcp/SKILL.md` | installs it to `/opt/skyard/mcp/SKILL.md`, restarts Hermes, notes Open WebUI needs a refresh |
| `systemd/*` | installs them, `daemon-reload`, restarts the affected unit |
| `migrations/NNNN-*.sh` | runs each new one once (see `migrations/README.md`) |
| templates: `nftables/host.nft`, `caddy/*`, `hermes/compose.yml`, `workstation/*`, `packaging/gvisor/PKGBUILD` | never touched: you keep your own copies (or build the package). It tells you which changed, with the `git diff` to see how |

Configs, secrets and state stay as they are. What it applied goes to
`/var/lib/skyard/update-state.json`, and it ends with the problems `skyard doctor` finds. If it
stops on an error, fix the cause and run it again.

**When you change the repo:** if a change needs more than the table covers on existing hosts,
for example a renamed config key, a new unit to enable, or apps to redeploy, add a script to
`migrations/`. A new file the hosts should get needs an entry in the `FILES` list at the top of
`update.sh` (and in `install.sh`).

## Everyday commands

```
skyard run <p> [-c | -s id]                interactive pi: a new session, the latest (-c) or a given one (-s)
skyard run <p> [-c | -s id] -p [text]      a headless run; without text you write the prompt in Neovim
skyard title <p> <session> <title>         rename a session (and its pull request)
skyard edit <p> [-s id | -c | --new]       your Neovim (your config) in a session's container
skyard shell <p> [-s id | -c | --new]      a shell there (git, lazygit, the dev server by hand)
skyard share <p> [-s id] on|off            open a session's dev server to the VPN, or close it
skyard close <p> [-s id]                   stop a session container left running in tmux
skyard ui  (or just: skyard)               terminal UI: projects, sessions, runs, deployments
skyard runs / status / logs / wait         follow runs (unfinished sessions' runs; -a: all)
skyard sessions / branches / diff / log    look at the work (sessions: unfinished ones; -a: all)
skyard prune [<p>] [-a] [-n]               remove what is finished (sessions prune, runs prune: one part)
skyard merge / rebase / revert / drop      act on it (GitHub mode: pull requests)
skyard test <p> <session> [-w]             run its tests ([test] in deploy.toml) again
skyard fix <p> <session>                   a run that fixes its failed tests or blocking review
skyard maintain <p>                        a maintenance run now (update dependencies, in a new session)
skyard db <p> [seed | psql [<instance>]]   the app's Postgres databases ([postgres] in deploy.toml)
skyard deploy-setup <p>                    let an agent write deploy.toml (or check it: --refresh)
skyard deploy <p> staging|prod|<session>   deploy; prod asks for an approval code
skyard approve <request> <code>            approve the active request (or reply with the code in ntfy)
skyard requests [<id>] [--json] / reject <request>   the approval queue, or one request in any state
skyard request [--json] <command>          queue a host command for approval (what MCP agents use)
skyard deployments [<p>]                   staging, prod and previews: state, URL, commit
skyard logs <p> staging|prod|preview-<id>  what a deployment prints (--deploy: its last deploy job)
skyard status <p> staging|prod|preview-<id> a deployment (--deploy: its last deploy job)
skyard rollback / undeploy                 previous release / take one offline
skyard backups <p> / restore <p> <backup>  prod's backups; put one back (backs up first, needs a code)
skyard redeploy <p> <target>               restart the running release (host only, picks up new variables)
skyard redeploy [<p>] --all                restart every deployed app, one after the other, prod last
skyard env / auth / config                 variables, logins, settings
skyard doctor                              check the host
```

`skyard <command> --help` shows the details. Common short options:

| Short | Long | Commands |
|---|---|---|
| `-c` | `--continue` | `run`, `edit`, `shell` |
| `-s` | `--session` | `run`, `edit`, `shell`, `share`, `log`; `--service` in `logs` |
| `-m` | `--model` | `run`, `rebase`, `deploy-setup` |
| `-w` | `--wait` | `deploy`, `redeploy`, `rollback`, `approve` |
| `-y` | `--yes` | `rm`, `undeploy`, `redeploy`, `env` |
| `-a` | `--all`, `--all-commits` | `runs`, `sessions`, `prune`, `redeploy`; `log` |
| `-n` | `--tail`, `--dry-run` | `logs`; `prune`, `sessions prune`, `runs prune` |
| `-t` | `--title`, `--timeout` | `run`, `edit`, `shell`; `wait` |

Options are never abbreviated: `--purge` has to be typed out.

### Fix runs and maintenance

When a session's tests fail or its review blocks, `skyard fix <p> <session>` starts a run in that
session with the test output or the findings as its task. With `[agent] auto_fix = N` (per
project: `skyard config <p> set agent.auto_fix 2`), up to N such runs start by themselves, one
after the other, as long as each one's commits fail again; a run you start counts anew. Their
commits go through the tests and the review like any others, and nothing is merged without you.
Each fix run costs like any run, so N is the limit.

`[maintenance] every_days = N` starts a headless run in a new session every N days (from the
autodeploy timer), titled `maintenance <date>`. Its default task: update the dependencies, fix
what breaks, run the tests, commit (`[maintenance] prompt` replaces it). The session waits for
you like any other: merge it, or drop it. While the last one has unmerged commits, no new one
starts. `skyard maintain <p>` starts one now.

### Headless runs and their prompt

`skyard run <p> -p "fix the login bug"` starts a headless run and returns right away. Its prompt
can come from three places:

- **text:** `-p "…"`;
- **stdin:** `-p - < task.md`;
- **Neovim:** `-p` alone. Neovim opens as you, with your config (the copy the wrapper syncs from
  your workstation, or `~/.config/nvim` on the server); `:wq` starts the run. For an existing
  session (`-s <id>`, `-c`), the agent's last answer is in the file as comments, to refer to.
  Lines starting with `#` are left out; an empty prompt or `:q!` starts nothing. skyard checks
  before Neovim opens whether the run could start (session busy, stale base), so you don't
  write a prompt for nothing.

### What happened in a run

`skyard logs <run>` (or a session for its latest run) shows pi's conversation in that run, for
interactive and headless runs alike, read from pi's own session files:

```
▌you     fix the login bug and add a test
  pi     I'll look at the auth module first.
  ▸ bash   npm test -- auth
          ↳ error: FAIL auth
  ▸ edit   src/auth/login.ts
  pi     Fixed: the token expiry was compared in seconds …
```

`-a` shows the session's whole conversation, `--full` every tool's complete output,
`--thinking` pi's thinking, `--raw` only what a headless pi printed (and its errors). Lists name
an interactive run by the first thing you wrote in it. The files come from the agent's
container, so skyard reads them carefully (no links, size limits) and strips terminal escape
sequences; entries it doesn't know (a newer pi) are left out rather than failing.

### What it costs

Every model call pi makes is in its session files, with the cost OpenRouter reported for it.
When a run ends (headless, interactive or a review), skyard adds up its calls: `skyard status
<run>` shows the cost and tokens (live while it runs), `skyard runs` has a COST column, and
the run's notification a `cost` field. Each finished run also goes into
`/var/lib/skyard/costs.jsonl`, which outlives the run records (but not the project: `skyard rm`
removes its lines):

```zsh
skyard costs                 # per project, last 30 days: agents and reviews apart
skyard costs myapp --days 90
skyard costs --prune         # forget projects that no longer exist
```

`skyard ui` shows the cost of each run in its runs list, a session's total in the session's
details, and the last 30 days in a project's details.

These are the numbers pi wrote, in files the agent can write to; the bill is what the
OpenRouter key says, which `skyard costs` and `skyard doctor` show too. Spending limits belong
on the key (OpenRouter sets them per key); skyard has none of its own.

### Sessions, runs and their IDs

The session is what you work with: one task, one branch (`skyard/<session>`; sessions from before
0.20 keep their `agent/<session>`), one workspace, maybe a preview (`preview-<session>`). Runs are
the times pi worked in it, numbered per session: `d0dc62df-1`, `d0dc62df-2`, …

- **Like git, a unique start of a session ID is enough** everywhere: `skyard diff myapp d0d`,
  `skyard run myapp -s d0d`, `skyard deploy myapp d0d`.
- **`logs`, `status`, `wait` and `stop`** take a session for its latest run (`skyard logs d0d`)
  or `<session>-<n>` for its n-th run (`skyard logs d0d-2`). Older random run IDs still work, and
  so do the 6-character approval request IDs for `wait`.
- **Deployments** are a project's staging and prod, and each session's preview
  (`preview-<session>`). `skyard logs myapp staging` shows what it prints (`-s` picks a service),
  `skyard status myapp staging` its state, URL, commit and last deploy job; with `--deploy`, both
  show that deploy job instead. `wait` and `stop` with a deployment mean its last deploy job.
  `skyard deployments` lists them with a state: running, deploying, failed (the last deploy
  failed; an older release may still be up), degraded or stopped.

### Renaming and removing a project

`skyard rename <p> <new>` moves everything named after the project: repo, settings, sessions,
workspaces, releases, build cache, prod data backups and editor data. It refuses while sessions
run, while the project is deployed (URLs contain its name), or while approval requests for it
are waiting. Docker can't rename volumes, so data volumes of earlier deploys stay under the old
name; skyard tells you which. `skyard rm <p>` deletes all of it, including the prod data backups
in `/srv/skyard/backups/<p>` and those volumes, and lists everything before you confirm.
Neither touches GitHub: the repo there, its branches and pull requests keep their names.

### Cleaning up

`skyard sessions` and `skyard runs` show what is unfinished, like `docker ps`; `-a` shows all.
`skyard prune` removes what is finished, like `docker system prune`, and the timer runs it too:

- session containers nobody has been attached to for `sessions.detached_timeout_minutes`;
- merged sessions a day after their last use, with their runs and preview;
- finished run records older than 30 days, and unused releases older than 30 days. A preview's
  builds don't wait for that: they go when the preview does, and when a newer build replaces
  them (previews never roll back).

`skyard doctor` shows where the disk goes: free space where Docker and skyard keep their data
(a warning under 15%) and the size of skyard's repos, workspaces, releases, download caches,
backups and state. With `[doctor] disk_usage = true` in `skyard.toml` (off by default: `docker
system df` is slow on HDDs), it also shows what Docker's images, containers and volumes take and
could give back (a warning above 2 GB of unused images).

`-a` also removes sessions without a single commit that nobody used for `--days` (default 30).
Sessions with unmerged commits are never pruned: merge or drop them.

A session that goes (dropped, or pruned after its merge) leaves one line in
`/var/lib/skyard/<p>/history.jsonl`: title, outcome, commits, cost, runs and pull request.
`skyard sessions -a` lists those at the end, and so does `skyard ui` with `a`; they are read-only,
their workspace, branch and conversation are gone. `-n` only shows what would
go. `skyard sessions prune [<p>]` and `skyard runs prune [<p>]` do just their part.

`skyard prune` without a project also cleans up Docker: stopped containers skyard started are
removed every time. At a terminal it then lists unused images (untagged leftovers of updates, and
older versions of the images skyard uses that no container needs) and asks before removing them;
`--images` removes them without asking. Images of your other containers are never touched, and
the timer never removes images.

## The terminal UI

`skyard ui`, or just `skyard` at a terminal, works like lazygit and lazydocker. On the left,
numbered panels: `[1]` Projects, `[2]` Sessions (unfinished ones), `[3]` Runs of the selected
session, `[4]` Deployments (with state and URL). On the right, the selected thing with tabs (`[`
and `]` switch):

| Selected | Tabs |
|---|---|
| Project | Overview, Graph (main and the session branches as `git log --graph` draws them, with session titles) |
| Session | Overview (branch, container, commits, last run), Diff, Conversation (pi's, all runs), Commits |
| Run | Log: pi's conversation in that run (follows the end while it runs) |
| Deployment | Logs (what it prints, live), Last deploy (its deploy job), Info |

Each session in `[2]` says what its branch needs: `+3 commits` (bold) and, with review on,
`✓ ready` (green), `✗ blocked` (red) or `… reviewing` (yellow); `no commits` and merged ones
dimmed. Merged sessions are hidden (`a` shows all), except one whose container is still open
(`merged · open`, at the end). In GitHub mode, a pull request merged on GitHub (also squash or
rebase) counts as merged once the timer or `skyard sync <project>` sees it. `skyard sessions` has the same
in its MERGE column.

Below that, the command log: actions run in the background, one at a time, with their output,
a spinner while they run and ✓ or ✗ at the end. pi, the editor and shells take over the terminal
and return to the UI when you leave them. Every action is the matching skyard command, so the
UI does nothing the CLI can't. The same letters always mean the same tool: `i` interactive pi,
`p` a prompt (headless pi), `e` edit, `s` shell, and uppercase adds the dev server. In Sessions
they act on the selected session; `n` and then the letter does it in a new session (`n i`, `n p`),
and in Projects, where no session is selected, the letters alone start a new one. Keys marked …
open a menu, whose items have their own letters (`D` then `r` redeploys).

| Key | Everywhere | Projects | Sessions | Runs | Deployments |
|---|---|---|---|---|---|
| ↑ / ↓ | move (scroll in the main view) | | | | |
| ← / → | panel (also leaves the main view) | | | | |
| tab / shift-tab | next / previous panel | | | | |
| PgUp / PgDn, Home / End | page, top / end | | | | |
| `1`–`4` | jump to a panel | | | | |
| enter / esc | into the main view / back (also clears a filter, ends maximise) | | | | |
| `[` / `]` | previous / next tab | | | | |
| `+` | maximise the main view | | | | |
| `/` | filter the panel | | | | |
| `a` | all ⇄ unfinished | | | | |
| `ctrl+r` | refresh | | | | |
| `?` | keybindings: local ones with their exact command (enter runs it), and global ones | | | | |
| `q` | quit | | | | |
| space / `i`, `I` | | interactive pi, + dev server (new session) | interactive pi, + dev server | | |
| `p` | | prompt: headless pi (new session) | prompt: headless pi | | |
| `e` / `E` | | edit, + dev server (new session) | edit, + dev server | | |
| `s` / `S` | | shell, + dev server (new session) | shell, + dev server | stop the run | |
| `n` | | new session… (`i I p e E s S`) | new session… (`i I p e E s S`) | | |
| `m` | | | merge… (merge, rebase) | | |
| `c` | | | container… (share on VPN / stop, close) | | |
| `D` | | deploy… (staging, prod) | preview… (deploy or update, remove) | | deploy… (again, redeploy, roll back, remove preview) |
| `o` | | open the GitHub repo | open… (dev server, preview, pull request) | | open its URL |
| `r` | | rename the project | rename (title) | | |
| `d` | | | drop | | |
| `y` | | copy the name | copy the ID | copy the run ID | copy the URL |

Merge, drop, close, stop, rename, rollback, redeploy and removing a preview ask first. The mouse
works too: click a row or a panel, scroll with the wheel.

**Prompts (`p`)** run `skyard run <p> [-s <id>] -p` (see below); back in the UI, the command log
says which run started, and it shows up in the Runs panel with its live log.

**Through the workstation wrapper,** the UI forwards dev ports, syncs your Neovim config like
`skyard edit` does, and `o` opens links in your laptop's browser: the wrapper picks them up when
it next asks the server for dev ports, within about two seconds. Without the wrapper (plain ssh),
`o` and `y` copy to your clipboard through the terminal (OSC 52). Most terminals allow that
(kitty, WezTerm, Alacritty, foot, Ghostty; iTerm2 after enabling it); GNOME Terminal doesn't. If
you run tmux on your laptop, add `set -g set-clipboard on` to `~/.tmux.conf` there.

## Session titles

Every session has a title, shown with its start date in `skyard sessions`, the session picker
and tab completion.

`skyard sessions` and `skyard runs` list only the unfinished ones, like `docker ps`: sessions
that aren't merged yet (whatever their age), and their runs, plus what is running and deploys of
the last 24 hours. `-a` shows all of them, and a note says how many were left out.
`skyard runs` has a KIND column (headless, interactive, review, deploy, redeploy, rollback),
and `-k <kind>` lists only one kind, e.g. `skyard runs -a -k rollback`.
The picker of `edit` and `shell` lists the same ones (`a` shows all), and
Enter there starts a new session. In GitHub mode it also names the pull request, and merges use it in the commit
message.

- **Headless runs** take the first line of the task.
- **Interactive sessions** start with a placeholder (`interactive session 2026-11-20 17:52`). When
  the session ends, skyard replaces it with the first line of your first message to pi; a
  session by hand (`--new`) gets the first line of its first commit instead.
- **Your own:** `-t "..."` on `run` (or `edit`/`shell --new`) sets it from the start, and then
  nothing replaces it. `skyard title <p> <session> "..."` renames a session later.

## Interactive sessions and the dev server

An interactive session runs in one session container. Whatever you open in it runs there side
by side: pi (`skyard run`), your editor (`skyard edit`) and shells (`skyard shell`), each from its
own terminal and in any order. The first one starts the
container, and when the last one closes, skyard stops it, exports new commits to the bare repo,
and the dev server ends with it. A headless run (`-p`) keeps a container of its own, and while
anyone is attached to a session, headless runs, `rebase` and `drop` treat it as busy.

**The dev server.** It starts only when you ask for it, with `--dev-server` on `run`, `edit` or
`shell`, since installing dependencies can take a while and small changes don't need it:

```
$ skyard run myapp --dev-server
Started the dev server: uv run streamlit run app.py --server.port $PORT --server.address 0.0.0.0
Dev server: http://localhost:30004   (in the container: 0.0.0.0:$PORT)
```

- **What it runs:** the project's `sessions.dev_command`, one line that installs what it needs and listens
  on `0.0.0.0:$PORT`. `skyard deploy-setup <p>` lets the agent find it along with deploy.toml and
  saves it in `project.toml`, unless you set one of your own there, which always wins. By hand:
  `skyard config <p> set sessions.dev_command '...'`. Lines that cover most projects:

  | Stack | `sessions.dev_command` |
  |---|---|
  | Streamlit | `uv run streamlit run app.py --server.port $PORT --server.address 0.0.0.0 --server.headless true` |
  | Flask | `uv run flask --app app run --host 0.0.0.0 --port $PORT --debug` |
  | FastAPI | `uv run uvicorn main:app --host 0.0.0.0 --port $PORT --reload` |
  | Vite (React, Vue, Svelte) | `npm install && npm run dev -- --host 0.0.0.0 --port $PORT` |
  | Next.js | `npm install && npm run dev -- -H 0.0.0.0 -p $PORT` |
  | Go | `go run .` (the app reads `$PORT`) |

  `uv run` installs from `pyproject.toml`; without one, add the packages: `uv run --with streamlit ...`.
- **Where it runs:** in the tmux session `dev` in the container, with its output also in
  `/tmp/dev.log`. Watch it with `skyard shell <p>`, then `tmux attach -t dev`; when it stops, the
  window says so and `tmux respawn-pane -k -t dev` restarts it. pi's house rules know whether it
  runs, so pi restarts it instead of starting a second one.
- **The port:** `$PORT` in the container is `sessions.dev_port` (default 3000). On the server it is
  published only on `127.0.0.1`, with a port from `sessions.dev_port_range` that a session keeps, so its URL
  stays the same. The workstation wrapper forwards it to the same port on your machine while the
  session is open (see [Your workstation](#your-workstation)). `skyard sessions <p>` lists the URLs.

**Sharing it with your VPN.** `skyard run <p> --share`, or `skyard share <p> on` while it runs,
opens the dev server to every device in your tailnet, at `http://<server's MagicDNS name>:<port>`.
`skyard share <p> off` closes it again, and so does stopping the container: each start begins
unshared.

- The port is also published on the Tailscale address, and the container firewall lets traffic
  in only through `tailscale0` and only for shared ports (chain `SKYARD-SHARE`). Your Tailscale
  ACLs decide which devices that is.
- The address and name come from `tailscale status`; set `address` and `host` in `[share]` of
  `skyard.toml` to override them. Without a VPN address, sharing is refused and the local URL
  still works.
- The house rules tell the agent to allow that host name in the dev server (Vite, for example,
  refuses unknown host names), through `$SKYARD_SHARE_HOST` rather than committed config.
- Plain HTTP: browser features that need a secure context (service workers, camera, clipboard)
  work on `localhost`, but not on the shared URL.

**Editing by hand.** `skyard edit <p>` opens Neovim with your own config in the session
container, next to pi and the dev server. Your edits happen inside the container, so the dev
server reloads at once.

- **Which session:** with `-s` or `-c` as for `run`. Without them, the one session whose container
  is running; otherwise skyard asks. `--new` starts a session from the base branch without an
  agent, to work by hand.
- **Your config:** the workstation wrapper copies `~/.config/nvim` to the server with rsync before
  each `skyard edit` (only changes travel), and skyard puts it into the container. Plugins,
  language servers and parsers install themselves on the first start and stay, per workstation
  and project (in `/var/lib/skyard/editor`), so the next start is quick. `--no-sync` reuses the
  last copy (slow connection); `--clean` starts Neovim without your config.
- **Neovim and lazygit** come from pinned release archives (checksums checked), not from the
  agent image, so LazyVim's needs are met. Yanks reach your workstation's clipboard through the
  terminal (OSC 52), if your terminal supports it.
- **Committing:** lazygit in Neovim (`<leader>gg` in LazyVim), or git in a `skyard shell`. Your
  commits get your name (`sessions.git_name`/`sessions.git_email`, or your `~/.gitconfig` on the
  server). When the container stops, skyard exports them to the bare repo, as after a run (in
  GitHub mode it also updates the pull request). Uncommitted changes stay in the workspace.
- **tmux, and leaving a session in the background:** pi, `edit` and `shell` run inside tmux in the
  container, with the prefix `ctrl+s` (so a tmux on your own computer keeps `ctrl+b`; `ctrl+s`
  twice sends `ctrl+s` itself, e.g. to save in LazyVim). Detach with `ctrl+s d` (or lose the
  connection), and the session container keeps running with pi, your editor, shell and dev
  server; the same command brings you back where you were (`skyard run <p> -s <id>` back into
  the same pi, whose run shows as `detached` meanwhile). `skyard sessions <p>` shows the session
  as `detached`. Only skyard's own tmux sessions (`skyard-pi`, `skyard-edit`, `skyard-shell`)
  keep it running; servers the agent starts in tmux end with the container. It stops by itself after `sessions.detached_timeout_minutes` (default 1440: 24 hours)
  without anyone attached, or right away with
  `skyard close <p>`; that exports commits as usual, and Neovim's swap files survive for unsaved
  changes. While it runs, headless runs and `drop` treat the session as busy. `--no-tmux` (or
  `[sessions] tmux = false`, also for pi) skips tmux if it causes trouble with your terminal; then
  closing the terminal ends the session as before. pi can't be suspended with `ctrl+z` in it.
- **Suspending locally:** `Ctrl-z` doesn't reach your local shell, since the terminal belongs to
  the session on the server. Use `ctrl+s d` as above, or ssh's own escape: Enter, `~`, `Ctrl-z`.
- `skyard shell <p>` is the same with a shell, for git, lazygit, or starting the dev server
  yourself in a session without pi.

## Tests

```zsh
tests/run.sh
```

GitHub runs `tests/run.sh` and `tests/check.sh` for every release tag (`v*`), and by hand for
any branch (Actions → tests → Run workflow); see `.github/workflows/tests.yml`.

Scenario scripts that run the CLI against a fake `docker` (and fake `iptables`, `nft` and
`systemctl`), with every path skyard uses pointing into a temporary directory: no Docker, no
network, nothing on the machine changes. skyard only runs as root and then only loads code that
belongs to root, so `run.sh` asks for sudo and tests a root-owned copy of the repo; your checkout
stays as it is. Each script prints what happened (`tests/out/<name>.txt`), and a non-zero exit
means it crashed.

```zsh
tests/check.sh
```

Static checks: syntax, ruff (likely bugs, unused and undefined names), pyright in basic mode
(types) and ShellCheck. A tool that isn't installed is skipped with a note (`pip install ruff
pyright`, `pacman -S shellcheck`).

```zsh
sudo tests/e2e.sh [--model <id>] [--review-model <id>] [--no-prod] [--no-block-test] [--keep]
```

The end-to-end test, on the host itself, with real Docker, gVisor, Caddy, the proxies, the
firewall and real model calls. It creates a throwaway project (`e2e-<date>`) and first probes
the restricted network from a gVisor container (no direct internet, the LLM proxy answers and
refuses other paths, the egress proxy wants its token and allows only the allowlist), before
anything costs money. Then: staging, prod, a headless agent run, its preview, a merge through
the review gate, a planted bad change (an API key and SQL built from input) that the reviewer
must block, staging and prod again and a rollback of both.

The agent and the reviewer use `[agent] model` and `[review] model` from `skyard.toml`, so it
tests the models you work with; `--model` and `--review-model` override them for one run.
`[test]` in `skyard.toml` sets what runs by default: `prod` (the three prod steps, each asking
for your authenticator code in the terminal, or Enter to approve on the phone) and
`block_test`; `--no-prod` and `--no-block-test` switch them off for one run. A full run costs a
few cents. The project is removed at the end (`--keep` keeps it). Run it after updates that
touch containers, networking, the firewall, deploys or the models.
