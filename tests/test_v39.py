# skyard 0.40: backups and restore, watching prod, fix runs, maintenance runs
exec(open(__import__("os").path.join(__import__("os").path.dirname(__import__("os").path.abspath(__import__("sys").argv[0])), "test_deploy.py")).read().split("# --- 1. manifest validation")[0])
import io, contextlib, time as _time
A.BACKUPS_ROOT = f"{R}/backups"
A.require_root = lambda: None
open(f"{A.ETC}/secrets/staging-auth", "w").write("staging $2a$14$abcdefg\n")
spawned = []
_Popen = A.subprocess.Popen
class FakePopen(_Popen):
    def __init__(self, argv, *a, **kw):
        if any(x in argv for x in ("_worker", "_test", "_review")):
            spawned.append(argv[-2:]); argv = ["true"]; kw.pop("pass_fds", None)
        super().__init__(argv, *a, **kw)
A.subprocess.Popen = FakePopen
A.preflight = lambda *a, **k: None   # the fake docker has no agent image to inspect
def dk():
    return json.load(open(f"{R}/docker.json"))
def out(fn, *a):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        try:
            fn(*a)
        except SystemExit as e:
            print(f"exit {e.code}")
    return buf.getvalue()
def audits(action):
    return [json.loads(l) for l in open(A.AUDIT_LOG) if json.loads(l).get("action") == action] if os.path.exists(A.AUDIT_LOG) else []

# a global copy command
with open(A.GLOBAL_CONFIG, "a") as f:
    f.write(f'\n[backups]\ncopy_command = "touch {{dir}}/copied-{{project}}"\n')

src = f"{R}/src"; os.makedirs(src)
sh("git init -q -b main && git config user.name t && git config user.email t@t", src)
open(f"{src}/deploy.toml", "w").write('[services.web]\nruntime = "python3.12"\nstart = "python app.py"\ndata = "/data"\n\n[postgres]\n')
sh("git add -A && git commit -qm init", src)
A.cmd_init(ns(name="ops", source=src, branch=None))
A.write_env(A.env_path("ops", "prod"), {})
commit = A.git(A.gitdir("ops"), "rev-parse", "main").stdout.strip()

def deploy(inst, pin=None):
    rid = A.secrets.token_hex(4)
    os.makedirs(A.RUNS_DIR, exist_ok=True)
    A.write_json(A.run_path(rid), {"run": rid, "kind": "deploy", "project": "ops", "instance": inst, "session": inst,
        "branch": "main", "mode": "deploy", "prompt": None, "task": f"deploy {inst}", "release": None,
        "pin_commit": pin, "status": "running", "started": A.now(), "ended": None, "exit_code": None, "ahead": None,
        "message": None, "url": None, "commit": None, "actor": "t"})
    A.deploy_worker(rid)
    return A.load_run(rid), open(A.run_path(rid, "out")).read()

print("--- prod deploys make a backup set, then copy it")
r, _ = deploy("prod", commit)
print("first deploy:", r["status"], "| nothing to back up yet:", A.backup_sets("ops") == {})
r, log = deploy("prod", commit)
sets = A.backup_sets("ops")
print("second deploy:", r["status"], "| sets:", len(sets), "| kinds:", sorted(k for k, *_ in list(sets.values())[0]))
print("copied:", os.path.exists(f"{A.BACKUPS_ROOT}/ops/copied-ops"), "| logged:", "copying the backups" in log)
txt = out(A.cmd_backups, ns(name="ops", copy=False, json=False))
print(txt.strip().splitlines()[0]); print(txt.strip().splitlines()[1][:60].split()[0] == list(sets)[0])

print("--- restore: needs a code, backs up first, stops and starts prod")
stamp = list(sets)[0]
_stdin = A.sys.stdin; A.sys.stdin = io.StringIO()
print("no terminal, no code:", out(A.cmd_restore, ns(name="ops", backup=stamp)).strip().splitlines()[-1][:60])
A.sys.stdin = _stdin
print("unknown backup:", out(A.cmd_restore, ns(name="ops", backup="20000101-000000")).strip()[:40])
os.environ["SKYARD_APPROVED"] = "test01"
before = len(A.backup_sets("ops"))
txt = out(A.cmd_restore, ns(name="ops", backup=stamp))
del os.environ["SKYARD_APPROVED"]
print(txt.strip().splitlines()[-1][:70])
d = dk()
print("a new backup first:", len(A.backup_sets("ops")) == before + 1)
pg = d["containers"]["skyard-pg-ops-prod"]
print("database recreated:", [s for s in pg["sql"] if s.startswith(("DROP DATABASE IF EXISTS app", "CREATE DATABASE app"))][-2:])
print("prod running again:", all(c["state"] == "running" for c in d["containers"].values() if c["labels"].get("skyard.instance") == "prod"))
print("audited:", [a["ok"] for a in audits("restore")])
print("request validates:", A.validate_command(["restore", "ops", stamp])[1][:40])

