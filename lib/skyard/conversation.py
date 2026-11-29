# skyard: conversation - Session titles, and pi's conversation files (read defensively).
# Part of the skyard CLI: bin/skyard loads lib/skyard/*.py in order into one namespace,
# so every part sees everything defined in the parts before it (and, at run time, after it).

# --- Session titles ----------------------------------------------------------
# A new interactive session gets a placeholder title with its start time. When it ends, skyard
# replaces it with the first line of the first message to pi, or of the first commit (sessions
# by hand), unless the owner gave a title (--title, skyard title).

def clean_title(text):
    for line in str(text).splitlines():
        line = " ".join("".join(ch if ch.isprintable() else " " for ch in line).split())
        if line and not line.startswith("/"):
            return line if len(line) <= 72 else line[:71].rstrip() + "…"
    return None


def _user_text(obj, depth=0):
    """The text of the first user message in a pi session record, wherever it sits."""
    if depth > 8:
        return None
    if isinstance(obj, dict):
        if obj.get("role") == "user":
            c = obj.get("content")
            if isinstance(c, str):
                return c
            if isinstance(c, list):
                parts = [x.get("text", "") for x in c if isinstance(x, dict) and x.get("type") == "text"]
                if any(parts):
                    return " ".join(parts)
        children = obj.values()
    elif isinstance(obj, list):
        children = obj
    else:
        return None
    for v in children:
        r = _user_text(v, depth + 1)
        if r:
            return r
    return None


# --- pi's conversation ------------------------------------------------------------
# pi keeps each conversation as a .jsonl file in the session's pi folder: one JSON object per
# line, {"type": "message", "id", "parentId", "timestamp", "message": {"role", "content"}}
# among others (session, model_change, ...). The agent can write to these files, so they are
# read defensively: no links, regular files only, size caps, and no terminal control
# characters in what gets printed. Unknown entries are skipped, so a new pi version at worst
# shows less, never fails.

PI_LOG_MAX = 16 << 20   # bytes read per conversation file
_ESC_RE = re.compile(r"\x1b(\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(\x07|\x1b\\)?|[@-Z\\-_])")
_CTRL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\x80-\x9f]")


def clean_text(s):
    """Text from the agent, safe to print: no escape sequences or control characters."""
    return _CTRL_RE.sub("", _ESC_RE.sub("", str(s))).replace("\t", "    ")


def pi_sessions_root(name, session):
    """pi's sessions folder, or None if the agent made it a symlink or it leads elsewhere: the
    agent can write there, and root reads it."""
    pi = f"{sess_dir(name, session)}/pi"
    root = f"{pi}/sessions"
    if os.path.islink(pi) or os.path.islink(root) or not os.path.isdir(root):
        return None
    if os.path.realpath(root) != os.path.join(os.path.realpath(pi), "sessions"):
        return None
    return root


def pi_files(name, session):
    return jsonl_files(pi_sessions_root(name, session))


def jsonl_files(root):
    """The .jsonl files pi wrote under root (a sessions folder), without following symlinks."""
    files = []
    if root is None or os.path.islink(root) or not os.path.isdir(root):
        return files
    for top, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(top, d))]
        if top.count(os.sep) - root.count(os.sep) > 2:
            dirs[:] = []
        files += [os.path.join(top, n) for n in names if n.endswith(".jsonl")]
    return sorted(files)


_PI_CACHE = {}            # path -> {"ino", "off", "rest", "entries"}: what was read so far
_PI_LOCK = threading.Lock()


