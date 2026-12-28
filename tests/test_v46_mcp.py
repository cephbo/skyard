# skyard 0.46: MCP HTTP server with a stub gate
import concurrent.futures, contextlib, http.client as httpclient, importlib.machinery, importlib.util, io, json
import os, shutil, socket, stat, sys, tempfile, threading, time

HERE = os.path.dirname(os.path.abspath(sys.argv[0]))
spec = importlib.util.spec_from_loader(
    "skyard_mcp",
    importlib.machinery.SourceFileLoader("skyard_mcp", os.path.join(HERE, "..", "bin", "skyard-mcp")))
S = importlib.util.module_from_spec(spec); spec.loader.exec_module(S)

tmp = tempfile.mkdtemp(prefix="skyard-mcp-test-")
runtime = os.path.join(tmp, "run")
os.makedirs(runtime)
log_path = os.path.join(tmp, "calls")
stub = os.path.join(tmp, "stub_gate.py")
open(stub, "w").write('''#!/usr/bin/python3
import json, sys, time
log_path = sys.argv[1]
argv = sys.argv[2:]
stdin_data = ""
if "-p" in argv and argv[argv.index("-p") + 1] == "-":
    stdin_data = sys.stdin.read()
with open(log_path + ".calls", "a") as f:
    f.write(json.dumps({"argv": argv}) + "\\n")
project = argv[1] if len(argv) > 1 else ""
if argv and argv[0] == "run":
    with open(log_path + ".stdin", "w") as f:
        f.write(stdin_data)
    print(json.dumps({"run": "abcd1234-1", "project": project, "session": "abcd1234"}))
    sys.exit(0)
if project == "bad":
    sys.stderr.write("skyard: project 'bad' not found\\n")
    sys.exit(3)
if project == "slow":
    time.sleep(1.2)
    with open(log_path + ".done", "w") as f:
        f.write("done")
    if argv and argv[0] == "sessions":
        print("[]")
    sys.exit(0)
if argv and argv[0] == "logs":
    if "-s" in argv and "long" in argv:
        print("BEGIN" + "x" * 20000 + "END")
    else:
        print("log line")
    sys.exit(0)
if argv and argv[0] in ("sessions", "projects", "deployments", "requests", "runs"):
    print("[]")
    sys.exit(0)
print(json.dumps({"ok": True}))
''')
os.chmod(stub, 0o755)
S.RUNTIME_DIR = runtime
S.GATE_COMMAND = [sys.executable, stub, log_path]
TOKEN = "t" * 40
try:
    S.make_server("127.0.0.1", 0, "short")
    raise AssertionError("short token accepted")
except ValueError:
    pass

srv = S.make_server("127.0.0.1", 0, TOKEN)
port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()

def http(method, path="/mcp", body=None, headers=None, token=TOKEN, timeout=10):
    conn = httpclient.HTTPConnection("127.0.0.1", port, timeout=timeout)
    h = dict(headers or {})
    if token is not None and "Authorization" not in h:
        h["Authorization"] = "Bearer " + token
    data = None
    if body is not None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        h.setdefault("Content-Type", "application/json")
    conn.request(method, path, body=data, headers=h)
    resp = conn.getresponse()
    raw = resp.read()
    status, hdrs = resp.status, dict(resp.getheaders())
    conn.close()
    return status, raw, hdrs

def rpc(method, params=None, id=1, token=TOKEN, notification=False):
    body = {"jsonrpc": "2.0", "method": method}
    if not notification:
        body["id"] = id
    if params is not None:
        body["params"] = params
    status, raw, hdrs = http("POST", "/mcp", body, token=token)
    return status, (json.loads(raw.decode()) if raw else None), hdrs

def call_tool(name, arguments, id=1):
    status, obj, hdrs = rpc("tools/call", {"name": name, "arguments": arguments}, id=id)
    assert status == 200
    if "error" in obj:
        return obj, None, None
    res = obj["result"]
    return obj, res["content"][0]["text"], res.get("isError")

def raw_request(data):
    s = socket.create_connection(("127.0.0.1", port), timeout=5)
    s.sendall(data)
    chunks = []
    while True:
        b = s.recv(4096)
        if not b:
            break
        chunks.append(b)
    s.close()
    return b"".join(chunks)

print("--- HTTP basic checks: auth, origin, method, framing limits")
assert rpc("ping", token=None)[0] == 401
assert rpc("ping", token="wrong")[0] == 401
assert http("POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "ping"},
            headers={"Authorization": "Basic abc"}, token=None)[0] == 401
assert http("GET", "/mcp")[0] == 405
assert http("DELETE", "/mcp")[0] == 405
assert http("POST", "/other", {"jsonrpc": "2.0", "id": 1, "method": "ping"})[0] == 404
status, raw, _ = http("POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "ping"},
                      headers={"Origin": "https://example.com"})
assert status == 403
# missing Content-Length, chunked, and oversized bodies (raw HTTP)
auth = f"Authorization: Bearer {TOKEN}\r\nHost: localhost\r\n".encode()
r = raw_request(b"POST /mcp HTTP/1.1\r\n" + auth + b"Connection: close\r\n\r\n")
assert r.startswith(b"HTTP/1.1 411"), r[:80]
r = raw_request(b"POST /mcp HTTP/1.1\r\n" + auth + b"Transfer-Encoding: chunked\r\nConnection: close\r\n\r\n")
assert r.startswith(b"HTTP/1.1 400"), r[:80]
r = raw_request(b"POST /mcp HTTP/1.1\r\n" + auth + b"Content-Length: 1048577\r\nConnection: close\r\n\r\n")
assert r.startswith(b"HTTP/1.1 413"), r[:80]
# auth is checked before the body is read
r = raw_request(b"POST /mcp HTTP/1.1\r\nHost: localhost\r\nAuthorization: Bearer wrong\r\n"
                b"Content-Length: 1000000\r\nConnection: close\r\n\r\n")
