"""skyard MCP tools: strict tool table, argv builders and result shaping.

Standard library only and no server imports: `bin/skyard-mcp` imports this module, and
tests exercise it directly. All inputs are validated here; commands are always ordinary
argv lists for `skyard-gate`.
"""
import json
import re

TEXT_BUDGET = 16 * 1024
ITEM_LIMIT = 30
RUN_KINDS = ("headless", "interactive", "review", "test", "deploy", "redeploy", "rollback")

NAME_PATTERN = r"^[a-z0-9][a-z0-9-]{0,39}$"
SESSION_PATTERN = r"^[0-9a-f]{1,8}$"
RUN_REF_PATTERN = r"^[0-9a-f]{1,8}(-[0-9]{1,6})?$"
TARGET_PATTERN = r"^(staging|prod|preview-[0-9a-f]{1,8}|[0-9a-f]{1,8})$"
SHA_PATTERN = r"^[0-9a-f]{7,40}$"
BRANCH_PATTERN = r"^[A-Za-z0-9._/-]{1,100}$"
REQUEST_ID_PATTERN = r"^[0-9a-f]{6}$"
CODE_PATTERN = r"^[0-9]{3} ?[0-9]{3}$"
BACKUP_PATTERN = r"^[0-9]{8}-[0-9]{6}$"
GITHUB_URL_PATTERN = r"^https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:\.git)?$"
CONFIG_KEY_PATTERN = r"^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$"
SERVICE_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$"
MODEL_MAX = 200
TITLE_MAX = 200
_TEXT_CTRL = re.compile(r"[\x00-\x1f\x7f]")

# Read-only hint only for tools with no side effects at all. In doubt (network fetch,
# expiry/push, writing a first_prompt, starting proxies): no hint.
TOOLS = {}


class ToolError(Exception):
    pass


def _s(pattern=None, min_length=1, max_length=200, enum=None, description=None):
    p = {"type": "string"}
    if description:
        p["description"] = description
    if enum is not None:
        p["enum"] = list(enum)
    else:
        if pattern:
            p["pattern"] = pattern
        if min_length:
            p["minLength"] = min_length
        if max_length:
            p["maxLength"] = max_length
    return p


def _i(minimum=None, maximum=None, description=None):
    p = {"type": "integer"}
    if description:
        p["description"] = description
    if minimum is not None:
        p["minimum"] = minimum
    if maximum is not None:
        p["maximum"] = maximum
    return p


def _b(description=None):
    p = {"type": "boolean"}
    if description:
        p["description"] = description
    return p


def _schema(properties, required=None):
    return {"type": "object", "properties": properties,
            "required": list(required or []), "additionalProperties": False}


def _tool(name, description, schema, read_only=False):
    TOOLS[name] = {"description": description, "inputSchema": schema, "readOnlyHint": read_only}


PROJECT = _s(NAME_PATTERN, max_length=40, description="project name")
SESSION = _s(SESSION_PATTERN, max_length=8, description="session ID or unique prefix")
REF = _s(RUN_REF_PATTERN, max_length=15, description="run ID, session (its latest run), or unique prefix")
TARGET = _s(TARGET_PATTERN, max_length=18, description="staging, prod, or a session ID for its preview")
PROMPT = _s(min_length=1, max_length=100000, description="the task, written out fully")

_tool("overview",
      "Small overview of projects, deployments, pending approval requests and unfinished sessions. "
      "Not strictly read-only: it can expire requests and send approval pushes.",
      _schema({}))
_tool("sessions",
      "List a project's unfinished sessions (all=true also shows merged ones), with merge and container state.",
      _schema({"project": PROJECT, "all": _b("also show merged sessions")}, ["project"]), True)
_tool("runs",
      "List runs (newest first): runs of current sessions and recent deploys unless all=true. "
      "kind filters one kind of run.",
      _schema({"project": PROJECT, "kind": _s(enum=RUN_KINDS, description="run kind"),
               "all": _b("also runs of merged sessions and older deploys")}))
_tool("status",
      "Show a run/session by ref, or a deployment by project and target; deploy_job=true shows the "
      "deployment's last deploy job instead.",
      _schema({"ref": REF, "project": PROJECT, "target": TARGET,
               "deploy_job": _b("show the deployment's last deploy job")}), True)
_tool("logs",
      "Recent output of a run/session (ref) or an app deployment (project and target). tail defaults "
      "to 100 lines, maximum 500; logs keeps the tail when truncated.",
      _schema({"ref": REF, "project": PROJECT, "target": TARGET,
               "tail": _i(1, 500, "line count (default 100)"),
               "service": _s(SERVICE_PATTERN, max_length=64, description="deployment service"),
               "deploy_job": _b("the deployment's last deploy job instead of the app")}), True)
_tool("diff",
      "Changes on a session's branch: summary by default, full patch with patch=true. Keeps the head "
      "when truncated. Fetches from GitHub in GitHub mode, so not strictly read-only.",
      _schema({"project": PROJECT, "session": SESSION, "patch": _b("include the full patch (default false)")},
              ["project", "session"]))
