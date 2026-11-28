# skyard 0.37: the project's tests ([test] in deploy.toml) must pass before a merge
exec(open(__import__("os").path.join(__import__("os").path.dirname(__import__("os").path.abspath(__import__("sys").argv[0])), "test_devserver.py")).read().split('print("--- --dev-server without a dev_command")')[0])
import io, contextlib, json
A.CACHE_ROOT = f"{R}/cache"; A.APPS_UID = os.getuid()
spawned = []
_Popen = A.subprocess.Popen
class FakePopen(_Popen):
    def __init__(self, argv, *a, **kw):
        if "_test" in argv or "_review" in argv:   # the test runs the worker itself
            spawned.append(argv[-2:]); argv = ["true"]; kw.pop("pass_fds", None)
        super().__init__(argv, *a, **kw)
A.subprocess.Popen = FakePopen
def out(fn, *a):
    buf, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
        try:
            fn(*a)
        except SystemExit as e:
            print(f"exit {e.code}")
    return buf.getvalue() + err.getvalue()
def commit_in(session, fname, text="x"):
    m = A.require_session("app", session)
    with open(f"{A.ws_dir('app', session)}/{fname}", "w") as f:
        f.write(text)
    sh(f"git add {fname} && git commit -qm 'add {fname}'", A.ws_dir("app", session))
    A.export_branch("app", session, m, A.load_config("app"))
def merge(session, skip=False):
    return out(A.cmd_merge, ns(name="app", session=session, skip_review=False, skip_tests=skip))
rt = sorted(A.load_config("app")["runtimes"])[0]
SVC = f'[services.web]\nruntime = "{rt}"\nstart = "true"\n'

print("--- deploy.toml's [test] is checked with the rest")
cfg = A.load_config("app")
try:
    A.parse_manifest(SVC + '[test]\nruntime = "cobol"\nfoo = 1\n', cfg)
except A.DeployError as e:
    print(str(e))
print("valid:", list(A.parse_manifest(SVC + f'[test]\nruntime = "{rt}"\ncommand = "true"\n', cfg)))

print("--- without [test]: a note, and the merge goes ahead")
s1 = A.create_session("app", cfg, "no tests", auto_title=False)[0]
commit_in(s1, "deploy.toml", SVC)
m = merge(s1); print(m.strip().splitlines()[0]); print("note:", "No [test]" in m)

print("--- with [test]: tests start after commits, the merge waits for them")
s2 = A.create_session("app", cfg, "tested", auto_title=False)[0]
commit_in(s2, "deploy.toml", SVC + f'[test]\nruntime = "{rt}"\ncommand = "test -f ok.txt"\n')
rec = A.maybe_test("app", s2)
print("started:", rec["status"], "| worker spawned:", spawned[-1][0] == "app")
print("merge while running:", merge(s2).strip().splitlines()[0])
print("label:", [r["merge"] for r in A.session_rows("app")[0] if r["session"] == s2])
A.test_worker("app", rec["run"])
run = A.load_run(rec["run"])
print("failed:", A.test_for("app", rec["base"], rec["tip"])["status"], run["status"], A.run_kind(run))
print("label:", [r["merge"] for r in A.session_rows("app")[0] if r["session"] == s2])
print("merge after failing:", merge(s2).strip().splitlines()[0])

print("--- a fix: the new tip is tested again, and the merge goes through")
commit_in(s2, "ok.txt")
rec = A.maybe_test("app", s2)
A.test_worker("app", rec["run"])
print("passed:", A.test_for("app", rec["base"], rec["tip"])["status"])
print(merge(s2).strip().splitlines()[-1][:30])

