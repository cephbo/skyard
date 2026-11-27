# skyard 0.10: approval queue, command requests, replies through ntfy
exec(open(__import__("os").path.join(__import__("os").path.dirname(__import__("os").path.abspath(__import__("sys").argv[0])), "test_deploy.py")).read().split("# --- 1. manifest validation")[0])
import http.server, threading, base64, time as realtime, datetime as dt

A.APPROVALS_DIR = f"{A.STATE}/approvals"
PUSHES = []
class H(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"])).decode()
        PUSHES.append({"title": self.headers["Title"], "tags": self.headers["Tags"], "body": body})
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
    clock.t += 31          # each code once: move to the next 30-second step
    return A.totp(secret, int(clock.t // 30))

src = f"{R}/src"; os.makedirs(src)
sh("git init -q -b main && git config user.name t && git config user.email t@t", src)
open(f"{src}/app.py", "w").write("1\n")
sh("git add -A && git commit -qm init", src)
A.cmd_init(ns(name="app", source=src, branch=None))
commit = A.git(A.gitdir("app"), "rev-parse", "main").stdout.strip()

def req(*argv):
    try:
        A.cmd_request(ns(command=list(argv), json=False))
    except SystemExit as e:
        print("  refused, exit", e.code)
def status():
    return [(r["id"], r["status"], r["title"]) for r in A.all_requests()]

print("--- validation")
req("init", "evil", "--from", "/srv/skyard/git/app.git")
req("init", "evil", "--from", "https://gitlab.com/x/y")
req("rm", "app")
req("otp-unlock")
req("env", "app", "staging", "set", "X")
req("config", "app", "set", "agent.memory", "lots")

print("--- two requests: the first is active, the second waits")
req("config", "app", "set", "agent.model", "openai/gpt-x")
req("init", "newapp", "--from", "https://github.com/cephbo/newapp")
print([s[1] for s in status()], "| pushes:", len(PUSHES), PUSHES[-1]["title"], "| tag:", PUSHES[-1]["tags"])
print("push shows the command:", "skyard config app set agent.model openai/gpt-x" in PUSHES[-1]["body"])
first, second = [s[0] for s in status()]
A.cmd_requests(ns(json=False))
try:
    A.cmd_approve(ns(request=second, code=code(), wait=False, json=False))
except SystemExit as e:
    print("approving the waiting one -> exit", e.code)

print("--- reply with the code in ntfy: approves the active request, the next one gets its push")
print("ignored:", A.handle_reply("hello there", A.load_config()))
print("reply:", A.handle_reply(code(), A.load_config()))
print("model now:", A.load_config("app")["model"])
print([s[1] for s in status()], "| last pushes:", [p["title"] for p in PUSHES[-2:]])
audit = [json.loads(l) for l in open(A.AUDIT_LOG)]
print("config change logged as requester:", [e["actor"] for e in audit if e["action"] == "config_set"][-1])

print("--- reply no: rejects the active one")
print("reply:", A.handle_reply("no", A.load_config()))
print([s[1] for s in status()], "|", PUSHES[-1]["title"])
print("wrong code with nothing waiting:", A.handle_reply(code(), A.load_config()))

print("--- prod requests of the same project replace each other")
A.write_env(A.env_path("app", "prod"), {})
A.request_prod(ns(json=False), "app", "rel1", commit, {}, "deploy")
A.request_prod(ns(json=False), "app", "rel2", commit, {}, "deploy")
print([s[1] for s in status() if s[2] == "Prod deploy: app"])

print("--- an active request expires; a waiting one comes up")
req("config", "app", "unset", "agent.model")
real_now = A.utcnow
A.utcnow = lambda: real_now() + dt.timedelta(minutes=20)
A.queue_advance(A.load_config())
print([s[1] for s in status()][-3:], "| pushes:", [p["title"] for p in PUSHES[-2:]])
A.utcnow = real_now

print("--- the listener: reads the stream, skips skyard's own pushes, acts on replies")
A.reject_request(None, "test")          # clear the active one
req("config", "app", "set", "agent.timeout_minutes", "77")
active = [r for r in A.all_requests() if r["status"] == "pending"][0]
reply = code()
STREAM = [{"event": "open", "id": "o1"},
          {"event": "message", "id": "m1", "message": "Run: skyard ...", "tags": ["rocket", "skyard"]},
          {"event": "keepalive", "id": "k1"},
          {"event": "message", "id": "m2", "message": f" {reply[:3]} {reply[3:]} "}]
SEEN = []
class S(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        SEEN.append((self.path, self.headers["Authorization"]))
        self.send_response(200); self.send_header("Content-Type", "application/x-ndjson"); self.end_headers()
        for ev in STREAM:
            self.wfile.write((json.dumps(ev) + "\n").encode()); self.wfile.flush()
    def do_POST(self): H.do_POST(self)
    def log_message(self, *a): pass
srv2 = http.server.HTTPServer(("127.0.0.1", 0), S); threading.Thread(target=srv2.serve_forever, daemon=True).start()
txt = open(A.GLOBAL_CONFIG).read().replace(f"127.0.0.1:{srv.server_port}", f"127.0.0.1:{srv2.server_port}")
open(A.GLOBAL_CONFIG, "w").write(txt)
class Stop(Exception): pass
def stop(_): raise Stop()
clock.sleep = staticmethod(stop)
try:
    A.cmd_approvals_listen(ns())
except Stop:
    pass
print("subscribed:", SEEN[0][0].split("?")[0], "| token:", SEEN[0][1])
print("approved via ntfy:", A.read_json(A.approval_path(active["id"]))["status"],
      "| approved_by:", A.read_json(A.approval_path(active["id"]))["approved_by"],
      "| timeout now:", A.load_config("app")["timeout_minutes"])
print("cursor saved:", A.read_json(A.listen_cursor_path()))

print("--- init --empty: a project from scratch")
A.cmd_init(ns(name="fresh", source=None, branch=None, empty=True))
gd = A.gitdir("fresh")
print("main:", A.git(gd, "log", "--format=%s by %an", "main").stdout.strip(), "| tree empty:",
      A.git(gd, "ls-tree", "main").stdout.strip() == "")
s, meta = A.create_session("fresh", A.load_config("fresh"), "first steps")
print("session workspace on its branch:", subprocess.run(["git", "-C", A.ws_dir("fresh", s), "branch", "--show-current"], capture_output=True, text=True).stdout.strip())
print("validate request:", A.validate_command(["init", "fresh2", "--empty"]))
try:
    A.validate_command(["init", "fresh3", "--empty", "--from", "https://github.com/a/b"])
except SystemExit as e:
    print("--empty with --from -> refused, exit", e.code)

print("--- skyard wait <request>")
def wait(rid, timeout=0):
    try:
        A.cmd_wait(ns(run=rid, timeout=timeout, json=False))
    except SystemExit as e:
        return e.code
req("config", "app", "set", "deploy.max_previews", "4")
rid = [r for r in A.all_requests() if r["status"] in ("pending", "queued")][-1]["id"]
clock.monotonic = staticmethod(realtime.monotonic); clock.sleep = staticmethod(realtime.sleep)
print("still waiting, timeout -> exit", wait(rid, timeout=1))
A.approve_request(rid, code(), "test")
print("approved and done -> exit", wait(rid))
req("config", "app", "set", "deploy.max_previews", "5")
rid = [r for r in A.all_requests() if r["status"] in ("pending", "queued")][-1]["id"]
A.reject_request(rid, "test")
print("rejected -> exit", wait(rid))
req("config", "app", "set", "deploy.max_previews", "6")
rid = [r for r in A.all_requests() if r["status"] in ("pending", "queued")][-1]["id"]
A.utcnow = lambda: real_now() + dt.timedelta(minutes=20)
print("expired -> exit", wait(rid))
A.utcnow = real_now
print("a run ID still works:", wait("abcdef12"))

print("--- approval results: own fields, own route if configured")
HOOKS = []
class W(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        HOOKS.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
        self.send_response(200); self.end_headers()
    def log_message(self, *a): pass
ws = http.server.HTTPServer(("127.0.0.1", 0), W); threading.Thread(target=ws.serve_forever, daemon=True).start()
open(f"{R}/hook.secret", "w").write("s")
base = f"http://127.0.0.1:{ws.server_port}/webhooks"
r = {"id": "abc123", "kind": "command", "title": "Run: skyard config app set agent.model x", "project": "app",
     "status": "done", "result": "app: model = \"x\"", "created": A.now()}
A.request_finished({"notify": {"runs": {"url": f"{base}/skyard-runs", "secret_file": f"{R}/hook.secret"}}}, r)
A.request_finished({"notify": {"runs": {"url": f"{base}/skyard-runs", "secret_file": f"{R}/hook.secret"},
                               "approvals": {"url": f"{base}/skyard-approvals", "secret_file": f"{R}/hook.secret"}}}, r)
print([h[0] for h in HOOKS], "| fields:", {k: HOOKS[-1][1][k] for k in ("title", "status", "request", "message")})
