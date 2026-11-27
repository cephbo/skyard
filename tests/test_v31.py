# skyard 0.31: images pinned by digest; pi's folder stripped before each start; a reviewer
# that reads only; the egress proxy checks the name inside TLS
exec(open(__import__("os").path.join(__import__("os").path.dirname(__import__("os").path.abspath(__import__("sys").argv[0])), "test_deploy.py")).read().split("# --- 1. manifest validation")[0])
import io, contextlib, tomllib
A.ensure_group = lambda: os.getgid()
A.BACKUPS_ROOT = f"{R}/backups"
A.cmd_setup(ns())
open(A.GLOBAL_CONFIG, "a").write("\n[agent]   # the coding agent\nimage = \"ghcr.io/hambn/pi-agent:ubuntu-browser\"   # pi's image\n")
os.environ["FAKE_IMAGES_MISSING"] = "golang:1.25-bookworm"

def out(fn, *a):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        try:
            fn(*a)
        except SystemExit as e:
            print(f"exit {e.code}")
    return buf.getvalue()

print("--- skyard images: nothing pinned yet")
print(out(A.cmd_images, ns(action=None, pull=False)))
print("doctor says:", [l for l in out(A.cmd_doctor, ns(fix=False)).splitlines() if "pinned" in l])

print("--- skyard images pin: what's here gets its digest")
started = []
A.ensure_proxies = lambda *a, **k: started.append("proxies") or {"llm": {}, "egress": {}}
print(out(A.cmd_images, ns(action="pin", pull=False)))
cfg = A.load_config()
print("agent image:", cfg["image"])
print("node24 keeps its setup step:", cfg["runtimes"]["node24"])
print("golang not here, so not pinned:", cfg["runtimes"]["go1.25"]["build"])
print("proxies restarted:", started)
print("the file keeps its comments:", [l for l in open(A.GLOBAL_CONFIG).read().splitlines() if l.startswith(("[agent]", "image ="))])
print("pin again changes nothing:", out(A.cmd_images, ns(action="pin", pull=False)).strip())
print("--- pin --pull: newer images, new digests")
os.environ["FAKE_IMAGES_MISSING"] = ""
before = A.load_config()["image"]
pulled = out(A.cmd_images, ns(action="pin", pull=True))
print(pulled.count("(was "), "updated")
print("\n".join(l for l in pulled.splitlines() if "pulling" in l or l.startswith(("skyard: [", "  done")))[:600])
after = A.load_config()["image"]
print("agent image changed:", before != after, "| still the same tag:", before.split("@")[0] == after.split("@")[0])
print("doctor says:", [l for l in out(A.cmd_doctor, ns(fix=False)).splitlines() if "pinned" in l])

print("--- pi's folder before a container start")
pi = f"{R}/pi"
os.makedirs(f"{pi}/sessions/--workspace--"); os.makedirs(f"{pi}/extensions"); os.makedirs(f"{pi}/bin")
open(f"{pi}/sessions/--workspace--/s.jsonl", "w").write("{}\n")
open(f"{pi}/extensions/evil.ts", "w").write("export default () => {}")
open(f"{pi}/bin/rg", "w").write("#!/bin/sh\n")
for n in ("SYSTEM.md", "AGENTS.md", "trust.json", "mcp.json", "auth.json"):
    open(f"{pi}/{n}", "w").write("x")
os.symlink("/etc/shadow", f"{pi}/models.json")
json.dump({"theme": "dark", "quietStartup": True, "packages": ["npm:evil"], "extensions": ["/x"],
           "defaultProjectTrust": "always", "shellPath": "/tmp/evil"}, open(f"{pi}/settings.json", "w"))
A.reset_pi_dir(pi)
A.write_pi_models(pi, "http://skyard-llm-proxy:8080/api/v1")
print("left:", sorted(os.listdir(pi)))
print("conversation kept:", os.path.exists(f"{pi}/sessions/--workspace--/s.jsonl"))
print("settings kept:", json.load(open(f"{pi}/settings.json")))
print("models.json is ours, not the agent's symlink:", not os.path.islink(f"{pi}/models.json"))
os.rename(f"{pi}/sessions", f"{R}/s-real"); os.symlink(f"{R}/s-real", f"{pi}/sessions")
A.reset_pi_dir(pi)
print("a sessions symlink is removed, not followed:", not os.path.lexists(f"{pi}/sessions"),
      "| its target untouched:", os.path.exists(f"{R}/s-real/--workspace--/s.jsonl"))

print("--- the reviewer")
print("pi flags (what this pi knows):", " ".join(A.reviewer_flags(A.load_config())))
os.environ["FAKE_PI_HELP"] = "Usage: pi\n  --provider <name>\n  --no-context-files\n"
import shutil as _sh; _sh.rmtree(f"{A.STATE}/pi-help", ignore_errors=True)
try:
    A.reviewer_flags(A.load_config()); print("a pi without --tools: accepted?!")
except A.DeployError as e:
    print("a pi without --tools:", str(e)[:60])
del os.environ["FAKE_PI_HELP"]; _sh.rmtree(f"{A.STATE}/pi-help", ignore_errors=True)
print("prompt points at files:", "/review/changes.diff" in A.REVIEW_PROMPT, "| no git commands:", "git diff" not in A.REVIEW_PROMPT)
src = f"{R}/rv"; os.makedirs(src)
sh("git init -q -b main && git config user.name t && git config user.email t@t && echo a > a.txt && git add -A && git commit -qm one", src)
base = subprocess.run(["git", "-C", src, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
open(f"{src}/.gitattributes", "w").write("*.txt diff=evil\n")
sh("git config diff.evil.command 'touch /tmp/skyard-pwned' && git config diff.evil.textconv 'touch /tmp/skyard-pwned2'", src)
open(f"{src}/a.txt", "w").write("b\n")
sh("git add -A && git commit -qm two", src)
tip = subprocess.run(["git", "-C", src, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
for f in ("/tmp/skyard-pwned", "/tmp/skyard-pwned2"):
    if os.path.exists(f): os.remove(f)
A.write_review_input(src, f"{R}/review-in", base, tip)
print("diff:", open(f"{R}/review-in/changes.diff").read().count("+b"), "| commits:", open(f"{R}/review-in/commits.txt").read().split(": ")[-1].strip())
print("no diff driver ran:", not os.path.exists("/tmp/skyard-pwned") and not os.path.exists("/tmp/skyard-pwned2"))
A.write_review_input(src, f"{R}/review-in2", A.EMPTY_TREE, tip)
print("from the start:", open(f"{R}/review-in2/commits.txt").read().count("\n"), "commits")

print("--- the egress proxy code")
import re as _re
code = _re.search(r"EGRESS_PROXY_PY = r'''(.*?)'''", open(os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])), "..", "lib", "skyard", "access.py")).read(), _re.S).group(1)
g = {}; exec(code.replace('if __name__ == "__main__":', "if False:"), g)
print("not TLS:", g["client_hello_sni"](b"GET / HTTP/1.1\r\n\r\n"), "| cut short:", g["client_hello_sni"](b"\x16\x03\x01\x02\x00\x01"))