def read_jsonl(path, limit=PI_LOG_MAX):
    """The JSON objects of a .jsonl file pi writes. Kept between calls and only the new end is
    read (pi only appends), so a live view of a long session stays cheap. A file bigger than
    limit is read from its last limit bytes."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return []
    with os.fdopen(fd, "rb") as f, _PI_LOCK:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode):
            return []
        c = _PI_CACHE.get(path)
        if not c or c["ino"] != st.st_ino or st.st_size < c["off"]:
            start = max(0, st.st_size - limit)
            c = {"ino": st.st_ino, "off": start, "rest": b"", "entries": [], "cut": start > 0}
        f.seek(c["off"])
        data = c["rest"] + f.read(min(limit, st.st_size - c["off"]))
        c["off"] += len(data) - len(c["rest"])
        lines = data.split(b"\n")
        c["rest"] = lines.pop()   # an unfinished last line: next time
        if c.pop("cut", False) and lines:
            lines = lines[1:]     # started in the middle of a line
        for line in lines:
            try:
                obj = json.loads(line.decode("utf-8", "replace"))
            except (ValueError, RecursionError):
                continue
            if isinstance(obj, dict):
                c["entries"].append(obj)
        _PI_CACHE[path] = c
        return list(c["entries"])


def parse_ts(s):
    try:
        d = dt.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return None


def pi_messages(name, session, since=None, until=None):
    """[(time, message)] of the session's conversations, oldest first, between since and
    until (datetimes, or None). Per file only the active branch (pi can rewind and fork):
    from the last entry back along parentId."""
    out = []
    for path in pi_files(name, session):
        entries = read_jsonl(path)
        by_id = {e.get("id"): e for e in entries if e.get("id")}
        path_ids, cur = set(), entries[-1] if entries else None
        while cur is not None and cur.get("id") not in path_ids and len(path_ids) <= len(entries):
            path_ids.add(cur.get("id"))
            cur = by_id.get(cur.get("parentId"))
        on_path = lambda e: not by_id or e.get("id") in path_ids or len(path_ids) < 2
        for e in entries:
            if e.get("type") != "message" or not isinstance(e.get("message"), dict) or not on_path(e):
                continue
            when = parse_ts(e.get("timestamp"))
            if when is None or (since and when < since) or (until and when > until):
                continue
            out.append((when, e["message"]))
    out.sort(key=lambda x: x[0])
    return out


# --- Model usage and cost -----------------------------------------------------------------
# pi records each model call in its session files: tokens, and the cost OpenRouter reported
# for it. A run's usage is the sum of the calls in its time window, rewound branches included
# (they were paid for). The files are the agent's, so these are its numbers: good for "what
# did this cost", while the OpenRouter key's usage (skyard doctor, skyard costs) is the bill.

USAGE_KEYS = ("calls", "input", "output", "cache_read", "cache_write", "cost")


def usage_totals(files, since=None, until=None):
    tot: dict[str, float] = dict.fromkeys(USAGE_KEYS, 0)
    num = lambda x: x if isinstance(x, (int, float)) and not isinstance(x, bool) and 0 <= x < 1e12 else 0
    for path in files:
        for e in read_jsonl(path):
            m = e.get("message") if e.get("type") == "message" else None
            if not isinstance(m, dict) or m.get("role") != "assistant" or not isinstance(m.get("usage"), dict):
                continue
            when = parse_ts(e.get("timestamp"))
            if when is None or (since and when < since) or (until and when > until):
                continue
            u = m["usage"]
            cost = u.get("cost") if isinstance(u.get("cost"), dict) else {}
            if not any(num(v) for v in (u.get("input"), u.get("output"), cost.get("total"))):
                continue   # nothing usable in it
            tot["calls"] += 1
            tot["input"] += num(u.get("input"))
            tot["output"] += num(u.get("output"))
            tot["cache_read"] += num(u.get("cacheRead"))
            tot["cache_write"] += num(u.get("cacheWrite"))
            tot["cost"] += num(cost.get("total"))
    tot["cost"] = round(tot["cost"], 6)
    return tot


def run_usage(rec):
    """The model usage of a run (live for a running one), or None for runs without pi."""
    if rec.get("kind") == "deploy" or not os.path.isdir(sess_dir(rec["project"], rec["session"])):
        return rec.get("usage")
    return usage_totals(pi_files(rec["project"], rec["session"]), *run_window(rec))


def costs_log():
    return f"{STATE}/costs.jsonl"


_COSTS_CACHE = {"mtime": None, "entries": []}


def cost_entries():
    """The cost ledger's lines (read again only when the file changed: the UI asks often)."""
    try:
        mtime = os.stat(costs_log()).st_mtime_ns
    except OSError:
        return []
    if mtime != _COSTS_CACHE["mtime"]:
        entries = []
        with open(costs_log(), encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if isinstance(e, dict) and isinstance(e.get("cost", 0), (int, float)):
                    entries.append(e)
        _COSTS_CACHE.update(mtime=mtime, entries=entries)
    return _COSTS_CACHE["entries"]


def cost_sum(project, session=None, days=None):
    """(total cost, runs, review cost) from the ledger, for a project or one of its sessions."""
    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days) if days else None
    total = reviews = 0.0
    n = 0
    for e in cost_entries():
        if e.get("project") != project or (session and e.get("session") != session):
            continue
        if since:
            when = parse_ts(e.get("time"))
            if when is None or when < since:
                continue
        total += e.get("cost") or 0
        reviews += (e.get("cost") or 0) if e.get("kind") == "review" else 0
        n += 1
    return total, n, reviews