print("--- watching prod: notify after two failures, and when it's back")
A.health_status = lambda port, path: (_ for _ in ()).throw(ConnectionRefusedError("refused"))
cfg = A.load_config("ops")
w = A.watch_prod("ops", cfg); print("1st:", w["fails"], w.get("notified", False))
w = A.watch_prod("ops", cfg); print("2nd:", w["fails"], w["notified"], "| audit:", len(audits("prod_down")))
print("deployments:", [r["state"] for r in A.deployment_rows("ops")[0] if r["deployment"] == "prod"])
w = A.watch_prod("ops", cfg); print("3rd: no second notice:", len(audits("prod_down")) == 1)
A.health_status = lambda port, path: 200
w = A.watch_prod("ops", cfg); print("back:", w, "| audit:", len(audits("prod_up")))
print("off per project:", A.watch_prod("ops", {**cfg, "watch_prod": False}))

print("--- fix runs")
s, meta = A.create_session("ops", cfg, "feature")
sh("echo x > f.txt && git add -A && git commit -qm f", A.ws_dir("ops", s))
A.export_branch("ops", s, meta, cfg)
base, tip = A.merge_range("ops", s)
print("nothing failed, nothing to fix:", A.fix_prompt("ops", s), "|", out(A.cmd_fix, ns(name="ops", session=s, json=False)).strip()[:50])
os.makedirs(A.reviews_dir("ops"), exist_ok=True)
A.write_json(A.run_path("aa11bb22"), {"run": "aa11bb22", "kind": "review", "project": "ops", "status": "blocked",
                                  "message": "- [important] f.txt: x is wrong\nVERDICT: BLOCK", "started": A.now()})
A.write_json(A.review_path("ops", base, tip), {"status": "block", "run": "aa11bb22", "session": s})
p = A.fix_prompt("ops", s)
print("prompt has the findings:", "f.txt: x is wrong" in p, "| says review:", "code review" in p)
print("auto_fix off:", A.maybe_fix("ops", s))
with open(f"{A.proj_etc('ops')}/project.toml", "a") as f:
    f.write("\n[agent]\nauto_fix = 1\n")
rec = A.maybe_fix("ops", s)
print("auto fix:", rec and rec["purpose"], "| counted:", A.require_session("ops", s)["auto_fixes"])
print("not a second time:", A.maybe_fix("ops", s))
r2 = A.start_run("ops", s, "something else")
print("a run you start counts anew:", A.require_session("ops", s).get("auto_fixes"))

print("--- maintenance runs")
print("off by default:", A.maybe_maintenance("ops", A.load_config("ops")))
with open(f"{A.proj_etc('ops')}/project.toml", "a") as f:
    f.write('\n[maintenance]\nevery_days = 7\n')
cfg = A.load_config("ops")
rec = A.maybe_maintenance("ops", cfg)
print("started:", rec["purpose"], "| title:", A.require_session("ops", rec["session"])["title"][:11], "| prompt:", rec["prompt"][:20])
print("not due again:", A.maybe_maintenance("ops", cfg))
m = A.read_json(A.maintenance_path("ops")); m["last"] = "2020-01-01T00:00:00+00:00"; A.write_json(A.maintenance_path("ops"), m)
ms = rec["session"]; mm = A.require_session("ops", ms)
sh("echo dep > deps.txt && git add -A && git commit -qm deps", A.ws_dir("ops", ms))
A.export_branch("ops", ms, mm, cfg)
print("due, but the last one waits to be merged:", A.maybe_maintenance("ops", cfg))

