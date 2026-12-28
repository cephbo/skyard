# skyard: cli - Shell completion, the argument parser and main().
# Part of the skyard CLI: bin/skyard loads lib/skyard/*.py in order into one namespace,
# so every part sees everything defined in the parts before it (and, at run time, after it).

# --- CLI ---------------------------------------------------------------------

# --- Shell completion ------------------------------------------------------------

def completion_items(kind, project):
    """(value, description) pairs for `skyard _complete <kind> [project]`."""
    if kind == "projects":
        for n in sorted(os.listdir(PROJECTS_ETC)) if os.path.isdir(PROJECTS_ETC) else []:
            cfg = load_config(n)
            yield n, gh_repo(cfg) or f"local, branch {cfg['branch']}"
        return
    if kind == "requests":
        for r in all_requests():
            if r["status"] in ("pending", "queued"):
                yield r["id"], f"{'active' if r['status'] == 'pending' else 'waiting'}: {r.get('title', '')}"
        return
    if kind == "runs":
        recs = [read_json(f"{RUNS_DIR}/{f}") for f in os.listdir(RUNS_DIR) if f.endswith(".json")] \
            if os.path.isdir(RUNS_DIR) else []
        recs = sorted((r for r in recs if r and (not project or r.get("project") == project)),
                      key=lambda r: r.get("started") or "", reverse=True)
        for r in recs[:30]:
            what = (r.get("task") or r.get("prompt") or r.get("mode") or "").splitlines()
            yield r["run"], f"{r.get('project')} {r.get('status')}: {what[0][:40] if what else ''}"
        return
    if kind == "waitables":
        yield from completion_items("requests", "")
        yield from completion_items("runs", project)
        return
    if kind == "config-keys":
        for k in sorted(CONFIG_KEYS):
            yield k, ("list of domains" if CONFIG_KEYS[k] is list else CONFIG_KEYS[k].__name__)
        return
    if not project or not NAME_RE.match(project) or not os.path.isdir(f"{PROJECTS_ETC}/{project}"):
        return
    sessions = []
    root = f"{STATE}/{project}/sessions"
    for s in os.listdir(root) if os.path.isdir(root) else []:
        m = read_json(f"{root}/{s}/meta.json")
        if m:
            sessions.append(m)
    sessions.sort(key=lambda m: m.get("last_used") or "", reverse=True)
    if kind == "sessions":
        for m in sessions:
            yield m["session"], f"{local_time(m.get('created'))}  {m.get('title') or ''}"
    elif kind == "targets":
        yield "staging", "the main branch"
        yield "prod", "asks for an approval code"
        for m in sessions:
            yield m["session"], f"preview: {m.get('title') or ''}"
    elif kind == "deployed":
        for st in all_instances(project):
            inst = st.get("instance", "")
            if inst.startswith("preview-"):
                yield inst[8:], f"preview, release {st.get('release', '')}"
            else:
                yield inst, f"release {st.get('release', '')}"


def complete_values(args):
    """Hidden `skyard _complete <kind> [project]`: one value:description per line. Quiet on errors."""
    try:
        for value, desc in completion_items(args[0] if args else "", args[1] if len(args) > 1 else ""):
            desc = " ".join(str(desc).split())[:80]
            print(f"{value}:{desc}")
    except Exception:
        pass


def completion_model():
    """Commands, flags and positionals from the parser, with what to complete for each."""
    p, sub = build_parser()
    helps = {a.dest: a.help or "" for a in sub._choices_actions}
    cmds = []
    for name, sp in sub.choices.items():
        groups = [[o for a in g._group_actions for o in a.option_strings] for g in sp._mutually_exclusive_groups]
        flags, pos = [], []
        for act in sp._actions:
            if isinstance(act, argparse._HelpAction):
                continue
            if act.option_strings:
                excl = sorted({o for g in groups if set(act.option_strings) & set(g) for o in g}
                              | set(act.option_strings))
                flags.append({"opts": act.option_strings, "help": act.help or "", "value": act.nargs != 0,
                              "kind": "sessions" if act.dest == "session" else None, "excl": excl})
            else:
                pos.append({"dest": act.dest, "optional": act.nargs in ("?", "*", argparse.REMAINDER),
                            "many": act.nargs in ("*", argparse.REMAINDER),
                            "kind": completion_kind(name, act)})
        cmds.append({"name": name, "help": helps.get(name, ""), "flags": flags, "pos": pos})
    return cmds


