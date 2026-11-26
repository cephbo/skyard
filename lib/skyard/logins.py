# skyard: logins - Per-project logins (basic auth for staging, previews and prod).
# Part of the skyard CLI: bin/skyard loads lib/skyard/*.py in order into one namespace,
# so every part sees everything defined in the parts before it (and, at run time, after it).

# --- Per-project logins -----------------------------------------------------------------

def auth_file(name, env):
    return f"{proj_etc(name)}/auth/{env}"


def read_auth(name, env):
    users = []
    try:
        with open(auth_file(name, env), encoding="utf-8") as f:
            for line in f:
                parts = line.split()
                if len(parts) == 2 and parts[1].startswith("$2"):
                    users.append((parts[0], parts[1]))
    except OSError:
        pass
    return users


def auth_for(cfg, name, inst):
    """Logins for an instance: the project's own, else the shared staging login (not for prod)."""
    env = "prod" if inst == "prod" else "staging"
    users = read_auth(name, env)
    if users or env == "prod":
        return users
    shared = read_staging_auth(cfg)
    return [shared] if shared else []


def caddy_hash(cfg, pw):
    try:
        r = subprocess.run(["docker", "compose", "--project-directory", cfg["router_dir"], "exec", "-T",
                            cfg["router_service"], "caddy", "hash-password"],
                           input=pw + "\n", capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:
        die("hashing the password timed out")
    h = r.stdout.strip().splitlines()[-1] if r.stdout.strip() else ""
    if r.returncode != 0 or not h.startswith("$2"):
        die(f"could not hash the password with the router's caddy: {git_error(r.stderr)}")
    return h


def ask_password(prompt, minimum):
    if not sys.stdin.isatty():
        die("run this in a terminal")
    pw = getpass.getpass(prompt)
    if len(pw) < minimum:
        die(f"use at least {minimum} characters")
    if getpass.getpass("Repeat: ") != pw:
        die("the passwords differ")
    return pw


def cmd_auth(a):
    require_root()
    require_project(a.name)
    if a.env not in ("prod", "staging"):
        die("the environment is prod or staging (staging logins also cover previews)")
    users = read_auth(a.name, a.env)
    if a.action == "list":
        if users:
            print("\n".join(u for u, _ in users))
        elif a.env == "prod":
            print("(no users: prod is public)")
        else:
            print("(no project users: the shared staging login applies)")
        return
    if not a.user or not re.match(r"^[A-Za-z0-9._-]+$", a.user):
        die("give a user name (letters, digits, dots, dashes, underscores)")
    cfg = load_config(a.name)
    if a.action == "add":
        pw = ask_password(f"Password for {a.user} ({a.name} {a.env}): ", 8)
        users = [(u, h) for u, h in users if u != a.user] + [(a.user, caddy_hash(cfg, pw))]
    else:
        if a.user not in [u for u, _ in users]:
            die(f"{a.user} is not a user of {a.name} {a.env}")
        users = [(u, h) for u, h in users if u != a.user]
    path = auth_file(a.name, a.env)
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    if users:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.writelines(f"{u} {h}\n" for u, h in users)
    elif os.path.exists(path):
        os.unlink(path)
    audit(f"auth_{a.action}", project=a.name, env=a.env, user=a.user)
    print(f"{'Added' if a.action == 'add' else 'Removed'} {a.user} for {a.name} {a.env}.")
    insts = ["prod"] if a.env == "prod" else [s["instance"] for s in all_instances(a.name)
                                              if s["instance"] != "prod"]
    router_sync(cfg, name=a.name, instances=insts)
