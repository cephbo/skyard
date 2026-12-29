# skyard: core - Imports, locations, defaults and templates, small helpers, config, Docker basics.
# Part of the skyard CLI: bin/skyard loads lib/skyard/*.py in order into one namespace,
# so every part sees everything defined in the parts before it (and, at run time, after it).

import argparse
import base64
import contextlib
import datetime as dt
import difflib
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
import urllib.parse
import urllib.request

VERSION = "0.47.0"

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
    "review_model": "",                # required for reviews: [review] model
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
    "upstream": "",                    # per project: where the repo was imported from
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
    "postgres_image": "postgres:17-alpine",   # for apps with [postgres] in deploy.toml
    "public_build_prefixes": ["VITE_", "NEXT_PUBLIC_", "PUBLIC_", "REACT_APP_"],
    "staging_auth_file": f"{ETC}/secrets/staging-auth",
    # prod approvals
    "totp_file": f"{ETC}/secrets/totp.json",
    "approval_ntfy_url": "http://127.0.0.1:7884",
    "approval_ntfy_topic": "skyard-approvals",
    "approval_ntfy_env": f"{ETC}/secrets/ntfy.env",
    "approval_minutes": 15,
    "backup_keep": 5,
    "backup_copy_command": "",     # [backups] copy_command: after each backup, e.g. rsync to a NAS
    "watch_prod": True,            # [deploy] watch: notify when prod's health check fails
    "auto_fix": 0,                 # [agent] auto_fix: fix runs in a row after failed tests or a block
    "maintenance_days": 0,         # [maintenance] every_days: a maintenance run every N days (0: off)
    "maintenance_prompt": "",      # [maintenance] prompt: its task (default: update dependencies)
    "images_check_days": 7,            # look for newer images every N days, and tell Hermes (0: never)
    "doctor_disk_usage": False,        # doctor runs `docker system df` (slow on HDDs)
    "test_prod": True,                 # tests/e2e.sh: the prod steps
    "test_block_test": True,           # tests/e2e.sh: the reviewer must block a planted bad change
    "env_inherit": False,             # staging/previews use prod.env, with staging.env overrides
    "runtimes": {
        "python3.12": {"build": "python:3.12-slim", "run": "python:3.12-slim"},
        "python3.13": {"build": "python:3.13-slim", "run": "python:3.13-slim"},
        "node22": {"build": "node:22-slim", "run": "node:22-slim", "setup": "corepack"},
        "node24": {"build": "node:24-slim", "run": "node:24-slim", "setup": "corepack"},
        "go1.25": {"build": "golang:1.25-bookworm", "run": "debian:bookworm-slim"},
    },
}

