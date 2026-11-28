# skyard: cmd_deploy - Commands: deploy, rollback, undeploy, deployments, env ...
# Part of the skyard CLI: bin/skyard loads lib/skyard/*.py in order into one namespace,
# so every part sees everything defined in the parts before it (and, at run time, after it).

# --- Commands: deploy ----------------------------------------------------------------

def follow_job(rid, timeout=0):
    deadline = time.monotonic() + timeout if timeout else None
    rec = load_run(rid)
    while rec["status"] == "running":
        if run_is_stale(rec):
            rec["status"] = "stale"
            break
        if deadline and time.monotonic() > deadline:
            return rec
        time.sleep(2)
        rec = load_run(rid)
    return rec


def cmd_deploy(a):
    require_root()
    require_project(a.name)
    inst = parse_target(a.target)
    if not load_config(a.name)["app_domain"]:
        die(f"set app_domain in [deploy] of {GLOBAL_CONFIG} first")
    if inst == "prod":
        st = instance_state(a.name, "staging")
        if not st:
            die(f"{a.name} has nothing on staging; prod deploys the release that runs on staging")
        base, tip = prod_range(a.name)
        skip = getattr(a, "skip_review", False)
        if not skip or os.environ.get("SKYARD_APPROVED"):
            review_gate(a.name, base, tip, "the next prod deploy", skip)
        a.review_skipped = bool(skip and load_config(a.name)["review"]
                                and (review_for(a.name, base, tip) or {}).get("status") != "pass")
        return request_prod(a, a.name, st["release"], st["commit"], st["services"], "deploy")
    rec = start_deploy(a.name, inst)
    report_job(rec, a)


def report_job(rec, a):
    if a.wait:
        rec = follow_job(rec["run"])
        if a.json:
            print(json.dumps(rec, indent=2, ensure_ascii=False))
        else:
            print(f"deploy {rec['run']}: {rec['status']}\n{rec.get('message') or ''}")
        sys.exit(0 if rec["status"] == "done" else 1)
    if a.json:
        print(json.dumps({"run": rec["run"], "project": rec["project"], "instance": rec["instance"]}))
    else:
        print(f"Started deploy {rec['run']} ({rec['project']} {rec['instance']}).")
        print(f"Check it with: skyard status {rec['run']}")


def redeploy_release(name, inst):
    """(release, None) if redeploy can start the running release of an instance again,
    else (None, why not)."""
    st = instance_state(name, inst)
    if not st:
        return None, f"{name} {inst} is not deployed"
    release = st["release"]
    marker = release_marker(f"{RELEASES}/{name}/{release}")
    if not marker or not marker.get("ok"):
        return None, f"release {release} is no longer on disk; deploy again instead"
    return release, None


def cmd_redeploy(a):
    """Start the running release again: picks up changed variables and settings, recreates the
    containers. Host only (not allowed through the gate); for prod it needs no approval, since
    the release stays the same and only root on the host can run it."""
    require_root()
    if a.all:
        return redeploy_all(a)
    if not a.name or not a.target:
        die("give a project and a target (staging, prod or a session ID), or --all")
    require_project(a.name)
    inst = parse_target(a.target)
    release, why = redeploy_release(a.name, inst)
    if not release:
        die(why)
    if inst == "prod" and not a.yes:
        confirm(f"Restart prod of {a.name} with release {release} (no approval needed)? Type 'yes': ", "yes", False)
    rec = start_deploy(a.name, inst, release=release, kind="redeploy")
    report_job(rec, a)


