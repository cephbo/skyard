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
