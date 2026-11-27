exec(open(__import__("os").path.join(__import__("os").path.dirname(__import__("os").path.abspath(__import__("sys").argv[0])), "test_deploy.py")).read().split("# --- 1. manifest validation")[0])
src = f"{R}/src"; os.makedirs(src)
sh("git init -q -b main && git config user.name t && git config user.email t@t", src)
os.makedirs(f"{src}/web")
open(f"{src}/web/package.json", "w").write("{}")
open(f"{src}/deploy.toml", "w").write('''[services.web]
dir = "web"
type = "static"
runtime = "node22"
build = "mkdir -p dist/docs && echo ok > dist/index.html && echo d > dist/docs/index.htm"
output = "dist"
[services.app]
type = "static"
dir = "web"
runtime = "node22"
output = "dist"
spa = true
path = "/app"
''')
open(f"{src}/.env.example", "w").write("API_KEY=\nDB_URL=\n")
sh("git add -A && git commit -qm init", src)
A.cmd_init(ns(name="site", source=src, branch=None))
open(f"{A.ETC}/secrets/staging-auth", "w").write("staging $2a$14$abc\n")
env = lambda *args, yes=False: A.cmd_env(ns(name="site", args=list(args), yes=yes))

print("--- config set/unset")
pt = f"{A.PROJECTS_ETC}/site/project.toml"
A.cmd_config(ns(name="site", action="set", key="deploy.env_inherit", value="on", json=False))
A.cmd_config(ns(name="site", action="set", key="agent.model", value="openai/gpt-x", json=False))
A.cmd_config(ns(name="site", action="set", key="agent.timeout_minutes", value="90", json=False))
for bad in (("agent.memory", "lots"), ("nonsense", "1"), ("deploy.auto_preview", "maybe")):
    try:
        A.cmd_config(ns(name="site", action="set", key=bad[0], value=bad[1], json=False))
    except SystemExit as e:
        print(f"  {bad[0]}={bad[1]} refused")
A.cmd_config(ns(name="site", action="unset", key="agent.model", value=None, json=False))
print(open(pt).read())

print("--- inherit")
A.write_env(A.env_path("site", "prod"), {"API_KEY": "prodkey", "DB_URL": "postgres://prod"})
env("inherit")
try:
    env("check")
except SystemExit as e:
    print("  check exit", e.code)
A.write_env(A.env_path("site", "staging"), {"DB_URL": "postgres://staging"})
env("staging", "list")
print("  effective staging:", A.effective_env("site", "staging"))
env("inherit", "off")
print("  without inherit:", A.effective_env("site", "staging"))
try:
    env("check")
except SystemExit as e:
    print("  check exit", e.code)

print("--- copy")
import io
env("copy", "prod", "staging", yes=True)
print("  staging after copy:", A.read_env(A.env_path("site", "staging")))
try:
    env("copy", "prod", "prod")
except SystemExit as e:
    print("  copy prod prod refused")

print("--- deploy uses effective env, temp env file removed")
env("inherit", "on")
A.write_env(A.env_path("site", "staging"), {"DB_URL": "postgres://staging"})
rid = "aaaa1111"; os.makedirs(A.RUNS_DIR, exist_ok=True)
A.write_json(A.run_path(rid), {"run": rid, "kind": "deploy", "project": "site", "instance": "staging", "session": "staging", "branch": "main", "mode": "deploy", "prompt": None, "task": "x", "release": None, "status": "running", "started": A.now(), "ended": None, "exit_code": None, "ahead": None, "message": None, "url": None, "commit": None, "actor": "t"})
A.deploy_worker(rid)
r = A.load_run(rid); print("  deploy:", r["status"], r["message"])
print("  temp env files left:", [f for f in os.listdir(A.TMP_DIR) if f.startswith("env-")])
print(open(f"{ROUTER}/caddy/skyard/staging.site.app.example.com").read())
