# skyard: approvals - Prod approvals: one-time codes, the request queue, replies in the ntfy topic.
# Part of the skyard CLI: bin/skyard loads lib/skyard/*.py in order into one namespace,
# so every part sees everything defined in the parts before it (and, at run time, after it).

# --- Prod: one-time codes ------------------------------------------------------------

APPROVALS_DIR = f"{STATE}/approvals"
BACKUPS_ROOT = "/srv/skyard/backups"
OTP_MAX_FAILURES = 5


def totp(secret_b32, step):
    key = base64.b32decode(secret_b32.upper() + "=" * (-len(secret_b32) % 8))
    digest = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    off = digest[-1] & 0x0F
    code = (struct.unpack(">I", digest[off:off + 4])[0] & 0x7FFFFFFF) % 1_000_000
    return f"{code:06d}"


def otp_state_path():
    return f"{APPROVALS_DIR}/otp-state.json"


def otp_secret(cfg):
    data = read_json(cfg["totp_file"])
    return (data or {}).get("secret")


def otp_lock():
    os.makedirs(APPROVALS_DIR, mode=0o700, exist_ok=True)
    fd = os.open(f"{APPROVALS_DIR}/otp.lock", os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)
    return fd


def otp_close_step():
    """An active request left without a code: codes from this step count as used from now on."""
    fd = otp_lock()
    try:
        st = read_json(otp_state_path(), {"last_step": 0, "failures": 0, "locked": False})
        st["not_before_step"] = max(st.get("not_before_step", 0), int(time.time() // 30))
        write_json(otp_state_path(), st)
    finally:
        os.close(fd)


def otp_failure_count():
    fd = otp_lock()
    try:
        st = read_json(otp_state_path(), {"last_step": 0, "failures": 0, "locked": False})
        return int(st.get("failures", 0))
    finally:
        os.close(fd)


def otp_verify(cfg, code, purpose):
    """Verify a code: single use, +-30s, locked after repeated failures. Raises ApprovalError."""
    secret = otp_secret(cfg)
    if not secret:
        raise ApprovalError("no authenticator is set up yet; on the host run: skyard otp-setup")
    fd = otp_lock()
    try:
        st = read_json(otp_state_path(), {"last_step": 0, "failures": 0, "locked": False})
        if st.get("locked"):
            raise ApprovalError("approvals are locked after too many wrong codes; on the host run: skyard otp-unlock")
        code = (code or "").strip().replace(" ", "")
        step = int(time.time() // 30)
        ok_step = None
        closed = False
        used = False
        if re.fullmatch(r"\d{6}", code):
            for s in (step - 1, step, step + 1):
                if hmac.compare_digest(totp(secret, s), code):
                    if s <= st.get("last_step", 0):
                        used = True
                    elif s <= st.get("not_before_step", 0):
                        closed = True
                    else:
                        ok_step = s
                        break
        if ok_step is None and closed:
            audit("otp_refused", purpose=purpose, reason="request_closed")
            raise ApprovalError("this code counts as already used: a request was closed after it was made; wait for the next one")
        if ok_step is None:
            st["failures"] = st.get("failures", 0) + 1
            if st["failures"] >= OTP_MAX_FAILURES:
                st["locked"] = True
            write_json(otp_state_path(), st)
            audit("otp_failed", purpose=purpose, failures=st["failures"], locked=st["locked"])
            if st["locked"]:
                raise ApprovalError("wrong code; approvals are now locked. On the host run: skyard otp-unlock")
            raise ApprovalError("this code was already used; wait for the next one" if used else
                f"wrong code ({st['failures']} of {OTP_MAX_FAILURES} attempts)")
        st.update({"last_step": ok_step, "failures": 0})
        write_json(otp_state_path(), st)
        audit("otp_ok", purpose=purpose)
    finally:
        os.close(fd)


def cmd_otp_setup(a):
    require_root()
    cfg = load_config()
    if otp_secret(cfg) and not a.reset:
        die("an authenticator is already set up; use --reset to replace it (the old one stops working)")
    if not sys.stdin.isatty():
        die("run this in a terminal")
    secret = base64.b32encode(os.urandom(20)).decode().rstrip("=")
    host = socket.gethostname().split(".")[0]
    uri = f"otpauth://totp/skyard:{host}?secret={secret}&issuer=skyard&digits=6&period=30"
    print("Add this to your authenticator app:\n")
    if shutil.which("qrencode"):
        subprocess.run(["qrencode", "-t", "ansiutf8", uri])
    else:
        print("(install qrencode to get a QR code here: pacman -S qrencode, or apt install qrencode)\n")
    print(f"  account: skyard:{host}\n  key:     {secret}\n")
    for _ in range(3):
        code = input("Enter the 6-digit code it shows, to confirm: ").strip()
        step = int(time.time() // 30)
        used = next((s for s in (step - 1, step, step + 1) if hmac.compare_digest(totp(secret, s), code)), None)
        if used is not None:
            break
        print("That code doesn't match. Check the entry and try again.")
    else:
        die("not confirmed; nothing was changed")
    path = cfg["totp_file"]
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    write_json(path, {"secret": secret, "created": now()})
    os.makedirs(APPROVALS_DIR, mode=0o700, exist_ok=True)
    write_json(otp_state_path(), {"last_step": used, "failures": 0, "locked": False})   # that code is spent
    audit("otp_setup", reset=bool(a.reset))
    print("Authenticator set up. Prod deploys now need a code from it.")


def cmd_otp_unlock(a):
    require_root()
    fd = otp_lock()
    try:
        st = read_json(otp_state_path(), {"last_step": 0, "failures": 0, "locked": False})
        st.update({"failures": 0, "locked": False})
        write_json(otp_state_path(), st)
    finally:
        os.close(fd)
    audit("otp_unlock")
    print("Approvals unlocked.")


# --- Approvals: one queue for prod deploys and host commands ------------------------
#
# Hermes (or you) asks for something that needs your authenticator: a prod deploy or
# rollback, or one of the APPROVABLE commands below. Requests wait in a queue; only the
# oldest one is active, and only the active one gets a push. A code always goes to the
# active request, so it belongs to the push you saw last, even when several agents ask at
# once. Codes come from `skyard approve <id> <code>` (Hermes, or the host) or as a reply in
# the ntfy topic, read by `skyard approvals-listen` (skyard-approvals.service).

class ApprovalError(Exception):
    pass


QUEUE_MAX_WAIT_MINUTES = 60          # a request still waiting after this long expires
APPROVABLE = ("init", "drop", "undeploy", "redeploy", "config", "env", "rename", "merge", "revert", "restore")
GITHUB_URL_RE = re.compile(r"^https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?(\.git)?$")
REPLY_CODE_RE = re.compile(r"^(?:([0-9a-f]{6})\s+)?(\d{3}\s?\d{3})$")
REPLY_NO_RE = re.compile(r"^(?:no|n|reject|deny)(?:\s+([0-9a-f]{6}))?$")


def utcnow():
    return dt.datetime.now(dt.timezone.utc)


def ntfy_push(cfg, title, body, click=None, priority="high", tags="rocket"):
    """Send a push to the approvals topic, with a token Hermes never sees. Returns error or None.
    Every push carries the tag "skyard", so the reply listener can tell them from your replies."""
    env = read_env(cfg["approval_ntfy_env"])
    token = env.get("NTFY_TOKEN")
    if not token:
        return f"NTFY_TOKEN missing in {cfg['approval_ntfy_env']}"
    headers = {"Authorization": f"Bearer {token}", "Title": title.encode("ascii", "replace").decode(),
               "Priority": priority, "Tags": f"{tags},skyard"}
    if click:
        headers["Click"] = click
    req = urllib.request.Request(f"{cfg['approval_ntfy_url'].rstrip('/')}/{cfg['approval_ntfy_topic']}",
                                 data=body.encode(), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15):
            return None
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            return (f"ntfy answered HTTP {e.code}: the token's user may not publish to "
                    f"'{cfg['approval_ntfy_topic']}' (check: ntfy access)")
        return f"ntfy answered HTTP {e.code}"
    except (urllib.error.URLError, OSError) as e:
        return f"ntfy not reachable: {e}"


def ntfy_can_read(cfg, token):
    """(True/False, info) whether this token (or nobody, with None) may read the topic,
    using ntfy's auth check; (None, reason) if that can't be told."""
    url = f"{cfg['approval_ntfy_url'].rstrip('/')}/{cfg['approval_ntfy_topic']}/auth"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"} if token else {})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status == 200, "ok"
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            return False, f"HTTP {e.code}"
        return None, f"HTTP {e.code}"
    except (urllib.error.URLError, OSError) as e:
        return None, str(e)


def approval_path(aid):
    return f"{APPROVALS_DIR}/{aid}.json"


def read_request(aid):
    if not re.fullmatch(r"[0-9a-f]{6}", aid or ""):
        raise ApprovalError("request IDs are 6 hex characters")
    req = read_json(approval_path(aid))
    if not req:
        raise ApprovalError(f"unknown request {aid}")
    return req


def all_requests():
    files = sorted(os.listdir(APPROVALS_DIR)) if os.path.isdir(APPROVALS_DIR) else []
    reqs = [read_json(f"{APPROVALS_DIR}/{f}") for f in files if re.fullmatch(r"[0-9a-f]{6}\.json", f)]
    return sorted((r for r in reqs if r), key=lambda r: r.get("queued") or r.get("created") or "")


def queue_lock():
    os.makedirs(APPROVALS_DIR, mode=0o700, exist_ok=True)
    fd = os.open(f"{APPROVALS_DIR}/queue.lock", os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)
    return fd


def request_finished(cfg, req):
    """Tell Hermes how a request ended (webhook), like a run or deploy."""
    payload = {"event": "approval_finished", "request": req["id"], "kind": req.get("kind"),
               "title": req.get("title") or "", "project": req.get("project") or "",
               "status": req["status"], "message": (req.get("result") or "")[-1500:],
               "created": req.get("created"), "ended": now(),
               # the fields of a run notification, for a route that only has that template
               "run": req["id"], "session": "", "branch": "", "ahead": 0, "task": req.get("title") or "",
               "pr_url": "", "warning": "", "started": req.get("created")}
    ok, info = notify(cfg, payload, "approval")
    if ok is not None:
        audit("notify", request=req["id"], ok=ok, info=info)


def queue_advance(cfg):
    """Expire what is overdue, then make the oldest waiting request active and send its push.
    Returns (active request or None, push error or None)."""
    ended = []
    fd = queue_lock()
    try:
        t = utcnow()
        active = None
        closed_active = False
        for r in all_requests():
            if r["status"] == "pending" and t > dt.datetime.fromisoformat(r["expires"]):
                r["status"] = "expired"
                closed_active = True
            elif r["status"] == "queued" and \
                    t > dt.datetime.fromisoformat(r["created"]) + dt.timedelta(minutes=QUEUE_MAX_WAIT_MINUTES):
                r["status"] = "expired"
            elif r["status"] == "pending":
                active = r
                continue
            else:
                continue
            write_json(approval_path(r["id"]), r)
            audit("request_expired", request=r["id"], kind=r.get("kind"), project=r.get("project"))
            ended.append(r)
        if closed_active:
            otp_close_step()
        err = None
        waiting = [r for r in all_requests() if r["status"] == "queued"]
        if not active and waiting:
            r = waiting[0]
            minutes = int(cfg["approval_minutes"])
            more = len(waiting) - 1
            body = (r["body"] + "\n\nReply with the code from your authenticator, in this topic or to "
                    "Hermes. Reply no to reject.\n" + f"Request {r['id']}, valid {minutes} minutes."
                    + (f" {more} more waiting." if more else ""))
            err = ntfy_push(cfg, r["title"], body, r.get("click"))
            if err:
                r["push_error"] = err
            else:
                r.update({"status": "pending", "activated": now(), "push_error": None,
                          "expires": (t + dt.timedelta(minutes=minutes)).isoformat(timespec="seconds")})
                audit("request_active", request=r["id"], kind=r.get("kind"), project=r.get("project"))
                active = r
            write_json(approval_path(r["id"]), r)
    finally:
        os.close(fd)
    for r in ended:
        ntfy_push(cfg, f"Expired: {r['title']}", f"Request {r['id']} expired without an approval.",
                  priority="low", tags="hourglass")
        request_finished(cfg, r)
    return active, err


def submit_request(cfg, req, a):
    """Queue a new request and report where it stands."""
    req["queued"] = utcnow().isoformat(timespec="microseconds")     # queue order, finer than "created"
    os.makedirs(APPROVALS_DIR, mode=0o700, exist_ok=True)
    write_json(approval_path(req["id"]), req)
    active, err = queue_advance(cfg)
    mine = read_json(approval_path(req["id"]))
    if mine["status"] == "queued" and not active and err:
        os.unlink(approval_path(req["id"]))
        die(f"could not send the approval push ({err}); nothing was requested")
    waiting = [r for r in all_requests() if r["status"] == "queued"]
    ahead = 1 + [r["id"] for r in waiting].index(req["id"]) if mine["status"] == "queued" else 0
    audit("request", request=req["id"], kind=req["kind"], project=req.get("project"),
          command=req.get("display"), queued_behind=ahead)
    if getattr(a, "json", False):
        print(json.dumps({"request": req["id"], "status": mine["status"], "waiting_ahead": ahead,
                          "expires": mine.get("expires"), "title": req.get("title"),
                          "display": req.get("display")}, ensure_ascii=False))
    elif mine["status"] == "pending":
        print(f"Approval requested ({req['id']}): {req['title']}.")
        print("A push went to your phone. Reply there with the code from your authenticator, or:")
        print(f"  skyard approve {req['id']} <code>")
    else:
        active_note = f", the active one: {active['title']}" if active else ""
        print(f"Request {req['id']} ({req['title']}) waits behind {ahead} other request(s){active_note}.")
        print("Its push comes when its turn comes.")


def request_prod(a, name, release, commit, services, kind):
    cfg = load_config(name)
    prod = instance_state(name, "prod")
    if prod and prod["release"] == release:
        die(f"prod already runs release {release}")
    missing = sorted(required_env(name, commit, services) - set(read_env(env_path(name, "prod"))))
    if missing:
        die(f"missing in the prod environment: {', '.join(missing)}; set with: skyard env {name} prod set <NAME>")
    rebuild = kind == "deploy" and any(s.get("build_env") for s in services.values())
    gd = gitdir(name)
    subject = git(gd, "log", "-1", "--format=%s", commit, check=False).stdout.strip()
    if prod:
        changes = git(gd, "log", "--oneline", "--no-decorate", "-n", "10",
                      f"{prod['commit']}..{commit}", check=False).stdout.strip()
        if not changes and kind == "rollback":
            changes = git(gd, "log", "--oneline", "--no-decorate", "-n", "10",
                          f"{commit}..{prod['commit']}", check=False).stdout.strip()
            changes = "Undoes:\n" + changes if changes else ""
    else:
        changes = "(first prod deploy)"
    lines = [f"{'Rollback' if kind == 'rollback' else 'Release'} {commit[:12]}: {subject}"]
    if rebuild:
        lines.append("Static parts are rebuilt with the prod variables.")
    if changes:
        lines.append("")
        if not changes.startswith(("Undoes", "(first")):
            lines.append("Changes:")
        lines.append(changes)
    if getattr(a, "review_skipped", False):
        lines += ["", "WITHOUT a passing review: approving this also overrides the review."]
    lines += ["", f"Requested by {actor()}."]
    staging = instance_state(name, "staging")
    # Only the newest prod request of a project matters: it replaces older ones, active or waiting.
    fd = queue_lock()
    try:
        closed_active = False
        for old in all_requests():
            if old.get("project") == name and old.get("kind") in ("deploy", "rollback") \
                    and old["status"] in ("queued", "pending"):
                if old["status"] == "pending":
                    closed_active = True
                old["status"] = "superseded"
                write_json(approval_path(old["id"]), old)
                audit("request_superseded", request=old["id"], project=name)
        if closed_active:
            otp_close_step()
    finally:
        os.close(fd)
    req = {"id": secrets.token_hex(3), "project": name, "kind": kind, "commit": commit, "release": release,
           "rebuild": rebuild, "status": "queued", "requested_by": actor(), "created": now(),
           "title": f"Prod {kind}: {name}", "body": "\n".join(lines),
           "click": f"https://{staging['domain']}" if staging and staging.get("domain") else None}
    submit_request(cfg, req, a)


def validate_command(argv):
    """Check a command Hermes wants approved. Returns (argv to run, display text, project).
    The argv is rebuilt from the parsed values, so nothing else slips through."""
    if not argv or argv[0] not in APPROVABLE:
        die(f"commands that can be requested: {', '.join(APPROVABLE)}")
    p, sub = build_parser()
    ns = sub.choices[argv[0]].parse_args(argv[1:])
    cmd = argv[0]
    if cmd == "redeploy" and (ns.all or not ns.name):
        die("request redeploy <project> <target>; redeploy --all runs only on the host")
    if cmd == "init":
        if not NAME_RE.match(ns.name) or ns.name == "prune":
            die("project names use lowercase letters, digits and dashes (and can't be 'prune')")
        if os.path.isdir(proj_etc(ns.name)):
            die(f"project '{ns.name}' already exists")
        if ns.empty:
            out = ["init", ns.name, "--empty"]
        elif ns.source and GITHUB_URL_RE.match(ns.source):
            out = ["init", ns.name, "--from", ns.source]
        else:
            die("init can be requested with --from https://github.com/<owner>/<repo>, or --empty "
                "for a new project from scratch")
        if ns.branch:
            if not BRANCH_RE.match(ns.branch):
                die("that doesn't look like a branch name")
            out += ["--branch", ns.branch]
        return out, " ".join(out), ns.name
    if cmd == "rename":
        require_project(ns.name)
        if not NAME_RE.match(ns.new) or os.path.isdir(proj_etc(ns.new)):
            die(f"'{ns.new}' is not a free project name")
        return ["rename", ns.name, ns.new], f"rename {ns.name} {ns.new}", ns.name
    require_project(ns.name)
    if cmd == "drop":
        require_session(ns.name, ns.session)
        return ["drop", ns.name, ns.session], f"drop {ns.name} {ns.session}", ns.name
    if cmd == "merge":
        session = resolve_session_ref(ns.name, ns.session)
        require_session(ns.name, session)
        out = (["merge", ns.name, session] + (["--skip-review"] if ns.skip_review else [])
               + (["--skip-tests"] if getattr(ns, "skip_tests", False) else []))
        return out, " ".join(out), ns.name
    if cmd == "revert":   # writes the base branch, so Hermes needs your code (the gate refuses it)
        if not SHA_RE.match(ns.commit):
            die("give a commit hash (7-40 hex characters)")
        gd = gitdir(ns.name)
        c = git(gd, "rev-parse", "--verify", "-q", f"{ns.commit}^{{commit}}", check=False)
        if c.returncode != 0:
            die(f"unknown commit {ns.commit}")
        full = c.stdout.strip()   # the approval names exactly this commit
        subject = clean_text(git(gd, "log", "-1", "--format=%s", full).stdout.strip())[:80]
        return ["revert", ns.name, full], f"revert {ns.name} {full[:12]} ({subject})", ns.name
    if cmd == "restore":
        require_project(ns.name)
        if ns.backup not in backup_sets(ns.name):
            die(f"no backup {ns.backup} of {ns.name}: skyard backups {ns.name}")
        out = ["restore", ns.name, ns.backup]
        return out, f"restore {ns.name} prod from the backup of {stamp_time(ns.backup)}", ns.name
    if cmd in ("undeploy", "redeploy"):
        if not ns.target:
            die(f"request {cmd} <project> <target>")
        inst = parse_target(ns.target)
        if not instance_state(ns.name, inst):
            die(f"{ns.name} {inst} is not deployed")
        out = [cmd, ns.name, inst] + (["--purge"] if cmd == "undeploy" and ns.purge else [])
        return out + ["--yes"], " ".join(out), ns.name
    if cmd == "config":
        if not ns.action or ns.key not in CONFIG_KEYS:
            die(f"request config <project> set|unset <key> [value]; keys: {', '.join(sorted(CONFIG_KEYS))}")
        if ns.action == "set":
            if ns.value is None:
                die("give a value")
            config_value(ns.key, ns.value)
            out = ["config", ns.name, "set", ns.key, ns.value]
        else:
            out = ["config", ns.name, "unset", ns.key]
        return out, " ".join(out), ns.name
    if cmd == "env":
        args = list(ns.args)
        if len(args) == 2 and args[0] == "inherit" and args[1] in ("on", "off"):
            out = ["env", ns.name, "inherit", args[1]]
            return out, " ".join(out), ns.name
        if len(args) == 3 and args[0] == "copy" and set(args[1:]) == {"staging", "prod"}:
            out = ["env", ns.name, "copy", args[1], args[2]]
            return out + ["--yes"], " ".join(out), ns.name
        die("env can be requested as: env <project> inherit on|off, or env <project> copy <from> <to>")
    die(f"cannot request {cmd}")


def cmd_request(a):
    require_root()
    cfg = load_config()
    argv, display, project = validate_command(list(a.command))
    req = {"id": secrets.token_hex(3), "kind": "command", "project": project, "argv": argv,
           "display": display, "status": "queued", "requested_by": actor(), "created": now(),
           "title": f"Run: skyard {display}",
           "body": f"{actor()} wants to run:\n  skyard {display}"}
    submit_request(cfg, req, a)


def run_command(req):
    """Carry out an approved command in this process. Returns (exit code, output)."""
    out = io.StringIO()
    old_actor = os.environ.get("SKYARD_ACTOR")
    os.environ["SKYARD_ACTOR"] = f"{req['requested_by']} (request {req['id']})"
    os.environ["SKYARD_APPROVED"] = req["id"]   # approved with a code: --skip-review/-tests need no other
    code = 0
    try:
        p, _ = build_parser()
        ns = p.parse_args(req["argv"])
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                ns.fn(ns)
            except SystemExit as e:
                code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
            except Exception as e:      # report it instead of taking the listener down
                code = 1
                print(f"skyard: {type(e).__name__}: {e}")
    finally:
        os.environ.pop("SKYARD_APPROVED", None)
        if old_actor is None:
            os.environ.pop("SKYARD_ACTOR", None)
        else:
            os.environ["SKYARD_ACTOR"] = old_actor
    return code, out.getvalue()


def approve_request(aid, code, via):
    """Check the code for the active request and carry it out. Returns the updated request;
    for a prod request, request["deploy_rec"] is the started deploy job."""
    cfg = load_config()
    active, _ = queue_advance(cfg)
    if aid is None:
        if not active:
            raise ApprovalError("no request is waiting for approval")
        aid = active["id"]
    req = read_request(aid)
    if actor() == "mcp" and req.get("requested_by") != "mcp":
        raise ApprovalError("approve or reject this one in ntfy or on the host")
    if req["status"] == "queued":
        raise ApprovalError(f"request {aid} is still waiting in the queue; codes go to the active request"
                            + (f", {active['id']} ({active['title']})" if active else ""))
    if req["status"] != "pending":
        raise ApprovalError(f"request {aid} is {req['status']}")
    if actor() == "mcp" and otp_failure_count() >= 3:
        raise ApprovalError("too many wrong codes were tried by the agent; approve this one in ntfy or on the "
                            "host (if approvals are locked: skyard otp-unlock on the host)")
    otp_verify(cfg, code, f"{req['title']} ({aid})")
    fd = queue_lock()
    try:
        req = read_request(aid)
        if req["status"] != "pending":
            raise ApprovalError(f"request {aid} is {req['status']}")
        req.update({"status": "approved", "approved_by": actor() + (f" via {via}" if via else ""),
                    "approved": now()})
        write_json(approval_path(aid), req)
    finally:
        os.close(fd)
    audit("request_approved", request=aid, kind=req["kind"], project=req.get("project"), via=via or "cli")
    if req["kind"] in ("deploy", "rollback"):
        audit("prod_approved", project=req["project"], request=aid)
        rec = start_deploy(req["project"], "prod", release=None if req["rebuild"] else req["release"],
                           pin_commit=req["commit"] if req["rebuild"] else None, approval=aid, kind=req["kind"])
        req["deploy"] = rec["run"]
        write_json(approval_path(aid), req)
        req["deploy_rec"] = rec
    else:
        rc, output = run_command(req)
        req.update({"exit_code": rc, "result": output.strip()[-4000:], "status": "done" if rc == 0 else "failed",
                    "finished": now()})
        write_json(approval_path(aid), req)
        audit("request_done", request=aid, exit_code=rc, command=req["display"])
        last = (output.strip().splitlines() or [""])[-1][:300]
        ntfy_push(cfg, f"{'Done' if rc == 0 else 'Failed'}: skyard {req['display']}", last or "(no output)",
                  priority="default", tags="white_check_mark" if rc == 0 else "x")
        request_finished(cfg, req)
    queue_advance(cfg)
    return req


def reject_request(aid, via):
    cfg = load_config()
    active, _ = queue_advance(cfg)
    if aid is None:
        if not active:
            raise ApprovalError("no request is waiting for approval")
        aid = active["id"]
    fd = queue_lock()
    try:
        req = read_request(aid)
        if actor() == "mcp" and req.get("requested_by") != "mcp":
            raise ApprovalError("approve or reject this one in ntfy or on the host")
        if req["status"] not in ("queued", "pending"):
            raise ApprovalError(f"request {aid} is {req['status']}")
        if req["status"] == "pending":
            otp_close_step()
        req.update({"status": "rejected", "rejected_by": actor() + (f" via {via}" if via else ""),
                    "finished": now()})
        write_json(approval_path(aid), req)
    finally:
        os.close(fd)
    audit("request_rejected", request=aid, kind=req.get("kind"), project=req.get("project"), via=via or "cli")
    ntfy_push(cfg, f"Rejected: {req['title']}", f"Request {aid} was rejected.", priority="low", tags="no_entry")
    request_finished(cfg, req)
    queue_advance(cfg)
    return req


def cmd_approve(a):
    require_root()
    try:
        req = approve_request(a.request, a.code, None)
    except ApprovalError as e:
        die(str(e))
    if "deploy_rec" in req:
        if a.json and not a.wait:
            rec = req["deploy_rec"]
            print(json.dumps({"request": req["id"], "status": req["status"], "title": req.get("title"),
                              "display": req.get("display"), "run": rec["run"],
                              "project": rec["project"], "instance": rec["instance"]}, ensure_ascii=False))
            sys.exit(0)
        report_job(req["deploy_rec"], a)
        return
    if a.json:
        print(json.dumps({"request": req["id"], "status": req["status"], "exit_code": req["exit_code"],
                          "output": req["result"], "title": req.get("title"),
                          "display": req.get("display")}, ensure_ascii=False))
    else:
        print(f"Approved: skyard {req['display']}")
        if req["result"]:
            print(req["result"])
    sys.exit(req["exit_code"])


def cmd_reject(a):
    require_root()
    try:
        req = reject_request(a.request, None)
    except ApprovalError as e:
        die(str(e))
    print(f"Rejected {req['id']}: {req['title']}")


def cmd_requests(a):
    require_root()
    cfg = load_config()
    queue_advance(cfg)
    rid = getattr(a, "request", None)
    if rid:
        try:
            r = read_request(rid)
        except ApprovalError as e:
            die(str(e))
        row = {k: r.get(k) for k in ("id", "title", "status", "display", "deploy",
                                      "exit_code", "result", "expires")}
        if a.json:
            print(json.dumps(row, indent=2, ensure_ascii=False))
            return
        print(f"{r['id']}  {r['status']:10} {r['title']}")
        for k in ("display", "deploy", "exit_code", "expires"):
            if r.get(k) is not None:
                print(f"  {k}: {r[k]}")
        if r.get("result"):
            print(f"  result:\n{r['result']}")
        return
    reqs = [r for r in all_requests() if r["status"] in ("pending", "queued")]
    if a.json:
        print(json.dumps(reqs, indent=2, ensure_ascii=False))
        return
    if not reqs:
        print("No requests waiting.")
        return
    for r in reqs:
        state = f"active until {r['expires'][11:16]} UTC" if r["status"] == "pending" else "waiting"
        print(f"{r['id']}  {state:22} {r['title']}  (by {r.get('requested_by')})")


# --- Approvals: replies in the ntfy topic ---------------------------------------------

def handle_reply(text, cfg):
    """Act on a message you sent to the approvals topic. Returns (title, body) to push back,
    or None for messages that are not meant for skyard."""
    t = " ".join(text.strip().lower().split())
    m = REPLY_CODE_RE.match(t)
    if m:
        try:
            req = approve_request(m.group(1), m.group(2).replace(" ", ""), "ntfy")
        except ApprovalError as e:
            return "Not approved", str(e)
        if "deploy_rec" in req:
            return f"Approved: {req['title']}", f"Deploy {req['deploy']} started; its result follows."
        return None     # approve_request already pushed the result of the command
    m = REPLY_NO_RE.match(t)
    if m:
        try:
            reject_request(m.group(1), "ntfy")
        except ApprovalError as e:
            return "Not rejected", str(e)
        return None
    return None


def listen_cursor_path():
    return f"{APPROVALS_DIR}/listen-cursor.json"


def cmd_approvals_listen(a):
    """Read replies from the ntfy topic and approve or reject the active request. Runs as
    skyard-approvals.service; reconnects by itself when ntfy restarts."""
    require_root()
    log = lambda msg: print(f"approvals-listen: {msg}", file=sys.stderr, flush=True)
    delay = 2
    while True:
        cfg = load_config()
        token = read_env(cfg["approval_ntfy_env"]).get("NTFY_TOKEN")
        if not token:
            log(f"no NTFY_TOKEN in {cfg['approval_ntfy_env']}; checking again in 5 minutes")
            time.sleep(300)
            continue
        since = (read_json(listen_cursor_path()) or {}).get("since") or str(int(time.time()))
        url = f"{cfg['approval_ntfy_url'].rstrip('/')}/{cfg['approval_ntfy_topic']}/json?since={since}"
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                log(f"connected to {cfg['approval_ntfy_url']} ({cfg['approval_ntfy_topic']})")
                delay = 2
                for raw in resp:
                    try:
                        ev = json.loads(raw)
                    except ValueError:
                        continue
                    if ev.get("event") == "message":
                        write_json(listen_cursor_path(), {"since": ev.get("id")})
                        if "skyard" in (ev.get("tags") or []):
                            continue        # one of skyard's own pushes
                        answer = handle_reply(ev.get("message") or "", cfg)
                        if answer:
                            ntfy_push(cfg, answer[0], answer[1], priority="default", tags="warning")
                    else:                   # open, keepalive: a chance to expire and move on
                        queue_advance(cfg)
        except urllib.error.HTTPError as e:
            log(f"ntfy answered HTTP {e.code}" + (": the skyard user needs read access to the topic"
                                                  if e.code in (401, 403) else ""))
        except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
            log(f"connection lost: {e}")
        time.sleep(delay)
        delay = min(delay * 2, 60)


def backup_volumes(cfg, name, inst, services, say, stamp=None):
    """Before a prod switch: archive each data volume, keep the newest few."""
    vols = [(svc, f"skyard-{name}-{inst}-{svc}-data", s) for svc, s in services.items() if s.get("data")]
    vols = [(svc, v, s) for svc, v, s in vols if docker("volume", "inspect", v, check=False).returncode == 0]
    if not vols:
        return
    bdir = f"{BACKUPS_ROOT}/{name}"
    os.makedirs(bdir, mode=0o700, exist_ok=True)
    os.chown(bdir, APPS_UID, APPS_UID)
    stamp = stamp or backup_stamp()
    for svc, vol, spec in vols:
        fname = f"{stamp}-{inst}-{svc}.tar.gz"
        say(f"backing up the {svc} data volume to {bdir}/{fname}")
        docker("run", "--rm", "--network", "none", "--cap-drop=ALL", "--security-opt", "no-new-privileges",
               "--user", f"{APPS_UID}:{APPS_UID}", "-v", f"{vol}:/d:ro", "-v", f"{bdir}:/b",
               "--entrypoint", "tar", cfg["runtimes"][spec["runtime"]]["run"],
               "czf", f"/b/{fname}", "-C", "/d", ".", timeout=1800)
        old = sorted(f for f in os.listdir(bdir) if f.endswith(f"-{inst}-{svc}.tar.gz"))
        for f in old[:-int(cfg["backup_keep"])]:
            os.unlink(f"{bdir}/{f}")
