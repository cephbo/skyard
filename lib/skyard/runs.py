# skyard: runs - Runs: starting pi (interactive or headless), the worker, finishing a run.
# Part of the skyard CLI: bin/skyard loads lib/skyard/*.py in order into one namespace,
# so every part sees everything defined in the parts before it (and, at run time, after it).

# --- Runs --------------------------------------------------------------------

def run_path(run_id, ext="json"):
    return f"{RUNS_DIR}/{run_id}.{ext}"


RUN_RE = re.compile(r"^[0-9a-f]{8}(-[0-9]{1,6})?$")


def next_run_id(name, session):
    """Runs are numbered per session: <session>-1, -2, ... (the caller holds the session)."""
    meta = require_session(name, session)
    n = max(int(meta.get("run_seq") or 0), int(meta.get("runs") or 0)) + 1
    while os.path.exists(run_path(f"{session}-{n}")):
        n += 1
    meta["run_seq"] = n
    write_json(f"{sess_dir(name, session)}/meta.json", meta)
    return f"{session}-{n}"


def all_session_ids(name=None):
    """{session ID: project} of all sessions (of one project)."""
    out = {}
    for proj in ([name] if name else (os.listdir(PROJECTS_ETC) if os.path.isdir(PROJECTS_ETC) else [])):
        root = f"{STATE}/{proj}/sessions"
        for s in (os.listdir(root) if os.path.isdir(root) else []):
            if ID_RE.match(s):
                out[s] = proj
    return out


def resolve_session_ref(name, ref, previews=False):
    """A session ID from a unique prefix, like git: `d0d` for d0dc62df. With previews, a
    deployed preview counts too (its session may be gone)."""
    if not ref or not re.fullmatch(r"[0-9a-f]{1,8}", ref):
        return ref
    ids = set(all_session_ids(name))
    if ref in ids:
        return ref
    if previews:
        ids |= {s["instance"][8:] for s in all_instances(name) if s["instance"].startswith("preview-")}
    hits = sorted(s for s in ids if s.startswith(ref))
    if len(hits) == 1:
        return hits[0]
    if len(hits) > 1:
        die(f"'{ref}' fits several sessions: {', '.join(hits)}; give more characters")
    return ref


def session_runs(project, session, deploys=False):
    """A session's runs (pi), oldest first; with deploys, also its preview deploys."""
    runs = [r for r in project_runs(project) if r.get("session") == session
            and (r.get("kind") != "deploy" or deploys)]
    return sorted(runs, key=lambda r: r["started"])


def resolve_run_ref(ref, project=None):
    """The run ID behind what the user typed: a run ID, <session>-<n> (n-th run of a session, any
    session prefix), or a session (prefix): its latest run. A complete run ID wins; otherwise
    session prefixes win over prefixes of the random run IDs of older runs and deploy jobs."""
    if RUN_RE.match(ref) and os.path.exists(run_path(ref)):
        return ref
    m = re.fullmatch(r"([0-9a-f]{1,8})(?:-([0-9]{1,6}))?", ref or "")
    if not m:
        die(f"'{ref}' is not a run or session (see: skyard runs)")
    sessions = all_session_ids(project)
    hits = sorted(s for s in sessions if s.startswith(m.group(1)))
    if len(hits) > 1:
        die(f"'{m.group(1)}' fits several sessions: {', '.join(hits)}; give more characters")
    if hits:
        s = hits[0]
        if m.group(2):
            if os.path.exists(run_path(f"{s}-{m.group(2)}")):
                return f"{s}-{m.group(2)}"
            runs = session_runs(sessions[s], s)
            n = int(m.group(2))
            if 1 <= n <= len(runs):
                return runs[n - 1]["run"]
            die(f"session {s} has {len(runs)} run(s), not {n}")
        runs = session_runs(sessions[s], s)
        if not runs:
            die(f"session {s} has no runs yet")
        return runs[-1]["run"]
    if not m.group(2):
        ids = [f[:-5] for f in (os.listdir(RUNS_DIR) if os.path.isdir(RUNS_DIR) else []) if f.endswith(".json")]
        rid = sorted(i for i in ids if i.startswith(ref))
        if len(rid) == 1:
            return rid[0]
        if len(rid) > 1:
            die(f"'{ref}' fits several runs: {', '.join(rid[:5])}; give more characters")
    die(f"unknown run or session '{ref}' (see: skyard runs)")


