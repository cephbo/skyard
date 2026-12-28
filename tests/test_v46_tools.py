# skyard 0.46: MCP tool table, argument validation, argv builders, gate coverage and shaping
import importlib.machinery, importlib.util, json, os, re, sys

HERE = os.path.dirname(os.path.abspath(sys.argv[0]))
def load(name, path):
    spec = importlib.util.spec_from_loader(name, importlib.machinery.SourceFileLoader(name, path))
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    return mod
T = load("mcp_tools", os.path.join(HERE, "..", "lib", "skyard", "mcp_tools.py"))
G = load("skyard_gate", os.path.join(HERE, "..", "bin", "skyard-gate"))

def raises(fn, needle=None):
    try:
        fn()
    except T.ToolError as e:
        if needle: assert needle in str(e), f"{needle!r} not in {e}"
        return
    raise AssertionError("expected ToolError")

print("--- schemas")
specs = T.tool_specs()
assert len(specs) == len(T.TOOLS) == 26
assert [s["name"] for s in specs] == list(T.TOOLS)
for s in specs:
    sch = s["inputSchema"]
    assert sch["type"] == "object" and sch["additionalProperties"] is False
    assert "oneOf" not in json.dumps(sch) and "anyOf" not in json.dumps(sch)
    for k, p in sch["properties"].items():
        assert p["type"] in ("string", "integer", "boolean"), (s["name"], k)
    assert isinstance(sch["required"], list)
# readOnlyHint only for tools without side effects
hinted = {s["name"] for s in specs if s.get("annotations", {}).get("readOnlyHint")}
assert hinted == {"sessions", "status", "logs", "backups", "audit", "inspect"}, hinted
for name in ("overview", "requests", "diff", "log", "branches", "runs", "doctor", "costs",
             "run", "deploy", "approve", "reject", "request_change", "request_admin"):
    assert name not in hinted

print("--- every tool, action and option builds a gate-accepted argv")
SAMPLES = {
    "sessions": [{"project": "app"}, {"project": "app", "all": True}],
    "runs": [{}, {"project": "app"}, {"project": "app", "all": True, "kind": "deploy"}]
             + [{"kind": k} for k in T.RUN_KINDS],
    "status": [{"ref": "abcdef12-1"}, {"ref": "abc"}, {"project": "app", "target": "staging"},
               {"project": "app", "target": "prod", "deploy_job": True},
               {"project": "app", "target": "abcdef12"}, {"project": "app", "target": "preview-abcdef12"}],
    "logs": [{"ref": "abcdef12", "tail": 50}, {"project": "app", "target": "staging"},
             {"project": "app", "target": "prod", "tail": 500, "service": "web", "deploy_job": True}],
    "diff": [{"project": "app", "session": "abcdef12"}, {"project": "app", "session": "abc", "patch": True}],
    "log": [{"project": "app"}, {"project": "app", "session": "abcdef12", "limit": 100, "all_commits": True}],
    "branches": [{"project": "app"}], "backups": [{"project": "app"}],
    "costs": [{}, {"project": "app", "days": 7}],
    "audit": [{}, {"project": "app", "limit": 100}],
    "doctor": [{}, {"fix": True}],
    "inspect": [{"project": "app", "what": w} for w in ("config", "databases", "env_check", "env_inherit")]
               + [{"project": "app", "what": "env_names", "environment": e} for e in ("staging", "prod")]
               + [{"project": "app", "what": "auth_users", "environment": "prod"}],
    "run": [{"project": "app", "prompt": "do it"}, {"project": "app", "prompt": "more", "session": "abcdef12",
             "title": "a title", "model": "vendor/model", "allow_stale": True},
            {"project": "app", "prompt": "again", "continue_latest": True}],
    "session_action": [{"project": "app", "action": "test", "session": "abcdef12"},
                       {"project": "app", "action": "fix", "session": "abcdef12"},
                       {"project": "app", "action": "rebase", "session": "abcdef12",
                        "model": "vendor/model", "allow_stale": True},
                       {"project": "app", "action": "sync"},
                       {"project": "app", "action": "sync", "session": "abcdef12"},
                       {"project": "app", "action": "set_title", "session": "abcdef12", "title": "new"}],
    "maintain": [{"project": "app"}],
    "deploy_setup": [{"project": "app"}, {"project": "app", "refresh": True, "model": "vendor/model"}],
    "stop": [{"ref": "abcdef12"}, {"project": "app", "target": "staging"}, {"project": "app", "target": "prod"}],
    "deploy": [{"project": "app", "target": "staging"}, {"project": "app", "target": "prod"},
               {"project": "app", "target": "abcdef12"}],
    "rollback": [{"project": "app", "target": "staging"}, {"project": "app", "target": "prod"},
                 {"project": "app", "target": "abcdef12"}],
    "remove_preview": [{"project": "app", "session": "abcdef12"}, {"project": "app", "session": "abc"}],
    "requests": [{}, {"id": "abcdef"}],
    "request_change": [
        {"action": "merge", "project": "app", "session": "abcdef12"},
        {"action": "merge", "project": "app", "session": "abcdef12", "skip_review": True, "skip_tests": True},
        {"action": "revert", "project": "app", "commit": "abcdef123456"},
        {"action": "drop", "project": "app", "session": "abcdef12"},
        {"action": "restore", "project": "app", "backup": "20261226-120000"}],
    "request_admin": [
        {"action": "init", "project": "newapp", "empty": True},
        {"action": "init", "project": "newapp", "url": "https://github.com/alice/newapp", "branch": "main"},
        {"action": "undeploy", "project": "app", "target": "staging"},
        {"action": "undeploy", "project": "app", "target": "prod", "purge": True},
        {"action": "redeploy", "project": "app", "target": "prod"},
        {"action": "config_set", "project": "app", "key": "agent.model", "value": "vendor/model"},
        {"action": "config_unset", "project": "app", "key": "agent.model"},
        {"action": "env_inherit", "project": "app", "value": "on"},
        {"action": "env_inherit", "project": "app", "value": "off"},
        {"action": "env_copy", "project": "app", "from_env": "prod", "to_env": "staging"},
        {"action": "rename", "project": "app", "new_name": "newapp"}],
    "approve": [{"request": "abcdef", "code": "123456"}, {"request": "abcdef", "code": "123 456"}],
    "reject": [{"request": "abcdef"}],
}
assert set(SAMPLES) == set(T.TOOLS) - {"overview"}

