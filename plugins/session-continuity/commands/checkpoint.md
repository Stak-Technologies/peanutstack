---
description: Write or overwrite a session checkpoint file that a fresh session can resume from
argument-hint: "[name]"
---
# /checkpoint

A checkpoint is a handoff note to a future session (or to yourself after `/clear`): what the work is,
exactly where it stands, and how to pick it up again. It must be specific enough that a fresh session
can continue without re-deriving anything.

## 1. Resolve the name and the file

Run:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/checkpoint_dir.py" --ensure --name "$ARGUMENTS"
```

It prints JSON with `dir`, `name`, `name_source` and `file`. The name is the argument if one was
given, else the tmux session name (only inside tmux), else the git repo name, else the directory
name. The directory is `$SESSION_CONTINUITY_DIR` if set, otherwise `.claude/checkpoints` in the home
directory. Tell the user which name you resolved and how (`name_source`), and the file path.

## 2. Pause background work first (unless the user says to keep it running)

A checkpoint taken while work is still running goes stale as soon as it is written: files change
under it. Before writing the file:

1. **Inventory (read-only).** List what this session started and is still running:
   - subagents (if a tool that lists running agents is available),
   - scheduled jobs (`CronList`, if available),
   - background processes: `ps` filtered to this session's working directories and scratch dirs;
     confirm ownership by each process's working directory (`lsof -a -p <pid> -d cwd`),
   - containers (`docker ps`, if Docker is installed).
   Leave anything another session or person started alone, and list it as "not mine, left running".
2. **Subagents** (if any and if you can message them): ask each to commit work in progress, stop the
   processes it started (children first), write a handoff with a section `## PAUSED - exact resume
   steps`, and end its turn. Save `[{"id", "state", "resume_message"}]` to a temp JSON file, where
   `resume_message` is what to send it on resume.
3. **Scheduled jobs** (if any): save them as `[{"cron", "prompt", "recurring"}]` to a temp JSON file,
   then delete each one (they do not survive a cleared session; resume re-creates them).
4. **Processes and containers.** Always dry-run first and read the list: a broad pattern (a whole
   working directory) can also match your own shell, editor helpers or tool servers.

   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/pause_work.py" --name <NAME> --match '<regex>' [--match ...] \
     [--docker-match '<regex>'] [--mode stop|freeze] [--agents-json <f>] [--cron-json <f>] \
     --notes '<state in one paragraph>' --dry-run
   ```

   Then run it again without `--dry-run`. `stop` (the default) ends the processes and relaunches
   them on resume; use it for anything with a deadline (test runs, builds, `timeout` wrappers).
   `freeze` suspends and later continues them; use it only for plain services. Environment variables
   are never recorded (they may hold secrets), and a process whose command line holds an argument
   named like a secret is recorded masked and left for manual relaunch, so start such a process from a
   launcher script. Masking goes by the argument's name: if the dry-run list still shows a secret (a
   bare value after a short flag, or user:password), tell the user and leave that process out of the
   pattern. To add a cleanup step that runs before a relaunch, add a `pre` shell command to that
   process in the written `manifest.json`.
5. **Verify.** Re-run the same `pause_work.py` command with `--dry-run`: it must list 0 processes and 0
   containers. Report anything still alive; do not claim it is paused. If the script exits with code
   3, it could not read the process list at all (no `ps`, or a sandbox blocks it): nothing was
   paused, so say that and list the processes for the user to stop by hand.

If the user wants everything kept running, run step 4 with `--record-only` instead: it writes the
manifest (so resume information exists) and stops nothing.

If the agent-lanes plugin is installed and this session runs tmux CLI lanes, pause them with that
plugin's own instructions and record each lane's resume command in the restart kit below.

## 3. Write the checkpoint file

Create or overwrite the `file` from step 1 using the structure of the template at
`${CLAUDE_PLUGIN_ROOT}/templates/session_state.md`. Fill the header from git in the current working
directory (and any other repo or worktree the work touches):

- `Directory:` the current working directory
- `Git branch:` `git branch --show-current`
- `## Modified files (uncommitted)`: `git status --short` (mention relevant changes that are
  gitignored and so do not show)
- `## Recent git log`: `git log --oneline -5`

Then fill every narrative section specifically: exact file paths, function names, line numbers, what
works and what is broken, and Next Steps concrete enough to execute without re-deriving anything.
Do not summarize vaguely.

**Restart kit.** Assume the next step is a `/clear` or a new session. For everything that a cleared
session would lose, write the literal restart action:
- paused processes and containers: the manifest dir and
  `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/resume_work.py" <dir>`,
- subagents: name or id, plus the message to send or the brief to re-spawn from,
- scheduled jobs: the exact prompt and schedule to re-create,
- held locks: who holds them and how to release them,
- questions waiting on the user.
The first line of the restart kit says who resumes, in what order, and what to check first.

## 4. Show it

After writing the file, print its full contents so the user can check it.
