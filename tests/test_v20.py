# skyard 0.20: skyard/<id> branches, session prefixes, <session>-<n> run IDs, unfinished-only lists, prune
exec(open(__import__("os").path.join(__import__("os").path.dirname(__import__("os").path.abspath(__import__("sys").argv[0])), "test_sessions.py")).read().split("# source repo")[0])
src=f"{R}/src"; os.makedirs(src)
sh("git init -q -b main && git config user.name t && git config user.email t@t && echo a > a.txt && git add . && git commit -qm init", src)
A.cmd_init(ns(name="alpha", source=src, branch=None))
try: A.cmd_init(ns(name="prune", source=src, branch=None))
except SystemExit as e: print("init prune refused:", e.code)
cfg=A.load_config("alpha"); gd=A.gitdir("alpha")

def commit(s, meta, f):
    sh(f"echo x>{f} && git add {f} && git commit -qm 'add {f}'", A.ws_dir("alpha", s)); A.export_branch("alpha", s, meta, cfg)
def fake_run(s, status="done", kind=None, **kw):
    rid = A.next_run_id("alpha", s)
    A.write_json(A.run_path(rid), {"run":rid,"project":"alpha","session":s,"mode":"headless","status":status,
        "started":A.now(),"ended":A.now() if status!="running" else None,"ahead":1,"prompt":"p","model":"m","branch":f"skyard/{s}","exit_code":0,"message":None, **({"kind":kind} if kind else {}), **kw})
    return rid
def err(f, *a):
    try: return f(*a)
    except SystemExit as e: return f"exit {e.code}"

s1,m1=A.create_session("alpha",cfg,"merged one"); commit(s1,m1,"b.txt")
s2,m2=A.create_session("alpha",cfg,"unmerged one"); commit(s2,m2,"c.txt")
s3,m3=A.create_session("alpha",cfg,"empty one")
print("branch:", A.read_json(f"{A.sess_dir('alpha',s1)}/meta.json")["branch"].startswith("skyard/"), "| ref:", A.branch_ref(gd,s1)==f"refs/heads/skyard/{s1}")

# a legacy agent/ session still works
s4,m4=A.create_session("alpha",cfg,"legacy")
sh(f"git branch -m skyard/{s4} agent/{s4}", A.ws_dir("alpha",s4)); m4["branch"]=f"agent/{s4}"
A.write_json(f"{A.sess_dir('alpha',s4)}/meta.json", m4); commit(s4,m4,"d.txt")
print("legacy ref:", A.branch_ref(gd,s4)==f"refs/heads/agent/{s4}", "| branches:", sorted(b.split('/')[0] for b in A.agent_branches(gd)))

print("--- prefixes")
p1 = next(s1[:n] for n in range(1,9) if not any(x.startswith(s1[:n]) for x in (s2,s3,s4)))
print("unique prefix resolves:", A.resolve_session_ref("alpha", p1)==s1)
a=ns(name="alpha", session=p1); A.normalize_refs(a); print("normalized -s:", a.session==s1)
a=ns(name="alpha", target="preview-"+p1); A.normalize_refs(a); print("normalized preview target:", a.target==s1)
print("not hex stays:", A.resolve_session_ref("alpha","staging"))

print("--- run IDs")
r1=fake_run(s1); r2=fake_run(s1)
print("ids:", r1==f"{s1}-1", r2==f"{s1}-2")
print("session prefix -> latest:", A.resolve_run_ref(p1)==r2, "| -1:", A.resolve_run_ref(p1+"-1")==r1)
print("too far:", err(A.resolve_run_ref, p1+"-9"))
legacy="0badc0de"; A.write_json(A.run_path(legacy), {"run":legacy,"project":"alpha","session":s2,"mode":"headless","status":"done","started":"2026-01-01T00:00:00+00:00","ended":"2026-01-01T00:00:01+00:00","ahead":1,"prompt":"p"})
print("legacy run by exact id:", A.resolve_run_ref(legacy)==legacy)
print("legacy run by position:", A.resolve_run_ref(s2+"-1")==legacy)
dep="dddd0001"; A.write_json(A.run_path(dep), {"run":dep,"project":"alpha","kind":"deploy","instance":"staging","status":"done","started":A.now(),"ended":A.now()})
print("deploy target:", A.resolve_run_args(["alpha","staging"])==dep, "| no prod:", err(A.resolve_run_args, ["alpha","prod"]))
print("status via session:"); A.cmd_status(ns(run=[p1], json=False))

print("--- merge marks merged; lists show unfinished")
A.cmd_merge(ns(name="alpha", session=s1))
print("meta merged:", bool(A.read_json(f"{A.sess_dir('alpha',s1)}/meta.json").get("merged")))
rows, hidden = A.session_rows("alpha"); print("shown:", sorted(r["title"] for r in rows), "hidden:", hidden)
rows, hidden = A.session_rows("alpha", True); print("all:", len(rows), hidden)
runs, hidden = A.run_rows("alpha"); print("runs shown:", sorted(r["run"]==legacy or r["run"]==dep for r in runs), "hidden:", hidden)
A.cmd_sessions(ns(name="alpha", all=False, json=False))

print("--- prune")
for x in (s1,s2,s3):
    mp=f"{A.sess_dir('alpha',x)}/meta.json"; m=A.read_json(mp); m["last_used"]="2020-01-01T00:00:00+00:00"; A.write_json(mp,m)
A.cmd_sessions(ns(name="prune", project="alpha", all=False, dry_run=True, days=30))
A.cmd_prune(ns(name="alpha", all=True, dry_run=True, days=30))
A.cmd_prune(ns(name="alpha", all=True, dry_run=False, days=30))
left = sorted(os.listdir(f"{A.STATE}/alpha/sessions")); print("left:", sorted([s2,s4])==left)
print("runs of the merged session gone:", not os.path.exists(A.run_path(r1)))
old="eeee0001"; A.write_json(A.run_path(old), {"run":old,"project":"alpha","kind":"deploy","instance":"staging","status":"done","started":"2020-01-01T00:00:00+00:00","ended":"2020-01-01T00:00:00+00:00"})
A.cmd_runs(ns(name="prune", project="alpha", dry_run=False))
print("old deploy record gone:", not os.path.exists(A.run_path(old)), "| recent kept:", os.path.exists(A.run_path(dep)))