_tool("log",
      "Commit history of a project's base branch, or of one session's branch. Fetches from GitHub "
      "in GitHub mode, so not strictly read-only.",
      _schema({"project": PROJECT, "session": SESSION,
               "limit": _i(1, 200, "number of commits (default 20)"),
               "all_commits": _b("include commits inside merged branches")}, ["project"]))
_tool("branches",
      "List agent branches with commits ahead/behind and whether they merge cleanly. Fetches from "
      "GitHub in GitHub mode.",
      _schema({"project": PROJECT}, ["project"]))
_tool("backups", "List prod's backup sets of a project.", _schema({"project": PROJECT}, ["project"]), True)
_tool("costs",
      "Model costs of finished runs from the ledger, optionally for one project and over N days.",
      _schema({"project": PROJECT, "days": _i(1, 3650, "days back (default 30)")}))
_tool("audit",
      "Recent audit log entries, optionally for one project.",
      _schema({"project": PROJECT, "limit": _i(1, 200, "entries (default 50)")}), True)
_tool("doctor", "Check the host setup; fix=true marks stale runs as failed.",
      _schema({"fix": _b("mark stale runs as failed")}))
_tool("inspect",
      "Read one piece of project information: config (JSON), databases, env_check, env_inherit, "
      "env_names or auth_users (the last two need environment).",
      _schema({"project": PROJECT,
               "what": _s(enum=("config", "databases", "env_check", "env_inherit", "env_names", "auth_users")),
               "environment": _s(enum=("staging", "prod"), description="for env_names and auth_users")},
              ["project", "what"]), True)
_tool("run",
      "Start a headless coding run. By default a new session; session resumes one, continue_latest "
      "resumes the most recent only when the user clearly means to continue. Returns a run and session ID.",
      _schema({"project": PROJECT, "prompt": PROMPT, "session": SESSION,
               "continue_latest": _b("resume the project's latest session"),
               "title": _s(max_length=TITLE_MAX, description="session title"),
               "model": _s(max_length=MODEL_MAX, description="model override for this run"),
               "allow_stale": _b("start even if the base cannot be fetched from GitHub")},
              ["project", "prompt"]))
_tool("session_action",
      "Act on a session: test, fix, rebase, sync (session optional), or set_title (needs title). "
      "test, fix, rebase and sync may start work; model and allow_stale are for rebase.",
      _schema({"project": PROJECT,
               "action": _s(enum=("test", "fix", "rebase", "sync", "set_title")),
               "session": SESSION,
               "title": _s(max_length=TITLE_MAX, description="new title for set_title"),
               "model": _s(max_length=MODEL_MAX, description="model override for rebase"),
               "allow_stale": _b("for rebase")}, ["project", "action"]))
_tool("maintain", "Start a maintenance run (dependency updates) in a new session.",
      _schema({"project": PROJECT}, ["project"]))
_tool("deploy_setup",
      "Start an agent run that writes deploy.toml (or checks it with refresh=true).",
      _schema({"project": PROJECT, "refresh": _b("check the existing deploy.toml"),
               "model": _s(max_length=MODEL_MAX, description="model override")}, ["project"]))
_tool("stop", "Stop a running run/deploy by ref, or by project and target.",
      _schema({"ref": REF, "project": PROJECT, "target": TARGET}))
_tool("deploy",
      "Deploy a project to staging, a preview (session target), or prod. prod only queues an approval "
      "request; it deploys after the user approves with their authenticator code.",
      _schema({"project": PROJECT, "target": _s(TARGET_PATTERN, max_length=18,
                                               description="staging, prod, or a session ID for its preview")},
              ["project", "target"]))
_tool("rollback", "Switch a deployment back to its previous release (prod asks for approval).",
      _schema({"project": PROJECT, "target": TARGET}, ["project", "target"]))
_tool("remove_preview", "Remove a session's preview deployment.",
      _schema({"project": PROJECT, "session": SESSION}, ["project", "session"]))
_tool("requests",
      "Show the approval queue, or one request by ID in any state. Never includes a request's body. "
      "Not strictly read-only: it can expire requests and send approval pushes.",
      _schema({"id": _s(REQUEST_ID_PATTERN, max_length=6, description="request ID")}))
_tool("request_change",
      "Queue an approval request for merge, revert, drop or restore. Only on the user's explicit word; "
      "the user approves it with their authenticator code before anything happens.",
      _schema({"action": _s(enum=("merge", "revert", "drop", "restore")),
               "project": PROJECT, "session": SESSION,
               "commit": _s(SHA_PATTERN, max_length=40, description="commit for revert"),
               "backup": _s(BACKUP_PATTERN, max_length=15, description="backup stamp for restore"),
               "skip_review": _b("merge: approve although the review hasn't passed"),
               "skip_tests": _b("merge: approve although the tests haven't passed")},
              ["action", "project"]))
