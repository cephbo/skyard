# skyard: session_containers - Session containers: dev ports, sharing, tmux, dev server, attach and leave.
# Part of the skyard CLI: bin/skyard loads lib/skyard/*.py in order into one namespace,
# so every part sees everything defined in the parts before it (and, at run time, after it).

def port_free(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def session_dev_port(name, session, cfg):
    """The session's host port for its dev server: picked once, then kept."""
    meta = require_session(name, session)
    if meta.get("dev_port"):
        return meta["dev_port"]
    used = set()
    for proj in (os.listdir(PROJECTS_ETC) if os.path.isdir(PROJECTS_ETC) else []):
        root = f"{STATE}/{proj}/sessions"
        for s in (os.listdir(root) if os.path.isdir(root) else []):
            m = read_json(f"{root}/{s}/meta.json")
            if m and m.get("dev_port"):
                used.add(m["dev_port"])
    lo, hi = cfg["dev_port_range"]
    for port in range(int(lo), int(hi) + 1):
        if port not in used and port_free(port):
            meta["dev_port"] = port
            write_json(f"{sess_dir(name, session)}/meta.json", meta)
            return port
    die(f"no free port left in sessions.dev_port_range ({lo}-{hi}); drop old sessions or widen it")


def tailscale_info(cfg):
    """(address, host name) to share dev servers on, or (None, None) without a VPN."""
    addr, host = cfg["share_address"], cfg["share_host"]
    if not addr or not host:
        try:
            r = subprocess.run(["tailscale", "status", "--json"], capture_output=True, text=True, timeout=10)
            me = json.loads(r.stdout).get("Self", {}) if r.returncode == 0 else {}
        except (OSError, subprocess.TimeoutExpired, ValueError):
            me = {}
        addr = addr or next((ip for ip in me.get("TailscaleIPs") or [] if ":" not in ip), "")
        host = host or (me.get("DNSName") or "").rstrip(".")
    return (addr or None), (host or addr or None)


SHARE_CHAIN = "SKYARD-SHARE"


def share_rule(port):
    return ["-p", "tcp", "-m", "conntrack", "--ctstate", "DNAT", "--ctorigdstport", str(port), "-j", "ACCEPT"]


def share_active(port):
    return subprocess.run(["iptables", "-C", SHARE_CHAIN, *share_rule(port)],
                          capture_output=True).returncode == 0


def share_set(port, on):
    """Open (or close) a dev port on the VPN address: a rule in SKYARD-SHARE (sbin/firewall)."""
    if on:
        if subprocess.run(["iptables", "-n", "-L", SHARE_CHAIN], capture_output=True).returncode != 0:
            die(f"firewall chain {SHARE_CHAIN} is missing: install the current /opt/skyard/sbin/firewall, "
                "then: sudo systemctl restart skyard-firewall")
        if not share_active(port):
            subprocess.run(["iptables", "-A", SHARE_CHAIN, *share_rule(port)], check=True)
    else:
        while subprocess.run(["iptables", "-D", SHARE_CHAIN, *share_rule(port)],
                             capture_output=True).returncode == 0:
            pass


def start_session_container(name, session, cfg, workstation):
    port = session_dev_port(name, session, cfg)
    try:
        tools = ensure_editor_tools()
    except (OSError, DeployError, urllib.error.URLError) as e:
        tools = tools_dir() if os.path.isdir(tools_dir()) else None
        print(f"skyard: warning: could not install the editor tools ({e}); skyard edit may not work "
              "in this container", file=sys.stderr)
    addr, host = tailscale_info(cfg)
    cname = session_container(name, session)
    subprocess.run(["docker", "rm", "-f", cname], capture_output=True)   # leftover after a crash
    args = docker_base(cfg, agent_network(cfg), name=cname,
                       labels={"project": name, "session": session, "sessionbox": "1", "dev_port": port})
    args[2:2] = ["-d", "--init"]
    args += session_volumes(cfg, name, session)
    args += ["-v", f"{editor_dir(workstation, name)}:/editor"]
    if tools:
        args += ["-v", f"{tools}:/editor-tools:ro"]
    args += ["-e", f"PORT={cfg['dev_port']}", "-p", f"127.0.0.1:{port}:{cfg['dev_port']}",
             "-e", f"APP_URL=http://localhost:{port}"]
    if addr:
        args += ["-p", f"{addr}:{port}:{cfg['dev_port']}",
                 "-e", f"SKYARD_SHARE_HOST={host}", "-e", f"__VITE_ADDITIONAL_SERVER_ALLOWED_HOSTS={host}"]
    args += ["--entrypoint", "sleep", cfg["image"], "infinity"]
    share_set(port, False)   # a fresh container starts unshared
    r = subprocess.run(args, capture_output=True, text=True)
    if r.returncode != 0:
        die(f"could not start the session container: {r.stderr.strip()}")
    meta = require_session(name, session)
    meta.update({"box": {"share_addr": addr, "share_host": host, "workstation": workstation}, "shared": False})
    write_json(f"{sess_dir(name, session)}/meta.json", meta)
    audit("session_container_start", project=name, session=session, dev_port=port)


def tmux_sessions(cname):
    """Names of the tmux sessions in a session container ([] without a tmux server)."""
    r = subprocess.run(["docker", "exec", cname, "tmux", "list-sessions", "-F", "#{session_name}"],
                       capture_output=True, text=True)
    return r.stdout.split() if r.returncode == 0 else []


_SAY = {"last": False}


def say(msg, kind="info", gap=None):
    """A status line of skyard's own, set apart from what pi, Neovim or a shell printed before:
    a blank line before the first of a group, then a coloured "skyard" label and bold text.
    Colour only on a terminal and without NO_COLOR (https://no-color.org); warnings go to
    stderr. kind: info, ok, warn."""
    stream = sys.stderr if kind == "warn" else sys.stdout
    color = stream.isatty() and not os.environ.get("NO_COLOR") and os.environ.get("TERM") != "dumb"
    label = {"info": "skyard", "ok": "skyard", "warn": "skyard: warning"}[kind]
    if color:
        code = {"info": "36", "ok": "32", "warn": "33"}[kind]
        line = f"\x1b[1;{code}m{label}\x1b[0m \x1b[1m{msg}\x1b[0m"
    else:
        line = f"{label}: {msg}"
    if gap if gap is not None else not _SAY["last"]:
        print(file=stream)
    print(line, file=stream, flush=True)
    _SAY["last"] = True


def tmux_conf_args(cname):
    return ["-f", "/editor-tools/tmux.conf"] if subprocess.run(
        ["docker", "exec", cname, "test", "-f", "/editor-tools/tmux.conf"], capture_output=True).returncode == 0 else []


def minutes_text(mins):
    return f"{mins // 60} hours" if mins % 60 == 0 and mins >= 120 else f"{mins} minutes"


DETACH_HINT = "detach: ctrl+s d"
TMUX_PREFIX = "skyard-"   # skyard's own tmux sessions for you (skyard-pi, -edit, -shell); others are background


def start_dev_server(name, session, cfg, cname):
    """Start dev_command in the tmux session `dev` of the session container, unless it runs."""
    cmd = cfg["dev_command"].strip()
    if not cmd:
        die(f"{name} has no sessions.dev_command yet. Let the agent find it: skyard deploy-setup {name} "
            f"(--refresh if deploy.toml exists), or set it: skyard config {name} set sessions.dev_command "
            "'<command listening on 0.0.0.0:$PORT>'")
    if "dev" in tmux_sessions(cname):
        say("The dev server is already running (tmux session dev).")
        return
    conf = tmux_conf_args(cname)
    line = (f"{cmd} 2>&1 | tee /tmp/dev.log; echo; "
            "echo '[the dev server stopped; restart it: tmux respawn-pane -k -t dev]'; exec sleep infinity")
    r = subprocess.run(["docker", "exec", "-d", "-w", "/workspace", cname, "tmux", *conf, "new-session", "-d",
                        "-s", "dev", "-x", "200", "-y", "50", line], capture_output=True, text=True)
    if r.returncode != 0:
        die(f"could not start the dev server: {r.stderr.strip()}")
    audit("dev_server_start", project=name, session=session, command=cmd)
    say(f"Started the dev server: {cmd}")
    say("Its output: skyard shell, then tmux attach -t dev (or /tmp/dev.log in the container).")


def enter_session(name, session, cfg, share=False, workstation=None, dev_server=False):
    """Attach to the session container, starting it if needed. Returns a handle for
    exec_in_session and leave_session. Dies while a headless run holds the session.
    workstation: whose editor setup a new container mounts."""
    asked_ws, workstation = workstation, workstation or workstation_name(None)
    if dev_server and not cfg["dev_command"].strip():   # before anything starts
        start_dev_server(name, session, cfg, None)
    with session_gate(name, session):
        fd = _flock(f"{sess_dir(name, session)}/lock", fcntl.LOCK_SH)
        if fd is None:
            die(f"session {session} is busy with a headless run (see: skyard runs {name})")
        try:
            cname = session_container(name, session)
            if not container_running(cname):
                start_session_container(name, session, cfg, workstation)
            if share:
                set_session_share(name, session, True)
            if dev_server:
                start_dev_server(name, session, cfg, cname)
            meta = require_session(name, session)
            if meta.pop("detached_since", None):
                write_json(f"{sess_dir(name, session)}/meta.json", meta)
        except BaseException:
            os.close(fd)
            raise
    meta = require_session(name, session)
    box = {"project": name, "session": session, "container": cname, "fd": fd,
           "dev_port": meta.get("dev_port"), **(meta.get("box") or {})}
    box["dev_running"] = "dev" in tmux_sessions(cname)
    if asked_ws and box.get("workstation") and box["workstation"] != asked_ws:
        print(f"skyard: note: this session container was started from {box['workstation']}; "
              f"it uses that workstation's editor setup", file=sys.stderr)
    if box["dev_running"]:
        print_dev_urls(name, session)
    return box


def set_session_share(name, session, on):
    meta = require_session(name, session)
    box = meta.get("box") or {}
    if on and not box.get("share_addr"):
        die("this session container was started without a VPN address (Tailscale not running, "
            "or share.address unset); close all its terminals, then start it again")
    share_set(meta["dev_port"], on)
    meta["shared"] = on
    write_json(f"{sess_dir(name, session)}/meta.json", meta)
    audit("share", project=name, session=session, on=on, dev_port=meta["dev_port"])


def dev_urls(meta):
    port = meta.get("dev_port")
    local = f"http://localhost:{port}" if port else None
    host = (meta.get("box") or {}).get("share_host")
    shared = f"http://{host}:{port}" if port and host and meta.get("shared") else None
    return local, shared


def print_dev_urls(name, session):
    meta = require_session(name, session)
    local, shared = dev_urls(meta)
    say(f"Dev server: {local}   (in the container: 0.0.0.0:$PORT)")
    if shared:
        say(f"Shared:     {shared}   (VPN; stop with: skyard share {name} -s {session} off)")


def exec_in_session(box, argv, env=None):
    """Run argv in the session container, attached to this terminal. Hangups and Ctrl-C reach
    only the process in the container, so skyard can still clean up afterwards."""
    args = ["docker", "exec", "-it"]
    env = {**({"TERM": os.environ["TERM"]} if os.environ.get("TERM") else {}), **(env or {})}
    for k, v in env.items():
        args += ["-e", f"{k}={v}"]
    args += [box["container"], *argv]
    hup = []
    old = {s: signal.signal(s, (lambda *_: hup.append(1)) if s == signal.SIGHUP else (lambda *_: None))
           for s in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM)}
    try:
        rc = subprocess.run(args).returncode
    finally:
        for s, h in old.items():
            signal.signal(s, h)
        _SAY["last"] = False   # the tool printed meanwhile: the next status line gets a gap again
    if hup:   # the terminal is gone: finish quietly instead of failing on output
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, 1)
        os.dup2(devnull, 2)
    return rc


