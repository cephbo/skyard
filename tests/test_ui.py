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
print("projects:", ui.data("projects"), "| sessions:", len(ui.data("sessions")), "hidden", ui.hidden["sessions"])
calls = []
ui.interactive = lambda *a: calls.append(("tty",) + a)
ui.run_bg = lambda *a: calls.append(("bg",) + a)
ui.confirm = lambda q: True
ui.ask = lambda prompt, value="": "Better title"
ui.copy = lambda text, cmd: calls.append(("copy", text))
picks = []
ui.menu = lambda title, acts, lines=None, glob=False: (calls.append(("menu", title, " ".join(a["key"] for a in acts))), next((a for a in acts if a["key"] in picks), None))[1]
ui.handle("2"); print("focus:", ui.pane())
sel = ui.selected()["session"]
print("runs follow the session:", [r["run"] for r in ui.data("runs")] == [r["run"] for r in reversed(A.session_runs("app", sel))])
ui.compose_task = lambda argv: "Do the thing"
for k in (" ", "i", "I", "p", "e", "E", "s", "S", "N", "t", "T", "r", "d", "y", "j", "k", "h", "l", "x", "w"):
    ui.handle(k)
for k in ("i", "I", "p", "e", "E", "s", "S"):
    picks[:] = [k]; ui.handle("n")
picks[:] = ["m"]; ui.handle("m")
picks[:] = ["r"]; ui.handle("m")
picks[:] = ["d"]; ui.handle("D")
for c in calls:
    print(" ", c[0], " ".join(c[1:]).replace(sel, "<sel>"))
print("bar:", [a["bar"] for a in ui.actions() if a["bar"]])
kb = ui.keybindings_rows()
print("keybindings:", [r[1] for r in kb if r[0] == "head"], "| local:", sum(1 for r in kb if r[0] == "key" and r[4]),
      "| global:", len(A.UI_GLOBAL), "| a:", next(r[2] for r in kb if r[0] == "key" and r[1] == "a"))
print("? menu:"); [print("  ", k, "|", d, "|", c.replace(sel, "<sel>")) for k, d, c in ui.menu_lines()]
calls.clear()
ui.handle("KEY_DOWN"); print("moved, runs of:", ui.selected("sessions")["session"] != sel)
ui.handle("3"); print("focus:", ui.pane(), "| keys:", [a["key"] for a in ui.actions()])
ui.handle("4"); print("focus:", ui.pane(), "| no deployments:", ui.actions())
ui.handle("KEY_LEFT"); print("left:", ui.pane()); ui.handle("KEY_RIGHT"); print("right:", ui.pane())
ui.handle("\n"); print("enter -> main:", ui.in_main); ui.handle("KEY_LEFT"); print("left leaves main:", ui.in_main, ui.pane())
ui.handle("2"); ui.handle("]"); print("tab:", ui.view_key()[2], "| cmd:", ui.view_cmd(ui.view_key())[0][0]); ui.handle("["); print("tab:", ui.view_key()[2])
print("overview:", ui.main_lines()[0].split()[0])
ui.handle("+"); print("max:", ui.maximised); ui.handle("\x1b"); print("max:", ui.maximised)
ui.ask = lambda prompt, value="": "unmerged"
ui.handle("/"); print("filter:", [r["title"] for r in ui.data("sessions")])
ui.handle("\x1b"); print("cleared:", len(ui.data("sessions")))
ui.handle("a"); print("all:", ui.show_all, len(ui.data("sessions")))
ui.handle("\x12"); print("ctrl+r refreshed:", ui.loaded > 0)
ui.handle("1"); print("project overview:", ui.main_lines()[0], "| keys:", [a["key"] for a in ui.actions()])
calls.clear(); ui.handle(" "); ui.handle("p"); print("projects: space and p start new sessions:", calls)
ui.ask = lambda prompt, value="": "app2"
ui.handle("r"); print("rename project:", calls[-1])
import tempfile
print("--- p: a prompt written in Neovim")
fake = tempfile.mkdtemp(prefix="fakenvim-"); os.chmod(fake, 0o755)
open(f"{fake}/nvim", "w").write('#!/bin/sh\nf="$2"; { printf "Fix the login bug\\n\\nand add a test\\n"; cat "$f"; } > "$f.new" && mv "$f.new" "$f"\n')
os.chmod(f"{fake}/nvim", 0o755); os.environ["PATH"] = fake + ":" + os.environ["PATH"]; os.environ["SUDO_USER"] = "nobody"
import types
A.curses_stub = types.SimpleNamespace(def_prog_mode=lambda: None, endwin=lambda: None, reset_prog_mode=lambda: None)
sys.modules["curses"] = A.curses_stub
calls.clear(); ui.handle("2")
real = A.SkyardUI.compose_task
del ui.compose_task
print("task text:", repr(real(ui, ["run", "app"])))
ui.compose_task = lambda argv: "Do the thing"
ui.handle("p"); picks[:] = ["p"]; ui.handle("n")
for c in calls: print(" ", c[0], " ".join(c[1:]).replace(ui.selected()["session"], "<sel>"))
open(f"{fake}/nvim", "w").write('#!/bin/sh\nexit 0\n')
print("unchanged (:q!) cancels:", real(ui, ["run", "app"]), "|", ui.cmdlog[-1]["lines"])
open(f"{fake}/nvim", "w").write('#!/bin/sh\nln -sf /etc/shadow "$2.x"; mv -f "$2.x" "$2"\n')
print("symlink refused:", real(ui, ["run", "app"]), "|", ui.cmdlog[-2]["lines"])
del sys.modules["curses"]

print("--- deployments: o opens through the workstation wrapper")
A.UI_OPEN_DIR = f"{R}/ui-open"
ui.rows["deployments"] = [{"deployment": "staging", "state": "running", "url": "https://staging.app.example", "commit": "abc",
                           "services": "1/1 running", "runtime": "runsc", "updated": "-", "last_job": None}]
ui.focus = 3; ui.cur["deployments"] = 0
print("row:", ui.row_text("deployments", ui.selected()))
print("keys:", [a["key"] for a in ui.actions()], "| D:", [a["key"] + " " + " ".join(ui.shown(a["argv"])) for a in ui.actions()[0]["items"]])
ui.handle("o"); print("open request:", A.take_open_requests("laptop"), "| log:", ui.cmdlog[-1]["cmd"])
ui.ws = None; ui.handle("o"); print("no wrapper, copied:", calls[-1])
print("tabs:", [ (ui.handle("]"), ui.view_cmd(ui.view_key())[0])[1] for _ in range(3)])
print("quit:", ui.handle("q"))

print("--- background commands go to the command log, one at a time")
ui2 = A.SkyardUI()
A_self = A.self_cmd
A.self_cmd = lambda *a: ["sh", "-c", f"echo running {a[0]}; [ {a[0]} = fail ] && exit 3; exit 0"]
ui2.run_bg("merge", "app", "x"); ui2.run_bg("fail")
import time as T
for _ in range(50):
    if not ui2.busy(): break
    T.sleep(0.1)
for e in ui2.cmdlog: print(" ", e["state"], e["cmd"], e["lines"])
A.self_cmd = A_self
