---
name: tmux-prune-audit
description: >-
  Audit every running tmux session and classify each as keep / prune / orphan / flag from real activity
  signals (CPU used over a sample window, log age, checkpoints, PAUSED markers, blocked prompts), then
  print the kill commands in a safe order. Never kills anything itself. Use when the user asks to "audit
  the tmux sessions", "what can I kill", "prune idle sessions", "which tmux sessions are dead", "free up
  memory", or when idle agent sessions are suspected of holding RAM.
---

# tmux prune audit

Read-only. The audit is done by `cleanup_scan`, the engine of the public cleanup-dashboard project; this
skill runs it and reports. Killing anything is a separate step that needs the user's explicit go.

## Step 0: the engine
Run `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/hygiene.py where`. If it exits 2, tell the user what it printed:
clone https://github.com/Stak-Technologies/cleanup-dashboard and set `CLEANUP_SCAN_PATH` to the clone's
`scanners` folder. If `tmux` is not installed, the audit says so and there is nothing to do.

## Step 1: run the audit (safe, no approval needed)

```
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/hygiene.py tmux [--infra NAME=WHY ...] [--sample 20] [--idle-min 120]
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/hygiene.py tmux --json      # one object per session
```

- `--infra NAME=WHY`: a session that must always stay (a shared dev server, a tunnel); repeatable. Ask the
  user which sessions are shared infrastructure if you do not know.
- `--sample N`: seconds between the two CPU samples (default 20). The audit takes at least this long.
- `--checkpoint-dir DIR`: a folder of session checkpoints named `<session>.md`. If the session-continuity
  plugin is installed, pass its checkpoint folder; without it, no session can be prune (only flag).
- If the agent-lanes plugin is installed, also pass its lane state folder (`--lane-state-dir`) and lane
  script (`--lane-sh`): the audit then reads each lane's log age and classifies its last screen (usage
  limit, sign-in failure). Without them those checks are skipped and every idle session is judged on CPU
  and its screen alone.

If you do not know whether those plugins are installed, run without the lane and checkpoint options.

The audit runs `ps` and `tmux` on the machine. Inside a sandbox that forbids running `ps` (it fails with
"Operation not permitted"), it cannot work: tell the user to run the same command in a normal terminal
and paste the output, rather than loosening the sandbox yourself.

**Verdicts** (first match wins):

| verdict | rule |
|---|---|
| keep | a listed infra session; a `-mon` / `-dog` helper whose main session is alive; a human attached; or working: CPU used > 1 s over the sample, or its log written in the last 15 minutes |
| orphan | a `-mon` / `-dog` helper whose main session is gone: prunable |
| flag | blocked on a question or permission prompt, last screen is a usage limit or sign-in failure, or idle without PAUSED evidence: ask the user |
| prune | a `PAUSED <name> <sha>` line on its screen, a checkpoint file, log idle for at least `--idle-min`, and CPU idle: resumable later from its checkpoint |

One signal is never enough: a live process is not progress, and prune needs the signals to agree.
(The engine also keeps any session whose name starts with `usage-watch-`. If you run the agent-lanes
usage watcher in its own tmux session, give that session this prefix, or list it with `--infra`.)

## Step 2: report
Show the table in plain language: how many sessions, how many prunable, how much memory they hold, and
which folder each runs in (the `cwd` field of `--json`), so the user can tell whose work it is. If your
harness can publish an HTML page, a checklist page is a good format; otherwise the table is enough.

## Step 3: kill (only on the user's explicit go)
- The audit prints the commands; it never runs them. Run them only after the user says yes, and only
  for the sessions they approved. If another agent or person owns a session, tell them first.
- Order per lane: watchdog (`-dog`), then monitor (`-mon`), then the lane. The printed list is already in
  this order.
- Quote targets as `-t "=name"` (exact match; `=` also stops zsh from expanding it).
- Never machine-wide stops (`tmux kill-server`, `killall`).
- Afterwards, check that no process is still running in each killed session's folder
  (`lsof -d cwd | grep <folder>`), and leave checkpoints in place: they are how a lane resumes.
