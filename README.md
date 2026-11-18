# skyard

Sandboxed coding agents in the cloud, and deploys of what they build.

skyard runs on one Linux host with Docker. Each project has a bare git repo as its source of
truth. Each session of a coding agent runs in its own locked-down container, on its own branch.
You work with it over SSH from your laptop, or through Hermes (Telegram) when you are on the
road. Whatever the agents build can be deployed behind a Caddy router: a preview per session,
staging for `main`, and prod after an approval code from your authenticator app.

- **Agents never get root on the host.** Containers run as uid 1000 with `--cap-drop=ALL` and
  `no-new-privileges`. They can reach the internet, but not the host or your private networks.
  Branches leave a workspace only as git bundles, which are checked before they are imported.
- **Hermes is limited to an allowlist.** Its SSH key is tied to `skyard-gate`, which allows a
  fixed set of commands. It cannot change settings, set secrets or approve prod deploys.
- **Everything is logged.** Every action goes to `/var/log/skyard/audit.jsonl` (append-only).

## Layout on the host

| Path | What |
|---|---|
| `/opt/skyard/bin/skyard` | the CLI (Python, standard library only); `/usr/local/bin/skyard` links to it |
| `/opt/skyard/bin/skyard-gate` | forced SSH command for Hermes |
| `/opt/skyard/sbin/firewall` | iptables rules for the containers (`skyard-firewall.service`) |
| `/opt/skyard/hermes/` | wrapper and skill, mounted read-only into the Hermes container |
| `/etc/skyard/skyard.toml` | global settings; `projects/<name>/` per project; `secrets/` |
| `/srv/skyard/{git,workspaces,releases,cache,backups}` | repos, agent workspaces, built releases |
| `/var/lib/skyard/` | runs, sessions, deployed instances, approvals |
| `/var/log/skyard/audit.jsonl` | audit log |
| Docker | network `skyard-net` (bridge `br-skyard`); containers, networks and volumes named `skyard-…`, labels `skyard.*` |

## This repo

```
bin/skyard, bin/skyard-gate      CLI and SSH gate
sbin/firewall                    container firewall (iptables)
systemd/                         skyard-firewall, skyard-autodeploy (timer), host-firewall
nftables/host.nft                host inbound policy (template, adjust before enabling)
hermes/skyard, hermes/SKILL.md   wrapper and skill for Hermes; hermes/compose.yml as an example
caddy/Caddyfile, caddy/compose.yml   router example (snippets: proxy, files, spa)
laptop/skyard                    wrapper for your laptop
install.sh                       set up a host from scratch (Arch Linux)
migrate-from-agents.sh           move an existing "agents" setup to skyard
tests/                           scenario scripts with a fake docker (tests/run.sh)
```

## Install from scratch (Arch Linux)

```zsh
git clone <this repo> ~/skyard && cd ~/skyard
sudo SKYARD_ADMIN=alice ./install.sh
```

`install.sh` is safe to re-run, and it never overwrites existing configs. It does the following:

- installs missing packages (git, python, docker, docker-compose, nftables, sudo, openssh)
- installs the files to `/opt/skyard` and runs `skyard setup` (directories, the `skyard` git
  group, `/etc/skyard/skyard.toml`)
- creates `skyard-net`, a bridge `br-skyard` with no traffic between containers
- enables `skyard-firewall.service` and `skyard-autodeploy.timer`
- writes `/etc/sudoers.d/skyard` for you and `hermes`
- creates the `hermes` user
- installs `host.nft`, but doesn't enable it

Options are environment variables, listed at the top of the script. Then:

1. **Model key:** put `OPENROUTER_API_KEY=…` into `/etc/skyard/secrets/openrouter.env` and run
   `chmod 600` on it.
2. **First project:** `skyard init myapp --from <path or git URL>`, then `skyard run myapp`
   (interactive) or `skyard run myapp -p "task"` (headless).
3. **Check:** `skyard doctor`.

### Host firewall

`/etc/nftables.d/host.nft` drops everything inbound except:
- your VPN interface
- the edge proxy on port 8080
- Hermes' SSH to the gate

Adjust the defines at the top (`LAN`, `VPN`, `EDGE`), then enable it:

```zsh
nft -c -f /etc/nftables.d/host.nft && systemctl enable --now host-firewall
```

Keep a console (libvirt or IPMI) at hand the first time. After later edits:
`nft -c -f /etc/nftables.d/host.nft && systemctl reload host-firewall`.

### Deploys (router, previews, staging, prod)

1. **Router.** Run Caddy with compose. `caddy/compose.yml` and `caddy/Caddyfile` are a working
   example: `network_mode: host`, port 8080, with `/srv/skyard/releases` mounted read-only. Create
   `caddy/skyard/` next to the Caddyfile; the CLI writes one file per deployed app there.
2. **Settings.** In `/etc/skyard/skyard.toml`, set `app_domain`, `router_dir` and
   `router_service`.
