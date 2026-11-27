import importlib.machinery, importlib.util, os, subprocess, sys, types, shutil, json
R = sys.argv[1]
spec = importlib.util.spec_from_loader("skyard", importlib.machinery.SourceFileLoader("skyard", os.environ.get("SKYARD_CLI") or os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])), "..", "bin", "skyard")))
A = importlib.util.module_from_spec(spec); spec.loader.exec_module(A)
for k in ["ETC","GIT_ROOT","WS_ROOT","STATE"]:
    pass
A.ETC=f"{R}/etc"; A.GLOBAL_CONFIG=f"{A.ETC}/skyard.toml"; A.PROJECTS_ETC=f"{A.ETC}/projects"
A.GIT_ROOT=f"{R}/git"; A.WS_ROOT=f"{R}/ws"; A.STATE=f"{R}/state"; A.RUNS_DIR=f"{A.STATE}/runs"
A.TMP_DIR=f"{A.STATE}/tmp"; A.AUDIT_LOG=f"{R}/log/audit.jsonl"
def conf(values, path=None):
    """Set section.key values in a config file (default: skyard.toml), like the owner would."""
    path = path or A.GLOBAL_CONFIG
    text = open(path).read() if os.path.exists(path) else ""
    for k, v in values.items():
        sec, key = k.rsplit(".", 1)
        text = A.toml_set(text, sec, key, v)
    open(path, "w").write(text)
def fake_sandbox(cfg, workspace, script, mounts=(), timeout=300):
    for m in mounts:
        host, cont = m.split(":")[:2]
        script = script.replace(cont, host)
    return subprocess.run(["sh","-c",script], cwd=workspace, capture_output=True, text=True,
        env={**os.environ, "GIT_CONFIG_COUNT":"1","GIT_CONFIG_KEY_0":"safe.directory","GIT_CONFIG_VALUE_0":"*"})
A.sandbox_sh = fake_sandbox
def ns(**kw): return types.SimpleNamespace(**kw)
SAFE={**os.environ,"GIT_CONFIG_COUNT":"1","GIT_CONFIG_KEY_0":"safe.directory","GIT_CONFIG_VALUE_0":"*"}
sh = lambda c, cwd=None: subprocess.run(c, shell=True, cwd=cwd, check=True, capture_output=True, text=True, env=SAFE).stdout
os.makedirs(f"{R}/etc/secrets", exist_ok=True)
# source repo
src=f"{R}/src"; os.makedirs(src)
sh("git init -q -b main && git config user.name t && git config user.email t@t && echo a > a.txt && git add . && git commit -qm init", src)
os.environ.pop("SUDO_USER", None)
A.cmd_init(ns(name="project", source=src, branch=None))
print("--- config files"); print(open(f"{A.PROJECTS_ETC}/project/project.toml").read())
cfg = A.load_config("project")
s, meta = A.create_session("project", cfg, "add b")
ws = A.ws_dir("project", s)
print("--- session", s, sh("git branch --show-current", ws).strip(), sh("git remote", ws).strip() or "(no remotes)")
A.refresh_upstream("project", s, meta, cfg)
A.prepare_pi_dir("project", s, meta)
print("--- AGENTS.md head:", open(f"{A.sess_dir('project',s)}/pi/AGENTS.md").read().splitlines()[2])
# agent work: one commit + uncommitted change
sh("git -c safe.directory='*' -c user.name=x -c user.email=x commit -qm 'x' --allow-empty", ws)
sh("echo b > b.txt && git -c safe.directory='*' add b.txt && git -c safe.directory='*' commit -qm 'add b'", ws)
open(f"{ws}/c.txt","w").write("c\n")
print("--- export ahead:", A.export_branch("project", s, meta, cfg))
A.cmd_branches(ns(name="project", json=False))
A.cmd_diff(ns(name="project", session=s, stat=True))
# main moves meanwhile (simulate user push)
gd=A.gitdir("project")
A.cmd_merge(ns(name="project", session=s))
head = sh(f"git --git-dir={gd} rev-parse main").strip()
print("--- log after merge"); print(sh(f"git --git-dir={gd} log --oneline --graph main"))
A.cmd_revert(ns(name="project", commit=head[:10]))
print(sh(f"git --git-dir={gd} log --oneline main | head -2"))
print("files on main:", sh(f"git --git-dir={gd} ls-tree --name-only main").split())
# conflict case
s2, m2 = A.create_session("project", cfg, "conflict")
ws2 = A.ws_dir("project", s2)
sh("echo agent > a.txt && git -c safe.directory='*' commit -qam 'agent edits a'", ws2)
A.export_branch("project", s2, m2, cfg)
tmpc=f"{R}/tmpclone"; sh(f"git clone -q {gd} {tmpc} && cd {tmpc} && git config user.name u && git config user.email u@u && echo user > a.txt && git commit -qam 'user edits a' && git push -q origin main")
A.cmd_branches(ns(name="project", json=False))
try: A.cmd_merge(ns(name="project", session=s2))
except SystemExit as e: print("merge refused, exit", e.code)
# force push protection
r=subprocess.run(f"cd {tmpc} && git reset -q --hard HEAD~1 && git push -q -f origin main", shell=True, capture_output=True, text=True)
print("force push rc:", r.returncode, r.stderr.strip().splitlines()[-1] if r.stderr else "")
A.cmd_drop(ns(name="project", session=s2))
A.cmd_sessions(ns(name="project", json=False))
print("--- audit actions:", [json.loads(l)["action"] for l in open(A.AUDIT_LOG)])
