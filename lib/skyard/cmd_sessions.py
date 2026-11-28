# skyard: cmd_sessions - Commands: runs and sessions (run, runs, status, logs, sessions, edit, shell ...).
# Part of the skyard CLI: bin/skyard loads lib/skyard/*.py in order into one namespace,
# so every part sees everything defined in the parts before it (and, at run time, after it).

# --- Commands: runs and sessions ---------------------------------------------

EDIT_PROMPT = "\0edit"   # run -p without text: write the prompt in Neovim


def comment_block(text, limit=60):
    lines = text.strip().splitlines()
    out = [("# " + l).rstrip() for l in lines[:limit]]
    if len(lines) > limit:
        out.append(f"# … ({len(lines) - limit} more lines)")
    return out


def compose_prompt(name, session, ws):
    """Write a headless run's prompt in Neovim, as the owner, with their config (the copy the
    wrapper syncs from their workstation, or ~/.config/nvim). For an existing session, the
    agent's last answer is in the file as comments. :wq sends it; lines starting with # are
    left out; empty or :q! gives None."""
    user = os.environ.get("SUDO_USER")
    if not user:
        die("skyard run -p without text needs to be started as your own user (through sudo)")
    pw = pwd.getpwnam(user)
    cfg = load_config(name)
    if session:
        meta = require_session(name, session)
        where = f"session {session} of {name}: {meta['title']}"
    else:
        meta, where = None, f"a new session of {name}"
    lines = ["", "", f"# The prompt for {where} (model {cfg['model']}).",
             "# Write it above, then save and quit (:wq). Lines starting with # are left out;",
             "# an empty prompt, or :q!, starts nothing."]
    last = read_json(run_path(meta["last_run"])) if meta and meta.get("last_run") else None
    if last and last.get("message"):
        lines += ["#", f"# The agent's last answer (run {last['run']}, {last['status']}):", "#"]
        lines += comment_block(last["message"])
    d = tempfile.mkdtemp(prefix="skyard-prompt-")
    path = f"{d}/PROMPT.md"
    with open(path, "w") as f:
        f.write("\n".join(lines) + "\n")
    os.chown(d, pw.pw_uid, pw.pw_gid)
    os.chown(path, pw.pw_uid, pw.pw_gid)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("XDG_", "NVIM", "SUDO_"))}
    env.update(HOME=pw.pw_dir, USER=user, LOGNAME=user)
    synced = f"{pw.pw_dir}/.cache/skyard/nvim/{ws}" if ws else None
    if synced and os.path.isdir(synced):
        env.update(XDG_CONFIG_HOME=os.path.dirname(synced), NVIM_APPNAME=ws)
    nvim = shutil.which("nvim") or f"{ensure_editor_tools()}/bin/nvim"
    try:
        subprocess.run(["runuser", "-u", user, "--", nvim, "+1", path], env=env, cwd=d)
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)   # yours, not a link elsewhere
        with os.fdopen(fd, "rb") as f:
            raw = f.read(MAX_TASK + 1) if stat.S_ISREG(os.fstat(f.fileno()).st_mode) else b""
        if len(raw) > MAX_TASK:
            die(f"the prompt is longer than {MAX_TASK // 1000} kB; nothing started")
    except OSError as e:
        die(f"no prompt: {e}")
    finally:
        shutil.rmtree(d, ignore_errors=True)
    text = "\n".join(l for l in raw.decode("utf-8", "replace").splitlines() if not l.startswith("#")).strip()
    return text or None


def check_run_target(name, mode, allow_stale):
    """Before you write a prompt: everything that would refuse the run. Returns the session ID
    (None: a new one)."""
    cfg = load_config(name)
    preflight(name, cfg, allow_stale)
    if mode is None:
        return None
    if mode == "continue":
        meta = latest_session(name)
        if meta is None:
            die(f"project '{name}' has no sessions yet")
        session = meta["session"]
    else:
        session = mode
        require_session(name, session)
    fd = lock_session(name, session)
    if fd is None:
        die(f"session {session} is busy: another run, a terminal attached to it, or its session "
            f"container still runs (skyard close {name} -s {session})")
    os.close(fd)
    return session


