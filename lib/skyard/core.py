# skyard: core - Imports, locations, defaults and templates, small helpers, config, Docker basics.
# Part of the skyard CLI: bin/skyard loads lib/skyard/*.py in order into one namespace,
# so every part sees everything defined in the parts before it (and, at run time, after it).

import argparse
import base64
import contextlib
import datetime as dt
import fcntl
import getpass
import grp
import hashlib
import hmac
import http.client
import io
import ipaddress
import json
import os
import pwd
import re
import secrets
import shlex
import shutil
import signal
import socket
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import tomllib
from typing import Any, NoReturn
import urllib.error
import urllib.request

VERSION = "0.29.2"

# --- Locations (standard Linux layout, everything named "skyard") -----------
ETC = "/etc/skyard"
GLOBAL_CONFIG = f"{ETC}/skyard.toml"
PROJECTS_ETC = f"{ETC}/projects"
GIT_ROOT = "/srv/skyard/git"
WS_ROOT = "/srv/skyard/workspaces"
STATE = "/var/lib/skyard"
EDITOR_ROOT = f"{STATE}/editor"   # skyard edit: tools, and per workstation its config and plugins
RUNS_DIR = f"{STATE}/runs"
TMP_DIR = f"{STATE}/tmp"
AUDIT_LOG = "/var/log/skyard/audit.jsonl"

AGENT_UID = 1000          # user "sysadmin" inside the pi-agent image
AGENT_GID = 1000
GIT_GROUP = "skyard"      # members may fetch/push the bare repos

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
ID_RE = re.compile(r"^[0-9a-f]{8}$")
SHA_RE = re.compile(r"^[0-9a-f]{7,40}$")
BRANCH_RE = re.compile(r"^[A-Za-z0-9._/-]{1,100}$")

DEFAULTS = {
    "image": "ghcr.io/hambn/pi-agent:ubuntu-browser",
    "runtime": "runsc",                # gVisor; "runc" = Docker's default runtime
    "network": "skyard-net",
    "llm_proxy": True,               # agents reach the model API through a proxy holding the key
    "proxy_image": "caddy:2-alpine",   # the LLM proxy (Caddy)
    "egress": "open",                  # per project: "allowlist" limits agents to egress_allow
    "egress_allow": "",                # per project: extra domains for egress = "allowlist"
    "egress_proxy_image": "python:3.13-alpine",
    "restricted_network": "skyard-restricted",
    "restricted_subnet": "172.30.1.0/24",
    "review": False,                   # per project: an AI review before merge and prod
    "review_model": "",                # default: model
    "dns": ["1.1.1.1", "9.9.9.9"],
    "env_file": f"{ETC}/secrets/openrouter.env",
    "provider": "openrouter",
    "model": "deepseek/deepseek-v4.1-flash-1017",
    "timeout_minutes": 60,
    "memory": "4g",
    "cpus": "2",
    "pids_limit": 512,
    "shm_size": "1g",
    "dev_port": 3000,                  # dev servers in session containers listen here ($PORT)
    "dev_command": "",                 # starts the dev server (--dev-server); set by deploy-setup or you
    "detached_timeout_minutes": 1440,  # a session container left in tmux stops after this (0: never)
    "dev_port_range": [30000, 30999],  # host ports for them, one per session (127.0.0.1)
    "share_interface": "tailscale0",   # skyard share: the VPN interface (must match sbin/firewall)
    "share_address": "",               # its address; empty: from `tailscale status`
    "share_host": "",                  # host name in shared URLs; empty: the MagicDNS name
    "editor_tmux": True,               # skyard edit/shell start in tmux (--no-tmux bypasses it)
    "editor_git_name": "",             # author of your commits there; empty: from your ~/.gitconfig
    "editor_git_email": "",
    "git_name": "skyard",
    "git_email": "skyard@localhost",
    "branch": "main",
    "github_env": f"{ETC}/secrets/github.env",
    # deploys
    "app_domain": "",
    "domain": "",                      # per project (project.toml only): prod runs at this domain
    "router_dir": "/var/lib/docker/compose/router",
    "router_service": "router",
    "deploy_subnet_pool": "10.234.0.0/16",
    "port_range": [20000, 29999],
    "max_previews": 3,
    "auto_preview": True,
    "auto_staging": True,
    "build_timeout_minutes": 20,
    "health_timeout_seconds": 90,
    "app_memory": "1g",
    "app_cpus": "1",
    "app_pids_limit": 256,
    "public_build_prefixes": ["VITE_", "NEXT_PUBLIC_", "PUBLIC_", "REACT_APP_"],
    "staging_auth_file": f"{ETC}/secrets/staging-auth",
    # prod approvals
    "totp_file": f"{ETC}/secrets/totp.json",
    "approval_ntfy_url": "http://127.0.0.1:7884",
    "approval_ntfy_topic": "skyard-approvals",
    "approval_ntfy_env": f"{ETC}/secrets/ntfy.env",
    "approval_minutes": 15,
    "backup_keep": 5,
    "env_inherit": False,             # staging/previews use prod.env, with staging.env overrides
    "runtimes": {
        "python3.12": {"build": "python:3.12-slim", "run": "python:3.12-slim"},
        "python3.13": {"build": "python:3.13-slim", "run": "python:3.13-slim"},
        "node22": {"build": "node:22-slim", "run": "node:22-slim", "setup": "corepack"},
        "node24": {"build": "node:24-slim", "run": "node:24-slim", "setup": "corepack"},
        "go1.25": {"build": "golang:1.25-bookworm", "run": "debian:bookworm-slim"},
    },
}

