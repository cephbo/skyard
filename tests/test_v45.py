# skyard 0.45: approval code binding, MCP request ownership and attempt limit
exec(open(__import__("os").path.join(__import__("os").path.dirname(__import__("os").path.abspath(__import__("sys").argv[0])), "test_deploy.py")).read().split("# --- 1. manifest validation")[0])
import http.server, threading, base64, time as realtime, datetime as dt, io, contextlib

A.APPROVALS_DIR = f"{A.STATE}/approvals"
PUSHES = []
class H(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        PUSHES.append(self.headers["Title"])
        self.send_response(200); self.end_headers()
    def log_message(self, *a): pass
srv = http.server.HTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
open(f"{A.ETC}/secrets/ntfy.env", "w").write("NTFY_TOKEN=tk_test\n")
conf({"approvals.ntfy_url": f"http://127.0.0.1:{srv.server_port}", "secrets.ntfy": f"{A.ETC}/secrets/ntfy.env",
      "secrets.totp": f"{A.ETC}/secrets/totp.json"})
class Clock:
    t = realtime.time()
    def time(self): return self.t
    sleep = staticmethod(realtime.sleep); monotonic = staticmethod(realtime.monotonic)
clock = Clock(); A.time = clock
secret = base64.b32encode(os.urandom(20)).decode().rstrip("=")
A.write_json(f"{A.ETC}/secrets/totp.json", {"secret": secret})
def code():
    return A.totp(secret, int(clock.t // 30))

src = f"{R}/src"; os.makedirs(src)
sh("git init -q -b main && git config user.name t && git config user.email t@t && echo a > a.txt && git add -A && git commit -qm init", src)
A.cmd_init(ns(name="app", source=src, branch=None))

def out(fn, *a):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        try:
            fn(*a)
        except SystemExit as e:
            return f"exit {e.code}: " + buf.getvalue().strip()
    return buf.getvalue().strip()

def as_mcp(fn, *a):
    old = os.environ.get("SKYARD_ACTOR")
    os.environ["SKYARD_ACTOR"] = "mcp"
    try:
        return out(fn, *a)
    finally:
        if old is None: os.environ.pop("SKYARD_ACTOR", None)
        else: os.environ["SKYARD_ACTOR"] = old

def request(key, value, by="mcp"):
    if by == "mcp":
        r = as_mcp(A.cmd_request, ns(command=["config", "app", "set", key, value], json=False))
    else:
        r = out(A.cmd_request, ns(command=["config", "app", "set", key, value], json=False))
    r = [x for x in A.all_requests() if x["status"] in ("pending", "queued")][-1]
    return r["id"]

def state():
    return A.read_json(A.otp_state_path(), {"last_step": 0, "failures": 0, "locked": False})

def waiting():
    return [(r["id"], r["status"]) for r in A.all_requests() if r["status"] in ("pending", "queued")]

print("--- request made by mcp is audited as mcp")
aid = request("agent.model", "openai/gpt-x")
print("audit actor:", [json.loads(l)["actor"] for l in open(A.AUDIT_LOG) if json.loads(l).get("action") == "request"][-1],
      "| requested_by:", A.read_request(aid)["requested_by"])
# leave nothing waiting for the next scenario
out(A.cmd_reject, ns(request=aid))

print("--- swap attack: reject A, approve B with A's code")
clock.t += 30
a_id = request("agent.model", "openai/gpt-a")
b_id = request("agent.model", "openai/gpt-b")
the_code = code()
print("A active, B queued:", waiting() == [(a_id, "pending"), (b_id, "pending")])
print("reject A:", as_mcp(A.cmd_reject, ns(request=a_id))[:30])
print("B now active:", waiting() == [(b_id, "pending")])
before = state()
msg = as_mcp(A.cmd_approve, ns(request=b_id, code=the_code, wait=False, json=False))
print("A's code refused:", "already used" in msg, "| no failure counted:", state().get("failures", 0) == before.get("failures", 0))
print("still pending:", waiting() == [(b_id, "pending")])
clock.t += 30
print("next code works:", as_mcp(A.cmd_approve, ns(request=b_id, code=code(), wait=False, json=False))[:20],
      "| model:", A.load_config("app")["model"])

print("--- expiry and superseding close the step too")
clock.t += 30
a_id = request("agent.model", "openai/gpt-exp")
the_code = code()
real_now = A.utcnow
A.utcnow = lambda: real_now() + dt.timedelta(minutes=20)
out(A.queue_advance, A.load_config())
A.utcnow = real_now
b_id = request("agent.model", "openai/gpt-exp2")
msg = as_mcp(A.cmd_approve, ns(request=b_id, code=the_code, wait=False, json=False))
print("expired A's code refused:", "already used" in msg, "| B pending:", waiting() == [(b_id, "pending")])
clock.t += 30
out(A.cmd_reject, ns(request=b_id))
clock.t += 30
# supersede: two prod requests need a project with prod env and staging state
A.write_env(A.env_path("app", "prod"), {})
commit = A.git(A.gitdir("app"), "rev-parse", "main").stdout.strip()
out(A.request_prod, ns(json=False), "app", "rel1", commit, {}, "deploy")
p1 = [r["id"] for r in A.all_requests() if r["status"] == "pending"][0]
p1_code = code()
out(A.request_prod, ns(json=False), "app", "rel2", commit, {}, "deploy")
p2 = [r["id"] for r in A.all_requests() if r["status"] == "pending"][0]
msg = as_mcp(A.cmd_approve, ns(request=p2, code=p1_code, wait=False, json=False))
print("superseded P1's code refused:", "already used" in msg, "| P2:", A.read_request(p2)["status"])

print("--- mcp may only approve or reject its own requests")
clock.t += 30
foreign = request("agent.model", "openai/gpt-foreign", by="root")
msg = as_mcp(A.cmd_approve, ns(request=foreign, code=code(), wait=False, json=False))
print("foreign approve:", "approve or reject this one in ntfy or on the host" in msg)
msg = as_mcp(A.cmd_reject, ns(request=foreign))
print("foreign reject:", "approve or reject this one in ntfy or on the host" in msg)
own = request("agent.model", "openai/gpt-own")
print("reject foreign's id as mcp still refused even with own active:",
      "approve or reject this one in ntfy or on the host" in as_mcp(A.cmd_reject, ns(request=foreign)))
# clean up both as host (reject active and waiting via root)
print("host rejects active:", out(A.cmd_reject, ns(request=own))[:20], "| then foreign:", out(A.cmd_reject, ns(request=foreign))[:20])

print("--- attempt limit: mcp refused after 3 failures, host can still approve")
clock.t += 30
m_id = request("agent.model", "openai/gpt-limit")
good = code()
for _ in range(3):
    as_mcp(A.cmd_approve, ns(request=m_id, code="000000", wait=False, json=False))
print("failures:", state()["failures"])
msgs = []
for _ in range(2):
    msgs.append(as_mcp(A.cmd_approve, ns(request=m_id, code=good, wait=False, json=False)))
print("refused without checking code:", all("too many wrong codes" in m for m in msgs),
      "| failures unchanged:", state()["failures"] == 3,
      "| code not spent:", state()["last_step"] != int(clock.t // 30))
print("host approves with the same code:", out(A.cmd_approve, ns(request=m_id, code=good, wait=False, json=False))[:20],
      "| model:", A.load_config("app")["model"])
