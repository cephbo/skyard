# skyard: testgate - The project's own tests must pass before a merge.
# Part of the skyard CLI: bin/skyard loads lib/skyard/*.py in order into one namespace,
# so every part sees everything defined in the parts before it (and, at run time, after it).

# --- Tests before merge ------------------------------------------------------------------
# A [test] section in deploy.toml names a command (and the runtime it runs in), and a merge
# needs it to pass. Two things keep a session from passing its own gate:
#   - the command is main's: the [test] on the base branch's tip, never the session's. A session
#     that changes or removes [test] can only be merged with --skip-tests (a code);
#   - it runs on what the merge would write: main's tip merged with the session's tip (git
#     merge-tree), in a container like a build's (the runtime's build image, internet, the
#     sessions' cache, no secrets, no app environment).
# A result belongs to (main's tip, session's tip): a new commit on either side needs a new run.
# Tests start by themselves after a run with commits, so they're usually done by the time you
# merge. Without [test] on main, merges go ahead with a note.

TEST_KEYS = {"runtime", "command", "dir"}


def parse_test_section(t, cfg):
    """(spec, errors) of deploy.toml's [test]."""
    errors = []
    if not isinstance(t, dict):
        return None, ["[test]: must be a table"]
    unknown = set(t) - TEST_KEYS
    if unknown:
        errors.append(f"[test]: unknown keys: {', '.join(sorted(unknown))} (runtime, command, dir)")
    if t.get("runtime") not in cfg["runtimes"]:
        errors.append(f"[test]: runtime must be one of: {', '.join(sorted(cfg['runtimes']))}")
    if not isinstance(t.get("command"), str) or not t["command"].strip():
        errors.append("[test]: command is required, e.g. \"pip install -r requirements.txt && pytest\"")
    d = t.get("dir", ".")
    if d != "." and (not isinstance(d, str) or not RELPATH_RE.match(d) or ".." in d.split("/")):
        errors.append("[test]: dir must be a relative path inside the repo")
    return {"runtime": t.get("runtime"), "command": t.get("command"), "dir": d if isinstance(d, str) else "."}, errors


def test_spec(name, commit):
    """The [test] of deploy.toml at a commit (or tree), None without one; raises DeployError if
    it's wrong."""
    text = repo_file(name, commit, "deploy.toml")
    if text is None:
        return None
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise DeployError(f"deploy.toml is not valid TOML: {e}")
    if "test" not in data:
        return None
    spec, errors = parse_test_section(data["test"], load_config(name))
    if errors:
        raise DeployError("deploy.toml has problems:\n  - " + "\n  - ".join(errors))
    return spec


def test_range(name, session):
    """(main's tip, the session's tip): what a test result belongs to. (None, None) without a
    branch."""
    cfg, gd = load_config(name), gitdir(name)
    ref = branch_ref(gd, session)
    head = git(gd, "rev-parse", "--verify", "-q", f"refs/heads/{cfg['branch']}", check=False).stdout.strip()
    if not ref or not head:
        return None, None
    return head, git(gd, "rev-parse", ref).stdout.strip()


def test_plan(name, head, tip):
    """What the tests of (head, tip) run: {"spec", "tree", "changed", "main_spec"}. spec is
    main's [test] (or, while main has none, the merge's: tests being added); tree is the merge
    result (the tip if it conflicts); changed: the merge would change or remove main's [test]."""
    tree = merge_tree(gitdir(name), head, tip) or tip
    main_spec = test_spec(name, head)
    try:
        merged = test_spec(name, tree)
    except DeployError:
        merged = {"invalid": True}
    return {"spec": main_spec or merged, "tree": tree, "main_spec": main_spec,
            "changed": main_spec is not None and merged != main_spec}


def tests_dir(name):
    return f"{STATE}/{name}/tests"


def test_path(name, base, tip):
    return f"{tests_dir(name)}/{base[:12]}-{tip[:12]}.json"


def test_for(name, base, tip):
    rec = read_json(test_path(name, base, tip))
    if rec and rec.get("status") == "running":
        run = read_json(run_path(rec["run"])) or {}
        if run.get("status") != "running" or run_is_stale(run):   # the worker died
            rec["status"] = "failed"
    return rec


