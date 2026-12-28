# skyard 0.46: skyard-gate behaviour in both modes (SSH and root/MCP)
import contextlib, importlib.machinery, importlib.util, io, os, shlex, sys

HERE = os.path.dirname(os.path.abspath(sys.argv[0]))
spec = importlib.util.spec_from_loader(
    "skyard_gate",
    importlib.machinery.SourceFileLoader("skyard_gate", os.path.join(HERE, "..", "bin", "skyard-gate")))
G = importlib.util.module_from_spec(spec); spec.loader.exec_module(G)

class Captured(Exception):
    pass

def run(args, root, stdin=""):
    got = {"path": None, "argv": None, "actor": None}
    out, err = io.StringIO(), io.StringIO()
    old_argv, old_env, old_stdin = sys.argv, os.environ.get("SSH_ORIGINAL_COMMAND"), sys.stdin
    old_execv, old_euid = G.os.execv, G.os.geteuid
    old_actor = os.environ.pop("SKYARD_ACTOR", None)
    def ex(path, argv):
        got.update(path=path, argv=list(argv), actor=os.environ.get("SKYARD_ACTOR"))
        raise Captured()
    G.os.execv = ex
    G.os.geteuid = lambda: 0 if root else 1000
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                if root:
                    sys.argv = ["skyard-gate", *args]
                    G.main()
                else:
                    os.environ["SSH_ORIGINAL_COMMAND"] = shlex.join(args)
                    sys.stdin = io.StringIO(stdin)
                    G.main()
            except Captured:
                pass
            except SystemExit as e:
                got["exit"] = e.code
    finally:
        G.os.execv, G.os.geteuid = old_execv, old_euid
        sys.argv = old_argv
        if old_env is None: os.environ.pop("SSH_ORIGINAL_COMMAND", None)
        else: os.environ["SSH_ORIGINAL_COMMAND"] = old_env
        sys.stdin = old_stdin
        if old_actor is None: os.environ.pop("SKYARD_ACTOR", None)
        else: os.environ["SKYARD_ACTOR"] = old_actor
    got.update(out=out.getvalue(), err=err.getvalue(), exit=got.get("exit", 0))
    return got

def accepted(args, root, **kw):
    r = run(args, root, **kw)
    assert r["path"], f"refused {root} {args}: {r['err']}"
    return r

def refused(args, root, needle=None, **kw):
    r = run(args, root, **kw)
    assert not r["path"], f"accepted {root} {args}"
    assert r["exit"] == 2, f"unexpected exit {root} {args}: {r['exit']}"
    if needle: assert needle in r["err"], f"{needle!r} not in {r['err']!r} for {root} {args}"
    return r

print("--- help")
for root in (False, True):
    r = run([], root)
    assert r["exit"] == 0 and "allowed:" in r["out"] and not r["path"]
    assert run(["help"], root)["exit"] == 0

print("--- both entry paths")
r = accepted(["projects", "--json"], True)
assert r["path"] == G.SKYARD and r["argv"] == [G.SKYARD, "projects", "--json"] and r["actor"] == "mcp"
r = accepted(["projects", "--json"], False)
assert r["path"] == G.SUDO and r["argv"] == ["sudo", "-n", G.SKYARD, "projects", "--json"] and r["actor"] is None
r = accepted(["request", "--json", "config", "app", "set", "agent.model", "x"], True)
assert r["argv"][1:] == ["request", "--json", "config", "app", "set", "agent.model", "x"]
assert r["actor"] == "mcp"

print("--- every allowed command and flag")
BASE = {
    "projects": ["projects"], "run": ["run", "app"], "runs": ["runs", "app"],
    "test": ["test", "app", "abcdef12"], "db": ["db", "app"], "backups": ["backups", "app"],
    "fix": ["fix", "app", "abcdef12"], "maintain": ["maintain", "app"],
    "status": ["status", "app", "staging"], "stop": ["stop", "app", "staging"],
    "wait": ["wait", "abc123"], "sessions": ["sessions", "app"],
    "title": ["title", "app", "abcdef12", "new", "title"], "branches": ["branches", "app"],
    "diff": ["diff", "app", "abcdef12"], "rebase": ["rebase", "app", "abcdef12"],
    "log": ["log", "app"], "logs": ["logs", "app", "staging"], "sync": ["sync", "app", "abcdef12"],
    "audit": ["audit"], "costs": ["costs"], "config": ["config", "app"], "doctor": ["doctor"],
    "deploy": ["deploy", "app", "staging"], "deploy-setup": ["deploy-setup", "app"],
    "rollback": ["rollback", "app", "staging"], "undeploy": ["undeploy", "app", "preview-abcdef12"],
    "deployments": ["deployments"], "env": ["env", "app", "staging"],
    "approve": ["approve", "abc123", "123456"], "requests": ["requests"], "reject": ["reject", "abc123"],
    "auth": ["auth", "app", "prod", "list"],
}
assert set(BASE) == set(G.FLAGS) - {"request"}
for cmd, base in BASE.items():
    with_value, plain = G.FLAGS[cmd]
    for root in (False, True):
        args = list(base)
        if cmd == "run":
            args += ["-p", "-"]
        accepted(args, root)
        for flag in sorted(with_value):
            if root and cmd == "run" and flag == "--prompt":
                refused([*base, flag, "-"], root)      # root mode: exactly -p -
                continue
            val = "-" if cmd == "run" and flag in ("-p", "--prompt") else "x"
            args = list(base) + [flag, val]
            if cmd == "run" and flag not in ("-p", "--prompt"):
                args += ["-p", "-"]
            accepted(args, root)
            if not (root and cmd == "run" and flag in ("-p", "--prompt")):
                args2 = list(base) + [f"{flag}={val}"]
                if cmd == "run" and flag not in ("-p", "--prompt"):
                    args2 += ["-p", "-"]
                if root and cmd == "run" and flag in ("-p", "--prompt"):
                    refused(args2, root)
                elif cmd == "run" and flag == "-p":
                    refused(args2, root)      # unchanged from the SSH gate: only --prompt= counts
                else:
                    accepted(args2, root)
        for flag in sorted(plain):
            args = list(base) + [flag]
            if cmd == "run":
                args += ["-p", "-"]
            accepted(args, root)