def redeploy_all(a):
    """Redeploy every deployed app (of one project, or of all), one after the other. Previews
    first, then staging, prod last, so a problem shows up before prod restarts. Keeps going when
    one fails; exits 1 at the end if any failed. Apps whose release is gone are skipped."""
    if a.target:
        die("--all redeploys every target of the project; leave out the target")
    if a.name:
        require_project(a.name)
    order = {"staging": 1, "prod": 2}
    insts = sorted(all_instances(a.name), key=lambda s: (order.get(s["instance"], 0), s["project"], s["instance"]))
    todo, results = [], []
    for st in insts:
        name, inst = st["project"], st["instance"]
        release, why = redeploy_release(name, inst)
        if release:
            todo.append((name, inst, release))
        else:
            results.append({"project": name, "instance": inst, "status": "skipped", "message": why})
    if not todo and not results:
        if a.json:
            print("[]")
        else:
            print("Nothing deployed.")
        return
    if not a.json:
        print(f"Redeploying {len(todo)} app(s), one after the other:")
        for name, inst, release in todo:
            print(f"  {name} {inst} ({release})")
    if any(inst == "prod" for _, inst, _ in todo) and not a.yes:
        confirm("This restarts prod too (no approval needed). Type 'yes': ", "yes", False)
    audit("redeploy_all", project=a.name or "*", count=len(todo))
    for name, inst, release in todo:
        if not a.json:
            print(f"{name} {inst}: ", end="", flush=True)
        rec = start_deploy(name, inst, release=release, kind="redeploy", quiet=True)
        if rec is None:
            res = {"project": name, "instance": inst, "status": "skipped",
                   "message": "a deploy of it is already running"}
        else:
            rec = follow_job(rec["run"])
            res = {"project": name, "instance": inst, "status": rec["status"], "run": rec["run"],
                   "message": rec.get("message") or ""}
        results.append(res)
        if not a.json:
            print(res["status"] + (f" ({res['run']})" if res.get("run") else "")
                  + ("" if res["status"] == "done" else f": {res['message'].splitlines()[0] if res['message'] else ''}"))
    failed = [r for r in results if r["status"] not in ("done", "skipped")]
    if a.json:
        print(json.dumps(results, indent=2, ensure_ascii=False))
    else:
        done = sum(1 for r in results if r["status"] == "done")
        skipped = [r for r in results if r["status"] == "skipped"]
        print(f"\n{done} redeployed, {len(failed)} failed, {len(skipped)} skipped.")
        for r in skipped:
            print(f"  skipped {r['project']} {r['instance']}: {r['message']}")
        for r in failed:
            print(f"  failed  {r['project']} {r['instance']}: see skyard status {r.get('run', '?')}")
    if failed:
        sys.exit(1)


def cmd_rollback(a):
    require_root()
    require_project(a.name)
    inst = parse_target(a.target)
    st = instance_state(a.name, inst)
    hist = (st or {}).get("history", [])
    if len(hist) < 2:
        die(f"{a.name} {inst} has no earlier release to roll back to")
    if inst == "prod":
        marker = release_marker(f"{RELEASES}/{a.name}/{hist[-2]}")
        if not marker:
            die(f"release {hist[-2]} is no longer on disk")
        return request_prod(a, a.name, hist[-2], marker["commit"], marker["services"], "rollback")
    rec = start_deploy(a.name, inst, release=hist[-2], kind="rollback")
    report_job(rec, a)


def cmd_undeploy(a):
    require_root()
    require_project(a.name)
    inst = parse_target(a.target)
    if not instance_state(a.name, inst) and not instance_containers(a.name, inst):
        die(f"{a.name} {inst} is not deployed")
    if inst == "prod":
        confirm(f"Type the project name to take {a.name} prod offline: ", a.name, a.yes)
    purge = inst.startswith("preview-") or a.purge
    undeploy_instance(load_config(a.name), a.name, inst, purge=purge)
    print(f"Removed {a.name} {inst}" + (" and its data." if purge else " (its data volume is kept)."))


def container_states():
    r = docker("ps", "-a", "--filter", "label=skyard.deploy=1", "--format", "{{.Names}} {{.State}}", check=False)
    return dict(line.split(" ", 1) for line in r.stdout.splitlines() if " " in line)