def completion_kind(cmd, act):
    """What a positional completes to: a kind for `_complete`, a list of words, or None."""
    if cmd == "request" and act.dest == "command":
        return list(APPROVABLE)
    if cmd == "env" and act.dest == "args":
        return ["staging", "prod", "check", "inherit", "copy"]
    if cmd == "auth" and act.dest == "env":
        return ["staging", "prod"]
    if act.choices:
        return list(act.choices)
    if act.dest == "name":
        return None if cmd == "init" else "projects"
    if act.dest == "target":
        return "targets" if cmd == "deploy" else "deployed"
    if cmd == "config" and act.dest == "key":
        return "config-keys"
    if cmd == "wait":
        return "waitables"
    return {"session": "sessions", "run": "runs", "request": "requests"}.get(act.dest)


def zsh_quote(s):
    return "'" + s.replace("'", "'\\''") + "'"


def render_zsh(cmds):
    def action(kind):
        if kind is None:
            return " "
        if isinstance(kind, list):
            return "(" + " ".join(kind) + ")"
        # Functions without arguments: _arguments inserts compadd options into an action's arguments.
        return "_skyard_" + kind.replace("-", "_")
    out = ["#compdef skyard",
           f"# zsh completion for skyard {VERSION}, generated by `skyard completion zsh`.",
           "# Projects, sessions, runs and deploy targets come from `skyard _complete`; answers are",
           "# kept for SKYARD_COMPLETION_TTL seconds (default 30), which helps over SSH.",
           "",
           "zmodload -F zsh/datetime p:EPOCHSECONDS 2>/dev/null",
           "typeset -gA _skyard_cache _skyard_cache_at",
           "",
           "_skyard_values() {   # _skyard_values <kind> [project]",
           '  local key="$*" ttl=${SKYARD_COMPLETION_TTL:-30}',
           "  if [[ -z ${_skyard_cache_at[$key]} ]] || (( EPOCHSECONDS - _skyard_cache_at[$key] >= ttl )); then",
           '    _skyard_cache[$key]="$(command skyard _complete "$@" 2>/dev/null)"',
           "    _skyard_cache_at[$key]=$EPOCHSECONDS",
           "  fi",
           "  local -a items; items=(${(f)_skyard_cache[$key]})",
           '  _describe -t "$1" "$1" items',
           "}",
           "_skyard_project() {   # the first positional after the command: the project",
           "  local w; for w in ${words[2,CURRENT-1]}; do [[ $w == -* ]] || { print -r -- $w; return; }; done",
           "}",
           '_skyard_projects()    { _skyard_values projects; }',
           '_skyard_runs()        { _skyard_values runs; }',
           '_skyard_requests()    { _skyard_values requests; }',
           '_skyard_waitables()   { _skyard_values waitables; }',
           '_skyard_config_keys() { _skyard_values config-keys; }',
           '_skyard_sessions()    { _skyard_values sessions "$(_skyard_project)"; }',
           '_skyard_targets()     { _skyard_values targets "$(_skyard_project)"; }',
           '_skyard_deployed()    { _skyard_values deployed "$(_skyard_project)"; }',
           "",
           "_skyard() {",
           "  local -a cmds",
           "  cmds=("]
    for c in cmds:
        out.append("    " + zsh_quote(f"{c['name']}:{c['help']}"))
    out += ["  )",
            "  if (( CURRENT == 2 )); then",
            "    if [[ $words[2] == -* ]]; then",
            "      local -a opts; opts=('--version:show the version' '--help:show the help')",
            "      _describe -t options 'skyard option' opts",
            "    else",
            "      _describe -t commands 'skyard command' cmds",
            "    fi",
            "    return",
            "  fi",
            "  local cmd=$words[2]",
            "  shift words; (( CURRENT-- ))",
            "  case $cmd in"]
    for c in cmds:
        specs = []
        for f in c["flags"]:
            help_ = f["help"].replace("[", "\\[").replace("]", "\\]")
            excl = "(" + " ".join(f["excl"]) + ")"
            opts = f["opts"][0] if len(f["opts"]) == 1 else "{" + ",".join(f["opts"]) + "}"
            val = f":{f['opts'][-1].lstrip('-')}:{action(f['kind'])}" if f["value"] else ""
            specs.append(zsh_quote(excl) + opts + zsh_quote(f"[{help_}]{val}"))
        for i, ps in enumerate(c["pos"], 1):
            if ps["many"]:
                specs.append(zsh_quote(f"*::{ps['dest']}:{action(ps['kind'])}"))
            else:
                specs.append(zsh_quote(f"{i}:{':' if ps['optional'] else ''}{ps['dest']}:{action(ps['kind'])}"))
        body = " \\\n        ".join(specs) if specs else "&& return 0"
        out.append(f"    ({c['name']}) _arguments -S \\\n        {body} ;;" if specs
                   else f"    ({c['name']}) _message 'no arguments' ;;")
    out += ["  esac", "}", "", '_skyard "$@"', ""]
    return "\n".join(out)