def resolve_run_args(args):
    """status/logs/wait/stop: [<project>] <ref>. With a project, the ref may also be a deploy
    target: staging, prod or preview-<session> means its latest deploy."""
    if len(args) == 1:
        return resolve_run_ref(args[0])
    if len(args) != 2:
        die("give a run, a session, or a project and a session or deploy target")
    dep = deployment_ref(args)
    project, ref = args
    require_project(project)
    if dep:
        inst = dep[1]
        deploys = sorted((r for r in project_runs(project) if r.get("kind") == "deploy" and r.get("instance") == inst),
                         key=lambda r: r["started"])
        if not deploys:
            die(f"no deploys of {project} {inst} yet")
        return deploys[-1]["run"]
    return resolve_run_ref(ref, project)


def load_run(run_id):
    if not (RUN_RE.match(run_id) and os.path.exists(run_path(run_id))):
        run_id = resolve_run_ref(run_id)
    rec = read_json(run_path(run_id))
    if rec is None:
        die(f"unknown run '{run_id}' (see: skyard runs)")
    return rec


def pi_container_args(cfg, name, session, run_id):
    """A headless run's own container (interactive runs use the session container)."""
    args = docker_base(cfg, agent_network(cfg), name=f"skyard-{run_id}",
                       labels={"project": name, "session": session, "run": run_id})
    return args + session_volumes(cfg, name, session) + [cfg["image"]]


def start_run(name, session_mode, prompt, model_override=None, allow_stale=False, purpose=None, share=False,
              workstation=None, title=None, dev_server=False):
    """session_mode: None (new), "continue", or a session ID.
    purpose: what the run is for, when the CLI checks its result (e.g. "deploy-setup").
    share: open the session's dev server to the VPN (interactive runs)."""
    cfg = load_config(name)
    model = model_override or cfg["model"]
    interactive = prompt is None
    if interactive and not sys.stdin.isatty():
        die("interactive mode needs a terminal; pass -p \"task\" for a headless run")

    preflight(name, cfg, allow_stale)
    if session_mode is None:
        text = (prompt or "").strip()
        given = clean_title(title) if title else None
        auto = given or clean_title(text) if text else given
        session, meta = create_session(name, cfg, auto or f"interactive session {local_time(now())}",
                                       auto_title=not auto)
    elif session_mode == "continue":
        meta = latest_session(name)
        if meta is None:
            die(f"project '{name}' has no sessions yet")
        session = meta["session"]
    else:
        session = session_mode
        meta = require_session(name, session)

    if title and session_mode is not None:
        set_title(name, session, clean_title(title) or meta["title"])
        meta = require_session(name, session)
    box = None
    if interactive:
        pi_fd = _flock(f"{sess_dir(name, session)}/pi.lock", fcntl.LOCK_EX)
        if pi_fd is None:
            die(f"pi already runs in session {session} (in another terminal)")
        try:
            box = enter_session(name, session, cfg, share, workstation, dev_server)
        except BaseException:
            os.close(pi_fd)
            raise
    else:
        lock_fd = lock_session(name, session)
        if lock_fd is None:
            die(f"session {session} is busy: another run, a terminal attached to it, or its session "
                f"container still runs (skyard close {name} -s {session})")

    os.makedirs(RUNS_DIR, mode=0o700, exist_ok=True)
    detached = None   # a pi left running in tmux (ctrl+s d): attach to it again, same run
    if box and f"{TMUX_PREFIX}pi" in tmux_sessions(box["container"]):
        detached = next((r for r in reversed(session_runs(name, session)) if r["status"] == "detached"), None)
    if detached:
        rec = dict(detached, status="running")
        write_json(run_path(rec["run"]), rec)
        audit("run_attach", project=name, session=session, run=rec["run"])
        say(f"Back in pi ({DETACH_HINT}).")
        return attach_pi(name, session, meta, box, rec, pi_fd, None, cfg)
    run_id = next_run_id(name, session)
    meta = require_session(name, session)
    if meta.get("auto_fixes") and purpose != "auto-fix":   # someone started this one: count fix runs anew
        meta["auto_fixes"] = 0
        write_json(f"{sess_dir(name, session)}/meta.json", meta)
    resume = meta["runs"] > 0
    rec = {"run": run_id, "project": name, "session": session, "branch": meta["branch"],
           "mode": "interactive" if interactive else "headless", "model": model,
           "prompt": prompt, "resumed": resume, "status": "running",
           "started": now(), "ended": None, "exit_code": None,
           "ahead": None, "message": None, "actor": actor()}
    if purpose:
        rec["purpose"] = purpose
    if box:
        rec["container"] = box["container"]
    write_json(run_path(run_id), rec)
    audit("run_start", project=name, session=session, run=run_id, mode=rec["mode"],
          model=model, prompt=prompt, purpose=purpose)

    refresh_upstream(name, session, meta, cfg)
    prepare_pi_dir(name, session, meta, box)
    pi_args = ["--provider", cfg["provider"], "--model", model] + (["-c"] if resume else [])

    if interactive:
        return attach_pi(name, session, meta, box, rec, pi_fd, pi_args, cfg)

    # Headless: hand the lock to a detached worker and return right away.
    worker_log = open(run_path(run_id, "worker.log"), "w")
    try:
        subprocess.Popen([sys.executable, "-I", os.path.abspath(__file__), "_worker", run_id],
                         start_new_session=True, pass_fds=(lock_fd,),
                         stdin=subprocess.DEVNULL, stdout=worker_log, stderr=subprocess.STDOUT)
    finally:
        # The worker holds the lock now (the same open file). Closing ours matters when the caller
        # lives on: the timer, a review or test worker starting a fix run.
        os.close(lock_fd)
        worker_log.close()
    return rec