def container_runtimes(names):
    """{container name: runtime it was started with}, from docker inspect."""
    if not names:
        return {}
    r = docker("inspect", "--format", "{{.Name}} {{.HostConfig.Runtime}}", *names, check=False)
    out = {}
    for line in r.stdout.splitlines():
        name, _, rt = line.partition(" ")
        if rt.strip():
            out[name.lstrip("/")] = rt.strip()
    return out


def app_runtimes(insts):
    """[(instance state, runtime its containers run with, configured runtime)]. The actual
    runtime is "-" for static-only apps (no containers), "?" if Docker doesn't know the
    containers, "mixed" if they differ."""
    rts = container_runtimes([c for st in insts for c in st.get("containers", {}).values()])
    cfgs, out = {}, []
    for st in insts:
        conts = list(st.get("containers", {}).values())
        found = {rts[c] for c in conts if c in rts}
        actual = "-" if not conts else "?" if not found else found.pop() if len(found) == 1 else "mixed"
        if st["project"] not in cfgs:
            cfgs[st["project"]] = load_config(st["project"])["runtime"]
        out.append((st, actual, cfgs[st["project"]]))
    return out


def runtime_outdated(actual, configured):
    return actual not in ("-", "?", configured)


def last_deploy_jobs(name=None):
    """{(project, deployment): its newest deploy job}."""
    out = {}
    for proj in ([name] if name else (sorted(os.listdir(PROJECTS_ETC)) if os.path.isdir(PROJECTS_ETC) else [])):
        for r in project_runs(proj):
            if r.get("kind") == "deploy" and r.get("instance"):
                k = (proj, r["instance"])
                if k not in out or r["started"] > out[k]["started"]:
                    out[k] = r
    return out


FAILED_JOB = ("failed", "stale", "timeout", "stopped")


def deployment_rows(name=None, raw_runtime=False):
    """Deployments (staging, prod, previews) as table rows, and whether any runs with an
    outdated runtime. STATE: running, deploying, failed (the last deploy failed; an older
    release may still be up), degraded (some services down) or stopped."""
    states = container_states()
    jobs = last_deploy_jobs(name)
    rows, outdated = [], False
    for st, actual, configured in app_runtimes(all_instances(name)):
        cont = st.get("containers", {})
        running = sum(1 for c in cont.values() if states.get(c) == "running")
        stale = runtime_outdated(actual, configured)
        outdated = outdated or stale
        job = jobs.pop((st["project"], st["instance"]), None)
        if job and run_is_stale(job):
            job["status"] = "stale"
        state = ("deploying" if job and job["status"] == "running"
                 else "failed" if job and job["status"] in FAILED_JOB and job["started"] >= st["updated"]
                 else "stopped" if cont and not running else "degraded" if running < len(cont) else "running")
        if state == "running" and st["instance"] == "prod" \
                and (read_json(watch_path(st["project"]), {}) or {}).get("fails", 0) >= WATCH_FAILS:
            state = "unhealthy"   # its health check failed (the autodeploy timer's watch)
        rows.append({"project": st["project"], "deployment": st["instance"], "state": state,
                     "url": f"https://{st['domain']}" if st.get("domain") else "-",
                     "commit": st["commit"][:10], "services": f"{running}/{len(cont)} running" if cont else "static",
                     "runtime": f"{actual} -> {configured}" if stale and not raw_runtime else actual,
                     "runtime_configured": configured,
                     "updated": st["updated"][:16].replace("T", " "), "last_job": job and job["run"]})
    for (proj, inst), job in jobs.items():   # never deployed yet: on its way, or just failed
        if job["status"] == "running" or (job["status"] in FAILED_JOB
                                          and age_seconds(job["started"]) < RUN_RECENT_HOURS * 3600):
            rows.append({"project": proj, "deployment": inst, "url": job.get("url") or "-", "commit": "-",
                         "state": "deploying" if job["status"] == "running" else "failed", "services": "-",
                         "runtime": "-", "runtime_configured": "-", "updated": "-", "last_job": job["run"]})
    return rows, outdated


