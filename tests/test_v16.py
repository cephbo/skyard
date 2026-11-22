# skyard 0.16: skyard edit and skyard shell in the session container
exec(open(__import__("os").path.join(__import__("os").path.dirname(__import__("os").path.abspath(__import__("sys").argv[0])), "test_deploy.py")).read().split("# --- 1. manifest validation")[0])
import builtins, hashlib, io, tarfile
A.BACKUPS_ROOT = f"{R}/backups"
A.ensure_group = lambda: os.getgid()
A.AGENT_UID, A.AGENT_GID = os.getuid(), os.getgid()
A.EDITOR_ROOT = f"{R}/editor"
A.cmd_setup(ns())
with open(A.GLOBAL_CONFIG, "a") as f:
    f.write('editor_git_name = "Cedric"\neditor_git_email = "c@example.org"\n')
src = f"{R}/src"; os.makedirs(src)
sh("git init -q -b main && git config user.name t && git config user.email t@t && echo a > a.txt && git add -A && git commit -qm init", src)
A.cmd_init(ns(name="app", source=src, branch=None))
A.preflight = lambda *a, **k: None
sys.stdin = types.SimpleNamespace(isatty=lambda: True)
A.tailscale_info = lambda cfg: (None, None)
A.share_set = lambda port, on: None
HOME = f"{R}/home"; A.owner_home = lambda: HOME
LOG = os.environ["FAKE_DOCKER_LOG"] = f"{R}/docker.log"
def last(word):
    return [l for l in open(LOG).read().splitlines() if l.startswith(word)][-1]

print("--- editor tools: pinned archives, checksums, helper files")
def tgz(files):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, text in files.items():
            data = text.encode(); ti = tarfile.TarInfo(name); ti.size = len(data); ti.mode = 0o755
            tf.addfile(ti, io.BytesIO(data))
    return buf.getvalue()
arch = {"nvim": tgz({"nvim-linux-x86_64/bin/nvim": "#!/bin/sh\n"}), "lazygit": tgz({"lazygit": "#!/bin/sh\n"})}
for tool, data in arch.items():
    open(f"{R}/{tool}.tgz", "wb").write(data)
    A.EDITOR_TOOLS[tool] = {"version": "1.0", "url": f"file://{R}/{tool}.tgz", "sha256": hashlib.sha256(data).hexdigest()}
d = A.ensure_editor_tools()
print("bin:", sorted(os.listdir(f"{d}/bin")), "| links ok:", os.path.isfile(f"{d}/bin/nvim") and os.path.isfile(f"{d}/bin/lazygit"))
print("files:", sorted(f for f in os.listdir(d) if f != "bin" and not f.startswith(("nvim", "lazygit"))))
mtime = os.stat(f"{d}/tools.json").st_mtime_ns
A.ensure_editor_tools(); print("second call keeps it:", os.stat(f"{d}/tools.json").st_mtime_ns == mtime)
A.EDITOR_TOOLS["lazygit"] = dict(A.EDITOR_TOOLS["lazygit"], version="1.1", sha256="0" * 64)
try:
    A.ensure_editor_tools()
except A.DeployError as e:
    print("bad checksum:", e, "| old tools kept:", os.path.isfile(f"{d}/tools.json"))
A.EDITOR_TOOLS["lazygit"] = dict(A.EDITOR_TOOLS["lazygit"], version="1.0", sha256=hashlib.sha256(arch["lazygit"]).hexdigest())

def edit(kind="edit", **kw):
    args = dict(name="app", session=None, continue_=False, new=False, share=False, clean=False,
                no_sync=False, no_tmux=False, workstation="laptop")
    if kind == "shell":
        args.pop("clean"); args.pop("no_sync")
    args.update(kw)
    try:
        (A.cmd_edit if kind == "edit" else A.cmd_shell)(ns(**args)); return 0
    except SystemExit as e:
        return e.code
