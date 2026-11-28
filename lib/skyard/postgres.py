# skyard: postgres - A Postgres database for apps that declare [postgres] in deploy.toml.
# Part of the skyard CLI: bin/skyard loads lib/skyard/*.py in order into one namespace,
# so every part sees everything defined in the parts before it (and, at run time, after it).

# --- Postgres ------------------------------------------------------------------------------
# Per project at most two Postgres servers, started with the first deploy that needs one:
#   prod: prod's database, nothing else;
#   test: staging's database and one per preview (each its own database and login).
# A server runs in its own container (gVisor) on its own internal network, without internet;
# the app's containers join that network too and reach it as `postgres`, with DATABASE_URL
# in their environment. On that bridge nothing talks to anything (icc=false), except to the
# server's port 5432 (a rule in the firewall's SKYARD-PG chain): staging and the previews share
# the test server, but can't reach each other's containers through it. A preview's database starts as a copy of staging's, so it has data to
# show; staging's comes from the app's seed command (made-up data). Prod data never leaves prod:
# no copies, only pg_dump backups before each prod deploy (backup_keep of them).
# skyard talks to a server through `docker exec ... psql` as its superuser (a socket inside
# the container); the superuser's password never goes to an app.

PG_KEYS = {"seed", "seed_service"}
PG_PORT = 5432


def parse_postgres_section(p, services):
    """(spec, errors) of deploy.toml's [postgres]; services: the parsed [services]."""
    if p is True or p == {}:
        p = {}
    if not isinstance(p, dict):
        return None, ["[postgres]: must be a table (it may be empty)"]
    errors = []
    unknown = set(p) - PG_KEYS
    if unknown:
        errors.append(f"[postgres]: unknown keys: {', '.join(sorted(unknown))} (seed, seed_service)")
    seed = p.get("seed")
    if seed is not None and (not isinstance(seed, str) or not seed.strip()):
        errors.append("[postgres]: seed must be a command, e.g. \"python seed.py\"")
    runnable = [s for s, spec in services.items() if spec.get("type") in ("http", "worker")]
    svc = p.get("seed_service") or (runnable[0] if runnable else None)
    if seed and svc not in runnable:
        errors.append(f"[postgres]: seed_service must be an http or worker service ({', '.join(runnable) or 'none'})")
    return {"seed": seed, "seed_service": svc}, errors


def postgres_spec(text, cfg):
    """[postgres] of a deploy.toml text, or None."""
    data = tomllib.loads(text)
    if "postgres" not in data:
        return None
    return parse_postgres_section(data["postgres"], parse_manifest(text, cfg))[0]


def pg_which(inst):
    return "prod" if inst == "prod" else "test"


def pg_container(name, which):
    return f"skyard-pg-{name}-{which}"


def pg_db(inst):
    """The database (and its login) of an instance."""
    if inst == "prod":
        return "app"
    if inst == "staging":
        return "staging"
    return "preview_" + re.sub(r"[^a-z0-9]", "_", inst.split("-", 1)[1])


def pg_state_dir(name):
    return f"{STATE}/{name}/postgres"


def pg_server_state(name, which):
    return read_json(f"{pg_state_dir(name)}/server-{which}.json")


def pg_secret():
    return secrets.token_urlsafe(24).replace("-", "a").replace("_", "b")


def pg_servers(name):
    r = docker("ps", "-a", "--filter", "label=skyard.postgres", "--filter", f"label=skyard.project={name}",
               "--format", "{{.Names}}", check=False)
    return [c for c in r.stdout.split() if c]


def psql(name, which, sql, db="postgres", check=True):
    """Run SQL as the server's superuser (inside its container)."""
    r = docker("exec", "-i", pg_container(name, which), "psql", "-v", "ON_ERROR_STOP=1", "-qAt",
               "-U", "postgres", "-d", db, "-c", sql, check=False, timeout=300)
    if check and r.returncode != 0:
        raise DeployError(f"postgres ({which}): {git_error(r.stderr) or r.stdout.strip()}")
    return r


