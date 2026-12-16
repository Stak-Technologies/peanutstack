#!/bin/bash
# statusline_record.sh: a Claude Code statusLine command that prints nothing and records the session's
# subscription usage for usage_watch.py.
#
# The CLI pipes a JSON object to the statusLine command on each render; for a subscription login it
# carries rate_limits.five_hour / seven_day {used_percentage, resets_at} once the session has had an API
# response. One file per session: $LANES_USAGE_DIR/<session_id>.json (default LANES_HOME/usage), written
# by atomic rename. TMUX_PANE is recorded so usage_watch.py can map the session to its lane. Printing
# nothing keeps lane panes, and the pane classifiers reading them, free of new text.
LANES_HOME="${LANES_HOME:-${XDG_STATE_HOME:-$HOME/.local/state}/agent-lanes}"
DIR="${LANES_USAGE_DIR:-$LANES_HOME/usage}"
command -v jq >/dev/null 2>&1 || exit 0
input=$(cat)
sid=$(printf '%s' "$input" | jq -r '.session_id // empty' 2>/dev/null)
has=$(printf '%s' "$input" | jq -r 'if .rate_limits.five_hour or .rate_limits.seven_day then "y" else empty end' 2>/dev/null)
[ -n "$sid" ] && [ -n "$has" ] || exit 0
case "$sid" in *[!A-Za-z0-9_-]*) exit 0 ;; esac
mkdir -p "$DIR" 2>/dev/null
tmp="$DIR/.$sid.$$"
printf '%s' "$input" | jq -c --arg pane "${TMUX_PANE:-}" --argjson ts "$(date +%s)" '{
    ts: $ts, session_id, tmux_pane: $pane,
    five_hour_pct: .rate_limits.five_hour.used_percentage,
    five_hour_resets_at: .rate_limits.five_hour.resets_at,
    seven_day_pct: .rate_limits.seven_day.used_percentage,
    seven_day_resets_at: .rate_limits.seven_day.resets_at
}' > "$tmp" 2>/dev/null && mv -f "$tmp" "$DIR/$sid.json"
rm -f "$tmp" 2>/dev/null
exit 0
