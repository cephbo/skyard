exec(open(__import__("os").path.join(__import__("os").path.dirname(__import__("os").path.abspath(__import__("sys").argv[0])), "test_deploy.py")).read().split("# --- 1. manifest validation")[0])
import io
with open(A.GLOBAL_CONFIG, "a") as f: f.write("")
txt = open(A.GLOBAL_CONFIG).read().replace("auto_preview = false", "auto_preview = true").replace("auto_staging = false", "auto_staging = true")
open(A.GLOBAL_CONFIG, "w").write(txt)
src = f"{R}/src"; os.makedirs(src)
sh("git init -q -b main && git config user.name t && git config user.email t@t", src)
open(f"{src}/deploy.toml", "w").write('[services.web]\nruntime = "python3.12"\nstart = "python -m http.server $PORT"\nhealth = "/"\n')
open(f"{src}/app.py", "w").write("x=1\n")
sh("git add -A && git commit -qm init", src)
A.cmd_init(ns(name="myapp", source=src, branch=None))
open(f"{A.ETC}/secrets/staging-auth", "w").write("staging $2a$14$abc\n")

started = []
real_start = A.start_deploy
def fake_start(name, inst, release=None, quiet=False):
    started.append((name, inst)); return {"run": "deadbeef", "project": name, "instance": inst}
A.start_deploy = fake_start

cfg = A.load_config("myapp")
s_id, meta = A.create_session("myapp", cfg, "feat")
ws = A.ws_dir("myapp", s_id)
sh("echo y > y.txt && git add -A && git commit -qm y", ws)
os.makedirs(A.RUNS_DIR, exist_ok=True)
A.write_json(A.run_path("11110000"), {"run": "11110000", "project": "myapp", "session": s_id, "branch": meta["branch"], "mode": "headless", "model": "m", "prompt": "x", "resumed": False, "status": "running", "started": A.now(), "ended": None, "exit_code": None, "ahead": None, "message": None, "actor": "t"})
A.finish_run("11110000", 0, False, "done")
print("after headless run, deploys started:", started)
started.clear()
A.cmd_merge(ns(name="myapp", session=s_id))
print("after merge, deploys started:", started)

# env set from stdin
sys.stdin = io.StringIO("s3cret value\n")
A.cmd_env(ns(name="myapp", args=["staging", "set", "INDEXER_KEY"], yes=False))
print("env file:", open(A.env_path("myapp", "staging")).read().splitlines()[1:], oct(os.stat(A.env_path("myapp", "staging")).st_mode & 0o777))

# staging-login via fake caddy hash-password
import getpass
A.getpass.getpass = lambda prompt="": "correct horse battery"
sys.stdin = types.SimpleNamespace(isatty=lambda: True)
A.start_deploy = real_start
A.cmd_staging_login(ns(user="alice"))
print("auth file:", open(f"{A.ETC}/secrets/staging-auth").read().strip())

# a real deploy job through deploy_worker, then status/runs display
rid = "22223333"
A.write_json(A.run_path(rid), {"run": rid, "kind": "deploy", "project": "myapp", "instance": "staging", "session": "staging", "branch": "main", "mode": "deploy", "prompt": None, "task": "deploy staging from main", "release": None, "status": "running", "started": A.now(), "ended": None, "exit_code": None, "ahead": None, "message": None, "url": None, "commit": None, "actor": "t"})
A.deploy_worker(rid)
A.cmd_status(ns(run=rid, json=False))
A.cmd_runs(ns(name="myapp", all=False, json=False))
print(open(f"{ROUTER}/caddy/skyard/staging.myapp.app.example.com").read())
# autodeploy: staging already on main -> nothing to do
A.cmd_autodeploy(ns())
print("autodeploy done (no output above means nothing to deploy)")
# house rules include deploy section
A.prepare_pi_dir("myapp", s_id, meta) if os.path.isdir(A.sess_dir("myapp", s_id)) else None