def cmd_deployments(a):
    require_root()
    if a.name:
        require_project(a.name)
    rows, outdated = deployment_rows(a.name, raw_runtime=a.json)
    if a.json:
        print(json.dumps(rows, indent=2))
        return
    if not rows:
        print("Nothing deployed.")
        return
    print_table(rows, ["project", "deployment", "state", "url", "commit", "services", "runtime", "updated"])
    if outdated:
        print("\nA -> B: it runs with A, but its config says B. It switches with the next deploy,")
        print("or now: skyard redeploy <project> <target>   (all: skyard redeploy --all)")
    if any(r["state"] == "failed" for r in rows):
        print("\nfailed: the last deploy failed. Why: skyard logs <project> <target> --deploy")
    if any(r["state"] == "unhealthy" for r in rows):
        print("\nunhealthy: its containers run, but its health check fails. What it says: skyard logs <project> prod")


def deployment_ref(args):
    """(project, deployment) for `<project> staging|prod|preview-<session>`, else None."""
    if not isinstance(args, list) or len(args) != 2:
        return None
    project, ref = args
    if not (ref in ("staging", "prod") or ref.startswith("preview-")):
        return None
    require_project(project)
    return project, (ref if ref in ("staging", "prod") else "preview-" + resolve_session_ref(project, ref[8:], True))


def deployment_logs(project, inst, service, tail):
    st = instance_state(project, inst)
    if not st:
        die(f"{project} {inst} is not deployed" + (" (its deploy failed: skyard logs "
                                                   f"{project} {inst} --deploy)" if last_deploy_jobs(project).get((project, inst)) else ""))
    cont = st.get("containers", {})
    if not cont:
        die(f"{project} {inst} has no running services (static files only)")
    svc = service or (next(iter(cont)) if len(cont) == 1 else None)
    if svc not in cont:
        die(f"choose a service with --service: {', '.join(cont)}")
    r = docker("logs", "--tail", str(tail), cont[svc], check=False)
    sys.stdout.write(r.stdout)
    sys.stdout.write(r.stderr)


def show_deployment(project, inst, as_json):
    rows = [r for r in deployment_rows(project)[0] if r["deployment"] == inst]
    if not rows:
        die(f"{project} {inst} is not deployed")
    r = rows[0]
    if as_json:
        print(json.dumps(r, indent=2))
        return
    print(f"deployment {project} {inst}")
    for k in ("state", "url", "commit", "services", "runtime", "updated"):
        print(f"{k + ':':10} {r[k]}")
    if r["last_job"]:
        job = read_json(run_path(r["last_job"])) or {}
        print(f"{'last job:':10} {r['last_job']} {job.get('status')} ({local_time(job['started']) if job.get('started') else '-'})"
              f"   log: skyard logs {project} {inst} --deploy")