def gate_ok(argv):
    old_out, old_err = sys.stdout, sys.stderr
    import io
    sys.stdout, sys.stderr = io.StringIO(), io.StringIO()
    try:
        G.validate(list(argv), root=True)
    except SystemExit as e:
        raise AssertionError(f"gate refused {argv}: {sys.stderr.getvalue()} (exit {e.code})")
    finally:
        sys.stdout, sys.stderr = old_out, old_err

used_cmds, used_verbs, all_argv = set(), set(), []
for name, cases in SAMPLES.items():
    for args in cases:
        steps = T.plan_call(name, args)
        assert len(steps) == 1 and steps[0]["label"] == "main"
        argv, stdin = steps[0]["argv"], steps[0]["stdin"]
        gate_ok(argv)
        all_argv.append(argv)
        if argv[0] == "request":
            used_cmds.add("request"); used_verbs.add(argv[2])
        else:
            used_cmds.add(argv[0])
        if name == "run":
            assert stdin == args["prompt"]
            assert ["-p", "-"] == argv[argv.index("-p"):argv.index("-p") + 2]
            assert args["prompt"] not in argv

print("--- overview argv and coverage")
overview_argv = []
def stub(argv, stdin):
    overview_argv.append(argv)
    if argv[:2] == ["projects", "--json"]:
        return {"returncode": 0, "stdout": json.dumps([{"name": "app", "branch": "main", "model": "m"}])}
    if argv[:2] == ["deployments", "--json"] or argv[:2] == ["requests", "--json"]:
        return {"returncode": 0, "stdout": "[]"}
    if argv[0] == "sessions":
        return {"returncode": 0, "stdout": "[]"}
    return {"returncode": 1, "stderr": "unexpected"}
text, is_err = T.execute_tool("overview", {}, stub)
assert not is_err, text
for argv in overview_argv:
    gate_ok(argv)
assert overview_argv == [["projects", "--json"], ["deployments", "--json"], ["requests", "--json"],
                         ["sessions", "app", "--json"]]