GLOBAL_TEMPLATE = """\
# Global settings for the skyard CLI. Projects can override any key
# in /etc/skyard/projects/<name>/project.toml.

image = "ghcr.io/hambn/pi-agent:ubuntu-browser"
runtime = "runsc"           # gVisor (packaging/gvisor); "runc" = Docker's default runtime
network = "skyard-net"
dns = ["1.1.1.1", "9.9.9.9"]
env_file = "/etc/skyard/secrets/openrouter.env"

provider = "openrouter"
model = "deepseek/deepseek-v4.1-flash-1017"
# llm_proxy = true         # agents reach the model through a proxy that holds the key; they never see it

# Guards, usually set per project (skyard config <p> set ...):
# egress = "open"            # "allowlist": agents reach only package registries, GitHub and egress_allow
# egress_allow = ""          # extra domains, e.g. "api.stripe.com, .example.org"
# review = false             # true: an AI review must pass before merge and prod (--skip-review: code)
# review_model = ""          # default: model

timeout_minutes = 60        # headless runs only
memory = "4g"
cpus = "2"
pids_limit = 512
shm_size = "1g"

# Identity for merge and revert commits made by the CLI
git_name = "skyard"
git_email = "skyard@localhost"

# GitHub token for projects with a [github] section (never mounted into containers)
github_env = "/etc/skyard/secrets/github.env"

# Interactive sessions run in a session container. Its dev server listens on $PORT
# (dev_port) and is published on 127.0.0.1 with a port from dev_port_range, which the
# workstation wrapper forwards; `skyard share` also opens it to the VPN.
# dev_port = 3000
# dev_port_range = [30000, 30999]
# dev_command = ""           # per project: started by --dev-server, listens on 0.0.0.0:$PORT
# detached_timeout_minutes = 1440   # left in tmux (Ctrl-s d) and nobody back: stop it (0: never)
# share_address = ""         # empty: from `tailscale status`
# share_host = ""            # empty: the MagicDNS name
# editor_tmux = true         # skyard edit/shell start in tmux; false: never (or --no-tmux once)
# editor_git_name = ""       # author of commits you make there; empty: from your ~/.gitconfig
# editor_git_email = ""

# Deploys: apps live at <project>.<app_domain>, staging.<project>..., <session>.<project>...
# (a project's own `domain` in its project.toml moves only prod there: skyard config <p> set domain)
# app_domain = "app.example.com"
# router_dir = "/var/lib/docker/compose/router"
# max_previews = 3
# auto_preview = true          # deploy a preview when a session gets new commits (after a run, or when its container stops)
# auto_staging = true          # deploy staging when main changes
# [runtimes."python3.12"]      # runtimes deploy.toml may choose (defaults built in)
# build = "python:3.12-slim"
# run = "python:3.12-slim"

# Tell Hermes when a run or deploy ends: signed webhooks, one route per kind of event.
# Each route in Hermes has its own secret. Test with `skyard notify-test`.
# [notify.runs]
# url = "http://127.0.0.1:8644/webhooks/skyard-runs"
# secret_file = "/etc/skyard/secrets/hermes-runs.secret"
#
# [notify.deploys]             # optional: without it, deploy events go to the runs route
# url = "http://127.0.0.1:8644/webhooks/skyard-deploys"
# secret_file = "/etc/skyard/secrets/hermes-deploys.secret"
#
# [notify.approvals]           # optional: approval results (fields: title, status, request, message)
# url = "http://127.0.0.1:8644/webhooks/skyard-approvals"
# secret_file = "/etc/skyard/secrets/hermes-approvals.secret"
"""

