# skyard: cmd_branches - Commands: branches (diff, merge, rebase, revert, log, drop ...).
# Part of the skyard CLI: bin/skyard loads lib/skyard/*.py in order into one namespace,
# so every part sees everything defined in the parts before it (and, at run time, after it).

# --- Commands: branches ------------------------------------------------------

BRANCH_PREFIXES = ("skyard/", "agent/")   # agent/: sessions made before 0.20


def agent_branches(gd):
    out = git(gd, "for-each-ref", "--format=%(refname:short)",
              *[f"refs/heads/{p}" for p in BRANCH_PREFIXES]).stdout
    return [b for b in out.split() if b]


def branch_ref(gd, session):
    """refs/heads/skyard/<id> (or agent/<id> for older sessions), or None if it doesn't exist."""
    for prefix in BRANCH_PREFIXES:
        ref = f"refs/heads/{prefix}{session}"
        if git(gd, "rev-parse", "--verify", "-q", ref, check=False).returncode == 0:
            return ref
    return None


def merge_tree(gd, ours, theirs, base=None):
    """Return the merged tree, or None if the merge has conflicts."""
    args = ["merge-tree", "--write-tree"] + ([f"--merge-base={base}"] if base else []) + [ours, theirs]
    r = git(gd, *args, check=False)
    if r.returncode == 0:
        return r.stdout.split()[0]
    if r.returncode == 1:
        return None
    die(f"git merge-tree failed: {r.stderr.strip()}")


def cmd_branches(a):
    require_root()
    require_project(a.name)
    cfg = load_config(a.name)
    sync_base(a.name, cfg)
    gd, base = gitdir(a.name), f"refs/heads/{cfg['branch']}"
    rows = []
    for b in agent_branches(gd):
        session = b.split("/", 1)[1]
        meta = read_json(f"{sess_dir(a.name, session)}/meta.json") or {}
        ahead = git(gd, "rev-list", "--count", f"{base}..refs/heads/{b}").stdout.strip()
        behind = git(gd, "rev-list", "--count", f"refs/heads/{b}..{base}").stdout.strip()
        stat = git(gd, "diff", "--shortstat", f"{base}...refs/heads/{b}").stdout.strip()
        clean = merge_tree(gd, base, f"refs/heads/{b}") is not None
        rows.append({"session": session, "branch": b, "ahead": int(ahead), "behind": int(behind),
                     "merges_cleanly": clean, "changes": stat, "title": meta.get("title", ""),
                     "pr": (meta.get("pr") or {}).get("url")})
    if a.json:
        print(json.dumps(rows, indent=2, ensure_ascii=False))
        return
    if not rows:
        print("No agent branches.")
        return
    print_table([{**r, "merge": "clean" if r["merges_cleanly"] else "CONFLICT"} for r in rows],
                ["session", "ahead", "behind", "merge", "changes", "title"]
                + (["pr"] if any(r["pr"] for r in rows) else []))


def branch_tip(gd, session):
    if not ID_RE.match(session):
        die("session IDs are 8 hex characters")
    ref = branch_ref(gd, session)
    if not ref:
        die(f"session {session} has no branch with commits (see: skyard branches)")
    return git(gd, "rev-parse", ref).stdout.strip()


def cmd_diff(a):
    require_root()
    require_project(a.name)
    cfg = load_config(a.name)
    sync_base(a.name, cfg)
    gd = gitdir(a.name)
    branch_tip(gd, a.session)
    ref = branch_ref(gd, a.session)
    rng = f"refs/heads/{cfg['branch']}...{ref}"
    print(git(gd, "log", "--format=%h %s", f"refs/heads/{cfg['branch']}..{ref}").stdout)
    print(git(gd, "diff", "--stat", rng).stdout)
    if not a.stat:
        print(git(gd, "diff", rng).stdout)