used_cmds.update({"projects", "deployments", "requests", "sessions"})
assert set(G.FLAGS) - used_cmds == {"wait"}, set(G.FLAGS) - used_cmds
appr = re.search(r"APPROVABLE = \((.*?)\)", open(os.path.join(HERE, "..", "lib", "skyard", "approvals.py")).read(), re.S).group(1)
verbs = set(re.findall(r'"([a-z]+)"', appr))
assert verbs == used_verbs, (verbs, used_verbs)
print("commands:", len(used_cmds), "verbs:", len(verbs))

print("--- strict argument validation")
raises(lambda: T.validate_tool_call("sessions", {}), "missing required")
raises(lambda: T.validate_tool_call("sessions", {"project": "app", "extra": 1}), "unexpected")
raises(lambda: T.validate_tool_call("nope", {}), "unknown tool")
raises(lambda: T.validate_tool_call("sessions", []), "object")
raises(lambda: T.validate_tool_call("sessions", {"project": "Bad"}), "invalid value")
raises(lambda: T.validate_tool_call("sessions", {"project": "-app"}), "cannot start")
raises(lambda: T.validate_tool_call("sessions", {"project": "app\n"}), "control")
raises(lambda: T.validate_tool_call("sessions", {"project": 3}), "string")
raises(lambda: T.validate_tool_call("sessions", {"project": "app", "all": 1}), "boolean")
raises(lambda: T.validate_tool_call("logs", {"tail": 501}), "at most 500")
raises(lambda: T.validate_tool_call("logs", {"tail": True}), "integer")
raises(lambda: T.validate_tool_call("run", {"project": "app", "prompt": "x" * 100001}), "too long")
raises(lambda: T.validate_tool_call("run", {"project": "app", "prompt": "-dash"}), "cannot start")
raises(lambda: T.validate_tool_call("run", {"project": "app", "prompt": "   "}), "empty")
raises(lambda: T.validate_tool_call("run", {"project": "app", "prompt": "x", "title": "a\nb"}), "control")
# prompt may contain control characters (newlines/tabs)
assert T.plan_call("run", {"project": "app", "prompt": "line1\n\tline2"})[0]["stdin"] == "line1\n\tline2"
raises(lambda: T.validate_tool_call("status", {}), "either ref")
raises(lambda: T.validate_tool_call("status", {"ref": "abc", "project": "app", "target": "prod"}), "not both")
raises(lambda: T.validate_tool_call("status", {"ref": "abc", "deploy_job": True}), "goes with project")
raises(lambda: T.validate_tool_call("logs", {"ref": "abc", "service": "web"}), "service")
assert T.plan_call("logs", {"project": "app", "target": "staging", "deploy_job": True})
raises(lambda: T.validate_tool_call("inspect", {"project": "app", "what": "env_names"}), "needs environment")
raises(lambda: T.validate_tool_call("inspect", {"project": "app", "what": "config", "environment": "prod"}), "does not go")
raises(lambda: T.validate_tool_call("run", {"project": "app", "prompt": "x", "session": "abc", "continue_latest": True}), "not both")
raises(lambda: T.validate_tool_call("session_action", {"project": "app", "action": "test"}), "needs session")
raises(lambda: T.validate_tool_call("session_action", {"project": "app", "action": "set_title", "session": "abc"}), "needs title")
raises(lambda: T.validate_tool_call("session_action", {"project": "app", "action": "sync", "model": "m"}), "does not take")
raises(lambda: T.validate_tool_call("request_change", {"action": "merge", "project": "app"}), "needs session")
raises(lambda: T.validate_tool_call("request_change", {"action": "merge", "project": "app", "session": "abc", "commit": "abcdef1"}), "does not take")
raises(lambda: T.validate_tool_call("request_change", {"action": "revert", "project": "app"}), "needs commit")
raises(lambda: T.validate_tool_call("request_change", {"action": "restore", "project": "app", "backup": "x"}), "invalid value")
raises(lambda: T.validate_tool_call("request_admin", {"action": "init", "project": "new"}), "either empty=true or url")
raises(lambda: T.validate_tool_call("request_admin", {"action": "init", "project": "new", "empty": True, "url": "https://github.com/a/b"}), "either empty=true or url")
raises(lambda: T.validate_tool_call("request_admin", {"action": "init", "project": "new", "url": "https://gitlab.com/a/b"}), "invalid value")
raises(lambda: T.validate_tool_call("request_admin", {"action": "undeploy", "project": "a"}), "needs target")
raises(lambda: T.validate_tool_call("request_admin", {"action": "config_set", "project": "a", "key": "agent.model"}), "needs value")
raises(lambda: T.validate_tool_call("request_admin", {"action": "env_inherit", "project": "a", "value": "maybe"}), "on or off")
raises(lambda: T.validate_tool_call("request_admin", {"action": "env_copy", "project": "a", "from_env": "prod", "to_env": "prod"}), "must differ")
raises(lambda: T.validate_tool_call("request_admin", {"action": "rename", "project": "a"}), "needs new_name")
raises(lambda: T.validate_tool_call("approve", {"request": "abc", "code": "123456"}), "invalid value")
raises(lambda: T.validate_tool_call("approve", {"request": "abcdef"}), "missing required")
raises(lambda: T.validate_tool_call("approve", {"request": "abcdef", "code": "12345x"}), "invalid value")
raises(lambda: T.validate_tool_call("reject", {"request": "ABCDEF"}), "invalid value")
print("validation ok")