print("--- skyard test: again on demand; --skip-tests needs a code")
s3 = A.create_session("app", cfg, "skip", auto_title=False)[0]
commit_in(s3, "x.txt")
os.remove(f"{A.ws_dir('app', s3)}/ok.txt") if os.path.exists(f"{A.ws_dir('app', s3)}/ok.txt") else None
print(out(A.cmd_test, ns(name="app", session=s3, wait=False, json=False)).strip()[:40])
_stdin = A.sys.stdin; A.sys.stdin = io.StringIO()
print("no tty:", merge(s3, skip=True).strip().splitlines()[0])
A.sys.stdin = _stdin
os.environ["SKYARD_APPROVED"] = "abc123"
print("approved request:", merge(s3, skip=True).strip().splitlines()[0])
del os.environ["SKYARD_APPROVED"]
print("audited:", any(json.loads(l).get("action") == "tests_skipped" for l in open(A.AUDIT_LOG)) if hasattr(A, "AUDIT_LOG") else "n/a")

print("--- R-1: the tests are main's: a session can't change them to pass")
# main has [test] now (s2 brought it): "test -f ok.txt"
s5 = A.create_session("app", cfg, "weaken", auto_title=False)[0]
commit_in(s5, "deploy.toml", SVC + f'[test]\nruntime = "{rt}"\ncommand = "true"\n')
m = merge(s5)
print("changed [test]:", "changes or removes [test]" in m, "| merged:", "Merged" in m)
s6 = A.create_session("app", cfg, "remove", auto_title=False)[0]
commit_in(s6, "deploy.toml", SVC)
print("removed [test]:", "changes or removes [test]" in merge(s6))
s7 = A.create_session("app", cfg, "break", auto_title=False)[0]
m7 = A.require_session("app", s7)
sh("git rm -q ok.txt && git commit -qm 'drop ok.txt'", A.ws_dir("app", s7))
A.export_branch("app", s7, m7, A.load_config("app"))
rec = A.maybe_test("app", s7)
run = A.load_run(rec["run"])
print("main's command on the merge:", run["spec"]["command"], "| tree is the merge:", run["tree"] != run["tip"])
A.test_worker("app", rec["run"])
print("so removing what the test checks fails:", A.load_run(rec["run"])["verdict"])
os.environ["SKYARD_APPROVED"] = "abc123"
print("with --skip-tests (a code):", merge(s5, skip=True).strip().splitlines()[-1][:40])
del os.environ["SKYARD_APPROVED"]

print("--- R-3: the merge takes exactly the tip its checks judged")
s8 = A.create_session("app", cfg, "race", auto_title=False)[0]
commit_in(s8, "r1.txt")
_gate = A.review_gate
def sneaky(*a, **k):
    commit_in(s8, "r2.txt")   # a run finishing while the checks run
    return None
A.review_gate = sneaky
A.test_gate = lambda *a, **k: None
m8 = merge(s8)
print("new commit meanwhile:", "got new commits while its checks ran" in m8, "| merged:", "Merged" in m8)
A.review_gate = _gate

print("--- a running test isn't stale while its worker holds the lock")
rid = "lk" + A.secrets.token_hex(3)
A.write_json(A.run_path(rid), {"run": rid, "kind": "test", "project": "app", "session": s3, "status": "running", "mode": "test", "started": A.now(), "task": "lock check"})
lock = os.open(A.run_path(rid, "lock"), os.O_RDWR | os.O_CREAT, 0o600)
A.fcntl.flock(lock, A.fcntl.LOCK_EX)
import subprocess as _sp
child = _sp.run([sys.executable, "-c", "import fcntl,os,sys; fd=os.open(sys.argv[1], os.O_RDWR)\ntry:\n fcntl.flock(fd, fcntl.LOCK_EX|fcntl.LOCK_NB); print('stale')\nexcept OSError: print('held')", A.run_path(rid, "lock")], capture_output=True, text=True)
print("another process sees it held:", child.stdout.strip())
os.close(lock)
print("after the worker is gone:", A.run_is_stale(A.read_json(A.run_path(rid))))

print("--- runs -k test")
txt = out(A.cmd_runs, ns(name="app", project=None, all=True, json=False, kind="test"))
print("only tests:", all(" test " in l for l in txt.strip().splitlines()[1:]), len(txt.strip().splitlines()) - 1)
