# skyard: github - GitHub mode: pull requests, merging on GitHub, the base branch mirror.
# Part of the skyard CLI: bin/skyard loads lib/skyard/*.py in order into one namespace,
# so every part sees everything defined in the parts before it (and, at run time, after it).

# --- GitHub ------------------------------------------------------------------

GITHUB_RE = re.compile(r"^(?:git@github\.com:|ssh://git@github\.com/|https://github\.com/)"
                       r"([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?/?$")
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


def git_error(stderr, limit=300):
    """Compact one-line version of a git error message."""
    lines = [l.strip() for l in (stderr or "").splitlines() if l.strip()]
    return (" / ".join(lines) or "unknown error")[:limit]


def gh_repo(cfg):
    repo = (cfg.get("github") or {}).get("repo")
    if repo and not REPO_RE.match(repo):
        die(f"invalid github.repo {repo!r} (expected owner/name)")
    return repo


def gh_token(cfg):
    try:
        with open(cfg["github_env"], encoding="utf-8") as f:
            for line in f:
                if line.startswith("GITHUB_TOKEN="):
                    return line.split("=", 1)[1].strip()
    except OSError:
        pass
    die(f"GITHUB_TOKEN missing in {cfg['github_env']}")


def gh_url(repo):
    return f"https://github.com/{repo}.git"


def gh_git_env(token):
    """Auth via environment, so the token never shows up in a process list."""
    basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    env = dict(os.environ)
    env.update({"GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_COUNT": "1",
                "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader",
                "GIT_CONFIG_VALUE_0": f"AUTHORIZATION: basic {basic}"})
    return env


