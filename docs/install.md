# Installing skyard

skyard runs on one Linux host: **Arch Linux, Debian 13 (trixie) or Ubuntu 24.04 (noble)**, a VM
is fine. `install.sh` sets it up from scratch; it is safe to re-run and never overwrites a config
that already exists.

- [Before you start](#before-you-start)
- [Arch Linux](#arch-linux)
- [Debian 13 and Ubuntu 24.04](#debian-13-and-ubuntu-2404)
- [Options](#options)
- [What install.sh does](#what-installsh-does)
- [After the install](#after-the-install)
- [Router and TLS](#router-and-tls)
- [Deploys](#deploys)
- [gVisor](#gvisor)
- [Host firewall](#host-firewall)
- [Hermes and Open WebUI (MCP)](#hermes-and-open-webui-mcp)
- [Trying it on a fresh VM](#trying-it-on-a-fresh-vm)

## Before you start

You need:

- **The host:** 2 CPUs and 4 GB RAM or more (each agent session and each deployed app is a
  container), 20 GB disk or more, root via `sudo`, and a console (libvirt, IPMI, your cloud's
  web console) for the first time you enable the host firewall.
- **An OpenRouter API key** for the agents' and the reviewer's models. Set a spending limit on
  the key itself (in OpenRouter); skyard has none of its own.
- **For deploys:** a domain for your apps (`app_domain`, e.g. `apps.example.com`) with a
  wildcard DNS record `*.apps.example.com` pointing at the host, or at an edge proxy in front of
  it. Apps live at `<project>.<app_domain>`, `staging.<project>.<app_domain>` and
  `<session>.<project>.<app_domain>`.

Optional, each on its own; without them you work at the host over SSH:

| | for | set up |
|---|---|---|
| ntfy | approval requests on your phone, answered with a code | [Deploys](#deploys), step 5 |
| Hermes | an agent in Telegram that drives skyard for you | [Hermes and Open WebUI](#hermes-and-open-webui-mcp) |
| Open WebUI | a web chat that drives skyard with the same MCP tools | [docs/mcp.md](mcp.md) |
| Tailscale | `skyard share` (a dev server for someone else), SSH without an open port | tailscale.com |
| GitHub | mirror projects, pull requests instead of local merges | a token in `/etc/skyard/secrets/github.env`, `[github]` in a project's `project.toml` |

## Arch Linux

```zsh
sudo pacman -S --needed git base-devel        # base-devel: makepkg builds the gVisor package
git clone <this repo> ~/skyard && cd ~/skyard
sudo install -d /etc/skyard
sudo cp install.conf.example /etc/skyard/install.conf
sudoedit /etc/skyard/install.conf             # each setting has a comment
sudo ./install.sh
```

- Packages come from pacman: `git python docker docker-compose nftables iptables-nft sudo
  openssh e2fsprogs curl`. If `iptables` (legacy) is installed, pacman asks to replace it with
  `iptables-nft`; say yes.
- gVisor is built from `packaging/gvisor` as the user who called `sudo` (`makepkg`) and
  installed as `gvisor-local`, because the AUR packages lack its sidecar binaries
  ([gVisor](#gvisor)). Remove an AUR gVisor package first.
- Updates: `git pull && sudo ./update.sh` ([Updating in the README](../README.md#updating)).
  When `packaging/gvisor/PKGBUILD` changed, `update.sh` says so; rebuild with `makepkg -si`.

## Debian 13 and Ubuntu 24.04

```sh
sudo apt update && sudo apt install -y git
git clone <this repo> ~/skyard && cd ~/skyard
sudo install -d /etc/skyard
sudo cp install.conf.example /etc/skyard/install.conf
sudoedit /etc/skyard/install.conf             # each setting has a comment
sudo ./install.sh
```

- Packages come from apt: `git python3 docker.io nftables iptables sudo openssh-server
  e2fsprogs curl`, plus `docker-compose-v2` (Ubuntu) or `docker-compose` (Debian).
- **Docker 25 or newer** is needed (containers on several networks at once); Debian 13 and
  Ubuntu 24.04 ship that. If you installed Docker from Docker's own repository (`docker-ce`),
  `install.sh` uses it as it is.
- **gVisor** comes from gVisor's apt repository (`https://storage.googleapis.com/gvisor/releases`,
  signed with `https://gvisor.dev/archive.key`): the package `runsc`, updated by
  `apt upgrade` like everything else. Its key decides what becomes the sandbox of everything,
  so `install.sh` checks its fingerprint against the one pinned in the script
  (`GVISOR_KEY_FPR`) and stops if it differs. `SKYARD_GVISOR_KEY_FPR=<fingerprint>` overrides
  the pin, for a key you checked yourself.
- **ufw / firewalld:** skyard doesn't need them. If one is active, it filters as well as
  `host.nft`, so it has to allow the same (SSH, and 80/443 for a router with TLS).
- **AppArmor** (on by default on Ubuntu) works with gVisor and Docker as it is.
- Updates: `git pull && sudo ./update.sh`; gVisor updates come with `apt upgrade`.

## Options

`install.sh` reads `/etc/skyard/install.conf`, a root-owned shell-style file. Copy
`install.conf.example` from the repo there and edit it; the example comments every setting.
`install.sh` fails if the file is missing or incomplete. An environment variable set on the
command overrides the file for that run (e.g. `sudo SKYARD_ROUTER=caddy ./install.sh`).

| Variable | Default | What |
|---|---|---|
| `SKYARD_ADMIN` | the user who called `sudo` | users who may run `skyard` without a password (space-separated) |
| `SKYARD_APP_DOMAIN` | – | sets `[deploy] app_domain` (only if it isn't set yet) |
| `SKYARD_ROUTER` | – | `caddy`: set up the router ([Router and TLS](#router-and-tls)) |
| `SKYARD_TLS_EMAIL` | – | the router gets its own Let's Encrypt certificates (needs `SKYARD_ROUTER=caddy`) |
| `SKYARD_EDGE_IP` | `127.0.0.1` | the edge proxy in front, which the router trusts (and `host.nft` lets in on 8080) |
| `SKYARD_VPN_IF` | `tailscale0` | the VPN interface the host firewall trusts (`host.nft` `VPN`) |
| `SKYARD_ROUTER_DIR` | – | an existing router's directory: creates its `caddy/skyard/` |
| `SKYARD_HERMES` | `1` if the user `hermes` exists, else `0` | set up the legacy `hermes` SSH link |
| `SKYARD_HERMES_PUBKEY` | – | Hermes' legacy SSH public key, tied to `skyard-gate` |
| `SKYARD_HERMES_NET` | `172.31.0.0/24` | legacy Hermes SSH compose network (allowed to SSH into `skyard-gate`) |
| `SKYARD_AGENT_SUBNET` | `172.30.0.0/24` | subnet of the coding agents' network (`skyard-net`) |
| `SKYARD_GVISOR` | `1` | `0`: no gVisor, containers run with Docker's default `runc` (weaker isolation) |
| `SKYARD_HOST_FIREWALL` | `0` | `1`: also enable the nftables host firewall (check `host.nft` first) |
| `SKYARD_GVISOR_KEY_FPR` | pinned fingerprint | override gVisor's apt signing key fingerprint |

## What install.sh does

1. installs missing packages (above) and checks Python 3.11+ and Docker 25+
2. installs gVisor and registers it with Docker as the runtime `runsc` (the default stays `runc`)
3. copies the CLI, gate and MCP server to `/opt/skyard` and runs `skyard setup`: directories,
   the `skyard` git group, a commented `/etc/skyard/skyard.toml` with every key, the secrets
   directory
4. creates `skyard-net` (the agents' bridge `br-skyard`, no traffic between containers) and
   the internal `skyard-mcp` network (`br-skyard-mcp`, `172.31.1.0/24`)
5. installs and enables `skyard-firewall.service`, `skyard-autodeploy.timer` and
   `skyard-approvals.service`; installs `host-firewall.service` but doesn't enable it;
   installs `skyard-mcp.service` and enables it only if `/etc/skyard/secrets/mcp.env` exists
6. creates the `skyard-mcp` user, writes `/etc/sudoers.d/skyard` for the admins (and `hermes`)
   and the gate-only `skyard-mcp` line, and shell completions
7. with `SKYARD_HERMES=1`: the legacy `hermes` user and its SSH key tied to `skyard-gate`
8. with `SKYARD_ROUTER=caddy`: the router; with `SKYARD_ROUTER_DIR`: `caddy/skyard/` in yours
9. installs `/etc/nftables.d/host.nft` with your LAN, VPN and edge addresses filled in (not enabled)

## After the install

```zsh
sudoedit /etc/skyard/secrets/openrouter.env     # OPENROUTER_API_KEY=sk-or-...   (chmod 600)
sudoedit /etc/skyard/skyard.toml                # [agent] model and [review] model, two different ones
skyard doctor                                   # lists what's missing; "All good." when done
skyard init myapp --empty                       # or: --from <path or git URL>
skyard run myapp -p "A small Flask app that shows a todo list"
```

Then [Deploys](#deploys) for apps, and the [host firewall](#host-firewall) once SSH works the
way you want.

## Router and TLS

Deployed apps are reached through a Caddy router on the host: skyard writes one site file per
deployment into its `caddy/skyard/` and reloads it. Apps' sites answer on port **8080, plain
HTTP**; TLS comes from one of two places.

**The router itself** (`SKYARD_ROUTER=caddy SKYARD_TLS_EMAIL=you@example.com`). It listens on 80
and 443 too, and gets a Let's Encrypt certificate for each app name the first time it is asked
for: on demand, and only for names that have a site (it asks its own `/_router/tls-allowed`
first, so nobody can make it fetch certificates for random names). Ports 80 and 443 must reach
the host from the internet; on a fresh install `host.nft` already has them open.

**An edge proxy in front** (`SKYARD_ROUTER=caddy`, no `SKYARD_TLS_EMAIL`): something else (a
reverse proxy on another machine, your router, a VPS) terminates TLS for `*.<app_domain>` and
forwards to `<host>:8080`. `SKYARD_EDGE_IP` is its address: the router trusts its
`X-Forwarded-*` headers, and `host.nft` lets it in on 8080. If the edge uses on-demand TLS, its
`ask` URL is `http://<host>:8080/_router/tls-allowed`.

The router lives in `/var/lib/docker/compose/router` (skyard's default `router_dir`, service
`router`), made from `caddy/compose.yml` and `caddy/Caddyfile`:

```
/var/lib/docker/compose/router/
  compose.yml, .env          # .env: SKYARD_EDGE_IP
  caddy/Caddyfile            # snippets proxy, files, spa; the :8080 default site
  caddy/manual/              # your own sites, by hand
  caddy/skyard/              # written by skyard, one file per deployment
  caddy/tls/                 # global + sites: only with SKYARD_TLS_EMAIL
```

Your own sites can go into `caddy/manual/` (e.g. `http://blog.example.com:8080 { import files
/srv/caddy/blog }`); skyard refuses app domains that a manual site already uses.

**An existing Caddy** instead: point skyard at it in `[deploy]` of `skyard.toml` (`router_dir`,
`router_service`: the compose directory and service), make it import `caddy/skyard/*`, serve
port 8080 with `network_mode: host` and mount `/srv/skyard/releases` read-only. `caddy/` in this
repo is the working example.

## Deploys

1. **Router:** above.
2. **Settings:** `[deploy] app_domain` in `/etc/skyard/skyard.toml` (`SKYARD_APP_DOMAIN` sets it).
3. **DNS:** `*.<app_domain>` to the host (router with TLS) or to the edge.
4. **Logins:** `skyard staging-login` sets the shared login for staging and previews (they're
   never public). `skyard auth <project> prod add <user>` gives an app its own logins.
5. **Approvals:** `skyard otp-setup` connects your authenticator app (any TOTP app: Aegis, 2FAS,
   Google Authenticator, 1Password, …); with `qrencode` installed (`pacman -S qrencode`,
   `apt install qrencode`) it shows a QR code, otherwise you type the key it prints. Prod
   deploys, merges over Hermes and a few host commands then need a code. For requests on your
   phone, set up ntfy:
   - a user for skyard (e.g. `skyard`), its token as `NTFY_TOKEN=…` in
     `/etc/skyard/secrets/ntfy.env`
   - read and write on the topic `skyard-approvals` for that user and your phone's user, and
     nobody else anything (`auth-default-access: deny-all`)
   - your phone subscribed to the topic; the message cache on disk (`cache-file`), so no reply
     is lost when ntfy restarts

   `skyard notify-test` sends a test push; `skyard doctor` checks the access rights. Without
   ntfy, approve at the host: `skyard approve <request> <code>`.
6. **Variables:** `skyard env <project> staging|prod set VAR`.

Then `skyard deploy-setup <project>` has an agent write the project's `deploy.toml` (README,
"Deploying apps").

## gVisor

skyard's containers (agents, builds, apps, databases) run under gVisor by default
(`[agent] runtime = "runsc"`), so even a Linux kernel bug doesn't lead out of them.

- **Debian/Ubuntu:** `runsc` from gVisor's apt repository.
- **Arch:** there's no gVisor in Arch's repos, and the AUR packages (`gvisor`, `gvisor-bin`,
  `gvisor-git`) install only `runsc`: since late 2026 it also needs its sidecar binaries in
  `/usr/bin/gvisor-bin/`, and without them no container starts. So the repo has its own package,
  `gvisor-local`, built from the official release archive with its checksum. By hand:

  ```zsh
  cd ~/skyard/packaging/gvisor && makepkg -si     # as your user
  ```

  A new release means a new `pkgver` and checksum in the PKGBUILD (see its header); `update.sh`
  tells you when it changed.

Either way, then:

```zsh
sudo runsc install && sudo systemctl restart docker   # registers runsc; the default stays runc
sudo runsc --network=none do dmesg | head -3          # "Starting gVisor..."
```

`skyard doctor` checks that Docker knows `runsc` and that it starts. `skyard deployments` shows the
runtime each deployment's containers actually run with (`runsc -> runc` after a config change,
until it's redeployed).

- **A toolchain that doesn't work under gVisor:** `[agent] runtime = "runc"` in that project's
  `project.toml`; its agents, builds and apps then use Docker's default runtime.
- **Name resolution:** gVisor can't reach Docker's embedded DNS (`127.0.0.11`), so skyard mounts
  its own `resolv.conf` into every container and gives an app's services fixed addresses with
  each other's names in `/etc/hosts` (`http://api:8000` keeps working).
- **Speed:** many small file operations (`npm install`, big git repos) are slower than with
  `runc`; most of an agent run is spent waiting on the model, so it rarely matters.

## Host firewall

`/etc/nftables.d/host.nft` drops everything inbound except:

- your VPN interface (`SKYARD_VPN_IF`, default `tailscale0`)
- the edge proxy on port 8080, or 80 and 443 for a router that does TLS
- Hermes' legacy SSH to the gate
- `skyard-mcp` on `172.31.1.1:8765` from `br-skyard-mcp` only (nothing else from that bridge)
- SSH from your network, if there's no VPN (`install.sh` uncomments that line when it finds no
  VPN interface, so you don't lock yourself out)

Check the defines at the top (`LAN`, `VPN`, `EDGE`; `install.sh` fills in `LAN`, `VPN` and `EDGE`) and
the commented lines, then enable it with a console at hand:

```zsh
sudo nft -c -f /etc/nftables.d/host.nft && sudo systemctl enable --now host-firewall
```

After later edits: `sudo nft -c -f /etc/nftables.d/host.nft && sudo systemctl reload
host-firewall`. skyard's own networks never reach the host, and no container reaches it over
IPv6; `sbin/firewall` (iptables) enforces the same independently, so either layer alone keeps
containers off the host. `skyard doctor` checks both.

## Hermes and Open WebUI (MCP)

Hermes and Open WebUI both drive skyard through the MCP server `skyard-mcp` (Streamable HTTP on
`172.31.1.1:8765`, usable as `http://skyard-mcp:8765/mcp` from the internal `skyard-mcp`
network). It runs unprivileged; its only sudo permission is `skyard-gate`, which validates
every command against the allowlist. Full setup, token creation/rotation and Open WebUI
instructions are in [docs/mcp.md](mcp.md).

`install.sh` (and migration `0012` on existing hosts) sets up:

- the `skyard-mcp` user and its home `/var/lib/skyard-mcp`, with sudo only for
  `/opt/skyard/bin/skyard-gate`
- the internal Docker network `skyard-mcp` (`172.31.1.0/24`, gateway `172.31.1.1`, bridge
  `br-skyard-mcp`, no traffic between containers)
- `systemd/skyard-mcp.service` (enabled only when `/etc/skyard/secrets/mcp.env` exists)
- `/opt/skyard/mcp/SKILL.md`, the shared skill for both clients
- the firewall rules allowing only `172.31.1.1:8765` from `br-skyard-mcp`

For Hermes, use `hermes/compose.yml` as a reference. What matters:

- `extra_hosts: skyard-host:host-gateway` and `skyard-mcp:172.31.1.1`
- the read-only mounts `/opt/skyard/hermes/bin:/opt/skyard/bin` and
  `/opt/skyard/mcp/SKILL.md:/opt/data/skills/skyard/SKILL.md`
- its own network with the bridge name `br-hermes`, plus the external `skyard-mcp` network
- the dashboard listens on `127.0.0.1:9119` by default; set `SKYARD_HERMES_DASHBOARD_BIND` to a
  VPN address or forward the port over SSH

Then add the MCP connection `http://skyard-mcp:8765/mcp` with the bearer token from
`/etc/skyard/secrets/mcp.env` (see [docs/mcp.md](mcp.md)). The old SSH forced-command link is
still present in this release; `SKYARD_HERMES`, `SKYARD_HERMES_PUBKEY` and `SKYARD_HERMES_NET`
are only for that legacy link and will be removed in the next breaking release.

For results in Telegram, create a webhook route `skyard-runs` in Hermes, and optionally
`skyard-deploys` for deploy events. Each route has its own secret. In `skyard.toml`:

```toml
[notify.runs]
url = "http://127.0.0.1:8644/webhooks/skyard-runs"
secret_file = "/etc/skyard/secrets/hermes-runs.secret"

[notify.deploys]             # optional: without it, deploy events go to the runs route
url = "http://127.0.0.1:8644/webhooks/skyard-deploys"
secret_file = "/etc/skyard/secrets/hermes-deploys.secret"
```

Approval results can get a third route, `[notify.approvals]`. Its payload has `title`,
`status`, `request`, `project` and `message` (the command's output), for example:

```
🔐 {title}: {status}

{message}
```

Then `skyard notify-test` tests each configured route.

## Trying it on a fresh VM

The Debian/Ubuntu path and the router's own TLS have been tested with fakes only so far. On a
throwaway VM with a public address and a test domain:

1. With `/etc/skyard/install.conf` set to `<test domain>`, `caddy` and `<you>`, `sudo ./install.sh`
   finishes without an error, and running it again changes nothing.
2. `docker version` shows 25+, `docker info | grep -i runsc` lists the runtime,
   `sudo runsc --network=none do true` works.
3. OpenRouter key and the two models in place, then `skyard doctor` (only warnings for what you
   left out on purpose: ntfy, GitHub, pinned images).
4. `cd /var/lib/docker/compose/router && docker compose exec router caddy validate --config
   /etc/caddy/Caddyfile` is valid; `curl -sI http://<host>:8080/` answers "Unknown site" (404).
5. `skyard staging-login`, `skyard otp-setup`, then `sudo tests/e2e.sh` all the way: it deploys
   staging and prod, so `https://staging.<project>.<test domain>` must get a certificate.
6. `curl -sI http://<any name>.<test domain>` redirects to https, and a name without a site gets
   no certificate (`curl https://nope.<test domain>` fails the TLS handshake).
7. Enable `host.nft` with a console open, then SSH in again from outside.