GLOBAL_TEMPLATE = '''\
# Global settings for the skyard CLI, in sections. A project's project.toml
# (/etc/skyard/projects/<name>/project.toml) uses the same sections and overrides
# single keys; sections marked "global only" can't be set there. Unknown keys are
# errors. `skyard config <project>` shows what a project ends up with.

[agent]                      # the coding agent (pi) and its container
model = "deepseek/deepseek-v4.1-flash-1017"
provider = "openrouter"
image = "ghcr.io/hambn/pi-agent:ubuntu-browser"
runtime = "runsc"            # gVisor (packaging/gvisor); "runc" = Docker's default runtime
timeout_minutes = 60         # headless runs only
memory = "4g"
cpus = "2"
pids_limit = 512
shm_size = "1g"
# auto_fix = 0               # after failed tests or a blocking review: up to N fix runs in a row

[review]                     # an AI review must pass before merge and prod (--skip-review: code)
model = "z-ai/glm-5.3-flash" # required; ideally another model family than [agent] model
# enabled = false            # usually per project: skyard config <p> set review.enabled true

[egress]                     # usually per project
# mode = "open"              # "allowlist": agents reach only package registries, GitHub and allow
# allow = []                 # extra domains, e.g. ["api.stripe.com", ".example.org"]

[sessions]                   # interactive session containers, their dev server and editor
# dev_port = 3000            # the dev server listens on $PORT in the container
# dev_port_range = [30000, 30999]   # host ports for it (127.0.0.1), forwarded by the workstation
# dev_command = ""           # per project: started by --dev-server, listens on 0.0.0.0:$PORT
# detached_timeout_minutes = 1440   # left in tmux (ctrl+s d) and nobody back: stop it (0: never)
# tmux = true                # edit/shell/pi in tmux; false: never (or --no-tmux once)
# git_name = ""              # author of commits you make there; empty: from your ~/.gitconfig
# git_email = ""

[share]                      # skyard share: open a dev server to the VPN (global only)
# interface = "tailscale0"   # must match sbin/firewall
# address = ""               # empty: from `tailscale status`
# host = ""                  # host name in shared URLs; empty: the MagicDNS name

[git]                        # commits the CLI makes (merges, reverts)
name = "skyard"
email = "skyard@localhost"
# branch = "main"            # usually set per project by skyard init

[deploy]                     # apps live at <project>.<app_domain>, staging.<project>..., <session>.<project>...
# app_domain = "app.example.com"            # global only
# router_dir = "/var/lib/docker/compose/router"   # global only
# router_service = "router"                 # global only
# port_range = [20000, 29999]               # global only
# domain = ""                # project.toml only: prod at its own domain (skyard config <p> set deploy.domain)
# max_previews = 3
# auto_preview = true        # deploy a preview when a session gets new commits
# auto_staging = true        # deploy staging when main changes
# build_timeout_minutes = 20
# health_timeout_seconds = 90
# env_inherit = false        # staging/previews use prod.env, with staging.env overrides
# backup_keep = 5            # prod data backups kept per project
# watch = true               # notify when prod's health check fails (and when it's back)
# public_build_prefixes = ["VITE_", "NEXT_PUBLIC_", "PUBLIC_", "REACT_APP_"]

[backups]                    # global only
# copy_command = ""          # after each prod backup, e.g. "rsync -a {dir}/ nas:/backups/{project}/"

[maintenance]                # usually per project: skyard config <p> set maintenance.every_days 7
# every_days = 0             # a headless maintenance run in a new session every N days (0: off)
# prompt = ""                # its task; default: update the dependencies, fix what breaks, commit

[apps]                       # limits of deployed app containers
# memory = "1g"
# cpus = "1"
# pids_limit = 256
# postgres_image = "postgres:17-alpine"     # apps with [postgres] in deploy.toml (skyard images pin)

[approvals]                  # prod deploys and host commands wait for a code (global only)
# ntfy_url = "http://127.0.0.1:7884"
# ntfy_topic = "skyard-approvals"
# minutes = 15               # a request expires after this

[secrets]                    # every secret file skyard reads (global only)
llm = "/etc/skyard/secrets/openrouter.env"     # the model API key (OPENROUTER_API_KEY)
github = "/etc/skyard/secrets/github.env"      # for projects with a [github] section
# ntfy = "/etc/skyard/secrets/ntfy.env"
# totp = "/etc/skyard/secrets/totp.json"
# staging_auth = "/etc/skyard/secrets/staging-auth"

[network]                    # Docker networks and the proxies (global only, except llm_proxy)
# agents = "skyard-net"
# restricted = "skyard-restricted"          # agents of egress allowlist projects
# restricted_subnet = "172.30.1.0/24"
# apps_subnet_pool = "10.234.0.0/16"
dns = ["1.1.1.1", "9.9.9.9"]                # resolvers for agent containers
# llm_proxy = true           # agents reach the model through a proxy that holds the key
# llm_proxy_image = "caddy:2-alpine"
# egress_proxy_image = "python:3.13-alpine"

[images]                     # skyard images (global only)
# check_days = 7             # look for newer images every N days and tell Hermes; 0: never.
                             # Updating stays your step: skyard images pin --pull, then tests/e2e.sh

[test]                       # tests/e2e.sh (global only)
# prod = true                # the prod steps, approved with your authenticator code (--no-prod)
# block_test = true          # plant an obviously bad change; the reviewer must block it (--no-block-test)

[doctor]                     # skyard doctor checks (global only)
# disk_usage = false         # docker system df: Docker's images, containers and volumes
                             # (slow on HDDs)

# Runtimes deploy.toml may choose (defaults built in):
# [runtimes."python3.12"]
# build = "python:3.12-slim"
# run = "python:3.12-slim"

# Tell Hermes when a run or deploy ends: signed webhooks, one route per kind of event.
# Each route in Hermes has its own secret. Test with `skyard notify-test`.
# [notify.runs]
# url = "http://127.0.0.1:8644/webhooks/skyard-runs"
# secret_file = "/etc/skyard/secrets/hermes-runs.secret"
#
# [notify.deploys]           # optional: without it, deploy events go to the runs route
# url = "http://127.0.0.1:8644/webhooks/skyard-deploys"
# secret_file = "/etc/skyard/secrets/hermes-deploys.secret"
#
# [notify.approvals]         # optional: approval results (fields: title, status, request, message)
# url = "http://127.0.0.1:8644/webhooks/skyard-approvals"
# secret_file = "/etc/skyard/secrets/hermes-approvals.secret"
'''

