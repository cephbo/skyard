#!/usr/bin/env bash
# workstation/install.sh - set up skyard on the machine you work from (laptop, desktop).
# Run it again after updates: it refreshes the wrapper and the shell completion.
#
#   ./workstation/install.sh
#
# What it does:
#   1. copies the wrapper to ~/.local/bin/skyard (if that is in your PATH) or ~/bin/skyard
#   2. checks that it reaches the server over SSH (host: $SKYARD_SSH, required)
#   3. writes the shell completion: ~/.zfunc/_skyard for zsh, and for bash if bash-completion
#      is installed; the server generates it, so it matches the installed CLI
#   4. checks in a fresh zsh that the completion really works; if not, it offers to add
#      fpath=(~/.zfunc $fpath) to ~/.zshenv (only with your yes) and checks again
#
# Options: SKYARD_BIN=<dir> to choose where the wrapper goes, SKYARD_SSH=<host> for the server.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
say()  { printf '\033[1m==> %s\033[0m\n' "$*"; }
note() { printf '    %s\n' "$*"; }
warn() { printf '\033[33m    %s\033[0m\n' "$*"; }
in_path() { case ":$PATH:" in *":$1:"*) return 0 ;; *) return 1 ;; esac; }

[ "$(id -u)" -ne 0 ] || { echo "run it as yourself, not as root" >&2; exit 1; }
if [ -z "${SKYARD_SSH:-}" ]; then
  echo "set SKYARD_SSH to your server's ssh host (e.g. export SKYARD_SSH=myserver), then run this again" >&2
  exit 1
fi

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
say "Connection to $SKYARD_SSH"
if version=$("$bin/skyard" --version 2>&1 </dev/null); then
  note "$version"
else
  warn "could not run skyard on the server:"
  printf '%s\n' "$version" | sed 's/^/      /'
  warn "check that 'ssh $SKYARD_SSH' works, then run this again"
  exit 1
fi

# --- 3. Completion -----------------------------------------------------------------------
say "Shell completion"
done_any=0
zfunc_new=0
if command -v zsh >/dev/null; then
  mkdir -p "$HOME/.zfunc"
  [ -e "$HOME/.zfunc/_skyard" ] || zfunc_new=1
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

# --- 4. Does zsh use it? -----------------------------------------------------------------------
# Asks a fresh interactive zsh, which reads your real config (framework included), instead of
# guessing from files. compinit caches what it found (its dump file); a new completion file
# needs that cache cleared.
zsh_i() {   # run a command in a fresh interactive zsh, without letting it hang
  if command -v timeout >/dev/null; then timeout 20 zsh -ic "$1" 2>/dev/null </dev/null
  else zsh -ic "$1" 2>/dev/null </dev/null; fi
}
completion_works() { zsh_i 'print -r -- "${_comps[skyard]-}"' | grep -qx _skyard; }
clear_cache() {
  local dump
  dump=$(zsh_i 'print -r -- "${_comp_dumpfile-}"' | grep '^/' | tail -1 || true)
  rm -f "${dump:-$HOME/.zcompdump}" "${dump:-$HOME/.zcompdump}.zwc" "$HOME"/.zcompdump*
}

if command -v zsh >/dev/null; then
  zshenv="${ZDOTDIR:-$HOME}/.zshenv"
  line='fpath=(~/.zfunc $fpath)'
  ((zfunc_new)) && clear_cache
  if completion_works; then
    note "zsh uses it: open a new shell and try  skyard <Tab>"
  else
    if ! grep -qsF '.zfunc' "$zshenv"; then
      say "zsh doesn't find the completion yet"
      note "It needs this line in $zshenv (read before .zshrc, so before any compinit):"
      note "  $line"
      answer=n
      if [ -t 0 ] && [ -t 1 ]; then
        read -r -p "    Add it now? [y/N] " answer || answer=n
      fi
      if [[ "$answer" =~ ^[yY] ]]; then
        printf '\n# skyard shell completion (added by workstation/install.sh)\n%s\n' "$line" >>"$zshenv"
        note "added to $zshenv"
      else
        note "Not changed. To do it yourself:"
        note "  echo '$line' >> $zshenv && rm -f ~/.zcompdump* && exec zsh"
        exit 0
      fi
    fi
    clear_cache
    if completion_works; then
      note "zsh uses it now: open a new shell and try  skyard <Tab>"
    else
      warn "zsh still doesn't use the completion. In a new shell, these show why:"
      warn "  print -l \$fpath | grep zfunc     (should list ~/.zfunc)"
      warn "  echo \$_comps[skyard]             (should print _skyard)"
    fi
  fi
fi
