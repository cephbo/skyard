# skyard: cmd_lifecycle - Commands: lifecycle (doctor, prune, rm, rename, config, wait ...).
# Part of the skyard CLI: bin/skyard loads lib/skyard/*.py in order into one namespace,
# so every part sees everything defined in the parts before it (and, at run time, after it).

# --- Commands: lifecycle -----------------------------------------------------

def busy_sessions(name):
    """Sessions of a project that currently hold a run lock."""
    root = f"{STATE}/{name}/sessions"
    busy = []
    for s in (os.listdir(root) if os.path.isdir(root) else []):
        if not ID_RE.match(s) or not os.path.isdir(f"{root}/{s}"):
            continue
        fd = lock_session(name, s)
        if fd is None:
            busy.append(s)
        else:
            os.close(fd)
    return busy


def run_is_stale(rec):
    """A run marked running whose session lock nobody holds (worker died)."""
    if rec["status"] != "running":
        return False
    if rec.get("kind") in ("review", "test"):   # their worker holds the run's own lock file
        try:
            fd = os.open(run_path(rec["run"], "lock"), os.O_RDWR)
        except OSError:
            return True
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True    # nobody holds it: the worker is gone
        except OSError:
            return False
        finally:
            os.close(fd)
    if rec.get("kind") == "deploy":
        fd = deploy_lock(rec["project"], rec["instance"])
        if fd is None:
            return False
        os.close(fd)
        return read_json(run_path(rec["run"]), {}).get("status") == "running"
    if not os.path.isdir(sess_dir(rec["project"], rec["session"])):
        return True    # its session is gone (dropped or removed): nothing can be running
    fd = lock_session(rec["project"], rec["session"])
    if fd is None:
        return False
    os.close(fd)
    return read_json(run_path(rec["run"]), {}).get("status") == "running"


def project_runs(name):
    out = []
    if os.path.isdir(RUNS_DIR):
        for f in os.listdir(RUNS_DIR):
            if f.endswith(".json"):
                r = read_json(f"{RUNS_DIR}/{f}")
                if r and r.get("project") == name:
                    out.append(r)
    return out


def delete_run_files(run_id):
    for ext in ("json", "out", "log", "worker.log", "stop", "lock"):
        try:
            os.unlink(run_path(run_id, ext))
        except FileNotFoundError:
            pass


def confirm(prompt, expected, assume_yes):
    if assume_yes:
        return
    if not sys.stdin.isatty():
        die("refusing without a terminal; pass --yes to confirm")
    if input(prompt).strip() != expected:
        die("aborted")


def project_paths(name):
    """Every place named after the project. rename moves them all, rm deletes them all: prune
    only walks projects that exist, so anything left under an old name would stay forever."""
    paths = [gitdir(name), proj_etc(name), f"{WS_ROOT}/{name}", f"{STATE}/{name}",
             f"{RELEASES}/{name}", f"{CACHE_ROOT}/{name}", f"{BACKUPS_ROOT}/{name}"]
    for ws in sorted(os.listdir(EDITOR_ROOT)) if os.path.isdir(EDITOR_ROOT) else []:
        if ws != "tools" and os.path.isdir(f"{EDITOR_ROOT}/{ws}"):
            paths.append(f"{EDITOR_ROOT}/{ws}/{name}")   # editor data per workstation
    return paths


def project_volumes(name):
    return owned_volumes(name)


def requests_naming(name):
    """Approval requests still waiting that name the project (they'd run with the old name)."""
    return [r for r in all_requests() if r.get("status") in ("queued", "pending") and r.get("project") == name]


def cmd_rm(a):
    require_root()
    require_project(a.name)
    busy = busy_sessions(a.name)
    if busy:
        die(f"sessions still running: {', '.join(busy)}; stop them first (skyard runs {a.name})")
    paths = project_paths(a.name)
    runs = project_runs(a.name)
    print(f"This permanently deletes project '{a.name}':")
    for pth in paths:
        if os.path.lexists(pth):
            print(f"  {pth}" + ("   (prod data backups)" if pth.startswith(BACKUPS_ROOT) else ""))
    print(f"  {len(runs)} run record(s) in {RUNS_DIR}, and its lines in the cost ledger")
    volumes = project_volumes(a.name)
    if volumes:
        print(f"  Docker volumes: {', '.join(volumes)}")
    deployed = all_instances(a.name)
    if deployed:
        print(f"  deployments: {', '.join(s['instance'] for s in deployed)} (containers, data, router entries)")
    if a.backup:
        print(f"A mirror of the repo is saved to {a.backup} first.")
    else:
        print("No backup will be made (use --backup <path>). The audit log is kept.")
    confirm("Type the project name to confirm: ", a.name, a.yes)

    if a.backup:
        dest = os.path.abspath(a.backup)
        if os.path.exists(dest):
            die(f"{dest} already exists")
        subprocess.run(["git", "-c", f"safe.directory={gitdir(a.name)}", "clone", "-q", "--mirror",
                        gitdir(a.name), dest], check=True)
        user = os.environ.get("SUDO_USER")
        if user and user != "root":
            pw = pwd.getpwnam(user)
            lchown_tree(dest, pw.pw_uid, pw.pw_gid)
        print(f"Backup written to {dest}")
    cfg = load_config(a.name)
    for st in all_instances(a.name):
        try:
            undeploy_instance(cfg, a.name, st["instance"], purge=True)
        except DeployError as e:
            print(f"skyard: warning: {st['instance']}: {e}", file=sys.stderr)
    remove_pg_servers(a.name)
    leftovers = project_volumes(a.name)
    if leftovers:
        docker("volume", "rm", *leftovers, check=False)
    for pth in paths:
        if os.path.lexists(pth):
            remove_path(pth)
    for req in requests_naming(a.name):   # they'd only fail later
        req.update({"status": "rejected", "rejected": now(), "reason": "project removed"})
        write_json(approval_path(req["id"]), req)
    drop_egress_token(a.name)
    for r in runs:
        delete_run_files(r["run"])
    drop_costs(lambda p: p != a.name)
    audit("project_rm", project=a.name, backup=a.backup, runs=len(runs))
    print(f"Project '{a.name}' removed.")


def cmd_rename(a):
    require_root()
    require_project(a.name)
    check_name(a.new)
    if a.new == "prune":
        die("'prune' is a reserved word; choose another project name")
    pairs = list(zip(project_paths(a.name), project_paths(a.new)))
    if os.path.isdir(proj_etc(a.new)) or any(os.path.lexists(new) for _, new in pairs):
        die(f"'{a.new}' is already taken")
    waiting = requests_naming(a.name)
    if waiting:
        die(f"approval requests for {a.name} are still waiting: {', '.join(r['id'] for r in waiting)}; "
            "approve or reject them first (they would run with the old name)")
    busy = busy_sessions(a.name)
    if busy:
        die(f"sessions still running: {', '.join(busy)}; stop them first")
    if all_instances(a.name) or pg_servers(a.name):
        die(f"{a.name} has deployments; remove them first (skyard undeploy), since their names "
            f"and URLs contain the project name")
    volumes = project_volumes(a.name)
    for old, new in pairs:
        if os.path.lexists(old):
            os.rename(old, new)
    rename_egress_token(a.name, a.new)
    root = f"{STATE}/{a.new}/sessions"
    for s in (os.listdir(root) if os.path.isdir(root) else []):
        meta = read_json(f"{root}/{s}/meta.json")
        if meta:
            meta["project"] = a.new
            write_json(f"{root}/{s}/meta.json", meta)
    runs = project_runs(a.name)
    for r in runs:
        r["project"] = a.new
        write_json(run_path(r["run"]), r)
    toml_path = f"{proj_etc(a.new)}/project.toml"
    with open(toml_path, encoding="utf-8") as f:
        text = f.read()
    with open(toml_path, "w", encoding="utf-8") as f:
        f.write(text.replace(f'# Project "{a.name}".', f'# Project "{a.new}".', 1))
    audit("project_rename", project=a.new, old=a.name, runs=len(runs))
    print(f"Renamed '{a.name}' to '{a.new}' (sessions, branches and history kept).")
    if volumes:
        print(f"Kept under the old name (Docker can't rename volumes): {', '.join(volumes)}. Remove them "
              f"with docker volume rm when you no longer need their data.")
    print("Nothing changes on GitHub: the repo, its branches and pull requests keep their names.")
    print("In your own checkout, if you use one:")
    print(f"  git remote set-url skyard {gitdir(a.new)}")


def cmd_log(a):
    require_root()
    require_project(a.name)
    cfg = load_config(a.name)
    sync_base(a.name, cfg)
    args = ["log", f"-n{a.n}", "--format=%H%x1f%cs%x1f%an%x1f%s"]
    if a.session:
        branch_tip(gitdir(a.name), a.session)
        rev = [f"refs/heads/{cfg['branch']}..{branch_ref(gitdir(a.name), a.session)}"]
    else:
        rev = [f"refs/heads/{cfg['branch']}"]
        if not a.all_commits:
            args.append("--first-parent")
    out = git(gitdir(a.name), *args, *rev).stdout
    rows = [dict(zip(["commit", "date", "author", "subject"], line.split("\x1f")))
            for line in out.splitlines() if line]
    if a.json:
        print(json.dumps(rows, indent=2, ensure_ascii=False))
        return
    for r in rows:
        print(f"{r['commit'][:10]}  {r['date']}  {r['author'][:18]:18}  {r['subject']}")