3. **Edge.** Your edge proxy terminates TLS and forwards `*.<app_domain>` to `<host>:8080`. For
   on-demand TLS, its `ask` URL is `http://<host>:8080/_router/tls-allowed`.
4. **Logins.** `skyard staging-login` sets the shared login for staging and previews. With
   `skyard auth <project> prod add <user>`, an app gets its own logins.
5. **Prod approvals.** `skyard otp-setup` connects your authenticator app. Put an ntfy token
   (`NTFY_TOKEN=…`) into `/etc/skyard/secrets/ntfy.env`, and subscribe your phone to the topic
   `skyard-approvals`.
6. **Variables.** Apps get their variables from `skyard env <project> staging|prod set VAR`.
   With `skyard env <project> inherit on`, staging and previews use the prod values, plus their
   own overrides.

The agents learn the `deploy.toml` format from their house rules, which skyard adds to every run.

### Hermes

Use `hermes/compose.yml` as a reference. What matters:
- `extra_hosts: skyard-host:host-gateway`
- the read-only mounts `/opt/skyard/hermes/bin:/opt/skyard/bin` and
  `/opt/skyard/hermes/skills/skyard:/opt/data/skills/skyard`
- its own network with the bridge name `br-hermes`

Create the SSH key inside Hermes, then hand the public key to `install.sh`:

```zsh
docker exec -u 10000 hermes sh -c 'mkdir -p /opt/data/.ssh && ssh-keygen -t ed25519 -N "" -f /opt/data/.ssh/skyard_ed25519'
sudo SKYARD_HERMES_PUBKEY="$(docker exec hermes cat /opt/data/.ssh/skyard_ed25519.pub)" ./install.sh
```

If sshd has an `AllowUsers` line, add `hermes` to it.

For results in Telegram, create a webhook route `skyard-runs` in Hermes, and optionally a second
one, `skyard-deploys`, for deploy events. Each route has its own secret. In `skyard.toml`:

```toml
[notify.runs]
url = "http://127.0.0.1:8644/webhooks/skyard-runs"
secret_file = "/etc/skyard/secrets/hermes-runs.secret"

[notify.deploys]             # optional: without it, deploy events go to the runs route
url = "http://127.0.0.1:8644/webhooks/skyard-deploys"
secret_file = "/etc/skyard/secrets/hermes-deploys.secret"
```

Then run `skyard notify-test`, which tests each configured route.

### Laptop

Copy `laptop/skyard` into your `PATH`. It runs `skyard` on the host over SSH (host `myserver`, or
`SKYARD_SSH`). It requests a terminal only when you're at one, so `cat task.md | skyard run myapp -p -`
works too.

## Migrating from "agents"

`migrate-from-agents.sh` renames an existing setup in place. It covers:
- the directories, configs and state files
- the git group, the sudo rule and Hermes' `authorized_keys`
- the network, the systemd units and the firewall chains
- `host.nft`, the router files, the Caddyfile and the router's compose file
- the apps' data volumes (copied; the old ones are kept)
- the running apps, started again under the new names
- Hermes' compose file and SSH key

```zsh
cd ~/skyard
sudo ./migrate-from-agents.sh            # dry run: checks, then lists every step
sudo ./migrate-from-agents.sh --apply    # migrate; apps are down for a few minutes
```

- Before you start, wait for running runs and deploys to finish; the script refuses otherwise.
- It backs up configs and state to `/root/skyard-migration-<time>.tar.gz` first.
- It stops at the first error. Fix the cause and run it again; finished steps are skipped.
- **Apps that fail to come back up** are listed at the end, and their old containers are kept.
  `docker start` on those containers brings back the old version.
- **The ntfy topic** stays `agents-approvals`, so your phone keeps working. The script pins it in
  `skyard.toml`.
- **Hermes' webhook routes** stay `pi-runs` and `pi-deploys`. Rename them whenever you like.

Afterwards:
- Replace your laptop wrapper with `laptop/skyard`.
- Remove the old data volumes once the apps look right (the script prints the command).

## Updating

```zsh
cd ~/skyard && git pull && sudo ./install.sh
```

The files in `/opt/skyard` are replaced; configs, secrets and state stay. If the router rendering
changed, run `skyard router-sync`.

## Everyday commands

```
skyard run <p> [-p task] [--session id]    start or resume a session
skyard runs / status / logs / wait         follow runs
skyard sessions / branches / diff / log    look at the work
skyard merge / rebase / revert / drop      act on it (GitHub mode: pull requests)
skyard deploy <p> staging|prod|<session>   deploy; prod asks for an approval code
skyard approve <request> <code>            approve prod with your authenticator
skyard apps / app-logs / rollback          deployed apps
skyard redeploy <p> <target>               restart the running release (host only, picks up new variables)
skyard env / auth / config                 variables, logins, settings
skyard doctor                              check the host
```

`skyard <command> --help` shows the details.

## Tests

```zsh
tests/run.sh
```

Scenario scripts that run the CLI against a fake `docker`. No root and no Docker needed. Each
script prints what happened (`tests/out/<name>.txt`), and a non-zero exit means it crashed.
