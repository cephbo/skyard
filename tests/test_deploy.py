import importlib.machinery, importlib.util, json, os, subprocess, sys, types

R = sys.argv[1]
os.makedirs(R)
spec = importlib.util.spec_from_loader("skyard", importlib.machinery.SourceFileLoader("skyard", os.environ.get("SKYARD_CLI") or os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])), "..", "bin", "skyard")))
A = importlib.util.module_from_spec(spec); spec.loader.exec_module(A)
A.ETC = f"{R}/etc"; A.GLOBAL_CONFIG = f"{A.ETC}/skyard.toml"; A.PROJECTS_ETC = f"{A.ETC}/projects"
A.GIT_ROOT = f"{R}/git"; A.WS_ROOT = f"{R}/ws"; A.STATE = f"{R}/state"; A.RUNS_DIR = f"{A.STATE}/runs"
A.TMP_DIR = f"{A.STATE}/tmp"; A.AUDIT_LOG = f"{R}/log/audit.jsonl"
A.RELEASES = f"{R}/releases"; A.CACHE_ROOT = f"{R}/cache"
A.APPS_UID = os.getuid(); A.AGENT_UID = os.getuid(); A.AGENT_GID = os.getgid()
os.environ["PATH"] = os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])), "fakebin") + ":" + os.environ["PATH"]
os.environ["FAKE_DOCKER_STATE"] = f"{R}/docker.json"
os.environ["FAKE_DOCKER_LOG"] = f"{R}/docker.log"
os.environ.pop("SUDO_USER", None)
SAFE = {**os.environ, "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "safe.directory", "GIT_CONFIG_VALUE_0": "*"}
sh = lambda c, cwd=None: subprocess.run(c, shell=True, cwd=cwd, check=True, capture_output=True, text=True, env=SAFE).stdout
ns = lambda **kw: types.SimpleNamespace(**kw)
A.wait_healthy = lambda cfg, cname, port, path: (True, "HTTP 200")
fake_sandbox = lambda cfg, ws, script, mounts=(), timeout=300: subprocess.run(
    ["sh", "-c", "".join(script.replace(m.split(':')[1], m.split(':')[0]) for m in mounts) if mounts else script],
    cwd=ws, capture_output=True, text=True, env=SAFE)


def sandbox(cfg, workspace, script, mounts=(), timeout=300):
    for m in mounts:
        host, cont = m.split(":")[:2]
        script = script.replace(cont, host)
    return subprocess.run(["sh", "-c", script], cwd=workspace, capture_output=True, text=True, env=SAFE)


A.sandbox_sh = sandbox

ROUTER = f"{R}/router"
os.makedirs(f"{ROUTER}/caddy/manual"); os.makedirs(f"{ROUTER}/caddy/skyard")
open(f"{ROUTER}/caddy/manual/oi.example.com", "w").write("http://oi.example.com:8080 {\n\timport proxy 127.0.0.1:1\n}\n")
os.makedirs(f"{A.ETC}/secrets")
open(f"{A.ETC}/secrets/openrouter.env", "w").write("OPENROUTER_API_KEY=x\n")
def conf(values, path=None):
    """Set section.key values in a config file (default: skyard.toml), like the owner would."""
    path = path or A.GLOBAL_CONFIG
    text = open(path).read() if os.path.exists(path) else ""
    for k, v in values.items():
        sec, key = k.rsplit(".", 1)
        text = A.toml_set(text, sec, key, v)
    open(path, "w").write(text)
open(A.GLOBAL_CONFIG, "w").write(f'''[review]
model = "z-ai/glm-5.3-flash"

[deploy]
app_domain = "app.example.com"
router_dir = "{ROUTER}"
max_previews = 2
auto_preview = false
auto_staging = false

[secrets]
llm = "{A.ETC}/secrets/openrouter.env"
staging_auth = "{A.ETC}/secrets/staging-auth"
''')

# --- 1. manifest validation
cfg = A.load_config()
print("runtimes:", sorted(cfg["runtimes"]))
bad = '''
[services.web]
type = "static"
runtime = "node99"
output = "../etc"
build_env = ["SECRET_KEY", "VITE_X"]
[services.api]
runtime = "go1.25"
path = "/"
port = 80
data = "/app/data"
[services.Bad_Name]
start = "x"
extra = 1
'''
try:
    A.parse_manifest(bad, cfg)
except A.DeployError as e:
    print("--- manifest errors:\n" + str(e))

# --- 2. repo with multi-service app
src = f"{R}/src"; os.makedirs(src)
sh("git init -q -b main && git config user.name t && git config user.email t@t", src)
os.makedirs(f"{src}/frontend"); os.makedirs(f"{src}/backend"); open(f"{src}/frontend/package.json","w").write("{}"); open(f"{src}/backend/main.go","w").write("package main")
open(f"{src}/deploy.toml", "w").write('''
[services.web]
dir = "frontend"
type = "static"
runtime = "node22"
build = "mkdir -p dist && echo \\"<h1>$VITE_TITLE</h1>\\" > dist/index.html"
output = "dist"
spa = true
build_env = ["VITE_TITLE"]

[services.api]
dir = "backend"
runtime = "go1.25"
build = "echo built > api.bin"
start = "./api.bin"
path = "/api"
health = "/api/health"

[services.worker]
type = "worker"
dir = "backend"
runtime = "go1.25"
start = "./api.bin worker"
data = "/data"
''')
open(f"{src}/.env.example", "w").write("VITE_TITLE=demo\nAPI_KEY=xxx\n")
open(f"{src}/backend/.env.example", "w").write("DB_URL=sqlite\n")
sh("git add -A && git commit -qm init", src)
A.cmd_init(ns(name="shop", source=src, branch=None))

# --- 3. env commands
A.write_env(A.env_path("shop", "staging"), {"VITE_TITLE": "Staging Shop", "API_KEY": "k1"})
try:
    A.cmd_env(ns(name="shop", args=["check"], yes=False))
except SystemExit as e:
    print("env check exit", e.code)
A.cmd_env(ns(name="shop", args=["staging"], yes=False))


def deploy(inst, release=None):
    rid = A.secrets.token_hex(4)
    os.makedirs(A.RUNS_DIR, exist_ok=True)
    rec = {"run": rid, "kind": "deploy", "project": "shop", "instance": inst, "session": inst,
           "branch": "main", "mode": "deploy", "prompt": None, "task": f"deploy {inst}", "release": release,
           "status": "running", "started": A.now(), "ended": None, "exit_code": None, "ahead": None,
           "message": None, "url": None, "commit": None, "actor": "t"}
    A.write_json(A.run_path(rid), rec)
    A.deploy_worker(rid)
    return A.load_run(rid)


r = deploy("staging"); print("--- missing env ->", r["status"], "|", r["message"])
A.write_env(A.env_path("shop", "staging"), {"VITE_TITLE": "Staging Shop", "API_KEY": "k1", "DB_URL": "sqlite:///data/x"})
r = deploy("staging"); print("--- no login ->", r["status"], "|", r["message"])
open(f"{A.ETC}/secrets/staging-auth", "w").write("staging $2a$14$abcdefg\n")
r = deploy("staging"); print("--- staging ->", r["status"], "|", r["message"])
print(open(f"{ROUTER}/caddy/skyard/staging.shop.app.example.com").read())
st = A.instance_state("shop", "staging")
rel = st["rdir"]
print("built index.html:", open(f"{rel}/frontend/dist/index.html").read().strip())
d = json.load(open(f"{R}/docker.json"))
print("containers:", sorted(d["containers"]), "| networks:", d["networks"], "| volumes:", d["volumes"])
api = [c for c in d["containers"].values() if c["labels"]["skyard.service"] == "api"][0]["args"]
need = ["--read-only", "--cap-drop=ALL", "no-new-privileges", "--user"]
print("api hardening flags present:", all(x in api for x in need), "| port published on:",
      [api[i + 1] for i, x in enumerate(api) if x == "-p"])
build_log = [l for l in open(f"{R}/docker.log") if "skyard.build=1" in l]
print("build got VITE_TITLE only:", any("VITE_TITLE=Staging Shop" in l for l in build_log),
      "| secret leaked to build:", any("API_KEY" in l for l in build_log))

# --- 4. redeploy same commit (blue/green replaces containers)
before = set(json.load(open(f"{R}/docker.json"))["containers"])
r = deploy("staging"); print("--- redeploy ->", r["status"])
after = set(json.load(open(f"{R}/docker.json"))["containers"])
print("old containers gone, new ones running:", not (before & after), len(after))

# --- 5. a failing health check keeps the old version
A.wait_healthy = lambda cfg, cname, port, path: (False, "HTTP 502")
keep = set(json.load(open(f"{R}/docker.json"))["containers"])
r = deploy("staging"); print("--- unhealthy ->", r["status"], "|", r["message"].splitlines()[0])
print("previous containers untouched:", keep == set(json.load(open(f"{R}/docker.json"))["containers"]))
A.wait_healthy = lambda cfg, cname, port, path: (True, "HTTP 200")

# --- 6. router rejects -> file restored
old = open(f"{ROUTER}/caddy/skyard/staging.shop.app.example.com").read()
sh(f"echo '\n# change' >> {src}/README && git add -A && git commit -qm two", src)
A.sync_base("shop", A.load_config("shop"))
sh(f"git --git-dir={A.gitdir('shop')} fetch -q {src} +main:main")
os.environ["FAKE_ROUTER_FAIL"] = "validate"
r = deploy("staging"); print("--- router invalid ->", r["status"], "|", r["message"][:60])
print("router file restored:", old == open(f"{ROUTER}/caddy/skyard/staging.shop.app.example.com").read())
del os.environ["FAKE_ROUTER_FAIL"]
r = deploy("staging"); print("--- second release ->", r["status"], r["release"])
print("history:", A.instance_state("shop", "staging")["history"])

# --- 7. rollback
prev = A.instance_state("shop", "staging")["history"][-2]
r = deploy("staging", release=prev); print("--- rollback ->", r["status"], "| live release:", A.instance_state("shop", "staging")["release"] == prev)

# --- 8. previews: max_previews = 2, collision with manual site
cfg = A.load_config("shop")
sess = []
for i in range(3):
    s_id, meta = A.create_session("shop", cfg, f"feature {i}")
    ws = A.ws_dir("shop", s_id)
    sh(f"echo {i} > f{i}.txt && git add -A && git commit -qm f{i}", ws)
    A.export_branch("shop", s_id, meta, cfg)
    r = deploy(f"preview-{s_id}"); sess.append(s_id)
    print(f"--- preview {s_id} ->", r["status"], r.get("url"))
print("previews left:", sorted(s["instance"] for s in A.all_instances("shop") if s["instance"].startswith("preview")))
A.cmd_deployments(ns(name=None, json=False))
print("--- 0.21: status and logs of a deployment")
A.cmd_status(ns(run=["shop", "staging"], json=False, deploy=False))
A.cmd_status(ns(run=["shop", "staging"], json=False, deploy=True))
A.cmd_logs(ns(run=["shop", "preview-" + sess[0][:4]], tail=5, service=None, deploy=True))
try: A.cmd_logs(ns(run=["shop", "staging"], tail=0, service="nope", deploy=False))
except SystemExit as e: print("unknown service:", e.code)
try: A.cmd_logs(ns(run=[sess[0]], tail=0, service=None, deploy=True))
except SystemExit as e: print("--deploy without a deployment:", e.code)
fail = "f" + sess[1][1:]; A.write_json(A.run_path("faded01"), {"run": "faded01", "kind": "deploy", "project": "shop",
    "instance": "preview-" + sess[1], "status": "failed", "started": A.now(), "ended": A.now()})
print("failed state:", [r["state"] for r in A.deployment_rows("shop")[0] if r["deployment"] == "preview-" + sess[1]])
A.delete_run_files("faded01")
print("--- the UI asks the workstation to open a URL")
print("bad ws refused:", A.request_open("BAD WS", "https://x.example"), "| bad url refused:", A.request_open("laptop", "javascript:alert(1)"))
A.UI_OPEN_DIR = f"{R}/ui-open"
A.request_open("laptop", "https://shop.app.example.com/"); print("taken:", A.take_open_requests("laptop"), "then:", A.take_open_requests("laptop"))

# drop removes preview
A.cmd_drop(ns(name="shop", session=sess[-1]))
print("after drop:", sorted(s["instance"] for s in A.all_instances("shop")),
      "| router file gone:", not os.path.exists(f"{ROUTER}/caddy/skyard/{sess[-1]}.shop.app.example.com"))

# collision with manual
print("manual clash detected:", A.domain_in_manual(A.load_config(), "oi.example.com"))

# --- 9. undeploy staging keeps data, rm removes everything
A.cmd_undeploy(ns(name="shop", target="staging", purge=False, yes=True))
print("volumes after undeploy:", json.load(open(f"{R}/docker.json"))["volumes"])
A.cmd_rm(ns(name="shop", backup=None, yes=True))
d = json.load(open(f"{R}/docker.json"))
print("after rm -> containers:", d["containers"], "networks:", d["networks"], "volumes:", d["volumes"],
      "| router files:", os.listdir(f"{ROUTER}/caddy/skyard"), "| releases dir exists:", os.path.exists(f"{A.RELEASES}/shop"))
