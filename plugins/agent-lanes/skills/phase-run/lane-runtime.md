# Lane runtime for phase-run

Each stage runs as a fresh Claude Code CLI session in its own tmux lane, started by this plugin's lane.sh.
A lane keeps working with no session open. You (the runner) launch it, wait for its handoff file, check
the handoff, and stop the lane. Every flag, exit code and setting of lane.sh is in this plugin's
[README.md](../../README.md); launching and watching one lane is the cli-lanes skill.

## One-time setup

1. The cli-lanes requirements: `tmux`, `jq`, `perl`, `shasum`, `uuidgen` and the `claude` CLI on PATH.
2. **One trusted worktree for the plan.** Run `claude` once in the plan's worktree and accept the trust
   prompt. A lane in a folder the CLI does not trust exits 20 (`TRUST-GATE`), and a new git worktree asks
   again. Stages run one at a time, so when each phase has its own branch, check it out in that same
   worktree between stages instead of adding a worktree per phase.
3. **The plan folder must be reachable without a prompt.** The CLI may ask before it touches a folder
   outside the one it was started in, and an unattended lane stops at that question. Keep the plan folder
   inside the worktree, or list it under `permissions.additionalDirectories` in the worktree's
   `.claude/settings.local.json`.
4. Optional: set `NOTIFY_COMMAND` (README.md, "Notifications") so notices reach you.

## Launch a stage

lane.sh types the prompt file into the lane as one line (newlines become spaces), so the lane gets a
one-line prompt that points at the brief file:

```bash
plan=<plan-dir>; P=P1; stage=build; lane="<plan-slug>-$P-$stage"
printf 'Read %s and do exactly what it says. Write the handoff file it names last, then stop.\n' \
  "$plan/sessions/$P-$stage-brief.md" > "$plan/sessions/$P-$stage-prompt.txt"
bash ${CLAUDE_PLUGIN_ROOT}/scripts/lane.sh --session "$lane" --worktree <worktree> \
  --model <model> --effort <effort> --prompt-file "$plan/sessions/$P-$stage-prompt.txt" --monitors
```

- `<model>` is the model the stage's role maps to (for example `opus`), `<effort>` its effort.
- The first time, add `--dry-run` and read what it prints: the lane script and the prompt as it will be typed.
- A session name is letters, digits, `_` and `-`, at most 60 characters.
- Exit 0: the lane is up in auto mode and has its prompt. Any other exit: the stage did not start; see
  the table below and README.md, "Exit codes".
- `--monitors` also starts `<lane>-mon` and `<lane>-dog`. They notify only when a person must act.

## Wait

Shell functions do not survive between separate commands, so define the function and call it in one:

```bash
wait_stage() {
  local lane=$1 handoff=$2 end=$(( $(date +%s) + $3 ))
  while :; do
    if [ -s "$handoff" ]; then echo HANDOFF; return 0; fi
    if ! tmux has-session -t "=$lane" 2>/dev/null; then echo GONE; return 3; fi
    if [ "$(date +%s)" -ge "$end" ]; then echo DEADLINE; return 4; fi
    sleep "${STAGE_POLL_SECS:-60}"
  done
}
( trap 'echo $? > "$plan/sessions/$P-$stage.wait.done"' EXIT
  wait_stage "$lane" "$plan/sessions/$P-$stage-handoff.md" 7200 > "$plan/sessions/$P-$stage.wait.log" )
```

Run it in the background: with your client's background option, if available (in Claude Code, the Bash
tool's `run_in_background`), or the Monitor tool, if available; otherwise in a terminal. Pick a deadline
of about twice what you expect the stage to take; 7200 seconds is only the example.

