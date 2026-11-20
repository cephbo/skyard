# skyard 0.17: session titles (--title, automatic from the first message to pi, skyard title)
exec(open(__import__("os").path.join(__import__("os").path.dirname(__import__("os").path.abspath(__import__("sys").argv[0])), "test_deploy.py")).read().split("# --- 1. manifest validation")[0])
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

def pi_writes(*messages, link=False):
    """Instead of pi: write a session file like pi's, with these user messages."""
    def fake(box, argv, env=None):
        d = f"{A.sess_dir('app', box['session'])}/pi/sessions/--workspace--"
        os.makedirs(d, exist_ok=True)
        lines = [json.dumps({"type": "session", "id": "x"})]
        for m in messages:
            lines.append(json.dumps({"type": "message", "message": {"role": "user", "content": [{"type": "text", "text": m}]}}))
            lines.append(json.dumps({"type": "message", "message": {"role": "assistant", "content": [{"type": "text", "text": "ok"}]}}))
        if link:
            open(f"{R}/elsewhere.jsonl", "w").write("\n".join(lines))
            os.symlink(f"{R}/elsewhere.jsonl", f"{d}/2026-11-20.jsonl")
        else:
            open(f"{d}/2026-11-20.jsonl", "w").write("\n".join(lines))
        return 0
    A.exec_in_session = fake

def run(**kw):
    args = dict(name="app", prompt=None, continue_=False, session=None, model=None, allow_stale=False,
                share=False, json=False, title=None)
    args.update(kw)
    A.cmd_run(ns(**args))
    return A.require_session("app", args["session"] or captured["session"])

print("--- interactive, no title: placeholder, then the first message to pi")
captured = {}
real_create = A.create_session
def spy(*a, **k):
    s, m = real_create(*a, **k); captured.update(session=s, title=m["title"], auto=m["title_auto"]); return s, m
A.create_session = spy
pi_writes("/model deepseek", "Redesign the login page:\nkeep the colors", "second message")
m = run()
print("placeholder:", captured["title"][:20], "| auto:", captured["auto"], "| has a date:", captured["title"][20:24].isdigit())
print("after the run:", m["title"], "| auto:", m["title_auto"])
pi_writes("something else")
m = run(session=m["session"]); print("resumed, title kept:", m["title"])

print("--- --title wins, also on resume")
pi_writes("fix the csv export")
m = run(title="  CSV export   bug "); print("given:", repr(m["title"]), "| auto:", m["title_auto"])
m = run(session=m["session"], title="CSV export, part 2"); print("renamed on resume:", m["title"])

print("--- a long message is shortened; a symlinked session file is ignored")
pi_writes("x" * 100)
print(len(run()["title"]), "chars")
pi_writes("from a link", link=True)
print("symlink:", run()["title"][:19])

print("--- headless: the task's first line")
s, meta = A.create_session("app", A.load_config("app"), A.clean_title("Add a dark mode\nwith a toggle"))
print(meta["title"], meta["title_auto"])

print("--- by hand (--new): placeholder, then the first commit")
A.exec_in_session = lambda box, argv, env=None: 0
real_leave = A.leave_session
def leave_with_commit(box, report=False):
    ws = A.ws_dir("app", box["session"])
    sh("echo b > b.txt && git -c safe.directory='*' add b.txt && git -c safe.directory='*' -c user.name=c -c user.email=c@c commit -qm 'Add b for the importer'", ws)
    return real_leave(box, report)
A.leave_session = leave_with_commit
A.cmd_shell(ns(name="app", session=None, continue_=False, new=True, share=False, no_tmux=True,
               workstation="laptop", title=None))
print("after:", A.require_session("app", captured["session"])["title"])
A.leave_session = real_leave

print("--- legacy title 'interactive session' counts as a placeholder")
s, meta = A.create_session("app", A.load_config("app"), "interactive session")
meta.pop("title_auto"); A.write_json(f"{A.sess_dir('app', s)}/meta.json", meta)
pi_writes("Old session gets a name")
print(run(session=s)["title"])

print("--- skyard title")
A.cmd_title(ns(name="app", session=s, title=["Better", "name"]))
print(A.require_session("app", s)["title"], A.require_session("app", s)["title_auto"])
try:
    A.cmd_title(ns(name="app", session=s, title=["   "]))
except SystemExit as e:
    print("empty refused", e.code)

print("--- lists show the start date with the year")
items = list(A.completion_items("sessions", "app"))
print("completion:", items[0][1][:4].isdigit() and items[0][1][4] == "-" and ":" in items[0][1][:17])
A.cmd_sessions(ns(name="app", json=False))
