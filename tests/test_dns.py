# skyard 0.16.1: name resolution that works under gVisor (own resolv.conf, fixed IPs, /etc/hosts)
exec(open(__import__("os").path.join(__import__("os").path.dirname(__import__("os").path.abspath(__import__("sys").argv[0])), "test_deploy.py")).read().split("# --- 1. manifest validation")[0])
A.BACKUPS_ROOT = f"{R}/backups"
A.ensure_group = lambda: os.getgid()
A.AGENT_UID, A.AGENT_GID = os.getuid(), os.getgid()
A.EDITOR_ROOT = f"{R}/editor"
A.ensure_editor_tools = lambda: None
A.cmd_setup(ns())
src = f"{R}/src"; os.makedirs(f"{src}/api"); os.makedirs(f"{src}/web")
sh("git init -q -b main && git config user.name t && git config user.email t@t", src)
open(f"{src}/api/x.js", "w").write(""); open(f"{src}/web/y.js", "w").write("")
open(f"{src}/deploy.toml", "w").write('[services.api]\ndir = "api"\ntype = "http"\nruntime = "node22"\nstart = "node x.js"\nport = 8000\npath = "/api"\nhealth = "/api/health"\n'
                                      '[services.web]\ndir = "web"\ntype = "http"\nruntime = "node22"\nstart = "node y.js"\nport = 3000\nhealth = "/"\n')
sh("git add -A && git commit -qm init", src)
A.cmd_init(ns(name="app", source=src, branch=None))
open(f"{A.ETC}/secrets/staging-auth", "w").write("staging $2a$14$abc\n")
LOG = os.environ["FAKE_DOCKER_LOG"] = f"{R}/docker.log"

def job(inst, release=None):
    rid = A.secrets.token_hex(4)
    A.write_json(A.run_path(rid), {"run": rid, "kind": "deploy", "project": "app", "instance": inst, "session": inst, "branch": "main", "mode": "deploy", "prompt": None, "task": "x", "release": release, "status": "running", "started": A.now(), "ended": None, "exit_code": None, "ahead": None, "message": None, "url": None, "commit": None, "actor": "t"})
    A.deploy_worker(rid)
    return A.load_run(rid)

def app_runs():
    out = []
    for l in open(LOG).read().splitlines():
        a = l.split()
        if a[:2] == ["run", "-d"] and "skyard.deploy=1" in a:
            svc = a[a.index("--network-alias") + 1]
            out.append((svc, a[a.index("--ip") + 1], sorted(a[i + 1] for i, x in enumerate(a) if x == "--add-host"),
                        any(x.endswith(":/etc/resolv.conf:ro") for x in a), "--dns" in a))
    return out

r = job("staging"); print("staging:", r["status"], r["message"])
first = app_runs(); print("services (name, ip, hosts, own resolv.conf, --dns):"); [print(" ", x) for x in first]
open(LOG, "w").close()
r = job("staging", release=A.instance_state("app", "staging")["release"]); print("redeploy:", r["status"])
second = app_runs(); [print(" ", x) for x in second]
print("new IPs while the old ones were still running:", {x[1] for x in first}.isdisjoint({x[1] for x in second}))
resolv = [x for x in open(LOG).read().split() if x.endswith(":/etc/resolv.conf:ro")][0].split(":")[0]
print("resolv.conf:", open(resolv).read().split("\n"))

print("--- builds and session containers use it too")
A.tailscale_info = lambda cfg: (None, None)
A.share_set = lambda port, on: None
s, _ = A.create_session("app", A.load_config("app"), "x")
box = A.enter_session("app", s, A.load_config("app"), workstation="laptop")
start = [l for l in open(LOG).read().splitlines() if "sessionbox=1" in l][-1].split()
print("session container:", any(x.endswith(":/etc/resolv.conf:ro") for x in start), "| --dns:", "--dns" in start)
A.leave_session(box)