_tool("request_admin",
      "Queue an approval request for a host command: init (empty or url, optional branch), undeploy, "
      "redeploy, config_set, config_unset, env_inherit, env_copy or rename. The user's approval code "
      "is required before it runs.",
      _schema({"action": _s(enum=("init", "undeploy", "redeploy", "config_set", "config_unset",
                                  "env_inherit", "env_copy", "rename")),
               "project": _s(NAME_PATTERN, max_length=40,
                             description="project name (init: the new project's name; rename: the current name)"),
               "target": TARGET,
               "purge": _b("undeploy: also delete data volumes and database"),
               "key": _s(CONFIG_KEY_PATTERN, max_length=80, description="config_set/unset: section.key"),
               "value": _s(max_length=4000, description="config_set value, or on/off for env_inherit"),
               "empty": _b("init: start from scratch"),
               "url": _s(GITHUB_URL_PATTERN, max_length=300, description="init: GitHub repository URL"),
               "branch": _s(BRANCH_PATTERN, max_length=100, description="init: base branch"),
               "new_name": _s(NAME_PATTERN, max_length=40, description="rename: new project name"),
               "from_env": _s(enum=("staging", "prod"), description="env_copy source"),
               "to_env": _s(enum=("staging", "prod"), description="env_copy destination")},
              ["action", "project"]))
_tool("approve",
      "Approve a pending request with a 6-digit code the user typed for that request. Never guess, "
      "reuse or invent a code. No waiting: check status or requests afterwards.",
      _schema({"request": _s(REQUEST_ID_PATTERN, max_length=6, description="request ID"),
               "code": _s(CODE_PATTERN, max_length=7, description="code from the user's authenticator")},
              ["request", "code"]))
_tool("reject", "Reject a queued or pending approval request.",
      _schema({"request": _s(REQUEST_ID_PATTERN, max_length=6, description="request ID")}, ["request"]))


def tool_specs():
    out = []
    for name, spec in TOOLS.items():
        item = {"name": name, "description": spec["description"], "inputSchema": spec["inputSchema"]}
        if spec.get("readOnlyHint"):
            item["annotations"] = {"readOnlyHint": True}
        out.append(item)
    return out


def _require(args, *keys):
    return all(k in args for k in keys)


def _reject_extra(args, allowed, context):
    extra = sorted(set(args) - set(allowed))
    if extra:
        raise ToolError(f"{context} does not take: {', '.join(extra)}")


def validate_tool_call(name, args):
    if name not in TOOLS:
        raise ToolError(f"unknown tool '{name}'")
    if args is None:
        args = {}
    if not isinstance(args, dict):
        raise ToolError("arguments must be a JSON object")
    schema = TOOLS[name]["inputSchema"]
    props = schema["properties"]
    extra = sorted(set(args) - set(props))
    if extra:
        raise ToolError(f"unexpected field(s): {', '.join(extra)}")
    for key in schema.get("required", []):
        if key not in args:
            raise ToolError(f"missing required field '{key}'")
    for key, value in args.items():
        p = props[key]
        if p["type"] == "string":
            if not isinstance(value, str):
                raise ToolError(f"field '{key}' must be a string")
            if key != "prompt" and _TEXT_CTRL.search(value):
                raise ToolError(f"field '{key}' contains control characters")
            if value.startswith("-"):
                raise ToolError(f"field '{key}' cannot start with '-'")
            if len(value) < p.get("minLength", 0):
                raise ToolError(f"field '{key}' is too short")
            if p.get("maxLength") and len(value) > p["maxLength"]:
                raise ToolError(f"field '{key}' is too long (at most {p['maxLength']} characters)")
            if p.get("enum") is not None and value not in p["enum"]:
                raise ToolError(f"field '{key}' must be one of: {', '.join(p['enum'])}")
            if p.get("pattern") and not re.fullmatch(p["pattern"], value):
                raise ToolError(f"field '{key}' has an invalid value")
        elif p["type"] == "integer":
            if type(value) is not int:
                raise ToolError(f"field '{key}' must be an integer")
            if p.get("minimum") is not None and value < p["minimum"]:
                raise ToolError(f"field '{key}' must be at least {p['minimum']}")
            if p.get("maximum") is not None and value > p["maximum"]:
                raise ToolError(f"field '{key}' must be at most {p['maximum']}")
        elif p["type"] == "boolean":
            if type(value) is not bool:
                raise ToolError(f"field '{key}' must be a boolean")
    _validate_specific(name, args)


def _ref_or_target(name, args, extra_fields=()):
    ref, project, target = args.get("ref"), args.get("project"), args.get("target")
    if ref is not None:
        if project is not None or target is not None:
            raise ToolError(f"{name}: give either ref or project and target, not both")
        for k in extra_fields:
            if k in args and args[k] not in (None, False):
                raise ToolError(f"{name}: {k} goes with project and target, not ref")
    else:
        if project is None or target is None:
            raise ToolError(f"{name}: give either ref, or both project and target")
    return ref, project, target


