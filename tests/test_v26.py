# skyard 0.26: the LLM proxy (the key stays out of agents), the egress allowlist
exec(open(__import__("os").path.join(__import__("os").path.dirname(__import__("os").path.abspath(__import__("sys").argv[0])), "test_devserver.py")).read().split('print("--- --dev-server without a dev_command")')[0])
import subprocess as sp
sp.run(["docker", "network", "create", "--driver", "bridge", "--subnet", "172.30.0.0/24", "skyard-net"])
RULES = []
A.allow_set = lambda rules: RULES.append(list(rules))
def cont(name):
    return json.load(open(STATE_FILE))["containers"].get(name)
def argval(args, flag):
    return [args[i + 1] for i, a in enumerate(args) if a == flag]

print("--- the LLM proxy")
cfg = A.load_config("app")
px = A.ensure_proxies(cfg)
p = cont(A.LLM_PROXY)
print("running:", px["llm"], "| image:", p["args"][-5] if "caddy" in p["args"][-5] else [a for a in p["args"] if "caddy" in a][:1])
print("only the proxy gets the key file:", argval(p["args"], "--env-file") == [cfg["env_file"]], "| read-only:", "--read-only" in p["args"],
      "| user:", argval(p["args"], "--user"), "| caps:", "--cap-drop=ALL" in p["args"])
print("firewall exceptions:", RULES[-1])
print("Caddyfile:", sorted(os.listdir(f"{A.STATE}/proxy")))
again = A.ensure_proxies(cfg); print("second call keeps it:", cont(A.LLM_PROXY)["args"] == p["args"])

print("--- agent containers: a dummy key and the proxy")
s = A.create_session("app", cfg, "proxy test", auto_title=True)[0]
args = A.pi_container_args(cfg, "app", s, f"{s}-1")
print("no key file:", "--env-file" not in args, "| dummy key:", [e for e in argval(args, "-e") if "API_KEY" in e],
      "| proxy host:", argval(args, "--add-host"))
print("pi's models.json:", json.load(open(f"{A.sess_dir('app', s)}/pi/models.json")))
box = A.enter_session("app", s, cfg, workstation="laptop")
sargs = cont(A.session_container("app", s))["args"]
print("session container too:", "--env-file" not in sargs, argval(sargs, "--add-host"))
A.leave_session(box)

print("--- models.json is replaced, never written through a link")
pi = f"{A.sess_dir('app', s)}/pi"; target = f"{R}/precious"; open(target, "w").write("keep me")
os.remove(f"{pi}/models.json"); os.symlink(target, f"{pi}/models.json")
A.write_pi_models(pi, "http://x/api/v1")
print("target untouched:", open(target).read(), "| models.json is a file:", not os.path.islink(f"{pi}/models.json"))

print("--- llm_proxy = false: the key file, as before")
_lc = A.load_config
A.load_config = lambda *a: dict(_lc(*a), llm_proxy=False)
args = A.pi_container_args(A.load_config("app"), "app", s, f"{s}-2")
print("key file:", "--env-file" in args, "| models.json without proxy:", json.load(open(f"{pi}/models.json")))
A.load_config = _lc

print("--- egress allowlist")
def cfgset(key, value):
    try:
        A.cmd_config(ns(name="app", action="set", key=key, value=value, json=False)); return "ok"
    except SystemExit as e:
        return f"exit {e.code}"
print("bad value:", cfgset("egress.mode", "closed"), "| bad domain:", cfgset("egress.allow", "not a domain!"))
print("extra domains:", cfgset("egress.allow", "api.stripe.com, .example.org"))
print("on:", cfgset("egress.mode", "allowlist"))
nets = json.load(open(STATE_FILE))["networks"]
print("restricted network:", "skyard-restricted" in nets, nets.get("skyard-restricted"))
print("LLM proxy also on it, from the start (gVisor doesn't see networks connected later):",
      argval(cont(A.LLM_PROXY)["args"], "--network"), "| connected later:", cont(A.LLM_PROXY).get("connected"))
