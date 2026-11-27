# skyard 0.36: run kinds, costs in the UI, a history line for sessions that are gone
exec(open(__import__("os").path.join(__import__("os").path.dirname(__import__("os").path.abspath(__import__("sys").argv[0])), "test_devserver.py")).read().split('print("--- --dev-server without a dev_command")')[0])
import io, contextlib, json
def out(fn, *a):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        try:
            fn(*a)
        except SystemExit as e:
            print(f"exit {e.code}")
    return buf.getvalue()
def commit_in(session, fname):
    m = A.require_session("app", session)
    sh(f"echo x > {fname} && git add {fname} && git commit -qm 'add {fname}'", A.ws_dir("app", session))
    A.export_branch("app", session, m, A.load_config("app"))
def sess(title):
    return A.create_session("app", A.load_config("app"), title, auto_title=False)[0]

print("--- run kinds")
for r, want in [({"kind": "review"}, "review"), ({"kind": "deploy", "action": "rollback"}, "rollback"),
                ({"kind": "deploy", "task": "redeploy main"}, "redeploy"), ({"kind": "deploy"}, "deploy"),
                ({"mode": "interactive"}, "interactive"), ({}, "headless")]:
    print(" ", want, A.run_kind(r) == want)

print("--- the cost ledger, summed per project and session")
s1 = sess("costly work")
for i, (kind, cost) in enumerate([("headless", 0.5), ("review", 0.25), ("headless", 0.1)]):
    A.record_cost({"run": f"r{i}", "project": "app", "session": s1, "kind": kind, "ended": A.now(),
                   "usage": {"calls": 3, "cost": cost}})
A.record_cost({"run": "old", "project": "app", "session": s1, "kind": "headless",
               "ended": "2020-01-01T00:00:00+00:00", "usage": {"calls": 1, "cost": 9}})
A.record_cost({"run": "other", "project": "other", "session": "x", "kind": "headless", "ended": A.now(),
               "usage": {"calls": 1, "cost": 7}})
total, n, reviews = A.cost_sum("app", s1)
print("session:", round(total, 2), n, "reviews", reviews)
total, n, reviews = A.cost_sum("app", days=30)
print("project, 30 days:", round(total, 2), n)
print("money:", A.money(0), A.money(0.004), A.money(1.5))

print("--- dropping a session leaves a history line")
commit_in(s1, "a")
A.cmd_drop(ns(name="app", session=s1))
h = [json.loads(l) for l in open(A.history_path("app"))]
print("outcome:", h[-1]["outcome"], "| commits:", h[-1]["commits"], "| cost:", round(h[-1]["cost"], 2), "| title:", h[-1]["title"])
txt = out(A.cmd_sessions, ns(name="app", project=None, all=False, json=False))
print("not listed by default:", "costly" not in txt)
txt = out(A.cmd_sessions, ns(name="app", project=None, all=True, json=False))
print("listed with -a:", "costly" in txt and "dropped" in txt)

print("--- a merged session that's pruned leaves one too")
s2 = sess("merged and gone"); commit_in(s2, "b")
A.cmd_merge(ns(name="app", session=s2, skip_review=False))
m = A.read_json(f"{A.sess_dir('app', s2)}/meta.json")
m["last_used"] = "2020-01-01T00:00:00+00:00"
A.write_json(f"{A.sess_dir('app', s2)}/meta.json", m)
print(A.prune_sessions(["app"], False, False))
print("gone:", not os.path.exists(A.sess_dir("app", s2)))
h = [json.loads(l) for l in open(A.history_path("app"))]
print("outcome:", h[-1]["outcome"], h[-1]["title"])
print("choose_session never offers gone ones:", all(not r.get("history") for r in A.session_rows("app", True)[0]))

print("--- runs: KIND column and -k")
s3 = sess("kinds")
A.write_json(f"{A.RUNS_DIR}/k1.json", {"run": "k1", "project": "app", "session": s3, "status": "ok", "mode": "interactive",
                                   "started": A.now(), "task": "poke"})
A.write_json(f"{A.RUNS_DIR}/k2.json", {"run": "k2", "project": "app", "session": s3, "status": "ok", "mode": "headless",
                                   "started": A.now(), "task": "build"})
txt = out(A.cmd_runs, ns(name="app", project=None, all=True, json=False, kind=None))
print("KIND header:", "KIND" in txt.upper().split("\n")[0], "| interactive shown:", "interactive" in txt)
txt = out(A.cmd_runs, ns(name="app", project=None, all=True, json=False, kind="interactive"))
print("-k interactive:", "k1" in txt, "k2" not in txt)
js = json.loads(out(A.cmd_runs, ns(name="app", project=None, all=True, json=True, kind="headless")))
print("json has kind:", {r["kind"] for r in js})

print("--- the UI: history rows are read-only, costs show")
ui = A.SkyardUI("app")
ui.show_all = True
ui.refresh()
hist = [r for r in ui.rows["sessions"] if r.get("history")]
print("history rows in the UI with a:", len(hist))
print("no actions on them:", A.ui_actions(ui, "sessions", hist[0]) == [])
print("details:", any("outcome" in l for l in ui.details("sessions", hist[0])))
print("project costs line:", any(l.startswith("costs") for l in ui.details("projects", "app")))