def cmd_run(a):
    require_root()
    require_project(a.name)
    mode = "continue" if a.continue_ else a.session
    if a.prompt == "-":
        a.prompt = sys.stdin.read(MAX_TASK + 1)
        if len(a.prompt) > MAX_TASK:
            die(f"the prompt is longer than {MAX_TASK // 1000} kB")
    elif a.prompt == EDIT_PROMPT:
        if not sys.stdin.isatty():
            die("skyard run -p without text opens Neovim, which needs a terminal; or give the text: -p \"...\"")
        if a.share or getattr(a, "dev_server", False):
            die("--share and --dev-server are for interactive sessions")
        session = check_run_target(a.name, mode, a.allow_stale)
        text = compose_prompt(a.name, session, workstation_name(a) if getattr(a, "workstation", None) else None)
        if not text:
            say("Empty prompt: nothing started.")
            return
        a.prompt, mode = text, (session or None)
    if a.prompt is not None and not a.prompt.strip():
        die("the prompt is empty")
    if (a.share or getattr(a, "dev_server", False)) and a.prompt is not None:
        die("--share and --dev-server are for interactive sessions")
    if getattr(a, "dev_server", False) and not load_config(a.name)["dev_command"].strip():
        start_dev_server(a.name, None, load_config(a.name), None)   # says what to set
    rec = start_run(a.name, mode, a.prompt, a.model, a.allow_stale, share=a.share,
                    workstation=workstation_name(a) if getattr(a, "workstation", None) else None,
                    title=getattr(a, "title", None), dev_server=getattr(a, "dev_server", False))
    if rec["mode"] == "headless":
        if a.json:
            print(json.dumps({"run": rec["run"], "project": rec["project"], "session": rec["session"]}))
        else:
            say(f"Started run {rec['run']} (session {rec['session']}). "
                f"Follow it: skyard logs {rec['session'][:8]}", "ok")


def print_table(rows, cols):
    cell = lambda r, c: "" if r.get(c) is None else str(r.get(c))
    widths = [max(len(cell(r, c)) for r in rows + [dict(zip(cols, cols))]) for c in cols]
    print("  ".join(c.upper().ljust(w) for c, w in zip(cols, widths)))
    for r in rows:
        print("  ".join(cell(r, c).ljust(w) for c, w in zip(cols, widths)).rstrip())


def run_rows(name=None, show_all=False):
    """Runs and deploys, newest first, and how many were left out: by default what is running,
    the runs of unfinished sessions, and deploys of the last RUN_RECENT_HOURS hours."""
    recs = []
    if os.path.isdir(RUNS_DIR):
        for f in os.listdir(RUNS_DIR):
            if f.endswith(".json"):
                r = read_json(f"{RUNS_DIR}/{f}")
                if r and (not name or r["project"] == name):
                    recs.append(r)
    for r in recs:
        if run_is_stale(r):
            r["status"] = "stale"
    recs.sort(key=lambda r: r["started"], reverse=True)
    if show_all:
        return recs, 0
    open_sessions = set()
    for proj in ({r["project"] for r in recs}):
        if os.path.isdir(proj_etc(proj)):
            open_sessions |= {m["session"] for m in session_rows(proj)[0]}
    def keep(r):
        if r["status"] == "running":
            return True
        if r.get("kind") == "deploy":
            return age_seconds(r["started"]) < RUN_RECENT_HOURS * 3600
        return r.get("session") in open_sessions
    shown = [r for r in recs if keep(r)]
    return shown, len(recs) - len(shown)


