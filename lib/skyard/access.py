# skyard: access - Agent containers' mounts and network access: the LLM proxy, the egress allowlist.
# Part of the skyard CLI: bin/skyard loads lib/skyard/*.py in order into one namespace,
# so every part sees everything defined in the parts before it (and, at run time, after it).

# --- Session containers ------------------------------------------------------
# An interactive session runs in one long-lived container. pi (skyard run), Neovim
# (skyard edit) and shells (skyard shell) are processes in it, started with docker exec, so
# they share the files and the dev server. Whoever arrives first starts it; whoever leaves
# last stops it. Each attached process holds the session lock shared, so headless runs,
# rebase and drop see the session as busy.

def session_container(name, session):
    return f"skyard-sess-{name}-{session}"


def container_running(cname):
    r = subprocess.run(["docker", "inspect", "--format", "{{.State.Running}}", cname],
                       capture_output=True, text=True)
    return r.returncode == 0 and r.stdout.strip() == "true"


def running_session_boxes(name=None):
    """Running session containers: [{project, session, container, dev_port}]."""
    flt = ["--filter", "label=skyard.sessionbox=1"] + (["--filter", f"label=skyard.project={name}"] if name else [])
    r = subprocess.run(["docker", "ps", *flt, "--format",
                        '{{.Names}} {{.Label "skyard.project"}} {{.Label "skyard.session"}} {{.Label "skyard.dev_port"}}'],
                       capture_output=True, text=True)
    out = []
    for line in r.stdout.splitlines():
        parts = line.split()
        if len(parts) == 4:
            out.append({"container": parts[0], "project": parts[1], "session": parts[2],
                        "dev_port": int(parts[3]) if parts[3].isdigit() else None})
    return out


def session_volumes(cfg, name, session):
    """Mounts and environment of an agent container (headless run or session container)."""
    if not os.path.isfile(cfg["env_file"]):
        die(f"missing secrets file {cfg['env_file']}")
    return resolv_conf(cfg) + ["-v", f"{ws_dir(name, session)}:/workspace",
                   "-v", f"{sess_dir(name, session)}/pi:/pi",
                   "-w", "/workspace",
                   "-e", "PI_CODING_AGENT_DIR=/pi"] + agent_access(cfg, name, f"{sess_dir(name, session)}/pi")


# --- Agent network access: the LLM proxy and the egress allowlist -----------------------
# The model API key never enters an agent container. A small Caddy container (LLM_PROXY) on
# the agents' networks holds it and adds it to every request; agents get a dummy key and, in
# pi's models.json, the proxy as the provider's address. A prompt-injected agent or a poisoned
# package can then use the model through the proxy, but can't take the key elsewhere.
#
# With egress = "allowlist" (per project), agent containers run on RESTRICTED_NET, where the
# firewall lets them reach only the two proxies: the LLM proxy, and EGRESS_PROXY, an HTTP
# CONNECT proxy that allows the domains in that project's list (package registries, GitHub,
# and egress_allow). Each project has its own token in the proxy URL, so lists stay apart.

LLM_PROXY, LLM_PROXY_PORT = "skyard-llm-proxy", 8080
EGRESS_PROXY, EGRESS_PROXY_PORT = "skyard-egress-proxy", 3128
ALLOW_CHAIN = "SKYARD-ALLOW"     # sbin/firewall jumps here first; skyard fills it
AGENTS_IF, RESTRICTED_IF = "br-skyard", "br-skyard-r"
LLM_UPSTREAMS = {"openrouter": "openrouter.ai"}
LLM_PROXY_PATHS = "/api/v1/chat/* /api/v1/completions* /api/v1/responses* /api/v1/messages* /api/v1/models* /api/v1/generation*"
EGRESS_DEFAULT = ["registry.npmjs.org", "registry.yarnpkg.com", "repo.yarnpkg.com", "nodejs.org",
                  "pypi.org", "files.pythonhosted.org", "proxy.golang.org", "sum.golang.org",
                  "github.com", "codeload.github.com", ".githubusercontent.com"]