PROJECT_TEMPLATE = """\
# Project "{name}". Any key from /etc/skyard/skyard.toml can be overridden here.

branch = {branch}
upstream = {upstream}       # where the repo was imported from (informational)

# model = "deepseek/deepseek-v4.1-flash-1017"
# timeout_minutes = 60
# memory = "4g"
# cpus = "2"
# runtime = "runc"          # if a toolchain doesn't work under gVisor

# GitHub mode: main lives on GitHub, agent branches become pull requests.
{github}
# merge_method = "merge"     # in [github]: or "squash", "rebase" (pull requests on GitHub)
"""

AGENTS_MD_TEMPLATE = """\
# House rules

- You work in /workspace on the git branch `{branch}`. Commit early and
  often with clear messages. Do not switch branches, and do not push.
- The latest `{base}` branch of the project is available as
  `upstream/{base}`. It is refreshed at the start of every run.
- You have internet access, but no access to docker, sudo, the host or
  other services. Do not try to work around this.
- If you need a decision or information from the user to continue, stop
  and start your final message with `BLOCKED: ` followed by your question.
- When you are done, end with a short summary: what you changed, and how
  to test it.
"""

DEV_RULES = """
## Dev server (interactive session)

The user opens the dev server of this container in their browser. It must listen on
0.0.0.0 and port $PORT ({port}). There is only this one port; a separate backend runs
on another port, and the dev server proxies /api to it.
{state}
- Run it only in the tmux session `dev`, never with `&` from your shell (your tool calls
  would wait for it or end it): `tmux new-session -d -s dev '<command> 2>&1 | tee /tmp/dev.log'`.
  Read /tmp/dev.log when something breaks; restart it with `tmux respawn-pane -k -t dev`.
- Tell the user when it runs, with its address on their computer: `$APP_URL`
  (never localhost:{port}, which is only inside this container).
"""

DEV_STATE_RUNNING = "- It is running now, started by skyard: `{command}`. Don't start a second one."
DEV_STATE_KNOWN = "- It is not running. When the user wants it: `{command}`."
DEV_STATE_NONE = "- It is not running, and the project has no dev command yet; find the usual one for its stack."

DEV_COMMAND_PROMPT = """

Finally, find the command that starts this app's dev server for live testing: the usual
one for its stack, installing dependencies on the way if needed (for example
`uv run ...`, or `npm install && npm run dev -- ...`). It must listen on 0.0.0.0 and on
port $PORT, and fit on one line. End your final message with exactly this line:
DEV_COMMAND: <the command>
"""

DEV_SHARE_RULE = """\
- Others may open it as {host}. If the dev server only answers requests for
  localhost, allow that name on the command line or through an environment
  variable (it is in $SKYARD_SHARE_HOST), not in committed config.
"""

DEPLOY_SETUP_PROMPT = """\
Make this project deployable with skyard.

1. Look at the project: which parts it has (frontend, backend API, workers),
   their language and framework, how each one is built and started, and which
   environment variables it reads.
2. Write deploy.toml in the repository root, following the deploy section of
   your house rules exactly: one service per part, a runtime from the allowed
   list, build and start commands, the output folder of static sites, a health
   path for HTTP services, and the /api convention when a frontend and an API
   share a domain.
3. Write .env.example in the repository root, listing every environment variable
   the app needs at runtime: one NAME= per line with a short comment above it,
   never with real values. Leave it out if the app reads no variables.
4. Change the app's code only where deploying requires it, for example listening
   on $PORT, reading settings from the environment, or building into the output
   folder. Keep these changes small and list each one in your summary.
5. Don't add Dockerfiles, CI workflows or other deployment files: skyard only
   reads deploy.toml.
6. Commit with a message starting with "Add deploy.toml".

If the code leaves something open that matters for deploying (for example which
of two apps is the real one, or a service that needs a database skyard cannot
provide), stop with BLOCKED instead of guessing.
"""

