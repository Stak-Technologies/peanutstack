---
name: worktree-links
description: >-
  Share a repo's gitignored local data (.env files, local notes, Claude Code settings.local.json)
  between its git worktrees by symlinking each worktree's copy to the main checkout, so edits are never
  stranded in a worktree and removing a worktree never destroys data. Use when the user wants to "create a
  worktree with my .env", "link the env files into this worktree", "stop copying .env into worktrees",
  or set up a new worktree that needs the main checkout's ignored files.
---

# worktree-links

Without this, each new worktree gets a copy of the ignored files, and edits made in a worktree are lost
when it is removed. With it, the data lives once, in the main checkout; every worktree holds symlinks;
removing a worktree removes only the links.

## Step 1: the manifest (once per repo)

Create `.worktree-links` in the main checkout (add it to `.gitignore` or commit it, as the user prefers),
one shared path per line: `<path relative to the repo root> <kind>`.

```
# shared ignored data
.env                          envfile
docs/notes                    dir
.claude/settings.local.json   jsonperms
```

| kind | what happens to a real copy found in the worktree |
|---|---|
| `envfile` | `KEY=value` lines whose key the main copy lacks are appended to the main copy (main values win) |
| `jsonperms` | `permissions.allow` entries are unioned into the main copy (needs `jq`) |
| `file` | copied to the main checkout only if the main checkout has none |
| `dir` | files only the worktree has are copied in; files that differ are backed up, the main copy wins |

Never list build or dependency folders (`node_modules`, `.next`, `.venv`, `build`, caches): they must stay
per worktree. Some dev servers refuse a symlinked `node_modules`.

## Step 2a: a new worktree

```
bash ${CLAUDE_PLUGIN_ROOT}/scripts/new_worktree.sh <main checkout> <new worktree path> <branch> [<base ref>]
```

Checks out `<branch>` if it exists, else creates it from `<base ref>` (default `HEAD`), then links.

## Step 2b: an existing worktree

```
bash ${CLAUDE_PLUGIN_ROOT}/scripts/link_worktree_ignored.sh <worktree> --dry-run   # preview, changes nothing
bash ${CLAUDE_PLUGIN_ROOT}/scripts/link_worktree_ignored.sh <worktree>
```

Options: `--manifest FILE` (another manifest), `--backup-dir DIR` (default: `.worktree-link-backups/`
beside the main checkout). Every real file it replaces is backed up first, under
`<backup dir>/<timestamp>/<worktree name>/`. Running it again is safe: correct links are left alone,
wrong ones are repointed. Run with `--dry-run` first and show the user the plan before changing anything.

## Notes
- A shared `.env` means every worktree sees the same values. A value that must differ per worktree does not
  belong in a shared file.
- The main checkout is found from the worktree's git metadata (the first entry of `git worktree list`).
- Exit status is 2 for usage errors (no manifest, not a worktree) and 1 if a path was skipped (unknown kind,
  `jq` missing for `jsonperms`).