def leave_session(box, report=False):
    """Detach; the last one to leave stops the container (the dev server ends with it) and
    exports new commits. Returns True if it stopped the container."""
    name, session = box["project"], box["session"]
    os.close(box["fd"])
    with session_gate(name, session):
        fd = _flock(f"{sess_dir(name, session)}/lock", fcntl.LOCK_EX)
        if fd is None:
            return False   # someone else is still attached
        try:
            # Only what you left there counts (skyard-pi, -edit, -shell, detached with ctrl+s d).
            # tmux sessions the agent made for servers (like dev) end with the container.
            left = [s[len(TMUX_PREFIX):] for s in tmux_sessions(box["container"]) if s.startswith(TMUX_PREFIX)]
            if left:
                meta = require_session(name, session)
                meta["detached_since"] = now()
                write_json(f"{sess_dir(name, session)}/meta.json", meta)
                mins = int(load_config(name)["detached_timeout_minutes"])
                say(f"The session container keeps running ({', '.join(left)} left open). Back with the same "
                    f"command; " + (f"it stops after {minutes_text(mins)} nobody is attached, " if mins else "")
                    + f"or now: skyard close {name} -s {session}")
                return False
            stop_session_container(name, session, report)
        finally:
            os.close(fd)
    return True


def stop_session_container(name, session, report=False):
    meta = require_session(name, session)
    cfg = load_config(name)
    if meta.get("dev_port"):
        share_set(meta["dev_port"], False)
    subprocess.run(["docker", "stop", "-t", "3", session_container(name, session)], capture_output=True)
    meta.pop("box", None)
    meta.pop("detached_since", None)
    meta["shared"] = False
    write_json(f"{sess_dir(name, session)}/meta.json", meta)
    audit("session_container_stop", project=name, session=session)
    for r in session_runs(name, session):
        if r["status"] == "detached":   # pi was left running in tmux and ends with the container
            finish_run(r["run"], 0, timed_out=False, output=None)
    meta = require_session(name, session)
    warnings = []
    ahead = export_branch(name, session, meta, cfg, warnings)
    if maybe_auto_title(name, session):
        meta = require_session(name, session)
    say("Stopped the session container (and its dev server).")
    if ahead and report and gh_repo(cfg):
        last = read_json(run_path(meta["last_run"])) if meta.get("last_run") else None
        rec = last or {"run": "-", "status": "manual", "prompt": meta["title"], "message": ""}
        pr, err = gh_publish(name, session, meta, rec, cfg)
        if pr:
            say(f"Pull request: {pr['url']}")
        else:
            say(f"{err}; publish later with: skyard sync {name} {session}", "warn")
    if report and ahead is not None:
        say(f"Session {session}: {ahead} commit(s) ahead of {meta['base_branch']} on {meta['branch']}.", "ok")
    if ahead:
        try:
            maybe_review(name, session)
        except (OSError, SystemExit, DeployError) as e:
            say(f"review not started: {e}", "warn")
        try:
            maybe_test(name, session)
        except (OSError, SystemExit, DeployError) as e:
            say(f"tests not started: {e}", "warn")
        url = maybe_preview(name, session)
        if url and report:
            say(f"Deploying the preview: {url}   (follow it: skyard logs {name} preview-{session} --deploy)")
    return ahead


def pick_running_session(name, session=None):
    boxes = running_session_boxes(name)
    if session:
        require_session(name, session)
        if not any(b["session"] == session for b in boxes):
            die(f"session {session} has no running session container")
        return session
    if not boxes:
        die(f"no session container of {name} is running")
    if len(boxes) > 1:
        die(f"several sessions of {name} are running; pick one with -s: "
            + ", ".join(b["session"] for b in boxes))
    return boxes[0]["session"]