DEPLOY_REFRESH_PROMPT = """\
Check that deploy.toml still matches this project, and update it if not.

Compare it with the code: new or removed parts (frontend, API, workers), changed
build or start commands, ports, output folders and health paths, and runtimes.
Follow the deploy section of your house rules exactly. Also bring .env.example up
to date with every environment variable the app reads at runtime (names and a
short comment, never real values).

Change the app's code only where deploying requires it, and list each such change
in your summary. If nothing needs to change, say so and make no commit. Otherwise
commit with a message starting with "Update deploy.toml".
If the code leaves something open that matters for deploying, stop with BLOCKED.
"""

REBASE_PROMPT = (
    "Rebase your branch onto upstream/{base}: run `git rebase upstream/{base}`, "
    "resolve all conflicts so that both sides' intentions are kept, run the "
    "tests if the project has any, and make sure everything is committed. "
    "If a conflict needs a decision from the user, stop with BLOCKED."
)


# --- Small helpers -----------------------------------------------------------

def die(msg, code=1) -> NoReturn:
    print(f"skyard: {msg}", file=sys.stderr)
    sys.exit(code)


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def local_time(iso):
    """'2026-11-20 17:52' in the server's time zone, for lists and default titles."""
    try:
        return dt.datetime.fromisoformat(iso).astimezone().strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError):
        return "?"


def actor():
    # SKYARD_ACTOR: set by skyard itself (as root) when it carries out an approved request.
    # sudo resets the environment, so a caller can't pass it in.
    if os.geteuid() == 0 and os.environ.get("SKYARD_ACTOR"):
        return os.environ["SKYARD_ACTOR"]
    return os.environ.get("SUDO_USER") or pwd.getpwuid(os.getuid()).pw_name


def require_root():
    if os.geteuid() != 0:
        die("run this with sudo")