PG_CHAIN = "SKYARD-PG"


def pg_bridge(net):
    """The Linux bridge of a server's network: a fixed name, for the firewall (15 chars max)."""
    return "br-pg" + hashlib.sha256(net.encode()).hexdigest()[:8]


def pg_allow(net, ip):
    """Let the server's bridge carry connections to ip:5432 and their replies (and nothing
    else: icc=false). Both directions, since the network is internal: Docker lets no replies
    through on its own there."""
    br = pg_bridge(net)
    rules = [["-i", br, "-o", br, "-d", f"{ip}/32", "-p", "tcp", "--dport", str(PG_PORT), "-j", "ACCEPT"],
             ["-i", br, "-o", br, "-s", f"{ip}/32", "-p", "tcp", "--sport", str(PG_PORT),
              "-m", "conntrack", "--ctstate", "ESTABLISHED", "-j", "ACCEPT"]]
    if subprocess.run(["iptables", "-n", "-L", PG_CHAIN], capture_output=True).returncode != 0:
        raise DeployError(f"firewall chain {PG_CHAIN} is missing, so apps can't reach Postgres: install the "
                          "current /opt/skyard/sbin/firewall (sudo ./update.sh), then deploy again")
    for rule in rules:
        if subprocess.run(["iptables", "-C", PG_CHAIN, *rule], capture_output=True).returncode != 0:
            subprocess.run(["iptables", "-A", PG_CHAIN, *rule], check=True)


def pg_disallow(net):
    """Remove the server's rules (its network goes)."""
    r = subprocess.run(["iptables", "-S", PG_CHAIN], capture_output=True, text=True)
    for line in r.stdout.splitlines():
        if line.startswith("-A ") and f"-i {pg_bridge(net)} " in line:
            subprocess.run(["iptables", "-D", *line.split()[1:]], capture_output=True)


def pg_network_isolated(net):
    r = docker("network", "inspect", "-f", '{{index .Options "com.docker.network.bridge.enable_icc"}}', net,
               check=False)
    return r.returncode == 0 and r.stdout.strip() == "false"


def create_network(cfg, net, labels, internal=False, options=None):
    """A bridge network with a free /24 from deploy_subnet_pool. Returns its subnet."""
    if docker("network", "inspect", net, check=False).returncode == 0:
        fmt = "{{range .IPAM.Config}}{{.Subnet}}{{end}}"
        return ipaddress.ip_network(docker("network", "inspect", "-f", fmt, net).stdout.strip(), strict=False)
    ids = docker("network", "ls", "-q").stdout.split()
    used = []
    if ids:
        fmt = "{{range .IPAM.Config}}{{.Subnet}} {{end}}"
        for sub in docker("network", "inspect", "--format", fmt, *ids).stdout.split():
            try:
                used.append(ipaddress.ip_network(sub, strict=False))
            except ValueError:
                pass
    pool = ipaddress.ip_network(cfg["deploy_subnet_pool"])
    for sub in pool.subnets(new_prefix=24):
        if not any(sub.overlaps(u) for u in used if u.version == 4):
            break
    else:
        raise DeployError(f"no free /24 left in {pool}")
    args = ["network", "create", "--driver", "bridge", "--subnet", str(sub)]
    for k, v in labels.items():
        args += ["--label", f"{k}={v}"]
    for k, v in (options or {}).items():
        args += ["-o", f"{k}={v}"]
    docker(*args, *(["--internal"] if internal else []), net)
    return sub


