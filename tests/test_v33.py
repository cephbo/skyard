# skyard 0.33: model costs per run (from pi's session files), a ledger, skyard costs
exec(open(__import__("os").path.join(__import__("os").path.dirname(__import__("os").path.abspath(__import__("sys").argv[0])), "test_devserver.py")).read().split('print("--- --dev-server without a dev_command")')[0])
import io, contextlib
A.key_limit = lambda cfg: "$0.52 of $1.00 used"   # no network in tests
def out(fn, *a):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        try:
            fn(*a)
        except SystemExit as e:
            print(f"exit {e.code}")
    return buf.getvalue()

def ts(minutes_ago):
    return (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=minutes_ago)).isoformat()

def call(minutes_ago, cost, inp=1000, outp=200, cached=0, role="assistant"):
    return json.dumps({"type": "message", "id": f"m{minutes_ago}{cost}", "timestamp": ts(minutes_ago),
                       "message": {"role": role, "content": [{"type": "text", "text": "ok"}],
                                   "usage": {"input": inp, "output": outp, "cacheRead": cached, "cacheWrite": 0,
                                             "totalTokens": inp + outp, "cost": {"total": cost}}}})

print("--- a headless run's cost: the calls in its time window")
s = A.create_session("app", A.load_config("app"), "costly", auto_title=True)[0]
d = f"{A.sess_dir('app', s)}/pi/sessions/--workspace--"
os.makedirs(d, exist_ok=True)
with open(f"{d}/a.jsonl", "w") as f:
    f.write(call(90, 0.5) + "\n")                       # an earlier run: not this one
    f.write(call(5, 0.0123, 20000, 1500, 8000) + "\n")
    f.write(call(4, 0.0021, 3000, 400) + "\n")
    f.write(call(3, 0.9, role="user") + "\n")           # not a model call
    f.write('{"type":"message","timestamp":"' + ts(2) + '","message":{"role":"assistant","usage":{"input":-5,"output":"x","cost":{"total":1e15}}}}\n')
    f.write("not json\n")
rid = f"{s}-1"
rec = {"run": rid, "project": "app", "session": s, "mode": "headless", "branch": f"skyard/{s}", "model": "deepseek/x",
       "prompt": "do it", "status": "running", "started": ts(10), "ended": None, "exit_code": None, "ahead": None,
       "message": None, "resumed": False}
A.write_json(A.run_path(rid), rec)
m = A.require_session("app", s); m["last_run"] = rid; A.write_json(f"{A.sess_dir('app', s)}/meta.json", m)
_stale = A.run_is_stale; A.run_is_stale = lambda rec: False   # as if its worker were alive
print("while running:", [l for l in out(A.cmd_status, ns(run=rid, json=False)).splitlines() if l.startswith("cost")])
A.run_is_stale = _stale
A.notify = lambda cfg, payload, kind="run": (print("notification cost:", payload.get("cost")), (None, None))[1]
A.finish_run(rid, 0, False, "done")
r = A.load_run(rid)
print("usage:", r["usage"])
print("status:", [l for l in out(A.cmd_status, ns(run=rid, json=False)).splitlines() if l.startswith("cost")])
print("runs list:", [l for l in out(A.cmd_runs, ns(name="app", all=True, json=False, action=None)).splitlines() if "COST" in l or rid in l])

print("--- a review's cost comes from its own pi folder")
rv = f"{R}/review-pi/sessions/x"; os.makedirs(rv)
open(f"{rv}/r.jsonl", "w").write(call(1, 0.004, 9000, 300) + "\n")
print("review usage:", A.usage_totals(A.jsonl_files(f"{R}/review-pi/sessions")))
A.record_cost({"run": "abcd1234", "project": "app", "session": s, "kind": "review", "model": "z-ai/glm",
               "ended": ts(1), "usage": A.usage_totals(A.jsonl_files(f"{R}/review-pi/sessions"))})
A.record_cost({"run": "old", "project": "app", "session": s, "kind": None, "mode": "headless", "model": "x",
               "ended": ts(60 * 24 * 45), "usage": {"calls": 1, "cost": 3.0, "input": 1, "output": 1}})
A.record_cost({"run": "none", "project": "app", "session": s, "usage": {"calls": 0}})
print("ledger lines:", len(open(A.costs_log()).read().splitlines()), "| mode:", oct(os.stat(A.costs_log()).st_mode & 0o777))

print("--- skyard costs")
print(out(A.cmd_costs, ns(name=None, days=30, json=False)))
print("90 days:", json.loads(out(A.cmd_costs, ns(name="app", days=90, json=True)))["projects"][0]["total"])
print("gate allows costs:", '"costs":' in open(os.path.join(os.path.dirname(A.__file__), "skyard-gate")).read())
