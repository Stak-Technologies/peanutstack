---
name: cli-lanes
description: >-
  Launch and watch an unattended Claude Code CLI session (a lane) in tmux: verify it came up in auto mode,
  record which account it runs on, arm two independent monitors, send its brief, and read its state
  later. Use when the user says "launch a lane", "start a CLI session in tmux for this task", "run this
  unattended", "is the lane progressing or stuck", "watch my usage", or before handing long work to a
  CLI session. Not for pausing or resuming lanes (use the lane-pause-resume skill in this plugin).
---

# CLI lanes

Needs `tmux`, `jq`, `perl`, `shasum`, `uuidgen` and the `claude` CLI on PATH; `curl` too for `--account` with
`LANE_VALIDATE_TOKEN=1`.
Every file the scripts write lives under `$LANES_HOME` (default `~/.local/state/agent-lanes`).

## Launch

```bash
bash ${CLAUDE_PLUGIN_ROOT}/scripts/lane.sh --session <slug> --worktree <dir> --prompt-file <brief.md> \
    [--model <model>] [--effort <low|medium|high|xhigh|max>] [--monitors] [--account <label>] [--dry-run]
```

1. **Dry-run first** and show the user the printed lane script.
2. The worktree must already be trusted by the CLI (run `claude` there once interactively). An untrusted
   folder exits 20.
3. The lane starts with `--permission-mode auto` and must show auto mode on screen within
   `LANE_MODE_TIMEOUT` seconds, or it is killed with a named exit code (README, "Exit codes"). The brief
   is sent only after that check.
4. Every `CLAUDE*` and `ANTHROPIC*` variable is removed inside the lane, so the lane uses the CLI's own
   login unless `--account` is given. `--account` needs `LANE_ACCOUNT_RESOLVER`: the user's own script
   that prints the token for a label (README, "Named accounts"). Never put a token on a command line.
   The server-side token check is off by default (`validated=skipped`). `LANE_VALIDATE_TOKEN=1` turns it
   on, which sends the user's subscription token to Anthropic's API outside Claude Code; Anthropic's terms
   may not allow that, so never set it yourself: it is the user's call, at their own risk.
5. `--monitors` starts `<slug>-mon` (atm.py) and `<slug>-dog` (lane_watchdog.sh). They notify only when
   a person must act: a permission prompt, a rejected credential, a lane still idle after its nudges.
   Notifications always go to `$LANES_HOME/notifications.log`, and to `NOTIFY_COMMAND` if the user set
   one.

Report the exit code and the `[lane]` lines to the user. On a non-zero exit, read the `lane: ERROR` line
and the lane log before retrying.

## Is it progressing?

A live process proves nothing. Read the monitor log (`$LANES_HOME/logs/<slug>.atm.log`):
`PROGRESS` means two or more independent signals moved (transcript, agent transcripts, lane log);
`BURSTY` means one moved; `QUIET` means none yet; `STALL` means none for the stall window and no prompt
on screen; `BLOCKED` means a prompt is waiting. Quote the state and the numbers it shows.

To classify a lane's screen yourself:

```bash
tmux capture-pane -p -t "=<slug>:" | bash ${CLAUDE_PLUGIN_ROOT}/scripts/lane.sh classify
```

## Stop a lane

Monitors first, then the lane, or the watchdog reports the lane as gone:
`tmux kill-session -t "=<slug>-dog"`, then `"=<slug>-mon"`, then `"=<slug>"`.

## Usage threshold (optional)

Set `bash ${CLAUDE_PLUGIN_ROOT}/scripts/statusline_record.sh` as the CLI's `statusLine` command in
`~/.claude/settings.json` (or `settings.local.json`), then run
`python3 ${CLAUDE_PLUGIN_ROOT}/scripts/usage_watch.py --account <label|default>` in its own tmux session.
It notifies once per 5-hour window and once per 7-day window at 90%. Note that the CLI allows one
statusLine command, so this replaces any status line the user already has; ask first.
