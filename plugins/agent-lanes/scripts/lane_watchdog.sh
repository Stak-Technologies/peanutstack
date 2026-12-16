#!/bin/bash
# lane_watchdog.sh: an independent backup monitor for one CLI lane. It shares no code with atm.py (other
# language, other signals) and also checks that atm.py itself is alive, so a dead monitor does not go
# unnoticed.
#
#   lane_watchdog.sh <tmux-session> <lane-log> <atm-log>
#   lane_watchdog.sh --check-prompt <tmux-session>    exit 0 if a prompt or menu is on that pane
#
# Each tick: notice a pause sentinel; stop when the lane's tmux session is gone; measure lane-log growth;
# check the pane for an authentication failure or usage limit; nudge an idle lane (never one showing a
# prompt or a usage limit); check atm.py. It notifies (lanes_common.py notify, NOTIFY_COMMAND) only when
# a person has to act: an AUTH-FAIL episode, and a lane still idle after its nudges ran out. Everything
# else is logged to stdout.
#
# Env: LANES_HOME, NOTIFY_COMMAND, LANE_WATCHDOG_INTERVAL (120), LANE_STALL_SECS (900),
# LANE_CRED_IDLE_SECS (300), LANE_ATM_STALE_SECS (300), LANE_NOTIFY_COOLDOWN (1800), LANE_NUDGE_MAX (3),
# LANE_NUDGE_TEXT, LANE_NUDGE_PAUSE_SECS (5).
set -u
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)
LANE_SH="$HERE/lane.sh"
COMMON="$HERE/lanes_common.py"

# A prompt or menu on the pane: any keystroke answers it, and Enter picks the highlighted choice. Same
# signatures as atm.py's, kept as a separate copy because this watchdog shares no code with atm.py. An
# unreadable pane counts as a prompt: when in doubt, do not type.
PROMPT_ERE='Do you want to (proceed|make this edit|create|run)|1\.[[:space:]]*Yes|2\.[[:space:]]*(No|Yes, and don)|Allow .* to (run|edit|write|read)|requests? permission|Press .*(y/n|to continue)|\[y/N\]|Is this a project you (created|trust)|I trust this folder|Enter to confirm|❯[[:space:]]*(Yes|No)|Enter to select|↑/↓ to navigate|Esc to cancel'
prompt_on_pane() {
  local pane
  pane=$(tmux capture-pane -p -t "=$SESSION:" 2>/dev/null) || return 0
  printf '%s' "$pane" | tail -c 4000 | grep -qiE "$PROMPT_ERE"
}

if [ "${1:-}" = --check-prompt ]; then
  SESSION="${2:?usage: lane_watchdog.sh --check-prompt <tmux-session>}"
  prompt_on_pane
  exit $?
fi

SESSION="${1:?usage: lane_watchdog.sh <tmux-session> <lane-log> <atm-log>}"
LANE_LOG="${2:?lane log}"
ATM_LOG="${3:?atm log}"
LANES_HOME="${LANES_HOME:-${XDG_STATE_HOME:-$HOME/.local/state}/agent-lanes}"
export LANES_HOME
INTERVAL="${LANE_WATCHDOG_INTERVAL:-120}"
STALL_SECS="${LANE_STALL_SECS:-900}"
CRED_IDLE_SECS="${LANE_CRED_IDLE_SECS:-300}"
ATM_STALE_SECS="${LANE_ATM_STALE_SECS:-300}"
COOLDOWN="${LANE_NOTIFY_COOLDOWN:-1800}"
NUDGE_MAX="${LANE_NUDGE_MAX:-3}"
NUDGE_TEXT="${LANE_NUDGE_TEXT:-Continue. You stopped with work open. Finish the open tasks, decide ordinary questions yourself, and do not end your turn between tasks.}"
NUDGE_PAUSE="${LANE_NUDGE_PAUSE_SECS:-5}"
PAUSE_DIR="$(dirname "$LANE_LOG")"
STATE_DIR="$LANES_HOME/watchdog/$SESSION"
mkdir -p "$STATE_DIR"
HEARTBEAT="$STATE_DIR/heartbeat"

log() { echo "[$(date '+%H:%M:%S')] $*"; }
size() { if [ -f "$1" ]; then wc -c < "$1" | tr -d ' '; else echo 0; fi; }
mtime_age() {
  local m
  m=$(perl -e 'my @s = stat($ARGV[0]); print @s ? $s[9] : ""' "$1" 2>/dev/null)
  if [ -n "$m" ]; then echo $(( $(date +%s) - m )); else echo 999999; fi
}
paused_by() {
  local f
  for f in PAUSE PAUSED.md STOP "$SESSION.paused"; do [ -e "$PAUSE_DIR/$f" ] && { echo "$f"; return; }; done
}