def cmd_merge(a):
    require_root()
    require_project(a.name)
    cfg = load_config(a.name)
    # The gates judge one tip (and the tests one main tip); exactly those are merged. A commit
    # that lands meanwhile (a run finishing) stops the merge instead of slipping in unchecked.
    base, tip = merge_range(a.name, a.session)
    head = None
    if tip:
        head, _ = test_range(a.name, a.session)
        test_gate(a.name, head, tip, a.session, getattr(a, "skip_tests", False))
        review_gate(a.name, base, tip, f"session {a.session}", getattr(a, "skip_review", False), session=a.session)
    gd, base_ref = gitdir(a.name), f"refs/heads/{cfg['branch']}"
    if tip and branch_tip(gd, a.session) != tip:
        die(f"session {a.session} got new commits while its checks ran: try again (they're checked first)")
    a.gated_tip = tip
    if gh_repo(cfg):
        return gh_merge(a, cfg)
    tip = branch_tip(gd, a.session)
    ref = branch_ref(gd, a.session)
    branch = ref[len("refs/heads/"):]
    now_head = git(gd, "rev-parse", base_ref).stdout.strip()
    if head and now_head != head:
        die(f"{cfg['branch']} moved while the checks ran: try again (the tests run on the new merge)")
    head = now_head
    if git(gd, "merge-base", "--is-ancestor", tip, head, check=False).returncode == 0:
        die(f"{branch} has nothing new; it is already in {cfg['branch']}")
    tree = merge_tree(gd, head, tip)
    if tree is None:
        die(f"{branch} conflicts with {cfg['branch']}; resolve with: skyard rebase {a.name} {a.session}")
    meta = read_json(f"{sess_dir(a.name, a.session)}/meta.json") or {}
    title = meta.get("title") or a.session
    msg = f"Merge {branch}: {title}\n\nMerged by the skyard CLI on behalf of {actor()}."
    new = git(gd, "commit-tree", tree, "-p", head, "-p", tip, "-m", msg,
              env=git_identity_env(cfg)).stdout.strip()
    git(gd, "update-ref", base_ref, new, head)    # fails if main moved after all
    git(gd, "update-ref", "-d", ref, tip)        # and the branch: only the tip that was checked
    mark_merged(a.name, a.session, tip)
    audit("merge", project=a.name, session=a.session, branch_tip=tip, old=head, new=new)
    print(f"Merged {branch} into {cfg['branch']} ({new[:10]}). Undo with: "
          f"skyard revert {a.name} {new[:10]}")
    after_merge(a.name, a.session)


def mark_merged(name, session, tip):
    """tip: the branch tip that was merged; commits after it make the session unmerged again."""
    meta = read_json(f"{sess_dir(name, session)}/meta.json")
    if meta:
        meta["merged"] = now()
        meta["merged_tip"] = tip
        write_json(f"{sess_dir(name, session)}/meta.json", meta)


def gh_merge(a, cfg):
    repo, token = gh_repo(cfg), gh_token(cfg)
    gd = gitdir(a.name)
    tip = getattr(a, "gated_tip", None) or branch_tip(gd, a.session)   # GitHub merges only this sha
    branch = branch_ref(gd, a.session)[len("refs/heads/"):]
    pr = gh_open_pr(token, repo, branch)
    if pr is None:
        meta = require_session(a.name, a.session)
        owner = repo.split("/")[0]
        st, closed = gh_api(token, "GET", f"/repos/{repo}/pulls?state=closed&head={owner}:{branch}")
        if st == 200 and any(c.get("merged_at") and c["head"]["sha"] == tip for c in closed):
            die(f"{branch} was already merged on GitHub")
        sync_base(a.name, cfg, strict=True)
        if git(gd, "merge-base", "--is-ancestor", tip, f"refs/heads/{cfg['branch']}", check=False).returncode == 0:
            die(f"{branch} is already merged into {cfg['branch']}")
        rec = {"run": meta.get("last_run") or "-", "status": "manual", "prompt": meta["title"], "message": ""}
        pr, err = gh_publish(a.name, a.session, meta, rec, cfg)
        if pr is None:
            die(err)
        pr = {"number": pr["number"], "html_url": pr["url"]}
    meta = read_json(f"{sess_dir(a.name, a.session)}/meta.json") or {}
    method = (cfg.get("github") or {}).get("merge_method", "merge")
    st, data = gh_api(token, "PUT", f"/repos/{repo}/pulls/{pr['number']}/merge", {
        "merge_method": method, "sha": tip,
        "commit_title": f"Merge {branch}: {meta.get('title') or a.session} (#{pr['number']})"[:250]})
    if st == 405:
        die(f"GitHub refuses the merge: {(data or {}).get('message', data)}. "
            f"If it conflicts: skyard rebase {a.name} {a.session}")
    if st == 409:
        die("the branch on GitHub differs from the local one; run: skyard sync, then try again")
    if st != 200:
        die(f"merge failed: HTTP {st} {data}")
    gh_delete_branch(token, repo, branch)
    git(gd, "update-ref", "-d", f"refs/heads/{branch}", tip)
    mark_merged(a.name, a.session, tip)
    sync_base(a.name, cfg)
    audit("merge", project=a.name, session=a.session, branch_tip=tip, pr=pr["number"], new=data.get("sha"))
    print(f"Merged {pr['html_url']} ({(data.get('sha') or '')[:10]}). Undo with: "
          f"skyard revert {a.name} {(data.get('sha') or '')[:10]}")
    after_merge(a.name, a.session)


