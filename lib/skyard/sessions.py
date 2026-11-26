# skyard: sessions - Sessions: creating, choosing, branches and workspaces.
# Part of the skyard CLI: bin/skyard loads lib/skyard/*.py in order into one namespace,
# so every part sees everything defined in the parts before it (and, at run time, after it).

# --- Sessions ----------------------------------------------------------------

def create_session(name, cfg, title, auto_title=False):
    """auto_title: the title is a placeholder; skyard replaces it later with the first message
    to pi, or the first commit (maybe_auto_title)."""
    session = secrets.token_hex(4)
    gd, ws, sd = gitdir(name), ws_dir(name, session), sess_dir(name, session)
    base_branch = cfg["branch"]
    base = git(gd, "rev-parse", f"refs/heads/{base_branch}").stdout.strip()

    os.makedirs(sd, mode=0o700)
    subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-c", f"safe.directory={gd}",
                    "clone", "-q", "--no-local", "--branch", base_branch, gd, ws], check=True)

    def wsgit(*a):
        subprocess.run(["git", "-C", ws, "-c", "core.hooksPath=/dev/null", *a], check=True)

    wsgit("remote", "remove", "origin")
    wsgit("checkout", "-q", "-b", f"skyard/{session}")
    wsgit("update-ref", f"refs/remotes/upstream/{base_branch}", base)
    wsgit("config", "user.name", f"pi agent {session}")
    wsgit("config", "user.email", f"agent-{session}@skyard.local")
    lchown_tree(ws, AGENT_UID, AGENT_GID)   # fresh tree, nothing agent-made yet

    pi = f"{sd}/pi"
    os.makedirs(pi)
    os.chown(pi, AGENT_UID, AGENT_GID)

    meta = {"session": session, "project": name, "branch": f"skyard/{session}",
            "base": base, "base_branch": base_branch, "title": title,
            "created": now(), "last_used": now(), "runs": 0, "last_run": None, "title_auto": auto_title}
    write_json(f"{sd}/meta.json", meta)
    audit("session_create", project=name, session=session, base=base)
    return session, meta


def latest_session(name):
    root = f"{STATE}/{name}/sessions"
    metas = [read_json(f"{root}/{s}/meta.json") for s in os.listdir(root)] if os.path.isdir(root) else []
    metas = [m for m in metas if m]
    return max(metas, key=lambda m: m["last_used"]) if metas else None


def prepare_pi_dir(name, session, meta, box=None):
    """Reset pi's config dir to a clean state, keeping only its conversation history.
    box: the session container (interactive runs), for the dev server rules."""
    pi = f"{sess_dir(name, session)}/pi"
    for entry in os.scandir(pi):
        if entry.name != "sessions":
            remove_path(entry.path)
    pcfg = load_config(name)
    model_ip = ensure_proxies(pcfg, need_egress=pcfg["egress"] == "allowlist")["llm"].get(agent_network(pcfg))
    write_pi_models(pi, f"http://{LLM_PROXY}:{LLM_PROXY_PORT}/api/v1" if model_ip else None)
    src = f"{proj_etc(name)}/AGENTS.md"
    if os.path.exists(src):
        with open(src, encoding="utf-8") as f:
            text = f.read().replace("{branch}", meta["branch"]).replace("{base}", meta["base_branch"])
        cfg = load_config(name)
        text += DEPLOY_RULES.replace("{runtimes}", ", ".join(sorted(cfg["runtimes"]))).replace(
            "{prefixes}", ", ".join(cfg["public_build_prefixes"]))
        if box:
            cmd = cfg["dev_command"]
            state = (DEV_STATE_RUNNING if box.get("dev_running") else DEV_STATE_KNOWN if cmd else DEV_STATE_NONE)
            text += DEV_RULES.replace("{port}", str(cfg["dev_port"])).replace(
                "{state}", state.replace("{command}", cmd))
            if box.get("share_host"):
                text += DEV_SHARE_RULE.replace("{host}", box["share_host"])
        fd = os.open(f"{pi}/AGENTS.md", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)