def _validate_specific(name, args):
    if name in ("status", "stop", "logs"):
        extra = ("deploy_job", "service") if name == "logs" else (("deploy_job",) if name == "status" else ())
        _ref_or_target(name, args, extra)
        if name == "logs" and "service" in args and (args.get("target") in (None, "") or args.get("ref") is not None):
            raise ToolError("logs: service goes with project and target")
    elif name == "inspect":
        what = args["what"]
        needs_env = what in ("env_names", "auth_users")
        if needs_env and "environment" not in args:
            raise ToolError(f"inspect: {what} needs environment (staging or prod)")
        if not needs_env and "environment" in args:
            raise ToolError(f"inspect: environment does not go with {what}")
    elif name == "run":
        if "session" in args and args.get("continue_latest"):
            raise ToolError("run: give session or continue_latest, not both")
        if not args["prompt"].strip():
            raise ToolError("run: the prompt is empty")
    elif name == "session_action":
        action = args["action"]
        if action != "sync" and "session" not in args:
            raise ToolError(f"session_action: {action} needs session")
        if action == "sync":
            _reject_extra(args, {"project", "action", "session"}, "session_action sync")
        elif action in ("test", "fix"):
            _reject_extra(args, {"project", "action", "session"}, f"session_action {action}")
        elif action == "rebase":
            _reject_extra(args, {"project", "action", "session", "model", "allow_stale"},
                          "session_action rebase")
        elif action == "set_title":
            if "title" not in args:
                raise ToolError("session_action set_title needs title")
            _reject_extra(args, {"project", "action", "session", "title"}, "session_action set_title")
    elif name == "request_change":
        action = args["action"]
        allowed = {
            "merge": ({"action", "project", "session", "skip_review", "skip_tests"}, ("session",)),
            "revert": ({"action", "project", "commit"}, ("commit",)),
            "drop": ({"action", "project", "session"}, ("session",)),
            "restore": ({"action", "project", "backup"}, ("backup",)),
        }[action]
        fields, needed = allowed
        _reject_extra(args, fields, f"request_change {action}")
        for k in needed:
            if k not in args:
                raise ToolError(f"request_change {action} needs {k}")
    elif name == "request_admin":
        action = args["action"]
        allowed = {
            "init": ({"action", "project", "empty", "url", "branch"}, ()),
            "undeploy": ({"action", "project", "target", "purge"}, ("target",)),
            "redeploy": ({"action", "project", "target"}, ("target",)),
            "config_set": ({"action", "project", "key", "value"}, ("key", "value")),
            "config_unset": ({"action", "project", "key"}, ("key",)),
            "env_inherit": ({"action", "project", "value"}, ("value",)),
            "env_copy": ({"action", "project", "from_env", "to_env"}, ("from_env", "to_env")),
            "rename": ({"action", "project", "new_name"}, ("new_name",)),
        }[action]
        fields, needed = allowed
        _reject_extra(args, fields, f"request_admin {action}")
        for k in needed:
            if k not in args:
                raise ToolError(f"request_admin {action} needs {k}")
        if action == "init":
            has_empty = args.get("empty") is True
            has_url = "url" in args
            if has_empty == has_url:
                raise ToolError("request_admin init: give either empty=true or url")
        elif action == "env_inherit" and args["value"] not in ("on", "off"):
            raise ToolError("request_admin env_inherit: value must be on or off")
        elif action == "env_copy" and args["from_env"] == args["to_env"]:
            raise ToolError("request_admin env_copy: from_env and to_env must differ")


def plan_call(name, args):
    """Return [{"label", "argv", "stdin"}] for a single-command tool; overview is orchestrated
    by execute_tool. Assumes validate_tool_call already passed (it validates again)."""
    validate_tool_call(name, args)
    if name == "overview":
        return []
    argv, stdin = _build(name, args)
    return [{"label": "main", "argv": argv, "stdin": stdin}]


