# Review checklist for worktree verdicts

Use this before trusting a large removal, or to look for flag rows that are actually safe. It is
read-only: every item is a command whose output you quote as evidence. A check that cannot run (missing
tool, network error) is never a pass.

## For a prune row: prove nothing is lost

1. **Commits are reachable from the remote, now.** `git -C <repo> fetch --prune origin`, then
   `git -C <repo> merge-base --is-ancestor <tip> origin/<integration branch>`. Do not trust a stale
   remote-tracking ref: compare it with `git ls-remote origin <branch>`.
2. **Squash or cherry-picked merges.** `git cherry origin/<branch> <tip>` ignores merge commits and
   whitespace, so a `-` on every line is not proof alone. Confirm with a merged pull request whose head is
   exactly `<tip>` (`gh pr list --state merged --head <branch> --json headRefOid`).
3. **Uncommitted and untracked files.** `git -C <worktree> status --porcelain --ignored -uall`. Every
   modified or untracked file must exist with the same content upstream (`git diff origin/<branch> --
   <path>` empty) or be regenerable build output.
4. **Ignored data.** For each ignored file that is not build output (`node_modules`, `.next`, `__pycache__`,
   `.venv`, caches), `cmp` it with the same path in the main checkout. Compare `.env`-style files by key
   names, never by printing values.
5. **Stashes and reflog-only commits.** `git stash list` is shared by all worktrees of a repo: check that no
   stash entry names this branch. Commits kept only by this worktree's reflog (amended or rebased away) are
   lost on removal: `git -C <worktree> reflog -20` and look for subjects that exist nowhere else.
6. **Something depends on it.** Symlinks from another worktree into this one (`find <other worktree>
   -maxdepth 2 -type l` and `readlink`), and processes whose working folder is inside it
   (`lsof -d cwd | grep <path>`).

## For a flag row: is it actually safe?

Promote nothing yourself: if a flag row passes every check above, say so with the command output, and let
the engine's `remove` step re-prove it (it refuses rows the scan did not mark prune, so the user must
resolve the flagged item by hand or in the cleanup-dashboard pane).

## Common reasons a row is flag

- The branch merged into another feature branch, not an integration branch.
- A squash merge of several commits with no merged pull request found (`gh` missing or signed out).
- A data file (fixtures, a local database, screenshots, notes) exists only in this worktree.
- Another worktree links into it.
- A process (a dev server, a test watcher, a tmux pane) is running inside it.
