# repo-hygiene

Housekeeping for people who keep many git worktrees and tmux sessions around.

| Skill | What it does |
| --- | --- |
| [worktree-prune-audit](skills/worktree-prune-audit/SKILL.md) | Scans every worktree of the repos you name and writes an HTML report: **prune** (proven safe to remove), **flag** (says what is not proven), **keep**. Deletes nothing unless you say so. |
| [tmux-prune-audit](skills/tmux-prune-audit/SKILL.md) | Classifies every tmux session as keep / prune / orphan / flag from CPU, log and checkpoint signals, and prints the kill commands in a safe order. Kills nothing. |
| [clean-session](skills/clean-session/SKILL.md) | Checks that the current session's work is merged and pushed, and only then removes its worktrees and branches and archives the session. |
| [worktree-links](skills/worktree-links/SKILL.md) | Symlinks a repo's ignored files (`.env`, notes, local settings) from each worktree to the main checkout, so removing a worktree never loses data. |

## Install

```
/plugin install repo-hygiene --marketplace Stak-Technologies/peanutstack
```

## Requirements

- `python3` 3.9+, `git` 2.38+, `bash`, `rsync`; `jq` for the `jsonperms` kind of worktree-links.
- `gh`, signed in, is optional: without it, a merged pull request cannot count as proof that a branch landed.
- `tmux` for the tmux audit.
- The **cleanup_scan engine** for the two audits (not needed by clean-session or worktree-links).

## Getting the engine

The audits run the scanner of the public cleanup-dashboard project; this plugin does no scanning of its
own. Clone it and point `CLEANUP_SCAN_PATH` at its `scanners` folder:

```
git clone https://github.com/Stak-Technologies/cleanup-dashboard
export CLEANUP_SCAN_PATH="$PWD/cleanup-dashboard/scanners"
```

Put the export in your shell profile, or in the `env` block of your Claude Code settings
(`~/.claude/settings.json`). A `cleanup_scan` package that is already importable (for example through
`PYTHONPATH`) also works. There is no default location. Check with:

```
python3 <plugin folder>/scripts/hygiene.py where
```

The scanner is MIT licensed. It also ships a Claude Code pane for the same scans; you do not need the pane
for this plugin.

## Quick start

Ask Claude to "audit the worktrees of ~/code/app" or "which tmux sessions can I kill". Or run the scripts
yourself (`<plugin>` is this plugin's folder):

```
python3 <plugin>/scripts/hygiene.py worktrees --repo ~/code/app --integration-branch main --out ~/hygiene
python3 <plugin>/scripts/render_audit.py ~/hygiene/audit.json ~/hygiene/audit.html
python3 <plugin>/scripts/hygiene.py tmux
```

`--integration-branch` names the branch (or branches, repeat the option) whose `origin/` copy counts as
upstream. Pass it explicitly: without it the engine falls back to its own default list, which may not match
your repo.

## Optional companions

- If the session-continuity plugin is installed, give the tmux audit its checkpoint folder
  (`--checkpoint-dir`), so a paused session with a checkpoint can be called prunable.
- If the agent-lanes plugin is installed, give the tmux audit its lane state folder and lane script
  (`--lane-state-dir`, `--lane-sh`) to add log-age and last-screen checks. Without either, those checks are
  skipped.

## Scripts

All in `scripts/`; usage is in each file's header (the Python ones also answer `--help`):

- `hygiene.py`: runs the engine (`where`, `worktrees`, `tmux`, `remove`, `find-repos`).
- `render_audit.py`: turns a worktree scan into the HTML report.
- `link_worktree_ignored.sh`, `new_worktree.sh`: worktree-links.

## License

MIT
