# skyard 0.38: Postgres for apps with [postgres]: prod's own server, a shared test server
exec(open(__import__("os").path.join(__import__("os").path.dirname(__import__("os").path.abspath(__import__("sys").argv[0])), "test_deploy.py")).read().split("# --- 1. manifest validation")[0])
A.BACKUPS_ROOT = f"{R}/backups"
A.require_root = lambda: None
open(f"{A.ETC}/secrets/staging-auth", "w").write("staging $2a$14$abcdefg\n")
def dk():
    return json.load(open(f"{R}/docker.json"))
def argval(args, flag):
    return [args[i + 1] for i, a in enumerate(args) if a == flag]

print("--- [postgres] is checked with the rest")
cfg = A.load_config()
SVC = '[services.web]\nruntime = "python3.12"\nstart = "python app.py"\n'
for extra in ['[postgres]\nseed = ""\nfoo = 1\n', '[postgres]\nseed = "x"\nseed_service = "nope"\n']:
    try:
        A.parse_manifest(SVC + extra, cfg)
    except A.DeployError as e:
        print(str(e))
print("empty [postgres] ok:", list(A.parse_manifest(SVC + "[postgres]\n", cfg)),
      "| spec:", A.postgres_spec(SVC + '[postgres]\nseed = "python seed.py"\n', cfg))

src = f"{R}/src"; os.makedirs(src)
sh("git init -q -b main && git config user.name t && git config user.email t@t", src)
open(f"{src}/deploy.toml", "w").write(SVC + '[postgres]\nseed = "python seed.py"\n')
open(f"{src}/.env.example", "w").write("DATABASE_URL=postgresql://x\nSECRET=x\n")
sh("git add -A && git commit -qm init", src)
A.cmd_init(ns(name="db", source=src, branch=None))
A.write_env(A.env_path("db", "staging"), {"SECRET": "s"})
A.write_env(A.env_path("db", "prod"), {"SECRET": "p"})

def deploy(inst, pin=None):
    rid = A.secrets.token_hex(4)
    os.makedirs(A.RUNS_DIR, exist_ok=True)
    A.write_json(A.run_path(rid), {"run": rid, "kind": "deploy", "project": "db", "instance": inst, "session": inst,
        "branch": "main", "mode": "deploy", "prompt": None, "task": f"deploy {inst}", "release": None,
        "pin_commit": pin, "status": "running", "started": A.now(), "ended": None, "exit_code": None, "ahead": None,
        "message": None, "url": None, "commit": None, "actor": "t"})
    A.deploy_worker(rid)
    r = A.load_run(rid)
    return r, open(A.run_path(rid, "out")).read()

print("--- staging: the test server, its database, the seed")
r, log = deploy("staging")
print("staging:", r["status"], "| DATABASE_URL not asked for:", "DATABASE_URL" not in (r["message"] or ""))
d = dk()
pg = d["containers"]["skyard-pg-db-test"]
net = d["networks"]["skyard-pg-db-test"]
print("isolated bridge:", net.get("options"), "| firewall:", [l.split(" ", 1)[1] for l in open(os.environ["FAKE_DOCKER_STATE"] + ".hostcmds") if "SKYARD-PG" in l and " -A " in l])
print("server: gVisor:", "runsc" in pg["args"], "| password from a file:", pg["envfile"].get("POSTGRES_PASSWORD") is not None,
      "| labels:", pg["labels"].get("skyard.postgres"),
      "| network internal:", d["networks"]["skyard-pg-db-test"]["internal"], "| dbs:", pg["dbs"], "| roles:", pg["roles"])
web = [c for c in d["containers"].values() if c["labels"].get("skyard.service") == "web"][0]["args"]
webc = [c for c in d["containers"].values() if c["labels"].get("skyard.service") == "web"][0]
url = "DATABASE_URL=" + webc["envfile"]["DATABASE_URL"]
print("not on the command line:", not any("DATABASE_URL" in x or "POSTGRES_PASSWORD" in x for c in d["containers"].values() for x in c["args"]))
print("app: networks:", [n for n in argval(web, "--network")], "| host:", [h for h in argval(web, "--add-host") if h.startswith("postgres:")],
      "| url:", url.split("@")[1])
