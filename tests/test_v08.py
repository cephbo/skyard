# skyard 0.8: deploy-setup, and the validation of its result
exec(open(__import__("os").path.join(__import__("os").path.dirname(__import__("os").path.abspath(__import__("sys").argv[0])), "test_deploy.py")).read().split("# --- 1. manifest validation")[0])
txt = open(A.GLOBAL_CONFIG).read().replace("auto_preview = false", "auto_preview = true")
open(A.GLOBAL_CONFIG, "w").write(txt)
src = f"{R}/src"; os.makedirs(src)
sh("git init -q -b main && git config user.name t && git config user.email t@t", src)
open(f"{src}/app.py", "w").write("print('hi')\n")
sh("git add -A && git commit -qm init", src)
A.cmd_init(ns(name="lowgrid", source=src, branch=None))
open(f"{A.ETC}/secrets/staging-auth", "w").write("staging $2a$14$abc\n")

print("--- deploy without deploy.toml points to deploy-setup")
try:
    A.prepare_deploy if False else None
    rid = "aaaa0001"; os.makedirs(A.RUNS_DIR, exist_ok=True)
    A.write_json(A.run_path(rid), {"run": rid, "kind": "deploy", "project": "lowgrid", "instance": "staging", "session": "staging", "branch": "main", "mode": "deploy", "prompt": None, "task": "x", "release": None, "status": "running", "started": A.now(), "ended": None, "exit_code": None, "ahead": None, "message": None, "url": None, "commit": None, "actor": "t"})
    A.deploy_worker(rid); print(A.load_run(rid)["message"])
except SystemExit:
    pass

print("--- deploy-setup starts a headless run in a new session")
calls = []
real_start_run = A.start_run
def fake_start_run(name, session_mode, prompt, model=None, allow_stale=False, purpose=None):
    calls.append((name, session_mode, prompt.splitlines()[0], model, purpose))
    return {"run": "bbbb0001", "session": "cccc0001"}
A.start_run = fake_start_run
A.cmd_deploy_setup(ns(name="lowgrid", refresh=False, model=None, json=False))
print(calls[-1])
try:
    A.cmd_deploy_setup(ns(name="lowgrid", refresh=True, model=None, json=False))
except SystemExit:
    print("--refresh refused: no deploy.toml yet")
A.start_run = real_start_run

print("--- the result is checked when the run ends")
started = []
A.start_deploy = lambda name, inst, release=None, quiet=False: started.append(inst) or {"run": "d", "project": name, "instance": inst}
cfg = A.load_config("lowgrid")
def run_with(manifest, rid):
    s, meta = A.create_session("lowgrid", cfg, "deploy-setup")
    ws = A.ws_dir("lowgrid", s)
    open(f"{ws}/deploy.toml", "w").write(manifest)
    sh("git add -A && git commit -qm 'Add deploy.toml'", ws)
    A.write_json(A.run_path(rid), {"run": rid, "project": "lowgrid", "session": s, "branch": meta["branch"], "mode": "headless", "model": "m", "prompt": "x", "resumed": False, "status": "running", "started": A.now(), "ended": None, "exit_code": None, "ahead": None, "message": None, "actor": "t", "purpose": "deploy-setup"})
    rec = A.finish_run(rid, 0, False, "done")
    return rec
rec = run_with('[services.web]\nruntime = "cobol85"\nstart = "x"\n', "dddd0001")
print("invalid ->", rec["warning"])
rec = run_with('[services.web]\nruntime = "python3.12"\nstart = "python3 -m http.server $PORT"\nhealth = "/"\n', "dddd0002")
print("valid ->", rec["warning"], "| previews started:", len(started))

print("--- with deploy.toml on main, a plain deploy-setup is refused; --refresh runs")
sh("git -C %s push -q %s HEAD:main" % (A.ws_dir("lowgrid", rec["session"]), A.gitdir("lowgrid")), R) if False else None
A.cmd_merge(ns(name="lowgrid", session=rec["session"]))
A.start_run = fake_start_run
try:
    A.cmd_deploy_setup(ns(name="lowgrid", refresh=False, model=None, json=False))
except SystemExit:
    print("plain refused")
A.cmd_deploy_setup(ns(name="lowgrid", refresh=True, model="x/y", json=True))
print(calls[-1])

print("--- completion")
import contextlib, io as _io, shutil
buf = _io.StringIO()
with contextlib.redirect_stdout(buf):
    A.complete_values(["projects"]); A.complete_values(["sessions", "lowgrid"]); A.complete_values(["targets", "lowgrid"])
    A.complete_values(["sessions", "../../etc"]); A.complete_values(["nonsense"])
lines = buf.getvalue().splitlines()
print("projects/sessions/targets lines:", len(lines), "| first:", lines[0], "| has staging:", "staging:the main branch" in lines)
cmds = {c["name"]: c for c in A.completion_model()}
print("commands:", len(cmds), "| run flags:", sorted(o for f in cmds["run"]["flags"] for o in f["opts"]))
print("kinds:", [(p["dest"], p["kind"]) for p in cmds["deploy"]["pos"]], [(p["dest"], p["kind"]) for p in cmds["app-logs"]["pos"]])
z = A.render_zsh(list(cmds.values())); b = A.render_bash(list(cmds.values()))
print("zsh:", z.startswith("#compdef skyard"), "_skyard_sessions" in z, "| bash:", "complete -F _skyard skyard" in b)
for shell, text in (("zsh", z), ("bash", b)):
    if shutil.which(shell):
        open(f"{R}/c.{shell}", "w").write(text)
        rc = subprocess.run([shell, "-n", f"{R}/c.{shell}"]).returncode
        print(f"{shell} -n:", "ok" if rc == 0 else "FAILED")

print("--- router: a manifest that exists skips the login, nothing else does")
static = {"web": {"type": "static", "path": "/", "dir": ".", "output": "dist", "spa": True}}
r = A.render_router("p", "staging", "s.example", "rel", "/r", static, {}, [("u", "h")])
print("@login with file check:", "basic_auth @login {" in r and "root /r/dist" in r and "/manifest.webmanifest" in r)
r = A.render_router("p", "staging", "s.example", "rel", "/r", {"web": {"type": "http", "path": "/", "dir": "."}}, {"web": 1}, [("u", "h")])
print("no static site -> plain login:", "basic_auth {" in r and "@login" not in r)
r = A.render_router("p", "prod", "p.example", "rel", "/r", static, {}, [])
print("no login -> no matcher:", "@login" not in r and "basic_auth" not in r)