def cmd_env(a):
    """skyard env <project> check | inherit [on|off] | copy <from> <to> [--yes]
                 | <staging|prod> [list | set <VAR> | unset <VAR>]"""
    require_root()
    require_project(a.name)
    args = list(a.args)
    if not args:
        die("usage: skyard env <project> <staging|prod> [list|set VAR|unset VAR] | check | inherit [on|off] "
            "| copy <from> <to>")
    sub = args[0]
    cfg = load_config(a.name)

    if sub == "check":
        r = git(gitdir(a.name), "rev-parse", "--verify", "-q", f"refs/heads/{cfg['branch']}", check=False)
        commit = r.stdout.strip()
        text = repo_file(a.name, commit, "deploy.toml")
        try:
            services = parse_manifest(text, cfg) if text else {}
        except DeployError:
            services = {}
        need = required_env(a.name, commit, services)
        if not need:
            print("The repo has no .env.example, so there is nothing to check.")
            return
        problems = 0
        for env in ENV_TARGETS:
            missing = sorted(need - set(effective_env(a.name, env)))
            note = " (inherits prod)" if env == "staging" and cfg.get("env_inherit") else ""
            print(f"{env:8} " + ("complete" if not missing else "missing: " + ", ".join(missing)) + note)
            problems += bool(missing)
        sys.exit(1 if problems else 0)

    if sub == "inherit":
        if len(args) == 1:
            on = cfg.get("env_inherit")
            print(f"{a.name}: staging and previews {'use prod.env, with staging.env overrides' if on else 'use only staging.env'}"
                  f" (deploy.env_inherit = {'true' if on else 'false'})")
            return
        set_project_key(a.name, "deploy.env_inherit", config_value("deploy.env_inherit", args[1]))
        on = load_config(a.name)["env_inherit"]
        print(f"{a.name}: deploy.env_inherit = {'true' if on else 'false'}. Takes effect with the next deploy.")
        if on:
            print("Note: previews run unreviewed code; with this, they get your prod values.")
        return

    if sub == "copy":
        if len(args) != 3 or set(args[1:]) != set(ENV_TARGETS):
            die("usage: skyard env <project> copy prod staging   (or staging prod)")
        src, dst = args[1], args[2]
        values, target = read_env(env_path(a.name, src)), read_env(env_path(a.name, dst))
        if not values:
            die(f"{src} has no variables")
        clash = sorted(k for k in values if k in target and target[k] != values[k])
        if clash and not a.yes:
            confirm(f"This overwrites {', '.join(clash)} in {dst}. Type 'yes' to continue: ", "yes", False)
        target.update(values)
        write_env(env_path(a.name, dst), target)
        audit("env_copy", project=a.name, src=src, dst=dst, vars=sorted(values))
        print(f"Copied {len(values)} variable(s) from {src} to {dst}.")
        return

    if sub not in ENV_TARGETS:
        die("the environment is staging or prod (previews use staging)")
    action = args[1] if len(args) > 1 else "list"
    var = args[2] if len(args) > 2 else None
    path = env_path(a.name, sub)
    values = read_env(path)
    if action == "list":
        inherit = sub == "staging" and cfg.get("env_inherit")
        shown = effective_env(a.name, sub)
        for k in sorted(shown):
            src = "" if not inherit else ("  (staging)" if k in values else "  (from prod)")
            print(f"{k}={'(empty)' if not shown[k] else '********'}{src}")
        if not shown:
            print(f"(no variables in {path})")
        return
    if action not in ("set", "unset"):
        die("the action is list, set or unset")
    if not var or not ENVNAME_RE.match(var):
        die("give a variable name like API_KEY")
    if action == "unset":
        if values.pop(var, None) is None:
            die(f"{var} is not set in {sub}")
        write_env(path, values)
        audit("env_unset", project=a.name, env=sub, var=var)
        print(f"Removed {var} from {sub}.")
        return
    if sys.stdin.isatty():
        value = getpass.getpass(f"{var} for {a.name} {sub}: ")
    else:
        value = sys.stdin.readline().rstrip("\n")
    if "\n" in value or "\r" in value:
        die("values cannot contain line breaks")
    values[var] = value
    write_env(path, values)
    audit("env_set", project=a.name, env=sub, var=var)
    print(f"Set {var} for {sub}. It takes effect with the next deploy.")