def audit(action, **details):
    entry = {"ts": now(), "actor": actor(), "action": action, **details}
    new = not os.path.exists(AUDIT_LOG)
    os.makedirs(os.path.dirname(AUDIT_LOG), mode=0o700, exist_ok=True)
    with open(AUDIT_LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    if new:
        os.chmod(AUDIT_LOG, 0o600)
        # Append-only where the filesystem supports it.
        subprocess.run(["chattr", "+a", AUDIT_LOG],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def write_json(path, data, mode=0o600):
    tmp = f"{path}.tmp-{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def toml_str(value):
    return json.dumps(value)  # a JSON string is a valid TOML basic string


def git(gitdir, *args, check=True, env=None):
    """Run git in a trusted bare repo, with hooks disabled."""
    cmd = ["git", "-c", f"safe.directory={gitdir}", "-c", "core.hooksPath=/dev/null",
           "--git-dir", gitdir, *args]
    r = subprocess.run(cmd, capture_output=True, text=True, env=env)
    if check and r.returncode != 0:
        die(f"git {' '.join(args[:2])} failed: {r.stderr.strip()}")
    return r


def git_identity_env(cfg):
    env = dict(os.environ)
    env.update({
        "GIT_AUTHOR_NAME": cfg["git_name"], "GIT_AUTHOR_EMAIL": cfg["git_email"],
        "GIT_COMMITTER_NAME": cfg["git_name"], "GIT_COMMITTER_EMAIL": cfg["git_email"],
    })
    return env


def lchown_tree(path, uid, gid):
    """Chown a tree without following symlinks. Only use on trees we just created."""
    os.lchown(path, uid, gid)
    for root, dirs, files in os.walk(path):
        for name in dirs + files:
            os.lchown(os.path.join(root, name), uid, gid)


def remove_path(path):
    """Remove a file, symlink or directory without following symlinks."""
    if os.path.islink(path) or not os.path.isdir(path):
        os.unlink(path)
    else:
        shutil.rmtree(path)


# --- Paths and config --------------------------------------------------------

def gitdir(name):
    return f"{GIT_ROOT}/{name}.git"


def proj_etc(name):
    return f"{PROJECTS_ETC}/{name}"


def ws_dir(name, session):
    return f"{WS_ROOT}/{name}/{session}"


def sess_dir(name, session):
    return f"{STATE}/{name}/sessions/{session}"


def load_config(name=None):
    cfg = dict(DEFAULTS)
    cfg["runtimes"] = dict(DEFAULTS["runtimes"])
    for path in [GLOBAL_CONFIG] + ([f"{proj_etc(name)}/project.toml"] if name else []):
        if os.path.exists(path):
            with open(path, "rb") as f:
                data = tomllib.load(f)
            runtimes = data.pop("runtimes", None)
            if path == GLOBAL_CONFIG:
                data.pop("domain", None)   # a project's own domain, only in its project.toml
            cfg.update(data)
            if runtimes:
                cfg["runtimes"].update(runtimes)
    if not BRANCH_RE.match(str(cfg["branch"])):
        die(f"invalid branch name in config: {cfg['branch']!r}")
    return cfg


def check_name(name):
    if not NAME_RE.match(name):
        die("project names use lowercase letters, digits and dashes (max 40 chars)")


def require_project(name):
    check_name(name)
    if not os.path.isdir(gitdir(name)) or not os.path.isdir(proj_etc(name)):
        die(f"unknown project '{name}' (see: skyard projects)")


def require_session(name, session):
    if not ID_RE.match(session):
        die("session IDs are 8 hex characters")
    meta = read_json(f"{sess_dir(name, session)}/meta.json")
    if meta is None:
        die(f"unknown session '{session}' in project '{name}' (see: skyard sessions {name})")
    return meta


def _flock(path, mode):
    """Non-blocking flock on path. Returns the fd (kept open) or None if busy."""
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, mode | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return None
    return fd


@contextlib.contextmanager
def session_gate(name, session):
    """Serializes taking and giving back session locks, and starting and stopping the session
    container, so whoever leaves last never races with someone arriving."""
    fd = os.open(f"{sess_dir(name, session)}/gate", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def lock_session(name, session):
    """Exclusive, non-blocking lock (headless runs, rebase, drop, prune). Returns the fd (kept
    open) or None if busy: another run, or anyone attached to the session container (they
    hold it shared)."""
    with session_gate(name, session):
        fd = _flock(f"{sess_dir(name, session)}/lock", fcntl.LOCK_EX)
        if fd is not None and container_running(session_container(name, session)):
            os.close(fd)   # left in tmux: nobody attached, but the session is in use
            return None
        return fd


# --- Docker ------------------------------------------------------------------

def docker_base(cfg, network, name=None, labels=None):
    args = ["docker", "run", "--rm"]
    if name:
        args += ["--name", name]
    args += [
        "--runtime", cfg["runtime"],
        "--network", network,
        "--cap-drop=ALL",
        "--security-opt", "no-new-privileges",
        "--pids-limit", str(cfg["pids_limit"]),
        "--memory", str(cfg["memory"]),
        "--cpus", str(cfg["cpus"]),
        "--shm-size", str(cfg["shm_size"]),
    ]
    for k, v in (labels or {}).items():
        args += ["--label", f"skyard.{k}={v}"]
    return args


def resolv_conf(cfg):
    """-v args that give a container a resolv.conf with the configured DNS servers.

    On a user-defined network Docker points /etc/resolv.conf at its embedded DNS server
    (127.0.0.11), which gVisor's network stack can't reach, so no name resolves at all; --dns
    alone doesn't change that. Mounting our own file works with gVisor and runc alike."""
    text = "".join(f"nameserver {d}\n" for d in cfg["dns"]) + "options edns0 trust-ad\n"
    path = f"{STATE}/resolv-{hashlib.sha256(text.encode()).hexdigest()[:12]}.conf"
    if not os.path.isfile(path):
        os.makedirs(STATE, exist_ok=True)
        tmp = f"{path}.{os.getpid()}"
        with open(tmp, "w") as f:
            f.write(text)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    return ["-v", f"{path}:/etc/resolv.conf:ro"]


def sandbox_sh(cfg, workspace, script, mounts=(), timeout=300):
    """Run a shell script inside a throwaway container without network.

    Used for every git operation that touches an agent's workspace, so that
    agent-controlled git config or hooks never run on the host.
    """
    args = docker_base(cfg, "none", labels={"helper": "1"})
    args += ["-v", f"{workspace}:/workspace", "-w", "/workspace"]
    for m in mounts:
        args += ["-v", m]
    args += ["--entrypoint", "sh", cfg["image"], "-c", script]
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(args, 124, "", "helper timed out")
