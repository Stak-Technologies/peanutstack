---
name: clean-session
description: >-
  Decide whether the current session's work is finished and, only if it is, remove the git worktrees
  and local + remote branches this session created, then archive the session (or say to archive it by
  hand). Use when the user says "clean-session", "clean up this session", "is this work finished, clean
  up", "remove the worktrees and branches and archive", or "wrap this session up". If the work is not
  finished it deletes nothing and reports exactly what is outstanding.
---

# clean-session

One pass: verify finished, then clean up, then archive. Verification is the gate: never delete on a guess.

## 1. Inventory what this session created
From the conversation, and `git worktree list` / `git branch` in each repo it touched, list every repo,
worktree path, branch (local and remote) and pull request this session created or used. Include worktrees
made with `git worktree add` or by the harness (for example under `.claude/worktrees/`). Never include the
main checkout, or branches and worktrees this session did not create or use.

## 2. Is it finished? (every item must hold, per branch)
- Every pull request for the branch is **MERGED** (`gh pr view <n> --json state,mergedAt`). A PR that was
  closed without merging is "abandoned": ask the user before deleting anything of it.
- No branch holds work without a merged PR: `git log origin/<base>..<branch>` is empty, or
  `gh pr list --head <branch> --state all --json state,headRefOid` shows a merged PR whose head is the
  branch tip.
- The worktree is clean: `git -C <worktree> status --porcelain` is empty. Uncommitted, or untracked files
  that matter, mean **not finished**: list them and stop.
- No unpushed commits: `git -C <worktree> log @{u}..` is empty.
- Nothing pending in the conversation: no open ask from the user, no follow-up they said to do here, no
  background job, server or tmux session this session started that is still running (stop only what this
  session started).
- If any item fails: delete NOTHING, report the failing items in one short list, and stop.

Without `gh` (not installed or not signed in) the merged-PR checks cannot run: say so, and count a branch
as finished only if its tip is an ancestor of the remote base branch (`git merge-base --is-ancestor
<branch> origin/<base>`).

## 3. Clean up (only when step 2 passed)
For each worktree and branch from step 1, in order:
1. Move out of the worktree first (your working folder must be the main checkout).
2. `git worktree remove <path>` (no `--force`; if git refuses, the tree is dirty: stop and report).
3. `git branch -d <branch>` (safe delete). If git refuses because the branch was squash-merged, confirm
   the PR is MERGED, then use `-D`.
4. Remote: `git push origin --delete <branch>`, only if it still exists (`git ls-remote --heads origin
   <branch>`); the host may already have deleted it.
5. `git worktree prune` and `git fetch --prune`.

Never touch: the main checkout, the user's own uncommitted edits, the repo's integration branches (such
as `main`), or branches this session did not create.

For a second, independent check of a worktree before removing it, the `worktree-prune-audit` skill in
this plugin can scan the repo; its `remove` step proves each worktree again before deleting.

## 4. Archive
If a tool to archive the current session is available (the Claude desktop app has one; in a deferred-tool
list it is named like `archive_session`), call it for this session, last: archiving ends the
conversation surface. If no such tool is available, print: "Cleanup done. Archive this session manually."

## 5. Report (3 lines at most)
What was removed (worktrees, local and remote branches), what was left and why, and whether the session
was archived or needs archiving by hand.
