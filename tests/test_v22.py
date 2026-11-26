# skyard 0.22: interactive pi runs in tmux (ctrl+s d detaches, the same command attaches again), 24 h timeout
exec(open(__import__("os").path.join(__import__("os").path.dirname(__import__("os").path.abspath(__import__("sys").argv[0])), "test_devserver.py")).read().split('print("--- --dev-server without a dev_command")')[0])
def last(word):
    return [l for l in open(LOG).read().splitlines() if word in l][-1]
print("default timeout:", A.load_config("app")["detached_timeout_minutes"], "|", A.minutes_text(1440), "|", A.minutes_text(45))
print("tmux.conf prefix:", "set -g prefix C-s" in A.EDITOR_TMUX_CONF, "unbind C-b" in A.EDITOR_TMUX_CONF)

print("--- detach: pi keeps running, its run is 'detached'")
os.environ["FAKE_TMUX_DETACH"] = "1"
print("exit:", run())
s = A.latest_session("app")["session"]
print("argv:", last("exec -it").split(f"skyard-sess-app-{s} ")[1])
runs = A.session_runs("app", s); print("runs:", [(r["run"][9:], r["status"]) for r in runs])
print("container still running:", A.container_running(A.session_container("app", s)), "| tmux:", A.tmux_sessions(A.session_container("app", s)))

print("--- back: same run, no new one; pi ends -> done")
del os.environ["FAKE_TMUX_DETACH"]; os.environ["FAKE_TMUX_EXIT"] = "1"
print("exit:", run(session=s))
runs = A.session_runs("app", s); print("runs:", [(r["run"][9:], r["status"]) for r in runs])
print("container stopped:", not A.container_running(A.session_container("app", s)))
del os.environ["FAKE_TMUX_EXIT"]

print("--- detached, then the container stops (timeout or close): the run is finished")
os.environ["FAKE_TMUX_DETACH"] = "1"
print("exit:", run(session=s)); del os.environ["FAKE_TMUX_DETACH"]
print("runs:", [(r["run"][9:], r["status"]) for r in A.session_runs("app", s)])
A.cmd_close(ns(name="app", session=s))
print("runs:", [(r["run"][9:], r["status"]) for r in A.session_runs("app", s)])

print("--- a tmux session the agent started (a backend server) doesn't keep the container")
os.environ["FAKE_TMUX_EXIT"] = "1"
_start = A.start_session_container
def start_with_room(*a, **k):
    _start(*a, **k); fake_tmux(s, ["room", "pi"])   # the agent's server, and pi itself
A.start_session_container = start_with_room
print("exit:", run(session=s)); del os.environ["FAKE_TMUX_EXIT"]; A.start_session_container = _start
print("container stopped:", not A.container_running(A.session_container("app", s)))

print("--- editor_tmux = false: pi directly, as before")
_lc = A.load_config; A.load_config = lambda *a: dict(_lc(*a), editor_tmux=False)
print("exit:", run(session=s)); print("argv:", last("exec -it").split(f"skyard-sess-app-{s} ")[1])