answers = []
builtins.input = lambda prompt="": answers.pop(0) if answers else ""

print("--- no sessions yet: the picker offers only a new one; an unknown answer aborts")
answers[:] = ["x"]
print("exit:", edit())
print("--- --new: a session by hand, config synced from the workstation copy")
os.makedirs(f"{HOME}/.cache/skyard/nvim/laptop/lua"); open(f"{HOME}/.cache/skyard/nvim/laptop/init.lua", "w").write("-- mine\n")
os.makedirs(f"{HOME}/.cache/skyard/nvim/laptop/.git")
print("exit:", edit(new=True))
s1 = A.latest_session("app")["session"]
print("title:", A.require_session("app", s1)["title"])
print("config in the project's editor dir:", sorted(os.listdir(f"{A.EDITOR_ROOT}/laptop/app/config/nvim")))
start = last("run -d")
print("mounts:", [a.replace(R, "R") for a in start.split() if ":/editor" in a])
print("exec:", last("exec -it").split(f"skyard-sess-app-{s1} ")[1])
env = open(f"{A.EDITOR_ROOT}/laptop/app/env").read()
print("env:", "GIT_AUTHOR_NAME=Cedric" in env, "GIT_COMMITTER_EMAIL=c@example.org" in env, "SKYARD_DEV_URL=http://localhost:30000" in env)

print("--- --clean, --no-tmux, shell")
edit(session=s1, clean=True); print("clean:", last("exec -it").split(f"skyard-sess-app-{s1} ")[1])
edit(session=s1, no_tmux=True); print("no tmux:", last("exec -it").split(f"skyard-sess-app-{s1} ")[1])
edit("shell", session=s1); print("shell:", last("exec -it").split(f"skyard-sess-app-{s1} ")[1])
with open(A.GLOBAL_CONFIG, "a") as f:
    f.write("editor_tmux = false\n")
edit("shell", session=s1); print("editor_tmux = false:", last("exec -it").split(f"skyard-sess-app-{s1} ")[1])

print("--- --no-sync")
open(f"{HOME}/.cache/skyard/nvim/laptop/init.lua", "w").write("-- changed\n")
edit(session=s1, no_sync=True)
print("kept the last copy:", open(f"{A.EDITOR_ROOT}/laptop/app/config/nvim/init.lua").read().strip())
print("no copy for a new workstation:", edit(session=s1, no_sync=True, workstation="desktop"))
edit(session=s1); print("synced again:", open(f"{A.EDITOR_ROOT}/laptop/app/config/nvim/init.lua").read().strip())

print("--- which session: the one running, otherwise ask")
s2 = A.create_session("app", A.load_config("app"), "second")[0]
answers[:] = ["2"]
print("none running, picked 2:", edit(), "->", A.latest_session("app")["session"] in (s1, s2))
cfg = A.load_config("app")
other = A.enter_session("app", s2, cfg, workstation="laptop")
edit(); print("one running -> it:", last("exec -it").split()[4] == f"skyard-sess-app-{s2}")
other2 = A.enter_session("app", s1, cfg, workstation="laptop")
answers[:] = [""]
print("several running, no answer:", edit())
answers[:] = ["n"]
print("several running, n:", edit(), "| sessions now:", len(os.listdir(f"{A.STATE}/app/sessions")))
A.leave_session(other); A.leave_session(other2)

print("--- a container started from another workstation keeps its setup")
other = A.enter_session("app", s1, cfg, workstation="desktop")
open(f"{HOME}/.cache/skyard/nvim/laptop/init.lua", "w").write("-- laptop v3\n")
edit(session=s1)
print("laptop copy not touched while desktop's container runs:",
      open(f"{A.EDITOR_ROOT}/laptop/app/config/nvim/init.lua").read().strip())
A.leave_session(other)

print("--- without a terminal")
sys.stdin = types.SimpleNamespace(isatty=lambda: False)
print("exit:", edit(session=s1))
