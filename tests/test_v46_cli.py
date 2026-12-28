# skyard 0.46: JSON output for projects, request and requests <id>
exec(open(__import__("os").path.join(__import__("os").path.dirname(__import__("os").path.abspath(__import__("sys").argv[0])), "test_deploy.py")).read().split("# --- 1. manifest validation")[0])
import http.server, threading, io, contextlib
A.APPROVALS_DIR = f"{A.STATE}/approvals"
class H(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(200); self.end_headers()
    def log_message(self, *a): pass
srv = http.server.HTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
open(f"{A.ETC}/secrets/ntfy.env", "w").write("NTFY_TOKEN=tk_test\n")
conf({"approvals.ntfy_url": f"http://127.0.0.1:{srv.server_port}", "secrets.ntfy": f"{A.ETC}/secrets/ntfy.env"})

def out(fn, *a):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        fn(*a)
    return buf.getvalue()

src = f"{R}/src"; os.makedirs(src)
sh("git init -q -b main && git config user.name t && git config user.email t@t && echo a > a.txt && git add -A && git commit -qm init", src)
A.cmd_init(ns(name="app", source=src, branch=None))
A.cmd_init(ns(name="shop", source=src, branch=None))
A.cmd_config(ns(name="app", action="set", key="agent.model", value="openai/gpt-x", json=False))

print("--- projects --json")
rows = json.loads(out(A.cmd_projects, ns(json=True)))
print(rows)
assert [r["name"] for r in rows] == ["app", "shop"]
assert rows[0] == {"name": "app", "branch": "main", "model": "openai/gpt-x"}
assert set(rows[0]) == {"name", "branch", "model"}

print("--- request --json before the command")
p, _ = A.build_parser()
a = p.parse_args(["request", "--json", "config", "app", "set", "agent.model", "openai/gpt-y"])
assert a.json is True and a.command == ["config", "app", "set", "agent.model", "openai/gpt-y"]
a = p.parse_args(["requests", "abc123", "--json"])
assert a.request == "abc123" and a.json is True
assert p.parse_args(["projects", "--json"]).json is True

txt = out(A.cmd_request, ns(command=["config", "app", "set", "agent.model", "openai/gpt-y"], json=True))
data = json.loads(txt)
assert set(data) == {"request", "status", "waiting_ahead", "expires", "title", "display"}
assert data["display"] == "config app set agent.model openai/gpt-y"
assert data["title"] == "Run: skyard config app set agent.model openai/gpt-y"
rid = data["request"]
print("request:", data)

print("--- requests <id>: any state, no body")
r = json.loads(out(A.cmd_requests, ns(request=rid, json=True)))
assert set(r) == {"id", "title", "status", "display", "deploy", "exit_code", "result", "expires"}
assert r["id"] == rid and r["status"] == "pending" and r["display"] == "config app set agent.model openai/gpt-y"
assert "body" not in r
txt = out(A.cmd_requests, ns(request=rid, json=False))
assert rid in txt and "pending" in txt and "wants to run" not in txt
A.cmd_reject(ns(request=rid))
r = json.loads(out(A.cmd_requests, ns(request=rid, json=True)))
assert r["status"] == "rejected"
rec = A.read_request(rid)
rec.update({"status": "done", "result": "done output", "exit_code": 0, "deploy": "abcd1234", "expires": "2030-01-01T00:00:00+00:00"})
A.write_json(A.approval_path(rid), rec)
r = json.loads(out(A.cmd_requests, ns(request=rid, json=True)))
assert r["status"] == "done" and r["result"] == "done output" and r["exit_code"] == 0 and r["deploy"] == "abcd1234"
txt = out(A.cmd_requests, ns(request=rid, json=False))
assert "done output" in txt and "abcd1234" in txt

print("--- requests --json stays the queue list")
print(out(A.cmd_requests, ns(json=True)).strip())
print("--- completion includes the new flags")
cmds = {c["name"]: c for c in A.completion_model()}
assert "--json" in [o for f in cmds["projects"]["flags"] for o in f["opts"]]
assert "--json" in [o for f in cmds["request"]["flags"] for o in f["opts"]]
assert any(p["dest"] == "request" and p["optional"] for p in cmds["requests"]["pos"])
print("cli cases ok")
