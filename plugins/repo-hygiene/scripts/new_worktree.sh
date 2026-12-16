#!/usr/bin/env bash
#
# new_worktree.sh: create a git worktree and link its shared gitignored data to the main checkout
# (see link_worktree_ignored.sh for the .worktree-links manifest).
#
# Usage:
#   new_worktree.sh <main-checkout> <new-worktree-path> <branch> [<base-ref>]
#
# An existing branch is checked out; otherwise <branch> is created from <base-ref> (default: HEAD).
#
set -euo pipefail

CANON="${1:?usage: $0 <main-checkout> <new-worktree-path> <branch> [<base-ref>]}"
TARGET="${2:?new worktree path}"
BRANCH="${3:?branch name}"
BASE="${4:-}"
LINKER="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/link_worktree_ignored.sh"

if [[ -e "$TARGET" ]]; then echo "ERROR: $TARGET already exists" >&2; exit 2; fi

if git -C "$CANON" show-ref --verify --quiet "refs/heads/$BRANCH"; then
  git -C "$CANON" worktree add "$TARGET" "$BRANCH"
else
  git -C "$CANON" worktree add -b "$BRANCH" "$TARGET" ${BASE:+"$BASE"}
fi

bash "$LINKER" "$TARGET"

echo
echo "Worktree ready: $TARGET ($BRANCH). Shared data is linked to $CANON."