EGRESS_RE = re.compile(r"^(\*\.|\.)?[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$")


def llm_proxy_caddyfile(cfg):
    up = LLM_UPSTREAMS[cfg["provider"]]
    return f"""# skyard: the LLM proxy. Agents send requests here with a dummy key; this adds the real one.
{{
	admin off
	auto_https off
	persist_config off
}}
:{LLM_PROXY_PORT} {{
	@api path {LLM_PROXY_PATHS}
	handle @api {{
		reverse_proxy https://{up} {{
			header_up Host {up}
			header_up Authorization "Bearer {{env.OPENROUTER_API_KEY}}"
			header_up -X-Forwarded-For
			flush_interval -1
		}}
	}}
	handle {{
		respond "not allowed through the skyard LLM proxy" 403
	}}
}}
"""


def net_ips(net):
    """(subnet, LLM proxy IP, egress proxy IP) of a Docker network: its last two addresses."""
    r = subprocess.run(["docker", "network", "inspect", "-f", "{{range .IPAM.Config}}{{.Subnet}} {{end}}", net],
                       capture_output=True, text=True)
    sub = (r.stdout.split() or [None])[0] if r.returncode == 0 else None
    if not sub:
        return None, None, None
    hosts = list(ipaddress.ip_network(sub, strict=False).hosts())
    return sub, str(hosts[-1]), str(hosts[-2])


def ensure_restricted_network(cfg):
    net = cfg["restricted_network"]
    if subprocess.run(["docker", "network", "inspect", net], capture_output=True).returncode == 0:
        return
    docker("network", "create", "--driver", "bridge", "--subnet", cfg["restricted_subnet"],
           "-o", f"com.docker.network.bridge.name={RESTRICTED_IF}",
           "-o", "com.docker.network.bridge.enable_icc=false", net)


def container_networks(name):
    r = subprocess.run(["docker", "inspect", "-f", "{{.State.Running}} {{range $k, $v := .NetworkSettings.Networks}}{{$k}} {{end}}",
                        name], capture_output=True, text=True)
    if r.returncode != 0:
        return None
    parts = r.stdout.split()
    return set(parts[1:]) if parts and parts[0] == "true" else None


