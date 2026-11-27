# skyard 0.34: skyard images check (newer images, without pulling), the weekly check, Hermes notified once
exec(open(__import__("os").path.join(__import__("os").path.dirname(__import__("os").path.abspath(__import__("sys").argv[0])), "test_deploy.py")).read().split("# --- 1. manifest validation")[0])
import io, contextlib, email.message, hashlib, urllib.error, urllib.parse
A.ensure_group = lambda: os.getgid()
A.BACKUPS_ROOT = f"{R}/backups"
A.cmd_setup(ns())
A.ensure_proxies = lambda *a, **k: {"llm": {}, "egress": {}}

def out(fn, *a):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        try:
            fn(*a)
        except SystemExit as e:
            print(f"exit {e.code}")
    return buf.getvalue()

print("--- image references, as docker reads them")
for ref in ("python:3.12-slim", "caddy:2-alpine@sha256:" + "a" * 64, "ghcr.io/hambn/pi-agent:ubuntu-browser",
            "user/app", "localhost:5000/x/y:1", "registry.example.org:8443/team/img"):
    print(f"  {ref[:40]:40} -> {A.parse_image_ref(ref)}")

print("--- a registry that wants a token (like Docker Hub and ghcr.io)")
LATEST = {}          # repo:tag -> digest the registry has now
REQUESTS = []
class Resp:
    def __init__(self, headers, body=b""):
        self.headers = email.message.Message()
        for k, v in headers.items():
            self.headers[k] = v
        self._body = body
    def read(self, *a): return self._body
    def __enter__(self): return self
    def __exit__(self, *a): return False
def fake_urlopen(req, timeout=None):
    url = req if isinstance(req, str) else req.full_url
    REQUESTS.append(url.split("?")[0])
    if url.startswith("https://auth.example/token"):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        return Resp({}, json.dumps({"token": "tok-" + q["scope"][0]}).encode())
    p = urllib.parse.urlparse(url)
    repo, tag = p.path[len("/v2/"):].split("/manifests/")
    if req.get_header("Authorization") != f"Bearer tok-repository:{repo}:pull":
        h = email.message.Message()
        h["WWW-Authenticate"] = f'Bearer realm="https://auth.example/token",service="{p.netloc}",scope="repository:{repo}:pull"'
        raise urllib.error.HTTPError(url, 401, "Unauthorized", h, None)
    if req.get_method() != "HEAD" or "manifest.list" not in req.get_header("Accept"):
        raise AssertionError("expected a HEAD asking for manifest lists")
    if f"{repo}:{tag}" not in LATEST:
        raise urllib.error.HTTPError(url, 404, "Not Found", email.message.Message(), None)
    return Resp({"Docker-Content-Digest": LATEST[f"{repo}:{tag}"]})
A.urllib.request.urlopen = fake_urlopen
def digest(s): return "sha256:" + hashlib.sha256(s.encode()).hexdigest()

# pinned: what's configured now (the fake docker's local digests)
print(out(A.cmd_images, ns(action="pin", pull=False, json=False)).splitlines()[-1])
cfg = A.load_config()
for where, _, _, ref in A.configured_images(cfg):
    reg, repo, tag = A.parse_image_ref(ref)
    LATEST[f"{repo}:{tag}"] = ref.split("@")[1] if "@" in ref else digest(ref)
LATEST["library/caddy:2-alpine"] = digest("caddy, newer")
LATEST["hambn/pi-agent:ubuntu-browser"] = digest("pi-agent, newer")
del LATEST["library/golang:1.25-bookworm"]
print(out(A.cmd_images, ns(action="check", pull=False, json=False)))
print("token asked once per image, then the manifest again:", REQUESTS[:3])

print("--- the timer: every check_days, Hermes told once per new set of updates")
sent = []
A.notify = lambda cfg, payload, kind="run": (sent.append(payload), (True, "HTTP 200"))[1]
os.remove(A.images_state_path())
A.scheduled_images_check(A.load_config())
print("notified:", len(sent), "|", sent[-1]["status"], "|", sent[-1]["task"])
print(sent[-1]["message"])
A.scheduled_images_check(A.load_config())
print("again the same day: nothing new:", len(sent))
st = A.read_json(A.images_state_path()); st["checked"] = "2020-01-01T00:00:00+00:00"; A.write_json(A.images_state_path(), st)
A.scheduled_images_check(A.load_config())
print("a week later, same updates: not told again:", len(sent))
LATEST["library/python:3.12-slim"] = digest("python, newer")
st = A.read_json(A.images_state_path()); st["checked"] = "2020-01-01T00:00:00+00:00"; A.write_json(A.images_state_path(), st)
A.scheduled_images_check(A.load_config())
print("one more update: told again:", len(sent), "|", sent[-1]["status"])
conf({"images.check_days": 0})
st = A.read_json(A.images_state_path()); st["checked"] = "2020-01-01T00:00:00+00:00"; A.write_json(A.images_state_path(), st)
A.scheduled_images_check(A.load_config())
print("check_days = 0: no check:", len(sent), "| state untouched:", A.read_json(A.images_state_path())["checked"][:4])
print("doctor:", [l for l in out(A.cmd_doctor, ns(fix=False)).splitlines() if "newer image" in l])
print("in a project: refused:", end=" ")
open(f"{A.proj_etc('x')}/project.toml", "w").write('[images]\ncheck_days = 1\n') if os.makedirs(A.proj_etc('x'), exist_ok=True) is None else None
print(out(A.load_config, "x").strip().split(": ", 1)[-1])
