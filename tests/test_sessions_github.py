exec(open(__import__("os").path.join(__import__("os").path.dirname(__import__("os").path.abspath(__import__("sys").argv[0])), "test_sessions.py")).read().split("# source repo")[0])
FAKE=f"{R}/github/alice/proj.git"; os.makedirs(os.path.dirname(FAKE))
src=f"{R}/src"; os.makedirs(src)
sh("git init -q -b main && git config user.name t && git config user.email t@t && echo a > a.txt && git add . && git commit -qm init", src)
sh(f"git clone -q --bare {src} {FAKE}")
A.gh_url = lambda repo: FAKE
open(f"{R}/etc/secrets/github.env","w").write("GITHUB_TOKEN=ghp_test\n")
with open(A.GLOBAL_CONFIG,"w") as f: f.write(f'github_env = "{R}/etc/secrets/github.env"\n')
PRS={}; COMMENTS=[]; CALLS=[]
G=lambda *a: sh("git --git-dir="+FAKE+" "+" ".join(a)).strip()
def fake_api(token, method, path, body=None):
    CALLS.append((method, path.split("?")[0]))
    assert token=="ghp_test"
    if method=="GET" and "/pulls?" in path:
        st="open" if "state=open" in path else "closed"; head=path.split("head=")[1].split(":",1)[1]
        return 200, [pr for pr in PRS.values() if pr["state"]==st and pr["head"]["ref"]==head]
    if method=="POST" and path.endswith("/pulls"):
        n=len(PRS)+1; sha=G("rev-parse", body["head"])
        PRS[n]={"number":n,"html_url":f"https://github.com/alice/proj/pull/{n}","state":"open","head":{"ref":body["head"],"sha":sha},"base":body["base"],"merged_at":None,"title":body["title"]}
        return 201, PRS[n]
    if method=="POST" and "/comments" in path: COMMENTS.append(body["body"]); return 201, {}
    if method=="PUT" and path.endswith("/merge"):
        n=int(path.split("/")[-2]); pr=PRS[n]; head=G("rev-parse","main"); tip=G("rev-parse",pr["head"]["ref"])
        if body.get("sha") and body["sha"]!=tip: return 409, {"message":"head modified"}
        tree=G("merge-tree","--write-tree",head,tip).split()[0]
        new=sh(f"GIT_AUTHOR_NAME=gh GIT_AUTHOR_EMAIL=g@g GIT_COMMITTER_NAME=gh GIT_COMMITTER_EMAIL=g@g git --git-dir={FAKE} commit-tree {tree} -p {head} -p {tip} -m merged").strip()
        G("update-ref","refs/heads/main",new); pr["state"]="closed"; pr["merged_at"]="now"
        return 200, {"sha":new,"merged":True}
    if method=="DELETE": G("update-ref","-d","refs/heads/"+path.split("/git/refs/heads/")[1]); return 204, None
    return 404, {"message":"nope"}
A.gh_api=fake_api
A.cmd_init(ns(name="proj", source=src, branch=None))
with open(f"{A.PROJECTS_ETC}/proj/project.toml","a") as f: f.write('\n[github]\nrepo = "alice/proj"\n')
# user pushes a new commit to GitHub main
tmp=f"{R}/laptop"; sh(f"git clone -q {FAKE} {tmp} && cd {tmp} && git config user.name u && git config user.email u@u && echo u>u.txt && git add u.txt && git commit -qm 'user change on github' && git push -q origin main")
cfg=A.load_config("proj"); A.sync_base("proj",cfg)
print("bare main after sync:", sh(f"git --git-dir={A.gitdir('proj')} log -1 --format=%s main").strip())
s,meta=A.create_session("proj",cfg,"add feature")
ws=A.ws_dir("proj",s); sh("echo f>f.txt && git add f.txt && git commit -qm 'add f'", ws)
os.makedirs(A.RUNS_DIR,exist_ok=True)
def mkrun():
    rid=A.secrets.token_hex(4); A.write_json(A.run_path(rid),{"run":rid,"project":"proj","session":s,"branch":meta["branch"],"mode":"headless","model":"m","prompt":"add feature","resumed":False,"status":"running","started":A.now(),"ended":None,"exit_code":None,"ahead":None,"message":None,"actor":"t"}); return rid
rec=A.finish_run(mkrun(),0,False,"Added f.txt."); print("run1 pr:", rec.get("pr_url"), "| github has branch:", G("rev-parse","--verify","-q",meta["branch"])[:7])
sh("echo g>g.txt && git add g.txt && git commit -qm 'add g'", ws)
rec=A.finish_run(mkrun(),0,False,"Also g."); print("run2 pr:", rec.get("pr_url"), "| comments:", len(COMMENTS), "| PRs:", len(PRS))
A.cmd_branches(ns(name="proj",json=False))
A.cmd_log(ns(name="proj",n=5,all_commits=False,session=s,json=False))
A.cmd_merge(ns(name="proj",session=s))
print("github main:", G("log","--oneline","-3","main").replace("\n"," / "))
print("branch on github after merge:", G("for-each-ref","refs/heads/agent") or "(deleted)")
try: A.cmd_merge(ns(name="proj",session=s))
except SystemExit as e: print("second merge refused, exit", e.code)
head=G("rev-parse","main"); A.cmd_revert(ns(name="proj",commit=head[:10]))
print("files on github main after revert:", G("ls-tree","--name-only","main").split())
A.cmd_log(ns(name="proj",n=4,all_commits=False,session=None,json=False))
