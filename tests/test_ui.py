# skyard 0.19: only current sessions and runs by default (-a: all), Enter in the picker = new session,
# and the terminal UI's model and keys (without curses)
exec(open(__import__("os").path.join(__import__("os").path.dirname(__import__("os").path.abspath(__import__("sys").argv[0])), "test_deploy.py")).read().split("# --- 1. manifest validation")[0])
import builtins, datetime as dt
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
A.tailscale_info = lambda cfg: (None, None)
A.share_set = lambda port, on: None
cfg = A.load_config("app")
ago = lambda days: (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)).isoformat(timespec="seconds")

def session(title, used_days_ago, commit=False, merged=False):
    s, m = A.create_session("app", cfg, title)
    if commit:
        ws = A.ws_dir("app", s)
        sh(f"echo {s} > {s}.txt && git -c safe.directory='*' add -A && git -c safe.directory='*' -c user.name=x -c user.email=x commit -qm '{title}'", ws)
        A.export_branch("app", s, m, cfg)
    m = A.require_session("app", s)
    if merged:
        rid = A.secrets.token_hex(4)
        A.write_json(A.run_path(rid), {"run": rid, "project": "app", "session": s, "status": "done", "ahead": 1,
                                       "started": ago(used_days_ago), "ended": ago(used_days_ago), "mode": "headless"})
        A.git(A.gitdir("app"), "update-ref", "-d", f"refs/heads/{m['branch']}")
        m["last_run"] = rid
    m["last_used"] = ago(used_days_ago)
    A.write_json(f"{A.sess_dir('app', s)}/meta.json", m)
    return s

fresh = session("fresh, nothing yet", 0.1)
work = session("old but unmerged work", 30, commit=True)
old = session("old and empty", 10)
merged = session("merged yesterday", 1, merged=True)
for rid, status, days in (("r0000001", "running", 5), ("r0000002", "done", 0.2), ("r0000003", "done", 3)):
    A.write_json(A.run_path(rid), {"run": rid, "project": "app", "session": fresh, "status": status, "ahead": 0,
                                   "started": ago(days), "ended": None, "mode": "headless", "prompt": "task " + rid})
A.run_is_stale = lambda r: False

print("--- sessions: current only, -a for all")
A.cmd_sessions(ns(name="app", json=False, all=False))
rows, hidden = A.session_rows("app")
print("shown:", sorted(r["title"] for r in rows), "| hidden:", hidden)
print("all:", len(A.session_rows("app", True)[0]))
print("--- runs: running and the last 24 hours")
print([r["run"] for r in A.run_rows("app")[0]], "hidden", A.run_rows("app")[1], "| all:", len(A.run_rows("app", True)[0]))

print("--- picker: Enter = a new session, a = all")
sys.stdin = types.SimpleNamespace(isatty=lambda: True)
answers = []
builtins.input = lambda prompt="": answers.pop(0)
def pick(*ans):
    answers[:] = list(ans)
    a = ns(name="app", session=None, continue_=False, new=False, title=None)
    try:
        return A.choose_session(a, cfg, "shell")
    except SystemExit as e:
        return f"exit {e.code}"
before = len(os.listdir(f"{A.STATE}/app/sessions"))
s = pick("")
print("Enter made a new session:", s not in (fresh, work, old, merged), len(os.listdir(f"{A.STATE}/app/sessions")) == before + 1)
print("a, then the merged one:", pick("a", str([r["session"] for r in A.session_rows("app", True)[0]].index(merged) + 1)) == merged)
print("nonsense:", pick("zz"))

print("--- the UI's model and keys")
ui = A.SkyardUI("laptop")
ui.refresh()
print("projects:", ui.data["projects"], "| sessions:", len(ui.data["sessions"]), "hidden", ui.hidden["sessions"])
calls = []
ui.interactive = lambda *a: calls.append(("interactive",) + a)
ui.quiet = lambda *a, title=None: calls.append(("quiet",) + a)
ui.pager = lambda lines, title: calls.append(("pager", title))
ui.ask = lambda prompt, single=False: "y" if single else "Better title"
ui.handle("\t"); print("focus:", ui.pane())
sel = ui.selected()["session"]
for k in ("\n", "e", "s", "d", "n", "c", "m", "P", "t", "x"):
    ui.handle(k)
for c in calls:
    print(" ", c[0], " ".join(c[1:]).replace(sel, "<sel>"))
calls.clear()
ui.handle("\t"); print("focus:", ui.pane()); ui.handle("\n"); ui.handle("K")
ui.handle("\t"); print("focus:", ui.pane()); print("apps empty, keys do nothing:", ui.handle("R"), calls[-1][0])
ui.handle("a"); print("all:", ui.show_all, len(ui.data["sessions"]))
ui.focus = 0; ui.handle("?"); print("help:", calls[-1])
print("details:", ui.details()[0])
ui.focus = 1; print("session details:", ui.details()[0].split()[0], "| row:", ui.row_text("sessions", ui.selected())[:8] == ui.selected()["session"])
print("quit:", ui.handle("q"))
