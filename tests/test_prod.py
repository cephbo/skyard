exec(open(__import__("os").path.join(__import__("os").path.dirname(__import__("os").path.abspath(__import__("sys").argv[0])), "test_deploy.py")).read().split("# --- 1. manifest validation")[0])
import http.server, threading, base64, time as realtime

A.APPROVALS_DIR = f"{A.STATE}/approvals"; A.BACKUPS_ROOT = f"{R}/backups"

# --- TOTP: RFC 6238 test vector (SHA1, T=59 -> 94287082, 6 digits: 287082)
sec = base64.b32encode(b"12345678901234567890").decode()
print("RFC vector ok:", A.totp(sec, 59 // 30) == "287082")

# --- fake ntfy
PUSHES = []
class H(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"])).decode()
        PUSHES.append({"title": self.headers["Title"], "auth": self.headers["Authorization"], "body": body,
                       "click": self.headers.get("Click"), "path": self.path})
        self.send_response(200); self.end_headers()
    def log_message(self, *a): pass
srv = http.server.HTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
open(f"{A.ETC}/secrets/ntfy.env", "w").write("NTFY_TOKEN=tk_test\n")
with open(A.GLOBAL_CONFIG, "a") as f:
    f.write(f'approval_ntfy_url = "http://127.0.0.1:{srv.server_port}"\napproval_ntfy_env = "{A.ETC}/secrets/ntfy.env"\n'
            f'totp_file = "{A.ETC}/secrets/totp.json"\n')

# --- controllable clock for codes
class Clock:
    t = realtime.time()
    def time(self): return self.t
    sleep = staticmethod(realtime.sleep); monotonic = staticmethod(realtime.monotonic)
clock = Clock(); A.time = clock
secret = base64.b32encode(os.urandom(20)).decode().rstrip("=")
A.write_json(f"{A.ETC}/secrets/totp.json", {"secret": secret})
code = lambda: A.totp(secret, int(clock.t // 30))

# --- project with a staging release
src = f"{R}/src"; os.makedirs(src)
sh("git init -q -b main && git config user.name t && git config user.email t@t", src)
open(f"{src}/deploy.toml", "w").write('[services.web]\nruntime = "python3.12"\nstart = "x"\ndata = "/data"\n')
open(f"{src}/.env.example", "w").write("API_KEY=x\n")
open(f"{src}/app.py", "w").write("1\n")
sh("git add -A && git commit -qm 'first version'", src)
A.cmd_init(ns(name="myapp", source=src, branch=None))
open(f"{A.ETC}/secrets/staging-auth", "w").write("staging $2a$14$abc\n")
A.write_env(A.env_path("myapp", "staging"), {"API_KEY": "s"})


def job(inst, **kw):
    rec = A.start_deploy.__wrapped__(inst, **kw) if hasattr(A.start_deploy, "__wrapped__") else None


def run_deploy_job(rid):
    A.deploy_worker(rid)
    return A.load_run(rid)


# start_deploy normally spawns a worker process: run it inline instead
real_popen = A.subprocess.Popen
spawned = []
class InlinePopen:
    def __init__(self, args, **kw):
        if len(args) > 3 and args[-2] == "_deploy":
            spawned.append(args[-1])
        else:
            real_popen(args, **kw)
orig_sd = A.start_deploy
def sd(*args, **kw):
    A.subprocess.Popen = InlinePopen
    try:
        return orig_sd(*args, **kw)
    finally:
        A.subprocess.Popen = real_popen
A.start_deploy = sd


def finish_spawned():
    while spawned:
        A.deploy_worker(spawned.pop(0))


rec = A.start_deploy("myapp", "staging"); finish_spawned()
print("staging:", A.load_run(rec["run"])["status"], A.instance_state("myapp", "staging")["release"])

a = ns(name="myapp", target="prod", json=False, wait=False)
try:
    A.cmd_deploy(a)
except SystemExit as e:
    print("prod without prod env -> refused, exit", e.code)
A.write_env(A.env_path("myapp", "prod"), {"API_KEY": "p"})
A.cmd_deploy(a)
req_id = sorted(f[:-5] for f in os.listdir(A.APPROVALS_DIR) if f.endswith(".json") and f != "otp-state.json")[0]
print("push:", PUSHES[-1]["title"], "| token:", PUSHES[-1]["auth"], "| click:", PUSHES[-1]["click"])
print(PUSHES[-1]["body"])

# wrong code, then the right one
for bad in ("000000",):
    try:
        A.cmd_approve(ns(request=req_id, code=bad, wait=False, json=False))
    except SystemExit as e:
        print("wrong code -> exit", e.code)
c = code()
A.cmd_approve(ns(request=req_id, code=c, wait=False, json=False)); finish_spawned()
prod = A.instance_state("myapp", "prod")
print("prod live:", prod["release"], "| same release as staging:", prod["release"] == A.instance_state("myapp", "staging")["release"])
print("router prod file has no basic_auth:", "basic_auth" not in open(f"{ROUTER}/caddy/skyard/myapp.app.example.com").read())
print("result push:", PUSHES[-1]["title"])

# replay of the same request / code
try:
    A.cmd_approve(ns(request=req_id, code=c, wait=False, json=False))
except SystemExit as e:
    print("approving twice -> exit", e.code)

# second release on staging, then prod deploy -> data backup happens
sh("echo 2 >> app.py && git commit -qam 'second version'", src)
sh(f"git --git-dir={A.gitdir('myapp')} fetch -q {src} +main:main")
rec = A.start_deploy("myapp", "staging"); finish_spawned()
A.cmd_deploy(a)
req2 = [r for r in (A.read_json(f"{A.APPROVALS_DIR}/{f}") for f in os.listdir(A.APPROVALS_DIR) if f.endswith(".json") and f != "otp-state.json") if r["status"] == "pending"][0]["id"]
print("changes listed in push:", "second version" in PUSHES[-1]["body"])
try:
    A.cmd_approve(ns(request=req2, code=c, wait=False, json=False))
except SystemExit as e:
    print("same code again -> exit", e.code)
clock.t += 30
A.cmd_approve(ns(request=req2, code=code(), wait=False, json=False)); finish_spawned()
print("prod now:", A.instance_state("myapp", "prod")["release"], "| backups:", os.listdir(f"{A.BACKUPS_ROOT}/myapp") if os.path.isdir(f"{A.BACKUPS_ROOT}/myapp") else "none (fake docker writes no file)")
print("backup tar ran:", any("tar czf" in l or " czf " in l for l in open(f"{R}/docker.log")))

# prod rollback needs approval too
A.cmd_rollback(ns(name="myapp", target="prod", json=False, wait=False))
req3 = [r for r in (A.read_json(f"{A.APPROVALS_DIR}/{f}") for f in os.listdir(A.APPROVALS_DIR) if f.endswith(".json") and f != "otp-state.json") if r["status"] == "pending"][0]["id"]
print("rollback push:", PUSHES[-1]["title"])
clock.t += 30
A.cmd_approve(ns(request=req3, code=code(), wait=False, json=False)); finish_spawned()
print("prod rolled back to first release:", A.instance_state("myapp", "prod")["release"] == prod["release"])

# lockout after 5 wrong codes
A.cmd_deploy(a)
req4 = [r for r in (A.read_json(f"{A.APPROVALS_DIR}/{f}") for f in os.listdir(A.APPROVALS_DIR) if f.endswith(".json") and f != "otp-state.json") if r["status"] == "pending"][0]["id"]
for i in range(5):
    try:
        A.cmd_approve(ns(request=req4, code="123456", wait=False, json=False))
    except SystemExit:
        pass
clock.t += 30
try:
    A.cmd_approve(ns(request=req4, code=code(), wait=False, json=False))
except SystemExit as e:
    print("correct code while locked -> refused, exit", e.code)
A.cmd_otp_unlock(ns())
A.cmd_approve(ns(request=req4, code=code(), wait=False, json=False)); finish_spawned()
print("after unlock:", A.instance_state("myapp", "prod")["release"])

# expired request
A.cmd_deploy(ns(name="myapp", target="staging", json=False, wait=False)) if False else None

# --- auth: prod users, then project staging users override the shared login
A.getpass.getpass = lambda prompt="": "hunter2hunter2"
sys.stdin = types.SimpleNamespace(isatty=lambda: True)
A.cmd_auth(ns(name="myapp", env="prod", action="add", user="alice"))
A.cmd_auth(ns(name="myapp", env="prod", action="add", user="guest"))
A.cmd_auth(ns(name="myapp", env="prod", action="list", user=None))
f = open(f"{ROUTER}/caddy/skyard/myapp.app.example.com").read()
print("prod router has both users:", "alice $2a$14$" in f and "guest $2a$14$" in f)
A.cmd_auth(ns(name="myapp", env="prod", action="remove", user="guest"))
A.cmd_auth(ns(name="myapp", env="prod", action="remove", user="alice"))
print("prod public again:", "basic_auth" not in open(f"{ROUTER}/caddy/skyard/myapp.app.example.com").read())
A.cmd_auth(ns(name="myapp", env="staging", action="add", user="client"))
f = open(f"{ROUTER}/caddy/skyard/staging.myapp.app.example.com").read()
print("staging uses project user instead of shared:", "client $2a$" in f and "staging $2a$14$abc" not in f)
print("audit:", [json.loads(l)["action"] for l in open(A.AUDIT_LOG)][-12:])

print("--- 0.23: a project's own domain for prod")
def cfgset(key, value):
    try:
        A.cmd_config(ns(name="myapp", action="set" if value is not None else "unset", key=key, value=value, json=False)); return "ok"
    except SystemExit as e:
        return f"exit {e.code}"
print("https:// refused:", cfgset("domain", "https://myapp.example.com"))
print("under app_domain refused:", cfgset("domain", "x.app.example.com"))
print("set:", cfgset("domain", "MyApp.example.com."), "->", A.load_config("myapp")["domain"])
print("domains:", {i: A.instance_domain(A.load_config("myapp"), "myapp", i) for i in ("prod", "staging", "preview-abcdef12")})
A.cmd_redeploy(ns(name="myapp", target="prod", yes=True, wait=False, all=False, json=False)); finish_spawned()
print("prod state domain:", A.instance_state("myapp", "prod")["domain"])
print("router files:", sorted(f for f in os.listdir(f"{ROUTER}/caddy/skyard") if "myapp" in f))
runs = [l for l in open(os.environ["FAKE_DOCKER_LOG"]).read().splitlines() if "run -d" in l and "skyard.instance=prod" in l]
print("APP_URL:", [w for w in runs[-1].split() if w.startswith("APP_URL=")])
st_runs = [l for l in open(os.environ["FAKE_DOCKER_LOG"]).read().splitlines() if "run -d" in l and "skyard.instance=staging" in l]
print("staging APP_URL:", [w for w in st_runs[-1].split() if w.startswith("APP_URL=")])
print("required_env leaves out PORT and APP_URL:", A.SKYARD_ENV)
print("global skyard.toml can't set domain:", A.load_config()["domain"] == "")
print("unset:", cfgset("domain", None), A.instance_domain(A.load_config("myapp"), "myapp", "prod"))