def ensure_pg_server(cfg, name, which, say):
    """Start the project's prod or test server if it isn't running. Returns (network, IP)."""
    cname = net = pg_container(name, which)
    if docker("network", "inspect", net, check=False).returncode == 0 and not pg_network_isolated(net):
        # From 0.38-0.40, where its containers could reach each other: built again. Its apps
        # lose the database until they're deployed again (update.sh's migration does that).
        say(f"rebuilding the {which} Postgres network (isolated now)")
        docker("rm", "-f", cname, check=False)
        r = docker("network", "inspect", "-f", "{{range $k, $v := .Containers}}{{$v.Name}} {{end}}", net, check=False)
        for c in r.stdout.split():
            docker("network", "disconnect", "-f", net, c, check=False)
        docker("network", "rm", net, check=False)
    sub = create_network(cfg, net, {"skyard.deploy": "1", "skyard.project": name, "skyard.postgres": which},
                         internal=True, options={"com.docker.network.bridge.name": pg_bridge(net),
                                                 "com.docker.network.bridge.enable_icc": "false"})
    ip = str(sub.network_address + 2)
    pg_allow(net, ip)
    state = docker("inspect", "-f", "{{.State.Status}}", cname, check=False).stdout.strip()
    if state == "running":
        return net, ip
    if state:
        docker("start", cname)
    else:
        st = pg_server_state(name, which) or {"password": pg_secret(), "created": now()}
        os.makedirs(pg_state_dir(name), mode=0o700, exist_ok=True)
        write_json(f"{pg_state_dir(name)}/server-{which}.json", st)
        vol = f"skyard-pg-{name}-{which}"
        if docker("volume", "inspect", vol, check=False).returncode != 0:
            docker("volume", "create", "--label", "skyard.deploy=1", "--label", f"skyard.project={name}",
                   "--label", f"skyard.instance=pg-{which}", vol)
        say(f"starting the {which} Postgres server ({cfg['postgres_image']})")
        # the superuser's password through a file: a command line is readable by every user
        pw_file = write_runtime_env(None, f"pg-{which}", {"POSTGRES_PASSWORD": st["password"]})
        try:
            docker("run", "-d", "--name", cname, "--restart", "unless-stopped", "--runtime", cfg["runtime"],
                   "--network", f"name={net},ip={ip}", "--memory", str(cfg["app_memory"]),
                   "--cpus", str(cfg["app_cpus"]), "--pids-limit", str(max(int(cfg["app_pids_limit"]), 256)),
                   "--cap-drop=ALL", *[x for c in ("CHOWN", "DAC_OVERRIDE", "FOWNER", "SETGID", "SETUID")
                                       for x in ("--cap-add", c)],   # what its entrypoint needs
                   "--security-opt", "no-new-privileges", "--shm-size", "128m",
                   "--log-opt", "max-size=10m", "--log-opt", "max-file=3",
                   "--env-file", pw_file, "-v", f"{vol}:/var/lib/postgresql/data",
                   "--label", "skyard.deploy=1", "--label", f"skyard.project={name}",
                   "--label", f"skyard.postgres={which}", cfg["postgres_image"], timeout=600)
        finally:
            os.unlink(pw_file)
    # Over TCP, not the socket: on its first start the image runs a temporary server on the socket
    # only (to create the database), shuts it down, then starts the real one.
    deadline = time.monotonic() + 120
    while docker("exec", cname, "pg_isready", "-q", "-h", "127.0.0.1", "-U", "postgres", check=False).returncode != 0:
        if time.monotonic() > deadline:
            logs = docker("logs", "--tail", "20", cname, check=False)
            raise DeployError(f"the {which} Postgres server didn't get ready:\n{(logs.stdout + logs.stderr)[-2000:]}")
        time.sleep(1)
    return net, ip


def pg_has_db(name, which, db):
    r = psql(name, which, f"SELECT 1 FROM pg_database WHERE datname = '{db}'")
    return r.stdout.strip() == "1"