def cmd_runs(a):
    require_root()
    if a.name == "prune":
        dry = getattr(a, "dry_run", False)
        n = prune_runs(prune_names(getattr(a, "project", None)), dry)
        print(f"{'Would remove' if dry else 'Removed'} {n} run record(s).")
        return
    if a.name:
        require_project(a.name)
    recs, hidden = run_rows(a.name, a.all)
    if getattr(a, "kind", None):
        recs = [r for r in recs if run_kind(r) == a.kind]
    if not a.json:
        if not recs:
            print("No current runs." if hidden else "No runs yet.")
        hidden_note(hidden, "runs (of merged sessions, or older deploys)", older=False)
    if a.json:
        print(json.dumps([{**r, "kind": run_kind(r)} for r in recs], indent=2, ensure_ascii=False))
        return
    rows = [{**r, "kind": run_kind(r), "started": r["started"][:16].replace("T", " "), "cost": fmt_cost(r.get("usage")),
             "task": run_label(r)[:40]} for r in recs]
    print_table(rows, ["run", "project", "session", "kind", "status", "started", "cost", "task"])


def cmd_status(a):
    require_root()
    dep = deployment_ref(a.run)
    if dep and not getattr(a, "deploy", False):
        return show_deployment(*dep, a.json)
    if getattr(a, "deploy", False) and not dep:
        die("--deploy goes with <project> staging|prod|preview-<session>")
    rec = load_run(resolve_run_args(a.run) if isinstance(a.run, list) else a.run)
    if run_is_stale(rec):
        rec["status"] = "stale"
    if a.json:
        print(json.dumps(rec, indent=2, ensure_ascii=False))
        return
    if rec.get("kind") == "deploy":
        print(f"deploy {rec['run']}  {rec['project']} / {rec['instance']}")
        print(f"status:  {rec['status']}")
        print(f"task:    {rec.get('task')}")
        print(f"started: {rec['started']}   ended: {rec['ended'] or '-'}")
        if rec.get("commit"):
            print(f"commit:  {rec['commit'][:12]}   release: {rec.get('release')}")
        if rec.get("url"):
            print(f"url:     {rec['url']}")
        if rec.get("message"):
            print(f"\nresult:\n{rec['message']}")
        return
    print(f"run {rec['run']}  {rec['project']} / session {rec['session']}  ({rec['mode']})")
    print(f"status:  {rec['status']}")
    print(f"model:   {rec['model']}")
    print(f"started: {rec['started']}   ended: {rec['ended'] or '-'}")
    live = rec["status"] in ("running", "detached") and rec.get("kind") != "review"
    cost = usage_line(run_usage(rec) if live else rec.get("usage"))
    if cost:
        print(f"cost:    {cost}" + ("  (so far)" if live else ""))
    if rec["ahead"] is not None:
        print(f"branch:  {rec['branch']} ({rec['ahead']} commit(s) ahead)")
    if rec.get("pr_url"):
        print(f"pr:      {rec['pr_url']}")
    if rec.get("warning"):
        print(f"warning: {rec['warning']}")
    if rec["prompt"]:
        print(f"\ntask:\n{rec['prompt']}")
    if rec["message"]:
        print(f"\nresult:\n{rec['message']}")


def cmd_stop(a):
    require_root()
    if isinstance(a.run, list):
        a.run = resolve_run_args(a.run)
    rec = load_run(a.run)
    a.run = rec["run"]
    if rec["status"] != "running":
        die(f"run {a.run} is not running ({rec['status']})")
    open(run_path(a.run, "stop"), "w").close()
    if rec.get("kind") == "deploy":
        r = subprocess.run(["docker", "ps", "-q", "--filter", f"name=skyard-build-{a.run}-"],
                           capture_output=True, text=True)
        if r.stdout.split():
            subprocess.run(["docker", "kill", *r.stdout.split()], stdout=subprocess.DEVNULL)
    elif rec.get("container"):   # interactive: pi runs in the session container
        subprocess.run(["docker", "stop", "-t", "3", rec["container"]], stdout=subprocess.DEVNULL)
        print("Stopping the session container (pi, the dev server and anything else attached).")
    else:
        subprocess.run(["docker", "kill", f"skyard-{a.run}"], stdout=subprocess.DEVNULL)
    audit("run_stop", project=rec["project"], session=rec.get("session"), run=a.run)
    print(f"Stopping run {a.run}.")