def start_test(name, base, tip, session, force=False):
    """Start the tests of (main's tip = base, the session's tip) in the background, unless they
    ran (or run) already. force: run them again although they failed or passed."""
    rec = test_for(name, base, tip)
    if rec and (rec["status"] == "running" or (not force and rec["status"] == "pass")):
        return rec
    plan = test_plan(name, base, tip)
    spec = plan["spec"]
    if spec is None or spec.get("invalid"):
        raise DeployError(f"there is no [test] in deploy.toml on {load_config(name)['branch']}")
    os.makedirs(tests_dir(name), mode=0o700, exist_ok=True)
    os.makedirs(RUNS_DIR, mode=0o700, exist_ok=True)
    rid = secrets.token_hex(4)
    run = {"run": rid, "kind": "test", "project": name, "session": session, "mode": "test",
           "branch": f"skyard/{session}", "prompt": None, "task": f"test {tip[:8]}: {spec['command'][:60]}",
           "status": "running", "started": now(), "ended": None, "exit_code": None, "ahead": None,
           "message": None, "base": base, "tip": tip, "tree": plan["tree"], "spec": spec, "actor": actor()}
    write_json(run_path(rid), run)
    rec = {"base": base, "tip": tip, "session": session, "status": "running", "run": rid, "started": run["started"]}
    write_json(test_path(name, base, tip), rec)
    audit("test_start", project=name, session=session, base=base, tip=tip, run=rid)
    log = open(run_path(rid, "worker.log"), "w")
    lock = os.open(run_path(rid, "lock"), os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(lock, fcntl.LOCK_EX)   # like reviews: run_is_stale sees the worker alive by it
    try:
        subprocess.Popen([sys.executable, "-I", os.path.abspath(__file__), "_test", name, rid],
                         start_new_session=True, pass_fds=(lock,), stdin=subprocess.DEVNULL,
                         stdout=log, stderr=subprocess.STDOUT)
    finally:
        os.close(lock)
    return rec


def test_worker(name, rid):
    run = load_run(rid)
    cfg = load_config(name)
    spec, tip, tree = run["spec"], run["tip"], run.get("tree") or run["tip"]
    work = tempfile.mkdtemp(dir=TMP_DIR, prefix="test-")
    status, message, rc = "failed", "", None
    cname = f"skyard-test-{rid}"
    try:
        src = f"{work}/app"
        os.makedirs(src)
        arch = subprocess.Popen(["git", "-c", f"safe.directory={gitdir(name)}", "--git-dir", gitdir(name),
                                 "archive", "--format=tar", tree], stdout=subprocess.PIPE)
        tar = subprocess.run(["tar", "-x", "--no-same-owner", "-C", src], stdin=arch.stdout,
                             capture_output=True, text=True)
        assert arch.stdout is not None
        arch.stdout.close()
        if arch.wait() != 0 or tar.returncode != 0:
            raise DeployError(f"exporting the commit failed: {tar.stderr.strip()}")
        if not os.path.isdir(os.path.join(src, spec["dir"])):
            raise DeployError(f"[test] dir {spec['dir']} does not exist in the repo")
        lchown_tree(work, APPS_UID, APPS_UID)
        cache = build_cache(name, False)   # the sessions' cache, never the one releases build with
        rt = cfg["runtimes"][spec["runtime"]]
        args = ["docker", "run", "--rm", "--name", cname,
                "--runtime", cfg["runtime"], "--network", cfg["network"],
                "--cap-drop=ALL", "--security-opt", "no-new-privileges",
                "--pids-limit", str(cfg["pids_limit"]), "--memory", str(cfg["memory"]),
                "--cpus", str(cfg["cpus"]), "--user", f"{APPS_UID}:{APPS_UID}",
                "--tmpfs", "/tmp:rw,exec,size=2g",
                "-v", f"{src}:/app", "-v", f"{cache}:/cache",
                "-w", "/app" if spec["dir"] == "." else f"/app/{spec['dir']}",
                "-e", "HOME=/tmp", "-e", "CI=1",
                "-e", "PIP_CACHE_DIR=/cache/pip", "-e", "npm_config_cache=/cache/npm",
                "-e", "GOPATH=/cache/go", "-e", "GOCACHE=/cache/go-build", "-e", "GOFLAGS=-buildvcs=false",
                "--label", "skyard.test=1", "--label", f"skyard.project={name}"]
        args += resolv_conf(cfg) + test_env_args(cfg, name, run)
        setup_env, command = with_setup(rt, spec["command"], "build")
        args += setup_env + ["--entrypoint", "sh", rt["build"], "-c", command]
        with open(run_path(rid, "out"), "a") as out:
            out.write(f"[skyard] testing {tip[:12]} merged into {run['base'][:12]} "
                      f"({spec['runtime']}): {spec['command']}\n")
            out.flush()
            try:
                rc = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                                    timeout=int(cfg["build_timeout_minutes"]) * 60).returncode
            except subprocess.TimeoutExpired:
                subprocess.run(["docker", "kill", cname], capture_output=True)
                message = f"the tests took longer than {cfg['build_timeout_minutes']} minutes"
        if rc == 0:
            status, message = "pass", "the tests passed"
        elif not message:
            with open(run_path(rid, "out"), encoding="utf-8", errors="replace") as f:
                tail = clean_text(f.read()[-3000:]).strip()
            message = f"the tests failed (exit {rc}):\n{tail}"
    except (OSError, subprocess.CalledProcessError, DeployError) as e:
        message = f"the tests could not run: {e}"
    finally:
        shutil.rmtree(work, ignore_errors=True)
    run = load_run(rid)
    run.update({"status": "done" if status == "pass" else "failed", "ended": now(), "exit_code": rc,
                "message": message[-4000:], "verdict": status})
    write_json(run_path(rid), run)
    rec = read_json(test_path(name, run["base"], tip)) or {}
    rec.update({"status": status, "ended": run["ended"]})
    write_json(test_path(name, run["base"], tip), rec)
    audit("test_end", project=name, run=rid, status=status)
    if status != "pass" and rc is not None:   # the tests ran and failed: maybe a fix run
        try:
            maybe_fix(name, run["session"])
        except (OSError, DeployError) as e:
            print(f"skyard: warning: fix run not started: {e}", file=sys.stderr)
    if status != "pass":   # passing tests are the normal case: only failures are worth a message
        ok, _ = notify(cfg, {"event": "test_finished", "run": rid, "project": name,
                             "session": run["session"], "branch": run["branch"], "status": "tests FAILED",
                             "task": run["task"], "message": message[-1500:],
                             "started": run["started"], "ended": run["ended"]})
        if ok is not None:
            run["notified"] = ok
            write_json(run_path(rid), run)