print("ok")

print("--- refused commands")
BAD_CMDS = ["rm", "init", "drop", "merge", "prune", "notify-test", "staging-login", "router-sync",
            "autodeploy", "redeploy", "otp-setup", "otp-unlock", "approvals-listen", "share", "edit",
            "shell", "close", "foo"]
for cmd in BAD_CMDS:
    for root in (False, True):
        refused([cmd], root, "is not allowed")

print("--- refused flags and abbreviations")
CASES = [
    ["projects", "--jso"], ["logs", "app", "staging", "--tai", "5"],
    ["logs", "app", "staging", "--full"], ["log", "app", "--for"],
    ["undeploy", "app", "preview-abcdef12", "--pur"],
    ["undeploy", "app", "preview-abcdef12", "--purge"],
    ["env", "app", "staging", "--yes"], ["deploy", "app", "staging", "--wai"],
    ["logs", "app", "staging", "--raw"],
    ["projects", "--json=1"], ["logs", "app", "staging", "--deploy=1"],
    ["logs", "app", "staging", "-n"], ["run", "app", "-p"], ["logs", "app", "staging", "-x"],
]
for args in CASES:
    for root in (False, True):
        refused(args, root, "not allowed" if not args[-1].startswith(("-n", "-p")) else "needs a value")

print("--- special command cases")
for args in (
    ["sessions", "prune"], ["sessions", "prune", "app"], ["runs", "prune"], ["runs", "prune", "app"],
    ["undeploy", "app", "staging"], ["undeploy", "app", "prod"],
    ["undeploy", "app", "preview-XYZ"], ["undeploy", "app", "abcdef123"],
    ["db", "app", "seed"], ["db", "app", "psql"],
    ["config", "app", "set", "k", "v"], ["config", "app", "unset", "k"],
    ["auth", "app", "prod", "add", "bob"], ["auth", "app", "prod", "remove", "bob"],
    ["env", "app", "staging", "set", "X"], ["env", "app", "staging", "unset", "X"],
    ["env", "app", "inherit", "on"], ["env", "app", "copy", "prod", "staging"],
    ["env", "app", "check", "x"],
):
    for root in (False, True):
        refused(args, root)
for args in (
    ["undeploy", "app", "preview-abcdef12"], ["undeploy", "app", "abcdef12"],
    ["db", "app"], ["config", "app"],
    ["auth", "app", "prod"], ["auth", "app", "prod", "list"], ["auth", "app", "prod", "list", "bob"],
    ["env", "app", "check"], ["env", "app", "inherit"],
    ["env", "app", "staging"], ["env", "app", "staging", "list"], ["env", "app", "prod", "list"],
):
    for root in (False, True):
        accepted(args, root)

print("--- root mode: dash values, run prompt exactness, NUL")
for args in (
    ["logs", "app", "staging", "-n", "-5"], ["costs", "--days", "-1"],
    ["run", "app", "-p", "-", "-m", "-x"], ["run", "app", "-p", "--json"],
    ["run", "app", "--prompt", "-"], ["run", "app", "-p=text"], ["run", "app", "-p", "text"],
    ["run", "app", "--prompt=text"], ["run", "app", "--json"], ["run", "app", "-p", "-", "-p", "-"],
    ["approve", "abc123", "-123456"],
):
    refused(args, True)
refused(["logs", "app", "staging", "-n", "-5"], True, "value starting with '-'")
refused(["run", "app", "-p", "-", "-m", "-x"], True, "value starting with '-'")
assert run(["logs", "app", "staging", "-n", "-5"], False)["path"] is not None
assert run(["run", "app", "--prompt", "-"], False)["path"] is not None
refused(["projects", "a\0b"], True, "NUL")
refused(["request", "config", "app", "set", "k", "a\0b"], True, "NUL")

print("--- prompt on stdin in SSH mode; stays -p - in root mode")
r = accepted(["run", "app", "-p", "-", "--json"], False, stdin="do the thing")
assert r["argv"] == ["sudo", "-n", G.SKYARD, "run", "app", "-p", "do the thing", "--json"]
r = accepted(["run", "app", "-p", "-", "--json"], True, stdin="do the thing")
assert r["argv"] == [G.SKYARD, "run", "app", "-p", "-", "--json"]
r = refused(["run", "app", "-p", "-"], False, "prompt is too long", stdin="x" * (G.MAX_PROMPT + 1))
r = accepted(["run", "app", "-p", "-"], False, stdin="x" * G.MAX_PROMPT)
assert len(r["argv"][6]) == G.MAX_PROMPT
print("all gate cases ok")
