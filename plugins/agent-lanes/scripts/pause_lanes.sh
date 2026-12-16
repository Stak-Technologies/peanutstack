#!/bin/bash
# pause_lanes.sh: pause every live CLI lane at a safe point. Each lane is told to stop starting work,
# release its locks, commit work in progress, write a checkpoint to LANE_CHECKPOINT_DIR/<name>.md
# (default LANES_HOME/checkpoints) and stop. A manifest LANES_HOME/pause/PAUSE-<utc>.json records every
# lane for resume_lanes.sh, and a <name>.paused sentinel beside each lane's log keeps its monitors from
# nudging or notifying while it is paused.
#
#   pause_lanes.sh [--filter <tmux-prefix>] [--wait <secs>] [--dry-run] [--force]
#     --force  type the order even when a lane's input box holds typed text (the order is appended to it)
#
# Exit 0 when every lane got the order, or there was no lane to pause; 1 when some lane did not get it.
set -u
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)
LANES_HOME="${LANES_HOME:-${XDG_STATE_HOME:-$HOME/.local/state}/agent-lanes}"
export LANES_HOME
CHECKPOINTS="${LANE_CHECKPOINT_DIR:-$LANES_HOME/checkpoints}"
POLL="${LANE_PAUSE_POLL_SECS:-10}"
FILTER=""; WAIT=0; DRY=0; FORCE=0
while [ $# -gt 0 ]; do
  case "$1" in
    --filter)  FILTER="${2-}"; shift ;;
    --wait)    WAIT="${2-0}"; shift ;;
    --dry-run) DRY=1 ;;
    --force)   FORCE=1 ;;
    -h|--help) sed -n '2,11p' "$0"; exit 0 ;;
    *) echo "pause_lanes.sh: unknown argument '$1'" >&2; exit 2 ;;
  esac
  shift
done
case "$WAIT" in *[!0-9]*|"") echo "pause_lanes.sh: --wait needs a number of seconds" >&2; exit 2 ;; esac

TS=$(date -u +%Y%m%dT%H%M%SZ); EPOCH=$(date +%s)
MAN="$LANES_HOME/pause/PAUSE-$TS.json"
if [ -n "$FILTER" ]; then LANES=$(python3 "$HERE/lanes.py" --filter "$FILTER"); else LANES=$(python3 "$HERE/lanes.py"); fi
if [ -z "$LANES" ]; then
  echo "No live tmux lanes found${FILTER:+ matching '$FILTER'}. Nothing to pause."
  exit 0
fi

order() {
  echo "PAUSE NOW (pause switch). 1) Start no new long-running work; let a step finish only if it takes under 2 minutes, otherwise stop only your own processes by PID, children first. 2) Release every lock you hold. 3) Commit work in progress by explicit path (no push). 4) Write your checkpoint to $CHECKPOINTS/$1.md: the exact next steps and every open question. 5) Stop every agent you lead and any monitors you armed. 6) Reply 'PAUSED $1 <sha>' to your orchestrator if you have one, then stop."
}

# 0 when the lane's input box holds text a person typed. Dim text after the prompt is the CLI's own
# suggestion, which typing replaces, so it does not count.
human_text() {
  local line body
  line=$(tmux capture-pane -p -e -t "=$1:" 2>/dev/null | grep '❯' | tail -1)
  [ -n "$line" ] || return 1
  body=${line#*❯}
  case "$body" in *$'\e[2m'*) return 1 ;; esac
  body=$(printf '%s' "$body" | perl -pe 's/\e\[[0-9;]*m//g; s/^\s+//; s/\x{c2}\x{a0}//g')
  [ -n "$body" ]
}

field() { python3 -c 'import json,sys; v=json.loads(sys.argv[1]).get(sys.argv[2]); print(v if v else "")' "$1" "$2"; }

FAILED=""; SENT=""; pending=""
while IFS= read -r row; do
  [ -n "$row" ] || continue
  name=$(field "$row" name)
  if [ "$FORCE" -eq 0 ] && human_text "$name"; then
    echo "SKIP $name: its input box holds typed text (send the order by hand, or use --force)"
    FAILED="$FAILED $name"
    continue
  fi
  if [ "$DRY" -eq 1 ]; then echo "DRY  $name: would send the pause order"; continue; fi
  if tmux send-keys -t "=$name:" -l -- "$(order "$name")" && sleep 1 && tmux send-keys -t "=$name:" Enter; then
    echo "SENT $name"
    SENT="$SENT $name"
    log=$(field "$row" log)
    sentinel_dir=$(dirname "${log:-$LANES_HOME/logs/$name.log}")
    mkdir -p "$sentinel_dir" && : > "$sentinel_dir/$name.paused"
  else
    echo "FAILED $name: tmux send-keys did not deliver the pause order"
    FAILED="$FAILED $name"
  fi
done <<EOF
$LANES
EOF

if [ "$DRY" -eq 1 ]; then echo "(dry run: no manifest written)"; exit 0; fi

mkdir -p "$(dirname "$MAN")"
printf '%s\n' "$LANES" | python3 -c '
import json, os, sys
ts, filt, man, failed = sys.argv[1], sys.argv[2], sys.argv[3], set(sys.argv[4].split())
lanes = [json.loads(l) for l in sys.stdin if l.strip()]
for lane in lanes:
    lane["delivered"] = lane["name"] not in failed
tmp = man + ".tmp"
with open(tmp, "w") as f:
    json.dump({"paused_at": ts, "filter": filt, "lanes": lanes}, f, indent=2)
os.replace(tmp, man)
' "$TS" "$FILTER" "$MAN" "$FAILED"
echo "Manifest: $MAN"
[ -n "$FAILED" ] && echo "WARNING: pause order NOT delivered to:$FAILED (marked delivered:false; --wait does not wait for them, resume skips them)"

if [ "$WAIT" -gt 0 ] && [ -n "$SENT" ]; then
  echo "Waiting up to ${WAIT}s for each lane's checkpoint (newer than this pause) and an idle CLI status..."
  end=$(( $(date +%s) + WAIT ))
  while [ "$(date +%s)" -lt "$end" ]; do
    pending=$(python3 - "$MAN" "$EPOCH" "$CHECKPOINTS" <<'PY'
import json, os, sys
manifest, since, folder = json.load(open(sys.argv[1])), int(sys.argv[2]), sys.argv[3]
out = []
for lane in manifest["lanes"]:
    if lane.get("delivered") is False:
        continue
    checkpoint = os.path.join(folder, lane["name"] + ".md")
    fresh = os.path.exists(checkpoint) and os.path.getmtime(checkpoint) >= since
    try:
        status = json.load(open(lane["registry"])).get("status")
    except (OSError, ValueError, KeyError):
        status = "gone"
    if not (fresh and status in ("idle", "gone")):
        out.append("%s(checkpoint=%s,status=%s)" % (lane["name"], "ok" if fresh else "no", status))
print(" ".join(out))
PY
)
    if [ -z "$pending" ]; then echo "ALL PAUSED: every lane checkpointed and idle."; break; fi
    echo "  pending: $pending"
    sleep "$POLL"
  done
  [ -n "$pending" ] && echo "NOT ALL PAUSED after ${WAIT}s: $pending"
fi
echo "Resume later with: $HERE/resume_lanes.sh --manifest $MAN   (--account <label>|default relaunches on that login)"
[ -z "$FAILED" ] || exit 1
exit 0