RUN_RECENT_HOURS = 24    # deploys stay listed this long
MERGED_KEEP_DAYS = 1     # prune: merged sessions go after this long
IDLE_EMPTY_DAYS = 30     # prune -a: sessions without any commit go after this long unused
RUNS_KEEP_DAYS = 30      # prune: finished run records go after this long


def age_seconds(iso):
    try:
        return (dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(iso)).total_seconds()
    except (TypeError, ValueError):
        return float("inf")


def session_merged(gd, m, base_branch):
    """True if the session's work is in the base branch: merged by skyard (or on GitHub, where
    the branch stays until the next sync), or its branch was removed after commits."""
    ref = branch_ref(gd, m["session"])
    if m.get("merged"):
        # Merged once. Still merged unless the session got new commits since (resumed after the
        # merge): those are unmerged work, which prune must keep.
        if ref is None:
            return True
        tip = git(gd, "rev-parse", ref).stdout.strip()
        return tip == m.get("merged_tip") or git(gd, "merge-base", "--is-ancestor", tip,
                                                 f"refs/heads/{base_branch}", check=False).returncode == 0
    if ref is None:
        last = read_json(run_path(m["last_run"])) if m.get("last_run") else None
        return bool(last and last.get("ahead"))
    tip = git(gd, "rev-parse", ref).stdout.strip()
    return tip != m.get("base") and git(gd, "merge-base", "--is-ancestor", tip, f"refs/heads/{base_branch}",
                                        check=False).returncode == 0


def session_rows(name, show_all=False, history=False):
    """A project's sessions, most recently used first, and how many were left out. Like docker
    ps, only the unfinished ones by default: everything not merged yet (and anything with a
    running session container)."""
    root = f"{STATE}/{name}/sessions"
    metas = [read_json(f"{root}/{s}/meta.json") for s in (sorted(os.listdir(root)) if os.path.isdir(root) else [])]
    metas = sorted([m for m in metas if m], key=lambda m: m["last_used"], reverse=True)
    gd = gitdir(name)
    running = {b["session"] for b in running_session_boxes(name)}
    review_on = load_config(name)["review"]
    rows, hidden = [], 0
    for m in metas:
        ref = branch_ref(gd, m["session"])
        r = git(gd, "rev-list", "--count", f"refs/heads/{m['base_branch']}..{ref}", check=False) if ref else None
        m["ahead"] = (0 if ref is None else   # no branch yet: no commits
                      int(r.stdout.strip()) if r is not None and r.returncode == 0 else None)
        m["container_running"] = m["session"] in running
        m["state"] = ("detached" if m.get("detached_since") else "open") if m["container_running"] else "-"
        if not m["container_running"]:
            m["shared"] = False
        local, shared = dev_urls(m)
        m["dev"] = (local.replace("http://", "") + (" + shared" if shared else "")) if m["container_running"] else "-"
        m["dev_url"], m["shared_url"] = (local, shared) if m["container_running"] else (None, None)
        m["is_merged"] = session_merged(gd, m, m["base_branch"])
        m["relevant"] = m["container_running"] or not m["is_merged"]
        m["review"] = m["tests"] = None
        if m["ahead"] and not m["is_merged"]:
            base, tip = merge_range(name, m["session"])
            if tip and base != tip:
                head, _ = test_range(name, m["session"])
                tr = test_for(name, head, tip) if head else None
                m["tests"] = tr["status"] if tr else None
                rv = review_for(name, base, tip) if review_on else None
                m["review"] = rv["status"] if rv else None
        m["merge"] = merge_label(m)
        if m["relevant"] or show_all:
            rows.append(m)
        else:
            hidden += 1
    rows.sort(key=lambda m: m["is_merged"])   # merged ones (still open, or with -a) at the end
    if show_all and history:
        rows += history_rows(name)   # sessions that are gone: dropped, or merged and pruned
    return rows, hidden