def _build(name, args):
    """(argv list, stdin text or None) for one tool call."""
    if name == "sessions":
        return ["sessions", args["project"]] + (["--all"] if args.get("all") else []) + ["--json"], None
    if name == "runs":
        a = ["runs"]
        if args.get("project"):
            a.append(args["project"])
        if args.get("all"):
            a.append("--all")
        if args.get("kind"):
            a += ["-k", args["kind"]]
        return a + ["--json"], None
    if name == "status":
        if args.get("ref") is not None:
            a = ["status", args["ref"]]
        else:
            a = ["status", args["project"], args["target"]]
        if args.get("deploy_job"):
            a.append("--deploy")
        return a + ["--json"], None
    if name == "logs":
        a = ["logs"]
        if args.get("ref") is not None:
            a.append(args["ref"])
        else:
            a += [args["project"], args["target"]]
        if args.get("deploy_job"):
            a.append("--deploy")
        a += ["-n", str(args.get("tail", 100))]
        if args.get("service"):
            a += ["-s", args["service"]]
        return a, None
    if name == "diff":
        return ["diff", args["project"], args["session"]] + ([] if args.get("patch") else ["--stat"]), None
    if name == "log":
        a = ["log", args["project"]]
        if args.get("session"):
            a += ["-s", args["session"]]
        if args.get("limit") is not None:
            a += ["-n", str(args["limit"])]
        if args.get("all_commits"):
            a.append("-a")
        return a + ["--json"], None
    if name == "branches":
        return ["branches", args["project"], "--json"], None
    if name == "backups":
        return ["backups", args["project"], "--json"], None
    if name == "costs":
        a = ["costs"]
        if args.get("project"):
            a.append(args["project"])
        if args.get("days") is not None:
            a += ["--days", str(args["days"])]
        return a + ["--json"], None
    if name == "audit":
        a = ["audit"]
        if args.get("project"):
            a.append(args["project"])
        if args.get("limit") is not None:
            a += ["-n", str(args["limit"])]
        return a + ["--json"], None
    if name == "doctor":
        return ["doctor"] + (["--fix"] if args.get("fix") else []), None
    if name == "inspect":
        what = args["what"]
        p = args["project"]
        if what == "config":
            return ["config", p, "--json"], None
        if what == "databases":
            return ["db", p, "--json"], None
        if what == "env_check":
            return ["env", p, "check"], None
        if what == "env_inherit":
            return ["env", p, "inherit"], None
        if what == "env_names":
            return ["env", p, args["environment"], "list"], None
        return ["auth", p, args["environment"], "list"], None
    if name == "run":
        a = ["run", args["project"], "-p", "-", "--json"]
        if args.get("session"):
            a += ["-s", args["session"]]
        if args.get("continue_latest"):
            a.append("-c")
        if args.get("title"):
            a += ["-t", args["title"]]
        if args.get("model"):
            a += ["-m", args["model"]]
        if args.get("allow_stale"):
            a.append("--allow-stale")
        return a, args["prompt"]
    if name == "session_action":
        action, p, s = args["action"], args["project"], args.get("session")
        if action == "test":
            return ["test", p, s, "--json"], None
        if action == "fix":
            return ["fix", p, s, "--json"], None
        if action == "rebase":
            a = ["rebase", p, s]
            if args.get("model"):
                a += ["-m", args["model"]]
            if args.get("allow_stale"):
                a.append("--allow-stale")
            return a + ["--json"], None
        if action == "sync":
            return ["sync", p] + ([s] if s else []), None
        return ["title", p, s, args["title"]], None
    if name == "maintain":
        return ["maintain", args["project"], "--json"], None
    if name == "deploy_setup":
        a = ["deploy-setup", args["project"], "--json"]
        if args.get("refresh"):
            a.append("--refresh")
        if args.get("model"):
            a += ["-m", args["model"]]
        return a, None
    if name == "stop":
        if args.get("ref") is not None:
            return ["stop", args["ref"]], None
        return ["stop", args["project"], args["target"]], None
    if name == "deploy":
        return ["deploy", args["project"], args["target"], "--json"], None
    if name == "rollback":
        return ["rollback", args["project"], args["target"], "--json"], None
    if name == "remove_preview":
        return ["undeploy", args["project"], "preview-" + args["session"]], None
    if name == "requests":
        return ["requests"] + ([args["id"]] if args.get("id") else []) + ["--json"], None
    if name == "request_change":
        action = args["action"]
        a = ["request", "--json", action, args["project"]]
        if action in ("merge", "drop"):
            a.append(args["session"])
        elif action == "revert":
            a.append(args["commit"])
        else:
            a.append(args["backup"])
        if action == "merge":
            if args.get("skip_review"):
                a.append("--skip-review")
            if args.get("skip_tests"):
                a.append("--skip-tests")
        return a, None
    if name == "request_admin":
        action = args["action"]
        p = args["project"]
        if action == "init":
            a = ["request", "--json", "init", p]
            if args.get("empty"):
                a.append("--empty")
            else:
                a += ["--from", args["url"]]
            if args.get("branch"):
                a += ["--branch", args["branch"]]
            return a, None
        if action == "undeploy":
            a = ["request", "--json", "undeploy", p, args["target"]]
            if args.get("purge"):
                a.append("--purge")
            return a, None
        if action == "redeploy":
            return ["request", "--json", "redeploy", p, args["target"]], None
        if action == "config_set":
            return ["request", "--json", "config", p, "set", args["key"], args["value"]], None
        if action == "config_unset":
            return ["request", "--json", "config", p, "unset", args["key"]], None
        if action == "env_inherit":
            return ["request", "--json", "env", p, "inherit", args["value"]], None
        if action == "env_copy":
            return ["request", "--json", "env", p, "copy", args["from_env"], args["to_env"]], None
        return ["request", "--json", "rename", p, args["new_name"]], None
    if name == "approve":
        return ["approve", args["request"], args["code"], "--json"], None
    if name == "reject":
        return ["reject", args["request"]], None
    raise ToolError(f"unknown tool '{name}'")


def still_running_message(name, args):
    if name in ("request_change", "request_admin", "approve"):
        check = "requests (or requests <id> for the request's result)"
    elif name in ("run", "session_action", "maintain", "deploy_setup", "deploy", "rollback"):
        check = "status <run or project target>, or runs"
    elif name == "stop":
        check = "status or runs"
    else:
        check = "status, runs or requests"
    return f"Still running after the time limit. Check later with: {check}."


