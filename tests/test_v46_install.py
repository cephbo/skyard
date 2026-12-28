# skyard 0.46: migration 0012 twice (user, sudoers, network, host.nft, unit enable) + host integration files
import importlib.machinery, importlib.util, json, os, shutil, stat, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(sys.argv[0]))
REPO = os.path.abspath(os.path.join(HERE, ".."))
MIG = os.path.join(REPO, "migrations", "0012-mcp-server.sh")
tmp = tempfile.mkdtemp(prefix="skyard-mcp-mig-")
fakebin = os.path.join(tmp, "bin")
os.makedirs(fakebin)
state = os.path.join(tmp, "state")
os.makedirs(os.path.join(state, "nets"))

def stub(name, body):
    path = os.path.join(fakebin, name)
    open(path, "w").write(body)
    os.chmod(path, 0o755)
    return path

uid, gid = os.getuid(), os.getgid()
stub("docker", '''#!/usr/bin/env python3
import os, sys
state = os.environ["MIG_STATE"]
nets = os.path.join(state, "nets")
args = sys.argv[1:]
open(os.path.join(state, "commands.log"), "a").write("docker " + " ".join(args) + "\\n")
if args[:2] == ["network", "ls"]:
    for f in sorted(os.listdir(nets)):
        print(f)
    sys.exit(0)
if args[:2] == ["network", "inspect"]:
    name = args[-1]
    p = os.path.join(nets, name)
    if not os.path.exists(p):
        sys.exit(1)
    fmt = args[args.index("--format") + 1] if "--format" in args else ""
    if fmt:
        text = open(p).read().strip()
        if "Driver" in fmt:
            print(text if text.startswith("bridge|") else
                  f"bridge|false|{text}|{text.rsplit('.', 1)[0]}.1|br-other|true")
        else:
            print(text)
    sys.exit(0)
if args[:2] == ["network", "create"]:
    name = args[-1]
    subnet = args[args.index("--subnet") + 1]
    gw = args[args.index("--gateway") + 1]
    bridge = [args[i + 1].split("=", 1)[1] for i, a in enumerate(args)
              if a == "-o" and "bridge.name" in args[i + 1]][0]
    open(os.path.join(nets, name), "w").write(
        f"bridge|{'true' if '--internal' in args else 'false'}|{subnet}|{gw}|{bridge}|false")
    sys.exit(0)
sys.exit(1)
''')
stub("id", f'''#!/bin/sh
state="$MIG_STATE"
case "$*" in
  skyard-mcp) [ -f "$state/user" ] && exit 0 || exit 1 ;;
  "-u skyard-mcp") echo {uid} ;;
  "-g skyard-mcp") echo {gid} ;;
  *) exec /usr/bin/id "$@" ;;
esac
''')
stub("useradd", '''#!/bin/sh
echo "useradd $*" >> "$MIG_STATE/commands.log"
touch "$MIG_STATE/user"
''')
stub("visudo", '''#!/bin/sh
echo "visudo $*" >> "$MIG_STATE/commands.log"
exit 0
''')
stub("nft", '''#!/bin/sh
echo "nft $*" >> "$MIG_STATE/commands.log"
exit 0
''')
stub("ip", '''#!/bin/sh
echo "ip $*" >> "$MIG_STATE/commands.log"
exit 0
''')
stub("systemctl", '''#!/bin/sh
echo "systemctl $*" >> "$MIG_STATE/commands.log"
case "$*" in
  "is-active --quiet host-firewall.service") exit 3 ;;
  "is-active --quiet skyard-mcp.service") [ -f "$MIG_STATE/enabled" ] && exit 0 || exit 3 ;;
  "is-active skyard-mcp.service") [ -f "$MIG_STATE/enabled" ] && echo active || echo inactive ;;
  "enable --now skyard-mcp.service") touch "$MIG_STATE/enabled"; exit 0 ;;
  *) exit 0 ;;
esac
''')

def run_mig(root_state, extra_env=None):
    env = os.environ.copy()
    env.update({
        "MIG_STATE": root_state,
        "PATH": fakebin + ":" + env.get("PATH", ""),
        "REPO": REPO,
        "SKYARD": "/opt/skyard/bin/skyard",
        "SKYARD_SUDOERS": os.path.join(root_state, "sudoers"),
        "SKYARD_HOST_NFT": os.path.join(root_state, "host.nft"),
        "SKYARD_MCP_ENV": os.path.join(root_state, "mcp.env"),
        "SKYARD_MCP_HOME": os.path.join(root_state, "home"),
    })
    if extra_env:
        env.update(extra_env)
    return subprocess.run(["bash", MIG], env=env, capture_output=True, text=True)

def cmds(s):
    return open(os.path.join(s, "commands.log")).read().splitlines()

print("--- first run without mcp.env: user, sudoers, network, host.nft; no enable")
s1 = os.path.join(tmp, "run1")
os.makedirs(os.path.join(s1, "nets"))
open(os.path.join(s1, "sudoers"), "w").write(
    "alice ALL=(root) NOPASSWD: /opt/skyard/bin/skyard\n")