print("--- shaping: requests never include body; approve/request quote ID and command")
outputs = [{"label": "main", "returncode": 0, "stderr": "", "running": False, "busy": False,
            "stdout": json.dumps([{"id": "abcdef", "title": "Run: skyard x", "status": "pending",
                                   "display": "x", "body": "SECRET BODY", "project": "app"}])}]
text, err = T.shape_outputs("requests", {}, outputs)
assert not err and "SECRET BODY" not in text and "abcdef" in text
outputs[0]["stdout"] = json.dumps({"id": "abcdef", "title": "t", "status": "done", "display": "config app set x y",
                                   "result": "ok", "body": "SECRET BODY", "exit_code": 0})
text, err = T.shape_outputs("requests", {"id": "abcdef"}, outputs)
assert not err and "SECRET BODY" not in text and json.loads(text)["display"] == "config app set x y"
outputs[0]["stdout"] = json.dumps({"request": "abcdef", "status": "pending", "waiting_ahead": 0,
                                   "display": "merge app abcdef12", "title": "Run: skyard merge app abcdef12"})
text, err = T.shape_outputs("request_change", {"action": "merge", "project": "app", "session": "abcdef12"}, outputs)
obj = json.loads(text)
assert not err and obj["request"] == "abcdef" and obj["command"] == "merge app abcdef12"
outputs[0]["stdout"] = json.dumps({"request": "abcdef", "status": "approved", "exit_code": 0,
                                   "output": "ok", "display": "config app set x y", "title": "t"})
text, err = T.shape_outputs("approve", {"request": "abcdef", "code": "123456"}, outputs)
obj = json.loads(text)
assert not err and obj["request"] == "abcdef" and obj["command"] == "config app set x y" and obj["result"] == "ok"
# prod approve returns request + deploy run
outputs[0]["stdout"] = json.dumps({"request": "abcdef", "status": "approved", "title": "Prod deploy: app",
                                   "display": None, "run": "abcd1234", "project": "app", "instance": "prod"})
obj = json.loads(T.shape_outputs("approve", {"request": "abcdef", "code": "123456"}, outputs)[0])
assert obj["request"] == "abcdef" and obj["run"] == "abcd1234" and obj["command"] == "Prod deploy: app"

print("--- shaping: limits, truncation, budgets")
def out_json(data, tool="sessions", args=None, rc=0, stderr=""):
    return T.shape_outputs(tool, args or {}, [{"label": "main", "returncode": rc, "stderr": stderr,
                                               "stdout": json.dumps(data), "running": False, "busy": False}])
sessions31 = [{"session": f"{i:08x}", "title": f"s{i}", "merge": "no commits", "state": "-"} for i in range(31)]
text, err = out_json(sessions31, "sessions")
obj = json.loads(text)
assert not err and len(obj["sessions"]) == 30 and obj["omitted"] == 1
assert obj["sessions"][0]["session"] == "00000000"
runs31 = [{"run": f"{i:08x}-1", "session": f"{i:08x}", "status": "done", "prompt": "P" * 1000,
           "message": "M" * 5000, "started": "2026-01-01T00:00:00+00:00"} for i in range(31)]