def execute_tool(name, args, run_one):
    """Validate and run a tool call. run_one(argv, stdin) returns
    {"returncode": int|None, "stdout": str, "stderr": str, "running": bool, "busy": bool}."""
    validate_tool_call(name, args)
    if name == "overview":
        outputs = []
        for label, argv in (("projects", ["projects", "--json"]),
                            ("deployments", ["deployments", "--json"]),
                            ("requests", ["requests", "--json"])):
            outputs.append(_output(label, argv, None, run_one))
        projects_out = next(o for o in outputs if o["label"] == "projects")
        names = []
        if not projects_out.get("running") and not projects_out.get("busy") \
                and projects_out.get("returncode") == 0:
            try:
                data = json.loads(projects_out.get("stdout") or "")
                if isinstance(data, list):
                    names = [r.get("name") for r in data if isinstance(r, dict)
                             and isinstance(r.get("name"), str)
                             and re.fullmatch(NAME_PATTERN, r["name"])]
            except ValueError:
                pass
        for p in names:
            outputs.append(_output(f"sessions:{p}", ["sessions", p, "--json"], None, run_one))
        return shape_outputs(name, args, outputs)
    step = plan_call(name, args)[0]
    out = _output("main", step["argv"], step["stdin"], run_one)
    return shape_outputs(name, args, [out])


def _output(label, argv, stdin, run_one):
    try:
        res = run_one(argv, stdin)
    except Exception as e:     # a runner failure is a command failure, never a traceback
        res = {"returncode": 1, "stdout": "", "stderr": f"could not run skyard: {e}"}
    return {"label": label, "argv": argv, "stdin": stdin,
            "returncode": res.get("returncode"), "stdout": res.get("stdout") or "",
            "stderr": res.get("stderr") or "", "running": bool(res.get("running")),
            "busy": bool(res.get("busy"))}


# --- Result shaping ---------------------------------------------------------------------

def _clip(s, limit):
    if not isinstance(s, str):
        s = str(s)
    if len(s) <= limit:
        return s
    return s[:limit] + f"… [truncated: {len(s) - limit} chars]"


def _result_text(text, keep="head", budget=TEXT_BUDGET):
    if len(text) <= budget:
        return text
    omitted = len(text) - budget
    if keep == "tail":
        return f"[truncated: {omitted} earlier chars]\n" + text[-budget:]
    return text[:budget] + f"\n[truncated: {omitted} later chars]"


def _limit(items, limit=ITEM_LIMIT):
    if len(items) <= limit:
        return items, 0
    return items[:limit], len(items) - limit


def _shrink_strings(obj, limit):
    if isinstance(obj, str):
        return _clip(obj, limit)
    if isinstance(obj, list):
        return [_shrink_strings(x, limit) for x in obj]
    if isinstance(obj, dict):
        return {k: _shrink_strings(v, limit) for k, v in obj.items()}
    return obj


def _json_text(obj):
    text = json.dumps(obj, ensure_ascii=False, indent=2)
    if len(text) > TEXT_BUDGET:
        for limit in (1024, 512, 256, 128, 64, 32, 16):
            shrunk = _shrink_strings(obj, limit)
            text = json.dumps(shrunk, ensure_ascii=False, indent=2)
            if len(text) <= TEXT_BUDGET:
                return text
            text = json.dumps(shrunk, ensure_ascii=False, separators=(",", ":"))
            if len(text) <= TEXT_BUDGET:
                return text
    return text


def _parse(stdout):
    try:
        return json.loads(stdout)
    except ValueError as e:
        raise ToolError(f"skyard returned invalid JSON: {e}") from e


def _request_row(r, queue=False):
    keys = ["id", "title", "status", "display", "deploy", "exit_code", "result", "expires"]
    if queue:
        keys = ["id", "kind", "project", "title", "status", "display", "requested_by",
                "created", "queued", "activated", "expires", "deploy", "exit_code", "result"]
    out = {k: r.get(k) for k in keys if k in r}
    if "result" in out and out["result"] is not None:
        out["result"] = _clip(out["result"], 4000)
    if "title" in out and out["title"] is not None:
        out["title"] = _clip(out["title"], TITLE_MAX)
    return out


def _run_row(r, compact=True):
    keys = ("run", "project", "session", "kind", "mode", "status", "started", "ended", "exit_code",
            "ahead", "model", "branch", "instance", "release", "commit", "url", "pr_url", "warning",
            "action", "base", "tip", "usage", "actor", "purpose", "resumed")
    out = {k: r.get(k) for k in keys if k in r and r.get(k) is not None}
    for k, lim in (("task", 300 if compact else 2000), ("prompt", 300 if compact else 2000),
                   ("message", 400 if compact else 4000), ("url", 500), ("pr_url", 500)):
        if r.get(k) is not None:
            out[k] = _clip(r[k], lim)
    if r.get("warning"):
        out["warning"] = _clip(r["warning"], 500)
    return out


def _session_row(m, overview=False):
    if overview:
        return {"session": m.get("session"), "title": _clip(m.get("title") or "", TITLE_MAX),
                "merge": m.get("merge"), "state": m.get("state")}
    keys = ("session", "project", "branch", "base_branch", "title", "created", "last_used", "runs",
            "last_run", "ahead", "merge", "is_merged", "container_running", "state", "dev",
            "dev_url", "shared_url", "review", "tests", "pr", "merged", "outcome", "history", "base")
    out = {k: m.get(k) for k in keys if k in m and m.get(k) is not None}
    if out.get("title") is not None:
        out["title"] = _clip(out["title"], TITLE_MAX)
    return out