def test_env_args(cfg, name, run):
    """Extra environment for a test container (nothing yet: tests get no secrets)."""
    return []


def maybe_test(name, session):
    """Start a session's tests once its branch has new commits, if main's deploy.toml has [test]
    (or the session adds one)."""
    base, tip = merge_range(name, session)
    head, tip = test_range(name, session)
    if not tip or base == tip:
        return None
    try:
        spec = test_plan(name, head, tip)["spec"]
    except DeployError:
        return None   # the merge's check says what's wrong
    if not spec or spec.get("invalid"):
        return None
    return start_test(name, head, tip, session)


def test_gate(name, base, tip, session, skip):
    """Before a merge of the session's tip into main's tip (base): main's tests have to pass on
    the merge result."""
    if base == tip:
        return
    try:
        plan = test_plan(name, base, tip)
    except DeployError as e:
        if not skip:
            die(f"{e}\nFix deploy.toml on {load_config(name)['branch']}, or merge anyway with --skip-tests "
                "(needs an authenticator code).")
        plan = {"spec": None, "changed": False}
    if plan["changed"] and not skip:
        die(f"session {session} changes or removes [test] in deploy.toml. The tests that guard merges are "
            f"the ones on {load_config(name)['branch']}, so this needs your word: merge with --skip-tests "
            "(an authenticator code), after looking at the change: skyard diff "
            f"{name} {session}")
    spec = plan["spec"]
    if (spec is None or spec.get("invalid")) and not skip:
        say("No [test] in deploy.toml: merging without tests.", "warn")
        return
    rec = test_for(name, base, tip)
    if rec and rec["status"] == "pass":
        return
    scope = f"session {session}"
    if skip:
        if not os.environ.get("SKYARD_APPROVED"):
            if not sys.stdin.isatty():
                die("--skip-tests needs an authenticator code: run it at a terminal, or request it "
                    "(skyard request ...)")
            code = input(f"The tests of {scope} haven't passed. Authenticator code to go ahead anyway: ")
            try:
                otp_verify(load_config(), code, f"skip the tests of {scope}")
            except ApprovalError as e:
                die(str(e))
        audit("tests_skipped", project=name, session=session, base=base, tip=tip,
              run=rec and rec.get("run"), status=rec and rec.get("status"))
        say(f"Going ahead without passing tests of {scope}.", "warn")
        return
    if not rec:
        rec = start_test(name, base, tip, session)
        die(f"{scope} needs passing tests first; they have started (run {rec['run']}). Follow them: "
            f"skyard logs {rec['run']}  (or: skyard wait {rec['run']}), then try again")
    if rec["status"] == "running":
        die(f"the tests of {scope} are still running: skyard wait {rec['run']}  (or: skyard logs {rec['run']})")
    die(f"the tests of {scope} failed: skyard logs {rec['run']}\n"
        f"Fix them (the next commits are tested again), run them again with: skyard test {name} {session}, "
        f"or merge anyway with --skip-tests (needs an authenticator code).")


def cmd_test(a):
    """skyard test <project> <session>: run a session's tests now (again, if they ran)."""
    require_root()
    require_project(a.name)
    session = resolve_session_ref(a.name, a.session)
    require_session(a.name, session)
    mbase, tip = merge_range(a.name, session)
    if not tip or mbase == tip:
        die(f"session {session} has no commits to test")
    base, tip = test_range(a.name, session)
    try:
        rec = start_test(a.name, base, tip, session, force=True)
    except DeployError as e:
        die(str(e))
    if a.json and not a.wait:
        print(json.dumps(rec, indent=2))
        return
    if not a.wait:
        print(f"Testing {tip[:12]} (run {rec['run']}). Follow it: skyard logs {rec['run']}")
        return
    cmd_wait(argparse.Namespace(run=rec["run"], timeout=0, json=a.json))