def gh_revert(a, cfg, commit, head, tree, msg, subject):
    repo, token = gh_repo(cfg), gh_token(cfg)
    gd = gitdir(a.name)
    new = git(gd, "commit-tree", tree, "-p", head, "-m", msg, env=git_identity_env(cfg)).stdout.strip()
    branch = f"revert/{commit[:10]}"
    git(gd, "update-ref", f"refs/heads/{branch}", new)
    r = git(gd, "push", "-q", "--force", gh_url(repo), f"refs/heads/{branch}:refs/heads/{branch}",
            check=False, env=gh_git_env(token))
    git(gd, "update-ref", "-d", f"refs/heads/{branch}")
    if r.returncode != 0:
        die(f"push to GitHub failed: {r.stderr.strip()}")
    st, pr = gh_api(token, "POST", f"/repos/{repo}/pulls", {
        "title": f'Revert "{subject}"'[:120], "head": branch, "base": cfg["branch"],
        "body": f"Reverts {commit}.\n\nRequested via the skyard CLI by {actor()}."})
    if st != 201:
        die(f"could not open the revert pull request: HTTP {st} {pr}")
    st, data = gh_api(token, "PUT", f"/repos/{repo}/pulls/{pr['number']}/merge",
                      {"merge_method": "merge", "sha": new})
    if st != 200:
        audit("revert_pr", project=a.name, commit=commit, pr=pr["number"])
        die(f"opened {pr['html_url']}, but could not merge it (HTTP {st}); merge it on GitHub")
    gh_delete_branch(token, repo, branch)
    sync_base(a.name, cfg)
    audit("revert", project=a.name, commit=commit, pr=pr["number"], new=data.get("sha"))
    print(f"Reverted {commit[:10]} via {pr['html_url']}.")


def after_merge(name, session):
    try:
        if drop_preview(name, session):
            print(f"Removed the preview of session {session}.")
        rec = maybe_deploy(name, "staging")
        if rec:
            print(f"Deploying the new {load_config(name)['branch']} to staging: skyard status {rec['run']}")
    except (DeployError, OSError) as e:
        print(f"skyard: warning: {e}", file=sys.stderr)


def check_branch_manifest(name, branch, cfg):
    """None if the branch has a valid deploy.toml, else what is wrong with it."""
    r = git(gitdir(name), "rev-parse", "--verify", "-q", f"refs/heads/{branch}", check=False)
    if r.returncode != 0:
        return f"branch {branch} not found"
    text = repo_file(name, r.stdout.strip(), "deploy.toml")
    if text is None:
        return "the agent did not create one"
    try:
        parse_manifest(text, cfg)
    except DeployError as e:
        lines = [l.strip(" -") for l in str(e).splitlines()]
        return "; ".join(l for l in lines if l and l != "deploy.toml has problems:")
    return None


def adopt_dev_command(name, output):
    """Take the DEV_COMMAND line from deploy-setup's final message into project.toml, unless the
    owner set a different one there. Returns what was set, or None."""
    lines = re.findall(r"^\s*DEV_COMMAND:\s*(.+?)\s*$", output, re.MULTILINE)
    cmd = lines[-1].strip("`").strip() if lines else ""
    if not cmd or len(cmd) > 2000 or "PORT" not in cmd:
        return None
    try:
        with open(f"{proj_etc(name)}/project.toml", "rb") as f:
            current = (tomllib.load(f).get("sessions") or {}).get("dev_command")
    except (OSError, tomllib.TOMLDecodeError):
        return None
    state = f"{STATE}/{name}/dev-command.json"
    previous = (read_json(state) or {}).get("value")
    if current and current != previous:
        audit("dev_command_kept", project=name, suggested=cmd)
        return None   # the owner's own value wins
    set_project_key(name, "sessions.dev_command", cmd)
    write_json(state, {"value": cmd, "set": now()})
    audit("dev_command_set", project=name, command=cmd)
    return cmd


