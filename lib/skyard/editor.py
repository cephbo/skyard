# skyard: editor - Editor tools for skyard edit: pinned Neovim, lazygit, tmux config, clipboard.
# Part of the skyard CLI: bin/skyard loads lib/skyard/*.py in order into one namespace,
# so every part sees everything defined in the parts before it (and, at run time, after it).

# --- Editor tools ------------------------------------------------------------
# skyard edit runs your own Neovim config in the session container. Neovim and lazygit come
# from pinned release archives (checksums checked), in EDITOR_ROOT/tools, mounted read-only
# at /editor-tools. Your config and its plugins live per workstation and project in
# EDITOR_ROOT/<workstation>/<project>, mounted at /editor: plugins install themselves on the
# first start and stay. Per project, so an agent can't plant code that runs in your editor
# in another project's sandbox.

EDITOR_TOOLS = {
    "nvim": {"version": "0.12.5", "sha256": "bce0f56eda1f1b1db6eee8f4133d7a38813ea07933837dd1777411ca384c6875",
             "url": "https://github.com/neovim/neovim/releases/download/v0.12.5/nvim-linux-x86_64.tar.gz"},
    "lazygit": {"version": "0.66.2", "sha256": "158efc9ddfa1241fab5fb3526bb442c8dc6c4b1904d73213b9e4e93e03c52034",
                "url": "https://github.com/jesseduffield/lazygit/releases/download/v0.66.2/lazygit_0.66.2_linux_x86_64.tar.gz"},
}

SKYARD_TOOL = """\
#!/bin/sh
# skyard-tool: started by `skyard edit` and `skyard shell` in the session container.
[ -r /editor/env ] && . /editor/env
export PATH="/editor-tools/bin:$PATH"
cd /workspace || exit 1
case "$1" in
  edit)
    export XDG_CONFIG_HOME=/editor/config XDG_DATA_HOME=/editor/data
    export XDG_STATE_HOME=/editor/state XDG_CACHE_HOME=/editor/cache
    mkdir -p "$XDG_DATA_HOME" "$XDG_STATE_HOME" "$XDG_CACHE_HOME"
    exec nvim --cmd "luafile /editor-tools/clipboard.lua" ;;
  edit-clean)
    exec nvim --clean ;;
  shell)
    exec "$(command -v zsh || command -v bash)" -l ;;
esac
echo "skyard-tool: unknown mode $1" >&2
exit 2
"""

EDITOR_CLIPBOARD = """\
-- skyard: yanks go to your workstation's clipboard through the terminal (OSC 52).
-- Pasting uses Neovim's own register, since many terminals refuse OSC 52 reads.
local ok, osc52 = pcall(require, "vim.ui.clipboard.osc52")
if ok then
  local function paste()
    return { vim.fn.split(vim.fn.getreg(""), "\\n"), vim.fn.getregtype("") }
  end
  vim.g.clipboard = {
    name = "OSC 52 (skyard)",
    copy = { ["+"] = osc52.copy("+"), ["*"] = osc52.copy("*") },
    paste = { ["+"] = paste, ["*"] = paste },
  }
end
"""

EDITOR_TMUX_CONF = """\
# skyard: tmux for pi, skyard edit and skyard shell. Bypass it with editor_tmux = false (edit, shell: --no-tmux).
if-shell 'infocmp tmux-256color >/dev/null 2>&1' 'set -g default-terminal tmux-256color' 'set -g default-terminal screen-256color'
set -as terminal-features ',*:RGB'
set -sg escape-time 10
set -g focus-events on
set -g set-clipboard on
set -g allow-passthrough on
set -g mouse on
set -g history-limit 50000
# Prefix ctrl+s (for skyard), so it doesn't clash with a tmux on your own computer (ctrl+b).
# Detach: ctrl+s d. ctrl+s twice sends ctrl+s itself (e.g. to save in LazyVim).
set -g prefix C-s
unbind C-b
bind C-s send-prefix
"""


def tools_dir():
    return f"{EDITOR_ROOT}/tools"


def ensure_editor_tools():
    """Install Neovim and lazygit (pinned, checksums checked) and skyard's helper files.
    Returns the tools dir. A new version goes into a fresh dir, so running containers keep
    the one they mounted."""
    want = {k: v["version"] for k, v in EDITOR_TOOLS.items()}
    want["files"] = hashlib.sha256((SKYARD_TOOL + EDITOR_CLIPBOARD + EDITOR_TMUX_CONF).encode()).hexdigest()[:16]
    cur = tools_dir()
    if read_json(f"{cur}/tools.json") == want:
        return cur
    os.makedirs(EDITOR_ROOT, mode=0o755, exist_ok=True)
    new = tempfile.mkdtemp(dir=EDITOR_ROOT, prefix="tools.new.")
    try:
        os.chmod(new, 0o755)
        os.makedirs(f"{new}/bin")
        for tool, spec in EDITOR_TOOLS.items():
            print(f"Installing {tool} {spec['version']} for skyard edit...")
            with urllib.request.urlopen(spec["url"], timeout=120) as r:
                data = r.read()
            if hashlib.sha256(data).hexdigest() != spec["sha256"]:
                raise DeployError(f"{tool}: checksum mismatch for {spec['url']}")
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tf:
                kw: dict[str, Any] = {"filter": "data"} if hasattr(tarfile, "data_filter") else {}
                tf.extractall(f"{new}/{tool}", **kw)
        os.symlink("../nvim/nvim-linux-x86_64/bin/nvim", f"{new}/bin/nvim")
        os.symlink("../lazygit/lazygit", f"{new}/bin/lazygit")
        for path, text, mode in ((f"{new}/bin/skyard-tool", SKYARD_TOOL, 0o755),
                                 (f"{new}/clipboard.lua", EDITOR_CLIPBOARD, 0o644),
                                 (f"{new}/tmux.conf", EDITOR_TMUX_CONF, 0o644)):
            with open(path, "w") as f:
                f.write(text)
            os.chmod(path, mode)
        write_json(f"{new}/tools.json", want)
        for root, dirs, files in os.walk(new):
            for d in dirs:
                os.chmod(os.path.join(root, d), 0o755)
        old = f"{EDITOR_ROOT}/tools.old"
        if os.path.lexists(old):
            remove_path(old)
        if os.path.lexists(cur):
            os.rename(cur, old)
        os.rename(new, cur)
        if os.path.lexists(old):
            remove_path(old)
    except BaseException:
        if os.path.lexists(new):
            remove_path(new)
        raise
    return cur