def write_state_file(path, text, mode=0o644):
    """A file skyard owns, replaced in one step (never written through an existing file)."""
    d = os.path.dirname(path)
    os.makedirs(d, mode=0o755, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def start_proxy(cfg, name, image, mounts, command, networks, env_file=None, label=""):
    """(Re)start a proxy container on the given networks {net: ip}; the first is its way out.
    All networks are given to docker run: gVisor doesn't see a network connected later (the
    sandbox's own network stack is set up at start), so the proxy wouldn't listen there."""
    subprocess.run(["docker", "rm", "-f", name], capture_output=True)
    args = ["run", "-d", "--name", name, "--restart", "unless-stopped", "--runtime", cfg["runtime"]]
    for net, ip in networks.items():
        args += ["--network", f"name={net},ip={ip}"]
    args += ["--read-only",
            "--tmpfs", "/tmp:rw,size=16m", "--tmpfs", "/data:rw,size=16m", "--tmpfs", "/config:rw,size=16m",
            "--user", "65534:65534", "--cap-drop=ALL", "--security-opt", "no-new-privileges",
            "--pids-limit", "256", "--memory", "256m", "--label", f"skyard.proxy={label}",
            "-e", "XDG_DATA_HOME=/data", "-e", "XDG_CONFIG_HOME=/config"] + resolv_conf(cfg)
    if env_file:
        args += ["--env-file", env_file]
    for src, dst in mounts:
        args += ["-v", f"{src}:{dst}:ro"]
    docker(*args, image, *command)


def allow_set(rules):
    """The firewall's exceptions for the proxies: [(interface, ip, port)] in SKYARD-ALLOW."""
    if not rules and not shutil.which("iptables"):
        return
    if not shutil.which("iptables") or subprocess.run(["iptables", "-n", "-L", ALLOW_CHAIN],
                                                       capture_output=True).returncode != 0:
        if not rules:
            return
        print(f"skyard: warning: firewall chain {ALLOW_CHAIN} is missing; agents can't reach the proxies. "
              "Install the current /opt/skyard/sbin/firewall, then: sudo systemctl restart skyard-firewall",
              file=sys.stderr)
        return
    # in the order iptables -S prints them, so an unchanged chain isn't flushed and refilled
    # (a moment in which running agents lose the proxies)
    want = [["-d", f"{ip}/32", "-i", iface, "-p", "tcp", "-m", "tcp", "--dport", str(port), "-j", "ACCEPT"]
            for iface, ip, port in rules]
    have = [l.split()[2:] for l in subprocess.run(["iptables", "-S", ALLOW_CHAIN], capture_output=True,
                                                  text=True).stdout.splitlines() if l.startswith("-A ")]
    if have == want:
        return
    subprocess.run(["iptables", "-F", ALLOW_CHAIN], check=True)
    for rule in want:
        subprocess.run(["iptables", "-A", ALLOW_CHAIN, *rule], check=True)


def restricted_exists(cfg):
    return subprocess.run(["docker", "network", "inspect", cfg["restricted_network"]],
                          capture_output=True).returncode == 0


def ensure_proxies(cfg, need_egress=False):
    """Start what agents need to get out: the LLM proxy (unless network.llm_proxy = false) and, for
    allowlist projects, the restricted network and the egress proxy. Returns
    {"llm": {net: ip}, "egress": {net: ip}} of what runs."""
    os.makedirs(STATE, exist_ok=True)
    fd = os.open(f"{STATE}/proxy.lock", os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)   # two runs starting at once must not both (re)start them
    try:
        return _ensure_proxies(cfg, need_egress)
    finally:
        os.close(fd)


def _ensure_proxies(cfg, need_egress):
    out = {"llm": {}, "egress": {}}
    if need_egress:
        ensure_restricted_network(cfg)
    restricted = need_egress or restricted_exists(cfg)
    _, m_ip, e_ip = net_ips(cfg["network"])
    _, rm_ip, re_ip = net_ips(cfg["restricted_network"]) if restricted else (None, None, None)
    rules = []
    if cfg["llm_proxy"] and cfg["provider"] in LLM_UPSTREAMS and m_ip:
        nets = {cfg["network"]: m_ip, **({cfg["restricted_network"]: rm_ip} if rm_ip else {})}
        conf = f"{STATE}/proxy/Caddyfile"
        with open(cfg["env_file"], "rb") as f:   # a new key needs a restart too
            text = (llm_proxy_caddyfile(cfg) + f"# key {hashlib.sha256(f.read()).hexdigest()[:16]}\n"
                    f"# image {cfg['proxy_image']}\n")   # a new key or image restarts it
        changed = not os.path.isfile(conf) or open(conf).read() != text
        if changed:
            write_state_file(conf, text)
        running = container_networks(LLM_PROXY)
        if changed or running is None or not set(nets) <= running:
            start_proxy(cfg, LLM_PROXY, cfg["proxy_image"], [(conf, "/etc/caddy/Caddyfile")],
                        ["caddy", "run", "--config", "/etc/caddy/Caddyfile", "--adapter", "caddyfile"],
                        nets, env_file=cfg["env_file"], label="llm")
            audit("llm_proxy_start", networks=sorted(nets))
        out["llm"] = nets
        rules += [(AGENTS_IF, m_ip, LLM_PROXY_PORT)] + ([(RESTRICTED_IF, rm_ip, LLM_PROXY_PORT)] if rm_ip else [])
    if restricted and not (need_egress or any_egress_allowlist()):
        if container_networks(EGRESS_PROXY) is not None:   # nobody needs it any more
            subprocess.run(["docker", "rm", "-f", EGRESS_PROXY], capture_output=True)
            audit("egress_proxy_stop")
        if os.path.exists(f"{STATE}/egress/allow/allow.json"):
            write_egress_allow()   # empty: no token answers
    if restricted and re_ip and (need_egress or any_egress_allowlist()):
        write_egress_allow()
        script = f"{STATE}/egress/proxy.py"
        code = EGRESS_PROXY_PY + f"# image {cfg['egress_proxy_image']}\n"   # a new image restarts it too
        if not os.path.isfile(script) or open(script).read() != code:
            write_state_file(script, code)
            subprocess.run(["docker", "rm", "-f", EGRESS_PROXY], capture_output=True)
        nets = {cfg["network"]: e_ip, cfg["restricted_network"]: re_ip}
        running = container_networks(EGRESS_PROXY)
        if running is None or not set(nets) <= running:
            start_proxy(cfg, EGRESS_PROXY, cfg["egress_proxy_image"],
                        [(script, "/proxy.py"), (f"{STATE}/egress/allow", "/egress")],
                        ["python3", "-u", "/proxy.py"], nets, label="egress")
            audit("egress_proxy_start")
        out["egress"] = nets
        rules.append((RESTRICTED_IF, re_ip, EGRESS_PROXY_PORT))
    allow_set(rules)
    return out


KEY_PERIODS = {"daily": ("usage_daily", "today", "resets daily, 00:00 UTC"),
               "weekly": ("usage_weekly", "this week", "resets Mondays, 00:00 UTC"),
               "monthly": ("usage_monthly", "this month", "resets on the 1st, 00:00 UTC")}


def key_limit_text(data):
    """OpenRouter's GET /api/v1/key data as text. A limit with limit_reset (daily, weekly,
    monthly) counts only that period's usage: what's used is limit - limit_remaining (what
    OpenRouter enforces), else the period's usage_* field; "usage" is all time."""
    if data.get("limit") is None:
        return "none"
    limit = float(data["limit"])
    total = float(data.get("usage") or 0)
    period = KEY_PERIODS.get(data.get("limit_reset") or "")
    if data.get("limit_remaining") is not None:
        used = max(0.0, limit - float(data["limit_remaining"]))
    else:
        used = float(data.get(period[0]) or 0) if period else total
    if not period:
        return f"${used:.2f} of ${limit:.2f} used"
    return f"${used:.2f} of ${limit:.2f} used {period[1]} ({period[2]}; ${total:.2f} in total)"


def key_limit(cfg):
    """The model key's credit limit as text (key_limit_text), "none", or None if unknown."""
    key = read_env(cfg["env_file"]).get("OPENROUTER_API_KEY")
    if not key:
        return None
    req = urllib.request.Request("https://openrouter.ai/api/v1/key", headers={"Authorization": f"Bearer {key}"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            data = json.load(r).get("data") or {}
    except (OSError, ValueError, urllib.error.URLError):
        return None
    try:
        return key_limit_text(data)
    except (TypeError, ValueError):
        return None


def any_egress_allowlist():
    return any(load_config(p)["egress"] == "allowlist"
               for p in (os.listdir(PROJECTS_ETC) if os.path.isdir(PROJECTS_ETC) else [])
               if os.path.isdir(proj_etc(p)))


def egress_token(project):
    path = f"{STATE}/egress/tokens.json"
    tokens = read_json(path) or {}
    if project not in tokens:
        tokens[project] = secrets.token_hex(16)
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        write_json(path, tokens)
    return tokens[project]


def drop_egress_token(project):
    path = f"{STATE}/egress/tokens.json"
    tokens = read_json(path)
    if tokens and project in tokens:
        del tokens[project]
        write_json(path, tokens)
    if os.path.exists(f"{STATE}/egress/allow/allow.json"):
        write_egress_allow()


def rename_egress_token(old, new):
    path = f"{STATE}/egress/tokens.json"
    tokens = read_json(path)
    if tokens and old in tokens:
        tokens[new] = tokens.pop(old)
        write_json(path, tokens)
    if os.path.exists(f"{STATE}/egress/allow/allow.json"):
        write_egress_allow()


def egress_list(cfg):
    extra = [d.strip().lower() for d in re.split(r"[,\s]+", cfg.get("egress_allow") or "") if d.strip()]
    return EGRESS_DEFAULT + [d for d in extra if EGRESS_RE.match(d)]


def write_egress_allow():
    """What the egress proxy reads: {token: {"project", "allow": [domains]}} of allowlist projects."""
    allow = {}
    for proj in sorted(os.listdir(PROJECTS_ETC)) if os.path.isdir(PROJECTS_ETC) else []:
        if os.path.isdir(proj_etc(proj)):
            cfg = load_config(proj)
            if cfg["egress"] == "allowlist":
                allow[egress_token(proj)] = {"project": proj, "allow": egress_list(cfg)}
    write_state_file(f"{STATE}/egress/allow/allow.json", json.dumps(allow, indent=2), mode=0o644)


def agent_network(cfg):
    return cfg["restricted_network"] if cfg["egress"] == "allowlist" else cfg["network"]


# pi's folder (PI_CODING_AGENT_DIR) is the agent's to write while its container runs, and pi
# loads code and instructions from it: extensions, skills, prompts, themes, SYSTEM.md,
# AGENTS.md, downloaded tools in bin/, packages and trusted folders named in settings.json. So
# before each container start, skyard keeps only what can't carry any: the conversations
# (sessions/) and plain display preferences in settings.json. A misled agent's extension then
# doesn't come back when the session is resumed.
PI_SETTINGS_KEPT = {
    "lastChangelogVersion", "collapseChangelog", "quietStartup", "theme", "hideThinkingBlock",
    "defaultThinkingLevel", "steeringMode", "followUpMode", "doubleEscapeAction", "treeFilterMode",
    "editorPaddingX", "outputPad", "autocompleteMaxVisible", "terminal", "images", "markdown",
    "notices", "warnings", "compaction", "branchSummary", "retry", "transport",
}


def reset_pi_dir(pi_dir):
    """Strip pi's folder down to sessions/ and harmless settings (see PI_SETTINGS_KEPT).
    Runs while no container uses the folder; never follows the agent's symlinks."""
    if not os.path.isdir(pi_dir) or os.path.islink(pi_dir):
        return
    for entry in os.listdir(pi_dir):
        path = f"{pi_dir}/{entry}"
        if entry == "sessions" and os.path.isdir(path) and not os.path.islink(path):
            continue
        if entry == "settings.json" and os.path.isfile(path) and not os.path.islink(path):
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
                with os.fdopen(fd, encoding="utf-8") as f:
                    data = json.loads(f.read(1_000_000))
            except (OSError, ValueError):
                data = None
            remove_path(path)
            if isinstance(data, dict):
                kept = {k: v for k, v in data.items() if k in PI_SETTINGS_KEPT}
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
                with os.fdopen(fd, "w") as f:
                    json.dump(kept, f, indent=2)
                os.chown(path, AGENT_UID, AGENT_GID)
            continue
        remove_path(path)


def write_pi_models(pi_dir, base_url):
    """pi's models.json in the session's pi folder: the provider goes through the LLM proxy.
    The folder is the agent's, so the file is replaced, never written through."""
    path = f"{pi_dir}/models.json"
    if os.path.lexists(path):
        remove_path(path)
    data = {"providers": {"openrouter": {"baseUrl": base_url}}} if base_url else {"providers": {}}
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=2)


def agent_access(cfg, name, pi_dir):
    """Environment of an agent container for the model API and the internet."""
    if cfg["llm_proxy"] and cfg["provider"] not in LLM_UPSTREAMS:
        die(f"there is no LLM proxy for provider {cfg['provider']} yet, so agents would get the API key "
            "itself. If that's what you want, set llm_proxy = false in [network] (skyard.toml or project.toml).")
    egress = cfg["egress"] == "allowlist"
    px = ensure_proxies(cfg, need_egress=egress)
    net = agent_network(cfg)
    model_ip = px["llm"].get(net)
    if os.path.isdir(pi_dir):
        reset_pi_dir(pi_dir)
        write_pi_models(pi_dir, f"http://{LLM_PROXY}:{LLM_PROXY_PORT}/api/v1" if model_ip else None)
    if model_ip:
        args = ["-e", f"{cfg['provider'].upper()}_API_KEY=key-is-added-by-the-skyard-proxy",
                "--add-host", f"{LLM_PROXY}:{model_ip}"]
    else:
        args = ["--env-file", cfg["env_file"]]
    if egress:
        ip = px["egress"].get(net)
        if not ip:
            die("the egress proxy didn't start; see: skyard doctor")
        url = f"http://{name}:{egress_token(name)}@{EGRESS_PROXY}:{EGRESS_PROXY_PORT}"
        no = f"{LLM_PROXY},localhost,127.0.0.1"
        args += ["--add-host", f"{EGRESS_PROXY}:{ip}"]
        for k, v in (("HTTPS_PROXY", url), ("HTTP_PROXY", url), ("https_proxy", url), ("http_proxy", url),
                     ("NO_PROXY", no), ("no_proxy", no), ("NODE_USE_ENV_PROXY", "1")):
            args += ["-e", f"{k}={v}"]
    return args


EGRESS_PROXY_PY = r'''# skyard egress proxy: HTTPS (CONNECT to port 443) and plain HTTP (port 80) only to allowed
# domains. Each request authenticates with a project's token (Proxy-Authorization: Basic
# project:token); /egress/allow.json maps tokens to their allowed domains. A tunnel must start
# with a TLS ClientHello naming the same host (SNI), so a client can't ask for an allowed name
# and then talk to another site on the same server (domain fronting). Plain HTTP requests are
# sent with the Host header of the URL. Written by skyard, runs in its own container; standard
# library only.
import base64, ipaddress, json, os, select, socket, threading

ALLOW = "/egress/allow.json"
_cache = {"mtime": None, "map": {}}
_slots = threading.BoundedSemaphore(256)


def allow_map():
    try:
        mtime = os.stat(ALLOW).st_mtime_ns
    except OSError:
        return {}
    if mtime != _cache["mtime"]:
        try:
            with open(ALLOW) as f:
                _cache["map"] = json.load(f)
            _cache["mtime"] = mtime
        except (OSError, ValueError):
            pass
    return _cache["map"]


def host_ok(host, rules):
    host = host.lower().rstrip(".")
    for r in rules:
        r = r.lower()
        if r.startswith("*."):
            r = r[1:]
        if r.startswith("."):
            if host.endswith(r) or host == r[1:]:
                return True
        elif host == r:
            return True
    return False


def public_addr(host, port):
    """Connect only to public addresses (a domain could point at the LAN)."""
    for fam, typ, proto, _, sa in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM):
        ip = ipaddress.ip_address(sa[0])
        if ip.is_global:
            return sa
    raise OSError(f"{host} has no public address")


def client_hello_sni(data):
    """(complete, server name) of a TLS ClientHello at the start of data. complete is False
    while more bytes are needed; the name is None if data isn't a ClientHello or has no SNI."""
    if len(data) < 5:
        return False, None
    if data[0] != 0x16:
        return True, None
    end = 5 + int.from_bytes(data[3:5], "big")
    if len(data) < end:
        return False, None
    hs = data[5:end]
    try:
        if hs[0] != 1:
            return True, None
        p = 4 + 2 + 32
        p += 1 + hs[p]
        p += 2 + int.from_bytes(hs[p:p + 2], "big")
        p += 1 + hs[p]
        ext_end = p + 2 + int.from_bytes(hs[p:p + 2], "big")
        p += 2
        while p + 4 <= min(ext_end, len(hs)):
            etype, elen = int.from_bytes(hs[p:p + 2], "big"), int.from_bytes(hs[p + 2:p + 4], "big")
            if etype == 0:
                q = p + 4 + 2
                if hs[q] == 0:
                    n = int.from_bytes(hs[q + 1:q + 3], "big")
                    return True, hs[q + 3:q + 3 + n].decode("ascii").lower().rstrip(".")
                return True, None
            p += 4 + elen
    except (IndexError, UnicodeDecodeError):
        pass
    return True, None


def read_client_hello(c, data=b""):
    """The first TLS record from the client (up to 16 KB; data: what arrived already), and the
    name it asks for."""
    while True:
        complete, name = client_hello_sni(data)
        if complete or len(data) > 16 * 1024 + 5:
            return data, name
        chunk = c.recv(16 * 1024)
        if not chunk:
            return data, None
        data += chunk


def reply(c, status, extra=""):
    try:
        c.sendall(f"HTTP/1.1 {status}\r\n{extra}Content-Length: 0\r\nConnection: close\r\n\r\n".encode())
    except OSError:
        pass


def splice(a, b):
    a.settimeout(None)
    b.settimeout(None)
    socks = [a, b]
    while True:
        r, _, x = select.select(socks, [], socks, 300)
        if x or not r:
            return
        for s in r:
            try:
                data = s.recv(65536)
            except OSError:
                return
            if not data:
                return
            (b if s is a else a).sendall(data)


def handle(c):
    up = None
    try:
        c.settimeout(30)
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = c.recv(8192)
            if not chunk or len(data) > 65536:
                return
            data += chunk
        head, rest = data.split(b"\r\n\r\n", 1)
        lines = head.decode("latin-1").split("\r\n")
        method, target, _ = (lines[0].split(" ", 2) + ["", ""])[:3]
        headers = {}
        for line in lines[1:]:
            k, _, v = line.partition(":")
            headers[k.strip().lower()] = v.strip()
        token = ""
        auth = headers.get("proxy-authorization", "")
        if auth.lower().startswith("basic "):
            try:
                token = base64.b64decode(auth[6:]).decode().partition(":")[2]
            except ValueError:
                token = ""
        entry = allow_map().get(token)
        if not entry:
            return reply(c, "407 Proxy Authentication Required", 'Proxy-Authenticate: Basic realm="skyard"\r\n')
        if method == "CONNECT":
            host, _, port = target.rpartition(":")
            host = host.strip("[]")
            want = "443"
        elif target.startswith("http://"):
            hostport, _, path = target[7:].partition("/")
            host, _, port = hostport.partition(":")
            port = port or "80"
            want = "80"
        else:
            return reply(c, "400 Bad Request")
        host = host.lower().rstrip(".")
        if port != want or not host_ok(host, entry["allow"]):
            print(f"denied {entry['project']}: {host}:{port}", flush=True)
            return reply(c, "403 Forbidden")
        up = socket.create_connection(public_addr(host, int(port))[:2], timeout=15)
        if method == "CONNECT":
            c.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
            rest, sni = read_client_hello(c, rest)
            if sni != host:
                print(f"denied {entry['project']}: {host}:443, TLS asked for {sni or 'no name'}", flush=True)
                return
        else:
            keep = [l for l in lines[1:] if not l.lower().startswith(("proxy-authorization:", "proxy-connection:", "host:"))]
            up.sendall((f"{method} /{path} HTTP/1.1\r\nHost: {hostport}\r\n" + "\r\n".join(keep)
                        + "\r\n\r\n").encode("latin-1"))
        if rest:
            up.sendall(rest)
        splice(c, up)
    except OSError as e:
        reply(c, "502 Bad Gateway")
        print(f"error: {e}", flush=True)
    finally:
        for s in (c, up):
            if s:
                try:
                    s.close()
                except OSError:
                    pass
        _slots.release()


def main():
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("0.0.0.0", int(os.environ.get("PORT", "3128"))))
    srv.listen(128)
    while True:
        c, _ = srv.accept()
        if not _slots.acquire(blocking=False):
            reply(c, "503 Service Unavailable")
            c.close()
            continue
        threading.Thread(target=handle, args=(c,), daemon=True).start()


if __name__ == "__main__":
    main()
'''
