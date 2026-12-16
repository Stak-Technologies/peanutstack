#!/bin/bash
# resume_lanes.sh: resume the lanes a pause_lanes.sh manifest recorded.
#   - lane's tmux session still alive: type the resume order into it.
#   - lane gone (killed, machine restarted): relaunch it with
#     lane.sh --resume <sessionId> in the same working directory.
# Either way the lane's <name>.paused sentinel is removed so its monitors watch it again.
#
#   resume_lanes.sh [--manifest <file>] [--filter <prefix>] [--account <label>|default] [--dry-run]
#
# Account for a relaunch, first match wins:
#   1. --account default   the CLI's default login for every lane, whatever each lane recorded
#   2. --account <label>   that account for every lane
#   3. the lane's recorded account (manifest `account`; "default" or empty means none)
#   4. nothing recorded    the CLI's default login, said out loud
# Optional per-lane manifest fields: `log` (lane.sh --log), `model` (--model), `monitors` (--monitors),
# `prompt` (sent instead of the generic resume order). A lane marked `delivered: false` was never paused
# and is skipped.
set -u
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)
LANES_HOME="${LANES_HOME:-${XDG_STATE_HOME:-$HOME/.local/state}/agent-lanes}"
export LANES_HOME
CHECKPOINTS="${LANE_CHECKPOINT_DIR:-$LANES_HOME/checkpoints}"
MAN=""; FILTER=""; ACCOUNT=""; DRY=0
while [ $# -gt 0 ]; do
  case "$1" in
    --manifest) MAN="${2-}"; shift ;;
    --filter)   FILTER="${2-}"; shift ;;
    --account)  ACCOUNT="${2-}"; shift ;;
    --dry-run)  DRY=1 ;;
    -h|--help)  sed -n '2,17p' "$0"; exit 0 ;;
    *) echo "resume_lanes.sh: unknown argument '$1'" >&2; exit 2 ;;
  esac
  shift
done
if [ -z "$MAN" ]; then
  MAN=$(ls -t "$LANES_HOME"/pause/PAUSE-*.json 2>/dev/null | head -1)
fi
if [ -z "$MAN" ] || [ ! -f "$MAN" ]; then
  echo "No pause manifest found."
  exit 1
fi
echo "Manifest: $MAN"

# Parsed into a variable first: a parse failure inside a pipe would vanish and read as "no lanes".
if ! rows=$(python3 - "$MAN" 2>&1 <<'PY'
import json, shlex, sys
try:
    lanes = json.load(open(sys.argv[1]))["lanes"]
except Exception as exc:  # noqa: BLE001
    print("%s: %s" % (type(exc).__name__, exc), file=sys.stderr)
    sys.exit(1)
for lane in lanes:
    fields = {k: str(lane.get(k) or "") for k in ("name", "sessionId", "cwd", "account", "model", "log", "prompt")}
    fields["monitors"] = "1" if lane.get("monitors") else ""
    fields["undelivered"] = "1" if lane.get("delivered") is False else ""
    print(" ".join("%s=%s" % (k, shlex.quote(v)) for k, v in fields.items()))
PY
); then
  echo "ERROR: manifest $MAN is not valid (bad JSON, or no 'lanes' list): $rows" >&2
  exit 1
fi

order() {
  echo "RESUME (pause lifted). Read your checkpoint $CHECKPOINTS/$1.md. Re-verify real state before acting (git status and log, every lock file you use, your running processes), resume the agents you lead, then continue from the checkpoint's next steps. Reply 'RESUMED $1' to your orchestrator if you have one."
}
clear_sentinel() {  # clear_sentinel <name> <log>
  local dir
  dir=$(dirname "${2:-$LANES_HOME/logs/$1.log}")
  rm -f "$dir/$1.paused"
}

PROMPT_FILES=()
cleanup() { [ ${#PROMPT_FILES[@]} -eq 0 ] || rm -f "${PROMPT_FILES[@]}"; }
trap cleanup EXIT
fail=0
while IFS= read -r line; do
  [ -n "$line" ] || continue
  name=""; sessionId=""; cwd=""; account=""; model=""; log=""; prompt=""; monitors=""; undelivered=""
  eval "$line"
  case "$name" in ""|*[!A-Za-z0-9_-]*) echo "SKIP '$name': not a valid lane name"; fail=1; continue ;; esac
  if [ -n "$FILTER" ]; then case "$name" in "$FILTER"*) ;; *) continue ;; esac; fi
  if [ -n "$undelivered" ]; then echo "SKIP $name: was never paused (the pause order was not delivered)"; continue; fi
  msg=${prompt:-$(order "$name")}
  if tmux has-session -t "=$name" 2>/dev/null; then
    if [ "$DRY" -eq 1 ]; then echo "DRY  $name: live, would type the resume order"; continue; fi
    if tmux send-keys -t "=$name:" -l -- "$msg" && sleep 1 && tmux send-keys -t "=$name:" Enter; then
      clear_sentinel "$name" "$log"
      echo "LIVE $name: resume order sent"
    else
      echo "LIVE $name: FAILED to send the resume order (tmux send-keys error)"
      fail=1
    fi
    continue
  fi
  _tmp="${TMPDIR:-/tmp}"; pf=$(mktemp "${_tmp%/}/resume-$name.XXXXXX"); PROMPT_FILES+=("$pf")
  printf '%s\n' "$msg" > "$pf"
  args=(--session "$name" --worktree "$cwd")
  # An empty sessionId must never become a bare --resume: lane.sh would read the next flag as its value.
  if [ -n "$sessionId" ]; then
    args+=(--resume "$sessionId")
  else
    echo "$name: no sessionId in the manifest, starting a FRESH session (no --resume)"
  fi
  args+=(--prompt-file "$pf")
  [ -n "$model" ] && args+=(--model "$model")
  [ -n "$log" ] && args+=(--log "$log")
  [ -n "$monitors" ] && args+=(--monitors)
  # "default" is lane.sh's word for "no --account given", never a label to pass on.
  if [ "$ACCOUNT" = default ]; then
    echo "$name: --account default, using the CLI's default login (recorded account: ${account:-none})"
  elif [ -n "$ACCOUNT" ]; then
    args+=(--account "$ACCOUNT")
  elif [ -n "$account" ] && [ "$account" != default ]; then
    args+=(--account "$account")
  elif [ "$account" = default ]; then
    echo "$name: recorded on the CLI's default login, relaunching on it"
  else
    echo "$name: no recorded account in the manifest, using the CLI's default login"
  fi
  echo "RELAUNCH $name via lane.sh ${args[*]}"
  [ "$DRY" -eq 1 ] && continue
  if "$HERE/lane.sh" "${args[@]}"; then
    clear_sentinel "$name" "$log"
  else
    echo "RELAUNCH $name: FAILED (lane.sh exit $?)"
    fail=1
  fi
done <<EOF
$rows
EOF
exit "$fail"
