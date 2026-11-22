exec(open(__import__("os").path.join(__import__("os").path.dirname(__import__("os").path.abspath(__import__("sys").argv[0])), "test_sessions.py")).read().split("# source repo")[0])
import threading, http.server, hmac as H, hashlib, time
src=f"{R}/src"; os.makedirs(src)
sh("git init -q -b main && git config user.name t && git config user.email t@t && echo a > a.txt && git add . && git commit -qm init", src)
A.cmd_init(ns(name="alpha", source=src, branch=None))
cfg=A.load_config("alpha")
s,meta=A.create_session("alpha",cfg,"feature")
ws=A.ws_dir("alpha",s); sh("echo b>b.txt && git add b.txt && git commit -qm 'add b'", ws)
A.export_branch("alpha",s,meta,cfg)
s2,m2=A.create_session("alpha",cfg,"empty one")
# webhook server checking V2 signature
SECRET="topsecret"; got={}
class Hd(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        b=self.rfile.read(int(self.headers["Content-Length"])); ts=self.headers["X-Webhook-Timestamp"]
        exp=H.new(SECRET.encode(), ts.encode()+b"."+b, hashlib.sha256).hexdigest()
        got["ok"]= exp==self.headers["X-Webhook-Signature-V2"]; got["body"]=json.loads(b)
        self.send_response(200 if got["ok"] else 401); self.end_headers(); self.wfile.write(b'{"status":"accepted"}')
    def do_GET(self): self.send_response(200); self.end_headers()
    def log_message(self,*x): pass
srv=http.server.HTTPServer(("127.0.0.1",0),Hd); threading.Thread(target=srv.serve_forever,daemon=True).start()
open(f"{R}/etc/secrets/wh","w").write(SECRET+"\n")
with open(A.GLOBAL_CONFIG,"a") as f: f.write(f'\n[notify]\nurl = "http://127.0.0.1:{srv.server_port}/webhooks/pi-runs"\nsecret_file = "{R}/etc/secrets/wh"\n')
try: A.cmd_notify_test(ns())
except SystemExit as e: print("notify-test exit", e.code, "sig ok:", got.get("ok"))
# headless finish triggers notify
rid="abcdef12"; A.write_json(A.run_path(rid), {"run":rid,"project":"alpha","session":s,"branch":meta["branch"],"mode":"headless","model":"m","prompt":"do it","resumed":False,"status":"running","started":A.now(),"ended":None,"exit_code":None,"ahead":None,"message":None,"actor":"t"})
rec=A.finish_run(rid,0,False,"Done, added b."); print("notified:", rec.get("notified"), got["body"]["status"], got["body"]["ahead"])
try: A.cmd_wait(ns(run=rid, timeout=5, json=False))
except SystemExit as e: print("wait exit", e.code)
# stale detection
rid2="0badc0de"; A.write_json(A.run_path(rid2), {**rec,"run":rid2,"status":"running"})
A.cmd_runs(ns(name="alpha", all=False, json=False))
A.cmd_log(ns(name="alpha", n=5, all_commits=False, session=None, json=False))
A.cmd_merge(ns(name="alpha", session=s))
A.cmd_log(ns(name="alpha", n=5, all_commits=False, session=None, json=False))
A.cmd_rename(ns(name="alpha", new="beta"))
A.cmd_sessions(ns(name="beta", json=False))
print("runs project:", A.read_json(A.run_path(rid))["project"])
A.cmd_config(ns(name="beta", json=False, action=None, key=None, value=None))
# prune: make sessions old
for x in (s,s2):
    mp=f"{A.sess_dir('beta',x)}/meta.json"; m=A.read_json(mp); m["last_used"]="2020-01-01T00:00:00+00:00"; A.write_json(mp,m)
A.cmd_prune(ns(name="beta", days=30, dry_run=True, all=False))
A.cmd_prune(ns(name="beta", days=30, dry_run=True, all=True))
A.cmd_prune(ns(name="beta", days=30, dry_run=False, all=True))
A.cmd_audit(ns(name="beta", n=6, json=False))
A.cmd_rm(ns(name="beta", backup=f"{R}/backup.git", yes=True))
print("left:", [p for p in [A.gitdir('beta'), A.proj_etc('beta'), A.WS_ROOT+'/beta', A.STATE+'/beta'] if os.path.exists(p)], "backup branches:", sh(f"git --git-dir={R}/backup.git branch").split())