PROJECT_TEMPLATE = '''\
# Project "{name}". Same sections as /etc/skyard/skyard.toml; set here what differs.
# Change keys with: skyard config {name} set <section.key> <value>

[git]
branch = {branch}
upstream = {upstream}        # where the repo was imported from (informational)

# [agent]
# model = "deepseek/deepseek-v4.1-flash-1017"
# timeout_minutes = 60
# runtime = "runc"           # if a toolchain doesn't work under gVisor

# [review]
# enabled = true

# GitHub mode: main lives on GitHub, agent branches become pull requests.
{github}
# merge_method = "merge"     # in [github]: or "squash", "rebase" (pull requests on GitHub)
'''

# --- Config layout: sections in skyard.toml and project.toml -----------------------------
# The files are in sections ([agent] model = ...); the code reads flat internal names
# (cfg["model"]). CONFIG_SCHEMA maps one to the other. Unknown keys are errors.
CONFIG_SCHEMA = {
    "agent": {"model": "model", "provider": "provider", "image": "image", "runtime": "runtime",
              "timeout_minutes": "timeout_minutes", "memory": "memory", "cpus": "cpus",
              "pids_limit": "pids_limit", "shm_size": "shm_size", "auto_fix": "auto_fix"},
    "review": {"enabled": "review", "model": "review_model"},
    "egress": {"mode": "egress", "allow": "egress_allow"},
    "sessions": {"dev_port": "dev_port", "dev_port_range": "dev_port_range", "dev_command": "dev_command",
                 "detached_timeout_minutes": "detached_timeout_minutes", "tmux": "editor_tmux",
                 "git_name": "editor_git_name", "git_email": "editor_git_email"},
    "share": {"interface": "share_interface", "address": "share_address", "host": "share_host"},
    "git": {"name": "git_name", "email": "git_email", "branch": "branch", "upstream": "upstream"},
    "deploy": {"app_domain": "app_domain", "domain": "domain", "router_dir": "router_dir",
               "router_service": "router_service", "port_range": "port_range", "max_previews": "max_previews",
               "auto_preview": "auto_preview", "auto_staging": "auto_staging",
               "build_timeout_minutes": "build_timeout_minutes", "health_timeout_seconds": "health_timeout_seconds",
               "env_inherit": "env_inherit", "backup_keep": "backup_keep", "watch": "watch_prod",
               "public_build_prefixes": "public_build_prefixes"},
    "backups": {"copy_command": "backup_copy_command"},
    "maintenance": {"every_days": "maintenance_days", "prompt": "maintenance_prompt"},
    "apps": {"memory": "app_memory", "cpus": "app_cpus", "pids_limit": "app_pids_limit",
             "postgres_image": "postgres_image"},
    "approvals": {"ntfy_url": "approval_ntfy_url", "ntfy_topic": "approval_ntfy_topic",
                  "minutes": "approval_minutes"},
    "secrets": {"llm": "env_file", "github": "github_env", "ntfy": "approval_ntfy_env", "totp": "totp_file",
                "staging_auth": "staging_auth_file"},
    "network": {"agents": "network", "restricted": "restricted_network", "restricted_subnet": "restricted_subnet",
                "apps_subnet_pool": "deploy_subnet_pool", "dns": "dns", "llm_proxy": "llm_proxy",
                "llm_proxy_image": "proxy_image", "egress_proxy_image": "egress_proxy_image"},
    "test": {"prod": "test_prod", "block_test": "test_block_test"},
    "images": {"check_days": "images_check_days"},
    "doctor": {"disk_usage": "doctor_disk_usage"},
}
CONFIG_TABLES = ("notify", "runtimes", "github")   # free-form tables, read as they are
CONFIG_KEY = {internal: f"{sec}.{key}" for sec, keys in CONFIG_SCHEMA.items() for key, internal in keys.items()}
GLOBAL_ONLY = ({f"{s}.{k}" for s in ("share", "approvals", "secrets", "test", "images", "backups", "doctor")
                for k in CONFIG_SCHEMA[s]}
               | {f"network.{k}" for k in CONFIG_SCHEMA["network"] if k != "llm_proxy"}
               | {"deploy.app_domain", "deploy.router_dir", "deploy.router_service", "deploy.port_range"})