def render_bash(cmds):
    def words(kind, proj='"$(_skyard_project)"'):
        if kind is None:
            return ""
        if isinstance(kind, list):
            return " ".join(kind)
        return f"$(_skyard_values {kind} {proj})" if kind in ("sessions", "targets", "deployed") \
            else f"$(_skyard_values {kind})"
    out = [f"# bash completion for skyard {VERSION}, generated by `skyard completion bash`.",
           "# Dynamic values come from `skyard _complete`, kept for SKYARD_COMPLETION_TTL seconds (default 30).",
           "declare -gA _skyard_cache _skyard_cache_at",
           "_skyard_values() {",
           '  local key="$*" ttl=${SKYARD_COMPLETION_TTL:-30} now',
           "  printf -v now '%(%s)T' -1",
           "  if [[ -z ${_skyard_cache_at[$key]} ]] || (( now - _skyard_cache_at[$key] >= ttl )); then",
           '    _skyard_cache[$key]="$(command skyard _complete "$@" 2>/dev/null | cut -d: -f1)"',
           "    _skyard_cache_at[$key]=$now",
           "  fi",
           '  printf "%s\\n" "${_skyard_cache[$key]}"',
           "}",
           "_skyard_project() {",
           "  local i w",
           "  for ((i = 2; i < COMP_CWORD; i++)); do",
           '    w=${COMP_WORDS[i]}',
           '    if [[ $w == -* ]]; then [[ " $_skyard_vflags " == *" $w "* ]] && ((i++)); else echo "$w"; return; fi',
           "  done",
           "}",
           "_skyard() {",
           '  local cur=${COMP_WORDS[COMP_CWORD]} prev=${COMP_WORDS[COMP_CWORD-1]} cmd=${COMP_WORDS[1]} list=""',
           "  if (( COMP_CWORD == 1 )); then",
           '    COMPREPLY=($(compgen -W "' + " ".join(c["name"] for c in cmds) + ' --version --help" -- "$cur")); return',
           "  fi",
           "  local flags=\"\" _skyard_vflags=\"\"",
           "  case $cmd in"]
    for c in cmds:
        allf = " ".join(o for f in c["flags"] for o in f["opts"])
        vf = " ".join(o for f in c["flags"] if f["value"] for o in f["opts"])
        out.append(f'    {c["name"]}) flags="{allf}"; _skyard_vflags="{vf}" ;;')
    out += ["  esac",
            '  if [[ " $_skyard_vflags " == *" $prev "* ]]; then',
            '    case "$prev" in -s|--session) [[ $cmd == logs ]] || list="$(_skyard_values sessions "$(_skyard_project)")" ;; esac',
            '    COMPREPLY=($(compgen -W "$list" -- "$cur")); return',
            "  fi",
            '  if [[ $cur == -* ]]; then COMPREPLY=($(compgen -W "$flags" -- "$cur")); return; fi',
            "  local i n=0 w",
            "  for ((i = 2; i < COMP_CWORD; i++)); do",
            '    w=${COMP_WORDS[i]}',
            '    if [[ $w == -* ]]; then [[ " $_skyard_vflags " == *" $w "* ]] && ((i++)); else ((n++)); fi',
            "  done",
            '  case "$cmd:$n" in']
    for c in cmds:
        for i, ps in enumerate(c["pos"]):
            w = words(ps["kind"])
            if w:
                pat = f"{c['name']}:{i}" if not ps["many"] else f"{c['name']}:{i}"
                out.append(f'    {pat}) list="{w}" ;;')
    out += ["  esac",
            '  COMPREPLY=($(compgen -W "$list" -- "$cur"))',
            "}",
            "complete -F _skyard skyard",
            ""]
    return "\n".join(out)


def cmd_completion(a):
    cmds = completion_model()
    print(render_zsh(cmds) if a.shell == "zsh" else render_bash(cmds), end="")