text, err = out_json(runs31, "runs")
obj = json.loads(text)
assert len(obj["runs"]) == 30 and obj["omitted"] == 1 and len(text) <= T.TEXT_BUDGET
assert "truncated" in obj["runs"][0]["message"]
audit31 = [{"ts": f"t{i}", "action": "a", "prompt": "P" * 2000} for i in range(31)]
text, err = out_json(audit31, "audit")
obj = json.loads(text)
assert len(obj["entries"]) == 30 and obj["omitted"] == 1 and obj["entries"][0]["ts"] == "t1"
assert len(text) <= T.TEXT_BUDGET
# non-JSON budgets: logs keeps the tail, diff keeps the head, with a truncation marker
long_logs = "BEGIN" + "x" * 20000 + "END"
outputs = [{"label": "main", "returncode": 0, "stderr": "", "running": False, "busy": False, "stdout": long_logs}]
text, err = T.shape_outputs("logs", {"ref": "abcdef12"}, outputs)
assert not err and text.endswith("END") and text.startswith("[truncated:") and len(text) < T.TEXT_BUDGET + 200
outputs[0]["stdout"] = "HEADSTART" + "y" * 20000 + "TAILEND"
text, err = T.shape_outputs("diff", {"project": "app", "session": "abcdef12"}, outputs)
assert not err and text.startswith("HEADSTART") and "TAILEND" not in text and "[truncated:" in text
# failure carries CLI message and isError; still running/busy are normal messages
outputs = [{"label": "main", "returncode": 3, "stderr": "skyard: project 'bad' not found\n", "stdout": "",
            "running": False, "busy": False}]
text, err = T.shape_outputs("sessions", {"project": "bad"}, outputs)
assert err and "project 'bad' not found" in text
outputs = [{"label": "main", "returncode": None, "stderr": "", "stdout": "", "running": True, "busy": False}]
text, err = T.shape_outputs("run", {"project": "app", "prompt": "x"}, outputs)
assert not err and "Still running" in text and "status" in text
outputs = [{"label": "main", "returncode": None, "stderr": "", "stdout": "", "running": False, "busy": True}]
text, err = T.shape_outputs("sessions", {"project": "app"}, outputs)
assert err and "busy" in text
outputs[0] = {"label": "main", "returncode": 0, "stderr": "", "stdout": "{not json", "running": False, "busy": False}
text, err = T.shape_outputs("sessions", {"project": "app"}, outputs)
assert err and "invalid JSON" in text

print("--- overview tolerates a failing project and keeps sessions small")
def overview_stub(argv, stdin):
    if argv[0] == "projects":
        return {"returncode": 0, "stdout": json.dumps([{"name": "app", "branch": "main", "model": "m"},
                                                       {"name": "broken", "branch": "main", "model": "m"}])}
    if argv[0] == "deployments":
        return {"returncode": 0, "stdout": json.dumps([{"project": "app", "deployment": "prod", "state": "running",
                                                        "url": "https://app", "commit": "abc", "services": "1/1",
                                                        "runtime": "runsc", "extra": "drop"}])}
    if argv[0] == "requests":
        return {"returncode": 0, "stdout": json.dumps([{"id": "abcdef", "title": "t", "status": "pending",
                                                        "body": "SECRET BODY"}])}
    if argv[0] == "sessions" and argv[1] == "app":
        return {"returncode": 0, "stdout": json.dumps([{"session": "abcdef12", "title": "do it",
                                                        "merge": "+1 commit ✓ ready", "state": "open",
                                                        "extra": "drop", "last_run": "x"}])}
    return {"returncode": 3, "stderr": "skyard: project 'broken' broke\n", "stdout": ""}
text, err = T.execute_tool("overview", {}, overview_stub)
assert not err
obj = json.loads(text)
assert "SECRET BODY" not in text and "extra" not in text
app = next(p for p in obj["projects"] if p["name"] == "app")
broken = next(p for p in obj["projects"] if p["name"] == "broken")
assert set(app["sessions"][0]) == {"session", "title", "merge", "state"}
assert broken["sessions"] == [] and "broke" in broken["error"]
assert "extra" not in obj["deployments"][0]
print("all tool cases ok")