print("--- the OpenRouter key's limit (GET /api/v1/key)")
print(A.key_limit_text({"limit": None, "usage": 3}))
print(A.key_limit_text({"limit": 1, "limit_reset": None, "limit_remaining": 0.52, "usage": 0.48}))
print(A.key_limit_text({"limit": 1, "limit_reset": "daily", "limit_remaining": 0.88, "usage": 0.48, "usage_daily": 0.12}))
print(A.key_limit_text({"limit": 50, "limit_reset": "weekly", "limit_remaining": None, "usage": 420, "usage_weekly": 9.5}))
print(A.key_limit_text({"limit": 5, "limit_reset": "monthly", "limit_remaining": -0.3, "usage": 7, "usage_monthly": 5.3}))

print("--- the cost ledger forgets removed projects")
for p in ("ops", "gone-1", "gone-2"):
    A.record_cost({"run": f"c-{p}", "project": p, "session": "s", "kind": "headless", "ended": A.now(),
                   "usage": {"calls": 1, "cost": 0.5}})
projects = lambda: sorted({json.loads(l)["project"] for l in open(A.costs_log())})
print("before:", projects())
print(out(A.cmd_costs, ns(name=None, days=30, json=False, prune=True)).strip())
print("after:", projects())

print("--- images pin --pull removes the versions it replaced (not ones a container uses)")
A.ensure_proxies = lambda *a, **k: None
A.pull_images = lambda tags: (set(), [__import__("subprocess").run(["docker", "pull", t]) for t in tags])[0]
print(out(A.cmd_images, ns(action="pin", pull=False, json=False)).strip().splitlines()[-1][:40])
first = A.load_config()["image"]
os.environ["FAKE_IMAGES_IN_USE"] = A.load_config()["proxy_image"].split("@")[0] + "#0"
txt = out(A.cmd_images, ns(action="pin", pull=True, json=False))
del os.environ["FAKE_IMAGES_IN_USE"]
print([l for l in txt.splitlines() if l.startswith(("Removed", "Kept"))])
print("the old agent image is gone:", f"{first.split('@')[0]}#0" in dk()["images_removed"],
      "| the new one stays:", A.image_ids([A.load_config()["image"]]) != {})

print("--- doctor shows where the disk goes")
for line, bad in A.disk_report():
    print("warn" if bad else "ok  ", line.split(":")[0], "|", "unused" in line or "free" in line)
print("docker usage off by default:", not any(l.startswith("docker:") for l, _ in A.disk_report()))
text = open(A.GLOBAL_CONFIG).read()
open(A.GLOBAL_CONFIG, "w").write(A.toml_set(text, "doctor", "disk_usage", True))
print("doctor.disk_usage shows docker:", any(l.startswith("docker:") for l, _ in A.disk_report()))
_real_run = A.subprocess.run
def _slow_df(cmd, **kw):
    if cmd[:2] == ["docker", "system"]:
        raise A.subprocess.TimeoutExpired(cmd, kw.get("timeout", 0))
    return _real_run(cmd, **kw)
A.subprocess.run = _slow_df
print("system df timeout is a warning:", any("timed out" in l for l, _ in A.disk_report()))
A.subprocess.run = _real_run
open(A.GLOBAL_CONFIG, "w").write(text)

print("--- a preview's builds go with it, and when a newer build replaces them")
s2, meta2 = A.create_session("ops", A.load_config("ops"), "prev")
sh("echo a > a.txt && git add -A && git commit -qm a", A.ws_dir("ops", s2))
A.export_branch("ops", s2, meta2, A.load_config("ops"))
r1, _ = deploy(f"preview-{s2}")
rel1 = r1["release"]
sh("echo b > b.txt && git add -A && git commit -qm b", A.ws_dir("ops", s2))
A.export_branch("ops", s2, meta2, A.load_config("ops"))
r2, _ = deploy(f"preview-{s2}")
print("first build gone when the second is up:", not os.path.exists(f"{A.RELEASES}/ops/{rel1}"),
      "| second there:", os.path.isdir(f"{A.RELEASES}/ops/{r2['release']}"))
A.drop_preview("ops", s2)
print("dropped preview: its build is gone:", not os.path.exists(f"{A.RELEASES}/ops/{r2['release']}"),
      "| prod's release stays:", os.path.isdir(f"{A.RELEASES}/ops/{A.instance_state('ops', 'prod')['release']}"))
