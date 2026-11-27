# skyard: ui - The terminal UI (skyard ui).
# Part of the skyard CLI: bin/skyard loads lib/skyard/*.py in order into one namespace,
# so every part sees everything defined in the parts before it (and, at run time, after it).

# --- Terminal UI ---------------------------------------------------------------
# skyard ui (or just `skyard` at a terminal), in the style of lazygit, lazydocker and btop:
# numbered panels on the left (projects, sessions, the selected session's runs, deployments), the
# selected thing on the right (with tabs), and a command log below it. Every action runs the
# matching skyard command, so the UI adds no behaviour of its own: interactive ones (pi, edit,
# shell) take over the terminal; the others run in the background, one at a time, with their
# output in the command log.

UI_PANES = ("projects", "sessions", "runs", "deployments")
UI_TABS = {"projects": ("Overview", "Graph"), "sessions": ("Overview", "Diff", "Conversation", "Commits"),
           "runs": ("Log",), "deployments": ("Logs", "Last deploy", "Info")}
UI_GLOBAL = [("↑ / ↓", "move up / down (scroll in the main view)"),
             ("← / →", "previous / next panel (also leaves the main view)"),
             ("tab / shift-tab", "next / previous panel"),
             ("PgUp / PgDn", "a page up / down"),
             ("Home / End", "first / last item"),
             ("1-4", "jump to a panel"),
             ("enter", "into the main view"),
             ("esc", "back: leave the main view, clear the filter, end maximise"),
             ("[ / ]", "previous / next tab of the main view"),
             ("+", "maximise the main view"),
             ("/", "filter the panel"),
             ("a", "show all items (also merged and older ones) / only unfinished ones"),
             ("ctrl+r", "refresh"),
             ("?", "this list of keybindings"),
             ("q", "quit")]
SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"


UI_OPEN_DIR = f"{STATE}/ui-open"
MAX_TASK = 100_000
WS_NAME_RE = re.compile(r"^[a-z0-9-]{1,64}$")
URL_RE = re.compile(r"^https?://[A-Za-z0-9.:\[\]-]+(/[^\s]*)?$")