PROJECT_ONLY = {"deploy.domain", "git.upstream"}


def _flat_key(key, value):
    """A key of the old flat layout? (review and egress were keys, now they're sections.)"""
    if key in CONFIG_TABLES:
        return False
    if key in CONFIG_SCHEMA:
        return not isinstance(value, dict)
    return key in DEFAULTS or not isinstance(value, dict)


def config_flatten(data, path, is_global):
    """A parsed config file in sections -> {internal name: value}. Dies on unknown keys,
    keys in the wrong file, values of the wrong type, and the old flat layout."""
    out = {}
    known = sorted(CONFIG_KEY.values())
    for sec, val in data.items():
        if sec in CONFIG_TABLES:
            if not isinstance(val, dict):
                die(f"{path}: {sec} is a table ([{sec}] ...)")
            out[sec] = val
            continue
        if _flat_key(sec, val):
            die(f"{path}: `{sec}` is from the flat layout of skyard 0.29 and earlier. Convert the file: "
                f"sudo /opt/skyard/bin/skyard setup (see CHANGELOG.md, 0.30)")
        if sec not in CONFIG_SCHEMA:
            if not isinstance(val, dict):
                die(f"{path}: `{sec}` is from the flat layout of skyard 0.29 and earlier. Convert the file: "
                    f"sudo /opt/skyard/bin/skyard setup (see CHANGELOG.md, 0.30)")
            near = difflib.get_close_matches(sec, list(CONFIG_SCHEMA) + list(CONFIG_TABLES), 1)
            die(f"{path}: unknown section [{sec}]" + (f" (did you mean [{near[0]}]?)" if near else ""))
        if not isinstance(val, dict):
            die(f"{path}: {sec} is a section ([{sec}] ...)")
        for key, v in val.items():
            name = f"{sec}.{key}"
            if key not in CONFIG_SCHEMA[sec]:
                near = difflib.get_close_matches(name, known, 1)
                die(f"{path}: unknown key {name}" + (f" (did you mean {near[0]}?)" if near else ""))
            if is_global and name in PROJECT_ONLY:
                die(f"{path}: {name} is set per project (project.toml), not in skyard.toml")
            if not is_global and name in GLOBAL_ONLY:
                die(f"{path}: {name} can only be set in skyard.toml")
            internal = CONFIG_SCHEMA[sec][key]
            if internal == "egress_allow":
                if not (isinstance(v, list) and all(isinstance(d, str) for d in v)):
                    die(f'{path}: {name} is a list of domains, e.g. ["api.stripe.com", ".example.org"]')
                v = ", ".join(d.strip().lower() for d in v if d.strip())
            else:
                want = type(DEFAULTS[internal])
                if want is bool and not isinstance(v, bool) or want is int and (isinstance(v, bool) or not isinstance(v, int)) \
                        or want in (str, list) and not isinstance(v, want):
                    die(f"{path}: {name} is {CONFIG_TYPE_NAMES[want]}, not {json.dumps(v)}")
            out[internal] = v
    return out