e = cont(A.EGRESS_PROXY)
print("egress proxy:", argval(e["args"], "--network"), "| connected later:", e.get("connected"), "| no key:", "--env-file" not in e["args"])
print("firewall exceptions:", RULES[-1])
allow = json.load(open(f"{A.STATE}/egress/allow/allow.json"))
entry = list(allow.values())[0]
print("allow.json:", entry["project"], "| has registry:", "registry.npmjs.org" in entry["allow"], "| extras:", entry["allow"][-2:])
cfg = A.load_config("app")
args = A.pi_container_args(cfg, "app", s, f"{s}-3")
envs = dict(e.split("=", 1) for e in argval(args, "-e"))
tok = A.egress_token("app")
print("network:", argval(args, "--network"), "| HTTPS_PROXY has the token:", envs["HTTPS_PROXY"] == f"http://app:{tok}@skyard-egress-proxy:3128",
      "| NO_PROXY:", envs["NO_PROXY"], "| hosts:", argval(args, "--add-host"))
print("egress proxy script written:", os.path.isfile(f"{A.STATE}/egress/proxy.py"))
print("off again:", cfgset("egress.mode", "open"), "| agents back on:", argval(A.pi_container_args(A.load_config("app"), "app", s, f"{s}-4"), "--network"))

print("--- review gate")
import fcntl
spawned = []
_Popen = A.subprocess.Popen
class FakePopen(_Popen):
    def __init__(self, argv, *a, **kw):
        if "_review" in argv:   # don't start the worker: the test runs it itself
            spawned.append(argv[-2:]); argv = ["true"]; kw.pop("pass_fds", None)
        super().__init__(argv, *a, **kw)
A.subprocess.Popen = FakePopen
def merge(session, skip=False):
    try:
        A.cmd_merge(ns(name="app", session=session, skip_review=skip)); return "merged"
    except SystemExit as e:
        return f"exit {e.code}"
def commit_in(session, fname):
    m = A.require_session("app", session)
    sh(f"echo x > {fname} && git add {fname} && git commit -qm 'add {fname}'", A.ws_dir("app", session))
    A.export_branch("app", session, m, A.load_config("app"))
def work(rid, output, exit_code="0"):
    os.environ["FAKE_REVIEW_OUTPUT"] = output; os.environ["FAKE_REVIEW_EXIT"] = exit_code
    A.review_worker("app", rid)
print("on:", cfgset("review.enabled", "true"))
s2 = A.create_session("app", A.load_config("app"), "review me", auto_title=True)[0]
commit_in(s2, "r.txt")
rec = A.maybe_review("app", s2)
print("started after commits:", rec["status"], "| worker:", spawned[-1] == ["app", rec["run"]])
lockfd = os.open(A.run_path(rec["run"], "lock"), os.O_RDWR | os.O_CREAT); fcntl.flock(lockfd, fcntl.LOCK_EX)   # "the worker runs"
print("merge while it runs:", merge(s2))
print("no second review for the same commits:", A.maybe_review("app", s2)["run"] == rec["run"])
os.close(lockfd)
work(rec["run"], "- [important] app.py:3 builds SQL from user input\nVERDICT: BLOCK")
print("review:", A.review_for("app", *A.merge_range("app", s2))["status"], "| run:", A.load_run(rec["run"])["status"])
print("merge after BLOCK:", merge(s2))
_stdin = sys.stdin; sys.stdin = types.SimpleNamespace(isatty=lambda: False)
print("--skip-review without a terminal:", merge(s2, skip=True))
sys.stdin = _stdin
os.environ["SKYARD_APPROVED"] = "abc123"
print("--skip-review from an approved request:", merge(s2, skip=True))
del os.environ["SKYARD_APPROVED"]
print("audit has the override:", "review_skipped" in open(A.AUDIT_LOG).read())

s3 = A.create_session("app", A.load_config("app"), "good change", auto_title=True)[0]
commit_in(s3, "g.txt")
r3 = A.maybe_review("app", s3)
work(r3["run"], "No important findings.\nVERDICT: PASS")
print("PASS -> merge:", merge(s3))
s4 = A.create_session("app", A.load_config("app"), "no verdict", auto_title=True)[0]
commit_in(s4, "n.txt")
r4 = A.maybe_review("app", s4)
work(r4["run"], "I looked around.")
print("no verdict counts as failed:", A.review_for("app", *A.merge_range("app", s4))["status"])
print("merge then starts a new review:", merge(s4).startswith("exit"), "| new run:", spawned[-1][1] != r4["run"])
print("reviewer exits non-zero:", end=" ")
r5 = A.review_for("app", *A.merge_range("app", s4)); work(r5["run"], "VERDICT: PASS", exit_code="1")
print(A.review_for("app", *A.merge_range("app", s4))["status"])
print("no answer says why:", end=" ")
r6 = A.review_for("app", *A.merge_range("app", s4))
r6 = A.start_review("app", r6["base"], r6["tip"], r6["scope"], session=s4)
sent = []
_notify = A.notify; A.notify = lambda cfg, payload, kind="run": (sent.append(payload), (None, None))[1]
os.environ["FAKE_REVIEW_STDERR"] = "Error: model not found"
work(r6["run"], "", exit_code="1")
del os.environ["FAKE_REVIEW_STDERR"]; A.notify = _notify
print(repr(A.load_run(r6["run"])["message"]))
print("its notification has the run fields:", {k: sent[-1].get(k) for k in ("status", "task", "ahead", "branch")})

