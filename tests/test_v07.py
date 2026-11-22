# skyard 0.7: setup, redeploy, and export warnings
exec(open(__import__("os").path.join(__import__("os").path.dirname(__import__("os").path.abspath(__import__("sys").argv[0])), "test_deploy.py")).read().split("# --- 1. manifest validation")[0])
A.BACKUPS_ROOT = f"{R}/backups"
A.ensure_group = lambda: os.getgid()

print("--- setup (idempotent)")
os.remove(A.GLOBAL_CONFIG) if False else None
A.cmd_setup(ns()); A.cmd_setup(ns())
print("dirs:", all(os.path.isdir(d) for d in (A.WS_ROOT, A.RELEASES, A.BACKUPS_ROOT, A.TMP_DIR, A.GIT_ROOT)))

src = f"{R}/src"; os.makedirs(f"{src}/web")
sh("git init -q -b main && git config user.name t && git config user.email t@t", src)
open(f"{src}/web/package.json", "w").write("{}")
open(f"{src}/deploy.toml", "w").write('[services.api]\ndir = "web"\ntype = "http"\nruntime = "node22"\nstart = "node x.js"\nport = 8000\n')
sh("git add -A && git commit -qm init", src)
A.cmd_init(ns(name="app", source=src, branch=None))
open(f"{A.ETC}/secrets/staging-auth", "w").write("staging $2a$14$abc\n")

def job(inst, release=None):
    rid = A.secrets.token_hex(4)
    A.write_json(A.run_path(rid), {"run": rid, "kind": "deploy", "project": "app", "instance": inst, "session": inst, "branch": "main", "mode": "deploy", "prompt": None, "task": "x", "release": release, "status": "running", "started": A.now(), "ended": None, "exit_code": None, "ahead": None, "message": None, "url": None, "commit": None, "actor": "t"})
    A.deploy_worker(rid)
    return A.load_run(rid)

r = job("staging"); print("staging:", r["status"], r["message"])
before = A.instance_state("app", "staging")

print("--- redeploy keeps the release, replaces the containers")
real_popen = A.subprocess.Popen
def InlinePopen(args, **kw):
    if len(args) > 1 and args[-2] == "_deploy":
        A.subprocess.Popen = real_popen
        try:
            A.deploy_worker(args[-1])
        finally:
            A.subprocess.Popen = InlinePopen
        return None
    return real_popen(args, **kw)
A.subprocess.Popen = InlinePopen
A.cmd_redeploy(ns(name="app", target="staging", all=False, yes=False, wait=False, json=False))
A.subprocess.Popen = real_popen
after = A.instance_state("app", "staging")
print("same release:", before["release"] == after["release"], "| new containers:", set(before["containers"].values()) != set(after["containers"].values()))
print("history has no duplicate:", after["history"].count(after["release"]) == 1)
try:
    A.cmd_redeploy(ns(name="app", target="prod", all=False, yes=True, wait=False, json=False))
except SystemExit:
    print("redeploy prod refused: not deployed")

print("--- export warnings")
cfg = A.load_config("app")
s, meta = A.create_session("app", cfg, "x")
ws = A.ws_dir("app", s)
sh("git checkout -q -b elsewhere && echo y > y.txt && git add y.txt && git -c user.name=a -c user.email=a@a commit -qm y && echo dirty > z.txt", ws)
w = []
print("ahead:", A.export_branch("app", s, meta, cfg, w))
print("warnings:", w)
sh(f"git checkout -q skyard/{s} 2>/dev/null; git stash -u -q; git checkout -q skyard/{s}", ws)
w = []
print("back on branch, nothing new -> ahead:", A.export_branch("app", s, meta, cfg, w), "| warnings:", w)

print("--- notify routes: [notify.runs] and [notify.deploys]")
import http.server, threading
paths = []
class H(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"])); paths.append(self.path)
        self.send_response(200); self.end_headers()
    def log_message(self, *a): pass
srv = http.server.HTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
open(f"{R}/runs.secret", "w").write("a"); open(f"{R}/deploys.secret", "w").write("b")
base = f"http://127.0.0.1:{srv.server_port}/webhooks"
cfg2 = {"notify": {"runs": {"url": f"{base}/skyard-runs", "secret_file": f"{R}/runs.secret"},
                   "deploys": {"url": f"{base}/skyard-deploys", "secret_file": f"{R}/deploys.secret"}}}
print(A.notify(cfg2, {"event": "x"}, "run")[0], A.notify(cfg2, {"event": "x"}, "deploy")[0], paths)
paths.clear(); del cfg2["notify"]["deploys"]
A.notify(cfg2, {"event": "x"}, "deploy"); print("deploy without [notify.deploys] ->", paths)

print("--- notify-test: approval push via ntfy")
codes = [403, 200]; pushed = []
class N(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"])); pushed.append((self.path, self.headers["Authorization"]))
        self.send_response(codes.pop(0)); self.end_headers()
    def log_message(self, *a): pass
ns_srv = http.server.HTTPServer(("127.0.0.1", 0), N); threading.Thread(target=ns_srv.serve_forever, daemon=True).start()
open(f"{A.ETC}/secrets/ntfy.env", "w").write("NTFY_TOKEN=tk_test\n")
with open(A.GLOBAL_CONFIG, "a") as f:
    f.write(f'approval_ntfy_url = "http://127.0.0.1:{ns_srv.server_port}"\napproval_ntfy_env = "{A.ETC}/secrets/ntfy.env"\n')
for _ in range(2):
    try:
        A.cmd_notify_test(ns())
    except SystemExit as e:
        print("exit", e.code)
print(pushed)