notify() {  # notify <key> <message>: at most once per COOLDOWN per key; a failing notifier is only logged
  local key="$1" msg="$2" now last f
  now=$(date +%s); f="$STATE_DIR/last-$key"
  last=$(cat "$f" 2>/dev/null || echo 0)
  if [ $(( now - last )) -lt "$COOLDOWN" ]; then log "SUPPRESSED($key): $msg"; return; fi
  echo "$now" > "$f"
  if python3 "$COMMON" notify --source watchdog --session "$SESSION" "$msg" >/dev/null 2>&1; then
    log "NOTIFIED($key): $msg"
  else
    log "NOTIFY-FAILED($key): $msg"
  fi
}

log "START watchdog session=$SESSION interval=${INTERVAL}s stall=${STALL_SECS}s"
prev_lane=$(size "$LANE_LOG"); last_lane_change=$(date +%s)
cred_unavail_said=""; pause_said=""; prompt_said=""

while true; do
  date +%s > "$HEARTBEAT"

  # Paused on purpose: no nudges, no notifications.
  pause=$(paused_by)
  if [ -n "$pause" ]; then
    if ! tmux has-session -t "=$SESSION" 2>/dev/null; then log "session gone while paused; exiting"; exit 0; fi
    [ -z "$pause_said" ] && log "PAUSED ('$pause' beside the lane log): no nudges, no notifications"
    pause_said=1
    rm -f "$STATE_DIR/nudges" "$STATE_DIR/stall-notified"
    prev_lane=$(size "$LANE_LOG"); last_lane_change=$(date +%s)
    sleep "$INTERVAL"; continue
  fi
  [ -n "$pause_said" ] && log "UNPAUSED: watching again"
  pause_said=""

  if ! tmux has-session -t "=$SESSION" 2>/dev/null; then
    # One negative is not proof: without a tmux binary this is an environment fault, not a lane death.
    if ! command -v tmux >/dev/null 2>&1; then
      log "WATCHDOG BLIND: cannot run tmux; not a lane death"
      sleep "$INTERVAL"; continue
    fi
    log "LANE GONE: tmux session '$SESSION' no longer exists. Work may be uncommitted or unpushed."
    exit 0
  fi

  # Lane-log growth, measured first: the credential check below uses the idle time.
  cur_lane=$(size "$LANE_LOG"); now=$(date +%s)
  if [ "$cur_lane" != "$prev_lane" ]; then last_lane_change=$now; prev_lane=$cur_lane; fi
  idle=$(( now - last_lane_change ))

  # Credential and usage check with lane.sh's classifiers. Plain `classify` must say AUTH-FAIL or
  # USAGE-LIMIT and one more view must agree: the error is the lane's last ⏺/⚠ block, or classify-live
  # sees it live, or (only once the lane has been idle past CRED_IDLE_SECS) it is among the last 3
  # blocks. Otherwise it is older scrollback on a working lane (HISTORY-<class>) and nothing happens.
  cred_state=UNAVAILABLE; cred_why=""
  if [ ! -x "$LANE_SH" ]; then
    cred_why="lane.sh not executable at $LANE_SH"
  elif ! pane_txt=$(tmux capture-pane -p -t "=$SESSION:" 2>/dev/null); then
    cred_why="capture-pane failed for =$SESSION:"
  else
    cred_state=$(printf '%s\n' "$pane_txt" | "$LANE_SH" classify 2>/dev/null)
    case "$cred_state" in
      AUTH-FAIL|USAGE-LIMIT)
        live_agrees=0; recent_agrees=0
        [ "$(printf '%s\n' "$pane_txt" | "$LANE_SH" classify-live 2>/dev/null)" = "$cred_state" ] && live_agrees=1
        if [ "$idle" -le "$CRED_IDLE_SECS" ]; then
          [ "$(printf '%s\n' "$pane_txt" | "$LANE_SH" classify-last-block 2>/dev/null)" = "$cred_state" ] && recent_agrees=1
        else
          [ "$(printf '%s\n' "$pane_txt" | "$LANE_SH" classify-recent-blocks 3 2>/dev/null)" = "$cred_state" ] && recent_agrees=1
        fi
        [ "$recent_agrees" -eq 0 ] && [ "$live_agrees" -eq 0 ] && cred_state="HISTORY-$cred_state"
        ;;
      "") cred_state=UNAVAILABLE; cred_why="lane.sh classify returned nothing" ;;
    esac
  fi
  if [ "$cred_state" = UNAVAILABLE ]; then
    if [ -z "$cred_unavail_said" ]; then
      log "CRED-CHECK-UNAVAILABLE: $cred_why; AUTH-FAIL/USAGE-LIMIT detection is blind for '$SESSION'"
      cred_unavail_said=1
    fi
  else
    cred_unavail_said=""
    case "$cred_state" in
      AUTH-FAIL)
        if [ ! -f "$STATE_DIR/auth-episode" ]; then
          date +%s > "$STATE_DIR/auth-episode"
          notify auth "AUTH-FAIL: lane '$SESSION' had its credential rejected (401, expired or revoked). It needs a new login or token."
        else
          log "AUTH-FAIL still: '$SESSION' (notified once this episode)"
        fi ;;
      USAGE-LIMIT)
        if [ ! -f "$STATE_DIR/usage-episode" ]; then
          date +%s > "$STATE_DIR/usage-episode"
          log "NOT-NOTIFIED(usage): USAGE-LIMIT on '$SESSION'; the account is at its usage limit (usage_watch.py notifies at its threshold)"
        else
          log "USAGE-LIMIT still: '$SESSION' (no nudges)"
        fi ;;
      *)
        if [ -f "$STATE_DIR/usage-episode" ]; then
          rm -f "$STATE_DIR/usage-episode"; log "USAGE-LIMIT episode over for '$SESSION' (now $cred_state)"
        fi
        if [ -f "$STATE_DIR/auth-episode" ]; then
          rm -f "$STATE_DIR/auth-episode"; log "AUTH-FAIL episode over for '$SESSION' (now $cred_state)"
        fi ;;
    esac
  fi

  # Stall handling. A usage-limited lane is never nudged: typing into it cancels the CLI's own
  # continue-when-the-limit-resets.
  if [ "$cred_state" = USAGE-LIMIT ]; then
    :
  elif [ "$idle" -gt "$STALL_SECS" ]; then
    nfile="$STATE_DIR/nudges"; nudges=$(cat "$nfile" 2>/dev/null || echo 0)
    if prompt_on_pane; then
      [ -n "$prompt_said" ] || log "NOT-NUDGED(prompt): a prompt or menu is on '$SESSION'; a keystroke would answer it"
      prompt_said=1
    elif [ "$nudges" -lt "$NUDGE_MAX" ]; then
      prompt_said=""
      # Enter first submits anything left unsent; the pane is re-read before each keystroke because
      # that Enter can itself bring up a prompt.
      log "NUDGE $((nudges+1))/$NUDGE_MAX after ${idle}s idle"
      tmux send-keys -t "=$SESSION:" Enter 2>/dev/null
      sleep "$NUDGE_PAUSE"
      if prompt_on_pane; then
        log "NUDGE stopped: a prompt appeared on '$SESSION' after the first Enter"
      else
        tmux send-keys -t "=$SESSION:" -l "$NUDGE_TEXT" 2>/dev/null
        sleep "$NUDGE_PAUSE"
        prompt_on_pane || tmux send-keys -t "=$SESSION:" Enter 2>/dev/null
      fi
      echo $((nudges+1)) > "$nfile"
      date +%s > "$STATE_DIR/last-nudge"
      last_lane_change=$(date +%s)
    elif [ ! -f "$STATE_DIR/stall-notified" ]; then
      touch "$STATE_DIR/stall-notified"
      notify stall "Lane '$SESSION' looks stalled: no output for $(( idle / 60 )) min after $NUDGE_MAX nudge(s). Look at it: tmux attach -t $SESSION"
    fi
  else
    # Recovered only if the lane is still producing output well after the last nudge; a lane that
    # answers a nudge with one line and goes idle again is not recovered.
    since_nudge=$(( now - $(cat "$STATE_DIR/last-nudge" 2>/dev/null || echo 0) ))
    if [ "$idle" -lt 60 ] && [ "$since_nudge" -gt "$STALL_SECS" ]; then
      rm -f "$STATE_DIR/nudges" "$STATE_DIR/stall-notified"
    fi
  fi

  # Is atm.py alive and writing? The pattern ends at the session name so lane 'demo' never matches 'demo2'.
  if ! pgrep -f "atm\.py .*--tmux $SESSION( |\$)" >/dev/null 2>&1; then
    log "MONITOR DEAD: atm.py for '$SESSION' is not running; the lane is watched by this watchdog only"
  else
    atm_age=$(mtime_age "$ATM_LOG")
    if [ "$atm_age" -gt "$ATM_STALE_SECS" ]; then
      log "MONITOR WEDGED: atm.py is alive but its log is silent for ${atm_age}s"
    fi
  fi

  log "ok: lane_idle=${idle}s lane_bytes=${cur_lane} atm_age=$(mtime_age "$ATM_LOG")s cred=${cred_state}"
  sleep "$INTERVAL"
done
