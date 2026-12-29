# skyard 0.30: config files in sections; converting the flat files of 0.29; strict keys; review.model required
exec(open(__import__("os").path.join(__import__("os").path.dirname(__import__("os").path.abspath(__import__("sys").argv[0])), "test_deploy.py")).read().split("# --- 1. manifest validation")[0])
import tomllib
A.ensure_group = lambda: os.getgid()
A.BACKUPS_ROOT = f"{R}/backups"
A.ensure_proxies = lambda *a, **k: {"llm": {}, "egress": {}}   # not what this tests
here = os.path.dirname(os.path.abspath(sys.argv[0]))

def attempt(fn, *args):
    try:
        return fn(*args)
    except SystemExit as e:
        return f"exit {e.code}"

print("config template:", A.global_template().startswith("# Global settings"),
      "| parses:", bool(tomllib.loads(A.global_template())))

print("--- the 0.29 template plus what an owner typically adds, converted by setup")
old = open(f"{here}/fixtures-0.29-skyard.toml").read().replace(
    'env_file = "/etc/skyard/secrets/openrouter.env"', f'env_file = "{A.ETC}/secrets/openrouter.env"')
old = old.replace("# app_domain = \"app.example.com\"", 'app_domain = "app.example.com"')
old += f'''
[notify.runs]
url = "http://127.0.0.1:8644/webhooks/skyard-runs"
secret_file = "/etc/skyard/secrets/hermes-runs.secret"

[runtimes."python3.14"]
build = "python:3.14-slim"
run = "python:3.14-slim"
'''
open(A.GLOBAL_CONFIG, "w").write(old)
print("old layout refused:", attempt(A.load_config))
src = f"{R}/src"; os.makedirs(src)
sh("git init -q -b main && git config user.name t && git config user.email t@t && echo a > a.txt && git add -A && git commit -qm init", src)
os.makedirs(f"{A.PROJECTS_ETC}/shop"); sh(f"git init -q --bare {A.gitdir('shop')}", R)
open(f"{A.PROJECTS_ETC}/shop/project.toml", "w").write('''# Project "shop". Any key from /etc/skyard/skyard.toml can be overridden here.

branch = "main"
upstream = "https://github.com/alice/shop"

model = "openai/gpt-x"
review = true
egress = "allowlist"
egress_allow = "api.stripe.com, .example.org"
dev_command = "npm run dev -- --port $PORT"
domain = "shop.example.com"
env_file = "/somewhere/else.env"

[github]
repo = "alice/shop"
merge_method = "squash"
''')
A.cmd_setup(ns())
print("backups:", sorted(f for f in os.listdir(A.ETC) if f.endswith(".bak")),
      os.path.exists(f"{A.PROJECTS_ETC}/shop/project.toml.0.29.bak"))
g = A.load_config()
print("global:", {k: g[k] for k in ("model", "review_model", "app_domain", "env_file", "github_env", "dns")})
print("runtimes kept:", g["runtimes"]["python3.14"], "| built-in too:", "node24" in g["runtimes"])
print("notify kept:", g["notify"])
c = A.load_config("shop")
print("project:", {k: c[k] for k in ("model", "review", "egress", "egress_allow", "dev_command", "domain", "branch", "upstream")})
print("github kept:", c["github"])
print("a project can't move the API key file: env_file =", c["env_file"] == g["env_file"])
print(open(f"{A.PROJECTS_ETC}/shop/project.toml").read())
print("--- the converted skyard.toml")
print(open(A.GLOBAL_CONFIG).read())
before = open(A.GLOBAL_CONFIG).read(), open(f"{A.PROJECTS_ETC}/shop/project.toml").read()
print("setup again changes nothing:", A.migrate_configs() == [] and
      before == (open(A.GLOBAL_CONFIG).read(), open(f"{A.PROJECTS_ETC}/shop/project.toml").read()))

print("--- strict: typos, wrong places, wrong types")
def with_global(section, key, value):
    text = open(A.GLOBAL_CONFIG).read()
    open(A.GLOBAL_CONFIG, "w").write(A.toml_set(text, section, key, value))
    r = attempt(A.load_config)
    open(A.GLOBAL_CONFIG, "w").write(text)
    return r if isinstance(r, str) else "accepted"
print("typo in a key:", with_global("review", "modle", "x"))
print("typo in a section:", with_global("reveiw", "model", "x"))
print("wrong type:", with_global("test", "prod", "yes"))
print("right type:", with_global("test", "prod", False))
text = open(A.GLOBAL_CONFIG).read()
open(A.GLOBAL_CONFIG, "w").write(A.toml_set(text, "deploy", "domain", "x.io"))
print("domain in skyard.toml:", attempt(A.load_config))
open(A.GLOBAL_CONFIG, "w").write(text)
pt = f"{A.PROJECTS_ETC}/shop/project.toml"
ptext = open(pt).read()
open(pt, "w").write(A.toml_set(ptext, "secrets", "llm", "/tmp/x.env"))
print("secrets in project.toml:", attempt(A.load_config, "shop"))
open(pt, "w").write(ptext)
open(A.GLOBAL_CONFIG, "w").write(A.toml_set(text, "egress", "allow", "a.com"))
print("egress.allow must be a list:", attempt(A.load_config))
open(A.GLOBAL_CONFIG, "w").write(text)

print("--- skyard config")
A.cmd_config(ns(name="shop", action="set", key="review.model", value="anthropic/claude-x", json=False))
print("unknown key:", attempt(A.cmd_config, ns(name="shop", action="set", key="review.modle", value="x", json=False)))
print("old flat name:", attempt(A.cmd_config, ns(name="shop", action="set", key="review", value="true", json=False)))
A.cmd_config(ns(name="shop", action="set", key="egress.allow", value="a.com b.org", json=False))
print("[review] in project.toml:", tomllib.load(open(pt, "rb"))["review"])
A.cmd_config(ns(name="shop", json=False, action=None, key=None, value=None))
import io, contextlib
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    A.cmd_config(ns(name="shop", json=True, action=None, key=None, value=None))
d = json.loads(buf.getvalue())
print("--json in sections:", d["agent"]["model"], d["review"], d["egress"]["allow"], d["test"])

print("--- review.model is required")
A.cmd_config(ns(name="shop", action="unset", key="review.model", value=None, json=False))
text = open(A.GLOBAL_CONFIG).read()
open(A.GLOBAL_CONFIG, "w").write(A.toml_set(text, "review", "model", None))
A.cmd_init(ns(name="app", source=src, branch=None))
A.cmd_config(ns(name="app", action="set", key="review.enabled", value="true", json=False))
print("gate without a model:", attempt(A.review_gate, "app", "a" * 40, "b" * 40, "session x", False))
print("no background review without a model:", A.maybe_review("app", "abcdef12") is None)
print("doctor:")
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    attempt(A.cmd_doctor, ns(fix=False))
print("\n".join(l for l in buf.getvalue().splitlines() if "model" in l))
open(A.GLOBAL_CONFIG, "w").write(A.toml_set(text, "review", "model", g["model"]))
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    attempt(A.cmd_doctor, ns(fix=False))
print("\n".join(l for l in buf.getvalue().splitlines() if "model" in l))
