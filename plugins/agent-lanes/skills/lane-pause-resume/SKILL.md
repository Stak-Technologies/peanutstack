---
name: lane-pause-resume
description: >-
  Pause every running Claude Code CLI lane (a `claude` session in tmux) at a safe point: each lane stops
  starting work, releases its locks, commits work in progress, writes a checkpoint and stops. Later,
  resume them all, in place or by relaunching with --resume. Use when the user says "pause all lanes",
  "pause everything before the usage limit", "stop the lanes before a restart", "checkpoint and stop the lanes",
  "resume the lanes", "bring the lanes back", or after a usage-limit reset or a machine restart. Not for
  starting new lanes (use the cli-lanes skill in this plugin).
---

# Pause and resume CLI lanes

The scripts find lanes through the CLI's own session registry (every live interactive `claude` process
keeps a record with its session id, working directory and tmux pane), so no ids are typed by hand.
Checkpoints go to `$LANES_HOME/checkpoints/<lane>.md` (`LANE_CHECKPOINT_DIR` overrides); manifests to
`$LANES_HOME/pause/`. `LANES_HOME` defaults to `~/.local/state/agent-lanes` (or `$XDG_STATE_HOME/agent-lanes`).

## Pause

```bash
bash ${CLAUDE_PLUGIN_ROOT}/scripts/pause_lanes.sh --dry-run [--filter <tmux-prefix>]   # always first
bash ${CLAUDE_PLUGIN_ROOT}/scripts/pause_lanes.sh [--filter <tmux-prefix>] --wait 600
```

1. **Dry-run first and show the user the lane list.** Without `--filter` every live lane on the machine is
   paused, including lanes that belong to other work. Pause those only when the user asked to pause
   everything.
2. The manifest (`PAUSE-<utc>.json`: name, sessionId, cwd, account, log, model, monitors, registry) is the
   only record of each lane's session id once it stops, because the CLI deletes a registry record when
   its process exits. Keep the path it prints.
3. Each lane gets a typed pause order. A lane whose input box holds text a person typed is skipped
   (`SKIP`), because the order would be appended to that text; `--force` overrides. The CLI's own dimmed
   suggestion text does not count as typed text.
4. Each paused lane gets a `<lane>.paused` file beside its log. Its monitors (`<lane>-mon`, `<lane>-dog`)
   see it and stop nudging and notifying. Without it, a paused lane looks stalled.
5. `--wait N` waits until every lane's checkpoint is newer than the pause **and** its CLI status is idle.
   Both are required: a checkpoint alone does not prove its agents stopped.

Not covered by the script:
- An orchestrating session that is not a tmux lane: tell it to pause first, and checkpoint your own
  session last, so nothing relaunches a lane mid-pause.
- Acknowledgements are file-based (checkpoint plus status). Do not wait on a chat reply from a busy agent.

## Resume

```bash
bash ${CLAUDE_PLUGIN_ROOT}/scripts/resume_lanes.sh --dry-run          # newest manifest by default
bash ${CLAUDE_PLUGIN_ROOT}/scripts/resume_lanes.sh [--manifest <file>] [--filter <prefix>] [--account <label>|default]
```

- **Lane still alive** (for example, after a usage limit reset): the resume order is typed
  into it.
- **Lane never paused** (`"delivered": false`): skipped, never typed into or relaunched.
- **Lane gone** (killed, restart): relaunched with `lane.sh --resume <sessionId>` in the
  original working directory, keeping its recorded `--log`, `--model` and `--monitors`. `--resume` needs
  the same directory because the CLI keys transcripts by it. A lane with no recorded session id starts
  fresh, and the script says so.
- **Account for a relaunch:** `--account default` puts every lane on the CLI's default login;
  `--account <label>` puts every lane on that account (needs `LANE_ACCOUNT_RESOLVER`, see the plugin
  README); otherwise each lane goes back to the account it recorded.
- Either way the lane's `.paused` file is removed so its monitors watch it again.

## Report

Tell the user, per lane: paused / skipped (why) / resumed live / relaunched (exit code). Name the
manifest path. Say plainly which lanes were not paused.