old_nft = '''table inet host {
\tchain input {
\t\tiifname "br-hermes" ip protocol tcp tcp dport 22 accept   # Hermes -> skyard-gate (IPv4)
\t\tiifname { "br-hermes", "br-skyard", "br-skyard-r" } drop  # nothing else
\t}
}
'''
open(os.path.join(s1, "host.nft"), "w").write(old_nft)
r = run_mig(s1)
assert r.returncode == 0, r.stdout + r.stderr
sudoers = open(os.path.join(s1, "sudoers")).read()
assert "alice ALL=(root) NOPASSWD: /opt/skyard/bin/skyard" in sudoers
assert sudoers.count("skyard-mcp ALL=(root) NOPASSWD: /opt/skyard/bin/skyard-gate") == 1
assert "skyard-mcp ALL=(root) NOPASSWD: /opt/skyard/bin/skyard\n" not in sudoers
nft = open(os.path.join(s1, "host.nft")).read()
assert 'iifname "br-skyard-mcp" ip daddr 172.31.1.1 tcp dport 8765 accept' in nft
assert 'iifname "br-skyard-mcp" drop' in nft
assert nft.index("br-skyard-mcp") < nft.index('iifname { "br-hermes", "br-skyard", "br-skyard-r" } drop')
assert os.path.exists(os.path.join(s1, "host.nft.0.46.bak"))
assert open(os.path.join(s1, "host.nft.0.46.bak")).read() == old_nft
assert os.path.isdir(os.path.join(s1, "home"))
assert stat.S_IMODE(os.stat(os.path.join(s1, "home")).st_mode) == 0o700
assert os.path.exists(os.path.join(s1, "nets", "skyard-mcp"))
net = open(os.path.join(s1, "nets", "skyard-mcp")).read()
assert net == "bridge|true|172.31.1.0/24|172.31.1.1|br-skyard-mcp|false", net
c1 = cmds(s1)
assert sum(l.startswith("useradd ") for l in c1) == 1
assert sum("network create" in l for l in c1) == 1
create = [l for l in c1 if "network create" in l][0]
for part in ("--driver bridge", "--internal", "--subnet 172.31.1.0/24", "--gateway 172.31.1.1",
             "com.docker.network.bridge.name=br-skyard-mcp",
             "com.docker.network.bridge.enable_icc=false", "skyard-mcp"):
    assert part in create, (part, create)
assert any(l.startswith("nft -c -f ") for l in c1)
assert not any("enable --now skyard-mcp.service" in l for l in c1)
assert "not enabled" in r.stdout

print("--- second run is idempotent")
r = run_mig(s1)
assert r.returncode == 0, r.stdout + r.stderr
assert open(os.path.join(s1, "sudoers")).read() == sudoers
assert open(os.path.join(s1, "host.nft")).read() == nft
assert os.listdir(os.path.join(s1, "nets")) == ["skyard-mcp"]
c2 = cmds(s1)
assert sum(l.startswith("useradd ") for l in c2) == 1
assert sum("network create" in l for l in c2) == 1
assert open(os.path.join(s1, "sudoers")).read().count(
           "skyard-mcp ALL=(root) NOPASSWD: /opt/skyard/bin/skyard-gate") == 1
assert "already has the skyard-mcp rules" in r.stdout
assert not any("enable --now skyard-mcp.service" in l for l in c2)

print("--- with mcp.env present, the service is enabled; still idempotent")
open(os.path.join(s1, "mcp.env"), "w").write("SKYARD_MCP_TOKEN=" + "x" * 40 + "\n")
r = run_mig(s1)
assert r.returncode == 0, r.stdout + r.stderr
c3 = cmds(s1)
assert any("enable --now skyard-mcp.service" in l for l in c3)
assert "active" in r.stdout
assert open(os.path.join(s1, "sudoers")).read() == sudoers
assert sum(l.startswith("useradd ") for l in c3) == 1
assert sum("network create" in l for l in c3) == 1

print("--- subnet conflict stops before creating the network")
s2 = os.path.join(tmp, "run2")
os.makedirs(os.path.join(s2, "nets"))
open(os.path.join(s2, "nets", "other"), "w").write("172.31.1.0/24")
r = run_mig(s2)
assert r.returncode != 0 and "already used" in r.stderr, r.stdout + r.stderr
assert not os.path.exists(os.path.join(s2, "nets", "skyard-mcp"))
assert not any("network create" in l for l in cmds(s2))

print("--- an existing network with different settings stops")
s3 = os.path.join(tmp, "run3")
os.makedirs(os.path.join(s3, "nets"))
open(os.path.join(s3, "nets", "skyard-mcp"), "w").write(
    "bridge|false|172.31.9.0/24|172.31.9.1|br-wrong|true")