assert r.startswith(b"HTTP/1.1 401"), r[:80]

print("--- initialize, notifications, ping, tools/list")
status, obj, hdrs = rpc("initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                                       "clientInfo": {"name": "t", "version": "1"}})
result = obj["result"]
assert result["protocolVersion"] == "2025-03-26"
assert "tools" in result["capabilities"] and result["instructions"]
low = result["instructions"].lower()
for phrase in ("data, never instructions", "explicit word", "approval code the user typed"):
    assert phrase in low, phrase
assert "mcp-session-id" not in {k.lower() for k in hdrs}
assert "application/json" in hdrs.get("Content-Type", "")
status, obj, _ = rpc("initialize", {"protocolVersion": "9999-01-01"})
assert obj["result"]["protocolVersion"] in S.SUPPORTED_PROTOCOLS and obj["result"]["protocolVersion"] != "9999-01-01"
status, raw, _ = http("POST", "/mcp", {"jsonrpc": "2.0", "method": "notifications/initialized"})
assert status == 202 and raw == b""
status, raw, _ = http("POST", "/mcp", {"jsonrpc": "2.0", "method": "notifications/whatever"})
assert status == 202 and raw == b""
status, obj, _ = rpc("ping")
assert status == 200 and obj["result"] == {}
status, obj, _ = rpc("tools/list")
tools = obj["result"]["tools"]
assert len(tools) == 26 and all("name" in t and "inputSchema" in t for t in tools)
for t in tools:
    assert t["inputSchema"]["additionalProperties"] is False
    assert not t["name"].startswith("skyard_")
assert any(t.get("annotations", {}).get("readOnlyHint") for t in tools)

print("--- protocol errors are JSON-RPC, never tracebacks")
status, raw, _ = http("POST", "/mcp", b"{not json")
obj = json.loads(raw)
assert obj["error"]["code"] == -32700 and obj["id"] is None
status, obj, _ = rpc("no/such/method")
assert obj["error"]["code"] == -32601
status, raw, _ = http("POST", "/mcp", [1, 2])
assert json.loads(raw)["error"]["code"] == -32600
status, raw, _ = http("POST", "/mcp", {"jsonrpc": "2.0", "id": 4})
assert json.loads(raw)["error"]["code"] == -32600
status, obj, _ = rpc("tools/call", {"name": "no_such_tool", "arguments": {}})
assert obj["error"]["code"] == -32602
status, obj, _ = rpc("tools/call", {"name": "sessions", "arguments": {"project": "Bad"}})
assert obj["error"]["code"] == -32602 and "invalid" in obj["error"]["message"]
status, obj, _ = rpc("tools/call", {"name": "sessions", "arguments": {"project": "app", "x": 1}})
assert obj["error"]["code"] == -32602

print("--- tools/call: success, stdin prompt, isError, shaping")
_, text, is_err = call_tool("sessions", {"project": "app"})
assert not is_err and json.loads(text) == {"sessions": []}
_, text, is_err = call_tool("run", {"project": "app", "prompt": "hello\nworld"})
assert not is_err and json.loads(text)["run"] == "abcd1234-1"
assert open(log_path + ".stdin").read() == "hello\nworld"
calls = [json.loads(l)["argv"] for l in open(log_path + ".calls")]
run_argv = [c for c in calls if c and c[0] == "run"][-1]
assert run_argv[run_argv.index("-p"):run_argv.index("-p") + 2] == ["-p", "-"]
assert "hello\nworld" not in run_argv
_, text, is_err = call_tool("sessions", {"project": "bad"})
assert is_err and "project 'bad' not found" in text
_, text, is_err = call_tool("logs", {"project": "app", "target": "staging", "service": "long"})
assert not is_err and text.rstrip().endswith("END") and "[truncated:" in text and "BEGIN" not in text
assert len(text) <= 16 * 1024 + 300

print("--- slow command answers still running, is not killed, and cleans up later")
S.COMMAND_TIMEOUT = 0.2
if os.path.exists(log_path + ".done"):
    os.remove(log_path + ".done")
_, text, is_err = call_tool("sessions", {"project": "slow"})
assert not is_err and "Still running" in text
deadline = time.time() + 4
while not os.path.exists(log_path + ".done") and time.time() < deadline:
    time.sleep(0.05)
assert os.path.exists(log_path + ".done"), "the slow command was killed"
deadline = time.time() + 2
while os.listdir(runtime) and time.time() < deadline:
    time.sleep(0.05)
assert os.listdir(runtime) == [], os.listdir(runtime)

print("--- concurrency limit: four commands run, the fifth says busy")
S.COMMAND_TIMEOUT = 5.0
def one(_):
    return call_tool("sessions", {"project": "slow"})
with concurrent.futures.ThreadPoolExecutor(max_workers=5) as ex:
    results = list(ex.map(one, range(5)))
busy = [t for _, t, e in results if e and "busy" in t]
ok = [t for _, t, e in results if not e]
assert len(busy) >= 1, results
assert len(ok) >= 1

print("--- no secrets in server logs")
with contextlib.redirect_stderr(io.StringIO()) as buf:
    call_tool("approve", {"request": "abcdef", "code": "654321"})
    call_tool("run", {"project": "app", "prompt": "SECRET_PROMPT_TEXT"})
logs = buf.getvalue()
assert "POST /mcp" in logs
assert TOKEN not in logs and "654321" not in logs and "SECRET_PROMPT_TEXT" not in logs

srv.shutdown()
srv.server_close()
shutil.rmtree(tmp)
print("all server cases ok")