def money(x):
    return f"${x:.2f}" if x >= 0.01 or x == 0 else f"${x:.4f}"


def run_kind(r):
    """What a run was: headless, interactive (pi), review, deploy, redeploy, rollback."""
    if r.get("kind") in ("review", "test"):
        return r["kind"]
    if r.get("kind") == "deploy":
        task = r.get("task") or ""
        return r.get("action") or ("rollback" if task.startswith("rollback") else
                                   "redeploy" if task.startswith("redeploy") else "deploy")
    return r.get("mode") or "headless"


RUN_KINDS = ("headless", "interactive", "review", "test", "deploy", "redeploy", "rollback")


def record_cost(rec):
    """One line per finished run with model calls, in a ledger that outlives the run records."""
    u = rec.get("usage") or {}
    if not u.get("calls"):
        return
    line = {"time": rec.get("ended") or now(), "project": rec["project"], "session": rec.get("session"),
            "run": rec["run"], "kind": rec.get("kind") or rec.get("mode"), "model": rec.get("model"),
            **{k: u.get(k, 0) for k in USAGE_KEYS}}
    os.makedirs(STATE, exist_ok=True)
    fd = os.open(costs_log(), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)   # drop_costs may be rewriting it
        f.write(json.dumps(line) + "\n")


def drop_costs(keep):
    """Remove the ledger's lines whose project keep(project) refuses; returns how many went.
    Rewritten in place under the same lock record_cost takes, so no new line is lost."""
    if not os.path.exists(costs_log()):
        return 0
    with open(costs_log(), "r+", encoding="utf-8", errors="replace") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        lines = f.readlines()
        kept = []
        for line in lines:
            try:
                project = json.loads(line).get("project")
            except (ValueError, AttributeError):
                project = None
            if project is None or keep(project):
                kept.append(line)
        if len(kept) != len(lines):
            f.seek(0)
            f.writelines(kept)
            f.truncate()
    return len(lines) - len(kept)


def fmt_cost(u):
    if not u or not u.get("calls"):
        return "-"
    c = u.get("cost") or 0
    return f"${c:.4f}" if c < 0.01 else f"${c:.2f}"


def fmt_tokens(n):
    return f"{n / 1e6:.1f}M" if n >= 1e6 else f"{n / 1e3:.1f}k" if n >= 1e3 else str(int(n))


def usage_line(u):
    if not u or not u.get("calls"):
        return None
    return (f"{fmt_cost(u)}  ({u['calls']} model calls, {fmt_tokens(u['input'])} in, "
            f"{fmt_tokens(u['output'])} out, {fmt_tokens(u['cache_read'])} from cache)")


