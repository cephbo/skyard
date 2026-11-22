# Backlog

Ideas and requests that are agreed in principle but not built yet. Newest at the bottom.

## Terminal UI (skyard ui)

- **Look closer to lazygit/lazydocker.** Number hotkeys per pane shown in the titles
  (`[1]-Projects`, `[2]-Sessions`, `[3]-Runs`, `[4]-Apps`, `1`-`4` jump there), and rounded corners
  (`╭╮╰╯`) for the panes.
- **Explain every key.** The `?` help gets one line per key saying what it does and which command
  it runs, e.g. `d  open a shell in this session and start its dev server (skyard shell <p> -s <id>
  --dev-server)`, `S  open or close the dev server to the VPN (skyard share)`, `P  deploy this
  session's branch as a preview (skyard deploy <p> <id>)`. The footer could show the command for
  the selected key's item, too.
- **Show what runs in the background.** Actions like merge, drop, close, share, preview and redeploy
  currently block the UI without any sign of life until they're done, and a one-line result only
  appears in the status line. Instead: a command log pane (like lazygit's) that shows the skyard
  command being run, streams its output live with a spinner in the title while it runs, and ends
  with ✓ or ✗. The UI stays responsive meanwhile (the command runs in a background thread; one at
  a time, further ones queue).
