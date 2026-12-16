---
name: pause-all
description: >-
  Pause all background work on this machine before a restart or reboot, then resume it afterwards:
  this session's subagents and scheduled jobs, other busy Claude sessions (when a tool can reach
  them), matching background processes and containers, and tmux CLI lanes if the agent-lanes plugin
  is installed. Use when the user says "pause everything", "pause all work for a restart", "I need
  to restart", or "resume everything after the restart". To pause just this session's work, use
  /checkpoint instead.
---

# Pause all (restart-safe)

Builds on `/checkpoint` step 2 (this session) and the pause-work scripts in this plugin
(`${CLAUDE_PLUGIN_ROOT}/scripts/pause_work.py` and `resume_work.py`), and adds a machine-wide sweep.
Rule: a pause that leaves work running is not a pause. Verify with a dry run before saying "paused".

## Which processes

The process pattern decides what gets stopped, so it comes from the user, never from a guess:
the argument given with the request, else the `PAUSE_ALL_MATCH` environment variable (a regex on
the command line), else ask the user which kinds of jobs to pause and offer an example such as
`(pytest|vite)`. The same goes for containers
(`PAUSE_ALL_DOCKER_MATCH`, a regex on container name, image or mount).

## Pause

1. **Inventory (read-only).** Running subagents and peer sessions (if a tool that lists them is
   available), scheduled jobs (`CronList`, if available), `docker ps` (if Docker is installed),
   `tmux ls` (if tmux is installed), and `ps` for processes matching the pattern, each with its
   working directory (`lsof -a -p <pid> -d cwd`). Never touch the Claude app or its helpers.
2. **This session's subagents** (if any and if you can message them): ask each to commit work in
   progress on its branch (no merge), stop every process it started (children first), write a
   handoff with a section `## PAUSED - exact resume steps`, and end its turn. Save
   `[{"id", "resume_message"}]` to a temp JSON file.
3. **Other busy sessions** (only if a tool can list and message them): send each busy one the same
   pause request. Idle sessions need nothing. Never claim a session paused until it shows as idle;
   list the ones that did not answer.
4. **Scheduled jobs** (if any): save them as `[{"cron", "prompt", "recurring"}]` to a temp JSON file,
   then delete each (they are session-only; resume re-creates them).
5. **Processes and containers.** First a dry run, and read the list:

   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/pause_work.py" --name all-<date> --match '<pattern>' \
     [--docker-match '<pattern>'] --mode stop --agents-json <f> --cron-json <f> \
     --notes '<one paragraph per workstream>' --dry-run
   ```

   A broad pattern (a whole directory path) also catches your own shell, tool servers and editor
   helpers, which must never be stopped: match work processes by command name. When the list is
   right, run it again without `--dry-run`. Use `stop` (not `freeze`) for anything with a deadline.
   Never match other people's processes.
6. **tmux CLI lanes.** If the agent-lanes plugin is installed, pause its lanes with that plugin's
   instructions and keep the resume command it prints. Otherwise skip this step.
7. **Verify.** Re-run the step 5 command with `--dry-run`: 0 processes, 0 containers. Re-check
   subagents and sessions: each idle or finished. Report anything still alive by name.
8. **Record.** Resolve the checkpoint directory with
   `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/checkpoint_dir.py" --ensure` and write
   `<dir>/paused/pause-all.md` with: the pause manifest dir, one line per session or workstream
   (state and next step), the lane resume command if any, and the resume steps below.
9. **Tell the user**, in three or four lines: what is paused, what did not answer, and whether it is
   safe to restart.

## Resume (after the restart)

1. Read `<dir>/paused/pause-all.md`. Run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/resume_work.py" --dry-run latest`,
   check the plan, then run it without `--dry-run` to relaunch the stopped processes. Resume lanes
   with the recorded command if agent-lanes is installed.
2. Re-create the scheduled jobs from the saved JSON (`CronCreate`, if available).
3. For subagents that survived, send their saved resume message (if a messaging tool is available).
   Sessions that ended with the restart start again from their handoff file; do not trust a
   half-finished step.
4. Verify progress with two independent signals (output growing plus new commits, files or CPU
   time) before saying anything is running.