def cmd_logs(a):
    require_root()
    dep = deployment_ref(a.run)
    if dep and not getattr(a, "deploy", False):
        return deployment_logs(*dep, getattr(a, "service", None), a.tail or 100)
    if getattr(a, "deploy", False) and not dep:
        die("--deploy goes with <project> staging|prod|preview-<session>")
    if getattr(a, "service", None):
        die("--service goes with <project> staging|prod|preview-<session>")
    if isinstance(a.run, list):
        a.run = resolve_run_args(a.run)
    rec = load_run(a.run)
    a.run = rec["run"]
    if rec.get("kind") not in ("deploy", "review") and not getattr(a, "raw", False):
        lines = run_conversation_lines(rec, getattr(a, "all_runs", False), getattr(a, "full", False),
                                       getattr(a, "thinking", False))
        if lines:
            print("\n".join(lines[-a.tail:] if a.tail else lines))
            return
        if rec["mode"] == "interactive":
            print("(no conversation found for this run in pi's files)")
            return
    for ext, label in (("out", "output"), ("log", "errors"), ("worker.log", "worker")):
        pth = run_path(a.run, ext)
        if not os.path.exists(pth):
            continue
        with open(pth, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
        if not lines:
            continue
        print(f"===== {label} ({len(lines)} lines) =====")
        print("\n".join(lines[-a.tail:] if a.tail else lines))
    if rec["mode"] == "interactive":
        print("(interactive runs keep no output log)")


def cmd_sync(a):
    require_root()
    require_project(a.name)
    if not a.session:   # the whole project: what the timer does every few minutes
        cfg = load_config(a.name)
        if not gh_repo(cfg):
            die(f"{a.name} isn't in GitHub mode, so there's nothing to fetch. "
                f"skyard sync {a.name} <session> exports a session's branch.")
        sync_base(a.name, cfg, strict=True)
        merged = gh_check_merged_prs(a.name, cfg)
        print(f"{a.name}: {cfg['branch']} fetched from GitHub; "
              + (f"merged there: {', '.join(merged)}" if merged else "no newly merged pull requests"))
        return
    meta = require_session(a.name, a.session)
    fd = lock_session(a.name, a.session)
    if fd is None:
        die(f"session {a.session} is busy with a run; its branch is exported when the run ends")
    try:
        ahead = export_branch(a.name, a.session, meta, load_config(a.name))
    finally:
        os.close(fd)
    if ahead is None:
        die("export failed (see the warning above)")
    print(f"{meta['branch']}: {ahead} commit(s) ahead of {meta['base_branch']}.")
    cfg = load_config(a.name)
    if gh_repo(cfg):
        sync_base(a.name, cfg)
        if a.session in gh_check_merged_prs(a.name, cfg):
            print(f"Its pull request was merged on GitHub: session {a.session} counts as merged.")
            return
    if ahead and gh_repo(cfg):
        last = read_json(run_path(meta["last_run"])) if meta.get("last_run") else None
        rec = last or {"run": "-", "status": "manual", "prompt": meta["title"], "message": ""}
        pr, err = gh_publish(a.name, a.session, meta, rec, cfg)
        if pr is None:
            die(err)
        print(f"Pull request: {pr['url']}")


def history_path(name):
    return f"{STATE}/{name}/history.jsonl"


def record_history(name, meta, outcome):
    """One line about a session that's about to be deleted (dropped, or pruned after a merge):
    `sessions -a` and the UI's `a` list it, read-only. The workspace and branch go."""
    gd = gitdir(name)
    ref = branch_ref(gd, meta["session"])
    r = git(gd, "rev-list", "--count", f"refs/heads/{meta['base_branch']}..{ref}", check=False) if ref else None
    cost, runs, _ = cost_sum(name, meta["session"])
    line = {"session": meta["session"], "title": meta.get("title"), "outcome": outcome,
            "created": meta.get("created"), "ended": now(), "base_branch": meta.get("base_branch"),
            "commits": int(r.stdout.strip()) if r is not None and r.returncode == 0 else None,
            "merged": meta.get("merged"), "pr": (meta.get("pr") or {}).get("url"),
            "cost": round(cost, 6), "runs": runs}
    os.makedirs(f"{STATE}/{name}", exist_ok=True)
    fd = os.open(history_path(name), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "a") as f:
        f.write(json.dumps(line) + "\n")


def history_rows(name, limit=100):
    """The last sessions that are gone, newest first, shaped like session_rows' rows."""
    path = history_path(name)
    if not os.path.exists(path):
        return []
    rows = []
    with open(path, encoding="utf-8", errors="replace") as f:
        lines = f.readlines()[-limit:]
    for line in reversed(lines):
        try:
            h = json.loads(line)
        except ValueError:
            continue
        h["title"] = h.get("title") or ""
        h["created"] = h.get("created") or h.get("ended") or now()
        rows.append({**h, "history": True, "is_merged": True, "container_running": False, "state": "-",
                     "dev": "-", "ahead": h.get("commits"), "last_used": h.get("ended"),
                     "merge": "merged · gone" if h.get("outcome") == "merged" else "dropped",
                     "runs": h.get("runs") or 0, "review": None})
    return rows


def remove_session(name, session):
    """Remove a session completely: preview, branch, workspace, its run records (caller holds it)."""
    gd = gitdir(name)
    subprocess.run(["docker", "rm", "-f", session_container(name, session)], capture_output=True)
    try:
        drop_preview(name, session)
    except DeployError as e:
        print(f"skyard: warning: could not remove the preview of {session}: {e}", file=sys.stderr)
    ref = branch_ref(gd, session)
    if ref:
        git(gd, "update-ref", "-d", ref)
    if os.path.lexists(ws_dir(name, session)):
        remove_path(ws_dir(name, session))
    for r in session_runs(name, session, deploys=True):
        delete_run_files(r["run"])
    shutil.rmtree(sess_dir(name, session))


def prune_sessions(names, aggressive, dry, days=IDLE_EMPTY_DAYS):
    """Merged sessions after MERGED_KEEP_DAYS; with aggressive (-a) also sessions without any
    commit unused for `days`. Never sessions with unmerged commits, nor busy ones."""
    removed, kept = [], []
    for name in names:
        gd, cfg = gitdir(name), load_config(name)
        root = f"{STATE}/{name}/sessions"
        for s in sorted(os.listdir(root) if os.path.isdir(root) else []):
            meta = read_json(f"{root}/{s}/meta.json")
            if not meta:
                continue
            merged = session_merged(gd, meta, cfg["branch"])
            ref = branch_ref(gd, s)
            r = git(gd, "rev-list", "--count", f"refs/heads/{cfg['branch']}..{ref}", check=False) if ref else None
            if r is not None and r.returncode != 0:
                kept.append(f"{name} {s} (git: {r.stderr.strip()[:80]}; try again later)")
                continue   # unknown: keep it, and go on with the others
            ahead = int(r.stdout.strip()) if r is not None else 0
            idle = age_seconds(meta["last_used"])
            if merged:
                due = idle >= MERGED_KEEP_DAYS * 86400
            elif ahead:
                if aggressive and idle >= days * 86400:
                    kept.append(f"{name} {s} ({ahead} unmerged commit(s): merge or drop it)")
                continue
            else:
                due = aggressive and idle >= days * 86400
            if not due:
                continue
            fd = lock_session(name, s)
            if fd is None:
                continue
            try:
                if not dry:
                    record_history(name, meta, "merged" if merged else "pruned")
                    remove_session(name, s)
            finally:
                os.close(fd)
            removed.append(f"{name} {s}  {meta['title'][:50]}" + ("  (merged)" if merged else "  (no commits)"))
    if removed and not dry:
        audit("prune_sessions", sessions=removed)
    return removed, kept


def prune_runs(names, dry, days=RUNS_KEEP_DAYS):
    """Finished run records older than `days`, and those of sessions that no longer exist."""
    n = 0
    for name in names:
        sessions = set(all_session_ids(name))
        for r in project_runs(name):
            if r["status"] == "running" and not run_is_stale(r):
                continue
            gone = (r.get("kind") not in ("deploy", "review") and r.get("session")
                    and r["session"] not in sessions)
            if gone or age_seconds(r.get("ended") or r["started"]) >= days * 86400:
                if not dry:
                    delete_run_files(r["run"])
                n += 1
        for d in (reviews_dir(name), tests_dir(name)):   # results of old commits: a few bytes each
            for f in sorted(os.listdir(d)) if os.path.isdir(d) and not dry else []:
                if time.time() - os.path.getmtime(f"{d}/{f}") >= days * 86400:
                    os.remove(f"{d}/{f}")
    return n


def prune_releases(names, dry, days=RUNS_KEEP_DAYS):
    removed = []
    for name in names:
        keep = set()
        for st in all_instances(name):
            keep |= set(st.get("history", [])) | {st["release"]}
        rroot = f"{RELEASES}/{name}"
        for rel in sorted(os.listdir(rroot)) if os.path.isdir(rroot) else []:
            if rel not in keep and time.time() - os.path.getmtime(f"{rroot}/{rel}") >= days * 86400:
                if not dry:
                    remove_path(f"{rroot}/{rel}")
                removed.append(f"{name}/{rel}")
    return removed


def prune_names(name):
    if name:
        require_project(name)
        return [name]
    return sorted(os.listdir(PROJECTS_ETC)) if os.path.isdir(PROJECTS_ETC) else []


def report_sessions(removed, kept, dry):
    verb = "Would remove" if dry else "Removed"
    print(f"{verb} {len(removed)} session(s).")
    for s in removed:
        print(f"  - {s}")
    for s in kept:
        print(f"  kept {s}")


def cmd_prune(a):
    """skyard prune: everything that is finished. The timer runs it too."""
    require_root()
    names = prune_names(a.name)
    if not a.dry_run:
        stop_expired_containers()
    removed, kept = prune_sessions(names, a.all, a.dry_run, a.days)
    runs = prune_runs(names, a.dry_run)
    releases = prune_releases(names, a.dry_run)
    report_sessions(removed, kept, a.dry_run)
    verb = "Would remove" if a.dry_run else "Removed"
    print(f"{verb} {runs} run record(s) and {len(releases)} unused release(s).")
    if a.name:
        return   # Docker leftovers belong to no single project
    leftovers = docker_leftovers()
    if leftovers and not a.dry_run:
        subprocess.run(["docker", "rm", *[cid for cid, _ in leftovers]], capture_output=True)
    if leftovers:
        print(f"{verb} {len(leftovers)} stopped skyard container(s): {', '.join(n for _, n in leftovers[:5])}"
              + (" …" if len(leftovers) > 5 else ""))
    images = unused_images()
    if not images:
        return
    size = human_size(sum(i["size"] for i in images))
    what = f"{len(images)} unused Docker image(s) ({size})"
    if a.dry_run:
        print(f"Would remove {what} with --images (or when asked at a terminal):")
        for i in images:
            print(f"  {i['name']}")
        return
    go = getattr(a, "images", False)
    if not go and sys.stdin.isatty() and sys.stdout.isatty():
        for i in images:
            print(f"  {i['name']}  {human_size(i['size'])}")
        go = input(f"Also remove {what}? [y/N] ").strip().lower() in ("y", "yes")
    if go:
        gone = [i for i in images if subprocess.run(["docker", "image", "rm", i["ref"]],
                                                    capture_output=True).returncode == 0]
        audit("prune_images", images=[i["name"] for i in gone])
        print(f"Removed {len(gone)} Docker image(s) ({human_size(sum(i['size'] for i in gone))}).")


DISK_FREE_MIN = 0.15           # warn below this share of free space
RECLAIM_WARN = 2 * 1000 ** 3   # warn above this much reclaimable in Docker images


def parse_size(text):
    """Docker's sizes ("12.3GB", "512kB", "0B") in bytes; 0 if unknown."""
    m = re.match(r"\s*([\d.]+)\s*([kKMGT]?)B", text or "")
    if not m:
        return 0
    return int(float(m[1]) * {"": 1, "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9, "T": 1e12}[m[2]])


def run_limited(cmd, timeout):
    """subprocess.run without blocking forever: exit code 124 when it times out."""
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 124, "", f"timed out after {timeout}s")


def dir_size(path):
    r = run_limited(["du", "-sb", path], 60)
    return int(r.stdout.split()[0]) if r.returncode == 0 and r.stdout.strip() else 0


def disk_report(cfg=None):
    """[(line, is_warning)] for skyard doctor: free space where Docker and skyard keep their
    data, what Docker's images, containers and volumes take (and could give back, when
    doctor.disk_usage is on), and skyard's own folders."""
    cfg = cfg or load_config()
    lines = []
    r = run_limited(["docker", "info", "-f", "{{.DockerRootDir}}"], 15)
    roots = [p for p in (r.stdout.strip() if r.returncode == 0 else "", "/srv/skyard", STATE) if p and os.path.exists(p)]
    seen = set()
    for p in roots:
        dev = os.stat(p).st_dev
        if dev in seen:
            continue
        seen.add(dev)
        du = shutil.disk_usage(p)
        free = du.free / du.total if du.total else 1
        lines.append((f"disk at {p}: {human_size(du.free)} free of {human_size(du.total)} ({free:.0%})"
                      + ("; make room: skyard prune --images, docker system df" if free < DISK_FREE_MIN else ""),
                      free < DISK_FREE_MIN))
    parts, reclaim_images = [], 0
    if cfg["doctor_disk_usage"]:
        r = run_limited(["docker", "system", "df", "--format", "{{json .}}"], 60)
        if r.returncode == 124:
            lines.append(("docker disk usage unavailable: docker system df timed out", True))
        for row in r.stdout.splitlines() if r.returncode == 0 else []:
            try:
                d = json.loads(row)
            except ValueError:
                continue
            reclaim = parse_size(d.get("Reclaimable"))
            if d.get("Type") == "Images":
                reclaim_images = reclaim
            parts.append(f"{d.get('Type', '?').lower()} {human_size(parse_size(d.get('Size')))}"
                         + (f" ({human_size(reclaim)} unused)" if reclaim else ""))
    if parts:
        lines.append(("docker: " + ", ".join(parts), False))
    if reclaim_images > RECLAIM_WARN:
        lines.append((f"{human_size(reclaim_images)} of Docker images no container uses: skyard prune --images "
                      "removes skyard's old versions, docker image prune the untagged ones", True))
    sizes = [(label, dir_size(p)) for label, p in (("repos", GIT_ROOT), ("workspaces", WS_ROOT),
                                                   ("releases", RELEASES), ("download caches", CACHE_ROOT),
                                                   ("backups", BACKUPS_ROOT), ("state", STATE))
             if os.path.isdir(p)]
    if sizes:
        lines.append(("skyard: " + ", ".join(f"{label} {human_size(n)}" for label, n in sizes), False))
    return lines


def human_size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1000 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1000


def docker_leftovers():
    """Stopped containers skyard started (they carry its labels); never running ones, never others."""
    r = subprocess.run(["docker", "ps", "-a", "--filter", "status=exited", "--filter", "status=created",
                        "--filter", "status=dead", "--format", "{{.ID}}\t{{.Names}}\t{{.Labels}}"],
                       capture_output=True, text=True)
    out = []
    for line in r.stdout.splitlines() if r.returncode == 0 else []:
        cid, _, rest = line.partition("\t")
        name, _, labels = rest.partition("\t")
        if any(l.startswith("skyard.") for l in labels.split(",")):
            out.append((cid, name))
    return out


# --- Images: pinned by digest -------------------------------------------------------------
# A tag (python:3.12-slim) can point at a new image any day, also a malicious one if its
# publisher is compromised; skyard-llm-proxy holds the API key. Pinned (tag@sha256:...), skyard
# runs exactly the image you checked, until you update it with `skyard images pin --pull`.

def configured_images(cfg):
    """[(where, section, key, ref)] of the images in skyard.toml (runtimes: also the built-in ones)."""
    out = [("[agent] image", "agent", "image", cfg["image"]),
           ("[network] llm_proxy_image", "network", "llm_proxy_image", cfg["proxy_image"]),
           ("[network] egress_proxy_image", "network", "egress_proxy_image", cfg["egress_proxy_image"]),
           ("[apps] postgres_image", "apps", "postgres_image", cfg["postgres_image"])]
    for rt, spec in sorted(cfg["runtimes"].items()):
        for kind in ("build", "run"):
            if isinstance(spec.get(kind), str):
                out.append((f"[runtimes.\"{rt}\"] {kind}", f'runtimes."{rt}"', kind, spec[kind]))
    return out


def is_pinned(ref):
    return "@sha256:" in ref


def local_digest(ref):
    """repo@sha256:... of an image present here, for ref (tag or digest), or None."""
    r = subprocess.run(["docker", "image", "inspect", "-f", "{{json .RepoDigests}}", ref],
                       capture_output=True, text=True)
    if r.returncode != 0:
        return None
    try:
        digests = json.loads(r.stdout.strip() or "[]") or []
    except ValueError:
        return None
    repo = image_repo(ref)
    for d in digests:
        if d.split("@", 1)[0] in (repo, f"docker.io/{repo}", f"docker.io/library/{repo}"):
            return d.split("@", 1)[1]
    return None


# --- Images: is there a newer one? -------------------------------------------------------
# Asks each registry for the digest its tag points to now (a HEAD request, anonymous token; no
# pull), and compares it with the pinned digest. Nothing is applied: updating stays
# `skyard images pin --pull`, then tests/e2e.sh.

MANIFEST_TYPES = ", ".join(("application/vnd.oci.image.index.v1+json",
                            "application/vnd.docker.distribution.manifest.list.v2+json",
                            "application/vnd.oci.image.manifest.v1+json",
                            "application/vnd.docker.distribution.manifest.v2+json"))


def parse_image_ref(ref):
    """(registry, repository, tag) of an image reference, as docker reads it."""
    name = ref.split("@", 1)[0]
    first, _, rest = name.partition("/")
    if rest and ("." in first or ":" in first or first == "localhost"):
        registry, name = first, rest
    else:
        registry = "registry-1.docker.io"
        if "/" not in name:
            name = f"library/{name}"
    last = name.rsplit("/", 1)[-1]
    repo, _, tag = name.rpartition(":") if ":" in last else (name, "", "latest")
    return registry, repo, tag or "latest"


def registry_digest(ref, timeout=15):
    """The digest the tag of ref points to now, from its registry (HEAD, with an anonymous
    token when the registry asks for one)."""
    registry, repo, tag = parse_image_ref(ref)
    url = f"https://{registry}/v2/{repo}/manifests/{tag}"
    headers = {"Accept": MANIFEST_TYPES, "User-Agent": "skyard"}
    def head(h):
        return urllib.request.urlopen(urllib.request.Request(url, method="HEAD", headers=h), timeout=timeout)
    try:
        r = head(headers)
    except urllib.error.HTTPError as e:
        challenge = e.headers.get("WWW-Authenticate", "")
        if e.code != 401 or not challenge.lower().startswith("bearer "):
            raise
        params = dict(re.findall(r'(\w+)="([^"]*)"', challenge))
        if not params.get("realm", "").startswith("https://"):
            raise
        query = urllib.parse.urlencode({k: v for k, v in params.items() if k in ("service", "scope")}
                                       or {"scope": f"repository:{repo}:pull"})
        with urllib.request.urlopen(f"{params['realm']}?{query}", timeout=timeout) as t:
            data = json.load(t)
        token = data.get("token") or data.get("access_token")
        if not token:
            raise
        r = head({**headers, "Authorization": f"Bearer {token}"})
    with r:
        digest = r.headers.get("Docker-Content-Digest", "")
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise OSError(f"{registry} gave no digest for {repo}:{tag}")
    return digest


def check_images(cfg):
    """[{where, ref, current, latest, update, error}] for the configured images."""
    out = []
    for where, _, _, ref in configured_images(cfg):
        tag = ref.split("@", 1)[0]
        current = ref.split("@", 1)[1] if is_pinned(ref) else local_digest(tag)
        row = {"where": where, "ref": tag, "current": current, "latest": None, "update": False, "error": None}
        try:
            row["latest"] = registry_digest(tag)
            row["update"] = row["latest"] != current
        except (OSError, ValueError, urllib.error.URLError) as e:
            row["error"] = str(e)[:120]
        out.append(row)
    return out


def images_state_path():
    return f"{STATE}/images-check.json"


def image_updates(rows):
    """{image: [where it's configured]} of the rows with a newer image (one entry per image)."""
    out = {}
    for r in rows:
        if r.get("update"):
            out.setdefault(r["ref"], []).append(r["where"])
    return out


def save_images_check(rows):
    state = read_json(images_state_path()) or {}
    state.update({"checked": now(), "updates": sorted(image_updates(rows)),
                  "latest": {r["ref"]: r["latest"] for r in rows if r["latest"]}})
    write_json(images_state_path(), state)
    return state


def pi_version(ref):
    """pi's version in an agent image that is here, or None."""
    r = subprocess.run(["docker", "run", "--rm", "--network", "none", "--cap-drop=ALL", "--entrypoint", "pi",
                        ref, "--version"], capture_output=True, text=True, timeout=120)
    v = (r.stdout or r.stderr).strip().splitlines()
    return clean_text(v[-1])[:40] if r.returncode == 0 and v else None


def scheduled_images_check(cfg):
    """For the timer: every [images] check_days, look for newer images; tell Hermes once per
    new set of updates."""
    days = int(cfg.get("images_check_days") or 0)
    state = read_json(images_state_path()) or {}
    last = parse_ts(state.get("checked"))
    if days <= 0 or (last and (dt.datetime.now(dt.timezone.utc) - last).total_seconds() < days * 86400):
        return
    rows = check_images(cfg)
    state = save_images_check(rows)
    updates = image_updates(rows)
    latest = {r["ref"]: r["latest"] for r in rows}
    key = sorted(f"{ref}@{latest[ref]}" for ref in updates)
    if not updates or key == state.get("notified"):
        return
    lines = [f"{ref} ({', '.join(where)})" for ref, where in updates.items()]
    ok, info = notify(cfg, {"event": "images_update", "project": "skyard", "status": f"{len(updates)} image update(s)",
                            "task": "Update: sudo skyard images pin --pull, then sudo tests/e2e.sh",
                            "message": "\n".join(lines), "run": "", "started": now(), "ended": now()})
    if ok:
        state["notified"] = key
        write_json(images_state_path(), state)
    audit("images_check", updates=sorted(updates), notified=ok)


def image_ids(refs):
    """{ref: image ID} for the refs that are here."""
    refs = sorted(set(refs))
    if not refs:
        return {}
    out = {}
    for ref in refs:   # one by one: inspect fails as a whole when one ref is missing
        r = subprocess.run(["docker", "image", "inspect", "-f", "{{.Id}}", ref], capture_output=True, text=True)
        if r.returncode == 0 and r.stdout.strip():
            out[ref] = r.stdout.strip()
    return out


def remove_replaced_images(old_ids):
    """After a pin switched images: remove the versions they replaced, unless skyard still uses one
    (another entry, a project's config) or a container does (Docker refuses then: it stays, and
    skyard doctor shows it as reclaimable once the container is gone)."""
    still = set(image_ids(skyard_image_refs()).values())
    gone, kept = [], []
    for iid in sorted({i for i in old_ids if i} - still):
        r = subprocess.run(["docker", "image", "rm", iid], capture_output=True, text=True)
        (gone if r.returncode == 0 else kept).append(iid.split(":")[-1][:12])
    if gone:
        audit("images_removed", images=gone)
        print(f"Removed the {len(gone)} image version(s) they replaced.")
    if kept:
        print(f"Kept {len(kept)} replaced version(s) a container still uses ({', '.join(kept)}); "
              "skyard prune --images removes them once it's gone.")


def pull_images(tags):
    """docker pull each tag once, showing what happens: at a terminal Docker's own progress,
    otherwise one line per image with its time. Returns the tags that failed."""
    tty = sys.stdout.isatty()
    failed = set()
    say(f"pulling {len(tags)} image(s); nothing in skyard.toml changes before all are here "
        "(ctrl+c stops it safely)")
    for i, tag in enumerate(tags, 1):
        say(f"[{i}/{len(tags)}] {tag}", gap=False)
        sys.stdout.flush()
        start = time.monotonic()
        if tty:
            rc = subprocess.run(["docker", "pull", tag]).returncode   # Docker's own progress bars
        else:
            rc = subprocess.run(["docker", "pull", "-q", tag], stdout=subprocess.DEVNULL).returncode
        took = int(time.monotonic() - start)
        if rc != 0:
            failed.add(tag)
            say(f"pulling {tag} failed", "warn", gap=False)
        elif not tty:
            print(f"  done in {took // 60}m{took % 60:02d}s" if took >= 60 else f"  done in {took}s")
    return failed


def cmd_images(a):
    require_root()
    cfg = load_config()
    images = configured_images(cfg)
    if a.action == "check":
        rows = check_images(cfg)
        save_images_check(rows)
        if a.json:
            print(json.dumps(rows, indent=2))
            return
        print(f"{'WHERE':34} {'STATE':16}  IMAGE")
        for r in rows:
            state = ("unknown" if r["error"] else "UPDATE" if r["update"] else "up to date")
            print(f"{r['where']:34} {state:16}  {r['ref']}" + (f"   ({r['error']})" if r["error"] else ""))
        n = len(image_updates(rows))
        if n:
            print(f"\n{n} newer image(s). Update: sudo skyard images pin --pull, then sudo tests/e2e.sh")
        return
    if a.action != "pin":
        print(f"{'WHERE':34} {'PINNED':6}  IMAGE")
        for where, _, _, ref in images:
            print(f"{where:34} {'yes' if is_pinned(ref) else 'NO':6}  {ref}")
        loose = [w for w, _, _, r in images if not is_pinned(r)]
        if loose:
            print(f"\n{len(loose)} not pinned. Pin what's here: skyard images pin   "
                  "(with --pull: fetch the newest image of each tag first, then pin)")
        return
    with open(GLOBAL_CONFIG, encoding="utf-8") as f:
        text = f.read()
    pi_before = pi_version(cfg["image"]) if a.pull and local_digest(cfg["image"].split("@", 1)[0]) else None
    before = image_ids([ref for _, _, _, ref in images])   # what each image is now, to remove it after
    changed, missing, failed = [], [], set()
    if a.pull:
        failed = pull_images(sorted({ref.split("@", 1)[0] for _, _, _, ref in images},
                                    key=lambda t: t != cfg["image"].split("@", 1)[0]))
    for where, sec, key, ref in images:
        tag = ref.split("@", 1)[0]
        if is_pinned(ref) and not a.pull:
            continue
        if tag in failed:
            missing.append(f"{where}: pulling {tag} failed")
            continue
        digest = local_digest(tag)
        if not digest:
            missing.append(f"{where}: {tag} isn't here (pull it: skyard images pin --pull)")
            continue
        new = f"{tag}@{digest}"
        if new != ref:
            text = toml_set(text, sec, key, new)
            changed.append((where, ref, new))
    if changed:
        write_config_file(GLOBAL_CONFIG, text, mode=stat.S_IMODE(os.stat(GLOBAL_CONFIG).st_mode))
        audit("images_pin", images={w: n for w, _, n in changed})
        for where, old, new in changed:
            print(f"{where}: {new}" + (f"\n  (was {old})" if is_pinned(old) else ""))
        if any(w == "[agent] image" for w, _, _ in changed):
            pi_after = pi_version(load_config()["image"])
            if pi_after:
                print(f"pi in the agent image: {pi_before or '?'} -> {pi_after}")
        print("Agents, builds and apps use them from their next start; the proxies restart now.")
        remove_replaced_images([before.get(old) for _, old, _ in changed])
        save_images_check([{"where": w, "ref": n.split("@")[0], "latest": n.split("@")[1], "update": False}
                           for w, _, n in changed])
        ensure_proxies(load_config(), need_egress=any_egress_allowlist())
    else:
        print("Nothing to change: everything here is pinned." if not missing else "Nothing else to pin.")
    for m in missing:
        print(f"warning: {m}", file=sys.stderr)


def skyard_image_refs():
    """The images skyard is configured to use: agents, runtimes, proxies (globally and per project)."""
    cfgs = [load_config()] + [load_config(p) for p in (os.listdir(PROJECTS_ETC) if os.path.isdir(PROJECTS_ETC) else [])
                              if os.path.isdir(proj_etc(p))]
    refs = set()
    for c in cfgs:
        refs |= {c["image"], c["proxy_image"], c["egress_proxy_image"]}
        for rt in c["runtimes"].values():
            refs |= {v for k, v in rt.items() if k in ("build", "run") and isinstance(v, str)}
    return refs


def image_repo(ref):
    """repo of repo:tag (registry ports kept): ghcr.io/x/y:t -> ghcr.io/x/y, localhost:5000/x -> itself."""
    last = ref.rsplit("/", 1)[-1]
    return ref[: len(ref) - len(last)] + last.split(":", 1)[0].split("@", 1)[0]


def unused_images():
    """Images prune may remove: untagged leftovers of updates, and other versions of the images
    skyard uses that no container needs. Never the images of your other containers."""
    refs = skyard_image_refs()
    repos = {image_repo(r) for r in refs}
    def ids(names):
        if not names:
            return set()
        r = subprocess.run(["docker", "image", "inspect", "-f", "{{.Id}}", *names], capture_output=True, text=True)
        return set(r.stdout.split())
    keep = ids(sorted(refs))
    r = subprocess.run(["docker", "ps", "-a", "--format", "{{.Image}}"], capture_output=True, text=True)
    keep |= ids(sorted(set(r.stdout.split())))
    r = subprocess.run(["docker", "images", "--no-trunc", "--format", "{{.ID}}\t{{.Repository}}\t{{.Tag}}"],
                       capture_output=True, text=True)
    out, seen = [], set()
    for line in r.stdout.splitlines() if r.returncode == 0 else []:
        iid, repo, tag = (line.split("\t") + ["", ""])[:3]
        dangling = repo == "<none>"
        if iid in keep or iid in seen or not (dangling or repo in repos):
            continue
        seen.add(iid)
        size = subprocess.run(["docker", "image", "inspect", "-f", "{{.Size}}", iid], capture_output=True, text=True)
        out.append({"ref": iid if dangling or tag == "<none>" else f"{repo}:{tag}",
                    "name": f"{repo}:{tag}" if not dangling else f"<untagged> {iid.split(':')[-1][:12]}",
                    "size": int(size.stdout.strip() or 0) if size.returncode == 0 else 0})
    return out


def cmd_costs(a):
    """Model costs of finished runs from the ledger (pi's numbers), per project, agents and
    reviews apart; and what the OpenRouter key says it has used in total."""
    if getattr(a, "prune", False):
        require_root()
        n = drop_costs(project_exists)
        audit("costs_prune", lines=n)
        print(f"Removed {n} cost record(s) of projects that no longer exist." if n
              else "Every cost record belongs to an existing project.")
        return
    if a.name:
        require_project(a.name)
    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=a.days)
    rows = {}
    path = costs_log()
    with open(path, encoding="utf-8") if os.path.exists(path) else open(os.devnull) as f:
        for line in f:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            when = parse_ts(e.get("time"))
            if when is None or when < since or (a.name and e.get("project") != a.name):
                continue
            r = rows.setdefault(e["project"], {"project": e["project"], "runs": 0, "agent": 0.0,
                                               "reviews": 0.0, "total": 0.0, "input": 0, "output": 0})
            kind = "reviews" if e.get("kind") == "review" else "agent"
            cost = float(e.get("cost") or 0)
            r["runs"] += 1
            r[kind] += cost
            r["total"] += cost
            r["input"] += int(e.get("input") or 0)
            r["output"] += int(e.get("output") or 0)
    data = sorted(rows.values(), key=lambda r: -r["total"])
    if a.json:
        print(json.dumps({"days": a.days, "projects": data}, indent=2))
        return
    if not data:
        print(f"No model costs recorded in the last {a.days} days.")
    else:
        table = [{"project": r["project"], "runs": str(r["runs"]), "agents": money(r["agent"]),
                  "reviews": money(r["reviews"]), "total": money(r["total"]),
                  "tokens": f"{fmt_tokens(r['input'])} in, {fmt_tokens(r['output'])} out"} for r in data]
        if len(data) > 1:
            table.append({"project": "all", "runs": str(sum(r["runs"] for r in data)),
                          "agents": money(sum(r["agent"] for r in data)),
                          "reviews": money(sum(r["reviews"] for r in data)),
                          "total": money(sum(r["total"] for r in data)), "tokens": ""})
        print(f"Model costs of finished runs, last {a.days} days (as pi recorded them):")
        print_table(table, ["project", "runs", "agents", "reviews", "total", "tokens"])
    limit = key_limit(load_config())
    if limit and limit != "none":
        print(f"\nOpenRouter key: {limit}")


def cmd_audit(a):
    require_root()
    if a.name:
        check_name(a.name)
    if not os.path.exists(AUDIT_LOG):
        return
    with open(AUDIT_LOG, encoding="utf-8") as f:
        entries = [json.loads(line) for line in f if line.strip()]
    if a.name:
        names = {a.name}
        for e in reversed(entries):   # follow renames back to earlier names
            if e.get("action") == "project_rename" and e.get("project") in names:
                names.add(e.get("old"))
        entries = [e for e in entries if e.get("project") in names]
    entries = entries[-a.n:]
    if a.json:
        print(json.dumps(entries, indent=2, ensure_ascii=False))
        return
    for e in entries:
        details = {k: v for k, v in e.items() if k not in ("ts", "actor", "action", "prompt")}
        extra = " ".join(f"{k}={v}" for k, v in details.items() if v is not None)
        print(f"{e['ts'][:19].replace('T', ' ')}  {e['actor']:10}  {e['action']:15}  {extra}")


CONFIG_KEYS = {   # what `skyard config <p> set` may change in project.toml
    "agent.model": str, "agent.timeout_minutes": int, "agent.memory": str, "agent.cpus": str,
    "review.enabled": bool, "review.model": str, "egress.mode": str, "egress.allow": list,
    "sessions.dev_port": int, "sessions.dev_command": str, "sessions.detached_timeout_minutes": int,
    "deploy.domain": str, "deploy.max_previews": int, "deploy.auto_preview": bool,
    "deploy.auto_staging": bool, "deploy.env_inherit": bool, "deploy.watch": bool,
    "agent.auto_fix": int, "maintenance.every_days": int, "maintenance.prompt": str,
}


def config_internal(name):
    """section.key -> the internal (flat) name the code uses."""
    sec, key = name.split(".", 1)
    return CONFIG_SCHEMA[sec][key]


def config_value(name, raw):
    """A value given on the command line for section.key, checked. egress.allow: a list."""
    kind = CONFIG_KEYS[name]
    key = config_internal(name)
    if kind is bool:
        if raw.lower() in ("true", "on", "yes", "1"):
            return True
        if raw.lower() in ("false", "off", "no", "0"):
            return False
        die(f"{name} is true or false")
    if kind is int:
        if not re.fullmatch(r"\d{1,6}", raw) or (int(raw) < 1 and key != "detached_timeout_minutes"):
            die(f"{name} is a positive number")
        return int(raw)
    if key == "memory" and not re.fullmatch(r"\d+[mg]", raw):
        die("memory looks like 512m or 4g")
    if key == "cpus" and not re.fullmatch(r"\d+(\.\d+)?", raw):
        die("cpus is a number, e.g. 2 or 1.5")
    if key == "model" and not re.fullmatch(r"[A-Za-z0-9._:/-]{1,120}", raw):
        die("that doesn't look like a model ID")
    if key == "dev_command" and ("\n" in raw or len(raw) > 2000):
        die("sessions.dev_command is one line")
    if key == "egress" and raw not in ("open", "allowlist"):
        die("egress.mode is open (agents reach the internet) or allowlist (only package registries, "
            "GitHub and egress.allow)")
    if key == "egress_allow":
        items = [d.strip().lower() for d in re.split(r"[,\s]+", raw) if d.strip()]
        bad = [d for d in items if not EGRESS_RE.match(d)]
        if bad:
            die(f"not a domain: {', '.join(bad)} (use example.com, or .example.com for its subdomains too)")
        return items
    if key == "review_model" and raw and not re.fullmatch(r"[A-Za-z0-9._:/-]{1,120}", raw):
        die("that doesn't look like a model ID")
    if key == "domain":
        raw = raw.strip().lower().rstrip(".")
        if raw.startswith(("http://", "https://")) or "/" in raw or not DOMAIN_RE.match(raw):
            die("domain is a host name like example.com or app.example.com (no https://, no path)")
    return raw


def check_project_domain(name, domain):
    """A project's own domain must not clash with app_domain's names or another project."""
    app = load_config()["app_domain"]
    if app and (domain == app or domain.endswith("." + app)):
        die(f"{domain} is under deploy.app_domain ({app}), where skyard names deployments itself; "
            "a project's own domain is one outside it")
    for other in sorted(os.listdir(PROJECTS_ETC)):
        if other != name and os.path.isdir(proj_etc(other)) and load_config(other).get("domain") == domain:
            die(f"project {other} already uses {domain}")


def set_project_key(name, key, value):
    """Set (value) or remove (None) section.key in project.toml, keeping everything else."""
    path = f"{proj_etc(name)}/project.toml"
    with open(path, encoding="utf-8") as f:
        text = f.read()
    sec, k = key.split(".", 1)
    write_config_file(path, toml_set(text, sec, k, value), mode=0o644)
    audit("config_set" if value is not None else "config_unset", project=name, key=key, value=value)


def config_show(cfg, key):
    """A setting as it reads in the file (egress.allow as a list)."""
    v = cfg[config_internal(key)]
    if key == "egress.allow":
        v = [d.strip() for d in v.split(",") if d.strip()]
    return json.dumps(v)


def config_sections(cfg):
    """A project's settings as {section: {key: value}}, like the files."""
    out = {}
    for sec, keys in CONFIG_SCHEMA.items():
        out[sec] = {k: json.loads(config_show(cfg, f"{sec}.{k}")) for k in keys}
    for table in CONFIG_TABLES:
        if cfg.get(table):
            out[table] = cfg[table]
    return out


def cmd_config(a):
    require_root()
    require_project(a.name)
    if a.action:
        if a.key not in CONFIG_KEYS and CONFIG_KEY.get(a.key) in CONFIG_KEYS:
            die(f"{a.key} is called {CONFIG_KEY[a.key]} since skyard 0.30: "
                f"skyard config {a.name} {a.action} {CONFIG_KEY[a.key]}" + (f" {shlex.quote(a.value)}" if a.value else ""))
        if a.key not in CONFIG_KEYS:
            near = difflib.get_close_matches(a.key, list(CONFIG_KEYS), 1)
            die((f"unknown key {a.key} (did you mean {near[0]}?). " if near else "")
                + f"Settable per project: {', '.join(sorted(CONFIG_KEYS))}")
        if a.action == "set":
            if a.value is None:
                die(f"give a value: skyard config {a.name} set {a.key} <value>")
            value = config_value(a.key, a.value)
            if a.key == "deploy.domain":
                check_project_domain(a.name, value)
            set_project_key(a.name, a.key, value)
            print(f"{a.name}: {a.key} = {config_show(load_config(a.name), a.key)}")
        else:
            set_project_key(a.name, a.key, None)
            print(f"{a.name}: {a.key} back to the default ({config_show(load_config(a.name), a.key)})")
        if a.key in ("egress.mode", "egress.allow"):
            cfg = load_config(a.name)
            ensure_proxies(cfg, need_egress=cfg["egress"] == "allowlist")   # also tidies up when off
            if cfg["egress"] == "allowlist":
                ensure_proxies(cfg, need_egress=True)
                print(f"Agents of {a.name} reach: {', '.join(egress_list(cfg))} (and the model). Running "
                      f"session containers keep their old access until they restart (skyard close).")
        if a.key == "deploy.domain":
            cfg = load_config(a.name)
            print(f"prod runs at https://{instance_domain(cfg, a.name, 'prod')} from its next deploy"
                  + (f"; move it now: skyard redeploy {a.name} prod" if instance_state(a.name, "prod") else "")
                  + ".\nYour DNS and edge proxy must send that name to this host (README: own domains).")
        return
    data = config_sections(load_config(a.name))
    if a.json:
        print(json.dumps(data, indent=2))
        return
    for sec, keys in data.items():
        print(f"[{sec}]")
        for k, v in keys.items():
            print(f"  {k:24} = {json.dumps(v)}")


def cmd_wait(a):
    """Block until a run, deploy or approval request finishes.
    Exit 0 done (or approved), 2 blocked, 1 otherwise, 124 on wait timeout."""
    require_root()
    if isinstance(a.run, list):
        ref = a.run[0] if len(a.run) == 1 else ""
        kind, _, val = ref.partition(":") if ref.startswith(("request:", "run:")) else ("", "", ref)
        if kind == "request":
            a.run = val
            return wait_request(a)
        if kind == "run":
            a.run = [val]
        elif re.fullmatch(r"[0-9a-f]{6}", ref) and os.path.exists(approval_path(ref)):
            if any(s.startswith(ref) for s in all_session_ids()):
                die(f"'{ref}' is both an approval request and the start of a session ID; say which: "
                    f"skyard wait request:{ref}  or  skyard wait run:{ref}")
            a.run = ref
            return wait_request(a)
        a.run = resolve_run_args(a.run)
    if re.fullmatch(r"[0-9a-f]{6}", a.run or ""):
        return wait_request(a)
    rec = load_run(a.run)
    a.run = rec["run"]
    deadline = time.monotonic() + a.timeout if a.timeout else None
    while rec["status"] == "running":
        if run_is_stale(rec):
            rec["status"] = "stale"
            break
        if deadline and time.monotonic() > deadline:
            print(f"run {a.run} still running after {a.timeout}s", file=sys.stderr)
            sys.exit(124)
        time.sleep(2)
        rec = load_run(a.run)
    if a.json:
        print(json.dumps(rec, indent=2, ensure_ascii=False))
    else:
        print(f"run {a.run}: {rec['status']}")
        if rec.get("message"):
            print(rec["message"])
    sys.exit({"done": 0, "blocked": 2}.get(rec["status"], 1))


def wait_request(a):
    """`skyard wait <request>`: until it is approved and carried out, rejected or expired."""
    cfg = load_config()
    try:
        req = read_request(a.run)
    except ApprovalError as e:
        die(str(e))
    deadline = time.monotonic() + a.timeout if a.timeout else None
    last_advance = 0.0
    # "approved" is final for prod requests (the deploy has started); a command is still running.
    while req["status"] in ("queued", "pending") or (req["status"] == "approved" and req["kind"] == "command"):
        if deadline and time.monotonic() > deadline:
            print(f"request {a.run} still {req['status']} after {a.timeout}s", file=sys.stderr)
            sys.exit(124)
        if time.monotonic() - last_advance > 10:     # expiry works even without the listener
            queue_advance(cfg)
            last_advance = time.monotonic()
        time.sleep(2)
        req = read_request(a.run)
    if a.json:
        print(json.dumps({k: v for k, v in req.items() if k != "body"}, indent=2, ensure_ascii=False))
    else:
        print(f"request {a.run}: {req['status']} ({req.get('title', '')})")
        if req.get("deploy"):
            print(f"Deploy {req['deploy']} started; follow it with: skyard wait {req['deploy']}")
        if req.get("result"):
            print(req["result"])
    sys.exit(0 if req["status"] in ("done", "approved") else 1)


def cmd_notify_test(a):
    require_root()
    cfg = load_config()
    payload = {"event": "test", "run": "00000000", "project": "test", "session": "00000000",
               "branch": "agent/00000000", "status": "done", "ahead": 0,
               "task": "Webhook test from `skyard notify-test`",
               "message": "If you can read this in Telegram, notifications work.",
               "started": now(), "ended": now()}
    routes = notify_routes(cfg)
    failed = False
    if not routes.get("runs"):
        print("runs     (no [notify.runs] in skyard.toml: webhooks off)")
    for name, kind in (("runs", "run"), ("deploys", "deploy"), ("approvals", "approval")):
        if name not in routes:
            continue
        ok, info = notify(cfg, {**payload, "route": name}, kind)
        audit("notify_test", route=name, ok=ok, info=info)
        print(f"{name:8} {'OK' if ok else 'FAILED'}: {info}")
        failed |= not ok
    for name in ("deploys", "approvals"):
        if routes.get("runs") and name not in routes:
            print(f"{name:8} (no [notify.{name}]: these events use the runs route)")
    # The prod approval push goes straight to your phone via ntfy (not through Hermes).
    if os.path.isfile(cfg["approval_ntfy_env"]):
        where = f"{cfg['approval_ntfy_url'].rstrip('/')}/{cfg['approval_ntfy_topic']}"
        err = ntfy_push(cfg, "skyard test", "If this arrives on your phone, prod approval pushes work.",
                        priority="default", tags="white_check_mark")
        audit("notify_test", route="approvals", ok=not err, info=err or where)
        print(f"approvals {'FAILED: ' + err if err else 'OK: sent to ' + where + ' (check your phone)'}")
        failed |= bool(err)
    else:
        print(f"approvals (no {cfg['approval_ntfy_env']}: prod approval pushes off)")
    sys.exit(1 if failed else 0)


def hermes_hint():
    """Why Hermes' webhook may not answer: its container's state and last log lines."""
    r = subprocess.run(["docker", "inspect", "-f", "{{.State.Status}} {{.State.StartedAt}} restarts={{.RestartCount}}",
                        "hermes"], capture_output=True, text=True)
    if r.returncode != 0:
        return "\n         no container named hermes"
    logs = subprocess.run(["docker", "logs", "--tail", "8", "hermes"], capture_output=True, text=True)
    tail = [clean_text(l)[:160] for l in (logs.stdout + logs.stderr).splitlines()[-8:]]
    return ("\n         hermes container: " + r.stdout.strip()
            + "".join(f"\n           {l}" for l in tail)
            + "\n         more: sudo docker logs --tail 100 hermes")


def cmd_doctor(a):
    require_root()
    cfg = load_config()
    problems = 0

    def check(ok, label, hint=""):
        nonlocal problems
        print(f"{'ok  ' if ok else 'FAIL'}  {label}" + (f"\n      -> {hint}" if not ok and hint else ""))
        problems += 0 if ok else 1

    def warn(label):
        print(f"warn  {label}")

    def out(cmd):
        r = run_limited(cmd, 30)
        return r.returncode, r.stdout.strip()

    rc, ver = out(["git", "--version"])
    m = re.search(r"(\d+)\.(\d+)", ver)
    check(rc == 0 and m and (int(m[1]), int(m[2])) >= (2, 40), f"git {ver.split()[-1] if ver else '?'} (need 2.40+)")

    rc, server = out(["docker", "info", "--format", "{{.ServerVersion}}"])
    check(rc == 0, f"docker daemon reachable ({server or 'no'})", "is docker running?")
    if rc == 0:
        rc, runtimes = out(["docker", "info", "--format", "{{json .Runtimes}}"])
        runtimes = json.loads(runtimes) if rc == 0 else {}
        check(cfg["runtime"] in runtimes, f"runtime '{cfg['runtime']}' available",
              "install gVisor (README: gVisor) or set runtime = \"runc\"" if cfg["runtime"] == "runsc"
              else "install it or set runtime = \"runc\"")
        if cfg["runtime"] == "runsc" and "runsc" in runtimes:
            path = runtimes["runsc"].get("path") or "runsc"
            path = shutil.which(path) or path
            sentry = os.path.join(os.path.dirname(path), "gvisor-bin", "gvisor_sentry")
            starts = os.path.isfile(sentry) or subprocess.run(   # packages without sidecars (apt) just start
                [path, "--network=none", "do", "true"], capture_output=True, timeout=60).returncode == 0
            check(starts, f"gVisor starts ({path})",
                  f"{sentry} is missing (the AUR packages lack it): install packaging/gvisor"
                  if shutil.which("pacman") else f"try: sudo {path} --network=none do true")
        stale = [f"{st['project']} {st['instance']} ({actual}, config: {configured})"
                 for st, actual, configured in app_runtimes(all_instances()) if runtime_outdated(actual, configured)]
        if stale:
            warn(f"deployments not on their configured runtime: {', '.join(stale)}\n"
                 "      -> skyard redeploy <project> <target>, or all of them: skyard redeploy --all")
        rc, pulled = out(["docker", "image", "inspect", cfg["image"], "--format", "{{.Metadata.LastTagTime}}"])
        check(rc == 0, f"image {cfg['image']} present", f"sudo docker pull {cfg['image']}")
        m = re.match(r"(\d{4}-\d{2}-\d{2})", pulled or "")
        if rc == 0 and m and not m[1].startswith("0001"):
            age = (dt.date.today() - dt.date.fromisoformat(m[1])).days
            if age > 30:
                warn(f"image last pulled {age} days ago; consider: sudo docker pull {cfg['image']}")
        rc, bridge = out(["docker", "network", "inspect", cfg["network"], "--format",
                          '{{index .Options "com.docker.network.bridge.name"}}'])
        check(rc == 0, f"network {cfg['network']} exists", "run install.sh from the skyard repo")
        if rc == 0:
            ipt = lambda *r: subprocess.run(["iptables", "-C", *r], capture_output=True).returncode == 0
            fw = ipt("INPUT", "-j", "SKYARD-IN") and ipt("DOCKER-USER", "-j", "SKYARD-FWD") \
                and ipt("SKYARD-IN", "-i", bridge, "-j", "DROP")
            for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "100.64.0.0/10"):
                fw = fw and ipt("SKYARD-FWD", "-i", bridge, "-d", net, "-j", "DROP")
            check(fw, f"firewall rules for {bridge} active",
                  "install the current /opt/skyard/sbin/firewall, then: sudo systemctl restart skyard-firewall")
            check(ipt("SKYARD-FWD", "-i", cfg["share_interface"], "-o", bridge, "-j", SHARE_CHAIN)
                  and ipt("SKYARD-FWD", "-o", bridge, "!", "-i", bridge, "-j", "DROP"),
                  f"firewall: dev servers reachable only shared, through {cfg['share_interface']}",
                  "install the current /opt/skyard/sbin/firewall, then: sudo systemctl restart skyard-firewall")
            if ipt("SKYARD-IN", "-i", "br-hermes", "-j", "DROP"):
                print("ok    firewall rules for br-hermes active")
            else:
                warn("no firewall rules for br-hermes (fine if Hermes uses host networking)")
            ip6 = lambda *r: subprocess.run(["ip6tables", "-C", *r], capture_output=True).returncode == 0
            v6_ok = bool(shutil.which("ip6tables")) and ip6("INPUT", "-j", "SKYARD-IN6") \
                and ip6("SKYARD-IN6", "-i", RESTRICTED_IF, "-j", "DROP")
            if shutil.which("ip6tables"):
                check(v6_ok, "firewall: no IPv6 from skyard's networks",
                      "install the current /opt/skyard/sbin/firewall, then: sudo systemctl restart skyard-firewall")
            # host.nft (host-firewall.service) is yours to keep; it must not let skyard's networks
            # reach the host through its blanket "br-*" accept. It's the second layer: while
            # sbin/firewall covers IPv4 and IPv6, a missing line there is a warning.
            if subprocess.run(["systemctl", "is-active", "--quiet", "host-firewall.service"]).returncode == 0:
                nft = subprocess.run(["nft", "list", "table", "inet", "host"], capture_output=True, text=True).stdout
                label = "host firewall (host.nft) drops skyard-restricted and IPv6 from containers"
                fix = ("migration 0008 adds the two lines (sudo ./update.sh), or copy them from the repo's "
                       "nftables/host.nft into /etc/nftables.d/host.nft, then: sudo systemctl reload host-firewall")
                if RESTRICTED_IF in nft and "nfproto ipv6" in nft:
                    check(True, label)
                elif v6_ok:
                    warn(f"{label}: not yet (sbin/firewall covers it meanwhile); {fix}")
                else:
                    check(False, label, fix)

    # The MCP server: optional. Not set up is a note, not a failure; once its token file
    # exists, check the unit, network, firewall and token file (never print the token).
    mcp_env = f"{ETC}/secrets/mcp.env"
    if not os.path.isfile(mcp_env):
        warn(f"MCP not set up (no {mcp_env}): Hermes/Open WebUI cannot use skyard (docs/mcp.md)")
    else:
        st = os.stat(mcp_env)
        with open(mcp_env, encoding="utf-8") as f:
            text = f.read()
        m = re.search(r"^SKYARD_MCP_TOKEN=([^\n]*)", text, re.M)
        token = m[1].strip().strip("\"'") if m else ""
        check(st.st_uid == 0 and not st.st_mode & 0o077 and len(token) >= 32,
              f"{mcp_env} is root-only with a 32+ character SKYARD_MCP_TOKEN",
              f"sudo chown root: {mcp_env} && sudo chmod 600 {mcp_env}; "
              "SKYARD_MCP_TOKEN=$(openssl rand -hex 32) (never print it)")
        rc_unit, _ = out(["systemctl", "is-active", "--quiet", "skyard-mcp.service"])
        check(rc_unit == 0, "skyard-mcp.service is running",
              "sudo systemctl enable --now skyard-mcp.service (needs mcp.env)")
        fmt = ('{{.Driver}}|{{.Internal}}|{{range .IPAM.Config}}{{.Subnet}}|{{.Gateway}}{{end}}|'
               '{{index .Options "com.docker.network.bridge.name"}}|'
               '{{index .Options "com.docker.network.bridge.enable_icc"}}')
        rc_net, net = out(["docker", "network", "inspect", "--format", fmt, "skyard-mcp"])
        check(rc_net == 0 and net == "bridge|true|172.31.1.0/24|172.31.1.1|br-skyard-mcp|false",
              "network skyard-mcp exists (bridge br-skyard-mcp, 172.31.1.0/24, internal)",
              "run sudo ./update.sh (migration 0012), or ./install.sh on a new host")
        ipt = lambda *r: subprocess.run(["iptables", "-C", *r], capture_output=True).returncode == 0
        fw_ok = (ipt("SKYARD-IN", "-i", "br-skyard-mcp", "-d", "172.31.1.1", "-p", "tcp",
                     "--dport", "8765", "-j", "RETURN")
                 and ipt("SKYARD-IN", "-i", "br-skyard-mcp", "-j", "DROP")
                 and ipt("SKYARD-IN", "!", "-i", "lo", "-d", "172.31.1.1", "-p", "tcp",
                         "--dport", "8765", "-j", "DROP")
                 and ipt("SKYARD-FWD", "-i", "br-skyard-mcp", "-j", "DROP")
                 and ipt("SKYARD-FWD", "-o", "br-skyard-mcp", "-j", "DROP"))
        if shutil.which("ip6tables"):
            ip6 = lambda *r: subprocess.run(["ip6tables", "-C", *r], capture_output=True).returncode == 0
            fw_ok = fw_ok and ip6("SKYARD-IN6", "-i", "br-skyard-mcp", "-j", "DROP") \
                and ip6("SKYARD-FWD6", "-i", "br-skyard-mcp", "-j", "DROP") \
                and ip6("SKYARD-FWD6", "-o", "br-skyard-mcp", "-j", "DROP")
        check(fw_ok, "firewall rules for br-skyard-mcp active",
              "install the current /opt/skyard/sbin/firewall, then: sudo systemctl restart skyard-firewall")
        if subprocess.run(["systemctl", "is-active", "--quiet", "host-firewall.service"],
                          capture_output=True).returncode == 0:
            nft_out = subprocess.run(["nft", "list", "table", "inet", "host"],
                                     capture_output=True, text=True).stdout
            check("br-skyard-mcp" in nft_out and "8765" in nft_out,
                  "host firewall (host.nft) allows MCP only from br-skyard-mcp",
                  "run sudo ./update.sh (migration 0012), or merge the lines from nftables/host.nft")

    env_ok = os.path.isfile(cfg["env_file"])
    if env_ok:
        st = os.stat(cfg["env_file"])
        with open(cfg["env_file"], encoding="utf-8") as f:
            has_key = any(line.startswith("OPENROUTER_API_KEY=") for line in f)
        check(has_key, f"{cfg['env_file']} has OPENROUTER_API_KEY")
        check(st.st_uid == 0 and not st.st_mode & 0o077, f"{cfg['env_file']} readable by root only",
              f"sudo chown root: {cfg['env_file']} && sudo chmod 600 {cfg['env_file']}")
    else:
        check(False, f"{cfg['env_file']} exists")

    # The audit log: append-only, where the filesystem supports it
    if os.path.exists(AUDIT_LOG) and shutil.which("lsattr"):
        rc_attr, attrs = out(["lsattr", AUDIT_LOG])
        if rc_attr == 0:
            check("a" in attrs.split()[0] if attrs.split() else False, "audit log is append-only (chattr +a)",
                  f"sudo chattr +a {AUDIT_LOG}  (if the filesystem can't, the log is a plain file)")
        else:
            warn(f"can't read the attributes of {AUDIT_LOG}: the filesystem may not support append-only")

    # Models: the agent's and the reviewer's, which should differ
    projects = sorted(os.listdir(PROJECTS_ETC)) if os.path.isdir(PROJECTS_ETC) else []
    reviewed = [p for p in projects if os.path.isdir(proj_etc(p)) and load_config(p)["review"]]
    print(f"ok    models: agent {cfg['model']}, reviewer {cfg['review_model'] or '(none)'}")
    if not cfg["review_model"]:
        no_model = [p for p in reviewed if not load_config(p)["review_model"]]
        check(not no_model, "a review model is set" + (f" (review on in {', '.join(no_model)})" if no_model else ""),
              f"set model in [review] of {GLOBAL_CONFIG}; without it, merges of those projects stop at the gate")
        if not no_model:
            warn(f"no review model in [review] of {GLOBAL_CONFIG}: projects that turn review on will need one")
    elif cfg["review_model"] == cfg["model"]:
        warn("the reviewer uses the agent's model: it shares the agent's blind spots "
             "(another model family in [review] model is better)")

    # Images pinned by digest (a moving tag could bring a different image), and newer ones
    checked = read_json(images_state_path()) or {}
    if checked.get("updates"):
        warn(f"{len(checked['updates'])} newer image(s) found on {str(checked.get('checked'))[:10]} "
             f"({', '.join(checked['updates'][:3])}{', ...' if len(checked['updates']) > 3 else ''}): "
             "sudo skyard images pin --pull, then sudo tests/e2e.sh")
    loose = [where for where, _, _, ref in configured_images(cfg) if not is_pinned(ref)]
    if loose:
        warn(f"{len(loose)} image(s) not pinned by digest ({', '.join(loose[:3])}"
             f"{', ...' if len(loose) > 3 else ''}): skyard images pin")
    else:
        print("ok    all images pinned by digest")

    # The LLM proxy: the API key stays out of agent containers
    if not cfg["llm_proxy"]:
        warn("network.llm_proxy = false: agent containers get the model API key itself")
    elif cfg["provider"] not in LLM_UPSTREAMS:
        check(False, f"provider {cfg['provider']} has a LLM proxy",
              "agents won't start: there is no proxy for it yet; set network.llm_proxy = false to give them the key itself")
    elif env_ok and shutil.which("docker"):
        try:
            px = ensure_proxies(cfg)
            check(bool(px["llm"]), f"LLM proxy running ({LLM_PROXY}); agents never see the API key",
                  f"docker logs {LLM_PROXY}")
        except (DeployError, SystemExit) as e:
            check(False, "LLM proxy starts", str(e))
        rc_allow, _ = out(["iptables", "-n", "-L", ALLOW_CHAIN])
        check(rc_allow == 0, f"firewall chain {ALLOW_CHAIN} (agents to the proxies)",
              "install the current /opt/skyard/sbin/firewall, then: sudo systemctl restart skyard-firewall")
        rc_pg, _ = out(["iptables", "-n", "-L", PG_CHAIN])
        check(rc_pg == 0, f"firewall chain {PG_CHAIN} (apps to their Postgres server, nothing else)",
              "install the current /opt/skyard/sbin/firewall, then: sudo systemctl restart skyard-firewall")
        limit = key_limit(cfg)
        if limit is None:
            warn("couldn't ask OpenRouter about the key's credit limit")
        elif limit == "none":
            warn("the OpenRouter key has no credit limit: set one at https://openrouter.ai/settings/keys, "
                 "so a runaway agent can't spend without bounds")
        else:
            print(f"ok    OpenRouter key: {limit}")
    if any_egress_allowlist():
        check(restricted_exists(cfg), f"network {cfg['restricted_network']} (egress allowlist)")
        check(container_networks(EGRESS_PROXY) is not None, f"egress proxy running ({EGRESS_PROXY})",
              f"docker logs {EGRESS_PROXY}")

    try:
        gid = grp.getgrnam(GIT_GROUP).gr_gid
        st = os.stat(GIT_ROOT)
        check(st.st_uid == 0 and st.st_gid == gid and not st.st_mode & 0o007,
              f"{GIT_ROOT} owned by root:{GIT_GROUP}, closed to others")
    except (KeyError, FileNotFoundError):
        warn(f"group '{GIT_GROUP}' or {GIT_ROOT} missing (created by the first skyard init)")

    for name in (sorted(os.listdir(PROJECTS_ETC)) if os.path.isdir(PROJECTS_ETC) else []):
        pcfg = load_config(name)
        gd = gitdir(name)
        ok = os.path.isdir(gd) and git(gd, "config", "core.hooksPath", check=False).stdout.strip() == "/dev/null" \
            and git(gd, "rev-parse", "--verify", "-q", f"refs/heads/{pcfg['branch']}", check=False).returncode == 0
        check(ok, f"project {name}: repo hardened, branch {pcfg['branch']} exists")

    stale = []
    if os.path.isdir(RUNS_DIR):
        for f in os.listdir(RUNS_DIR):
            if f.endswith(".json"):
                r = read_json(f"{RUNS_DIR}/{f}")
                if r and run_is_stale(r):
                    stale.append(r)
    for r in stale:
        if a.fix:
            r.update({"status": "failed", "ended": now(), "message": "worker died (marked by skyard doctor)"})
            write_json(run_path(r["run"]), r)
            audit("run_stale_fixed", project=r["project"], run=r["run"])
    check(not stale or a.fix, f"no stale runs ({len(stale)} found{', marked failed' if a.fix and stale else ''})",
          "sudo skyard doctor --fix")

    gh_projects = [(nm, gh_repo(load_config(nm))) for nm in
                   (sorted(os.listdir(PROJECTS_ETC)) if os.path.isdir(PROJECTS_ETC) else [])]
    gh_projects = [(nm, repo) for nm, repo in gh_projects if repo]
    if gh_projects:
        tok_file = cfg["github_env"]
        ok = os.path.isfile(tok_file)
        check(ok, f"{tok_file} exists")
        if ok:
            st = os.stat(tok_file)
            check(st.st_uid == 0 and not st.st_mode & 0o077, f"{tok_file} readable by root only",
                  f"sudo chown root: {tok_file} && sudo chmod 600 {tok_file}")
            token = gh_token(cfg)
            for nm, repo in gh_projects:
                pcfg = load_config(nm)
                code, data = gh_api(token, "GET", f"/repos/{repo}")
                push = code == 200 and (data.get("permissions") or {}).get("push")
                check(push, f"project {nm}: token can push to github.com/{repo}",
                      "check the token's repository access and Contents: read and write")
                if code == 200:
                    code, b = gh_api(token, "GET", f"/repos/{repo}/branches/{pcfg['branch']}")
                    if code == 200 and not b.get("protected"):
                        warn(f"project {nm}: {pcfg['branch']} on GitHub is not protected (require pull requests)")
                    if data.get("visibility") == "public" or data.get("private") is False:
                        warn(f"project {nm}: public repo, so agent pull requests are public too")

    if cfg.get("app_domain"):
        check(bool(DOMAIN_RE.match(cfg["app_domain"])), f"app_domain {cfg['app_domain']}")
        adir = f"{cfg['router_dir']}/caddy/skyard"
        check(os.path.isdir(adir), f"router directory {adir} exists")
        r = subprocess.run(["docker", "compose", "--project-directory", cfg["router_dir"], "exec", "-T",
                            cfg["router_service"], "test", "-d", RELEASES], capture_output=True)
        check(r.returncode == 0, f"router container sees {RELEASES}",
              f"mount {RELEASES}:{RELEASES}:ro into the router service")
        check(read_staging_auth(cfg) is not None, "staging login is set", "skyard staging-login")
        ipt = lambda *r: subprocess.run(["iptables", "-C", *r], capture_output=True).returncode == 0
        pool = cfg["deploy_subnet_pool"]
        check(ipt("SKYARD-FWD", "-s", pool, "-d", "10.0.0.0/8", "-j", "DROP"),
              f"firewall rules for app networks ({pool}) active",
              "install the current /opt/skyard/sbin/firewall, then: systemctl restart skyard-firewall")
        if otp_secret(cfg):
            st = read_json(otp_state_path(), {})
            check(not st.get("locked"), "prod approvals not locked", "skyard otp-unlock")
        else:
            warn("no authenticator set up; prod deploys need: skyard otp-setup")
        token = read_env(cfg["approval_ntfy_env"]).get("NTFY_TOKEN")
        if not token:   # optional: without ntfy, codes go in at the host (skyard approve <id>)
            warn(f"no ntfy ({cfg['approval_ntfy_env']} has no NTFY_TOKEN): approval requests don't reach "
                 "your phone; approve them at the host with skyard approve <id>")
        if token:
            for label, auth, want in (("the skyard user can read", token, True),
                                      ("anonymous users cannot read", None, False)):
                ok, info = ntfy_can_read(cfg, auth)
                if ok is None:
                    warn(f"ntfy topic {cfg['approval_ntfy_topic']}: cannot check ({info})")
                    break
                check(ok == want, f"ntfy topic {cfg['approval_ntfy_topic']}: {label}",
                      "replies need read and write for the skyard user and your phone's user, nothing for "
                      f"anyone else: ntfy access skyard {cfg['approval_ntfy_topic']} rw; "
                      "auth-default-access: deny-all")
        rc, _ = out(["systemctl", "is-active", "--quiet", "skyard-approvals.service"])
        if not token:
            pass
        elif rc == 0:
            check(True, "skyard-approvals.service is running (replies in the ntfy topic work)")
        else:
            warn("skyard-approvals.service is not running: codes only work through skyard approve "
                 "(systemctl enable --now skyard-approvals)")
        waiting = [r for r in all_requests() if r["status"] in ("pending", "queued")]
        if waiting:
            warn(f"{len(waiting)} request(s) waiting for approval: skyard requests")
    else:
        warn("deploys off (no app_domain in [deploy] of skyard.toml)")

    routes = notify_routes(cfg)
    if routes.get("runs"):
        base = routes["runs"]["url"].split("/webhooks/")[0]
        try:
            with urllib.request.urlopen(f"{base}/health", timeout=5) as r:
                check(r.status == 200, f"webhook receiver {base} healthy")
        except (urllib.error.URLError, OSError) as e:
            check(False, f"webhook receiver {base} reachable", f"{e}{hermes_hint()}")
        for name, r in routes.items():
            check(os.path.isfile(r["secret_file"]), f"[notify.{name}] secret file exists",
                  f"secret_file = {r['secret_file']!r}")
        if any(r["where"].startswith("notify (old") for r in routes.values()):
            warn("[notify] uses the old flat keys (still work); new layout: [notify.runs] url + secret_file, "
                 "optional [notify.deploys] url + secret_file")
    else:
        warn("notifications off (no [notify.runs] in skyard.toml)")

    for line, bad in disk_report(cfg):
        (warn if bad else lambda s: print(f"ok    {s}"))(line)

    print(f"\n{'All good.' if not problems else f'{problems} problem(s).'}")
    sys.exit(1 if problems else 0)
