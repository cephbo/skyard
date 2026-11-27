# skyard 0.35: what a session needs (merge labels, review state), PRs merged on GitHub, the branch graph
exec(open(__import__("os").path.join(__import__("os").path.dirname(__import__("os").path.abspath(__import__("sys").argv[0])), "test_devserver.py")).read().split('print("--- --dev-server without a dev_command")')[0])
import io, contextlib
def out(fn, *a):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        try:
            fn(*a)
        except SystemExit as e:
            print(f"exit {e.code}")
    return buf.getvalue()
def commit_in(session, fname, n=1):
    m = A.require_session("app", session)
    for i in range(n):
        sh(f"echo {i} > {fname}{i} && git add {fname}{i} && git commit -qm 'add {fname}{i}'", A.ws_dir("app", session))
    A.export_branch("app", session, m, A.load_config("app"))
def sess(title):
    return A.create_session("app", A.load_config("app"), title, auto_title=False)[0]

print("--- merge labels")
s_none = sess("nothing yet")
s_one = sess("one commit"); commit_in(s_one, "one")
s_three = sess("three commits"); commit_in(s_three, "three", 3)
s_merged = sess("merged already"); commit_in(s_merged, "m")
A.cmd_merge(ns(name="app", session=s_merged, skip_review=False))
rows, hidden = A.session_rows("app")
for r in rows:
    print(f"  {r['title']:15} {r['merge']}")
print("hidden (merged):", hidden)
rows, _ = A.session_rows("app", show_all=True)
print("with -a, merged last:", [r["title"] for r in rows][-1])

print("--- with review on: the review state joins the label")
A.cmd_config(ns(name="app", action="set", key="review.enabled", value="true", json=False))
base, tip = A.merge_range("app", s_three)
os.makedirs(A.reviews_dir("app"), exist_ok=True)
A.write_json(A.review_path("app", base, tip), {"base": base, "tip": tip, "status": "pass", "run": "x"})
base1, tip1 = A.merge_range("app", s_one)
A.write_json(A.review_path("app", base1, tip1), {"base": base1, "tip": tip1, "status": "block", "run": "y"})
for r in A.session_rows("app")[0]:
    print(f"  {r['title']:15} {r['merge']}")
print(out(A.cmd_sessions, ns(name="app", all=False, json=False)).splitlines()[0])

print("--- a pull request squash-merged on GitHub")
A.cmd_config(ns(name="app", action="set", key="review.enabled", value="false", json=False))
A.gh_repo = lambda cfg: "alice/app"; A.gh_token = lambda cfg: "t"
m = A.require_session("app", s_three); m["pr"] = {"number": 7, "url": "https://github.com/alice/app/pull/7"}
A.write_json(f"{A.sess_dir('app', s_three)}/meta.json", m)
head = subprocess.run(["git", "-C", A.gitdir("app"), "rev-parse", A.branch_ref(A.gitdir("app"), s_three)],
                      capture_output=True, text=True).stdout.strip()
calls = []
def fake_api(token, method, path, body=None):
    calls.append(path)
    return 200, {"number": 7, "merged_at": "2026-11-27T10:00:00Z", "head": {"sha": head}}
A.gh_api = fake_api
print("before:", [r["merge"] for r in A.session_rows("app")[0] if r["session"] == s_three])
print("marked:", A.gh_check_merged_prs("app", A.load_config("app")) == [s_three], "| asked:", calls)
print("after:", [r["merge"] for r in A.session_rows("app", True)[0] if r["session"] == s_three],
      "| hidden now:", s_three not in [r["session"] for r in A.session_rows("app")[0]])
calls.clear()
print("asked again next time: no:", A.gh_check_merged_prs("app", A.load_config("app")) == [] and calls == [])
commit_in(s_three, "later")
print("new commits after the merge:", [r["merge"] for r in A.session_rows("app")[0] if r["session"] == s_three],
      "| not marked again:", A.gh_check_merged_prs("app", A.load_config("app")) == [])

print("--- the branch graph")
lines = A.branch_graph("app")
print("\n".join(lines))
print("--- its parts, as the UI colours them")
for line in lines[:4]:
    g = A.GRAPH_LINE_RE.match(line)
    rest = line[g.end(1):] if g else line
    p = A.GRAPH_REST_RE.match(rest)
    print(repr(g.group(1) if g else ""), "|", {k: v for k, v in (p.groupdict() if p else {}).items() if v})

print("--- skyard sync <project>: fetch main, check every pull request")
A.sync_base = lambda name, cfg, strict=False: print("  (fetched)")
s4 = sess("four"); commit_in(s4, "four")
m = A.require_session("app", s4); m["pr"] = {"number": 9, "url": "u"}; A.write_json(f"{A.sess_dir('app', s4)}/meta.json", m)
h4 = subprocess.run(["git", "-C", A.gitdir("app"), "rev-parse", A.branch_ref(A.gitdir("app"), s4)], capture_output=True, text=True).stdout.strip()
A.gh_api = lambda token, method, path, body=None: (200, {"merged_at": "x", "head": {"sha": h4}} if path.endswith("/9") else {})
print(out(A.cmd_sync, ns(name="app", session=None)).strip())
A.gh_repo = lambda cfg: None
print(out(A.cmd_sync, ns(name="app", session=None)).strip()[:80])