def refresh_upstream(name, session, meta, cfg):
    """Give the workspace the latest base branch as upstream/<branch>, via a bundle."""
    base_branch = meta["base_branch"]
    os.makedirs(TMP_DIR, mode=0o700, exist_ok=True)
    tmp = tempfile.mkdtemp(dir=TMP_DIR)
    try:
        bundle = f"{tmp}/base.bundle"
        git(gitdir(name), "bundle", "create", "-q", bundle, f"refs/heads/{base_branch}")
        os.chmod(tmp, 0o755)
        os.chmod(bundle, 0o644)
        script = (f"git fetch -q --no-tags /incoming/base.bundle "
                  f"'+refs/heads/{base_branch}:refs/remotes/upstream/{base_branch}'")
        r = sandbox_sh(cfg, ws_dir(name, session), script, mounts=[f"{tmp}:/incoming:ro"])
        if r.returncode != 0:
            print(f"skyard: warning: could not refresh upstream/{base_branch}: {r.stderr.strip()}",
                  file=sys.stderr)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def export_branch(name, session, meta, cfg, warnings=None):
    """Copy the session branch into the bare repo. Returns commits ahead of base, or None.
    Problems that leave work behind in the workspace are added to `warnings` (and printed)."""
    warnings = [] if warnings is None else warnings
    branch, base = meta["branch"], meta["base"]
    upstream = f"refs/remotes/upstream/{meta['base_branch']}"
    os.makedirs(TMP_DIR, mode=0o700, exist_ok=True)
    tmp = tempfile.mkdtemp(dir=TMP_DIR)
    os.chown(tmp, AGENT_UID, AGENT_GID)
    try:
        script = f"""
set -e
b='{branch}'
cur=$(git symbolic-ref --quiet --short HEAD || true)
[ -d .git/rebase-merge ] || [ -d .git/rebase-apply ] && echo "WARN a rebase is still in progress"
if [ "$cur" = "$b" ]; then
  if [ -n "$(git status --porcelain)" ]; then
    git add -A && git commit -q -m 'skyard: auto-commit uncommitted changes'
  fi
else
  echo "WARN the workspace is not on $b (it is on ${{cur:-a detached HEAD}}); work outside $b is not exported"
  [ -n "$(git status --porcelain)" ] && echo "WARN the workspace has uncommitted changes outside $b"
fi
git rev-parse --verify -q "refs/heads/$b" >/dev/null || {{ echo NOBRANCH; exit 0; }}
ex=''
git rev-parse --verify -q '{upstream}' >/dev/null && ex='^{upstream}'
n=$(git rev-list --count "$b" '^{base}' $ex)
[ "$n" = 0 ] && {{ echo EMPTY; exit 0; }}
git bundle create -q /out/branch.bundle "$b" '^{base}' $ex
echo "OK $n"
"""
        r = sandbox_sh(cfg, ws_dir(name, session), script, mounts=[f"{tmp}:/out"])
        for line in r.stdout.splitlines():
            if line.startswith("WARN "):
                warnings.append(line[5:])
                print(f"skyard: warning: {line[5:]}", file=sys.stderr)
        last = (r.stdout.strip().splitlines() or [""])[-1]
        if r.returncode != 0:
            print(f"skyard: warning: export failed: {r.stderr.strip()}", file=sys.stderr)
            return None
        if last in ("EMPTY", "NOBRANCH"):
            return 0
        bundle = f"{tmp}/branch.bundle"
        if not last.startswith("OK ") or os.path.islink(bundle) or not os.path.isfile(bundle):
            print("skyard: warning: export produced no usable bundle", file=sys.stderr)
            return None
        gd = gitdir(name)
        if git(gd, "bundle", "verify", "-q", bundle, check=False).returncode != 0:
            print("skyard: warning: bundle failed verification, not imported", file=sys.stderr)
            return None
        git(gd, "fetch", "-q", "--no-tags", bundle,
            f"+refs/heads/{branch}:refs/heads/{branch}")
        count = git(gd, "rev-list", "--count",
                    f"refs/heads/{meta['base_branch']}..refs/heads/{branch}").stdout.strip()
        audit("branch_export", project=name, session=session, ahead=int(count))
        return int(count)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