def content_parts(content):
    """[(kind, value)] from a message's content: ("text", str), ("thinking", str),
    ("tool", (name, arguments)), ("result", str)."""
    if isinstance(content, str):
        return [("text", content)]
    parts = []
    for c in content if isinstance(content, list) else []:
        if not isinstance(c, dict):
            continue
        kind = c.get("type")
        if kind == "text":
            parts.append(("text", c.get("text") or ""))
        elif kind in ("thinking", "reasoning"):
            parts.append(("thinking", c.get("thinking") or c.get("text") or ""))
        elif kind in ("toolCall", "tool_use", "toolUse", "tool_call"):
            args = c.get("arguments", c.get("input", c.get("args", {})))
            parts.append(("tool", (c.get("name") or "tool", args)))
        elif kind == "image":
            parts.append(("text", "[image]"))
    return parts


def tool_summary(name, args):
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            return args.splitlines()[0][:120] if args else ""
    if not isinstance(args, dict):
        return ""
    for k in ("command", "path", "file_path", "filePath", "file", "pattern", "query", "url"):
        if isinstance(args.get(k), str):
            first = args[k].strip().splitlines()
            more = " …" if len(first) > 1 else ""
            return (first[0] if first else "")[:120] + more
    return json.dumps(args, ensure_ascii=False)[:120]


def render_conversation(msgs, full=False, thinking=False):
    """Lines for pi's conversation: your prompts, pi's answers, one line per tool call (with the
    result's size, or all of it with full)."""
    lines = []
    def block(label, text):
        rows = clean_text(text).strip().splitlines() or [""]
        lines.append(f"{label:8} {rows[0]}")
        lines.extend(f"{'':8} {r}" for r in rows[1:])
    for _, m in msgs:
        role = m.get("role")
        parts = content_parts(m.get("content"))
        if role == "user":
            text = "\n".join(v for k, v in parts if k == "text").strip()
            if text:
                lines.append("")
                block("▌you", text)
        elif role == "assistant":
            for k, v in parts:
                if k == "text" and v.strip():
                    block("  pi", v)
                elif k == "thinking" and thinking and v.strip():
                    block("  think", v)
                elif k == "tool":
                    lines.append(f"  ▸ {clean_text(v[0])[:12]:6} {clean_text(tool_summary(*v))}")
        elif role in ("toolResult", "tool", "tool_result"):
            text = clean_text("\n".join(v for k, v in parts if k == "text")).rstrip()
            rows = text.splitlines()
            err = m.get("isError") or m.get("is_error")
            if full and rows:
                lines.extend(f"{'':10}│ {r}" for r in rows[:400])
                if len(rows) > 400:
                    lines.append(f"{'':10}│ … ({len(rows) - 400} more lines)")
            elif err:
                lines.append(f"{'':10}↳ error: {(rows or [''])[0][:100]}")
            elif len(rows) > 1:
                lines.append(f"{'':10}↳ {len(rows)} lines")
    return lines


def run_window(rec):
    since = parse_ts(rec.get("started"))
    until = parse_ts(rec["ended"]) if rec.get("ended") and rec.get("status") not in ("running", "detached") else None
    return since, until


def run_conversation_lines(rec, all_runs=False, full=False, thinking=False):
    """pi's conversation in a run (or the whole session), plus a headless run's errors. None if
    pi's files have nothing for it."""
    if not os.path.isdir(sess_dir(rec["project"], rec["session"])):
        return None
    window = (None, None) if all_runs else run_window(rec)
    lines = render_conversation(pi_messages(rec["project"], rec["session"], *window), full, thinking)
    if not lines:
        return None
    if lines[0] == "":
        lines = lines[1:]
    pth = run_path(rec["run"], "log")
    errors = ""
    if not all_runs and os.path.exists(pth):
        with open(pth, encoding="utf-8", errors="replace") as f:
            errors = f.read(200_000).strip()
    if errors:
        lines += ["", "===== errors ====="] + clean_text(errors).splitlines()
    return lines


def run_first_prompt(rec):
    """The first thing you wrote to pi in an interactive run (for lists), or None."""
    if rec.get("kind") == "deploy" or rec.get("prompt") or not os.path.isdir(sess_dir(rec["project"], rec["session"])):
        return None
    for _, m in pi_messages(rec["project"], rec["session"], *run_window(rec)):
        if m.get("role") == "user":
            text = "\n".join(v for k, v in content_parts(m.get("content")) if k == "text")
            title = clean_title(clean_text(text))
            if title:
                return title
    return None


