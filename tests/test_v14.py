# skyard 0.14: skyard deployments (then: apps) shows the runtime each app runs with
exec(open(__import__("os").path.join(__import__("os").path.dirname(__import__("os").path.abspath(__import__("sys").argv[0])), "test_deploy.py")).read().split("# --- 1. manifest validation")[0])
A.BACKUPS_ROOT = f"{R}/backups"
A.ensure_group = lambda: os.getgid()
A.cmd_setup(ns())

src = f"{R}/src"; os.makedirs(f"{src}/web")
sh("git init -q -b main && git config user.name t && git config user.email t@t", src)
open(f"{src}/web/package.json", "w").write("{}")
open(f"{src}/deploy.toml", "w").write('[services.api]\ndir = "web"\ntype = "http"\nruntime = "node22"\nstart = "node x.js"\nport = 8000\n')
sh("git add -A && git commit -qm init", src)
A.cmd_init(ns(name="app", source=src, branch=None))
open(f"{A.ETC}/secrets/staging-auth", "w").write("staging $2a$14$abc\n")

def job(inst, release=None):
    rid = A.secrets.token_hex(4)
    A.write_json(A.run_path(rid), {"run": rid, "kind": "deploy", "project": "app", "instance": inst, "session": inst, "branch": "main", "mode": "deploy", "prompt": None, "task": "x", "release": release, "status": "running", "started": A.now(), "ended": None, "exit_code": None, "ahead": None, "message": None, "url": None, "commit": None, "actor": "t"})
    A.deploy_worker(rid)
    return A.load_run(rid)

print("global runtime:", A.load_config("app")["runtime"])
print("staging:", job("staging")["status"])
print("--- apps: runs with the configured runtime")
A.cmd_deployments(ns(name=None, json=False))

print("--- project falls back to runc: the app still runs with runsc until it is redeployed")
open(f"{A.proj_etc('app')}/project.toml", "a").write('\nruntime = "runc"\n')
print("configured now:", A.load_config("app")["runtime"])
A.cmd_deployments(ns(name=None, json=False))
print("outdated:", [(st["instance"], actual, conf) for st, actual, conf in A.app_runtimes(A.all_instances()) if A.runtime_outdated(actual, conf)])

print("--- json has both")
import io, contextlib
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    A.cmd_deployments(ns(name="app", json=True))
print([(r["deployment"], r["runtime"], r["runtime_configured"]) for r in json.loads(buf.getvalue())])

print("--- after a redeploy it runs with runc")
print("redeploy:", job("staging", release=A.instance_state("app", "staging")["release"])["status"])
A.cmd_deployments(ns(name=None, json=False))

print("--- static-only, unknown and mixed containers")
print([A.app_runtimes([{"project": "app", "containers": c}])[0][1]
       for c in ({}, {"web": "no-such-container"})])
rts = {"a": "runc", "b": "runsc"}
real = A.container_runtimes
A.container_runtimes = lambda names: rts
print(A.app_runtimes([{"project": "app", "containers": {"x": "a", "y": "b"}}])[0][1])
A.container_runtimes = real