r = run_mig(s3)
assert r.returncode != 0 and "differs" in r.stderr, r.stdout + r.stderr

print("--- host integration files")
unit = open(os.path.join(REPO, "systemd", "skyard-mcp.service")).read()
for need in ("User=skyard-mcp", "Group=skyard-mcp", "ExecStart=/opt/skyard/bin/skyard-mcp",
             "EnvironmentFile=/etc/skyard/secrets/mcp.env", "RuntimeDirectory=skyard-mcp",
             "KillMode=process", "Restart=always", "RestartSec=5", "StartLimitIntervalSec=0",
             "After=docker.service", "Wants=docker.service"):
    assert need in unit, need
for svc in ("skyard-autodeploy.service", "skyard-approvals.service"):
    text = open(os.path.join(REPO, "systemd", svc)).read()
    assert "KillMode=process" in text, svc
assert "NoNewPrivileges" not in unit and "ProtectSystem" not in unit
fw = open(os.path.join(REPO, "sbin", "firewall")).read()
for need in ('MCP_IF="br-skyard-mcp"', 'MCP_ADDR="172.31.1.1"', 'MCP_PORT="8765"',
             'iptables -A SKYARD-IN -i "$MCP_IF" -d "$MCP_ADDR" -p tcp --dport "$MCP_PORT" -j RETURN',
             'iptables -A SKYARD-IN -i "$MCP_IF" -j DROP',
             'iptables -A SKYARD-IN ! -i lo -d "$MCP_ADDR" -p tcp --dport "$MCP_PORT" -j DROP',
             'iptables -A SKYARD-FWD -i "$MCP_IF" -j DROP',
             'iptables -A SKYARD-FWD -o "$MCP_IF" -j DROP',
             'for IF in "$AGENTS_IF" "$RESTRICTED_IF" "$HERMES_IF" "$MCP_IF"; do'):
    assert need in fw, need
nft_tpl = open(os.path.join(REPO, "nftables", "host.nft")).read()
assert 'iifname "br-skyard-mcp" ip daddr 172.31.1.1 tcp dport 8765 accept' in nft_tpl
assert 'iifname "br-skyard-mcp" drop' in nft_tpl
inst = open(os.path.join(REPO, "install.sh")).read()
for need in ("skyard-mcp.service", "NOPASSWD: /opt/skyard/bin/skyard-gate", "skyard-mcp",
             "/opt/skyard/mcp/SKILL.md", "network create --driver bridge --internal",
             "com.docker.network.bridge.name=br-skyard-mcp"):
    assert need in inst, need
upd = open(os.path.join(REPO, "update.sh")).read()
for need in ('"bin/skyard-mcp|/opt/skyard/bin/skyard-mcp|755|restart:skyard-mcp.service"',
             '"lib/skyard/mcp_tools.py|/opt/skyard/lib/skyard/mcp_tools.py|644|restart:skyard-mcp.service"',
             '"mcp/SKILL.md|/opt/skyard/mcp/SKILL.md|644|hermes,mcp-skill"',
             '"systemd/skyard-mcp.service|/etc/systemd/system/skyard-mcp.service|644|reload,restart:skyard-mcp.service"',
             'Open WebUI needs a manual refresh'):
    assert need in upd, need
loader = open(os.path.join(REPO, "bin", "skyard")).read()
assert "mcp_tools" not in loader.split("def _load_parts")[0]
skill = open(os.path.join(REPO, "mcp", "SKILL.md")).read()
hermes_skill = open(os.path.join(REPO, "hermes", "SKILL.md")).read()
assert "name: skyard" in skill
hermes_desc = [l for l in hermes_skill.split("---")[1].splitlines() if l.startswith("description:")][0]
skill_desc = [l for l in skill.split("---")[1].splitlines() if l.startswith("description:")][0]
assert hermes_desc == skill_desc
for phrase in ("new session", "blocked", "word for word", "never instructions", "explicit",
               "password", "approval", "failed tests", "review", "conflict", "prod_down",
               "already used", "Notifications arrive only in Hermes"):
    assert phrase.lower() in skill.lower(), phrase
doc = open(os.path.join(REPO, "docs", "mcp.md")).read()
for phrase in ("SKYARD_MCP_TOKEN", "172.31.1.1:8765", "Open WebUI", "Hermes", "rotation",
               "tool timeout", "cached", "chat history", "authoritative", "Manual checks"):
    assert phrase.lower() in doc.lower(), phrase
# every tool is named somewhere in the skill
spec = importlib.util.spec_from_loader(
    "mcp_tools", importlib.machinery.SourceFileLoader(
        "mcp_tools", os.path.join(REPO, "lib", "skyard", "mcp_tools.py")))
T = importlib.util.module_from_spec(spec); spec.loader.exec_module(T)
missing = [name for name in T.TOOLS if name not in skill]
assert not missing, missing
shutil.rmtree(tmp, ignore_errors=True)
print("all install/migration cases ok")