def workstation_name(a):
    raw = getattr(a, "workstation", None) or socket.gethostname().split(".")[0]
    ws = re.sub(r"[^a-z0-9-]", "-", raw.lower()).strip("-")[:40]
    if not ws:
        die(f"unusable workstation name '{raw}'")
    return ws


def editor_dir(ws, name):
    """EDITOR_ROOT/<workstation>/<project>, writable for the container user (uid 1000)."""
    d = f"{EDITOR_ROOT}/{ws}/{name}"
    os.makedirs(f"{EDITOR_ROOT}/{ws}", mode=0o755, exist_ok=True)
    if not os.path.isdir(d):
        os.makedirs(d, mode=0o700)
        os.chown(d, AGENT_UID, AGENT_GID)
    return d


def owner_home():
    user = os.environ.get("SUDO_USER")
    if not user:
        die("run skyard edit as your own user (it reads your Neovim config)")
    return pwd.getpwnam(user).pw_dir


def sync_editor_config(name, ws, from_workstation, no_sync):
    """Bring your Neovim config into the project's editor dir. From a workstation, the wrapper
    has just copied it to ~/.cache/skyard/nvim/<workstation> on the server; on the server
    itself it comes from ~/.config/nvim. --no-sync reuses the last copy."""
    cache = f"{EDITOR_ROOT}/{ws}/config"
    if not no_sync:
        home = owner_home()
        src = f"{home}/.cache/skyard/nvim/{ws}" if from_workstation else os.path.realpath(f"{home}/.config/nvim")
        if not os.path.isdir(src) or not os.listdir(src):
            die(f"no Neovim config found in {src}"
                + (" (the wrapper copies it there; is rsync installed on both sides?)" if from_workstation else "")
                + "; or start Neovim without it: --clean")
        os.makedirs(f"{EDITOR_ROOT}/{ws}", mode=0o755, exist_ok=True)
        tmp = tempfile.mkdtemp(dir=f"{EDITOR_ROOT}/{ws}", prefix="config.new.")
        try:
            shutil.copytree(src, f"{tmp}/nvim", symlinks=True, ignore=shutil.ignore_patterns(".git"))
            if os.path.lexists(cache):
                remove_path(cache)
            os.rename(tmp, cache)
        except BaseException:
            if os.path.lexists(tmp):
                remove_path(tmp)
            raise
    if not os.path.isdir(f"{cache}/nvim"):
        die("there is no copy of your config on the server yet: run once without --no-sync, or use --clean")
    dest = f"{editor_dir(ws, name)}/config"
    if os.path.lexists(dest):
        remove_path(dest)
    shutil.copytree(cache, dest, symlinks=True)
    lchown_tree(dest, AGENT_UID, AGENT_GID)


def editor_identity(cfg):
    """(name, email) for commits you make in edit/shell: skyard.toml, else your ~/.gitconfig."""
    name, email = cfg["editor_git_name"], cfg["editor_git_email"]
    if not (name and email) and os.environ.get("SUDO_USER"):
        gc = f"{pwd.getpwnam(os.environ['SUDO_USER']).pw_dir}/.gitconfig"
        get = lambda k: subprocess.run(["git", "config", "--file", gc, k], capture_output=True, text=True).stdout.strip()
        if os.path.isfile(gc):
            name, email = name or get("user.name"), email or get("user.email")
    return (name, email) if name and email else (None, None)


def write_editor_env(edir, cfg, box):
    name, email = editor_identity(cfg)
    lines = [f"export SKYARD_DEV_URL={shlex.quote(dev_urls(require_session(box['project'], box['session']))[0] or '')}"]
    if name:
        for k in ("AUTHOR", "COMMITTER"):
            lines.append(f"export GIT_{k}_NAME={shlex.quote(name)} GIT_{k}_EMAIL={shlex.quote(email or '')}")
    path = f"{edir}/env"
    if os.path.lexists(path):
        remove_path(path)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write("\n".join(lines) + "\n")
    os.chown(path, AGENT_UID, AGENT_GID)