def cmd_staging_login(a):
    require_root()
    cfg = load_config()
    if not re.match(r"^[A-Za-z0-9._-]+$", a.user):
        die("user names use letters, digits, dots, dashes and underscores")
    if not sys.stdin.isatty():
        die("run this in a terminal")
    pw = getpass.getpass(f"Password for staging user '{a.user}': ")
    if len(pw) < 12:
        die("use at least 12 characters")
    if getpass.getpass("Repeat: ") != pw:
        die("the passwords differ")
    try:
        r = subprocess.run(["docker", "compose", "--project-directory", cfg["router_dir"], "exec", "-T",
                            cfg["router_service"], "caddy", "hash-password"],
                           input=pw + "\n", capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:
        die("hashing the password timed out")
    h = r.stdout.strip().splitlines()[-1] if r.stdout.strip() else ""
    if r.returncode != 0 or not h.startswith("$2"):
        die(f"could not hash the password with the router's caddy: {git_error(r.stderr)}")
    path = cfg["staging_auth_file"]
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(f"{a.user} {h}\n")
    audit("staging_login", user=a.user)
    print(f"Staging login set for '{a.user}'.")
    router_sync(cfg)


def router_sync(cfg, name=None, instances=None):
    """Rewrite the router files of deployed instances from their saved state."""
    n = 0
    for st in all_instances(name):
        if not st.get("domain") or (instances is not None and st["instance"] not in instances):
            continue
        content = render_router(st["project"], st["instance"], st["domain"], st["release"], f"{RELEASES}/{st['project']}/{st['release']}",
                                st["services"], st.get("ports", {}),
                                auth_for(load_config(st["project"]), st["project"], st["instance"]))
        try:
            router_apply(cfg, st["domain"], content)
            n += 1
        except DeployError as e:
            print(f"skyard: warning: {st['project']} {st['instance']}: {e}", file=sys.stderr)
    print(f"Router updated for {n} deployed instance(s).")


def cmd_router_sync(a):
    require_root()
    router_sync(load_config())


def cmd_autodeploy(a):
    """For a timer: deploy staging when main moved, and remove previews of merged branches.
    Also moves the approval queue on, in case the reply listener isn't running."""
    require_root()
    try:
        queue_advance(load_config())
    except OSError as e:
        print(f"skyard: warning: approval queue: {e}", file=sys.stderr)
    for name in sorted(os.listdir(PROJECTS_ETC)) if os.path.isdir(PROJECTS_ETC) else []:
        cfg = load_config(name)
        if gh_repo(cfg):
            sync_base(name, cfg)
            try:
                for s in gh_check_merged_prs(name, cfg):
                    print(f"{name}: session {s} was merged on GitHub")
            except OSError as e:
                print(f"skyard: warning: {name}: checking pull requests: {e}", file=sys.stderr)
        try:
            if maybe_maintenance(name, cfg):
                print(f"{name}: maintenance run started")
        except (OSError, DeployError) as e:
            print(f"skyard: warning: {name}: maintenance: {e}", file=sys.stderr)
        if not cfg.get("app_domain"):
            continue
        try:
            w = watch_prod(name, cfg)
            if w and w.get("fails"):
                print(f"{name}: prod health check failed ({w['detail']})")
        except (OSError, ValueError) as e:
            print(f"skyard: warning: {name}: watching prod: {e}", file=sys.stderr)
        gd = gitdir(name)
        main = git(gd, "rev-parse", "--verify", "-q", f"refs/heads/{cfg['branch']}", check=False).stdout.strip()
        for st in all_instances(name):
            if not st["instance"].startswith("preview-"):
                continue
            session = st["instance"].split("-", 1)[1]
            tip = git(gd, "rev-parse", "--verify", "-q", branch_ref(gd, session) or "refs/heads/-", check=False)
            merged = tip.returncode != 0 or git(gd, "merge-base", "--is-ancestor", tip.stdout.strip(),
                                                main, check=False).returncode == 0
            if merged and st["commit"] != main:
                print(f"{name}: removing preview {session} (branch merged or gone)")
                undeploy_instance(cfg, name, st["instance"], purge=True)
        if not cfg.get("auto_staging") or not main:
            continue
        st = instance_state(name, "staging")
        if st and st["commit"] == main:
            continue
        rec = maybe_deploy(name, "staging")
        if rec:
            print(f"{name}: deploying {main[:10]} to staging ({rec['run']})")
    try:
        scheduled_images_check(load_config())
    except (OSError, ValueError) as e:
        print(f"skyard: warning: image check: {e}", file=sys.stderr)
