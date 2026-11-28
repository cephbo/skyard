# skyard: ops - Running the factory: backups and restore, watching prod, fix runs, maintenance.
# Part of the skyard CLI: bin/skyard loads lib/skyard/*.py in order into one namespace,
# so every part sees everything defined in the parts before it (and, at run time, after it).


def require_code(what):
    """An authenticator code for something that overrides a guard (not needed in an approved
    request: that one had its code)."""
    if os.environ.get("SKYARD_APPROVED"):
        return
    if not sys.stdin.isatty():
        die(f"{what} needs an authenticator code: run it at a terminal, or request it (skyard request ...)")
    code = input(f"Authenticator code to {what}: ")
    try:
        otp_verify(load_config(), code, what)
    except ApprovalError as e:
        die(str(e))


# --- Backups and restore -----------------------------------------------------------------
# Before every prod deploy, skyard archives prod's data volumes ({stamp}-prod-<service>.tar.gz)
# and dumps its database ({stamp}-prod-postgres.sql.gz) into /srv/skyard/backups/<project>/,
# keeping the newest backup_keep of each. Files from one deploy share their stamp: a backup is
# that set. `skyard restore` puts one back into prod (only prod: prod data never goes anywhere
# else), after taking a fresh backup first, so a restore can be undone the same way.
# [backups] copy_command copies the directory elsewhere after each backup (rsync, rclone, ...).

BACKUP_RE = re.compile(r"^(\d{8}-\d{6})-prod-([a-z0-9-]+)\.(tar\.gz|sql\.gz)$")


def backup_sets(name):
    """{stamp: [(kind "volume"|"postgres", service, file, bytes)]}, newest first."""
    bdir = f"{BACKUPS_ROOT}/{name}"
    sets = {}
    for f in sorted(os.listdir(bdir)) if os.path.isdir(bdir) else []:
        m = BACKUP_RE.match(f)
        if not m:
            continue
        kind = "postgres" if m.group(3) == "sql.gz" else "volume"
        sets.setdefault(m.group(1), []).append((kind, m.group(2), f, os.path.getsize(f"{bdir}/{f}")))
    return dict(sorted(sets.items(), reverse=True))


def stamp_time(stamp):
    when = dt.datetime.strptime(stamp, "%Y%m%d-%H%M%S").replace(tzinfo=dt.timezone.utc)
    return local_time(when.isoformat())


