# skyard 0.18: --dev-server (dev_command), staying in tmux (detach), close, tidy, deploy-setup's DEV_COMMAND
exec(open(__import__("os").path.join(__import__("os").path.dirname(__import__("os").path.abspath(__import__("sys").argv[0])), "test_deploy.py")).read().split("# --- 1. manifest validation")[0])
import datetime as dt
A.BACKUPS_ROOT = f"{R}/backups"
A.ensure_group = lambda: os.getgid()
A.AGENT_UID, A.AGENT_GID = os.getuid(), os.getgid()
A.EDITOR_ROOT = f"{R}/editor"
A.ensure_editor_tools = lambda: None
A.cmd_setup(ns())
src = f"{R}/src"; os.makedirs(src)
sh("git init -q -b main && git config user.name t && git config user.email t@t && echo a > a.txt && git add -A && git commit -qm init", src)
A.cmd_init(ns(name="app", source=src, branch=None))
A.preflight = lambda *a, **k: None
sys.stdin = types.SimpleNamespace(isatty=lambda: True)
A.tailscale_info = lambda cfg: (None, None)
A.share_set = lambda port, on: None
A.owner_home = lambda: f"{R}/home"
LOG = os.environ["FAKE_DOCKER_LOG"] = f"{R}/docker.log"
STATE_FILE = os.environ["FAKE_DOCKER_STATE"]

def run(**kw):
    args = dict(name="app", prompt=None, continue_=False, session=None, model=None, allow_stale=False,
                share=False, json=False, title=None, dev_server=False)
    args.update(kw)
    try:
        A.cmd_run(ns(**args)); return 0
    except SystemExit as e:
        return e.code
def fake_tmux(session, names):
    st = json.load(open(STATE_FILE)); st["containers"][A.session_container("app", session)]["tmux"] = names
    json.dump(st, open(STATE_FILE, "w"))
def agents_md(session):
    return open(f"{A.sess_dir('app', session)}/pi/AGENTS.md").read()

print("--- --dev-server without a dev_command")
print("exit:", run(dev_server=True), "| no session made, nothing started:", A.latest_session("app") is None, A.running_session_boxes("app"))
s1 = A.create_session("app", A.load_config("app"), "x", auto_title=True)[0]

print("--- with a dev_command")
A.cmd_config(ns(name="app", action="set", key="sessions.dev_command",
               value="uv run --with streamlit streamlit run app.py --server.port $PORT --server.address 0.0.0.0", json=False))
cfg = A.load_config("app")
held = A.enter_session("app", s1, cfg, workstation="laptop", dev_server=True)   # keeps the container for a while
line = [l for l in open(LOG).read().splitlines() if l.startswith("exec -d")][-1]
print("tmux dev session:", "new-session -d -s dev" in line, "| tee:", "tee /tmp/dev.log" in line, "| keeps the pane:", "sleep infinity" in line)
print("exit:", run(session=s1, dev_server=True))
print("house rules say it runs:", "It is running now" in agents_md(s1))
A.leave_session(held)

print("--- without --dev-server: no dev server, no URL")
print("exit:", run(session=s1))
print("house rules:", [l for l in agents_md(s1).splitlines() if l.startswith("- It is")])

print("--- staying in tmux (Ctrl-b d): the container keeps running")
box = A.enter_session("app", s1, cfg, workstation="laptop")
fake_tmux(s1, ["skyard-edit", "dev"])
print("stopped:", A.leave_session(box), "| running:", [b["session"] for b in A.running_session_boxes("app")] == [s1])
m = A.require_session("app", s1); print("detached_since set:", bool(m.get("detached_since")))
A.cmd_sessions(ns(name="app", json=False))
print("headless run meanwhile:", run(session=s1, prompt="x"))
try:
    A.cmd_drop(ns(name="app", session=s1))
except SystemExit as e:
    print("drop refused:", e.code)
box = A.enter_session("app", s1, cfg, workstation="laptop")
print("back: detached_since cleared:", "detached_since" not in A.require_session("app", s1))
fake_tmux(s1, ["dev"])
print("only the dev server left -> stopped:", A.leave_session(box))

print("--- skyard close")
box = A.enter_session("app", s1, cfg, workstation="laptop")
try:
    A.cmd_close(ns(name="app", session=None))
except SystemExit as e:
    print("while attached:", e.code)
fake_tmux(s1, ["skyard-shell"]); A.leave_session(box)
A.cmd_close(ns(name="app", session=None)); print("running after close:", A.running_session_boxes("app"))

print("--- prune stops containers: 30 minutes by default")
def left_alone(minutes_ago):
    box = A.enter_session("app", s1, cfg, workstation="laptop"); fake_tmux(s1, ["skyard-edit"]); A.leave_session(box)
    m = A.require_session("app", s1)
    m["detached_since"] = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=minutes_ago)).isoformat(timespec="seconds")
    A.write_json(f"{A.sess_dir('app', s1)}/meta.json", m)
left_alone(10); A.stop_expired_containers(); print("after 10 min:", len(A.running_session_boxes("app")))
left_alone(31); A.stop_expired_containers(); print("after 31 min:", len(A.running_session_boxes("app")))
A.cmd_config(ns(name="app", action="set", key="sessions.detached_timeout_minutes", value="0", json=False))
left_alone(600); A.stop_expired_containers(); print("timeout 0, after 10 h:", len(A.running_session_boxes("app")))
A.cmd_close(ns(name="app", session=None))
box = A.enter_session("app", s1, cfg, workstation="laptop"); fake_tmux(s1, ["skyard-edit"]); A.leave_session(box)
m = A.require_session("app", s1); m.pop("detached_since"); A.write_json(f"{A.sess_dir('app', s1)}/meta.json", m)
A.stop_expired_containers(); print("left over without a time: clock started:", bool(A.require_session("app", s1).get("detached_since")))
A.cmd_close(ns(name="app", session=None))

print("--- deploy-setup's DEV_COMMAND")
A.cmd_config(ns(name="app", action="unset", key="sessions.dev_command", value=None, json=False))
out = "Wrote deploy.toml.\n\nDEV_COMMAND: `uv run streamlit run app.py --server.port $PORT --server.address 0.0.0.0`\n"
print("set:", A.adopt_dev_command("app", out))
print("project.toml:", [l for l in open(f"{A.proj_etc('app')}/project.toml").read().splitlines() if l.startswith("dev_command")])
print("refresh replaces its own:", A.adopt_dev_command("app", "DEV_COMMAND: npm run dev -- --host 0.0.0.0 --port $PORT"))
A.cmd_config(ns(name="app", action="set", key="sessions.dev_command", value="my own --port $PORT", json=False))
print("owner's value kept:", A.adopt_dev_command("app", "DEV_COMMAND: other --port $PORT"), "|", A.load_config("app")["dev_command"])
print("without $PORT ignored:", A.adopt_dev_command("app", "DEV_COMMAND: streamlit run app.py"))
print("prompt asks for it:", "DEV_COMMAND:" in A.DEV_COMMAND_PROMPT)