def request_open(ws, url):
    """Ask the workstation wrapper (which polls _devports) to open a URL in its browser."""
    if not (WS_NAME_RE.match(ws or "") and URL_RE.match(url)):
        return False
    os.makedirs(UI_OPEN_DIR, mode=0o700, exist_ok=True)
    with open(f"{UI_OPEN_DIR}/{ws}", "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.write(url + "\n")
    return True


def take_open_requests(ws):
    if not WS_NAME_RE.match(ws):
        return []
    path = f"{UI_OPEN_DIR}/{ws}"
    try:
        f = open(path, "r+")
    except OSError:
        return []
    with f:
        fcntl.flock(f, fcntl.LOCK_EX)
        if time.time() - os.fstat(f.fileno()).st_mtime > 60:   # nobody picked it up: stale
            lines = []
        else:
            lines = [l.strip() for l in f.read().splitlines()]
        f.seek(0)
        f.truncate()
    return [l for l in lines if URL_RE.match(l)]


def scroll_position(top, page, total):
    """Like a pager's: which lines are shown, of how many, and how far down (the last shown
    line as a share of all): "41-80/230 35%". "All" if everything fits."""
    if total <= page:
        return f"{total} line{'s' if total != 1 else ''} · All"
    bottom = min(total, top + page)
    pct = 100 if bottom >= total else bottom * 100 // total
    return f"{top + 1}-{bottom}/{total} {'Top' if top == 0 else 'Bot' if bottom >= total else f'{pct}%'}"


def drain_terminal_input(wait=0.15):
    """Neovim and pi ask the terminal things (its name, colours, keyboard modes). Answers that
    arrive after they quit would reach the UI as key presses: the "i" in a terminal's name
    started interactive pi. Wait a moment, then throw away whatever is waiting."""
    import termios
    try:
        time.sleep(wait)
        termios.tcflush(sys.stdin.fileno(), termios.TCIFLUSH)
    except (OSError, termios.error, ValueError):
        pass


def self_cmd(*args):
    return [sys.executable, "-I", os.path.realpath(__file__), *args]


def ui_act(key, desc, argv=None, how="bg", confirm=None, bar=None, items=None, value=None):
    """One action of the UI. how: tty (takes over the terminal), bg (runs in the command log),
    rename/title (asks for a name first), menu (items), open/copy (value is the URL or text).
    bar: its label in the hotkey bar (None: not shown there)."""
    return {"key": key, "desc": desc, "argv": argv, "how": how, "confirm": confirm, "bar": bar,
            "items": items or [], "value": value}


def ui_tools(p, ws, s=None, bar=True):
    """The same keys for a session (s) or a new one: i/I interactive pi (+ dev server), p a
    prompt (headless pi, written in Neovim), e/E edit, s/S shell. Uppercase: + the dev server."""
    where = ["-s", s] if s else []
    new = [] if s else ["--new"]
    what = "" if s else " in a new session"
    dev = ["--dev-server"]
    b = (lambda x: x) if bar else (lambda x: None)
    return [ui_act("i", "interactive pi" + what, ["run", p, *where, *ws], "tty", bar=b("i/I pi")),
            ui_act("I", "interactive pi + dev server" + what, ["run", p, *where, *dev, *ws], "tty"),
            ui_act("p", "prompt: headless pi" + what + " (write it in Neovim, :wq sends it)",
                   ["run", p, *where, "-p", *ws], "prompt", bar=b("p prompt")),
            ui_act("e", "edit (Neovim)" + what, ["edit", p, *where, *new, *ws], "tty", bar=b("e/E edit")),
            ui_act("E", "edit + dev server" + what, ["edit", p, *where, *new, *dev, *ws], "tty"),
            ui_act("s", "shell" + what, ["shell", p, *where, *new, *ws], "tty", bar=b("s/S shell")),
            ui_act("S", "shell + dev server" + what, ["shell", p, *where, *new, *dev, *ws], "tty")]


def ui_new_menu(p, ws):
    items = [dict(a, desc=a["desc"].replace(" in a new session", ""), bar=None) for a in ui_tools(p, ws)]
    return ui_act("n", "new session", how="menu", bar="n new…", items=items)


def ui_actions(ui, pane, r):
    """The actions of a panel for its selected row."""
    p, ws = ui.project, ui.ws_args()
    if not p:
        return []
    if pane == "sessions" and r is not None and r.get("history"):
        return []   # a session that's gone: nothing to act on
    if pane == "projects":
        out = [*ui_tools(p, ws), ui_new_menu(p, ws),
               ui_act("D", "deploy", how="menu", bar="D deploy…", items=[
                   ui_act("s", "deploy staging (main)", ["deploy", p, "staging"]),
                   ui_act("p", "deploy prod (asks for an approval code)", ["deploy", p, "prod"],
                          confirm=f"Deploy {p} to prod? This queues an approval request.")])]
        repo = gh_repo(load_config(p))
        if repo:
            out.append(ui_act("o", "open the repo on GitHub", how="open", value=f"https://github.com/{repo}",
                              bar="o open"))
        out += [ui_act("r", "rename the project", ["rename", p], "rename", bar="r rename"),
                ui_act("y", "copy the project name", how="copy", value=p)]
        return out
    if pane == "sessions":
        if r is None:
            return [*ui_tools(p, ws), ui_new_menu(p, ws)]
        s = r["session"]
        preview = next((d for d in ui.rows["deployments"] if d["deployment"] == f"preview-{s}"), None)
        out = [*ui_tools(p, ws, s), ui_new_menu(p, ws),
               ui_act("m", "merge", how="menu", bar="m merge…", items=[
                   ui_act("m", f"merge into {r['base_branch']}", ["merge", p, s],
                          confirm=f"Merge {r['branch']} into {r['base_branch']}?"),
                   ui_act("r", "rebase onto main (the agent resolves conflicts)",
                          ["rebase", p, s])])]
        if r["container_running"]:
            out.append(ui_act("c", "container", how="menu", bar="c container…", items=[
                ui_act("s", "stop sharing the dev server" if r.get("shared") else "share the dev server on the VPN",
                       ["share", p, "off" if r.get("shared") else "on", "-s", s]),
                ui_act("c", "close the session container", ["close", p, "-s", s],
                       confirm=f"Stop the session container of {s}?")]))
        out.append(ui_act("D", "preview", how="menu", bar="D preview…", items=[
            ui_act("d", "update the preview" if preview else "deploy a preview", ["deploy", p, s]),
            *([ui_act("x", "remove the preview", ["undeploy", p, f"preview-{s}"],
                      confirm=f"Remove the preview of {s}?")] if preview else [])]))
        links = [("d", "dev server", r.get("dev_url")),
                 ("p", "preview", preview["url"] if preview and preview["url"] != "-" else None),
                 ("g", "pull request", (r.get("pr") or {}).get("url"))]
        links = [ui_act(k, f"open the {d}: {u}", how="open", value=u) for k, d, u in links if u]
        if len(links) == 1:
            out.append(dict(links[0], key="o", bar="o open"))
        elif links:
            out.append(ui_act("o", "open", how="menu", bar="o open…", items=links))
        out += [ui_act("r", "rename (title)", ["title", p, s], "title", bar="r rename"),
                ui_act("d", "drop: delete workspace and branch", ["drop", p, s],
                       confirm=f"Drop session {s} ({r['title'][:40]})? Its workspace and branch are deleted.",
                       bar="d drop"),
                ui_act("y", "copy the session ID", how="copy", value=s)]
        return out
    if pane == "runs" and r is not None:
        out = []
        if r["status"] == "running" and r.get("kind") != "deploy":
            out.append(ui_act("s", "stop this run", ["stop", r["run"]], confirm=f"Stop run {r['run']}?", bar="s stop"))
        return out + [ui_act("y", "copy the run ID", how="copy", value=r["run"])]
    if pane == "deployments" and r is not None:
        d = r["deployment"]
        again = d if d in ("staging", "prod") else d[8:]
        items = [ui_act("d", "deploy the latest commit again", ["deploy", p, again],
                        confirm=f"Deploy {p} {d} again?" if d == "prod" else None),
                 ui_act("r", "redeploy: same release, new containers and variables", ["redeploy", p, d, "--yes"],
                        confirm=f"Redeploy {p} {d}?"),
                 ui_act("b", "roll back to the previous release", ["rollback", p, d],
                        confirm=f"Roll {p} {d} back to the previous release?")]
        if d.startswith("preview-"):
            items.append(ui_act("x", "remove the preview", ["undeploy", p, d], confirm=f"Remove {p} {d}?"))
        out = [ui_act("D", "deploy", how="menu", bar="D deploy…", items=items)]
        if r["url"] != "-":
            out += [ui_act("o", f"open {r['url']}", how="open", value=r["url"], bar="o open"),
                    ui_act("y", "copy the URL", how="copy", value=r["url"])]
        return out
    return []


GRAPH_LINE_RE = re.compile(r"^([*|/\\_ .\-]*?)(?=[0-9a-f]{7,40} |$)")
GRAPH_REST_RE = re.compile(r"^(?P<hash>[0-9a-f]{7,40} )(?P<refs>\([^)]*\) )?(?P<subject>.*?)(?P<age> · [^·]*)?$")


def branch_graph(name, limit=200):
    """The project's branches as git draws them: main and the session branches, newest first,
    each commit with its branch names (sessions with their title), subject and age."""
    gd = gitdir(name)
    cfg = load_config(name)
    base = f"refs/heads/{cfg['branch']}"
    if git(gd, "rev-parse", "--verify", "-q", base, check=False).returncode != 0:
        return ["(no base branch yet)"]
    refs = git(gd, "for-each-ref", "--format=%(refname)", "refs/heads/skyard", "refs/heads/agent",
               check=False).stdout.split()
    r = git(gd, "log", "--graph", "--date-order", "--decorate=short", "--decorate-refs=refs/heads/",
            "--color=never", f"-n{limit}", "--format=%h%d %s · %ar", base, *refs, check=False)
    if r.returncode != 0:
        return ["(git log failed)"] + clean_text(r.stderr).splitlines()[:5]
    titles = {}
    for ref in refs:
        s = ref.rsplit("/", 1)[-1]
        meta = read_json(f"{sess_dir(name, s)}/meta.json") if ID_RE.match(s) else None
        if meta and meta.get("title"):
            titles[ref[len("refs/heads/"):]] = clean_text(meta["title"])[:40].replace(")", "]").replace("(", "[")
    out = []
    for line in clean_text(r.stdout).splitlines():
        m = re.search(r" \(([^)]*)\) ", line)
        if m:
            names = [f"{n} “{titles[n]}”" if n in titles else n for n in m.group(1).split(", ")]
            line = line[:m.start()] + " (" + ", ".join(names) + ") " + line[m.end():]
        out.append(line)
    if len(out) >= limit:
        out.append(f"(the last {limit} commits)")
    return out or ["(no commits)"]


class SkyardUI:
    def __init__(self, workstation=None):
        import threading
        self.ws = workstation
        self.focus = 0
        self.in_main = False
        self.maximised = False
        self.cur = {p: 0 for p in UI_PANES}
        self.rows = {p: [] for p in UI_PANES}
        self.filter = {p: "" for p in UI_PANES}
        self.tab = {p: 0 for p in UI_PANES}
        self.hidden = {"sessions": 0, "runs": 0}
        self.show_all = False
        self.project = None
        self.loaded = 0.0
        self.scr = None
        self.rects = {}          # panel -> (y, x, h, w), for the mouse
        self.scroll = {}         # main view key -> first line (None: follow the end)
        self.views = {}          # main view key -> (time loaded, lines)
        self.loading = {}        # main view key -> since when it is being loaded
        self.view_wanted = None
        self.cmdlog: list[dict[str, Any]] = []       # {"cmd", "lines", "state": queued|running|ok|failed}
        self.jobs = []
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.dirty = False
        self.tick = 0
        threading.Thread(target=self.job_worker, daemon=True).start()
        self.viewer = threading.Thread(target=self.view_worker, daemon=True)
        self.viewer.start()

    # -- data ------------------------------------------------------------------------
    def refresh(self):
        projs = sorted(p for p in (os.listdir(PROJECTS_ETC) if os.path.isdir(PROJECTS_ETC) else [])
                       if os.path.isdir(f"{PROJECTS_ETC}/{p}"))
        self.rows["projects"] = projs
        self.clamp("projects")
        self.project = self.data("projects")[self.cur["projects"]] if self.data("projects") else None
        if self.project:
            self.rows["sessions"], self.hidden["sessions"] = session_rows(self.project, self.show_all, history=True)
            self.clamp("sessions")
            self.rows["deployments"] = deployment_rows(self.project)[0]
            self.load_runs()
        else:
            self.rows.update(sessions=[], runs=[], deployments=[])
        for p in UI_PANES:
            self.clamp(p)
        self.loaded = time.monotonic()
        self.dirty = False

    def load_runs(self):
        s = self.selected("sessions")
        if s:
            runs = session_runs(self.project, s["session"])
            self.rows["runs"], self.hidden["runs"] = list(reversed(runs)), 0
            for i, r in enumerate(self.rows["runs"]):
                r["n"] = len(runs) - i
        else:
            self.rows["runs"], self.hidden["runs"] = run_rows(self.project, self.show_all)
        self.clamp("runs")

    def data(self, pane):
        f = self.filter[pane].lower()
        rows = self.rows[pane]
        return [r for r in rows if f in self.row_text(pane, r).lower()] if f else rows

    def clamp(self, pane):
        n = len(self.data(pane))
        self.cur[pane] = max(0, min(self.cur[pane], n - 1)) if n else 0

    def pane(self):
        return UI_PANES[self.focus]

    def selected(self, pane=None):
        pane = pane or self.pane()
        rows = self.data(pane)
        return rows[self.cur[pane]] if rows else None

    def moved(self, pane):
        """The selection changed: what depends on it follows."""
        if pane == "projects":
            for p in ("sessions", "runs", "deployments"):
                self.cur[p] = 0
            self.refresh()
        elif pane == "sessions" and self.project:
            self.cur["runs"] = 0
            self.load_runs()

    def row_text(self, pane, r):
        if pane == "projects":
            return r
        if pane == "sessions":
            state = {"open": "●", "detached": "◐"}.get(r["state"], " ")
            return f"{state} {r['session']} {r.get('merge', ''):<22} {r['title']}"
        if pane == "runs":
            task = run_label(r)
            label = f"#{r['n']}" if r.get("n") else r["run"]
            kind = {"headless": "agent", "interactive": "pi"}.get(run_kind(r), run_kind(r))
            cost = fmt_cost(r.get("usage"))
            return f"{label:>4} {r['status']:8} {kind:8} {local_time(r['started'])[5:]} {cost if cost != '-' else '':>7}  {task}"
        url = r["url"].split("://", 1)[-1] if r["url"] != "-" else ""
        return f"{r['deployment']:17} {r['state']:9} {url}"

    def state_attr(self, pane, r):
        import curses
        state = r.get("state") if pane in ("sessions", "deployments") else r.get("status")
        if pane == "sessions":   # what the branch needs: merge it, look at its review, nothing
            if r.get("is_merged") or not r.get("ahead"):
                return curses.A_DIM
            if r.get("tests") in ("failed", "running"):
                return curses.color_pair(3 if r["tests"] == "failed" else 4) | curses.A_BOLD
            return {"pass": curses.color_pair(2) | curses.A_BOLD, "block": curses.color_pair(3) | curses.A_BOLD,
                    "failed": curses.color_pair(3) | curses.A_BOLD,
                    "running": curses.color_pair(4) | curses.A_BOLD}.get(r.get("review"), curses.A_BOLD)
        if state in ("open", "running", "done"):
            return curses.color_pair(2)
        if state in ("failed", "stale", "timeout", "blocked", "stopped", "degraded"):
            return curses.color_pair(3)
        if state in ("detached", "deploying"):
            return curses.color_pair(4)
        return 0

    # -- main view ------------------------------------------------------------------
    def view_key(self):
        pane, r = self.pane(), self.selected()
        tab = UI_TABS[pane][self.tab[pane] % len(UI_TABS[pane])]
        if r is None:
            return (pane, None, tab)
        rid = {"projects": lambda: r, "sessions": lambda: r["session"], "runs": lambda: r["run"],
               "deployments": lambda: r["deployment"]}[pane]()
        return (pane, rid, tab)

    def view_cmd(self, key):
        """The skyard command whose output is this view, and how often to reload it (seconds)."""
        pane, rid, tab = key
        p, r = self.project, self.selected()
        if rid is None or r is None or (isinstance(r, dict) and r.get("history")):
            return None, 0
        if pane == "projects" and tab == "Graph":
            return (lambda: branch_graph(p)), 10
        if pane == "sessions" and tab == "Diff":
            return ["diff", p, rid], 5
        if pane == "sessions" and tab == "Commits":
            return ["log", p, "-s", rid, "-n", "100"], 10
        if pane == "sessions" and tab == "Conversation":
            last = read_json(run_path(r["last_run"])) if r.get("last_run") else None
            rec = last or {"project": p, "session": rid, "run": "-", "started": None}
            return (lambda: run_conversation_lines(rec, all_runs=True) or ["(no conversation yet)"]), (
                3 if r["container_running"] else 0)
        if pane == "runs":
            if r.get("kind") in ("deploy", "review"):
                return ["logs", rid, "-n", "2000"], (2 if r["status"] == "running" else 0)
            rec = dict(r)
            return (lambda: (run_conversation_lines(rec) or self.cli_lines(["logs", rid, "--raw", "-n", "2000"]))[-3000:]), (
                2 if r["status"] in ("running", "detached") else 0)
        if pane == "deployments" and tab == "Logs":
            return ["logs", p, rid, "-n", "500"], 3
        if pane == "deployments" and tab == "Last deploy":
            return ["logs", p, rid, "--deploy", "-n", "1000"], 3
        return None, 0

    def main_lines(self):
        key = self.view_key()
        pane, rid, tab = key
        r = self.selected()
        if r is None:
            if not self.project:
                return ["No projects yet: skyard init <name> --from <repo>"]
            return ["(nothing selected)"] + (["", "n starts a new session."] if pane == "sessions" else [])
        argv, every = self.view_cmd(key)
        if argv is None:
            return self.details(pane, r)
        with self.lock:
            got = self.views.get(key)
            if got is None or (every and time.monotonic() - got[0] > every):
                self.view_wanted = (key, argv)
                self.loading.setdefault(key, time.monotonic())
                self.wake.set()
            since = self.loading.get(key)
        if got:
            return got[1]
        secs = int(time.monotonic() - since) if since else 0
        return [f"loading… ({secs}s)" if secs >= 2 else "loading…"]

    def view_worker(self):
        while True:
            self.wake.wait(1)
            self.wake.clear()
            with self.lock:
                want, self.view_wanted = self.view_wanted, None
            if not want:
                continue
            key, argv = want
            try:
                lines = argv() if callable(argv) else self.cli_lines(argv)
            except Exception as e:   # never let the worker die: every later view would stay "loading…"
                lines = [f"(could not load this view: {type(e).__name__}: {e})"]
            with self.lock:
                self.views[key] = (time.monotonic(), lines or ["(empty)"])
                self.loading.pop(key, None)

    def cli_lines(self, argv):
        try:
            r = subprocess.run(self_cmd(*argv), capture_output=True, text=True, errors="replace",
                               stdin=subprocess.DEVNULL, timeout=60)
        except subprocess.TimeoutExpired:
            return ["(timed out)"]
        return [clean_text(l) for l in (r.stdout + r.stderr).rstrip("\n").splitlines()] or ["(empty)"]

    def details(self, pane, r):
        if pane == "projects":
            cfg = load_config(r)
            out = [f"project   {r}", f"branch    {cfg['branch']}", f"github    {gh_repo(cfg) or '-'}",
                   f"dev       {cfg['dev_command'] or '(no dev_command)'}",
                   f"sessions  {len([s for s in self.rows['sessions'] if not s.get('history')])} unfinished"
                   + (f", {self.hidden['sessions']} merged hidden" if self.hidden["sessions"] else "")]
            month, n, reviews = cost_sum(r, days=30)
            out.append(f"costs     {money(month)} in the last 30 days ({n} runs, reviews {money(reviews)})"
                       if n else "costs     none recorded in the last 30 days")
            out.append("")
            out += [f"{d['deployment']:20} {d['state']:10} {d['url']}" for d in self.rows["deployments"]] or ["(no deployments)"]
            return out
        if pane == "sessions" and r.get("history"):
            return ([f"session   {r['session']}   {r.get('title') or ''}",
                    f"outcome   {r['merge']}" + (f" ({r['commits']} commits)" if r.get("commits") else ""),
                    f"started   {local_time(r['created']) if r.get('created') else '-'}   "
                    f"gone {local_time(r['ended']) if r.get('ended') else '-'}",
                    f"cost      {money(r.get('cost') or 0)} ({r.get('runs') or 0} runs)"]
                    + ([f"pr        {r['pr']}"] if r.get("pr") else [])
                    + ["", "Its workspace, branch and conversation are deleted; this line is what remains."])
        if pane == "sessions":
            out = [f"session   {r['session']}   {r['title']}",
                   f"branch    {r['branch']}  ({'-' if r['ahead'] is None else r['ahead']} ahead of {r['base_branch']})"
                   + ("  merged" if r.get("is_merged") else ""),
                   f"started   {local_time(r['created'])}   last used {local_time(r['last_used'])}",
                   f"container {r['state']}" + (f"   dev {r['dev_url']}" if r.get("dev_url") else "")
                   + (f"   shared {r['shared_url']}" if r.get("shared_url") else "")]
            if r.get("pr"):
                out.append(f"pr        {r['pr']['url']}")
            total, n, _ = cost_sum(self.project, r["session"])
            if n:
                out.append(f"cost      {money(total)} ({n} finished runs)")
            if load_config(self.project)["review"] and not r.get("is_merged"):
                base, tip = merge_range(self.project, r["session"])
                rv = review_for(self.project, base, tip) if tip and base != tip else None
                out.append("review    " + ({"pass": "passed", "block": "found important problems", "running": "running",
                                            "failed": "failed (merge starts a new one)"}[rv["status"]] + f" (run {rv['run']})"
                                           if rv else "not reviewed yet (starts after the next commits, or on merge)"))
            gd = gitdir(self.project)
            ref = branch_ref(gd, r["session"])
            if ref:
                log = git(gd, "log", "--format=%h %s", "-n", "15", f"refs/heads/{r['base_branch']}..{ref}",
                          check=False).stdout.splitlines()
                if log:
                    out += ["", "commits"] + [f"  {l}" for l in log]
            last = read_json(run_path(r["last_run"])) if r.get("last_run") else None
            if last:
                out += ["", f"last run  {last['run']} {last['status']}"]
                out += [f"  {l}" for l in (last.get("message") or "").splitlines()[:12]]
            return out
        if pane == "deployments":
            return [f"deployment {r['deployment']}", f"state      {r['state']}", f"url        {r['url']}",
                    f"commit     {r['commit']}", f"updated    {r['updated']}", f"services   {r['services']}",
                    f"runtime    {r['runtime']}", f"last job   {r['last_job'] or '-'}"]
        return []

    # -- actions ------------------------------------------------------------------------
    def ws_args(self):
        return ["--workstation", self.ws] if self.ws else []

    def actions(self):
        return ui_actions(self, self.pane(), self.selected())

    def run_action(self, act):
        if act["how"] == "menu":
            pick = self.menu(act["desc"], act["items"])
            if pick is not None:
                self.run_action(pick)
            return
        if act["confirm"] and not self.confirm(act["confirm"]):
            return
        how, argv = act["how"], act["argv"]
        if how == "tty":
            self.interactive(*argv)
        elif how == "title":
            title = self.ask("New title", self.selected()["title"] if self.selected() else "")
            if title.strip():
                self.run_bg(*argv, title.strip())
        elif how == "rename":
            new = self.ask(f"Rename project {argv[1]} to", argv[1]).strip()
            if new and new != argv[1] and self.confirm(f"Rename project {argv[1]} to {new}? Its repo, "
                                                       "sessions and deployments are renamed too."):
                self.run_bg(*argv, new)
        elif how == "prompt":
            before = {r["run"] for r in project_runs(self.project)}
            self.interactive(*argv)
            new = [r for r in project_runs(self.project) if r["run"] not in before and r.get("kind") != "deploy"]
            if new:
                self.note("skyard " + " ".join(self.shown(argv)), f"prompt sent: run {new[0]['run']}")
            else:
                self.note("skyard " + " ".join(self.shown(argv)), "nothing started", "failed")
        elif how == "open":
            if self.ws and request_open(self.ws, act["value"]):
                self.note(f"open {act['value']}", "opens in your browser")
            else:
                self.copy(act["value"], f"open {act['value']}")
        elif how == "copy":
            self.copy(act["value"], f"copy {act['value']}")
        else:
            self.run_bg(*argv)

    def note(self, cmd, line, state="ok"):
        """A line in the command log for something the UI did itself."""
        with self.lock:
            self.cmdlog.append({"cmd": cmd, "lines": [line] if line else [], "state": state, "argv": []})
            del self.cmdlog[:-50]

    def copy(self, text, cmd):
        """To the clipboard of the terminal you sit at (OSC 52; in tmux: set -g set-clipboard on)."""
        seq = "\x1b]52;c;" + base64.b64encode(text.encode()).decode() + "\a"
        try:
            with open("/dev/tty", "w") as tty:
                tty.write(seq)
        except OSError:
            pass
        self.note(cmd, "copied to your clipboard (if your terminal allows it)")

    def interactive(self, *args):
        """Hand the terminal to a skyard command (pi, edit, shell), then come back."""
        import curses
        curses.def_prog_mode()
        curses.endwin()
        rc = subprocess.run(self_cmd(*args)).returncode
        if rc not in (0, None):
            try:
                input(f"\nskyard {args[0]} ended with exit code {rc}. Enter returns to the UI. ")
            except EOFError:
                pass
        drain_terminal_input()
        curses.reset_prog_mode()
        curses.flushinp()
        if self.scr:
            self.scr.clear()
        self.refresh()

    def run_bg(self, *args):
        """Queue a skyard command; it runs in the background with its output in the command log."""
        shown = [a if len(a) <= 60 else a[:57].replace("\n", " ") + "…" for a in self.shown(args)]
        entry = {"cmd": "skyard " + " ".join(shlex.quote(a) for a in shown),
                 "lines": [], "state": "queued", "argv": list(args)}
        with self.lock:
            self.cmdlog.append(entry)
            del self.cmdlog[:-50]
            self.jobs.append(entry)

    def job_worker(self):
        while True:
            with self.lock:
                entry = next((e for e in self.jobs if e["state"] == "queued"), None)
                if entry:
                    entry["state"] = "running"
            if not entry:
                time.sleep(0.2)
                continue
            try:
                proc = subprocess.Popen(self_cmd(*entry["argv"]), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                        stdin=subprocess.DEVNULL, text=True, bufsize=1)
                for line in proc.stdout:
                    with self.lock:
                        entry["lines"].append(line.rstrip("\n"))
                        del entry["lines"][:-200]
                rc = proc.wait()
            except OSError as e:
                entry["lines"].append(str(e))
                rc = 1
            with self.lock:
                entry["state"] = "ok" if rc == 0 else "failed"
                self.jobs.remove(entry)
                self.views.clear()
                self.dirty = True

    def busy(self):
        with self.lock:
            return bool(self.jobs)

    def shown(self, argv):
        """The command without --workstation <name> (the wrapper adds it anyway)."""
        out, skip = [], False
        for x in argv or []:
            if skip:
                skip = False
            elif x == "--workstation":
                skip = True
            else:
                out.append(x)
        return out

    def command_text(self, act):
        if act["how"] in ("open", "copy"):
            return act["value"]
        if act["how"] == "menu":
            return "…"
        extra = {"title": " <title>", "rename": " <new name>"}.get(act["how"], "")
        return "skyard " + " ".join(self.shown(act["argv"])) + extra

    def menu_lines(self):
        """The ? menu: one line per key with what it does and the exact command."""
        out = []
        for act in self.actions():
            if act["how"] == "menu":
                out += [(f"{act['key']} {it['key']}", it["desc"], self.command_text(it)) for it in act["items"]]
            else:
                out.append((act["key"], act["desc"], self.command_text(act)))
        return out

    def flat_actions(self):
        """Actions in the order of menu_lines, menus opened up."""
        out = []
        for act in self.actions():
            out += act["items"] if act["how"] == "menu" else [act]
        return out

    def handle(self, key):
        """One key press. Returns False to quit."""
        pane = self.pane()
        if key in ("q", "Q"):
            return False
        if key == "\x1b":
            if self.maximised:
                self.maximised = False
            elif self.in_main:
                self.in_main = False
            elif self.filter[pane]:
                self.filter[pane] = ""
                self.clamp(pane)
            return True
        if key in ("1", "2", "3", "4"):
            self.focus, self.in_main = int(key) - 1, False
        elif key in ("\t", "KEY_RIGHT"):
            self.focus, self.in_main = (self.focus + (0 if self.in_main else 1)) % len(UI_PANES), False
        elif key in ("KEY_BTAB", "KEY_LEFT"):
            self.focus, self.in_main = (self.focus - (0 if self.in_main else 1)) % len(UI_PANES), False
        elif key in ("KEY_DOWN", "KEY_UP", "KEY_HOME", "KEY_END", "KEY_NPAGE", "KEY_PPAGE"):
            self.move(key)
        elif key in ("\n", "KEY_ENTER"):
            self.in_main = True
        elif key in ("[", "]"):
            n = len(UI_TABS[pane])
            self.tab[pane] = (self.tab[pane] + (1 if key == "]" else -1)) % n
        elif key == "+":
            self.maximised = not self.maximised
        elif key == "/":
            self.filter[pane] = self.ask(f"Filter {pane}", self.filter[pane])
            self.cur[pane] = 0
            self.clamp(pane)
            self.moved(pane)
        elif key == "a":
            self.show_all = not self.show_all
            self.refresh()
        elif key == "\x12":   # ctrl+r
            with self.lock:
                self.views.clear()
            self.refresh()
        elif key == "?":
            pick = self.keybindings()
            if pick is not None:
                self.run_action(pick)
        else:
            key = "i" if key == " " and pane in ("projects", "sessions") else key
            act = next((x for x in self.actions() if x["key"] == key), None)
            if act:
                self.run_action(act)
        return True

    def move(self, key):
        pane = self.pane()
        if self.in_main or self.maximised:
            vk = self.view_key()
            lines = self.main_lines()
            page = max(1, (self.main_h or 10) - 3)
            top = self.scroll.get(vk)
            last = max(0, len(lines) - page)
            if top is None:
                top = last if self.follows(vk) else 0
            top += {"KEY_DOWN": 1, "KEY_UP": -1, "KEY_NPAGE": page, "KEY_PPAGE": -page,
                    "KEY_HOME": -len(lines), "KEY_END": len(lines)}[key]
            top = max(0, min(top, last))
            self.scroll[vk] = None if top >= last and self.follows(vk) else top
            return
        n = len(self.data(pane))
        step = {"KEY_DOWN": 1, "KEY_UP": -1, "KEY_NPAGE": 10, "KEY_PPAGE": -10, "KEY_HOME": -n, "KEY_END": n}[key]
        before = self.cur[pane]
        self.cur[pane] += step
        self.clamp(pane)
        if self.cur[pane] != before:
            self.moved(pane)

    def follows(self, vk):
        """Logs follow their end (like tail -f); other views start at the top."""
        return (vk[0] in ("runs", "deployments") and vk[2] in ("Log", "Logs", "Last deploy")
                or vk[0] == "sessions" and vk[2] == "Conversation")

    # -- drawing ------------------------------------------------------------------------
    main_h = 0

    def put(self, y, x, text, attr=0, width=None):
        import curses
        h, w = self.scr.getmaxyx()
        if 0 <= y < h and 0 <= x < w:
            try:
                self.scr.addstr(y, x, text[:max(0, min(width if width is not None else w, w - x))], attr)
            except curses.error:
                pass

    def box(self, y, x, h, w, title, focused, right=""):
        import curses
        attr = (curses.color_pair(2) | curses.A_BOLD) if focused else curses.A_DIM
        self.put(y, x, "╭" + "─" * (w - 2) + "╮", attr)
        for i in range(1, h - 1):
            self.put(y + i, x, "│", attr)
            self.put(y + i, x + w - 1, "│", attr)
        self.put(y + h - 1, x, "╰" + "─" * (w - 2) + "╯", attr)
        self.put(y, x + 2, f" {title} "[:max(0, w - 5)], (curses.color_pair(2) | curses.A_BOLD) if focused else curses.A_BOLD)
        if right and len(title) + len(right) + 9 < w:
            self.put(y, x + w - len(right) - 4, f" {right} ", curses.A_DIM)

    def side_panel(self, i, pane, y, x, h, w):
        import curses
        self.rects[pane] = (y, x, h, w)
        focused = self.focus == i and not self.in_main
        rows = self.data(pane)
        title = f"[{i + 1}] " + {"projects": "Projects", "sessions": "Sessions",
                                 "runs": "Runs" + (f" of {self.selected('sessions')['session']}" if self.selected("sessions") else ""),
                                 "deployments": "Deployments"}[pane]
        if pane == "runs" and any(r["status"] == "running" for r in rows):
            title += " " + SPINNER[self.tick % len(SPINNER)]
        right = f"/{self.filter[pane]}" if self.filter[pane] else (
            f"{self.cur[pane] + 1}/{len(rows)}" if rows else "")
        if self.hidden.get(pane) and not self.show_all:
            right = f"+{self.hidden[pane]} hidden " + right
        self.box(y, x, h, w, title, focused, right)
        inner = h - 2
        if inner <= 0:
            return
        start = max(0, self.cur[pane] - inner + 1)
        for j, r in enumerate(rows[start:start + inner]):
            idx = start + j
            attr = self.state_attr(pane, r) if pane != "projects" else 0
            if idx == self.cur[pane]:
                attr = (curses.color_pair(5) | curses.A_BOLD) if focused else (attr | curses.A_BOLD | curses.A_UNDERLINE)
            pad = " " if pane in ("projects", "deployments") else ""
            self.put(y + 1 + j, x + 1, (pad + self.row_text(pane, r)).ljust(w - 2), attr, w - 2)
        if not rows:
            self.put(y + 1, x + 2, "(none)" if not self.filter[pane] else "(no match)", curses.A_DIM, w - 4)

    def main_view(self, y, x, h, w):
        import curses
        pane = self.pane()
        tabs = UI_TABS[pane]
        cur = tabs[self.tab[pane] % len(tabs)]
        title = " ".join(f"[{t}]" if t == cur else t for t in tabs) if len(tabs) > 1 else cur
        lines = self.main_lines()
        self.main_h = h - 2
        page = max(1, h - 2)
        vk = self.view_key()
        top = self.scroll.get(vk)
        if top is None:
            top = max(0, len(lines) - page) if self.follows(vk) else 0
        top = max(0, min(top, max(0, len(lines) - page)))
        full = {"projects": "Project", "sessions": "Session", "runs": "Run", "deployments": "Deployment"}[pane] + " — " + title
        pos = scroll_position(top, page, len(lines))
        right = f"[ ] tabs · {pos}" if len(tabs) > 1 and len(full) + len(pos) + 20 < w else pos
        self.box(y, x, h, w, full, self.in_main or self.maximised, right)
        if vk[2] == "Graph":
            for j, line in enumerate(lines[top:top + page]):
                self.graph_line(y + 1 + j, x + 2, line, w - 4)
            return
        diff = vk[2] == "Diff"
        chat = vk[2] in ("Conversation", "Log") and vk[0] in ("sessions", "runs")
        for j, line in enumerate(lines[top:top + page]):
            attr = 0
            if diff:
                attr = (curses.color_pair(2) if line.startswith("+") else curses.color_pair(3) if line.startswith("-")
                        else curses.color_pair(1) if line.startswith("@@") else curses.A_BOLD if line.startswith("diff ") else 0)
            elif chat:
                attr = (curses.color_pair(1) | curses.A_BOLD if line.startswith("▌you") else
                        curses.A_DIM if line.startswith(("  ▸", "          ↳", "          │", "  think")) else
                        curses.color_pair(3) if "↳ error" in line or line.startswith("===== errors") else 0)
            self.put(y + 1 + j, x + 2, line, attr, w - 4)

    def graph_line(self, y, x, line, width):
        """One line of the branch graph: its lines coloured by column, the hash dim, branch
        names bold (main in green, sessions in cyan)."""
        import curses
        m = GRAPH_LINE_RE.match(line)
        graph, rest = (m.group(1), line[m.end(1):]) if m else ("", line)
        palette = (curses.color_pair(1), curses.color_pair(2), curses.color_pair(4), curses.A_BOLD)
        col = 0
        for i, ch in enumerate(graph):
            if col >= width:
                return
            attr = curses.A_BOLD if ch == "*" else palette[(i // 2) % len(palette)] if ch.strip() else 0
            self.put(y, x + col, ch, attr)
            col += 1
        parts = GRAPH_REST_RE.match(rest)
        if not parts:
            self.put(y, x + col, rest, 0, max(0, width - col))
            return
        for text, attr in ((parts.group("hash"), curses.A_DIM),
                           (parts.group("refs") or "", curses.A_BOLD | (curses.color_pair(2) if "main" in (parts.group("refs") or "")
                                                                        else curses.color_pair(1))),
                           (parts.group("subject"), 0), (parts.group("age") or "", curses.A_DIM)):
            if not text or col >= width:
                continue
            self.put(y, x + col, text, attr, width - col)
            col += len(text)

    def command_log(self, y, x, h, w):
        import curses
        with self.lock:
            entries = [dict(e, lines=list(e["lines"])) for e in self.cmdlog]
        running = any(e["state"] == "running" for e in entries)
        self.box(y, x, h, w, "Command log" + (" " + SPINNER[self.tick % len(SPINNER)] if running else ""), False)
        out = []
        for e in entries:
            mark = {"queued": "…", "running": SPINNER[self.tick % len(SPINNER)], "ok": "✓", "failed": "✗"}[e["state"]]
            color = {"ok": curses.color_pair(2), "failed": curses.color_pair(3)}.get(e["state"], curses.color_pair(4))
            out.append((f"{mark} {e['cmd']}", color | curses.A_BOLD))
            out += [(f"  {l}", 0) for l in e["lines"][-8:]]
        if not out:
            out = [("Actions show their output here. ? lists what you can do.", curses.A_DIM)]
        for j, (line, attr) in enumerate(out[-(h - 2):]):
            self.put(y + 1 + j, x + 2, line, attr, w - 4)

    def draw(self):
        import curses
        self.scr.erase()
        h, w = self.scr.getmaxyx()
        if h < 14 or w < 70:
            self.put(0, 0, "The terminal is too small for skyard ui (70x14 at least).")
            self.scr.refresh()
            return
        body = h - 1
        self.rects = {}
        if self.maximised:
            self.main_view(0, 0, body, w)
        else:
            lw = max(34, min(w * 2 // 5, 70))
            rw = w - lw
            ph = max(3, min(len(self.rows["projects"]) + 2, body // 6))
            rest = body - ph
            dh = max(3, min(len(self.rows["deployments"]) + 2, rest // 4))
            rh = max(4, (rest - dh) // 3)
            sh = rest - dh - rh
            y = 0
            for i, (pane, ph_) in enumerate((("projects", ph), ("sessions", sh), ("runs", rh), ("deployments", dh))):
                self.side_panel(i, pane, y, 0, ph_, lw)
                y += ph_
            ch = max(5, body // 4)
            self.main_view(0, lw, body - ch, rw)
            self.rects["main"] = (0, lw, body - ch, rw)
            self.command_log(body - ch, lw, ch, rw)
        hint = [tuple(act["bar"].split(" ", 1)) for act in self.actions() if act["bar"]]
        hint += [("?", "all keys"), ("a", "unfinished" if self.show_all else "all"), ("/", "filter"),
                 ("1-4", "panel"), ("enter", "view"), ("q", "quit")]
        x = 1
        for k, d in hint:
            if x + len(k) + len(d) + 1 > w - 1:
                break
            self.put(h - 1, x, k, curses.color_pair(1) | curses.A_BOLD)
            self.put(h - 1, x + len(k) + 1, d, curses.A_DIM)
            x += len(k) + len(d) + 3
        self.scr.refresh()

    def popup(self, title, lines, width=None):
        """A centred box; returns (y, x, h, w) of its inside."""
        H, W = self.scr.getmaxyx()
        w = min(W - 4, max([width or 0, len(title) + 6] + [len(l) + 4 for l in lines]))
        h = min(H - 2, len(lines) + 2)
        y, x = (H - h) // 2, (W - w) // 2
        for i in range(h):
            self.put(y + i, x, " " * w)
        self.box(y, x, h, w, title, True)
        for i, l in enumerate(lines[:h - 2]):
            self.put(y + 1 + i, x + 2, l, 0, w - 4)
        return y + 1, x + 2, h - 2, w - 4

    def getkey(self):
        import curses
        self.scr.timeout(-1)
        try:
            ch = self.scr.get_wch()
        finally:
            self.scr.timeout(150)
        return ch if isinstance(ch, str) else curses.keyname(ch).decode()

    def confirm(self, question):
        self.draw()
        self.popup("Confirm", [question, "", "y/enter yes    n/esc no"])
        self.scr.refresh()
        return self.getkey() in ("y", "Y", "\n", "KEY_ENTER")

    def ask(self, prompt, value=""):
        import curses
        curses.curs_set(1)
        try:
            while True:
                self.draw()
                y, x, _, w = self.popup(prompt, [" " * 50, "", "enter ok    esc cancel"], 56)
                shown = value[-(w - 1):]
                self.put(y, x, shown, curses.A_BOLD)
                self.scr.move(y, x + len(shown))
                self.scr.refresh()
                k = self.getkey()
                if k in ("\n", "KEY_ENTER"):
                    return value
                if k == "\x1b":
                    return ""
                if k in ("KEY_BACKSPACE", "\x7f", "\b"):
                    value = value[:-1]
                elif len(k) == 1 and k.isprintable():
                    value += k
        finally:
            curses.curs_set(0)

    def menu(self, title, acts):
        """A menu popup: pick with ↑/↓ and enter, or press an item's key. Returns the action."""
        import curses
        lines = [(a["key"], a["desc"], self.command_text(a)) for a in acts]
        sel = 0
        while True:
            self.draw()
            kw = max([len(k) for k, _, _ in lines] + [3])
            dw = max([len(d) for _, d, _ in lines] + [10])
            text = [f"{k:{kw}}  {d:{dw}}  {c}" for k, d, c in lines] or ["(nothing to do here)"]
            y, x, h, w = self.popup(title, text)
            for i, (k, d, c) in enumerate(lines[:h]):
                hl = curses.color_pair(5) | curses.A_BOLD if i == sel else 0
                if hl:
                    self.put(y + i, x - 1, " " * (w + 1), hl, w + 1)
                self.put(y + i, x, k, hl or (curses.color_pair(1) | curses.A_BOLD), w)
                self.put(y + i, x + kw + 2, d, hl, w - kw - 2)
                self.put(y + i, x + kw + dw + 4, c, hl or curses.A_DIM, max(0, w - kw - dw - 4))
            self.scr.refresh()
            k = self.getkey()
            if k in ("\x1b", "q"):
                return None
            if k == "KEY_DOWN" and acts:
                sel = (sel + 1) % len(acts)
            elif k == "KEY_UP" and acts:
                sel = (sel - 1) % len(acts)
            elif k in ("\n", "KEY_ENTER") and acts:
                return acts[sel]
            else:
                hit = next((a for a in acts if a["key"] == k), None)
                if hit:
                    return hit

    def keybindings_rows(self):
        """The ? dialog as rows: ("head", text) | ("key", key, description, command, action or None)."""
        name = {"projects": "Projects", "sessions": "Sessions", "runs": "Runs", "deployments": "Deployments"}[self.pane()]
        rows: list[tuple[Any, ...]] = [("head", f"Local ({name})")]
        local = list(zip(self.menu_lines(), self.flat_actions()))
        rows += [("key", k, d, c, act) for (k, d, c), act in local] or [("key", "", "(nothing to do here)", "", None)]
        rows += [("blank",), ("head", "Global")]
        rows += [("key", k, d, "", None) for k, d in UI_GLOBAL]
        return rows

    def keybindings(self):
        """The ? dialog: local keys (with the exact command) and global ones, in aligned columns.
        ↑/↓ choose a local key, enter runs it."""
        import curses
        rows = self.keybindings_rows()
        keys = [r for r in rows if r[0] == "key"]
        kw = max(len(r[1]) for r in keys)
        dw = max(len(r[2]) for r in keys)
        pickable = [i for i, r in enumerate(rows) if r[0] == "key" and r[4] is not None]
        sel, top = 0, 0
        while True:
            self.draw()
            text = [(f"{r[1]:{kw}}  {r[2]:{dw}}  {r[3]}" if r[0] == "key" else r[1] if r[0] == "head" else "")
                    for r in rows]
            y, x, h, w = self.popup("Keybindings", text)
            cur = pickable[sel] if pickable else -1
            if cur >= 0:
                top = min(max(top, cur - h + 1), cur)
            top = max(0, min(top, len(rows) - h))
            for j, r in enumerate(rows[top:top + h]):
                i = top + j
                if r[0] == "head":
                    self.put(y + j, x, r[1], curses.color_pair(2) | curses.A_BOLD, w)
                elif r[0] == "key":
                    hl = curses.color_pair(5) | curses.A_BOLD if i == cur else 0
                    if hl:
                        self.put(y + j, x - 1, " " * (w + 1), hl, w + 1)
                    self.put(y + j, x, r[1], hl or (curses.color_pair(1) | curses.A_BOLD), w)
                    self.put(y + j, x + kw + 2, r[2], hl, max(0, w - kw - 2))
                    if r[3]:
                        self.put(y + j, x + kw + dw + 4, r[3], hl or curses.A_DIM, max(0, w - kw - dw - 4))
            self.scr.refresh()
            k = self.getkey()
            if k in ("\x1b", "q", "?"):
                return None
            if k == "KEY_DOWN" and pickable:
                sel = (sel + 1) % len(pickable)
            elif k == "KEY_UP" and pickable:
                sel = (sel - 1) % len(pickable)
            elif k in ("\n", "KEY_ENTER") and pickable:
                return rows[cur][4]

    def mouse(self):
        import curses
        try:
            _, mx, my, _, bstate = curses.getmouse()
        except curses.error:
            return
        for name, (y, x, h, w) in self.rects.items():
            if y <= my < y + h and x <= mx < x + w:
                down = getattr(curses, "BUTTON5_PRESSED", 0)
                wheel = 1 if down and bstate & down else -1 if bstate & curses.BUTTON4_PRESSED else 0
                if name == "main":
                    self.in_main = True
                    if wheel:
                        for _ in range(3):
                            self.move("KEY_DOWN" if wheel > 0 else "KEY_UP")
                    return
                self.focus, self.in_main = UI_PANES.index(name), False
                if wheel:
                    self.move("KEY_DOWN" if wheel > 0 else "KEY_UP")
                elif my > y and my < y + h - 1:
                    rows = self.data(name)
                    start = max(0, self.cur[name] - (h - 2) + 1)
                    idx = start + my - y - 1
                    if idx < len(rows) and idx != self.cur[name]:
                        self.cur[name] = idx
                        self.moved(name)
                return

    def main(self, scr):
        import curses
        self.scr = scr
        curses.curs_set(0)
        try:
            curses.use_default_colors()
            for i, fg, bg in ((1, curses.COLOR_CYAN, -1), (2, curses.COLOR_GREEN, -1), (3, curses.COLOR_RED, -1),
                              (4, curses.COLOR_YELLOW, -1), (5, curses.COLOR_WHITE, curses.COLOR_BLUE)):
                curses.init_pair(i, fg, bg)
        except curses.error:
            pass
        scr.keypad(True)
        curses.mousemask(curses.BUTTON1_CLICKED | curses.BUTTON1_PRESSED | curses.BUTTON4_PRESSED
                         | getattr(curses, "BUTTON5_PRESSED", 0))
        curses.mouseinterval(0)
        scr.timeout(150)
        self.refresh()
        while True:
            if not self.viewer.is_alive():   # should not happen; if it does, views would hang
                self.viewer = threading.Thread(target=self.view_worker, daemon=True)
                self.viewer.start()
            if self.dirty or time.monotonic() - self.loaded > 3:
                self.refresh()
            self.tick += 1
            self.draw()
            try:
                ch = scr.get_wch()
            except curses.error:
                continue   # timeout: refresh and redraw
            key = ch if isinstance(ch, str) else curses.keyname(ch).decode()
            if key == "KEY_RESIZE":
                continue
            if key == "KEY_MOUSE":
                self.mouse()
                continue
            try:
                if not self.handle(key):
                    break
            except SystemExit:
                self.refresh()


def cmd_ui(a):
    require_root()
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        die("skyard ui needs a terminal")
    import curses
    os.environ.setdefault("ESCDELAY", "25")
    curses.wrapper(SkyardUI(getattr(a, "workstation", None)).main)


def cmd_share(a):
    """Open a running session's dev server to the VPN, or close it again."""
    require_root()
    require_project(a.name)
    session = pick_running_session(a.name, a.session)
    set_session_share(a.name, session, a.state == "on")
    if a.state == "on":
        print(f"Shared on the VPN: {dev_urls(require_session(a.name, session))[1]}")
    else:
        print(f"The dev server of session {session} is no longer shared.")
