---
name: worktree-prune-audit
description: >-
  Audit every git worktree of one or more repos and produce a reviewable prune / flag / keep report
  (an HTML page with per-row notes and a removal script), using the public cleanup-dashboard scan
  engine. Never deletes anything on its own. Use when the user asks to "clean up worktrees", "prune old
  worktrees", "audit the worktrees", "which worktrees can I remove", or what housekeeping is left after
  a branch merged.
---

# Worktree prune audit

Every worktree of the repos the user names gets one verdict:

- **prune**: proven safe to remove. Every commit is upstream, nothing uncommitted or unique is in it, and
  nothing is running inside it.
- **flag**: something is not proven. The row says exactly what (a commit, a file, a process).
- **keep**: in use or recent (an open pull request, recent commits). Leave it alone.

The scanning and the proof are done by `cleanup_scan`, the engine of the public cleanup-dashboard project.
This skill only runs it, adds your plain-language reading of each row, and renders the report. It never
runs `git worktree remove`, `git branch -d/-D`, or any `gh pr` write on its own.

## Step 0: the engine

Run `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/hygiene.py where`. If it prints an engine folder, go on. If it
exits 2, tell the user what it printed and how to get the engine (once):

```
git clone https://github.com/Stak-Technologies/cleanup-dashboard
export CLEANUP_SCAN_PATH=/path/to/cleanup-dashboard/scanners
```

Needs `python3` 3.9+ and `git` 2.38+. `gh` (signed in) is optional: without it, merged pull requests
cannot count as proof, and the report must say so.

## Step 1: scan (read-only, safe without asking)

Ask which repos to scan if the user did not say (paths to each repo's main checkout). To find candidates:
`python3 ${CLAUDE_PLUGIN_ROOT}/scripts/hygiene.py find-repos --root <folder>` lists repos under a folder
that have two or more worktrees.

```
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/hygiene.py worktrees --repo <repo> [--repo <repo> ...] \
    --integration-branch <branch> --out <scratch folder>
```

`--integration-branch` names the branches whose `origin/` copy counts as upstream (repeatable). Always pass
it: ask the user, or read the repo's default branch with
`git -C <repo> symbolic-ref --short refs/remotes/origin/HEAD` (drop the `origin/` prefix). Without it the
engine uses its own default list, which may not match the repo. The scan can take minutes on big repos (it measures folder sizes and
compares files): run it in the background if your harness allows. Progress is in
`<out>/worktrees.progress.json` (`n` of `m` steps); call it stuck only if `n` stops moving. Pick an `--out`
folder the user can find (the report is written there too).

It prints the counts, the path of `audit.json`, and any repo problem (no upstream branch, `gh`
unavailable). Each row in `audit.json` has `audit_verdict` and `audit_evidence`: the engine's verdict,
except that a row is prune only when the engine's strict delete proof (`facts.proof`) also passed.
`--summaries` lets the engine write a one-sentence summary per worktree with a model call (uses tokens);
by default it is off and you write the sentences in step 3.

## Step 2: judgment the scan cannot make

Read [references/review-checklist.md](references/review-checklist.md) and apply it to every flag row and,
before a large removal, to the prune rows. In particular:

- A branch whose pull request merged into some other branch (not an integration branch) is preserved only
  while that other branch is alive: say which worktree or remote branch carries it, or keep it flag.
- The same branch name in two repos is one piece of work split across repos: if one side is prune and the
  other is not, say so on both rows.
- A detached worktree that is an old snapshot of another live branch is not "unique work": say that plainly
  instead of listing its commits.

You may move a row from prune to flag or keep, never the other way: only the engine's proof makes a prune.

## Step 3: one sentence per row

For each worktree, read its last commit (`facts.last_commit`) and, if needed, `git -C <path> log --oneline
-8`, and write ONE plain-language sentence saying what the branch built or fixed. If it has nothing of its
own (merges only), say so.

Put your sentences and any verdict changes in an overrides JSON keyed by worktree folder name:

```json
{"app-login-fix": {"work": "Fixed the login redirect loop.", "verdict": "flag",
                   "evidence": "PR merged into a feature branch that no longer exists."}}
```

## Step 4: render the report

```
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/render_audit.py <out>/audit.json <out>/audit.html --overrides <overrides.json>
```

The page has a row per worktree, a notes box per row (kept in the browser), a live "disk freed" meter, and
buttons that build the removal script from the checked prune rows or export the notes. If your harness can
publish an HTML page (an Artifact tool, for example), publish it; otherwise give the user the file path
to open in a browser.

## Step 5: removal (only on the user's explicit yes)

Preferred: let the engine prove each row again and delete it:

```
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/hygiene.py remove --out <out> --id <worktree path> [--id ...]
```

It accepts only rows whose `audit_verdict` is prune. The engine proves each one again from scratch after a
fresh fetch, skips it if anything changed while it was checking, never deletes the folder you are working
in, deletes the branch only if it has not moved, and prints `REMOVED` or `SKIPPED <reason>` per row. Every delete is logged by the engine (its recovery
log is under the engine's state folder; `--state <folder>` chooses another).

Alternatively the user runs the removal script from the page themselves. It uses plain `git worktree
remove` (which refuses a dirty tree) and `git branch -d` (which refuses an unmerged branch).

## Reporting back

Give the headline counts and the disk space freed by removing every prune row (overall and per repo),
then the findings that needed judgment in step 2: a split cross-repo branch, a branch merged only into a
dead branch, a repo where `gh` was unavailable. Those are the reason to run this as a skill rather than a
shell alias.
