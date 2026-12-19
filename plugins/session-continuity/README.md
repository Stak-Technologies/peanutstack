# session-continuity

Keep work alive across `/clear`, context compaction, a new session or a machine restart.

| Piece | What it does |
| --- | --- |
| `/checkpoint [name]` | Pauses this session's background work (optional), then writes a handoff file a fresh session can resume from. |
| `/checkpoint-resume [name]` | Reads that file, summarizes where things stand, and relaunches what was paused. |
| `summarize` skill | A short, plain-language briefing on the current session, or on one thing you name (`summarize the test results`). Read-only. |
| `/run-autonomously [task]` skill | Finishes a task while you are away: an advisor agent answers open questions, monitors restart stalled jobs. Steps that need your approval are left for you. |
| `pause-all` skill | Pauses work across the machine before a restart, and resumes it after. |
| `scripts/pause.sh`, `scripts/resume.sh` | Stop (or freeze) matching processes and containers, record a manifest, and replay it later. |
| PreCompact and SessionEnd hooks | Write a small git-state breadcrumb automatically before compaction and when a session ends. |

## Install

```bash
claude plugin marketplace add Stak-Technologies/peanutstack
claude plugin install session-continuity@peanutstack
```

Or try it from a local clone without installing: `claude --plugin-dir plugins/session-continuity`.

Requirements: Python 3.8+ and git. Optional: tmux (names checkpoints after the tmux session),
Docker (pausing containers), `lsof` (matching processes by working directory). Process pausing is
tested on macOS and Linux.

## Where files go

Everything lives in one directory: `$SESSION_CONTINUITY_DIR` if set, otherwise
`.claude/checkpoints` in your home directory.

```
<dir>/<name>.md                        curated checkpoints written by /checkpoint
<dir>/auto/<name>/<trigger>-<time>.md  automatic breadcrumbs (newest 20 kept per name)
<dir>/paused/<name>-<time>/            pause manifests (manifest.json, resume.sh, relaunch logs)
<dir>/paused/latest                    link to the newest manifest
```

The default directory sits outside your project, so Claude may ask before reading or writing there.
To keep checkpoints with the project instead, set `SESSION_CONTINUITY_DIR` to a folder inside it
(and add that folder to `.gitignore`).

The checkpoint name is the argument you pass, else the tmux session name (inside tmux only), else
the git repository's folder name, else the current folder's name. `/checkpoint` and
`/checkpoint-resume` resolve it the same way, so in the same project you can usually omit it.

## Typical use

```
/checkpoint                # before /clear, a break, or handing over
/clear
/checkpoint-resume         # in the same project: picks up the same name
```

The checkpoint file follows [templates/session_state.md](templates/session_state.md): current task,
what is done, what is in progress, next steps, open decisions, key files, context, and a restart kit
for anything a cleared session would lose.

## Pausing background work

`/checkpoint` and `pause-all` drive these scripts for you; you can also run them yourself.

```bash
# see what would be paused (always do this first)
bash scripts/pause.sh --name mywork --match 'pytest|vite' --dry-run
# stop it and write the manifest
bash scripts/pause.sh --name mywork --match 'pytest|vite' --notes 'halfway through the suite'
# later
bash scripts/resume.sh --dry-run latest
bash scripts/resume.sh latest
```

- `--match REGEX` (repeatable) matches the command line or the working directory.
  `--docker-match REGEX` matches container name, image, command or mount source.
- `--mode stop` (default) ends processes children first and relaunches each root process on resume
  with its exact arguments and working directory. Use it for anything with a deadline: a frozen
  test run wakes up with every timeout already blown. `--mode freeze` suspends and continues
  instead; use it for plain services.
- `--record-only` writes the manifest but stops nothing. `--dry-run` lists and writes nothing.
- Environment variables are never recorded, for processes or containers (they may hold secrets).
  Command lines are recorded in the manifest (mode 600) so a stopped process can be relaunched. An
  argument whose name looks like a secret (a token, password or key), an authorization header, or a
  URL with a password is masked in the output and in the manifest, and that process is listed for
  you to relaunch by hand. Masking goes by the argument's name: a secret passed as a bare value
  (after a short flag such as `-p`, or as user:password) is not recognised and is recorded as
  typed, so read the dry-run list before pausing. The manifest also records each process's working
  directory and each container's mounts and published ports. Start jobs that need secrets from a
  launcher script, so the relaunch is complete and no secret is on the command line.
- Subagents and scheduled jobs live inside a Claude session, so the session passes them in
  (`--agents-json`, `--cron-json`) and `resume.sh` prints the session-side steps to repeat them.
- Pausing needs a working `ps`. If `ps` cannot run (missing, or blocked by a sandbox), both scripts
  exit with code 3 and change nothing, rather than reporting "0 processes".
- It never matches the Claude app, its helpers, or its own parent processes. Pick patterns that
  match only your own work.

## Automatic breadcrumbs

The plugin's `hooks/hooks.json` runs `scripts/auto_checkpoint.py` on `PreCompact` and `SessionEnd`.
Each run records the working directory, the session id and transcript path (so you can find the
conversation again), then branch, HEAD, the count and list of dirty files and recent commits. It holds no
narrative (only the model can write that; use `/checkpoint`) and never touches curated checkpoints.
It always exits 0, so it cannot block compaction or exit. Set `SESSION_CONTINUITY_AUTO=0` to turn it
off.

## Optional integrations

- If the agent-lanes plugin from this marketplace is installed, `/checkpoint` and `pause-all` tell
  the model to pause and resume tmux CLI lanes with that plugin's own instructions. Without it, lane
  steps are skipped.
- Steps that use session tools (listing or messaging subagents, `CronList`/`CronCreate`, a
  pull-request status tool) run only when that tool is available; otherwise they are skipped or
  listed for you to do by hand.

## License

MIT
