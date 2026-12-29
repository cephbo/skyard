# skyard: cmd_projects - Commands: projects (setup, init, projects).
# Part of the skyard CLI: bin/skyard loads lib/skyard/*.py in order into one namespace,
# so every part sees everything defined in the parts before it (and, at run time, after it).

# --- Commands: projects ------------------------------------------------------

def ensure_group():
    try:
        g = grp.getgrnam(GIT_GROUP)
    except KeyError:
        subprocess.run(["groupadd", "--system", GIT_GROUP], check=True)
        g = grp.getgrnam(GIT_GROUP)
    user = os.environ.get("SUDO_USER")
    if user and user != "root":
        pw = pwd.getpwnam(user)
        if user not in g.gr_mem and pw.pw_gid != g.gr_gid:
            subprocess.run(["usermod", "-aG", GIT_GROUP, user], check=True)
            print(f"Added {user} to group '{GIT_GROUP}' (log out and in again to use it).")
    return g.gr_gid


def fix_repo_perms(path, gid):
    """root:skyard, setgid dirs, group read/write, nothing for others."""
    for root, dirs, files in os.walk(path):
        os.lchown(root, 0, gid)
        os.chmod(root, 0o2770)
        for f in files:
            p = os.path.join(root, f)
            os.lchown(p, 0, gid)
            if not os.path.islink(p):
                os.chmod(p, (os.lstat(p).st_mode | 0o660) & 0o770)


def create_empty_repo(gd, branch, cfg):
    """A new bare repo whose branch has one empty commit, so sessions have a base to start from."""
    if not BRANCH_RE.match(branch):
        die(f"invalid branch name {branch!r}")
    r = subprocess.run(["git", "init", "-q", "--bare", "-b", branch, gd], capture_output=True, text=True)
    if r.returncode != 0:
        die(f"git init failed: {r.stderr.strip()}")
    env = git_identity_env(cfg)
    tree = subprocess.run(["git", "--git-dir", gd, "mktree"], input="", capture_output=True, text=True,
                          env=env, check=True).stdout.strip()
    commit = subprocess.run(["git", "--git-dir", gd, "commit-tree", tree, "-m", "Start of the project"],
                            capture_output=True, text=True, env=env, check=True).stdout.strip()
    git(gd, "update-ref", f"refs/heads/{branch}", commit)


def clone_bare(src, dest):
    """Clone as the invoking user (their keys and credentials), then move into place."""
    user = os.environ.get("SUDO_USER")
    if os.path.exists(src):
        src = os.path.abspath(src)
    tmp = tempfile.mkdtemp(prefix="skyard-init-")
    target = f"{tmp}/repo.git"
    cmd = ["git", "-c", "transfer.fsckObjects=true", "clone", "--bare", "--no-local", src, target]
    if user and user != "root":
        pw = pwd.getpwnam(user)
        os.chown(tmp, pw.pw_uid, pw.pw_gid)
        cmd = ["runuser", "-u", user, "--", "env", f"HOME={pw.pw_dir}"] + cmd
    try:
        if subprocess.run(cmd, cwd=tmp).returncode != 0:
            die(f"cloning {src} failed")
        shutil.move(target, dest)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return src


def migrate_configs():
    """skyard.toml and every project.toml from the flat layout (0.29 and earlier) into
    sections. Safe to run again: files in the new layout are left alone."""
    notes = migrate_config_file(GLOBAL_CONFIG, True)
    for name in sorted(os.listdir(PROJECTS_ETC)) if os.path.isdir(PROJECTS_ETC) else []:
        notes += migrate_config_file(f"{proj_etc(name)}/project.toml", False)
    if notes:
        audit("config_migrate", files=len([n for n in notes if not n.startswith(" ")]))
    return notes


def cmd_setup(a):
    """Create the directory layout, the git group and the global config (idempotent)."""
    require_root()
    for d, mode in [(ETC, 0o700), (PROJECTS_ETC, 0o700), (f"{ETC}/secrets", 0o700), (STATE, 0o700),
                    (RUNS_DIR, 0o700), (TMP_DIR, 0o700), (os.path.dirname(AUDIT_LOG), 0o700),
                    (WS_ROOT, 0o755), (RELEASES, 0o755), (CACHE_ROOT, 0o700), (BACKUPS_ROOT, 0o700)]:
        if not os.path.isdir(d):
            os.makedirs(d, mode=mode)
            os.chmod(d, mode)
    gid = ensure_group()
    os.makedirs(GIT_ROOT, exist_ok=True)
    os.chown(GIT_ROOT, 0, gid)
    os.chmod(GIT_ROOT, 0o750)
    if not os.path.exists(GLOBAL_CONFIG):
        with open(GLOBAL_CONFIG, "w") as f:
            f.write(global_template())
        os.chmod(GLOBAL_CONFIG, 0o600)
        print(f"Created {GLOBAL_CONFIG}")
    for line in migrate_configs():
        print(line, file=sys.stderr)
    if not os.path.exists(AUDIT_LOG):
        audit("setup", version=VERSION)
    cfg = load_config()
    if os.path.isfile(cfg["env_file"]) and shutil.which("docker"):
        try:
            ensure_proxies(cfg, need_egress=any_egress_allowlist())
        except (DeployError, SystemExit, subprocess.CalledProcessError) as e:
            print(f"skyard: warning: proxies not started: {e}", file=sys.stderr)
    print("Layout ready. Next: skyard doctor")