print("seeded once:", len(d["seeds"]), "| seed sees DATABASE_URL:", any(e.startswith("envfile:DATABASE_URL=") for e in d["seeds"][0]),
      "| state:", bool(A.instance_state("db", "staging").get("seeded")))
r, _ = deploy("staging")
print("redeploy:", r["status"], "| no second seed:", len(dk()["seeds"]) == 1, "| same password:",
      "DATABASE_URL=" + [c for c in dk()["containers"].values() if c["labels"].get("skyard.service") == "web"][0]["envfile"]["DATABASE_URL"] == url)

print("--- a preview: its own database, a copy of staging's")
cfg = A.load_config("db")
s, meta = A.create_session("db", cfg, "feature")
sh("echo x > f.txt && git add -A && git commit -qm f", A.ws_dir("db", s))
A.export_branch("db", s, meta, cfg)
r, log = deploy(f"preview-{s}")
pg = dk()["containers"]["skyard-pg-db-test"]
print("preview:", r["status"], "| dbs:", sorted(pg["dbs"]), "| copied from staging:", any("pg_dump -U postgres --no-owner --no-acl staging" in x for x in pg["dumps"]))
print("previews aren't seeded:", len(dk()["seeds"]) == 1)
print("R-4: a preview's build is its own release:", r["release"].endswith("-preview"),
      "| caches:", sorted(os.listdir(f"{A.CACHE_ROOT}/db")) if os.path.isdir(f"{A.CACHE_ROOT}/db") else None)
A.drop_preview("db", s)
print("dropped preview: dbs:", sorted(dk()["containers"]["skyard-pg-db-test"]["dbs"]),
      "| creds gone:", not os.path.exists(f"{A.pg_state_dir('db')}/preview-{s}.json"))

print("--- prod: its own server, a backup before the next deploy, never seeded")
commit = A.git(A.gitdir("db"), "rev-parse", "main").stdout.strip()
r, _ = deploy("prod", pin=commit)
d = dk()
print("prod:", r["status"], "| own server:", "skyard-pg-db-prod" in d["containers"], "| dbs:", d["containers"]["skyard-pg-db-prod"]["dbs"],
      "| not seeded:", len(d["seeds"]) == 1)
r, log = deploy("prod", pin=commit)
print("second prod deploy backs up:", "backing up the prod database" in log,
      "| files:", [f for f in os.listdir(f"{A.BACKUPS_ROOT}/db") if f.endswith(".sql.gz")].__len__())

print("--- a seed that fails warns, the deploy stays up")
A.cmd_undeploy = getattr(A, "cmd_undeploy", None)
A.undeploy_instance(A.load_config("db"), "db", "staging", purge=True)
os.environ["FAKE_SEED_EXIT"] = "3"
r, log = deploy("staging")
print("staging:", r["status"], "| warned:", "warning: the seed command failed" in log, "| not marked seeded:", not A.instance_state("db", "staging").get("seeded"))
del os.environ["FAKE_SEED_EXIT"]

print("--- skyard db")
buf = __import__("io").StringIO()
with __import__("contextlib").redirect_stdout(buf):
    A.cmd_db(ns(name="db", action=None, instance=None, reset=False, yes=False, json=False))
print(buf.getvalue().strip())
with __import__("contextlib").redirect_stdout(io_ := __import__("io").StringIO()):
    A.cmd_db(ns(name="db", action="seed", instance=None, reset=False, yes=False, json=False))
print(io_.getvalue().strip().splitlines()[-1], "| seeded:", bool(A.instance_state("db", "staging").get("seeded")))

print("--- images include postgres")
print([w for w, *_ in A.configured_images(A.load_config()) if "postgres" in w])