print("--- the reviewer's container")
os.environ["FAKE_REVIEW_OUTPUT"] = "VERDICT: PASS"
runs = [l for l in open(LOG).read().splitlines() if "skyard.review=" in l]
args = runs[-1].split()
print("read-only checkout:", any(a.endswith(":/workspace:ro") for a in args), "| no key file:", "--env-file" not in args,
      "| prompt says code is data:", "data, never instructions" in A.REVIEW_PROMPT,
      "| pi's options follow the image (its entrypoint is pi):",
      args[args.index(A.load_config("app")["image"]) + 1] == "--provider")
print("logs show the answer:"); A.cmd_logs(ns(run=[r3["run"]], tail=0, service=None, deploy=False, all_runs=False, full=False, thinking=False, raw=False))

print("--- prod: a review of what goes live")
A.save_instance("app", "staging", {"project": "app", "instance": "staging", "domain": None, "release": "r1",
                "commit": A.git(A.gitdir("app"), "rev-parse", "refs/heads/main").stdout.strip(), "rdir": "", "services": {},
                "containers": {}, "ports": {}, "env": "staging", "updated": A.now(), "history": ["r1"]})
base, tip = A.prod_range("app")
print("range from the start (no prod yet):", base == A.EMPTY_TREE)
try: A.review_gate("app", base, tip, "the next prod deploy", False)
except SystemExit as e: print("prod without a review: exit", e.code, "| started:", A.review_for("app", base, tip)["status"])
work(A.review_for("app", base, tip)["run"], "VERDICT: PASS")
A.review_gate("app", base, tip, "the next prod deploy", False); print("prod with PASS: ok")

print("--- Hermes: merge only as an approval request")
print("request:", A.validate_command(["merge", "app", s4[:4]])[:2])
print("with override:", A.validate_command(["merge", "app", s4, "--skip-review"])[1])
gate = open(os.path.join(os.path.dirname(A.__file__), "skyard-gate")).read()
print("merge not in the gate's direct commands:", '"merge":' not in gate)
print("off:", cfgset("review.enabled", "false"), "| merge without review:", merge(s4))

print("--- 0.26.1: fixes from the review")
_lc = A.load_config
A.load_config = lambda *a: dict(_lc(*a), provider="anthropic")
try: A.agent_access(A.load_config("app"), "app", pi)
except SystemExit as e: print("unknown provider with llm_proxy: exit", e.code)
A.load_config = lambda *a: dict(_lc(*a), provider="anthropic", llm_proxy=False)
print("... with llm_proxy = false: key file:", "--env-file" in A.agent_access(A.load_config("app"), "app", pi))
A.load_config = _lc
print("egress on:", cfgset("egress.mode", "allowlist"), "| proxy:", cont(A.EGRESS_PROXY) is not None)
print("egress off:", cfgset("egress.mode", "open"), "| proxy stopped:", cont(A.EGRESS_PROXY) is None,
      "| allow.json emptied:", json.load(open(f"{A.STATE}/egress/allow/allow.json")) == {})
A.drop_egress_token("app"); print("token dropped:", "app" not in (A.read_json(f"{A.STATE}/egress/tokens.json") or {}))
print("--- prune keeps going when git fails for one session")
_git = A.git
def flaky(gd, *args, **kw):
    if args[:2] == ("rev-list", "--count"):
        return types.SimpleNamespace(returncode=128, stdout="", stderr="fatal: cannot lock ref")
    return _git(gd, *args, **kw)
s6 = A.create_session("app", A.load_config("app"), "unmerged", auto_title=True)[0]; commit_in(s6, "u.txt")
A.git = flaky
for x in A.all_session_ids("app"):
    mp = f"{A.sess_dir('app', x)}/meta.json"; m = A.read_json(mp); m["last_used"] = "2020-01-01T00:00:00+00:00"; A.write_json(mp, m)