def attach_pi(name, session, meta, box, rec, pi_fd, pi_args, cfg):
    """Interactive pi in the tmux session `skyard-pi` of the session container (or attach to it again:
    pi_args None). ctrl+s d detaches: pi keeps running, the run stays "detached"."""
    tmux = cfg["editor_tmux"]
    if tmux:
        if pi_args is not None:
            say(f"pi runs in tmux ({DETACH_HINT}; back with: skyard run {name} -s {session}).")
        inner = ["sh", "-c", "stty susp undef 2>/dev/null; exec pi " + shlex.join(pi_args or [])]
        argv = ["tmux", *tmux_conf_args(box["container"]), "new-session", "-A", "-s", f"{TMUX_PREFIX}pi", *inner]
    else:
        argv = ["pi", *pi_args]
    try:
        rc = exec_in_session(box, argv)
        still = tmux and f"{TMUX_PREFIX}pi" in tmux_sessions(box["container"])
        if still:
            rec = dict(load_run(rec["run"]), status="detached")
            write_json(run_path(rec["run"]), rec)
            audit("run_detach", project=name, session=session, run=rec["run"])
    finally:
        leave_session(box)
    try:
        if still:
            say(f"pi keeps running in session {session}. Back to it: skyard run {name} -s {session}", gap=False)
            return rec
        rec = finish_run(rec["run"], rc, timed_out=False, output=None)
    finally:
        os.close(pi_fd)
    say(f"Session {session}: {rec['ahead'] or 0} commit(s) ahead of {meta['base_branch']} on {meta['branch']}.",
        "ok")
    if rec.get("preview_url"):
        say(f"Deploying the preview: {rec['preview_url']}   (follow it: skyard logs {name} preview-{session} --deploy)")
    if rec.get("warning"):
        say(rec["warning"], "warn")
    say(f"Resume with: skyard run {name} -s {session}")
    return rec


def run_worker(run_id):
    try:
        _run_worker(run_id)
    except BaseException as e:   # never leave a run silently "running"
        if isinstance(e, SystemExit) and e.code in (0, None):
            raise
        rec = read_json(run_path(run_id)) or {}
        if rec.get("status") == "running":
            rec.update({"status": "failed", "ended": now(),
                        "message": f"internal error in the skyard worker: {type(e).__name__}: {e}"})
            write_json(run_path(run_id), rec)
            audit("run_end", project=rec.get("project"), session=rec.get("session"), run=run_id,
                  status="failed", error=str(e))
            notify(load_config(rec.get("project")), run_payload(rec))
        raise