def ensure_database(cfg, name, inst, say):
    """The instance's database and login, created (a preview's as a copy of staging's) if
    missing. Returns {"network", "ip", "url", "new"}."""
    which, db = pg_which(inst), pg_db(inst)
    net, ip = ensure_pg_server(cfg, name, which, say)
    path = f"{pg_state_dir(name)}/{inst}.json"
    creds = read_json(path)
    new = not pg_has_db(name, which, db)
    if new or not creds:
        creds = {"db": db, "user": db, "password": pg_secret()}
        exists = psql(name, which, f"SELECT 1 FROM pg_roles WHERE rolname = '{db}'").stdout.strip() == "1"
        psql(name, which, f"{'ALTER' if exists else 'CREATE'} ROLE {db} LOGIN PASSWORD '{creds['password']}'")
        write_json(path, creds)
    if new:
        psql(name, which, f"CREATE DATABASE {db} OWNER {db}")
        psql(name, which, f"REVOKE ALL ON DATABASE {db} FROM PUBLIC")   # previews can't open staging's
        if inst.startswith("preview-") and pg_has_db(name, "test", "staging"):
            say("copying staging's database into the preview's")
            r = docker("exec", pg_container(name, which), "sh", "-c",
                       f"pg_dump -U postgres --no-owner --no-acl staging | psql -q -v ON_ERROR_STOP=1 -U {db} -d {db}",
                       check=False, timeout=1800)
            if r.returncode != 0:
                say(f"warning: copying staging's data failed, the preview starts empty: {git_error(r.stderr)}")
    url = f"postgresql://{creds['user']}:{creds['password']}@postgres:{PG_PORT}/{creds['db']}"
    return {"network": net, "ip": ip, "url": url, "new": new}


def drop_database(name, inst):
    """When an instance goes: its database and login (the server stays for the others)."""
    which, db = pg_which(inst), pg_db(inst)
    if pg_container(name, which) not in pg_servers(name):
        return
    if docker("inspect", "-f", "{{.State.Status}}", pg_container(name, which), check=False).stdout.strip() != "running":
        return
    psql(name, which, f"DROP DATABASE IF EXISTS {db} WITH (FORCE)", check=False)
    psql(name, which, f"DROP ROLE IF EXISTS {db}", check=False)
    path = f"{pg_state_dir(name)}/{inst}.json"
    if os.path.exists(path):
        os.unlink(path)


def remove_pg_servers(name):
    """skyard rm: the servers, their networks (volumes go with the project's volumes)."""
    for c in pg_servers(name):
        docker("rm", "-f", c, check=False)
        docker("network", "rm", c, check=False)
        pg_disallow(c)


