# skyard 0.15: session containers (pi attaches), dev port per session, VPN sharing
exec(open(__import__("os").path.join(__import__("os").path.dirname(__import__("os").path.abspath(__import__("sys").argv[0])), "test_deploy.py")).read().split("# --- 1. manifest validation")[0])
import fcntl
A.BACKUPS_ROOT = f"{R}/backups"
A.ensure_group = lambda: os.getgid()
A.AGENT_UID, A.AGENT_GID = os.getuid(), os.getgid()
A.EDITOR_ROOT = f"{R}/editor"
A.ensure_editor_tools = lambda: None   # tested in test_v16; no downloads here
A.cmd_setup(ns())
src = f"{R}/src"; os.makedirs(src)
sh("git init -q -b main && git config user.name t && git config user.email t@t && echo a > a.txt && git add -A && git commit -qm init", src)
A.cmd_init(ns(name="app", source=src, branch=None))
A.preflight = lambda *a, **k: None
sys.stdin = types.SimpleNamespace(isatty=lambda: True)
A.tailscale_info = lambda cfg: ("100.64.0.5", "skynet.tail1.ts.net")
rules = set()
def fake_share_set(port, on):
    (rules.add if on else rules.discard)(port)
A.share_set = fake_share_set
LOG = os.environ["FAKE_DOCKER_LOG"] = f"{R}/docker.log"
def log_lines(word):
    return [l for l in open(LOG).read().splitlines() if l.startswith(word)] if os.path.exists(LOG) else []
def boxes():
    return [(b["session"], b["dev_port"]) for b in A.running_session_boxes("app")]
def run(**kw):
    args = dict(name="app", prompt=None, continue_=False, session=None, model=None, allow_stale=False, share=False, json=False)
    args.update(kw)
    try:
        A.cmd_run(ns(**args)); return 0
    except SystemExit as e:
        return e.code

print("--- interactive run: session container started, pi attached with exec, stopped at the end")
print("exit:", run())
s1 = A.latest_session("app")["session"]
start = log_lines("run -d")[-1]
print("detached, init, sleep:", all(w in start for w in ("--init", "--entrypoint sleep", "infinity")))
print("published:", [a for a in start.split() if a.startswith(("127.0.0.1:", "100.64."))])
print("PORT env:", "PORT=3000" in start, "| share host env:", "SKYARD_SHARE_HOST=skynet.tail1.ts.net" in start)
print("pi exec:", [l.split(" pi ")[0].split()[-1] for l in log_lines("exec")])
print("containers after:", boxes())
rec = A.load_run(A.latest_session("app")["last_run"])
print("run:", rec["status"], rec["mode"], rec["container"])
print("AGENTS.md has dev rules:", "Dev server (interactive session)" in open(f"{A.sess_dir('app', s1)}/pi/AGENTS.md").read(),
      "| share host:", "skynet.tail1.ts.net" in open(f"{A.sess_dir('app', s1)}/pi/AGENTS.md").read())

print("--- someone else stays attached: the container keeps running")
cfg = A.load_config("app")
other = A.enter_session("app", s1, cfg)
print("exit:", run(session=s1))
print("containers while the other is attached:", boxes())
print("headless run meanwhile:", run(session=s1, prompt="x"))
print("drop meanwhile:", end=" ")
try:
    A.cmd_drop(ns(name="app", session=s1))
except SystemExit as e:
    print("refused", e.code)
print("pi twice:", end=" ")
pi = A._flock(f"{A.sess_dir('app', s1)}/pi.lock", fcntl.LOCK_EX)
print(run(session=s1))
os.close(pi)
print("stopped by the last one:", A.leave_session(other), boxes())

print("--- a headless run holds the session: attaching is refused")
lock = A.lock_session("app", s1)
print("exit:", run(session=s1)); os.close(lock)

print("--- dev ports: kept per session, different per session")
print("exit:", run())
s2 = A.latest_session("app")["session"]
p1, p2 = A.require_session("app", s1)["dev_port"], A.require_session("app", s2)["dev_port"]
print("ports:", p1, p2, "| s1 again:", run(session=s1), A.require_session("app", s1)["dev_port"] == p1)

print("--- sharing")
other = A.enter_session("app", s2, cfg, share=True)
print("shared rules:", sorted(rules), "| meta:", A.require_session("app", s2)["shared"])
A.cmd_sessions(ns(name="app", json=False))
A.cmd_share(ns(name="app", state="off", session=None))
print("rules after off:", sorted(rules))
A.cmd_share(ns(name="app", state="on", session=None))
print("rules after on:", sorted(rules))
other2 = A.enter_session("app", s1, cfg)
print("two running, no -s:", end=" ")
try:
    A.cmd_share(ns(name="app", state="off", session=None))
except SystemExit as e:
    print("refused", e.code)
A.cmd_share(ns(name="app", state="off", session=s2)); print("rules:", sorted(rules))
A.cmd_share(ns(name="app", state="on", session=s2))
A.leave_session(other); A.leave_session(other2)
print("after leaving: rules", sorted(rules), "| running", boxes(), "| shared", A.require_session("app", s2)["shared"])
print("share without a running container:", end=" ")
try:
    A.cmd_share(ns(name="app", state="on", session=None))
except SystemExit as e:
    print("refused", e.code)
print("--share with a headless prompt:", run(prompt="x", share=True))
print("--share at the start:", run(session=s2, share=True), "| rule set during the run, gone after:", sorted(rules))

print("--- no VPN address: sharing refused, local URL still works")
A.tailscale_info = lambda cfg: (None, None)
other = A.enter_session("app", s1, cfg)
print("published:", [a for a in log_lines("run -d")[-1].split() if a.startswith(("127.0.0.1:", "100.64."))])
try:
    A.cmd_share(ns(name="app", state="on", session=None))
except SystemExit as e:
    print("share refused", e.code)
A.leave_session(other)

print("--- _devports lists the running ones")
other = A.enter_session("app", s2, cfg)
print([b["dev_port"] for b in A.running_session_boxes()], "==", [p2])
A.leave_session(other)