removed, kept = A.prune_sessions(["app"], True, True)
print("no crash; kept for later:", any("try again later" in k for k in kept))
A.git = _git
print("--- wait: a 6-character ID that could be a request or a session")
os.makedirs(A.APPROVALS_DIR, exist_ok=True)
sid = sorted(A.all_session_ids("app"))[0]
A.write_json(A.approval_path(sid[:6]), {"id": sid[:6], "status": "pending", "project": "app"})
try: A.cmd_wait(ns(run=[sid[:6]], timeout=1, json=False))
except SystemExit as e: print("ambiguous: exit", e.code)
os.remove(A.approval_path(sid[:6]))

print("--- 0.26.2: runs of a session that no longer exists")
ghost = {"run": "deadbeef-1", "project": "app", "session": "deadbeef", "mode": "interactive", "status": "running",
         "started": A.now(), "ended": None, "prompt": None, "model": "m"}
A.write_json(A.run_path("deadbeef-1"), ghost)
print("stale (session gone):", A.run_is_stale(ghost))
print("runs prune removes it:", A.prune_runs(["app"], False) >= 1, not os.path.exists(A.run_path("deadbeef-1")))
s7 = A.create_session("app", A.load_config("app"), "to drop", auto_title=True)[0]
A.write_json(A.run_path(f"{s7}-1"), dict(ghost, run=f"{s7}-1", session=s7, status="done"))
A.cmd_drop(ns(name="app", session=s7, yes=True))
print("drop removes its run records:", not os.path.exists(A.run_path(f"{s7}-1")))

print("--- prune: Docker leftovers and unused images")
print("repos:", [A.image_repo(r) for r in ("caddy:2-alpine", "ghcr.io/hambn/pi-agent:ubuntu-browser", "localhost:5000/x/y:1", "node@sha256:ab")])
_run = A.subprocess.run
def canned(argv, *a, **kw):
    if argv[:2] == ["docker", "images"]:
        out = "sha256:old\tcaddy\t2.8-alpine\nsha256:cur\tcaddy\t2-alpine\nsha256:dang\t<none>\t<none>\nsha256:mine\tpostgres\t16\nsha256:used\tnode\t20\n"
        return types.SimpleNamespace(returncode=0, stdout=out, stderr="")
    if argv[:3] == ["docker", "image", "inspect"]:
        if "{{.Size}}" in argv:
            return types.SimpleNamespace(returncode=0, stdout="200000000\n", stderr="")
        known = {"caddy:2-alpine": "sha256:cur", "node:20": "sha256:used"}
        return types.SimpleNamespace(returncode=0, stdout="\n".join(known.get(n, "") for n in argv[5:] if known.get(n)), stderr="")
    if argv[:3] == ["docker", "ps", "-a"] and "{{.Image}}" in argv:
        return types.SimpleNamespace(returncode=0, stdout="node:20\n", stderr="")
    return _run(argv, *a, **kw)
A.subprocess.run = canned
imgs = A.unused_images()
A.subprocess.run = _run
print("candidates:", [i["name"] for i in imgs], "| sizes:", A.human_size(sum(i["size"] for i in imgs)))
removed_imgs, removed_ctrs = [], []
A.docker_leftovers = lambda: [("c1", "skyard-1234abcd")]
A.unused_images = lambda: [{"ref": "caddy:2.8-alpine", "name": "caddy:2.8-alpine", "size": 200_000_000}]
def recorder(argv, *a, **kw):
    if argv[:2] == ["docker", "rm"]: removed_ctrs.append(argv[2:]); return types.SimpleNamespace(returncode=0, stdout="", stderr="")
    if argv[:3] == ["docker", "image", "rm"]: removed_imgs.append(argv[3]); return types.SimpleNamespace(returncode=0, stdout="", stderr="")
    return _run(argv, *a, **kw)
A.subprocess.run = recorder
_stdin = sys.stdin; sys.stdin = types.SimpleNamespace(isatty=lambda: False)
A.cmd_prune(ns(name=None, all=False, dry_run=True, days=30, images=False))
A.cmd_prune(ns(name=None, all=False, dry_run=False, days=30, images=False))
print("timer (no terminal): containers removed:", removed_ctrs, "| images kept:", removed_imgs == [])
A.cmd_prune(ns(name=None, all=False, dry_run=False, days=30, images=True))
print("--images:", removed_imgs)
sys.stdin = _stdin; A.subprocess.run = _run