def cmd_init(a):
    require_root()
    name = a.name
    check_name(name)
    if name == "prune":
        die("'prune' is a reserved word (skyard sessions prune); choose another project name")
    gd = gitdir(name)
    if os.path.exists(proj_etc(name)):
        die(f"project '{name}' already exists")

    for d, mode in [(ETC, 0o700), (PROJECTS_ETC, 0o700), (STATE, 0o700), (RUNS_DIR, 0o700)]:
        os.makedirs(d, mode=mode, exist_ok=True)
    if not os.path.exists(GLOBAL_CONFIG):
        with open(GLOBAL_CONFIG, "w") as f:
            f.write(global_template())
        os.chmod(GLOBAL_CONFIG, 0o600)
        print(f"Created {GLOBAL_CONFIG}")

    gid = ensure_group()
    os.makedirs(GIT_ROOT, exist_ok=True)
    os.chown(GIT_ROOT, 0, gid)
    os.chmod(GIT_ROOT, 0o750)

    upstream = ""
    if getattr(a, "empty", False):
        if os.path.exists(gd):
            die(f"{gd} already exists; drop --empty to adopt it")
        create_empty_repo(gd, a.branch or "main", load_config())
    elif a.source:
        if os.path.exists(gd):
            die(f"{gd} already exists; drop --from to adopt it")
        upstream = clone_bare(a.source, gd)
    elif not os.path.isdir(gd):
        die(f"{gd} does not exist; pass --from <path or URL>, or --empty to start from scratch")

    if git(gd, "rev-parse", "--is-bare-repository", check=False).stdout.strip() != "true":
        die(f"{gd} is not a bare git repository")

    branch = a.branch
    if not branch:
        head = git(gd, "symbolic-ref", "--short", "HEAD", check=False).stdout.strip()
        branch = head or "main"
    if not BRANCH_RE.match(branch):
        die(f"invalid branch name {branch!r}")
    if git(gd, "rev-parse", "--verify", "-q", f"refs/heads/{branch}", check=False).returncode != 0:
        die(f"branch '{branch}' not found in {gd} (use --branch)")
    git(gd, "symbolic-ref", "HEAD", f"refs/heads/{branch}")

    for key, value in [("core.hooksPath", "/dev/null"), ("core.sharedRepository", "group"),
                       ("receive.fsckObjects", "true"), ("transfer.fsckObjects", "true"),
                       ("fetch.fsckObjects", "true"), ("receive.denyNonFastForwards", "true"),
                       ("receive.denyDeletes", "true")]:
        git(gd, "config", key, value)
    if os.path.isdir(f"{gd}/hooks"):
        shutil.rmtree(f"{gd}/hooks")
    fix_repo_perms(gd, gid)

    pe = proj_etc(name)
    os.makedirs(pe, mode=0o700)
    with open(f"{pe}/project.toml", "w") as f:
        m = GITHUB_RE.match(upstream or "")
        github = (f"[github]\nrepo = {toml_str(m[1])}" if m
                  else '# [github]\n# repo = "owner/name"')
        f.write(PROJECT_TEMPLATE.format(name=name, branch=toml_str(branch),
                                        upstream=toml_str(upstream), github=github))
    with open(f"{pe}/AGENTS.md", "w") as f:
        f.write(AGENTS_MD_TEMPLATE)

    os.makedirs(f"{WS_ROOT}/{name}", exist_ok=True)
    os.chown(f"{WS_ROOT}/{name}", AGENT_UID, AGENT_GID)
    os.makedirs(f"{STATE}/{name}/sessions", mode=0o700, exist_ok=True)

    audit("project_init", project=name, branch=branch, upstream=upstream or None)
    print(f"Project '{name}' is ready (branch {branch}).")
    print(f"  repo:   {gd}")
    print(f"  config: {pe}/project.toml and {pe}/AGENTS.md")
    print(f"Start a session:     sudo skyard run {name}")
    print("Optional, in a checkout of your own:")
    print(f"  git remote add skyard {gd}")


def cmd_projects(a):
    require_root()
    rows = []
    if os.path.isdir(PROJECTS_ETC):
        for name in sorted(os.listdir(PROJECTS_ETC)):
            cfg = load_config(name)
            rows.append({"name": name, "branch": cfg["branch"], "model": cfg["model"]})
    if getattr(a, "json", False):
        print(json.dumps(rows, indent=2, ensure_ascii=False))
        return
    for r in rows:
        print(f"{r['name']:20} branch={r['branch']:10} model={r['model']}")
