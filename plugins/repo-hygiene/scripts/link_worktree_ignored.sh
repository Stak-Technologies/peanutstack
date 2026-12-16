#!/usr/bin/env bash
#
# link_worktree_ignored.sh: share a repo's gitignored local data (.env files, notes, local settings)
# between its worktrees with symlinks into the main checkout, so the data lives once and removing a
# worktree removes only a link.
#
# Usage:
#   link_worktree_ignored.sh <worktree> [--dry-run] [--manifest FILE] [--backup-dir DIR]
#
# The main checkout is found from the worktree's git metadata. The shared paths are read from
# FILE (default: <main checkout>/.worktree-links), one "<relative path> <kind>" per line, # for
# comments. Kinds:
#   envfile    KEY=value file: keys only the worktree has are appended to the main copy
#   jsonperms  Claude Code settings.local.json: permissions.allow entries are unioned in (needs jq)
#   file       any file: copied to the main checkout only if the main checkout lacks it
#   dir        any folder: files only the worktree has are copied in; differing files are backed up
#
# Per shared path: a correct link is left alone; a wrong link is repointed; a real file or folder
# has its unique content merged into the main copy, is backed up, removed, and replaced by a link.
# The main copy always wins a conflict. Backups go to DIR/<timestamp>/<worktree name>/<path>
# (default DIR: <parent of the main checkout>/.worktree-link-backups).
#
set -uo pipefail

DRY_RUN=0
TARGET=""
MANIFEST=""
BACKUP_ROOT=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run) DRY_RUN=1 ;;
    --manifest) MANIFEST="${2:?--manifest needs a file}"; shift ;;
    --backup-dir) BACKUP_ROOT="${2:?--backup-dir needs a folder}"; shift ;;
    -*) echo "unknown option: $1" >&2; exit 2 ;;
    *) TARGET="$1" ;;
  esac
  shift
done
if [[ -z "$TARGET" ]]; then
  echo "usage: $0 <worktree> [--dry-run] [--manifest FILE] [--backup-dir DIR]" >&2
  exit 2
fi
if [[ ! -d "$TARGET" ]]; then echo "ERROR: worktree not found: $TARGET" >&2; exit 2; fi
TARGET="$(cd "$TARGET" && pwd -P)"

COMMON="$(git -C "$TARGET" rev-parse --path-format=absolute --git-common-dir 2>/dev/null)" || {
  echo "ERROR: $TARGET is not inside a git repository" >&2; exit 2; }
CANON="$(git -C "$TARGET" worktree list --porcelain | sed -n '1s/^worktree //p')"
CANON="$(cd "$CANON" && pwd -P)"
if [[ "$TARGET" == "$CANON" ]]; then echo "noop: $TARGET is the main checkout"; exit 0; fi

MANIFEST="${MANIFEST:-$CANON/.worktree-links}"
if [[ ! -f "$MANIFEST" ]]; then
  echo "ERROR: no manifest at $MANIFEST. Create .worktree-links in the main checkout with one" >&2
  echo "       '<relative path> <envfile|jsonperms|file|dir>' per line, or pass --manifest FILE." >&2
  exit 2
fi

TARGET_NAME="$(basename "$TARGET")"
BACKUP_DIR="${BACKUP_ROOT:-$(dirname "$CANON")/.worktree-link-backups}/$(date +%Y%m%d-%H%M%S)/$TARGET_NAME"

run() { if [[ "$DRY_RUN" == 1 ]]; then echo "  DRY: $*"; else "$@"; fi; }

backup() { # backup <abs-path> <relpath>
  run mkdir -p "$(dirname "$BACKUP_DIR/$2")"
  run cp -a "$1" "$BACKUP_DIR/$2"
}

union_env() { # union_env <main-env> <worktree-env>: append keys only the worktree has
  local main="$1" wt="$2" added=0 line key
  while IFS= read -r line || [[ -n "$line" ]]; do
    [[ "$line" =~ ^[A-Za-z_][A-Za-z0-9_]*= ]] || continue
    key="${line%%=*}"
    if ! grep -q "^${key}=" "$main" 2>/dev/null; then
      if [[ "$DRY_RUN" == 1 ]]; then echo "  DRY: append $key to $main"; else printf '%s\n' "$line" >> "$main"; fi
      added=$((added+1))
    fi
  done < "$wt"
  echo "    union_env: $added key(s) from the worktree added to the main copy"
}

union_jsonperms() { # union_jsonperms <main-json> <worktree-json>
  local main="$1" wt="$2" tmp
  if ! command -v jq >/dev/null 2>&1; then
    echo "    union_jsonperms: jq not found; leaving the main copy unchanged" >&2
    return 1
  fi
  if [[ "$DRY_RUN" == 1 ]]; then
    echo "  DRY: union $(jq -s '(((.[1].permissions.allow) // []) - ((.[0].permissions.allow) // [])) | length' "$main" "$wt") permission(s) into $main"
    return 0
  fi
  tmp="$(mktemp)"
  if jq -s '.[0].permissions.allow = (((.[0].permissions.allow) // []) + (((.[1].permissions.allow) // []) - ((.[0].permissions.allow) // []))) | .[0]' \
        "$main" "$wt" > "$tmp" && jq -e . "$tmp" >/dev/null; then
    mv "$tmp" "$main"
    echo "    union_jsonperms: permissions merged into the main copy"
  else
    rm -f "$tmp"
    echo "    union_jsonperms: merge failed; leaving the main copy unchanged" >&2
    return 1
  fi
}

echo "== linking $TARGET_NAME -> main checkout $CANON (dry_run=$DRY_RUN) =="
status=0
while read -r rel kind _; do
  [[ -z "${rel:-}" || "$rel" == \#* ]] && continue
  case "$kind" in envfile|jsonperms|file|dir) ;; *) echo "  skip  $rel (unknown kind '$kind')" >&2; status=1; continue ;; esac
  src="$CANON/$rel"; dst="$TARGET/$rel"

  if [[ -L "$dst" ]]; then
    if [[ "$(readlink "$dst")" == "$src" ]]; then echo "  ok    $rel (already linked)"; continue; fi
    echo "  fix   $rel (link points elsewhere; repointing)"
    run rm "$dst"
  elif [[ -e "$dst" ]]; then
    case "$kind" in
      envfile|jsonperms|file)
        if [[ ! -e "$src" ]]; then
          run mkdir -p "$(dirname "$src")"; run cp -a "$dst" "$src"
        elif [[ "$kind" == envfile ]]; then
          union_env "$src" "$dst"
        elif [[ "$kind" == jsonperms ]]; then
          union_jsonperms "$src" "$dst" || { status=1; continue; }
        fi
        backup "$dst" "$rel"
        ;;
      dir)
        run mkdir -p "$src"
        while IFS= read -r f; do
          [[ -z "$f" || "$f" == */ ]] && continue
          if ! cmp -s "$dst/$f" "$src/$f"; then backup "$dst/$f" "$rel/$f"; fi
        done < <(rsync -rn --out-format='%n' --existing "$dst/" "$src/")
        run rsync -a --ignore-existing "$dst/" "$src/"
        ;;
    esac
    run rm -rf "$dst"
  fi

  if [[ -e "$src" ]]; then
    run mkdir -p "$(dirname "$dst")"
    run ln -s "$src" "$dst"
    echo "  link  $rel -> $src"
  else
    echo "  skip  $rel (the main checkout has no copy)"
  fi
done < "$MANIFEST"

echo "== done $TARGET_NAME (backups, if any: $BACKUP_DIR) =="
exit "$status"