def fmt_bytes(n):
    for unit in ("B", "kB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n} B"


def copy_backups(cfg, name, say):
    """[backups] copy_command, after a backup: copies the project's backup directory elsewhere.
    Returns an error text, or None."""
    cmd = (cfg.get("backup_copy_command") or "").strip()
    if not cmd:
        return None
    bdir = f"{BACKUPS_ROOT}/{name}"
    line = cmd.replace("{dir}", shlex.quote(bdir)).replace("{project}", shlex.quote(name))
    say(f"copying the backups: {line}")
    try:
        r = subprocess.run(["sh", "-c", line], capture_output=True, text=True, timeout=3600)
    except subprocess.TimeoutExpired:
        return "the copy command took longer than an hour"
    if r.returncode != 0:
        return f"the copy command failed (exit {r.returncode}): {(r.stderr or r.stdout).strip()[-500:]}"
    return None


def backup_stamp():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d-%H%M%S")


def backup_prod(cfg, name, services, pg, say):
    """A full backup of prod (data volumes and database, under one stamp: one backup), then the
    copy. Used before deploys and restores."""
    stamp = backup_stamp()
    while any(f.startswith(stamp) for f in os.listdir(f"{BACKUPS_ROOT}/{name}")) \
            if os.path.isdir(f"{BACKUPS_ROOT}/{name}") else False:
        time.sleep(1)   # a restore right after a deploy: don't add to that backup
        stamp = backup_stamp()
    backup_volumes(cfg, name, "prod", services, say, stamp)
    if pg:
        backup_postgres(cfg, name, say, stamp)
    err = copy_backups(cfg, name, say)
    if err:
        say(f"warning: {err}")
        notify(cfg, {"event": "backup_copy_failed", "project": name, "instance": "prod",
                     "status": "backup copy FAILED", "task": "copy the backups", "message": err}, kind="deploy")


def cmd_backups(a):
    require_root()
    require_project(a.name)
    sets = backup_sets(a.name)
    if a.copy:
        err = copy_backups(load_config(a.name), a.name, lambda m: print(f"[skyard] {m}"))
        if err:
            die(err)
        if not (load_config(a.name).get("backup_copy_command") or "").strip():
            die("no [backups] copy_command in /etc/skyard/skyard.toml")
        print("Copied.")
        return
    if a.json:
        print(json.dumps([{"backup": s, "time": stamp_time(s),
                           "files": [{"kind": k, "service": svc, "file": f, "bytes": b} for k, svc, f, b in fs]}
                          for s, fs in sets.items()], indent=2))
        return
    if not sets:
        print(f"No backups of {a.name} yet: they're made before each prod deploy, of its data volumes and "
              "database (if it has any).")
        return
    rows = [{"backup": s, "time": stamp_time(s),
             "contents": ", ".join(("database" if k == "postgres" else f"{svc} volume") for k, svc, _, _ in fs),
             "size": fmt_bytes(sum(b for *_, b in fs))} for s, fs in sets.items()]
    print_table(rows, ["backup", "time", "contents", "size"])
    print(f"\nIn {BACKUPS_ROOT}/{a.name}. Put one back into prod: skyard restore {a.name} <backup>")


def restore_volume(cfg, name, svc, spec, path):
    vol = f"skyard-{name}-prod-{svc}-data"
    bdir = os.path.dirname(path)
    docker("run", "--rm", "--network", "none", "--cap-drop=ALL", "--security-opt", "no-new-privileges",
           "--user", f"{APPS_UID}:{APPS_UID}", "-v", f"{vol}:/d", "-v", f"{bdir}:/b:ro",
           "--entrypoint", "sh", cfg["runtimes"][spec["runtime"]]["run"], "-c",
           f"find /d -mindepth 1 -delete && tar xzf /b/{shlex.quote(os.path.basename(path))} -C /d",
           timeout=3600)


def restore_postgres(name, path):
    psql(name, "prod", "DROP DATABASE IF EXISTS app WITH (FORCE)")
    psql(name, "prod", "CREATE DATABASE app OWNER app")
    psql(name, "prod", "REVOKE ALL ON DATABASE app FROM PUBLIC")
    with open(path, "rb") as f:
        r = subprocess.run(["docker", "exec", "-i", pg_container(name, "prod"), "sh", "-c",
                            "gunzip | psql -q -v ON_ERROR_STOP=1 -U postgres -d app"],
                           stdin=f, capture_output=True, timeout=3600)
    if r.returncode != 0:
        raise DeployError(f"restoring the database failed: {git_error(r.stderr.decode(errors='replace'))}")


def cmd_restore(a):
    """skyard restore <project> <backup>: put a backup back into prod."""
    require_root()
    require_project(a.name)
    sets = backup_sets(a.name)
    stamp = a.backup
    if stamp not in sets:
        die(f"no backup {stamp} of {a.name}: skyard backups {a.name}")
    st = instance_state(a.name, "prod")
    if not st:
        die(f"{a.name} prod isn't deployed")
    cfg = load_config(a.name)
    services = st["services"]
    manifest = repo_file(a.name, st["commit"], "deploy.toml")
    pg = postgres_spec(manifest, cfg) if manifest else None
    files = sets[stamp]
    for kind, svc, f, _ in files:
        if kind == "volume" and not (svc in services and services[svc].get("data")):
            die(f"backup {stamp} has data of service {svc}, which prod doesn't have (anymore)")
        if kind == "postgres" and not pg:
            die(f"backup {stamp} has a database, but prod has no [postgres]")
    what = ", ".join("database" if k == "postgres" else f"{svc} volume" for k, svc, _, _ in files)
    if not os.environ.get("SKYARD_APPROVED"):
        say(f"This replaces prod's {what} with the backup from {stamp_time(stamp)}. "
            "Prod is stopped meanwhile, and backed up first.", "warn")
    require_code(f"restore {a.name} prod from {stamp}")
    fd = deploy_lock(a.name, "prod")
    if fd is None:
        die(f"a deploy of {a.name} prod is running: try again when it's done")
    out = lambda m: print(f"[skyard] {m}", flush=True)
    containers = [c for c in instance_containers(a.name, "prod")]
    try:
        out("backing up prod as it is now (so this can be undone)")
        backup_prod(cfg, a.name, services, pg, out)
        out(f"stopping prod ({len(containers)} containers)")
        for c in containers:
            docker("stop", "-t", "20", c, check=False)
        bdir = f"{BACKUPS_ROOT}/{a.name}"
        for kind, svc, f, _ in files:
            out(f"restoring {'the database' if kind == 'postgres' else f'the {svc} volume'} from {f}")
            if kind == "postgres":
                restore_postgres(a.name, f"{bdir}/{f}")
            else:
                restore_volume(cfg, a.name, svc, services[svc], f"{bdir}/{f}")
    except (DeployError, subprocess.CalledProcessError, OSError) as e:
        for c in containers:
            docker("start", c, check=False)
        audit("restore", project=a.name, backup=stamp, ok=False, error=str(e)[:500])
        die(f"the restore failed, prod is started again as it was where nothing was restored yet: {e}")
    finally:
        os.close(fd)
    for c in containers:
        docker("start", c, check=False)
    audit("restore", project=a.name, backup=stamp, ok=True)
    notify(cfg, {"event": "restore", "project": a.name, "instance": "prod", "status": "restored",
                 "task": f"restore prod from {stamp}", "message": f"prod's {what} now come from {stamp_time(stamp)}",
                 "url": f"https://{st.get('domain') or ''}"}, kind="deploy")
    say(f"Restored prod's {what} from {stamp_time(stamp)}. What it had before is the newest backup.", "ok")


# --- Watching prod -------------------------------------------------------------------------
# The autodeploy timer asks each prod's web services for their health path (on 127.0.0.1,
# never through the router), and notifies once when one fails twice in a row, and once when
# it's back. [deploy] watch = false turns it off per project.

WATCH_FAILS = 2


def watch_path(name):
    return f"{STATE}/{name}/watch.json"


def prod_health(st):
    """[(service, ok, detail)] for prod's http services."""
    out = []
    for svc, spec in (st.get("services") or {}).items():
        if spec.get("type") != "http":
            continue
        port = (st.get("ports") or {}).get(svc)
        if not port:
            continue
        try:
            status = health_status(port, spec.get("health") or "/")
            out.append((svc, status < 400, f"HTTP {status}"))
        except (OSError, http.client.HTTPException) as e:
            out.append((svc, False, type(e).__name__ if not str(e) else str(e)[:120]))
    return out


def watch_prod(name, cfg):
    st = instance_state(name, "prod")
    if not st or not cfg.get("watch_prod", True):
        return None
    w = read_json(watch_path(name), {}) or {}
    results = prod_health(st)
    if not results:
        return None
    bad = [f"{svc}: {d}" for svc, ok, d in results if not ok]
    url = f"https://{st.get('domain')}" if st.get("domain") else ""
    if bad:
        w["fails"] = w.get("fails", 0) + 1
        w.setdefault("since", now())
        w["detail"] = "; ".join(bad)
        if w["fails"] >= WATCH_FAILS and not w.get("notified"):
            ok, _ = notify(cfg, {"event": "prod_down", "project": name, "instance": "prod", "status": "prod DOWN",
                                 "task": "health check", "url": url,
                                 "message": f"{w['detail']} (since {local_time(w['since'])}). "
                                            f"Look: skyard logs {name} prod; skyard redeploy {name} prod"},
                           kind="deploy")
            w["notified"] = True
            audit("prod_down", project=name, detail=w["detail"])
    else:
        if w.get("notified"):
            notify(cfg, {"event": "prod_up", "project": name, "instance": "prod", "status": "prod is back",
                         "task": "health check", "url": url,
                         "message": f"down from {local_time(w['since'])} until now"}, kind="deploy")
            audit("prod_up", project=name)
        w = {}
    os.makedirs(f"{STATE}/{name}", exist_ok=True)
    write_json(watch_path(name), w)
    return w


# --- Fix runs ---------------------------------------------------------------------------------
# When a session's tests fail or its review blocks, a run in the same session can get the test
# output or the findings as its task. `skyard fix` starts one by hand; [agent] auto_fix = N
# starts up to N in a row by themselves (counting since the last run someone started). A fix run
# commits like any run, so the tests and the review start again; nothing is ever merged by it.

FIX_PROMPT = """The {what} of your last commits failed. Find the cause and fix it in the code, then
commit. Don't weaken, skip or delete tests, and don't argue with the review: change the code so
the problem is gone. If a finding is wrong, explain why in your final message and change nothing
for it.

--- {what} ---
{detail}
"""


def fix_prompt(name, session):
    """The task of a fix run for a session, or None if its tests and review didn't fail."""
    base, tip = merge_range(name, session)
    if not tip or base == tip:
        return None
    head, _ = test_range(name, session)
    tr = test_for(name, head, tip) if head else None
    if tr and tr["status"] == "failed":
        run = load_run(tr["run"]) if os.path.exists(run_path(tr["run"])) else {}
        if run.get("exit_code") is not None:   # the tests ran and failed (not: couldn't run)
            return FIX_PROMPT.format(what="tests", detail=(run.get("message") or "")[-3000:])
    rv = review_for(name, base, tip)
    if rv and rv["status"] == "block":
        run = load_run(rv["run"]) if os.path.exists(run_path(rv["run"])) else {}
        return FIX_PROMPT.format(what="code review", detail=(run.get("message") or "")[-3000:])
    return None


def start_fix(name, session, auto=False):
    prompt = fix_prompt(name, session)
    if not prompt:
        return None
    rec = start_run(name, session, prompt, purpose="auto-fix" if auto else "fix")
    if auto:   # counted once it started (a busy session doesn't use up a try)
        meta = require_session(name, session)
        meta["auto_fixes"] = meta.get("auto_fixes", 0) + 1
        write_json(f"{sess_dir(name, session)}/meta.json", meta)
    return rec


def maybe_fix(name, session):
    """After tests failed or a review blocked: a fix run, if [agent] auto_fix allows another."""
    cfg = load_config(name)
    limit = int(cfg.get("auto_fix") or 0)
    if not session or limit <= 0:
        return None
    meta = read_json(f"{sess_dir(name, session)}/meta.json")
    if not meta or meta.get("auto_fixes", 0) >= limit:
        return None
    try:
        rec = start_fix(name, session, auto=True)
    except SystemExit:   # busy (a run, a terminal), or out of date: the next result tries again
        return None
    if rec:
        audit("auto_fix", project=name, session=session, run=rec["run"])
    return rec


def cmd_fix(a):
    require_root()
    require_project(a.name)
    session = resolve_session_ref(a.name, a.session)
    require_session(a.name, session)
    rec = start_fix(a.name, session)
    if not rec:
        die(f"session {session}: its tests and review didn't fail, nothing to fix")
    if a.json:
        print(json.dumps({"run": rec["run"], "project": a.name, "session": session}))
    else:
        say(f"Started fix run {rec['run']}. Follow it: skyard logs {rec['run']}", "ok")


# --- Maintenance ----------------------------------------------------------------------------
# [maintenance] every_days = N starts a headless run in a new session every N days (from the
# autodeploy timer) with a routine task: by default, update the dependencies. Its tests and
# review run as for any session; you merge it, or drop it. No new one starts while the last one
# still has unmerged commits.

MAINTENANCE_PROMPT = """Routine maintenance. Update the project's dependencies to their newest
versions that work (lock files too), and fix what the updates break. Run the tests if there are
any. Commit, with a message that lists what was updated. Change no features. If nothing needs
updating, change nothing and say so."""


def maintenance_path(name):
    return f"{STATE}/{name}/maintenance.json"


def start_maintenance(name, cfg):
    prompt = (cfg.get("maintenance_prompt") or "").strip() or MAINTENANCE_PROMPT
    rec = start_run(name, None, prompt, title=f"maintenance {local_time(now())[:10]}", purpose="maintenance")
    write_json(maintenance_path(name), {"last": now(), "session": rec["session"], "run": rec["run"]})
    audit("maintenance", project=name, session=rec["session"], run=rec["run"])
    return rec


def maybe_maintenance(name, cfg):
    days = int(cfg.get("maintenance_days") or 0)
    if days <= 0:
        return None
    m = read_json(maintenance_path(name), {}) or {}
    if m.get("last") and age_seconds(m["last"]) < days * 86400:
        return None
    if m.get("session") and os.path.isdir(sess_dir(name, m["session"])):
        meta = read_json(f"{sess_dir(name, m['session'])}/meta.json") or {}
        base, tip = merge_range(name, m["session"])
        if meta and tip and base != tip and not session_merged(gitdir(name), meta, meta["base_branch"]):
            return None   # the last one waits for you: merge or drop it first
    try:
        return start_maintenance(name, cfg)
    except SystemExit:
        return None


def cmd_maintain(a):
    require_root()
    require_project(a.name)
    rec = start_maintenance(a.name, load_config(a.name))
    if a.json:
        print(json.dumps({"run": rec["run"], "project": a.name, "session": rec["session"]}))
    else:
        say(f"Started maintenance run {rec['run']} (session {rec['session']}). "
            f"Follow it: skyard logs {rec['run']}", "ok")