def _deployment_row(r):
    keys = ("project", "deployment", "state", "url", "commit", "services", "runtime",
            "runtime_configured", "updated", "last_job")
    return {k: r.get(k) for k in keys if k in r}


def _shape_request_result(obj):
    return {
        "request": obj.get("request"),
        "status": obj.get("status"),
        "title": obj.get("title"),
        "command": obj.get("display") or obj.get("title"),
        "waiting_ahead": obj.get("waiting_ahead"),
        "expires": obj.get("expires"),
        "exit_code": obj.get("exit_code"),
        "result": _clip(obj.get("output") or obj.get("result") or "", 4000) or None,
        "run": obj.get("run"),
        "project": obj.get("project"),
        "instance": obj.get("instance"),
    }


def _shape_approve(obj):
    if "request" in obj or "display" in obj or "output" in obj:
        return _shape_request_result(obj)
    if "run" in obj:
        return {"request": None, "status": "approved", "run": obj.get("run"),
                "project": obj.get("project"), "instance": obj.get("instance")}
    return obj


def shape_outputs(name, args, outputs):
    """Shape command outputs into one MCP text result and isError."""
    if name == "overview":
        return _shape_overview(outputs)
    out = outputs[0]
    if out.get("busy"):
        return "skyard is busy running other commands; try again shortly.", True
    if out.get("running"):
        return still_running_message(name, args), False
    rc = out.get("returncode")
    if rc != 0:
        msg = (out.get("stderr") or "").strip() or (out.get("stdout") or "").strip() or f"skyard exited with status {rc}"
        return _result_text(msg, "tail"), True
    stdout = out.get("stdout") or ""
    try:
        text = _shape_success(name, args, stdout)
    except ToolError as e:
        return str(e), True
    return text, False


def _shape_overview(outputs):
    by_label = {o["label"]: o for o in outputs}
    for label in ("projects", "deployments", "requests"):
        o = by_label.get(label)
        if not o:
            return f"overview: {label} was not run", True
        if o.get("busy"):
            return "skyard is busy running other commands; try again shortly.", True
        if o.get("running"):
            return still_running_message("overview", {}), False
    po = by_label["projects"]
    if po.get("returncode") != 0:
        msg = (po.get("stderr") or po.get("stdout") or "projects failed").strip()
        return _result_text(msg, "tail"), True
    try:
        projects = _parse(po.get("stdout") or "")
        if not isinstance(projects, list):
            raise ToolError("projects returned an unexpected shape")
    except ToolError as e:
        return str(e), True

    errors = {}
    def parse_optional(label, default):
        o = by_label.get(label)
        if o.get("running"):
            errors[label] = "still running"
            return default
        if o.get("returncode") != 0:
            errors[label] = (o.get("stderr") or o.get("stdout") or f"exit {o.get('returncode')}").strip()[:500]
            return default
        try:
            data = _parse(o.get("stdout") or "")
        except ToolError as e:
            errors[label] = str(e)[:500]
            return default
        return data if isinstance(data, list) else default

    deployments = [_deployment_row(r) for r in parse_optional("deployments", []) if isinstance(r, dict)]
    raw_requests = parse_optional("requests", [])
    requests = [_request_row(r, queue=True) for r in raw_requests if isinstance(r, dict)]
    deployments, d_omitted = _limit(deployments)
    requests, r_omitted = _limit(requests)

    out_projects = []
    for p in projects:
        if not isinstance(p, dict) or not isinstance(p.get("name"), str):
            continue
        row = {"name": p.get("name"), "branch": p.get("branch"), "model": p.get("model")}
        o = by_label.get(f"sessions:{p['name']}")
        if not o:
            row["sessions"] = []
        elif o.get("running"):
            row["sessions"] = []
            row["error"] = "sessions still running"
        elif o.get("returncode") != 0:
            row["sessions"] = []
            row["error"] = (o.get("stderr") or o.get("stdout") or f"exit {o.get('returncode')}").strip()[:500]
        else:
            try:
                data = _parse(o.get("stdout") or "")
                if not isinstance(data, list):
                    raise ToolError("sessions returned an unexpected shape")
                sessions = [_session_row(m, overview=True) for m in data if isinstance(m, dict)]
                sessions, omitted = _limit(sessions, 10)
                row["sessions"] = sessions
                if omitted:
                    row["omitted"] = omitted
            except ToolError as e:
                row["sessions"] = []
                row["error"] = str(e)[:500]
        out_projects.append(row)
    result = {"projects": out_projects, "deployments": deployments, "requests": requests}
    if d_omitted:
        result["deployments_omitted"] = d_omitted
    if r_omitted:
        result["requests_omitted"] = r_omitted
    if errors:
        result["errors"] = errors
    return _json_text(result), False