def backup_postgres(cfg, name, say, stamp=None):
    """Before a prod deploy: pg_dump of prod's database, keep the newest backup_keep."""
    if pg_container(name, "prod") not in pg_servers(name) or not pg_has_db(name, "prod", "app"):
        return
    bdir = f"{BACKUPS_ROOT}/{name}"
    os.makedirs(bdir, mode=0o700, exist_ok=True)
    stamp = stamp or backup_stamp()
    fname = f"{stamp}-prod-postgres.sql.gz"
    say(f"backing up the prod database to {bdir}/{fname}")
    fd = os.open(f"{bdir}/{fname}", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        r = subprocess.run(["docker", "exec", pg_container(name, "prod"), "sh", "-c",
                            "pg_dump -U postgres app | gzip"], stdout=f, stderr=subprocess.PIPE, timeout=3600)
    if r.returncode != 0:
        os.unlink(f"{bdir}/{fname}")
        raise DeployError(f"the prod database backup failed: {git_error(r.stderr.decode(errors='replace'))}")
    old = sorted(f for f in os.listdir(bdir) if f.endswith("-prod-postgres.sql.gz"))
    for f in old[:-int(cfg["backup_keep"])]:
        os.unlink(f"{bdir}/{f}")


def run_seed(cfg, name, inst, release, rdir, services, spec, db, env_file, say):
    """Staging's seed command, once, in a one-off container of the seed service."""
    svc = spec["seed_service"]
    s = services[svc]
    rt = cfg["runtimes"][s["runtime"]]
    say(f"seeding the {inst} database: {spec['seed']}")
    args = ["run", "--rm", "--name", f"skyard-seed-{name}-{inst}-{secrets.token_hex(2)}",
            "--runtime", cfg["runtime"], "--network", db["network"], "--add-host", f"postgres:{db['ip']}",
            "--user", f"{APPS_UID}:{APPS_UID}", "--read-only", "--tmpfs", "/tmp:rw,size=256m",
            "--cap-drop=ALL", "--security-opt", "no-new-privileges",
            "--pids-limit", str(cfg["app_pids_limit"]), "--memory", str(cfg["app_memory"]),
            "-v", f"{rdir}:/app:ro", "-w", "/app" if s["dir"] == "." else f"/app/{s['dir']}",
            "-e", "HOME=/tmp", "-e", "PYTHONDONTWRITEBYTECODE=1", "-e", f"SKYARD_RELEASE={release}",
            "--label", "skyard.deploy=1", "--label", f"skyard.project={name}"]
    if os.path.isfile(env_file):   # has DATABASE_URL (write_runtime_env's extra)
        args += ["--env-file", env_file]
    setup_env, command = with_setup(rt, spec["seed"], "run")
    args += setup_env + ["--entrypoint", "sh", rt["run"], "-c", command]
    r = docker(*args, check=False, timeout=1800)
    if r.returncode != 0:
        return f"the seed command failed (exit {r.returncode}): {(r.stdout + r.stderr)[-1500:]}"
    return None


def cmd_db(a):
    """skyard db <project> [seed|psql <instance>]: the project's databases."""
    require_root()
    require_project(a.name)
    cfg = load_config(a.name)
    if a.action == "psql":
        inst = a.instance or "staging"
        creds = read_json(f"{pg_state_dir(a.name)}/{inst}.json")
        if not creds:
            die(f"{inst} has no database (deploy it first, with [postgres] in deploy.toml)")
        if inst == "prod" and not sys.stdin.isatty():
            die("psql on prod only at a terminal")
        os.execvp("docker", ["docker", "exec", "-it", pg_container(a.name, pg_which(inst)),
                             "psql", "-U", "postgres", "-d", creds["db"]])
    if a.action == "seed":
        st = instance_state(a.name, "staging")
        if not st:
            die("staging isn't deployed")
        text = repo_file(a.name, st["commit"], "deploy.toml") or ""
        spec = postgres_spec(text, cfg) if text else None
        if not spec or not spec.get("seed"):
            die("deploy.toml has no [postgres] seed command")
        if a.reset:
            confirm("This empties staging's database first. Type the project name to confirm: ", a.name, a.yes)
            psql(a.name, "test", "DROP DATABASE IF EXISTS staging WITH (FORCE)")
        db = ensure_database(cfg, a.name, "staging", lambda m: print(f"[skyard] {m}"))
        env_file = write_runtime_env(a.name, "staging", {"DATABASE_URL": db["url"]})
        try:
            err = run_seed(cfg, a.name, "staging", st["release"], st["rdir"], st["services"], spec, db, env_file,
                           lambda m: print(f"[skyard] {m}"))
        finally:
            os.unlink(env_file)
        if err:
            die(err)
        st["seeded"] = now()
        save_instance(a.name, "staging", st)
        audit("db_seed", project=a.name, reset=bool(a.reset))
        print("Seeded staging's database.")
        return
    rows = []
    for c in pg_servers(a.name):
        which = c.rsplit("-", 1)[1]
        state = docker("inspect", "-f", "{{.State.Status}}", c, check=False).stdout.strip()
        dbs = psql(a.name, which, "SELECT datname FROM pg_database WHERE NOT datistemplate AND datname <> 'postgres' "
                   "ORDER BY 1", check=False).stdout.split() if state == "running" else []
        rows.append({"server": which, "state": state or "?", "databases": ", ".join(dbs) or "-"})
    if a.json:
        print(json.dumps(rows, indent=2))
    elif rows:
        print_table(rows, ["server", "state", "databases"])
    else:
        print("No databases: apps get one with a [postgres] section in deploy.toml.")