The wait ends in one of three ways, written to the `.wait.done` marker as its exit code: 0 `HANDOFF`,
3 `GONE` (the lane's tmux session ended), 4 `DEADLINE`. Do not rely on being told the job ended: once
the deadline has passed, read the marker yourself. No marker after the deadline means the wait itself
is stuck; check it like any other job (rule 5 in SKILL.md).

To say how a lane is doing while you wait, read its monitor's last lines,
`$LANES_HOME/logs/<lane>.atm.log` (`LANES_HOME` defaults to `~/.local/state/agent-lanes`): `PROGRESS`
means two or more independent signals moved, `BURSTY` one, `QUIET` none yet, `STALL` none for the stall
window, `BLOCKED` a prompt is waiting. Quote the state and its numbers.

## Collect

On `HANDOFF`, read and check the handoff (SKILL.md, "Each phase", step 4). Then stop the lane: it sits
idle after its last turn and does not exit by itself. Monitors first, then the lane:

```bash
for s in "$lane-dog" "$lane-mon" "$lane"; do tmux kill-session -t "=$s" 2>/dev/null; done
```

The lane's transcript stays on disk, and `$LANES_HOME/state/<lane>.json` keeps its `runtime_id`, so a
stopped lane can be continued with `--resume <runtime_id>`.

## When a lane does not hand off

On `GONE` the lane ended without a handoff. Read the end of `$LANES_HOME/logs/<lane>.log`, then relaunch
it once with `--resume <runtime_id>` (same worktree, same prompt file) so it continues where it stopped.
A second `GONE` is a hard stop.

On `DEADLINE`, or when lane.sh exited non-zero, read the lane's screen and its monitor:

```bash
tmux capture-pane -p -t "=$lane:" | bash ${CLAUDE_PLUGIN_ROOT}/scripts/lane.sh classify
tail -n 5 "${LANES_HOME:-$HOME/.local/state/agent-lanes}/logs/$lane.atm.log"
```

| Screen | lane.sh exit | Meaning | What you do |
| --- | --- | --- | --- |
| `AUTO`, monitor `PROGRESS` | 0 | working, slower than you guessed | extend the deadline once by the same amount and log why, naming the two signals |
| `AUTO`, monitor `QUIET` or `STALL` | 0 | idle with no handoff | stop it (watchdog, monitor, lane), relaunch once with `--resume <runtime_id>` and a prompt file that says "you stopped before writing your handoff: finish the stage and write it"; a second time is a hard stop |
| `USAGE-LIMIT` | 23 | the account is at its usage limit | do not type into the lane: a keystroke cancels the CLI's own wait for the reset. Either extend the deadline past the reset time shown on the screen (the CLI continues by itself), or pause it with pause_lanes.sh and later resume it with resume_lanes.sh (lane-pause-resume skill). At launch (exit 23) the lane was killed: relaunch after the reset |
| `TRUST-GATE` | 20 | the CLI does not trust the worktree | hard stop: the user runs `claude` in the worktree once and accepts. Never accept it for them. Meanwhile this stage can run as a subagent |
| `AUTH-FAIL` | 22 | the login or token was rejected | hard stop: the user logs in again (or fixes their account resolver), then relaunch with `--resume` |
| `KEYCHAIN-PROMPT` | 13 | an unlock prompt is waiting | hard stop: the user answers it, or makes their resolver stop prompting |
| `ACCEPT-EDITS`, `PLAN`, `MANUAL` | 21 | not in auto mode, so it stops at its first tool call | relaunching does not help if the account cannot use auto mode: run the stage as a subagent. Never change permission settings to get past it |
| `UNKNOWN` | 0 | often a permission prompt | look at the screen (`tmux capture-pane -p -t "=$lane:"`). Never answer a permission prompt for the user: hard stop, saying what it asks |

Any other lane.sh exit (2, 4, 6, 7, 9, 11, 12, 14, 24, 25) is a setup problem named in README.md,
"Exit codes": fix it before relaunching.

**Holding a lane for the user on purpose.** While a lane waits on a hard stop, create `<lane>.paused` beside
its log (`touch "$LANES_HOME/logs/<lane>.paused"`), so its monitors stop nudging and notifying; delete it
when the lane resumes. To pause every lane at once (before a usage limit or a restart), use the
lane-pause-resume skill.