def main():
    # Called as a normal user: re-run through sudo, with the exact path the
    # sudoers rule names (e.g. "alice ALL=(root) NOPASSWD: /opt/skyard/bin/skyard").
    if len(sys.argv) == 1 and sys.stdin.isatty() and sys.stdout.isatty():
        sys.argv.append("ui")   # skyard alone at a terminal: the UI
    first = sys.argv[1] if len(sys.argv) > 1 else ""
    if os.geteuid() != 0 and first not in ("-h", "--help", "--version", "completion"):
        # Completion must never stop to ask for a password: -n fails quietly instead.
        quiet = ["-n"] if first in ("_complete", "_devports") else []
        try:
            os.execv("/usr/bin/sudo", ["sudo", *quiet, os.path.realpath(__file__), *sys.argv[1:]])
        except OSError as e:
            die(f"cannot run sudo: {e}")
    if not isinstance(sys.stdout, TerminalSafe):   # agent and app text never reaches the terminal raw
        sys.stdout, sys.stderr = TerminalSafe(sys.stdout), TerminalSafe(sys.stderr)
    if first == "_complete":
        complete_values(sys.argv[2:])
        return
    if len(sys.argv) == 3 and sys.argv[1] == "_worker":
        require_root()
        run_worker(sys.argv[2])
        return
    if len(sys.argv) == 3 and sys.argv[1] == "_deploy":
        require_root()
        deploy_worker(sys.argv[2])
        return
    if len(sys.argv) == 4 and sys.argv[1] == "_review":
        require_root()
        review_worker(sys.argv[2], sys.argv[3])
        return
    if len(sys.argv) == 4 and sys.argv[1] == "_test":
        require_root()
        test_worker(sys.argv[2], sys.argv[3])
        return
    if first == "_devports":   # for the workstation wrapper: dev ports to forward, URLs to open
        require_root()
        for b in running_session_boxes():
            if b["dev_port"]:
                print(f"port {b['dev_port']}")
        if len(sys.argv) == 4 and sys.argv[2] == "--workstation":
            for url in take_open_requests(sys.argv[3]):
                print(f"open {url}")
        return

    p, sub = build_parser()
    a = p.parse_args()
    normalize_refs(a)
    a.fn(a)


def normalize_refs(a):
    """Session prefixes in -s/--session, session positionals and preview targets become full IDs."""
    name = getattr(a, "name", None)
    if not (isinstance(name, str) and NAME_RE.match(name) and os.path.isdir(proj_etc(name))):
        return
    if isinstance(getattr(a, "session", None), str):
        a.session = resolve_session_ref(name, a.session)
    t = getattr(a, "target", None)
    if isinstance(t, str) and t not in ("staging", "prod"):
        raw = t[8:] if t.startswith("preview-") else t
        a.target = resolve_session_ref(name, raw, previews=True)