CONFIG_TYPE_NAMES = {bool: "true or false", int: "a whole number", str: "a string (in quotes)", list: "a list"}


def toml_value(value):
    """A value as TOML (strings, numbers, booleans and lists of them)."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, list):
        return "[" + ", ".join(toml_value(v) for v in value) + "]"
    return json.dumps(value)   # a JSON string is a valid TOML basic string


def _with_comment(new, line):
    """new, followed by the trailing comment of line (a `key = value  # comment` line, also a
    commented-out one) in the column it had. Finds where the old value really ends."""
    rest = line.split("=", 1)[1]
    for m in re.finditer(r"\s+#", rest):
        try:
            tomllib.loads("v = " + rest[:m.start()])
        except tomllib.TOMLDecodeError:
            continue
        comment = rest[m.start():].lstrip()
        col = len(line) - len(comment)
        return (new.ljust(col) if len(new) < col else new + "  ") + comment
    return new


def toml_set(text, section, key, value):
    """Set (value) or remove (None) key in [section] of a TOML text, keeping comments and
    everything else. A commented-out `# key = ...` line in the section is replaced; a missing
    section is added at the end. section is written as in its header (e.g. 'notify.runs')."""
    lines = text.splitlines()
    header = re.compile(r"^\s*\[\s*" + re.escape(section) + r"\s*\]\s*(#.*)?$")
    any_header = re.compile(r"^\s*\[")
    start = next((i for i, line in enumerate(lines) if header.match(line)), None)
    new = None if value is None else f"{key} = {toml_value(value)}"
    if start is None and new is not None:   # a commented-out header (as in the templates): use it
        commented_header = re.compile(r"^\s*#\s*(\[\s*" + re.escape(section) + r"\s*\].*)$")
        start = next((i for i, line in enumerate(lines) if commented_header.match(line)), None)
        if start is not None:
            lines[start] = commented_header.match(lines[start]).group(1)
    if start is None:
        if new is not None:
            while lines and not lines[-1].strip():
                lines.pop()
            lines += ["", f"[{section}]", new]
        return "\n".join(lines) + "\n"
    end = next((i for i in range(start + 1, len(lines)) if any_header.match(lines[i])), len(lines))
    active = re.compile(rf"^\s*{re.escape(key)}\s*=")
    commented = re.compile(rf"^\s*#\s*{re.escape(key)}\s*=")
    idx = next((i for i in range(start + 1, end) if active.match(lines[i])), None)
    if idx is not None:
        if new is None:
            del lines[idx]
        else:
            lines[idx] = _with_comment(new, lines[idx])
    elif new is not None:
        idx = next((i for i in range(start + 1, end) if commented.match(lines[i])), None)
        if idx is not None:
            lines[idx] = _with_comment(new, lines[idx])
        else:
            last = end
            while last > start + 1 and not lines[last - 1].strip():
                last -= 1
            lines.insert(last, new)
    return "\n".join(lines) + "\n"


def write_config_file(path, text, mode=0o600):
    """Write a config file in one step, after checking that it parses and passes the schema."""
    try:
        config_flatten(tomllib.loads(text), path, path == GLOBAL_CONFIG)
    except tomllib.TOMLDecodeError as e:
        die(f"refusing to write an invalid {path}: {e}")
    tmp = f"{path}.tmp-{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def migrate_config_file(path, is_global):
    """Convert a config file of the flat layout (0.29 and earlier) into sections. Returns a
    list of notes (empty if the file was in the new layout already). Keeps a backup."""
    if not os.path.exists(path):
        return []
    with open(path, "rb") as f:
        data = tomllib.load(f)
    flat = {k: v for k, v in data.items() if _flat_key(k, v)}
    if not flat:
        return []
    rename = {"approval_ntfy_url": "approvals.ntfy_url"}   # all others: CONFIG_KEY
    if is_global:
        text = GLOBAL_TEMPLATE
    else:
        text = PROJECT_TEMPLATE.format(name=os.path.basename(os.path.dirname(path)), branch='"main"',
                                       upstream='""', github='# [github]\n# repo = "owner/name"')
    notes, dropped = [], []
    for k, v in flat.items():
        name = rename.get(k) or CONFIG_KEY.get(k)
        if not name or (is_global and name in PROJECT_ONLY) or (not is_global and name in GLOBAL_ONLY):
            dropped.append(f"{k} = {toml_value(v)}")
            continue
        if k == "egress_allow" and isinstance(v, str):
            v = [d.strip().lower() for d in re.split(r"[,\s]+", v) if d.strip()]
        sec, key = name.split(".")
        text = toml_set(text, sec, key, v)
        notes.append(f"{k} -> {name}")
    for k, v in data.items():
        if k in flat:
            continue
        for sub, val in (v.items() if k in ("notify", "runtimes") and all(isinstance(x, dict) for x in v.values())
                         else [(None, v)]):
            sect = k if sub is None else f"{k}.{sub}" if re.fullmatch(r"[A-Za-z0-9_-]+", sub) else f'{k}."{sub}"'
            for kk, vv in val.items():
                text = toml_set(text, sect, kk, vv)
    if dropped:
        text += "\n# Not converted (unknown, or not allowed in this file):\n" + "".join(f"# {d}\n" for d in dropped)
        notes.append("not converted (left as comments): " + ", ".join(d.split(" =")[0] for d in dropped))
    backup = f"{path}.0.29.bak"
    if not os.path.exists(backup):
        shutil.copy2(path, backup)
    write_config_file(path, text, mode=stat.S_IMODE(os.stat(path).st_mode))
    return [f"{path}: converted to sections (backup: {backup})"] + [f"  {n}" for n in notes]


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


# --- Terminal output -------------------------------------------------------------------
# Much of what skyard prints comes from agents and apps: run results, logs, diffs, commit
# subjects, titles, audit details. An escape sequence in there could write your clipboard
# (OSC 52), retitle the window, move the cursor to hide lines or hang the terminal. So
# everything skyard writes to stdout and stderr passes this filter: plain colors (SGR) stay,
# every other escape sequence and control character (except newline and tab) goes.
_TERM_RE = re.compile(r"(?P<sgr>\x1b\[[0-9;]*m)"
                      r"|\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)?"
                      r"|[PX^_][^\x1b]*(?:\x1b\\)?|[ -~]?)"
                      r"|[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def terminal_safe(text):
    return _TERM_RE.sub(lambda m: m.group("sgr") or "", text)


class TerminalSafe:
    """A text stream that passes everything through terminal_safe (binary .buffer stays raw)."""
    def __init__(self, stream):
        self._stream = stream

    def write(self, text):
        return self._stream.write(terminal_safe(text))

    def __getattr__(self, name):
        return getattr(self._stream, name)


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
            try:
                with open(path, "rb") as f:
                    data = tomllib.load(f)
            except tomllib.TOMLDecodeError as e:
                die(f"{path}: {e}")
            flat = config_flatten(data, path, path == GLOBAL_CONFIG)
            runtimes = flat.pop("runtimes", None)
            cfg.update(flat)
            for rt, spec in (runtimes or {}).items():   # per runtime, key by key (e.g. a pinned build image)
                cfg["runtimes"][rt] = {**cfg["runtimes"].get(rt, {}), **spec}
    if not BRANCH_RE.match(str(cfg["branch"])):
        die(f"invalid branch name in config: {cfg['branch']!r}")
    return cfg


def check_name(name):
    if not NAME_RE.match(name):
        die("project names use lowercase letters, digits and dashes (max 40 chars)")


def project_exists(name):
    return bool(NAME_RE.match(name or "")) and os.path.isdir(gitdir(name)) and os.path.isdir(proj_etc(name))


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
