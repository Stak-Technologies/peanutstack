# agent-lanes

Run unattended Claude Code CLI sessions ("lanes") in tmux, and know whether they are working.

- **`scripts/lane.sh`** launches one lane in a detached tmux session, verifies on screen that it came up
  in auto mode, records which account it runs on, optionally arms two monitors, then sends its brief.
  A lane that comes up wrong (untrusted folder, rejected login, usage limit, wrong permission mode) is
  killed with a named exit code before any work is sent to it.
- **`scripts/atm.py`** (the `<lane>-mon` session) tells progress from a stall: it needs two independent
  signals to call a lane progressing, and treats one moving signal as bursty output, not a stall.
- **`scripts/lane_watchdog.sh`** (the `<lane>-dog` session) is a second, independent monitor: it catches
  a rejected credential or a usage limit on the lane's screen, nudges an idle lane a few times, and
  checks that atm.py itself is alive.
- **`scripts/usage_watch.py`** + **`scripts/statusline_record.sh`** notify when an account crosses a
  usage threshold (default 90%) in its 5-hour or 7-day window.
- **`scripts/pause_lanes.sh`** / **`scripts/resume_lanes.sh`** pause every lane at a safe point and bring
  them back, in place or by relaunching with `--resume`.
- Skills: **cli-lanes** (launch and watch), **lane-pause-resume**, and **phase-run** (run a reviewed plan
  phase by phase: builder, then a different tester, then a different reviewer, as plain subagents or one
  lane per stage).

Tested with Claude Code CLI **2.1.347** on macOS: every flag lane.sh passes was checked against
`claude --help`, and the start screens it classifies (trust prompt, auto, accept-edits, plan, manual) were
captured from that version. The permission-prompt screen was last captured on 2.1.332. A later CLI that renames its footer or prompts can
break classification; the contract tests (`tests/ct_claude_cli.py`) re-check against the installed CLI.

## Install

```
/plugin install agent-lanes --marketplace Stak-Technologies/peanutstack
```

## Requirements

bash, `tmux`, `jq`, `perl`, `shasum`, `uuidgen`, `python3` (3.8+), the `claude` CLI, and `curl` when
using `--account` with the opt-in token check (`LANE_VALIDATE_TOKEN=1`). All are found on PATH.

## Use from a shell or tmux

Skills call the scripts as `${CLAUDE_PLUGIN_ROOT}/scripts/...`. For a shell, link the entry point once
onto your PATH; `bin/lane.sh` resolves the link back to the plugin:

```bash
ln -s "<plugin dir>/bin/lane.sh" /usr/local/bin/lane     # or any directory on your PATH
lane --session demo --worktree ~/code/demo --prompt-file brief.md --monitors --dry-run
```

The plugin dir is where Claude Code installed the plugin: the `installPath` field of
`claude plugin list --json`. Re-link after an update moves it.

## Launching a lane

```
lane.sh --session <slug> --worktree <path> [--account <label>] [--model <model>]
        [--effort <low|medium|high|xhigh|max>] [--resume <session-id>] [--prompt-file <path>]
        [--log <path>] [--monitors] [--dry-run]
```

- `--session`: the tmux session name (letters, digits, `_`, `-`). Launching a name that is already running
  does nothing and exits 0.
- `--worktree`: the lane's working directory. The CLI must already trust it: run `claude` there once and
  accept the trust prompt. Otherwise the launch exits 20.
- `--prompt-file`: the brief, typed into the lane once auto mode is confirmed. Newlines become spaces.
- `--resume <id>`: continue a previous session (same working directory). Without it a fresh session id is
  generated and passed as `--session-id`, so the monitors watch exactly this lane's transcript.
- `--monitors`: also start `<slug>-mon` and `<slug>-dog`.
- `--dry-run`: print the tmux commands, the brief as it will be typed, and the lane script; run nothing.

Every `CLAUDE*` and `ANTHROPIC*` variable, and every proxy and CA override, is removed inside the lane;
only `CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1` is set. A tmux server keeps the environment of whatever
started it, so without this sweep a lane could run on another login or through another proxy.

Allowed tools default to `Bash,Read,Write,Edit,Glob,Grep,Agent,ToolSearch,SendMessage,ListAgents,TodoWrite`
(`LANE_ALLOWED_TOOLS` overrides).

### What gets written

Under `LANES_HOME` (default `$XDG_STATE_HOME/agent-lanes`, else `~/.local/state/agent-lanes`):