def build_parser():
    p = argparse.ArgumentParser(prog="skyard", description="Sandboxed coding agents and app deploys, one bare repo per project.")
    p.add_argument("--version", action="version", version=f"skyard {VERSION}")
    sub = p.add_subparsers(dest="cmd", required=True, metavar="command")

    s = sub.add_parser("init", help="register a project: from a repo (--from), or new and empty (--empty)")
    s.add_argument("name")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--from", dest="source", metavar="SRC", help="local path or git URL to clone")
    g.add_argument("--empty", action="store_true", help="start from scratch: a new repo with an empty first commit")
    s.add_argument("--branch", help="base branch (default: the repo's HEAD)")
    s.set_defaults(fn=cmd_init)

    s = sub.add_parser("projects", help="list projects")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_projects)

    s = sub.add_parser("run", help="start a session (interactive, or headless with -p)")
    s.add_argument("name")
    s.add_argument("-p", "--prompt", nargs="?", const=EDIT_PROMPT, metavar="TEXT",
                   help="a headless run with this prompt; without TEXT, write it in Neovim (:wq starts it); "
                        "- reads it from stdin. Returns right away")
    g = s.add_mutually_exclusive_group()
    g.add_argument("-c", "--continue", dest="continue_", action="store_true", help="resume the latest session")
    g.add_argument("-s", "--session", help="resume this session")
    s.add_argument("-m", "--model", help="override the model for this run")
    s.add_argument("--allow-stale", action="store_true",
                   help="start even if the base branch cannot be fetched from GitHub")
    s.add_argument("--share", action="store_true", help="open the session's dev server to the VPN (interactive)")
    s.add_argument("-t", "--title", help="the session's title (default: the task, or for interactive "
                   "sessions your first message to pi)")
    s.add_argument("--dev-server", action="store_true", help="start the project's sessions.dev_command (interactive)")
    s.add_argument("--workstation", help=argparse.SUPPRESS)
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_run)

    s = sub.add_parser("title", help="give a session a new title (in GitHub mode also its pull request)")
    s.add_argument("name")
    s.add_argument("session")
    s.add_argument("title", nargs="+")
    s.set_defaults(fn=cmd_title)

    for kind, text in (("edit", "your Neovim (with your config) in a session's container"),
                       ("shell", "a shell in a session's container")):
        s = sub.add_parser(kind, help=text)
        s.add_argument("name")
        g = s.add_mutually_exclusive_group()
        g.add_argument("-s", "--session", help="this session")
        g.add_argument("-c", "--continue", dest="continue_", action="store_true", help="the latest session")
        g.add_argument("--new", action="store_true", help="a new session from the base branch, without an agent")
        s.add_argument("--share", action="store_true", help="open the session's dev server to the VPN")
        s.add_argument("-t", "--title", help="title for a new session (--new) or a new one for -s")
        s.add_argument("--dev-server", action="store_true", help="start the project's sessions.dev_command")
        if kind == "edit":
            s.add_argument("--clean", action="store_true", help="plain Neovim, without your config")
            s.add_argument("--no-sync", action="store_true", help="use the copy of your config already on the server")
        s.add_argument("--no-tmux", action="store_true", help="start without tmux")
        s.add_argument("--workstation", help=argparse.SUPPRESS)
        s.set_defaults(fn=cmd_edit if kind == "edit" else cmd_shell)

    s = sub.add_parser("ui", help="a terminal UI: projects, sessions, runs and deployments (also: skyard alone)")
    s.add_argument("--workstation", help=argparse.SUPPRESS)
    s.set_defaults(fn=cmd_ui)

    s = sub.add_parser("close", help="stop a session container left running in tmux")
    s.add_argument("name")
    s.add_argument("-s", "--session", help="the session (needed when several are running)")
    s.set_defaults(fn=cmd_close)


    s = sub.add_parser("share", help="open a running session's dev server to the VPN, or close it")
    s.add_argument("name")
    s.add_argument("state", choices=["on", "off"])
    s.add_argument("-s", "--session", help="the session (needed when several are running)")
    s.set_defaults(fn=cmd_share)

    s = sub.add_parser("runs", help="list current runs (-a: all); runs prune [<p>]")
    s.add_argument("name", nargs="?", help="a project, or prune")
    s.add_argument("project", nargs="?", help=argparse.SUPPRESS)
    s.add_argument("-a", "--all", action="store_true", help="also runs of merged sessions and older deploys")
    s.add_argument("-n", "--dry-run", action="store_true", help="prune: only show what would go")
    s.add_argument("-k", "--kind", choices=RUN_KINDS, help="only runs of this kind")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_runs)

    s = sub.add_parser("status", help="show a run, or a deployment")
    s.add_argument("run", nargs="+", metavar="REF",
                   help="a run, a session (its latest run) or <session>-<n>; or <project> staging|prod|preview-<id>")
    s.add_argument("--deploy", action="store_true", help="a deployment's last deploy job instead")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_status)

    s = sub.add_parser("stop", help="abort a running headless run")
    s.add_argument("run", nargs="+", metavar="REF",
                   help="a run, a session (its latest run) or <session>-<n>; or <project> staging|prod|preview-<id>")
    s.set_defaults(fn=cmd_stop)

    s = sub.add_parser("sessions", help="list a project's unfinished sessions (-a: all); sessions prune [<p>]")
    s.add_argument("name", help="a project, or prune")
    s.add_argument("project", nargs="?", help=argparse.SUPPRESS)
    s.add_argument("-a", "--all", action="store_true",
                   help="also merged sessions (prune: also sessions without commits, unused for --days)")
    s.add_argument("-n", "--dry-run", action="store_true", help="prune: only show what would go")
    s.add_argument("--days", type=int, default=IDLE_EMPTY_DAYS, help=argparse.SUPPRESS)
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_sessions)

    s = sub.add_parser("branches", help="list agent branches and whether they merge cleanly")
    s.add_argument("name")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_branches)

    s = sub.add_parser("diff", help="show the changes on a session's branch")
    s.add_argument("name")
    s.add_argument("session")
    s.add_argument("--stat", action="store_true", help="summary only")
    s.set_defaults(fn=cmd_diff)

    s = sub.add_parser("merge", help="merge a session's branch into the base branch")
    s.add_argument("name")
    s.add_argument("session")
    s.add_argument("--skip-review", action="store_true",
                   help="merge although the review hasn't passed (needs an authenticator code)")
    s.add_argument("--skip-tests", action="store_true",
                   help="merge although the tests haven't passed (needs an authenticator code)")
    s.set_defaults(fn=cmd_merge)

    s = sub.add_parser("backups", help="prod's backups (data volumes, database), made before each prod deploy")
    s.add_argument("name")
    s.add_argument("--copy", action="store_true", help="run [backups] copy_command now")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_backups)

    s = sub.add_parser("restore", help="put a backup back into prod (backs up first; needs an authenticator code)")
    s.add_argument("name")
    s.add_argument("backup", help="its name in skyard backups, e.g. 20261128-093000")
    s.set_defaults(fn=cmd_restore)

    s = sub.add_parser("fix", help="a run in the session that fixes its failed tests or blocking review")
    s.add_argument("name")
    s.add_argument("session")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_fix)

    s = sub.add_parser("maintain", help="start a maintenance run now (a new session; [maintenance] prompt)")
    s.add_argument("name")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_maintain)

    s = sub.add_parser("db", help="the project's Postgres databases ([postgres] in deploy.toml); "
                                  "db <p> seed [--reset]; db <p> psql [staging|prod|preview-<id>]")
    s.add_argument("name")
    s.add_argument("action", nargs="?", choices=["seed", "psql"])
    s.add_argument("instance", nargs="?", help="psql: which database (default staging)")
    s.add_argument("--reset", action="store_true", help="seed: empty staging's database first")
    s.add_argument("-y", "--yes", action="store_true")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_db)

    s = sub.add_parser("test", help="run a session's tests ([test] in deploy.toml) now, again if they ran")
    s.add_argument("name")
    s.add_argument("session")
    s.add_argument("-w", "--wait", action="store_true", help="wait for the result (exit 0 passed)")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_test)

    s = sub.add_parser("rebase", help="let the agent rebase its branch and resolve conflicts")
    s.add_argument("name")
    s.add_argument("session")
    s.add_argument("-m", "--model", help="override the model for this run")
    s.add_argument("--allow-stale", action="store_true")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_rebase)

    s = sub.add_parser("revert", help="undo a commit on the base branch with a new commit")
    s.add_argument("name")
    s.add_argument("commit")
    s.set_defaults(fn=cmd_revert)

    s = sub.add_parser("drop", help="delete a session, its workspace and its branch")
    s.add_argument("name")
    s.add_argument("session")
    s.set_defaults(fn=cmd_drop)

    s = sub.add_parser("rm", help="permanently remove a project")
    s.add_argument("name")
    s.add_argument("--backup", metavar="PATH", help="save a git mirror of the repo here first")
    s.add_argument("-y", "--yes", action="store_true", help="skip the confirmation prompt")
    s.set_defaults(fn=cmd_rm)

    s = sub.add_parser("rename", help="rename a project, keeping sessions and history")
    s.add_argument("name")
    s.add_argument("new")
    s.set_defaults(fn=cmd_rename)

    s = sub.add_parser("log", help="history of the base branch")
    s.add_argument("name")
    s.add_argument("-n", type=int, default=20, help="how many entries (default 20)")
    s.add_argument("-a", "--all-commits", action="store_true", help="include commits inside merged branches")
    s.add_argument("-s", "--session", help="show the commits of this session's branch instead")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_log)

    s = sub.add_parser("logs", help="what happened in a run (pi's conversation), or a deployment's output")
    s.add_argument("run", nargs="+", metavar="REF",
                   help="a run, a session (its latest run) or <session>-<n>; or <project> staging|prod|preview-<id> "
                        "(what it prints)")
    s.add_argument("-n", "--tail", type=int, default=0, help="only the last N lines (deployments: default 100)")
    s.add_argument("-s", "--service", help="deployments: this service")
    s.add_argument("--deploy", action="store_true", help="deployments: the log of the last deploy job instead")
    s.add_argument("-a", "--all-runs", action="store_true", help="runs: the session's whole conversation")
    s.add_argument("--full", action="store_true", help="runs: with every tool's complete output")
    s.add_argument("--thinking", action="store_true", help="runs: with pi's thinking")
    s.add_argument("--raw", action="store_true", help="runs: pi's printed output and errors, not the conversation")
    s.set_defaults(fn=cmd_logs)

    s = sub.add_parser("wait", help="wait until a run, deploy or approval request finishes "
                                    "(exit 0 done, 2 blocked, 1 other)",
                       description="Waits for a run (a run ID, a session for its latest run, or "
                                   "<session>-<n>), a deploy (<project> staging|prod|preview-<id>, or its "
                                   "ID) or an approval request (6 characters) to finish. A request finishes "
                                   "when it is approved and carried out (exit 0), or rejected or expired "
                                   "(exit 1). For an approved prod request, the deploy has started then: "
                                   "wait for it next with: skyard wait <project> prod. If a 6-character "
                                   "ID could be either, say which: request:<id> or run:<id>.")
    s.add_argument("run", nargs="+", metavar="REF", help="run, session, <project> <target>, or request ID")
    s.add_argument("-t", "--timeout", type=int, default=0, help="give up after N seconds (exit 124)")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_wait)

    s = sub.add_parser("sync", help="export a session's branch now (and publish it to GitHub); "
                                     "without a session: fetch main and check every pull request (GitHub mode)")
    s.add_argument("name")
    s.add_argument("session", nargs="?")
    s.set_defaults(fn=cmd_sync)

    s = sub.add_parser("prune", help="remove what is finished: merged sessions, old runs and releases")
    s.add_argument("name", nargs="?")
    s.add_argument("-a", "--all", action="store_true",
                   help="also sessions without any commit, unused for --days (never unmerged work)")
    s.add_argument("--days", type=int, default=IDLE_EMPTY_DAYS, help=f"for -a (default {IDLE_EMPTY_DAYS})")
    s.add_argument("-n", "--dry-run", action="store_true", help="only show what would be removed")
    s.add_argument("--images", action="store_true",
                   help="also remove unused Docker images without asking (old versions of skyard's images, "
                        "untagged leftovers)")
    s.set_defaults(fn=cmd_prune)

    s = sub.add_parser("images", help="the images skyard runs, and pinning them by digest")
    s.add_argument("action", nargs="?", choices=["pin", "check"],
                   help="pin: write the digest of each image here into skyard.toml; "
                        "check: ask the registries whether there are newer images (nothing is pulled)")
    s.add_argument("--pull", action="store_true", help="with pin: fetch the newest image of each tag first")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_images)

    s = sub.add_parser("costs", help="model costs of finished runs, per project (agents and reviews)")
    s.add_argument("name", nargs="?")
    s.add_argument("--days", type=int, default=30, help="how far back (default 30)")
    s.add_argument("--prune", action="store_true",
                   help="remove the records of projects that no longer exist (skyard rm does it for its project)")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_costs)

    s = sub.add_parser("audit", help="show the audit log")
    s.add_argument("name", nargs="?")
    s.add_argument("-n", type=int, default=50)
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_audit)

    s = sub.add_parser("config", help="show a project's settings, or: set|unset <key> [value]")
    s.add_argument("name")
    s.add_argument("action", nargs="?", choices=["set", "unset"])
    s.add_argument("key", nargs="?")
    s.add_argument("value", nargs="?")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_config)

    s = sub.add_parser("doctor", help="check that the host is set up correctly")
    s.add_argument("--fix", action="store_true", help="mark stale runs as failed")
    s.set_defaults(fn=cmd_doctor)

    s = sub.add_parser("notify-test", help="test every notification channel: webhooks and the approval push",
                       description="Sends a test event to [notify.runs] and, if configured, [notify.deploys] "
                                   "in skyard.toml (each with url and secret_file; without [notify.deploys], "
                                   "deploy events use the runs route), and a test push to the ntfy topic for "
                                   "prod approvals (approvals.ntfy_topic).")
    s.set_defaults(fn=cmd_notify_test)

    s = sub.add_parser("deploy", help="deploy to staging or a preview; prod asks for approval")
    s.add_argument("name")
    s.add_argument("target", help="staging, prod, or a session ID for its preview")
    s.add_argument("--skip-review", action="store_true",
                   help="prod: deploy although the review hasn't passed (the approval code also overrides it)")
    s.add_argument("-w", "--wait", action="store_true", help="wait until the deploy is done")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_deploy)

    s = sub.add_parser("deploy-setup", help="let an agent write deploy.toml for a project (a headless run)",
                       description="Starts a headless run in a new session: the agent looks at the project and "
                                   "writes deploy.toml and .env.example, following the deploy rules. Like any "
                                   "headless run with commits, it deploys a preview, which tests the result.")
    s.add_argument("name")
    s.add_argument("--refresh", action="store_true",
                   help="the project already has one: let the agent check it against the current code")
    s.add_argument("-m", "--model", help="override the model for this run")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_deploy_setup)

    s = sub.add_parser("setup", help="create directories, group and global config (used by install.sh)")
    s.set_defaults(fn=cmd_setup)

    s = sub.add_parser("redeploy", help="start the running release again (new variables, new containers)")
    s.add_argument("name", nargs="?")
    s.add_argument("target", nargs="?")
    s.add_argument("-a", "--all", action="store_true",
                   help="every deployed app (of the project, or of all), one after the other; prod last")
    s.add_argument("-y", "--yes", action="store_true", help="skip the confirmation prompt (prod)")
    s.add_argument("-w", "--wait", action="store_true", help="wait until the deploy is done (--all always waits)")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_redeploy)

    s = sub.add_parser("rollback", help="switch back to the previous release")
    s.add_argument("name")
    s.add_argument("target")
    s.add_argument("-w", "--wait", action="store_true", help="wait until the deploy is done")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_rollback)

    s = sub.add_parser("undeploy", help="take a deployment offline")
    s.add_argument("name")
    s.add_argument("target")
    s.add_argument("--purge", action="store_true", help="also delete its data volumes and database")
    s.add_argument("-y", "--yes", action="store_true", help="skip the confirmation prompt")
    s.set_defaults(fn=cmd_undeploy)

    s = sub.add_parser("deployments", help="list deployments: staging, prod and previews (all projects, or one)")
    s.add_argument("name", nargs="?")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_deployments)

    s = sub.add_parser("env", help="variables for deploys: <project> <staging|prod> [list|set VAR|unset VAR], "
                                   "check, inherit [on|off], copy <from> <to>")
    s.add_argument("name")
    s.add_argument("args", nargs="*")
    s.add_argument("-y", "--yes", action="store_true", help="copy: overwrite without asking")
    s.set_defaults(fn=cmd_env)

    s = sub.add_parser("staging-login", help="set the login for staging and previews")
    s.add_argument("user", nargs="?", default="staging")
    s.set_defaults(fn=cmd_staging_login)

    s = sub.add_parser("request", help="ask for approval to run a host command: request init|drop|undeploy|"
                                       "redeploy|config|env|rename ...",
                       description="Queues a command that needs your authenticator, e.g. "
                                   "`skyard request init myapp --from https://github.com/me/myapp`. A push "
                                   "shows the exact command; it runs once the code arrives (skyard approve, "
                                   "or as a reply in the ntfy topic).")
    s.add_argument("--json", action="store_true", help="machine-readable result")
    s.add_argument("command", nargs=argparse.REMAINDER, help="the command and its arguments")
    s.set_defaults(fn=cmd_request)

    s = sub.add_parser("requests", help="show the approval queue, or one request by ID")
    s.add_argument("request", nargs="?", help="show this request in any state")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_requests)

    s = sub.add_parser("reject", help="reject a request (or reply no in the ntfy topic)")
    s.add_argument("request")
    s.set_defaults(fn=cmd_reject)

    s = sub.add_parser("approvals-listen", help="read approval replies from the ntfy topic "
                                                "(runs as skyard-approvals.service)")
    s.set_defaults(fn=cmd_approvals_listen)

    s = sub.add_parser("approve", help="approve the active request with a code from your authenticator")
    s.add_argument("request")
    s.add_argument("code")
    s.add_argument("-w", "--wait", action="store_true", help="wait until the deploy is done")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_approve)

    s = sub.add_parser("otp-setup", help="set up the authenticator for prod approvals")
    s.add_argument("--reset", action="store_true", help="replace an existing one")
    s.set_defaults(fn=cmd_otp_setup)

    s = sub.add_parser("otp-unlock", help="unlock approvals after too many wrong codes")
    s.set_defaults(fn=cmd_otp_unlock)

    s = sub.add_parser("auth", help="logins for an app: skyard auth <project> prod|staging add|remove|list [user]")
    s.add_argument("name")
    s.add_argument("env")
    s.add_argument("action", choices=["list", "add", "remove"], nargs="?", default="list")
    s.add_argument("user", nargs="?")
    s.set_defaults(fn=cmd_auth)

    s = sub.add_parser("router-sync", help="rewrite the router files of all deployments")
    s.set_defaults(fn=cmd_router_sync)

    s = sub.add_parser("autodeploy", help="deploy staging when main moved; remove merged previews")
    s.set_defaults(fn=cmd_autodeploy)

    s = sub.add_parser("completion", help="print a shell completion script: completion zsh|bash",
                       description="Prints a completion script for zsh or bash. Install it, for zsh: "
                                   "skyard completion zsh > /usr/local/share/zsh/site-functions/_skyard "
                                   "(update.sh does this on the host). For bash: "
                                   "skyard completion bash > /etc/bash_completion.d/skyard")
    s.add_argument("shell", choices=["zsh", "bash"])
    s.set_defaults(fn=cmd_completion)

    # No abbreviated options (--pur for --purge): the gate checks flags by their exact name.
    for parser in (p, *sub.choices.values()):
        parser.allow_abbrev = False
    return p, sub