def merge_label(m):
    """What a session's branch needs, in a few words: "+3 commits ✓ ready", "no commits", ..."""
    if m["is_merged"]:
        return "merged · open" if m["container_running"] else "merged"
    if m["ahead"] is None:
        return "?"
    if not m["ahead"]:
        return "no commits"
    label = f"+{m['ahead']} commit" + ("s" if m["ahead"] != 1 else "")
    tests = {"failed": "✗ tests", "running": "… testing"}
    if m.get("tests") in tests:   # failing tests come first: the review doesn't matter then
        return f"{label} {tests[m['tests']]}"
    review = {"pass": "✓ ready", "block": "✗ blocked", "running": "… reviewing", "failed": "✗ review failed"}
    return label + (f" {review[m['review']]}" if m.get("review") in review else "")


def hidden_note(hidden, what, older=True):
    if hidden:
        print(f"({hidden} {'older ' if older else ''}{what} hidden; -a shows all)", file=sys.stderr)


def cmd_sessions(a):
    require_root()
    if a.name == "prune":
        names = prune_names(getattr(a, "project", None))
        report_sessions(*prune_sessions(names, a.all, getattr(a, "dry_run", False),
                                        getattr(a, "days", IDLE_EMPTY_DAYS)), getattr(a, "dry_run", False))
        return
    if getattr(a, "project", None):
        die("skyard sessions <project> takes no second project")
    require_project(a.name)
    metas, hidden = session_rows(a.name, getattr(a, "all", False), history=True)
    if a.json:
        print(json.dumps(metas, indent=2, ensure_ascii=False))
        return
    rows = [{**m, "started": local_time(m["created"]), "last_used": local_time(m["last_used"]) if m.get("last_used") else "-",
             "ahead": "-" if m["ahead"] is None else m["ahead"]} for m in metas]
    if rows:
        print_table(rows, ["session", "merge", "last_used", "runs", "state", "dev", "title"])
    else:
        print("No current sessions." if hidden else "No sessions yet.")
    hidden_note(hidden, "merged session(s)", older=False)


def choose_session(a, cfg, purpose):
    """The session for skyard edit/shell: -s, -c, --new, the one running session container,
    or ask."""
    name = a.name
    if a.new:
        preflight(name, cfg)
        given = clean_title(a.title) if getattr(a, "title", None) else None
        session, _ = create_session(name, cfg, given or f"by hand {local_time(now())}", auto_title=not given)
        print(f"New session {session} from {cfg['branch']}, without an agent (branch skyard/{session}).")
        return session
    if a.session:
        require_session(name, a.session)
        if getattr(a, "title", None):
            set_title(name, a.session, clean_title(a.title) or a.title)
        return a.session
    if a.continue_:
        m = latest_session(name)
        if not m:
            die(f"{name} has no sessions yet: start one with skyard run {name}, or without an agent: --new")
        return m["session"]
    boxes = running_session_boxes(name)
    if len(boxes) == 1:
        return boxes[0]["session"]
    show_all = False
    while True:
        metas, hidden = session_rows(name, show_all)
        print(f"Which session of {name}?" + (" Several are running." if len(boxes) > 1 else ""))
        for i, m in enumerate(metas, 1):
            state = m["state"] if m["state"] != "-" else ""
            print(f"  {i:>2}) {m['session']}  {state:8}  {local_time(m['created'])}  {m['title'][:50]}")
        print("   n) a new session from the base branch, without an agent (Enter)")
        if hidden:
            print(f"   a) show all ({hidden} merged hidden)")
        try:
            choice = input("> ").strip().lower()
        except EOFError:
            die("no session chosen")
        if choice in ("", "n"):
            a.new = True
            return choose_session(a, cfg, purpose)
        if choice == "a" and hidden:
            show_all = True
            continue
        if choice.isdigit() and 1 <= int(choice) <= len(metas):
            return metas[int(choice) - 1]["session"]
        die("no session chosen")


def warn_if_merged(name, session):
    meta = require_session(name, session)
    last = read_json(run_path(meta["last_run"])) if meta.get("last_run") else None
    gone = git(gitdir(name), "rev-parse", "--verify", "-q", f"refs/heads/{meta['branch']}",
               check=False).returncode != 0
    if gone and last and last.get("ahead"):
        print(f"skyard: note: {meta['branch']} is no longer in the repo (merged or dropped). New commits "
              f"start it again on its old base; for a fresh start from {meta['base_branch']}: --new",
              file=sys.stderr)