def cmd_deploy_setup(a):
    """Start an agent run that writes deploy.toml (and .env.example) for the project."""
    require_root()
    require_project(a.name)
    cfg = load_config(a.name)
    sync_base(a.name, cfg)
    r = git(gitdir(a.name), "rev-parse", "--verify", "-q", f"refs/heads/{cfg['branch']}", check=False)
    exists = r.returncode == 0 and repo_file(a.name, r.stdout.strip(), "deploy.toml") is not None
    if exists and not a.refresh:
        die(f"{cfg['branch']} already has a deploy.toml. To have the agent check it against the "
            f"current code: skyard deploy-setup {a.name} --refresh")
    if not exists and a.refresh:
        die(f"{cfg['branch']} has no deploy.toml yet; leave out --refresh")
    prompt = (DEPLOY_REFRESH_PROMPT if a.refresh else DEPLOY_SETUP_PROMPT) + DEV_COMMAND_PROMPT
    rec = start_run(a.name, None, prompt, a.model, purpose="deploy-setup")
    if a.json:
        print(json.dumps({"run": rec["run"], "project": a.name, "session": rec["session"]}))
        return
    preview = cfg.get("auto_preview") and cfg.get("app_domain")
    print(f"Started run {rec['run']} in session {rec['session']}: the agent "
          f"{'checks' if a.refresh else 'writes'} deploy.toml.")
    print(f"Follow it with: skyard wait {rec['run']}")
    if preview:
        print("When it commits, the preview deploys by itself; that is the real test. Then: "
              f"skyard merge {a.name} {rec['session']}")
    else:
        print(f"Then deploy a preview to test it: skyard deploy {a.name} {rec['session']}")


def cmd_rebase(a):
    require_root()
    require_project(a.name)
    meta = require_session(a.name, a.session)
    prompt = REBASE_PROMPT.format(base=meta["base_branch"])
    rec = start_run(a.name, a.session, prompt, a.model, a.allow_stale)
    if a.json:
        print(json.dumps({"run": rec["run"], "project": a.name, "session": a.session}))
    else:
        print(f"Started rebase run {rec['run']} on session {a.session}.")
        print(f"Check it with: skyard status {rec['run']}")


def cmd_revert(a):
    require_root()
    require_project(a.name)
    cfg = load_config(a.name)
    if not SHA_RE.match(a.commit):
        die("give a commit hash (7-40 hex characters)")
    sync_base(a.name, cfg, strict=True)
    gd, base_ref = gitdir(a.name), f"refs/heads/{cfg['branch']}"
    c = git(gd, "rev-parse", "--verify", "-q", f"{a.commit}^{{commit}}", check=False)
    if c.returncode != 0:
        die(f"unknown commit {a.commit}")
    commit = c.stdout.strip()
    head = git(gd, "rev-parse", base_ref).stdout.strip()
    if git(gd, "merge-base", "--is-ancestor", commit, head, check=False).returncode != 0:
        die(f"{a.commit} is not part of {cfg['branch']}")
    parents = git(gd, "rev-list", "--parents", "-n", "1", commit).stdout.split()[1:]
    if not parents:
        die("cannot revert the root commit")
    tree = merge_tree(gd, head, parents[0], base=commit)
    if tree is None:
        die(f"reverting {a.commit} conflicts with later changes; revert by hand or via an agent session")
    subject = git(gd, "log", "-1", "--format=%s", commit).stdout.strip()
    msg = f'Revert "{subject}"\n\nThis reverts commit {commit}.\nReverted by the skyard CLI on behalf of {actor()}.'
    if gh_repo(cfg):
        return gh_revert(a, cfg, commit, head, tree, msg, subject)
    new = git(gd, "commit-tree", tree, "-p", head, "-m", msg, env=git_identity_env(cfg)).stdout.strip()
    git(gd, "update-ref", base_ref, new, head)
    audit("revert", project=a.name, commit=commit, old=head, new=new)
    print(f"Reverted {commit[:10]} on {cfg['branch']} ({new[:10]}).")


def cmd_drop(a):
    require_root()
    require_project(a.name)
    meta = require_session(a.name, a.session)
    fd = lock_session(a.name, a.session)
    if fd is None:
        die(f"session {a.session} is busy: a run, a terminal attached to it, or its session container "
            f"still runs (stop it with: skyard close {a.name} -s {a.session})")
    subprocess.run(["docker", "rm", "-f", session_container(a.name, a.session)], capture_output=True)
    gd = gitdir(a.name)
    record_history(a.name, meta, "dropped")
    try:
        drop_preview(a.name, a.session)
    except DeployError as e:
        print(f"skyard: warning: could not remove the preview: {e}", file=sys.stderr)
    ref = branch_ref(gd, a.session)
    r = git(gd, "rev-parse", "--verify", "-q", ref or "refs/heads/-", check=False)
    if ref:
        git(gd, "update-ref", "-d", ref)
    if os.path.lexists(ws_dir(a.name, a.session)):
        remove_path(ws_dir(a.name, a.session))
    shutil.rmtree(sess_dir(a.name, a.session))
    for old in session_runs(a.name, a.session, deploys=True):   # like prune: no records of a gone session
        delete_run_files(old["run"])
    os.close(fd)
    audit("drop", project=a.name, session=a.session, branch_tip=r.stdout.strip() or None)
    print(f"Dropped session {a.session} and its branch.")