| Path | What |
| --- | --- |
| `logs/<slug>.log` | the lane's pane output (tmux pipe-pane) plus `[lane]` status lines |
| `logs/<slug>.atm.log`, `logs/<slug>.dog.log` | atm.py's and the watchdog's lines. The atm log also quotes short excerpts: up to 220 characters of the latest message in an agent's transcript each time that agent advances (`SAID` lines), and the screen lines around a prompt the lane is stuck on (`BLOCKED` lines) |
| `state/<slug>.json` | provenance: account, token fingerprint, log, worktree, runtime id, model, monitors |
| `watchdog/<slug>/` | the watchdog's episode markers and heartbeat |
| `notifications.log` | every notification, sent or not |
| `pause/`, `checkpoints/` | pause manifests and lane checkpoints |
| `usage/` | per-session usage records from the statusLine hook |

The lane log and the atm log hold text from the lane's screen and from its agents' messages, so anything a lane prints is in them. Treat this folder like the CLI's own transcripts.

Each launch also logs one provenance line,
`[lane] account=<label|default> token_fp=<16 hex|none> auth=<oauth_token|cli-default> validated=<...> asserted=<UTC>`,
so later tools can tell which account a lane ran on. `validated` is `none` without `--account`, `skipped`
with `--account` when the token check is off (the default), and with the check turned on
(`LANE_VALIDATE_TOKEN=1`, see [Named accounts](#named-accounts-optional)) `count-tokens:200` or
`unreachable` (no verdict from the server). `state/<slug>.json` records the same value.

### Exit codes

| Code | Meaning |
| --- | --- |
| 0 | lane up in auto mode (or already running, or dry run) |
| 2 | bad argument or override (including `LANE_REQUIRE_VALIDATED=1` without the token check turned on) |
| 4 | tmux not found |
| 6 | `--account` without a usable `LANE_ACCOUNT_RESOLVER` |
| 7 | tmux could not start a session |
| 9 | another prerequisite missing |
| 11 / 12 | the resolver failed, or printed an empty token |
| 13 | no credential verdict in time (the resolver may be waiting on a prompt) |
| 14 | the lane exited during startup |
| 20 | the worktree is not trusted |
| 21 | not in auto mode (accept-edits, plan or manual, or no mode line in time) |
| 22 | credential rejected (by the opt-in token check before claude started, at startup, or on the first turn) |
| 23 | the account is at its usage limit |
| 24 / 25 | only with the opt-in token check (`LANE_VALIDATE_TOKEN=1`): token forbidden, or no verdict with `LANE_REQUIRE_VALIDATED=1` |

On every failure the monitors are stopped first, then the lane, and stderr says whether the brief had
already been sent.

### Reading a lane's screen

`tmux capture-pane -p -t "=<slug>:" | lane.sh classify` prints one label:

| Label | Meaning | What to do |
| --- | --- | --- |
| `AUTO` | running in auto mode | nothing; check the monitor log for progress |
| `ACCEPT-EDITS`, `PLAN`, `MANUAL` | not in auto mode; it will stop at its first tool call | relaunch, or switch the mode in the lane |
| `TRUST-GATE` | waiting on the folder-trust prompt | run `claude` in that folder once, then relaunch |
| `USAGE-LIMIT` | the account is at its limit | wait for the reset (the CLI continues on its own; do not type into it), or pause the lane and resume it later |
| `AUTH-FAIL` | the login or token was rejected | log in again (or fix the resolver's token), then resume |
| `KEYCHAIN-PROMPT` | a keychain unlock prompt is on screen | answer it, or fix the resolver so it never prompts |
| `UNKNOWN` | none of the above, for example a permission prompt | attach and look: `tmux attach -t <slug>` |

## Named accounts (optional)

Without `--account` a lane uses whatever login the `claude` CLI already has. To run lanes on several
accounts, write a **resolver**: an executable that takes one argument, an account label, and prints that
account's OAuth token (from `claude setup-token`) on stdout, exiting non-zero if it cannot. Point
`LANE_ACCOUNT_RESOLVER` at its absolute path. Where it keeps tokens (a password manager, the system
keychain, an encrypted file) is up to you; this plugin ships no store.

The resolver runs inside the lane's tmux pane, so the token never passes through lane.sh, its
environment, its arguments or its logs. The lane:

1. calls the resolver and records the token's fingerprint (first 16 hex of its SHA-256);
2. only if you turned the token check on (`LANE_VALIDATE_TOKEN=1`): checks the token with Anthropic's
   token-counting endpoint (no model output is generated): a 401 exits 22, a 403 exits 24; no answer
   launches anyway, marked `validated=unreachable`, unless `LANE_REQUIRE_VALIDATED=1` (exit 25). With the
   check off (the default) no request is made and the lane is marked `validated=skipped`; a bad token
   then shows up as `AUTH-FAIL` (exit 22) once `claude` starts;
3. hands the token to `claude` on file descriptor 3 (`CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR`).

**The token check is off by default.** Turning it on sends your subscription OAuth token to Anthropic's
API directly, outside Claude Code. Anthropic's terms say subscription tokens are for Claude Code and
claude.ai, so this may not be allowed. Use it at your own risk. `LANE_REQUIRE_VALIDATED=1` without
`LANE_VALIDATE_TOKEN=1` is refused (exit 2).

If the resolver needs an interactive unlock (a keychain prompt), the launch waits up to
`LANE_STATUS_TIMEOUT` seconds and then exits 13.

## Notifications

Monitors notify only when a person has to act: a permission prompt the lane is stuck on, a rejected
credential (once per episode), a lane still idle after its nudges, and a usage threshold. Everything
else (stall suspicion, a dead monitor, a usage limit hit) is logged, not sent.

Every notification is appended to `$LANES_HOME/notifications.log`. To also send it somewhere, set
`NOTIFY_COMMAND`; it is split like a shell command line and run with the message as one extra argument:

```bash
export NOTIFY_COMMAND="terminal-notifier -title lanes -message"     # macOS banner
export NOTIFY_COMMAND="/path/to/notify.sh"                          # any script; the message is its last argument
```

For a phone, any push service you can reach with one command works. `NOTIFY_COMMAND` always puts the
message last, so a service that needs it elsewhere on the command line gets a small script. For a push
app that subscribes to a topic URL (ntfy is one), point `NOTIFY_COMMAND` at:

```bash
#!/bin/sh
curl -s -d "$1" "https://ntfy.sh/<your-private-topic>" >/dev/null
```

The monitor sessions get `NOTIFY_COMMAND` and the watchdog settings from the shell that ran lane.sh.
A notifier that fails or hangs (30 s) is logged as `NOTIFY-FAILED` and never stops a monitor. Notifications
do not go into the lane log on purpose: the monitors read that log's growth as a progress signal.

## Monitors

atm.py samples every `--interval` seconds (30, `LANE_ATM_INTERVAL`): the lane's transcript, its agents' transcripts, the lane
log, and the pane. Its states: `PROGRESS` (two or more of the first three moved), `BURSTY` (something
moved), `QUIET`, `STALL` (nothing for `--stall-secs`, 300, `LANE_ATM_STALL_SECS`), `BLOCKED` (a prompt on screen and nothing
moving; notified), `PAUSED`, `GONE` (the lane's tmux session ended; atm.py exits).

lane_watchdog.sh shares no code with atm.py. Each tick it measures lane-log growth, classifies the pane,
nudges a lane idle for `LANE_STALL_SECS` (never one showing a prompt or a usage limit, where a keystroke
would answer the prompt or cancel the CLI's own wait for the limit reset), and checks that atm.py is
running and writing.

A file named `PAUSE`, `PAUSED.md`, `STOP` or `<slug>.paused` beside the lane log pauses both monitors
(no nudges, no notifications). `pause_lanes.sh` writes `<slug>.paused`.

To stop a lane by hand, stop its monitors first: `<slug>-dog`, then `<slug>-mon`, then `<slug>`.

## Usage threshold

1. Make `statusline_record.sh` the CLI's statusLine command in `~/.claude/settings.json`:
   `"statusLine": {"type": "command", "command": "bash <plugin dir>/scripts/statusline_record.sh"}`.
   It prints nothing (the CLI allows one statusLine command, so this replaces any existing one) and writes
   each session's rate-limit percentages to `$LANES_HOME/usage/`.
2. Run `python3 <plugin dir>/scripts/usage_watch.py --account <label>` in its own tmux session (use
   `default` for lanes started without `--account`). It reads the records of sessions running in lanes
   recorded under that account and notifies once per 5-hour window and once per 7-day window at
   `--threshold` percent. `--once --dry-notify` prints one sample.

## Pause and resume

See the lane-pause-resume skill. In short: `pause_lanes.sh --dry-run`, then `pause_lanes.sh --wait 600`;
later `resume_lanes.sh` (newest manifest); `--account <label>|default` relaunches the lanes on that login instead of the recorded one.

## Environment

| Variable | Default | Used by |
| --- | --- | --- |
| `LANES_HOME` | `$XDG_STATE_HOME/agent-lanes` or `~/.local/state/agent-lanes` | all |
| `LANES_CLI_CONFIG_DIR` | the `.claude` folder in your home directory | lanes.py, atm.py (CLI registry and transcripts) |
| `NOTIFY_COMMAND` | unset | monitors, usage_watch.py |
| `LANES_NOTIFY_LOG` | `$LANES_HOME/notifications.log` | notifier |
| `LANE_ACCOUNT_RESOLVER` | unset | lane.sh `--account` |
| `LANE_CLAUDE_BIN` | `claude` on PATH | lane.sh |
| `LANE_ALLOWED_TOOLS` | see above | lane.sh |
| `LANE_MODE_TIMEOUT` | 45 (120 with `--resume`) | lane.sh |
| `LANE_STATUS_TIMEOUT` | 30 | lane.sh `--account` |
| `LANE_POST_BRIEF_SECS` | 8 | lane.sh: wait before the post-brief check |
| `LANE_ATM_INTERVAL`, `LANE_ATM_STALL_SECS` | 30, 300 | atm.py started by `--monitors` |
| `LANE_VALIDATE_TOKEN` | 0 (off) | lane.sh `--account`: 1 turns on the token check, which sends your subscription token to Anthropic's API outside Claude Code; Anthropic's terms may not allow it; use at your own risk |
| `LANE_REQUIRE_VALIDATED` | 0 | lane.sh `--account`; needs the token check on |
| `LANE_VALIDATE_MODEL` | `claude-haiku-4-5` | lane.sh token check |
| `LANE_VALIDATE_URL` | Anthropic's endpoint | tests only; accepts loopback or TEST-NET hosts only; setting it turns the token check on |
| `LANE_WATCHDOG_INTERVAL`, `LANE_STALL_SECS`, `LANE_CRED_IDLE_SECS`, `LANE_ATM_STALE_SECS`, `LANE_NOTIFY_COOLDOWN`, `LANE_NUDGE_MAX`, `LANE_NUDGE_TEXT`, `LANE_NUDGE_PAUSE_SECS` | 120, 900, 300, 300, 1800, 3, built in, 5 | lane_watchdog.sh |
| `LANE_CHECKPOINT_DIR` | `$LANES_HOME/checkpoints` | pause/resume |
| `LANE_PAUSE_POLL_SECS` | 10 | pause_lanes.sh `--wait` |
| `LANES_USAGE_DIR` | `$LANES_HOME/usage` | statusline_record.sh, usage_watch.py |

## Running a plan (phase-run)

The phase-run skill drives a plan written in the plan-to-prod plugin's format (schema 1; see that plugin's
dev-plan guidance, if installed). For each phase it starts a builder, then a different tester, then a
different reviewer, each a fresh agent that reads a brief file and writes a handoff file under the plan's
`sessions/` folder. Stages run as plain subagents, or each in its own lane (`skills/phase-run/lane-runtime.md`):
launch with lane.sh, wait for the handoff file with a deadline and an end marker, then stop the lane, monitors
first. A lane found in `USAGE-LIMIT`, `TRUST-GATE`, `AUTH-FAIL` or another state has its own next step in
that file. Hard stops are written to the plan's `sessions/NEEDS-HUMAN.md` and sent once through
`lanes_common.py notify` (so `NOTIFY_COMMAND` applies).

Without plan-to-prod installed the skill still runs; the execute gate is then checked by hand and says so.
The test `tests/test_phase_run.py` runs plan-to-prod's real checker on a two-phase sample plan built from
the skill's own example; point `PLAN_TO_PROD_DIR` at a plan-to-prod checkout to run it.

## Known limits

- Classification reads the CLI's screen text. It was verified on one CLI version (above).
- A lane's footer must say "auto mode on"; an account or organization that disables auto mode cannot run
  lanes (exit 21).
- `--resume` replays old turns; an old 401 or usage-limit message on screen is treated as history unless
  it is live (at column 0 or below the input box). A real one still shows after the brief.
- The usage watcher sees only sessions whose statusLine command is `statusline_record.sh` and that run in
  a lane with a provenance record.