def gh_api(token, method, path, body=None) -> tuple[int, Any]:
    """Returns (status, parsed JSON or text)."""
    req = urllib.request.Request(
        f"https://api.github.com{path}", method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                 "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "skyard-cli",
                 "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
            status = r.status
    except urllib.error.HTTPError as e:
        raw, status = e.read(), e.code
    except (urllib.error.URLError, OSError) as e:
        return 0, str(e)
    try:
        return status, json.loads(raw) if raw else None
    except ValueError:
        return status, raw.decode(errors="replace")


def preflight(name, cfg, allow_stale=False):
    """Checks before a run starts, so problems fail the command right away."""
    problems = []
    if not os.path.isfile(cfg["env_file"]):
        problems.append(f"secrets file {cfg['env_file']} is missing")
    if subprocess.run(["docker", "image", "inspect", cfg["image"]],
                      capture_output=True).returncode != 0:
        problems.append(f"docker is not reachable or image {cfg['image']} is missing")
    repo = gh_repo(cfg)
    if repo:
        if not os.path.isfile(cfg["github_env"]):
            problems.append(f"GitHub token file {cfg['github_env']} is missing")
        else:
            br = cfg["branch"]
            r = git(gitdir(name), "fetch", "-q", "--no-tags", gh_url(repo),
                    f"+refs/heads/{br}:refs/heads/{br}", check=False, env=gh_git_env(gh_token(cfg)))
            if r.returncode != 0:
                msg = f"cannot fetch {br} from github.com/{repo}: {git_error(r.stderr)}"
                if allow_stale:
                    print(f"skyard: warning: {msg} (continuing with the last known {br})", file=sys.stderr)
                else:
                    problems.append(msg + " (check the token's repository access; "
                                    "--allow-stale runs from the last known state)")
    if problems:
        die("cannot start the run:\n  - " + "\n  - ".join(problems))


def sync_base(name, cfg, strict=False):
    """GitHub mode: update the base branch in the bare repo from GitHub."""
    repo = gh_repo(cfg)
    if not repo:
        return
    br = cfg["branch"]
    r = git(gitdir(name), "fetch", "-q", "--no-tags", gh_url(repo),
            f"+refs/heads/{br}:refs/heads/{br}", check=False, env=gh_git_env(gh_token(cfg)))
    if r.returncode != 0:
        msg = f"could not fetch {br} from GitHub ({repo}): {r.stderr.strip()}"
        if strict:
            die(msg)
        print(f"skyard: warning: {msg}", file=sys.stderr)


def gh_open_pr(token, repo, branch):
    owner = repo.split("/")[0]
    st, data = gh_api(token, "GET", f"/repos/{repo}/pulls?state=open&head={owner}:{branch}")
    if st == 200 and data:
        return data[0]
    return None


def gh_publish(name, session, meta, rec, cfg) -> tuple[Any, Any]:
    """Push the session branch to GitHub and open or update its pull request."""
    repo = gh_repo(cfg)
    if not repo:
        return None, "this project has no GitHub repo"
    token = gh_token(cfg)
    branch = meta["branch"]
    r = git(gitdir(name), "push", "-q", "--force", gh_url(repo),
            f"refs/heads/{branch}:refs/heads/{branch}", check=False, env=gh_git_env(token))
    if r.returncode != 0:
        return None, f"push to GitHub failed: {git_error(r.stderr)}"
    summary = (rec.get("message") or "").strip() or "-"
    task = (rec.get("prompt") or "").strip() or "(interactive session)"
    pr = gh_open_pr(token, repo, branch)
    if pr is None:
        body = (f"**Task**\n\n{task}\n\n**Agent summary** (run `{rec['run']}`, status {rec['status']})\n\n"
                f"{summary}\n\n---\nSession `{session}` of project `{name}`, opened by the skyard CLI. "
                f"Merge here or with `skyard merge {name} {session}`.")
        st, data = gh_api(token, "POST", f"/repos/{repo}/pulls", {
            "title": f"{branch}: {meta['title']}"[:120], "head": branch,
            "base": cfg["branch"], "body": body[:60000]})
        if st != 201:
            msg = data.get("message") if isinstance(data, dict) else data
            return None, f"could not open a pull request: HTTP {st} {msg}"
        pr = data
    else:
        gh_api(token, "POST", f"/repos/{repo}/issues/{pr['number']}/comments", {
            "body": (f"**Run `{rec['run']}`** (status {rec['status']})\n\n"
                     f"Task: {task}\n\n{summary}")[:60000]})
    info = {"number": pr["number"], "url": pr["html_url"]}
    meta["pr"] = info
    write_json(f"{sess_dir(name, session)}/meta.json", meta)
    audit("github_publish", project=name, session=session, pr=info["number"])
    return info, None


def gh_check_merged_prs(name, cfg):
    """GitHub mode: sessions whose pull request was merged on GitHub (by any method: a squash
    or rebase merge leaves the session's own commits out of main, so git alone can't tell) are
    marked merged, at the PR's head commit: commits after it stay unmerged work. Returns them."""
    repo = gh_repo(cfg)
    root = f"{STATE}/{name}/sessions"
    if not repo or not os.path.isdir(root):
        return []
    token, gd, marked = gh_token(cfg), gitdir(name), []
    for s in sorted(os.listdir(root)):
        meta = read_json(f"{root}/{s}/meta.json")
        number = ((meta or {}).get("pr") or {}).get("number")
        ref = branch_ref(gd, s) if number else None
        if not ref:
            continue
        tip = git(gd, "rev-parse", ref).stdout.strip()
        if meta.get("merged") and meta.get("merged_tip") == tip:
            continue   # known
        st, data = gh_api(token, "GET", f"/repos/{repo}/pulls/{int(str(number))}")
        if st != 200 or not isinstance(data, dict) or not data.get("merged_at"):
            continue
        head = (data.get("head") or {}).get("sha") or tip
        if meta.get("merged") and meta.get("merged_tip") == head:
            continue   # merged before; the commits since are new work
        mark_merged(name, s, head)
        audit("github_merged", project=name, session=s, pr=number, head=head)
        marked.append(s)
    return marked


def gh_delete_branch(token, repo, branch):
    gh_api(token, "DELETE", f"/repos/{repo}/git/refs/heads/{branch}")
