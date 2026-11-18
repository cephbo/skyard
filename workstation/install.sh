#!/usr/bin/env bash
# workstation/install.sh - set up skyard on the machine you work from (laptop, desktop).
# Run it again after updates: it refreshes the wrapper and the shell completion.
#
#   ./workstation/install.sh
#
# What it does:
#   1. copies the wrapper to ~/.local/bin/skyard (if that is in your PATH) or ~/bin/skyard
#   2. checks that it reaches the server over SSH (host: $SKYARD_SSH, default myserver)
#   3. writes the shell completion: ~/.zfunc/_skyard for zsh, and for bash if bash-completion
#      is installed; the server generates it, so it matches the installed CLI
#   4. tells you if your ~/.zshrc needs a line for it; it never edits your shell config
#
# Options: SKYARD_BIN=<dir> to choose where the wrapper goes, SKYARD_SSH=<host> for the server.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
say()  { printf '\033[1m==> %s\033[0m\n' "$*"; }
note() { printf '    %s\n' "$*"; }
warn() { printf '\033[33m    %s\033[0m\n' "$*"; }
in_path() { case ":$PATH:" in *":$1:"*) return 0 ;; *) return 1 ;; esac; }

[ "$(id -u)" -ne 0 ] || { echo "run it as yourself, not as root" >&2; exit 1; }

# --- 1. Wrapper ----------------------------------------------------------------------
if [ -n "${SKYARD_BIN:-}" ]; then
  bin=$SKYARD_BIN
elif in_path "$HOME/.local/bin"; then
  bin=$HOME/.local/bin
else
  bin=$HOME/bin
fi
say "Wrapper"
mkdir -p "$bin"
install -m 755 "$HERE/skyard" "$bin/skyard"
note "$bin/skyard"
in_path "$bin" || warn "$bin is not in your PATH: add  export PATH=\"$bin:\$PATH\"  to your shell config"

# --- 2. Connection -----------------------------------------------------------------------
say "Connection to ${SKYARD_SSH:-myserver}"
if version=$("$bin/skyard" --version 2>&1 </dev/null); then
  note "$version"
else
  warn "could not run skyard on the server:"
  printf '%s\n' "$version" | sed 's/^/      /'
  warn "check that 'ssh ${SKYARD_SSH:-myserver}' works (or set SKYARD_SSH), then run this again"
  exit 1
fi

# --- 3. Completion -----------------------------------------------------------------------
say "Shell completion"
done_any=0
if command -v zsh >/dev/null; then
  mkdir -p "$HOME/.zfunc"
  "$bin/skyard" completion zsh </dev/null >"$HOME/.zfunc/_skyard.tmp"
  mv "$HOME/.zfunc/_skyard.tmp" "$HOME/.zfunc/_skyard"
  note "zsh:  ~/.zfunc/_skyard"
  done_any=1
fi
bash_dirs=(/usr/share/bash-completion /opt/homebrew/share/bash-completion /usr/local/share/bash-completion)
for d in "${bash_dirs[@]}"; do
  if [ -d "$d" ]; then
    dir="${XDG_DATA_HOME:-$HOME/.local/share}/bash-completion/completions"
    mkdir -p "$dir"
    "$bin/skyard" completion bash </dev/null >"$dir/skyard.tmp"
    mv "$dir/skyard.tmp" "$dir/skyard"
    note "bash: ${dir/#"$HOME"/\~}/skyard"
    done_any=1
    break
  fi
done
((done_any)) || note "neither zsh nor bash-completion found; skipped"

# --- 4. zsh setup check ---------------------------------------------------------------------
if command -v zsh >/dev/null; then
  if zsh -ic 'print -rl -- $fpath' 2>/dev/null </dev/null | grep -qx "$HOME/.zfunc"; then
    # shellcheck disable=SC2088  # a path shown to the reader, not expanded
    note "~/.zfunc is in your fpath: open a new shell and try  skyard <Tab>"
    note "(nothing shows up? remove the completion cache: rm -f ~/.zcompdump* && exec zsh)"
  else
    say "One line for your ~/.zshrc"
    note "fpath=(~/.zfunc \$fpath)"
    if [ -d "${ZSH:-$HOME/.oh-my-zsh}" ] && grep -qs 'oh-my-zsh.sh' "$HOME/.zshrc"; then
      note "Put it above the line  source \$ZSH/oh-my-zsh.sh  (oh-my-zsh runs compinit there)."
    else
      note "Put it above  autoload -Uz compinit && compinit  (add that line too if it's missing)."
    fi
    note "Then open a new shell and try  skyard <Tab>"
  fi
fi
