# skyard 0.25: pi's conversation as the run log (skyard logs), interactive runs named by your first message
exec(open(__import__("os").path.join(__import__("os").path.dirname(__import__("os").path.abspath(__import__("sys").argv[0])), "test_devserver.py")).read().split('print("--- --dev-server without a dev_command")')[0])
s = A.create_session("app", A.load_config("app"), "interactive session", auto_title=True)[0]
pd = f"{A.sess_dir('app', s)}/pi/sessions/--workspace--"; os.makedirs(pd, exist_ok=True)
E = []
def entry(id_, parent, ts, **kw):
    E.append(json.dumps({"id": id_, "parentId": parent, "timestamp": ts, **kw}))
def msg(id_, parent, ts, role, content, **kw):
    entry(id_, parent, ts, type="message", message={"role": role, "content": content, **kw})
E.append(json.dumps({"type": "session", "version": 3, "id": "x", "timestamp": "2026-11-26T10:00:00.000Z", "cwd": "/workspace"}))
entry("m0", None, "2026-11-26T10:00:00.100Z", type="model_change", provider="openrouter", modelId="m")
msg("s1", "m0", "2026-11-26T10:00:01.000Z", "system", "", sections={"preamble": "You are pi"})
msg("u1", "s1", "2026-11-26T10:00:02.000Z", "user", [{"type": "text", "text": "Fix the login bug\nand add a test"}])
msg("a1", "u1", "2026-11-26T10:00:03.000Z", "assistant", [
    {"type": "thinking", "thinking": "look at auth first"},
    {"type": "text", "text": "I'll look at the auth module first."},
    {"type": "toolCall", "id": "t1", "name": "bash", "arguments": {"command": "npm test -- auth"}}])
msg("r1", "a1", "2026-11-26T10:00:04.000Z", "toolResult", [{"type": "text", "text": "FAIL auth\n" + "line\n" * 33}],
    toolCallId="t1", toolName="bash", isError=True)
msg("a2", "r1", "2026-11-26T10:00:05.000Z", "assistant", [
    {"type": "toolCall", "id": "t2", "name": "edit", "arguments": {"path": "src/auth/login.ts", "edits": []}}])
msg("r2", "a2", "2026-11-26T10:00:06.000Z", "toolResult", [{"type": "text", "text": "ok"}], toolCallId="t2", toolName="edit")
msg("x1", "r2", "2026-11-26T10:00:07.000Z", "assistant", [{"type": "text", "text": "ABANDONED branch (rewound)"}])
msg("a3", "r2", "2026-11-26T10:00:08.000Z", "assistant", [{"type": "text", "text": "Fixed.\x1b]52;c;ZXZpbA==\x07 \x1b[31mred\x1b[0m done"}])
msg("u2", "a3", "2026-11-26T11:00:00.000Z", "user", "second run: now the footer")
msg("a4", "u2", "2026-11-26T11:00:01.000Z", "assistant", [{"type": "text", "text": "Footer done."}])
open(f"{pd}/one.jsonl", "w").write("\n".join(E) + "\nnot json\n")

def runrec(n, start, end, **kw):
    rid = f"{s}-{n}"
    A.write_json(A.run_path(rid), {"run": rid, "project": "app", "session": s, "mode": "interactive", "status": "done",
                 "started": start, "ended": end, "prompt": None, "model": "m", **kw})
    return rid
r1 = runrec(1, "2026-11-26T10:00:00+00:00", "2026-11-26T10:30:00+00:00")
r2 = runrec(2, "2026-11-26T10:59:00+00:00", "2026-11-26T11:10:00+00:00")
def logs(ref, **kw):
    A.cmd_logs(ns(**dict(dict(run=[ref], tail=0, service=None, deploy=False, all_runs=False, full=False, thinking=False, raw=False), **kw)))

print("--- run 1"); logs(r1)
print("--- run 2 (only its part)"); logs(r2)
print("--- whole session, with thinking and full tool output"); logs(s, all_runs=True, thinking=True, full=True, tail=12)
print("--- labels")
print([A.run_label(A.load_run(r)) for r in (r1, r2)], "| kept:", A.load_run(r1).get("first_prompt"))
print("headless keeps its prompt:", A.run_label({"prompt": "do X\nmore", "mode": "headless"}))
print("--- no escape sequences reach the terminal")
out = "\n".join(A.render_conversation(A.pi_messages("app", s)))
print("ESC in output:", "\x1b" in out, "| BEL:", "\x07" in out)
print("--- --raw: the old files")
open(A.run_path(r1, "out"), "w").write("printed by pi\n"); logs(r1, raw=True)

print("--- 0.25.1: pi files are read incrementally, and from the end when huge")
big = f"{pd}/big.jsonl"
open(big, "w").write(json.dumps({"type": "message", "id": "b1", "parentId": None, "timestamp": "2026-11-26T12:00:00Z",
                                  "message": {"role": "user", "content": "first"}}) + "\n")
print("first read:", len(A.read_jsonl(big)))
with open(big, "a") as f:
    f.write(json.dumps({"type": "message", "id": "b2", "parentId": "b1", "timestamp": "2026-11-26T12:00:01Z",
                        "message": {"role": "assistant", "content": [{"type": "text", "text": "second"}]}}) + "\n")
    f.write('{"type": "message", "id": "b3"')   # pi is still writing this line
print("appended (half line waits):", len(A.read_jsonl(big)), "| cached offset:", A._PI_CACHE[big]["off"] < os.path.getsize(big) or "rest kept")
with open(big, "a") as f:
    f.write(', "parentId": "b2", "timestamp": "2026-11-26T12:00:02Z", "message": {"role": "user", "content": "third"}}\n')
print("line finished:", [e["id"] for e in A.read_jsonl(big)])
huge = f"{R}/huge.jsonl"
with open(huge, "w") as f:
    for i in range(3000):
        f.write(json.dumps({"type": "message", "id": f"h{i}", "parentId": f"h{i-1}" if i else None,
                            "timestamp": "2026-11-26T13:00:00Z", "message": {"role": "user", "content": "x" * 200}}) + "\n")
got = A.read_jsonl(huge, limit=50_000)
print("huge file: read from its end:", got[-1]["id"] == "h2999", "| fewer than all:", len(got) < 3000, "| whole lines only:", all("id" in e for e in got))

import time
print("--- the UI's view worker survives a failing view")
ui = A.SkyardUI()
ui.view_wanted = (("runs", "x", "Log"), lambda: 1 / 0); ui.wake.set()
for _ in range(50):
    if ("runs", "x", "Log") in ui.views: break
    time.sleep(0.05)
print("view:", ui.views[("runs", "x", "Log")][1], "| worker alive:", ui.viewer.is_alive())
ui.view_wanted = (("runs", "y", "Log"), lambda: ["fine"]); ui.wake.set()
for _ in range(50):
    if ("runs", "y", "Log") in ui.views: break
    time.sleep(0.05)
print("next view loads:", ui.views[("runs", "y", "Log")][1])

print("--- completion: skyard --<TAB>")
cm = A.completion_model()
print("zsh:", "--version:show the version" in A.render_zsh(cm), "| bash:", "--version --help" in A.render_bash(cm))
print("drain helper:", callable(A.drain_terminal_input))