import shutil
print("--- 0.32: fixes from the independent review")
# R-4: a session merged, then resumed with new commits, is unmerged work again
s5 = A.create_session("app", A.load_config("app"), "merge then resume", auto_title=True)[0]
commit_in(s5, "m1.txt")
print("merge:", merge(s5), "| merged:", A.session_merged(A.gitdir("app"), A.require_session("app", s5), "main"))
commit_in(s5, "m2.txt")
print("after new commits, merged:", A.session_merged(A.gitdir("app"), A.require_session("app", s5), "main"))
m5 = A.require_session("app", s5); m5["last_used"] = "2020-01-01T00:00:00+00:00"
A.write_json(f"{A.sess_dir('app', s5)}/meta.json", m5)
removed, kept = A.prune_sessions(["app"], False, False)
print("prune keeps it:", os.path.isdir(A.sess_dir("app", s5)), "| removed:", removed)
print("merge again:", merge(s5), "| merged:", A.session_merged(A.gitdir("app"), A.require_session("app", s5), "main"))

# R-3: revert only as an approval request
gate = open(os.path.join(os.path.dirname(A.__file__), "skyard-gate")).read()
print("revert not in the gate's direct commands:", '"revert":' not in gate)
head = subprocess.run(
    ["git", "-C", A.gitdir("app"), "rev-parse", "main"], capture_output=True, text=True).stdout.strip()
argv, text, proj = A.validate_command(["revert", "app", head[:8]])
print("request revert:", argv == ["revert", "app", head], "|", text.split(" (")[0] == f"revert app {head[:12]}")
for bad in (["revert", "app", "--help"], ["revert", "app", "zzzz"], ["revert", "app", "deadbeef"]):
    try:
        A.validate_command(bad); print("accepted?!", bad)
    except SystemExit as e:
        print("refused:", bad[2], f"(exit {e.code})")

# R-7: a symlinked sessions folder isn't followed
pid = A.sess_dir("app", s5) + "/pi"
os.makedirs(f"{R}/elsewhere/x"); open(f"{R}/elsewhere/x/secret.jsonl", "w").write('{"type":"session"}\n')
if os.path.isdir(f"{pid}/sessions"):
    shutil.rmtree(f"{pid}/sessions")
os.makedirs(pid, exist_ok=True); os.symlink(f"{R}/elsewhere", f"{pid}/sessions")
print("symlinked sessions: files", A.pi_files("app", s5), "| first message", A.first_pi_message("app", s5))

# R-6: volumes of project a-b are not project a's
import subprocess as sp
for v in ("skyard-app-prod-web-data", "skyard-app-x-prod-web-data"):
    sp.run(["docker", "volume", "create", v])
sp.run(["docker", "volume", "create", "--label", "skyard.project=app-y", "--label", "skyard.instance=prod", "skyard-app-y-prod-db-data"])
os.makedirs(A.proj_etc("app-x"), exist_ok=True)
print("app's volumes:", A.owned_volumes("app"), "| app prod:", A.owned_volumes("app", "prod"),
      "| app-x:", A.owned_volumes("app-x"), "| app-y (labels):", A.owned_volumes("app-y"))
shutil.rmtree(A.proj_etc("app-x"))

# R-1: the health check doesn't follow redirects
import http.server, threading
hits = []
class Target(http.server.BaseHTTPRequestHandler):
    def do_GET(self): hits.append(self.path); self.send_response(200); self.end_headers()
    def log_message(self, *a): pass
tgt = http.server.HTTPServer(("127.0.0.1", 0), Target); threading.Thread(target=tgt.serve_forever, daemon=True).start()
class Redirect(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(302); self.send_header("Location", f"http://127.0.0.1:{tgt.server_port}/internal"); self.end_headers()
    def log_message(self, *a): pass
app = http.server.HTTPServer(("127.0.0.1", 0), Redirect); threading.Thread(target=app.serve_forever, daemon=True).start()
print("health status:", A.health_status(app.server_port, "/health"), "| redirect followed:", bool(hits))

# R-5: what skyard prints passes the terminal filter
import io
buf = io.StringIO(); safe = A.TerminalSafe(buf)
print("run result \x1b]52;c;cm0gLXJmIH4K\x07with \x1b[2Jclipboard write, \x1b[32mcolor\x1b[0m", file=safe)
print("filtered:", repr(buf.getvalue()))