def _run_worker(run_id):
    rec = load_run(run_id)
    name, session = rec["project"], rec["session"]
    cfg = load_config(name)
    resume = rec["resumed"]
    pi_args = ["--provider", cfg["provider"], "--model", rec["model"]] + (["-c"] if resume else [])
    args = pi_container_args(cfg, name, session, run_id) + pi_args + ["-p", rec["prompt"]]
    timed_out, rc = False, None
    with open(run_path(run_id, "out"), "w") as out, open(run_path(run_id, "log"), "w") as err:
        try:
            rc = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                                timeout=int(cfg["timeout_minutes"]) * 60).returncode
        except subprocess.TimeoutExpired:
            timed_out = True
            subprocess.run(["docker", "kill", f"skyard-{run_id}"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    with open(run_path(run_id, "out"), encoding="utf-8", errors="replace") as f:
        output = f.read()
    finish_run(run_id, rc, timed_out, output)


def finish_run(run_id, rc, timed_out, output):
    rec = load_run(run_id)
    name, session = rec["project"], rec["session"]
    cfg = load_config(name)
    meta = require_session(name, session)

    export_warnings = []
    ahead = export_branch(name, session, meta, cfg, export_warnings)
    if rec["mode"] == "interactive" and maybe_auto_title(name, session):
        meta = require_session(name, session)
    stopped = os.path.exists(run_path(run_id, "stop"))
    message = None
    if output is not None:
        text = output.strip()
        blocked = list(re.finditer(r"^\s*BLOCKED:\s*", text, re.MULTILINE))
        if blocked:
            message = text[blocked[-1].start():].strip()[:4000]
        else:
            message = text[-4000:]

    if stopped:
        status = "stopped"
    elif timed_out:
        status = "timeout"
    elif rc != 0:
        status = "failed"
    elif message and message.startswith("BLOCKED:"):
        status = "blocked"
    else:
        status = "done"

    rec.update({"status": status, "ended": now(), "exit_code": rc, "ahead": ahead,
                "message": message})
    rec["usage"] = run_usage(rec)
    record_cost(rec)
    warnings = list(export_warnings)
    if ahead is None:
        warnings.append("could not export the branch from the workspace (see skyard logs); "
                        f"retry with: skyard sync {name} {session}")
    elif ahead and gh_repo(cfg):
        pr, err = gh_publish(name, session, meta, rec, cfg)
        if pr:
            rec["pr_url"] = pr["url"]
        else:
            warnings.append(f"{err}; publish later with: skyard sync {name} {session}")
    if rec.get("purpose") == "deploy-setup" and output:
        adopted = adopt_dev_command(name, output)
        if adopted:
            rec["dev_command"] = adopted
    manifest_problem = None
    if rec.get("purpose") == "deploy-setup" and ahead is not None:
        manifest_problem = check_branch_manifest(name, meta["branch"], cfg)
        if manifest_problem:
            warnings.append(f"deploy.toml: {manifest_problem} (no preview; ask the agent to fix it: "
                            f"skyard run {name} -s {session} -p \"...\")")
    rec["warning"] = "; ".join(warnings) or None
    write_json(run_path(run_id), rec)
    meta.update({"last_used": now(), "runs": meta["runs"] + 1, "last_run": run_id})
    write_json(f"{sess_dir(name, session)}/meta.json", meta)
    audit("run_end", project=name, session=session, run=run_id, status=status,
          exit_code=rc, ahead=ahead)
    if rec["mode"] == "headless":
        ok, info = notify(cfg, run_payload(rec))
        if ok is not None:
            rec["notified"] = ok
            write_json(run_path(run_id), rec)
            audit("notify", project=name, run=run_id, ok=ok, info=info)
    if ahead and rec["mode"] != "review":
        try:
            maybe_review(name, session)
        except (OSError, SystemExit, DeployError) as e:
            say(f"review not started: {e}", "warn")
        try:
            maybe_test(name, session)
        except (OSError, SystemExit, DeployError) as e:
            say(f"tests not started: {e}", "warn")
    if ahead and not manifest_problem:
        url = maybe_preview(name, session)
        if url:
            rec["preview_url"] = url
            write_json(run_path(run_id), rec)
    return rec