def _shape_success(name, args, stdout):
    if name == "logs":
        return _result_text(stdout, "tail")
    if name == "diff":
        return _result_text(stdout, "head")
    if name in ("doctor", "remove_preview", "reject"):
        return _result_text(stdout, "head")
    if name == "session_action" and args["action"] in ("sync", "set_title"):
        return _result_text(stdout, "head")
    if name == "inspect" and args["what"] in ("env_check", "env_inherit", "env_names", "auth_users"):
        return _result_text(stdout, "head")

    data = _parse(stdout)
    if name == "sessions":
        items = [_session_row(m) for m in data] if isinstance(data, list) else []
        items, omitted = _limit(items)
        obj = {"sessions": items}
        if omitted:
            obj["omitted"] = omitted
        return _json_text(obj)
    if name == "runs":
        items = [_run_row(r) for r in data] if isinstance(data, list) else []
        items, omitted = _limit(items)
        obj = {"runs": items}
        if omitted:
            obj["omitted"] = omitted
        return _json_text(obj)
    if name == "status":
        if isinstance(data, dict) and ("deployment" in data or "last_job" in data) and "run" not in data:
            return _json_text(_deployment_row(data))
        return _json_text(_run_row(data, compact=False) if isinstance(data, dict) else data)
    if name == "log":
        items = [{"commit": r.get("commit"), "date": r.get("date"), "author": r.get("author"),
                  "subject": _clip(r.get("subject") or "", 300)}
                 for r in data if isinstance(r, dict)] if isinstance(data, list) else []
        items, omitted = _limit(items)
        obj = {"commits": items}
        if omitted:
            obj["omitted"] = omitted
        return _json_text(obj)
    if name == "branches":
        items = []
        for r in data if isinstance(data, list) else []:
            if not isinstance(r, dict):
                continue
            row = dict(r)
            if row.get("title") is not None:
                row["title"] = _clip(row["title"], TITLE_MAX)
            if row.get("changes") is not None:
                row["changes"] = _clip(row["changes"], 300)
            items.append(row)
        items, omitted = _limit(items)
        obj = {"branches": items}
        if omitted:
            obj["omitted"] = omitted
        return _json_text(obj)
    if name == "backups":
        items = []
        for r in data if isinstance(data, list) else []:
            if not isinstance(r, dict):
                continue
            row = dict(r)
            files = r.get("files") if isinstance(r.get("files"), list) else []
            row["files"] = [{k: _clip(v, 200) if isinstance(v, str) else v for k, v in f.items()}
                            for f in files if isinstance(f, dict)]
            items.append(row)
        items, omitted = _limit(items)
        obj = {"backups": items}
        if omitted:
            obj["omitted"] = omitted
        return _json_text(obj)
    if name == "costs":
        if isinstance(data, dict) and isinstance(data.get("projects"), list):
            projects, omitted = _limit(data["projects"])
            obj = {"days": data.get("days"), "projects": projects}
            if omitted:
                obj["projects_omitted"] = omitted
            return _json_text(obj)
        return _json_text(data)
    if name == "audit":
        items = []
        for e in data if isinstance(data, list) else []:
            if not isinstance(e, dict):
                continue
            row = {}
            for k, v in e.items():
                if isinstance(v, str):
                    row[k] = _clip(v, 500 if k in ("prompt", "message", "command", "result") else 200)
                else:
                    row[k] = v
            items.append(row)
        if len(items) > ITEM_LIMIT:
            omitted = len(items) - ITEM_LIMIT
            items = items[-ITEM_LIMIT:]     # keep the newest audit entries
            obj = {"entries": items, "omitted": omitted}
        else:
            obj = {"entries": items}
        return _json_text(obj)
    if name == "inspect":
        what = args["what"]
        if what == "config":
            return _json_text(_shrink_strings(data, 500))
        if what == "databases":
            items = data if isinstance(data, list) else []
            items, omitted = _limit(items)
            obj = {"databases": items}
            if omitted:
                obj["omitted"] = omitted
            return _json_text(obj)
    if name == "requests":
        if args.get("id"):
            return _json_text(_request_row(data) if isinstance(data, dict) else data)
        items = [_request_row(r, queue=True) for r in data if isinstance(r, dict)] if isinstance(data, list) else []
        items, omitted = _limit(items)
        obj = {"requests": items}
        if omitted:
            obj["omitted"] = omitted
        return _json_text(obj)
    if name in ("request_change", "request_admin"):
        return _json_text(_shape_request_result(data if isinstance(data, dict) else {}))
    if name == "approve":
        return _json_text(_shape_approve(data if isinstance(data, dict) else {}))
    if name == "deploy" and isinstance(data, dict) and "request" in data:
        return _json_text(_shape_request_result(data))
    if name == "rollback" and isinstance(data, dict) and "request" in data:
        return _json_text(_shape_request_result(data))
    if name in ("run", "session_action", "maintain", "deploy_setup", "deploy", "rollback"):
        if isinstance(data, dict):
            return _json_text(_run_row(data) if "run" in data and "status" in data
                              else {k: data.get(k) for k in ("run", "project", "session", "instance")
                                    if data.get(k) is not None})
        return _json_text(data)
    return _json_text(data)