def run_label(rec):
    """What a run was about, in one line: its prompt, its task, or for an interactive run the
    first thing you wrote (looked up once it ended, then kept in the run record)."""
    text = rec.get("task") or rec.get("prompt")
    if not text and rec.get("kind") == "deploy":
        text = f"deploy {rec.get('instance', '')}"
    if not text and rec.get("mode") == "interactive":
        if "first_prompt" not in rec and rec.get("status") not in ("running", "detached"):
            rec["first_prompt"] = run_first_prompt(rec)
            stored = read_json(run_path(rec["run"]))
            if stored is not None:
                stored["first_prompt"] = rec["first_prompt"]
                write_json(run_path(rec["run"]), stored)
        if not rec.get("first_prompt") and rec.get("status") in ("running", "detached"):
            found = run_first_prompt(rec)
            if found:   # keep it once there is one; until then it's looked up again
                rec["first_prompt"] = found
                stored = read_json(run_path(rec["run"]))
                if stored is not None:
                    stored["first_prompt"] = found
                    write_json(run_path(rec["run"]), stored)
        text = rec.get("first_prompt") or "(interactive)"
    return ((text or "").splitlines() or [""])[0]


def first_pi_message(name, session):
    """The first thing the owner wrote to pi in this session, from pi's session files. The agent
    can write to those, so: no symlinks, regular files only, at most 1 MB read, text only."""
    files = []
    top = pi_sessions_root(name, session)
    for root, dirs, names in os.walk(top) if top else []:
        dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(root, d))]
        if root.count(os.sep) - sess_dir(name, session).count(os.sep) > 4:
            dirs[:] = []
        files += [os.path.join(root, n) for n in names if n.endswith(".jsonl")]
    for path in sorted(files):
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError:
            continue
        with os.fdopen(fd, "rb") as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                continue
            data = f.read(1 << 20)
        for line in data.decode("utf-8", "replace").splitlines():
            try:
                text = _user_text(json.loads(line))
            except (ValueError, RecursionError):
                continue
            title = clean_title(text) if text else None
            if title:
                return title
    return None


def first_commit_subject(name, meta):
    r = git(gitdir(name), "log", "--reverse", "--format=%s",
            f"refs/heads/{meta['base_branch']}..refs/heads/{meta['branch']}", check=False)
    return clean_title(r.stdout) if r.returncode == 0 else None


def title_is_auto(meta):
    if "title_auto" in meta:
        return meta["title_auto"]
    return meta.get("title") == "interactive session" or str(meta.get("title", "")).startswith("by hand (")


def maybe_auto_title(name, session):
    """Replace a placeholder title. Returns True if it changed."""
    meta = require_session(name, session)
    if not title_is_auto(meta):
        return False
    title = first_pi_message(name, session) or first_commit_subject(name, meta)
    if not title:
        return False
    set_title(name, session, title, quiet=True)
    return True


def set_title(name, session, title, quiet=False):
    meta = require_session(name, session)
    meta.update({"title": title, "title_auto": False})
    write_json(f"{sess_dir(name, session)}/meta.json", meta)
    audit("session_title", project=name, session=session, title=title)
    cfg = load_config(name)
    repo = gh_repo(cfg)
    if repo and meta.get("pr"):
        st, data = gh_api(gh_token(cfg), "PATCH", f"/repos/{repo}/pulls/{meta['pr']['number']}",
                          {"title": f"{meta['branch']}: {title}"[:120]})
        if st != 200 and not quiet:
            print(f"skyard: warning: could not rename pull request #{meta['pr']['number']}: HTTP {st}",
                  file=sys.stderr)


def cmd_title(a):
    require_root()
    require_project(a.name)
    require_session(a.name, a.session)
    title = clean_title(" ".join(a.title))
    if not title:
        die("give a title")
    set_title(a.name, a.session, title)
    print(f"Session {a.session}: {title}")