def attach_tool(a, kind):
    """skyard edit / skyard shell: your Neovim or a shell in the session container."""
    require_root()
    require_project(a.name)
    if not sys.stdin.isatty():
        die(f"skyard {kind} needs a terminal")
    cfg = load_config(a.name)
    if getattr(a, "dev_server", False) and not cfg["dev_command"].strip():
        start_dev_server(a.name, None, cfg, None)   # says what to set, before a session is made
    session = choose_session(a, cfg, kind)
    warn_if_merged(a.name, session)
    ws = workstation_name(a)
    clean = kind == "edit" and a.clean
    running_ws = None   # a running container keeps the editor setup it was started with
    if container_running(session_container(a.name, session)):
        running_ws = (require_session(a.name, session).get("box") or {}).get("workstation")
    if kind == "edit" and not clean and running_ws in (None, ws):
        sync_editor_config(a.name, ws, bool(getattr(a, "workstation", None)), a.no_sync)
    box = enter_session(a.name, session, cfg, a.share, ws, getattr(a, "dev_server", False))
    try:
        write_editor_env(editor_dir(box.get("workstation") or ws, a.name), cfg, box)
        inner = ["/editor-tools/bin/skyard-tool", "edit-clean" if clean else kind]
        tmux = cfg["editor_tmux"] and not a.no_tmux
        argv = ["tmux", "-f", "/editor-tools/tmux.conf", "new-session", "-A", "-s", f"{TMUX_PREFIX}{kind}",
                *inner] if tmux else inner
        if tmux:
            say(f"{kind} runs in tmux ({DETACH_HINT}; back with the same command).")
        audit(f"session_{kind}", project=a.name, session=session, workstation=ws)
        rc = exec_in_session(box, argv)
    finally:
        leave_session(box, report=True)
    if rc not in (0, None) and tmux:
        say(f"{kind} ended with exit code {rc}; if tmux is the problem, try --no-tmux", "warn")


def cmd_edit(a):
    attach_tool(a, "edit")


def cmd_shell(a):
    attach_tool(a, "shell")


def cmd_close(a):
    """Stop a session container that was left running in tmux (or one nobody uses)."""
    require_root()
    require_project(a.name)
    session = pick_running_session(a.name, a.session)
    with session_gate(a.name, session):
        fd = _flock(f"{sess_dir(a.name, session)}/lock", fcntl.LOCK_EX)
        if fd is None:
            die(f"session {session} is still open in a terminal; close that first")
        try:
            stop_session_container(a.name, session, report=True)
        finally:
            os.close(fd)


def stop_expired_containers():
    """Stop session containers nobody has been attached to for detached_timeout_minutes (left
    in tmux, or left over after a crash)."""
    for b in running_session_boxes():
        name, session = b["project"], b["session"]
        if not os.path.isdir(sess_dir(name, session)):
            subprocess.run(["docker", "rm", "-f", b["container"]], capture_output=True)
            continue
        mins = int(load_config(name)["detached_timeout_minutes"])
        with session_gate(name, session):
            fd = _flock(f"{sess_dir(name, session)}/lock", fcntl.LOCK_EX)
            if fd is None:
                continue   # someone is attached
            try:
                meta = require_session(name, session)
                since = meta.get("detached_since")
                if not since:   # e.g. after a crash: start the clock now
                    meta["detached_since"] = now()
                    write_json(f"{sess_dir(name, session)}/meta.json", meta)
                    continue
                idle = (dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(since)).total_seconds()
                if mins and idle >= mins * 60:
                    print(f"{name} {session}: nobody attached for {int(idle // 60)} minutes, stopping it")
                    audit("session_container_expired", project=name, session=session, minutes=int(idle // 60))
                    stop_session_container(name, session)
            finally:
                os.close(fd)
