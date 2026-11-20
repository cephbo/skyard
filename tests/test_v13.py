# skyard 0.13: redeploy --all
exec(open(__import__("os").path.join(__import__("os").path.dirname(__import__("os").path.abspath(__import__("sys").argv[0])), "test_deploy.py")).read().split("# --- 1. manifest validation")[0])
A.BACKUPS_ROOT = f"{R}/backups"
A.ensure_group = lambda: os.getgid()
A.cmd_setup(ns())

def make_project(name):
    src = f"{R}/src-{name}"; os.makedirs(f"{src}/web")
    sh("git init -q -b main && git config user.name t && git config user.email t@t", src)
    open(f"{src}/web/package.json", "w").write("{}")
    open(f"{src}/deploy.toml", "w").write('[services.api]\ndir = "web"\ntype = "http"\nruntime = "node22"\nstart = "node x.js"\nport = 8000\n')
    sh("git add -A && git commit -qm init", src)
    A.cmd_init(ns(name=name, source=src, branch=None))

def job(name, inst, release=None):
    rid = A.secrets.token_hex(4)
    A.write_json(A.run_path(rid), {"run": rid, "kind": "deploy", "project": name, "instance": inst, "session": inst, "branch": "main", "mode": "deploy", "prompt": None, "task": "x", "release": release, "status": "running", "started": A.now(), "ended": None, "exit_code": None, "ahead": None, "message": None, "url": None, "commit": None, "actor": "t"})
    A.deploy_worker(rid)
    return A.load_run(rid)

make_project("app"); make_project("shop")
open(f"{A.ETC}/secrets/staging-auth", "w").write("staging $2a$14$abc\n")
for n in ("app", "shop"):
    r = job(n, "staging"); print(n, "staging:", r["status"])
r = job("app", "prod", release=A.instance_state("app", "staging")["release"]); print("app prod:", r["status"], r["message"])

real_popen = A.subprocess.Popen
def InlinePopen(args, **kw):
    if len(args) > 1 and args[-2] == "_deploy":
        A.subprocess.Popen = real_popen
        try:
            A.deploy_worker(args[-1])
        finally:
            A.subprocess.Popen = InlinePopen
        return None
    return real_popen(args, **kw)
A.subprocess.Popen = InlinePopen

def containers():
    return {(s["project"], s["instance"]): set(s.get("containers", {}).values()) for s in A.all_instances()}

def run_all(**kw):
    args = dict(name=None, target=None, all=True, yes=True, wait=False, json=False); args.update(kw)
    try:
        A.cmd_redeploy(ns(**args)); return 0
    except SystemExit as e:
        return e.code

print("--- all projects, all targets: staging before prod, new containers everywhere")
before = containers()
started = []
real_start = A.start_deploy
A.start_deploy = lambda n, i, **kw: (started.append(f"{n} {i}"), real_start(n, i, **kw))[1]
print("exit:", run_all())
after = containers()
print("order:", started)
print("all replaced:", all(before[k] != after[k] for k in before), "| releases kept:",
      all(s["release"] == s["history"][-1] for s in A.all_instances()))

print("--- one project only")
started.clear(); print("exit:", run_all(name="shop")); print("order:", started)

print("--- a release gone from disk is skipped, the rest still runs")
st = A.instance_state("shop", "staging"); st["release"] = "gone-release"; A.save_instance("shop", "staging", st)
started.clear(); print("exit:", run_all()); print("order:", started)

print("--- a failed redeploy: the others still run, exit 1 at the end")
real_follow = A.follow_job
def follow(rid, timeout=0):
    rec = real_follow(rid, timeout)
    if rec["project"] == "app" and rec["instance"] == "staging":
        rec = dict(rec, status="failed", message="health check failed\nmore")
    return rec
A.follow_job = follow
started.clear(); print("exit:", run_all()); print("order:", started)
A.follow_job = real_follow

print("--- json")
st["release"] = A.instance_state("shop", "staging")["history"][-1]; A.save_instance("shop", "staging", st)
import io, contextlib
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    code = run_all(json=True)
print("exit:", code, [(r["project"], r["instance"], r["status"]) for r in json.loads(buf.getvalue())])
A.start_deploy = real_start

print("--- refusals")
print("target with --all:", run_all(name="app", target="staging"))
print("prod without --yes and without a terminal:", run_all(yes=False))
print("no project, no --all:", run_all(all=False))
for argv in (["redeploy", "--all"], ["redeploy", "app"], ["redeploy", "app", "staging"]):
    try:
        print("request", argv[1:], "->", A.validate_command(argv)[1])
    except SystemExit:
        print("request", argv[1:], "-> refused")
A.subprocess.Popen = real_popen
