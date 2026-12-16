#!/bin/bash
# lane.sh: launch one unattended Claude Code CLI lane in tmux, verify it came up in auto mode, record
# which account it runs on, optionally arm its monitors, then send its brief.
#
#   lane.sh --session <slug> --worktree <path> [--account <label>] [--model <model>]
#           [--effort <low|medium|high|xhigh|max>] [--resume <session-id>] [--prompt-file <path>]
#           [--log <path>] [--monitors] [--dry-run]
#   lane.sh classify               < pane-text   AUTO|ACCEPT-EDITS|PLAN|MANUAL|TRUST-GATE|USAGE-LIMIT|
#                                                AUTH-FAIL|KEYCHAIN-PROMPT|UNKNOWN
#   lane.sh classify-live          < pane-text   classify, but an error above the input box may be replayed history
#   lane.sh classify-last-block    < pane-text   classify only the last ⏺/⚠ block above the input box
#   lane.sh classify-recent-blocks [N] < pane-text   classify the last N (default 3) ⏺/⚠ blocks
#   lane.sh fingerprint            < value       sha256(value without CR/LF), first 16 hex
#
# Usage, exit codes and every environment knob: the plugin README.
#
# Credential rules: never enable xtrace in this file or in the lane script it builds. With --account the
# token is produced only inside the tmux pane by the user's resolver and handed to claude on file
# descriptor 3, so it is in no environment, argv, log, status file or message.
set +x
set -u

resolve_dir() {
  local p="$1" d
  while [ -L "$p" ]; do
    d=$(cd "$(dirname "$p")" && pwd -P)
    p=$(readlink "$p")
    case "$p" in /*) ;; *) p="$d/$p" ;; esac
  done
  cd "$(dirname "$p")" && pwd -P
}
HERE=$(resolve_dir "${BASH_SOURCE[0]}")
LANES_HOME="${LANES_HOME:-${XDG_STATE_HOME:-${HOME:-}/.local/state}/agent-lanes}"
STATE_DIR="$LANES_HOME/state"
MODE_TIMEOUT="${LANE_MODE_TIMEOUT:-}"
STATUS_TIMEOUT="${LANE_STATUS_TIMEOUT:-30}"
POST_BRIEF_SECS="${LANE_POST_BRIEF_SECS:-8}"
TOOLS="${LANE_ALLOWED_TOOLS:-Bash,Read,Write,Edit,Glob,Grep,Agent,ToolSearch,SendMessage,ListAgents,TodoWrite}"
ATM="$HERE/atm.py"
WATCHDOG="$HERE/lane_watchdog.sh"
# Fingerprint of empty input (first 16 hex of the SHA-256 of nothing): a resolver that printed no token.
EMPTY_FP="e3b0c44298fc1c14"

# ---------------------------------------------------------------------------------------------
# Pane-state classifier. A blocking prompt outranks the footer mode line, which is always on screen.
# ---------------------------------------------------------------------------------------------
RE_KEYCHAIN='password to unlock|User interaction is not allowed|wants to use your confidential information|wants to access key'
RE_TRUST='Yes, I trust this folder|Is this a project you (created|trust)|Do you trust the files in this folder'
# AUTH-FAIL and USAGE-LIMIT match only where the CLI renders them: a line that starts with a status glyph
# (⏺ ⎿ ✗ ⚠) or at column 0 with no prompt or quote marker (❯ >), with the phrase first or right after one
# of the CLI's own prefixes ("Teammate @<name> failed: ", "Goal paused · "). Pane redraws can drop
# letters from a prefix, hence the loose PL_PREFIX. Text that merely mentions a limit or a 401 (a brief,
# an echoed prompt, agent prose) must not kill a working lane.
PL_PREFIX='(?:Te[\w ]{0,8}@\S+ fa[\w ]{0,6}|Goal paused)'
PL_LEAD="(?:^[ \\t]*[⏺⎿✗⚠][ \\t]*|^(?=[^\\s❯>]))(?:$PL_PREFIX(?: · |: ))?"
PL_AUTH='(?:API Error: 401\b|Failed to authenticate\b|Please run /login\b|OAuth (?:access )?token (?:is invalid|has expired|has been revoked|revoked)\b|Invalid bearer token\b|Credential is invalid\b|(?:Organization|Workspace) access has been revoked\b|OAuth token application has been deactivated\b|Login expired\b|Not logged in\b|Remote managed settings failed to load \(authentication rejected \(401\)\))'
# "You've hit your fast limit" only turns fast mode off, so it is not a usage limit.
PL_USAGE='(?:You.{1,3}ve hit your (?!fast )(?:[\w-]+ )*?limit|[Uu]sage limit reached)(?: · |\.|\s*$)'
RE_MODE='(⏵⏵|⏸) *[a-z][a-z ]* on'

rendered_match() {
  PL_RE="$1" perl -CSD -Mutf8 -ne 'BEGIN { $re = $ENV{PL_RE}; utf8::decode($re); } if (/$re/) { $hit = 1; last } END { exit($hit ? 0 : 1) }'
}

strip_ansi() {
  # Raw pipe-pane bytes carry layout as cursor motion, not whitespace: CR + "\e[<n>C" + "\e[<n>B" is
  # "next line, indented n", and "\e[<n>G" separates words. Motion becomes newlines and spaces, other
  # escapes are deleted, interior space runs collapse; leading indentation is kept for the line anchors.
  perl -0777 -pe '
    s/\e\][^\a\e]*(?:\a|\e\\)//g;
    s/\r?(?:\e\[(\d*)C)?\e\[\d*[BE]/"\n" . (" " x ($1 || 0))/ge;
    s/\e\[\d*[AF]/\n/g; s/\e\[\d*(?:;\d*)?[Hf]/\n/g;
    s/\e\[\d*G/ /g; s/\e\[(\d*)C/" " x ($1 || 1)/ge;
    s/\e\[[0-9;?<>=]*[ -\/]*[@-~]//g; s/\e[()][A-Za-z0-9]//g; s/\e[=>]//g; s/\r//g;
    s/(?<=\S) {2,}/ /g'
}

classify() {
  local t mode
  t=$(strip_ansi)
  if   grep -qiE "$RE_KEYCHAIN" <<<"$t"; then echo KEYCHAIN-PROMPT; return; fi
  if   grep -qiE "$RE_TRUST"    <<<"$t"; then echo TRUST-GATE; return; fi
  if rendered_match "$PL_LEAD$PL_AUTH"  <<<"$t"; then echo AUTH-FAIL; return; fi
  if rendered_match "$PL_LEAD$PL_USAGE" <<<"$t"; then echo USAGE-LIMIT; return; fi
  mode=$(grep -oE "$RE_MODE" <<<"$t" | tail -1)
  case "$mode" in
    *"auto mode"*)    echo AUTO ;;
    *"accept edits"*) echo ACCEPT-EDITS ;;
    *"plan mode"*)    echo PLAN ;;
    *"⏸ man"*|*"manual"*) echo MANUAL ;;
    *) echo UNKNOWN ;;
  esac
}

fingerprint() { tr -d '\r\n' | shasum -a 256 | cut -c1-16; }

# Like classify(), for a pane that may hold replayed history (a --resume transcript, or scrollback on a
# running lane): an AUTH-FAIL/USAGE-LIMIT verdict is re-checked against the ⚠ lines that are live (at
# column 0, or below the last ❯ input-box line) and against the last 4 non-blank lines (input box and
# footer, always current). An indented ⚠ above the input box may be quoted text, so it does not count.
classify_live() {
  local t state warn foot last_prompt_ln
  t=$(cat)
  state=$(printf '%s' "$t" | classify)
  case "$state" in
    USAGE-LIMIT|AUTH-FAIL)
      last_prompt_ln=$(printf '%s' "$t" | grep -n '^[ \t]*❯' | tail -1 | cut -d: -f1); last_prompt_ln=${last_prompt_ln:-0}
      warn=$(printf '%s' "$t" | awk -v lp="$last_prompt_ln" '/^⚠/ { print; next } /⚠/ && NR > lp { print }' | classify)
      foot=$(printf '%s' "$t" | grep -v '^[[:space:]]*$' | tail -n 4 | classify)
      if [ "$warn" = AUTH-FAIL ] || [ "$warn" = USAGE-LIMIT ]; then
        state="$warn"
      elif [ "$foot" != "$state" ]; then
        state="$foot"
      fi
      ;;
  esac
  echo "$state"
}

# The last N (default 1) qualifying blocks above the pane's last ❯ input-box line: the lane's most recent
# turns. A block starts at a ⏺ or ⚠ line. A ⎿ tool-output line is never content (a grep hit that says
# "API Error: 401" is not the lane's own words), and a tool-call header `⏺ Name(...)` drops the block it
# closes, so a tool call after an error supersedes it instead of falling back to an older block.
last_block() {
  local want="${1:-1}" t lp
  t=$(strip_ansi)
  lp=$(printf '%s\n' "$t" | grep -n '^[ \t]*❯' | tail -1 | cut -d: -f1)
  [ -n "$lp" ] || lp=999999999
  printf '%s\n' "$t" | awk -v lp="$lp" -v want="$want" '
    NR >= lp { exit }
    /^[ \t]*⎿/ { next }
    /^[ \t]*⏺[ \t]*[A-Za-z_][A-Za-z0-9_]*\(.*\)[ \t]*$/ { if (n) { delete blk[cnt]; cnt--; n = 0 }; next }
    /^[ \t]*(⏺|⚠)/ { cnt++; blk[cnt] = $0; n = cnt; next }
    n { blk[n] = blk[n] "\n" $0 }
    END {
      start = cnt - want + 1; if (start < 1) start = 1
      for (i = start; i <= cnt; i++) print blk[i]
    }
  '
}

after_echo() {  # stdin: pane; prints only the lines after the echoed brief
  AE_PREFIX="${1:0:24}" perl -CSD -Mutf8 -e 'my $p = $ENV{AE_PREFIX}; utf8::decode($p); $p =~ s/^\s+//;
    my @l = <STDIN>; my $at = -1;
    for my $i (0..$#l) { my $x = $l[$i]; $x =~ s/^[ \t]*[❯>][ \t]*//; $at = $i if length($p) && index($x, $p) == 0 }
    print @l[($at + 1)..$#l] if $at >= 0; print @l if $at < 0;' ; }

case "${1:-}" in
  classify)               classify; exit 0 ;;
  classify-live)          classify_live; exit 0 ;;
  classify-last-block)    last_block 1 | classify; exit 0 ;;
  classify-recent-blocks) last_block "${2:-3}" | classify; exit 0 ;;
  fingerprint)            fingerprint; exit 0 ;;
esac

# ---------------------------------------------------------------------------------------------
# Status goes to stdout as "[lane] ...", failures to stderr as "lane: ERROR <CLASS>: ...". Both also go
# to the lane log once it is known (never in --dry-run).
# ---------------------------------------------------------------------------------------------
LOG=""; SESSION=""; DRY=0; SESSION_STARTED=0; MON_STARTED=0; BRIEF_SENT=0; STATUS_FILE=""; TMUX_BIN=tmux

log_line() { [ "$DRY" -eq 0 ] && [ -n "$LOG" ] && echo "$*" >> "$LOG" 2>/dev/null; return 0; }
say()  { echo "[lane] $*"; log_line "[lane] $*"; }
die() {  # die <exit-code> <CLASS> <message>
  local code="$1" cls="$2"; shift 2
  echo "lane: ERROR $cls: $*" >&2
  log_line "lane: ERROR $cls: $*"
  # Monitors go first: killing the lane while its watchdog runs makes the watchdog report LANE GONE.
  if [ "$MON_STARTED" -eq 1 ]; then
    "$TMUX_BIN" kill-session -t "=$SESSION-dog" 2>/dev/null
    "$TMUX_BIN" kill-session -t "=$SESSION-mon" 2>/dev/null
    echo "lane: monitors '$SESSION-dog' and '$SESSION-mon' stopped." >&2
  fi
  if [ "$SESSION_STARTED" -eq 1 ]; then
    "$TMUX_BIN" kill-session -t "=$SESSION" 2>/dev/null
    if [ "$BRIEF_SENT" -eq 1 ]; then
      echo "lane: session '$SESSION' killed; the brief HAD been sent to it." >&2
    else
      echo "lane: session '$SESSION' killed; nothing was sent to it." >&2
    fi
  fi
  exit "$code"
}
usage() {
  sed -n '5,7p' "$0" >&2
  die 2 USAGE "$*"
}

# ---------------------------------------------------------------------------------------------
# Parse and validate, before touching tmux or the resolver.
# ---------------------------------------------------------------------------------------------
WORKTREE=""; ACCOUNT=""; ACCOUNT_GIVEN=0; MODEL=""; EFFORT=""; RESUME=""; PROMPT_FILE=""; MONITORS=0
while [ $# -gt 0 ]; do
  case "$1" in
    --session)     SESSION="${2-}"; shift 2 || usage "--session needs a value" ;;
    --worktree)    WORKTREE="${2-}"; shift 2 || usage "--worktree needs a value" ;;
    --account)     ACCOUNT="${2-}"; ACCOUNT_GIVEN=1; [ -n "$ACCOUNT" ] || usage "--account given with an empty label"; shift 2 ;;
    --model)       MODEL="${2-}"; shift 2 || usage "--model needs a value" ;;
    --effort)      EFFORT="${2-}"; shift 2 || usage "--effort needs a value" ;;
    --resume)      RESUME="${2-}"; shift 2 || usage "--resume needs a value" ;;
    --prompt-file) PROMPT_FILE="${2-}"; shift 2 || usage "--prompt-file needs a value" ;;
    --log)         LOG="${2-}"; shift 2 || usage "--log needs a value" ;;
    --monitors)    MONITORS=1; shift ;;
    --dry-run)     DRY=1; shift ;;
    -h|--help)     sed -n '2,13p' "$0"; exit 0 ;;
    *)             usage "unknown argument '$1'" ;;
  esac
done

# --resume replays the whole transcript before the footer settles, so it gets a longer default.
if [ -z "$MODE_TIMEOUT" ]; then
  if [ -n "$RESUME" ]; then MODE_TIMEOUT=120; else MODE_TIMEOUT=45; fi
fi

_saved_log="$LOG"; LOG=""
[ -n "$SESSION" ]  || usage "--session is required"
[ -n "$WORKTREE" ] || usage "--worktree is required"
case "$SESSION" in
  *[!A-Za-z0-9_-]*) die 2 INVALID-SESSION "invalid session slug '$SESSION' (allowed: letters digits _ -)" ;;
esac
[ "${#SESSION}" -le 60 ] || die 2 INVALID-SESSION "session slug longer than 60 characters"
if [ "$ACCOUNT_GIVEN" -eq 1 ]; then
  case "$ACCOUNT" in
    .|..|*[!A-Za-z0-9._-]*) die 2 INVALID-ACCOUNT "invalid account label '$ACCOUNT' (allowed: letters digits . _ -)" ;;
  esac
  [ "${#ACCOUNT}" -le 64 ] || die 2 INVALID-ACCOUNT "account label longer than 64 characters"
fi
case "$MODEL"  in *[!A-Za-z0-9._:\[\]-]*) die 2 INVALID-MODEL "invalid --model '$MODEL'" ;; esac
case "$EFFORT" in ""|low|medium|high|xhigh|max) ;; *) die 2 INVALID-EFFORT "invalid --effort '$EFFORT' (low|medium|high|xhigh|max)" ;; esac
case "$RESUME" in *[!A-Za-z0-9-]*) die 2 INVALID-RESUME "invalid --resume id '$RESUME'" ;; esac
case "$TOOLS"  in *[!A-Za-z0-9_,:*\(\)\ -]*) die 2 INVALID-OVERRIDE "LANE_ALLOWED_TOOLS has unexpected characters" ;; esac
[ -d "$WORKTREE" ] || die 2 INVALID-WORKTREE "worktree '$WORKTREE' is not a directory"
WORKTREE_ABS=$(cd "$WORKTREE" && pwd -P) || die 2 INVALID-WORKTREE "cannot resolve '$WORKTREE'"
if [ -n "$PROMPT_FILE" ]; then
  [ -f "$PROMPT_FILE" ] && [ -r "$PROMPT_FILE" ] && [ -s "$PROMPT_FILE" ] \
    || die 2 INVALID-PROMPT "--prompt-file '$PROMPT_FILE' is missing, unreadable or empty"
fi
RESOLVER=""
if [ -n "$ACCOUNT" ]; then
  RESOLVER="${LANE_ACCOUNT_RESOLVER:-}"
  [ -n "$RESOLVER" ] || die 6 NO-RESOLVER "--account needs LANE_ACCOUNT_RESOLVER: an executable that prints the token for a label (see the README, 'Named accounts')"
  case "$RESOLVER" in /*) ;; *) die 6 NO-RESOLVER "LANE_ACCOUNT_RESOLVER must be an absolute path; got '$RESOLVER'" ;; esac
  [ -f "$RESOLVER" ] && [ -x "$RESOLVER" ] || die 6 NO-RESOLVER "LANE_ACCOUNT_RESOLVER '$RESOLVER' is not an executable file"
fi

if [ -n "$_saved_log" ]; then LOG="$_saved_log"; else LOG="$LANES_HOME/logs/$SESSION.log"; fi
case "$LOG" in /*) ;; *) LOG="$PWD/$LOG" ;; esac
_final_log="$LOG"; LOG=""

# ---------------------------------------------------------------------------------------------
# Prerequisites, resolved via PATH, each with its own message.
# ---------------------------------------------------------------------------------------------
TMUX_BIN=$(command -v tmux) || die 4 NO-TMUX "tmux not found on PATH; install it first"
JQ_BIN=$(command -v jq)     || die 9 NO-PREREQ "jq not found on PATH"
SHASUM_BIN=$(command -v shasum) || die 9 NO-PREREQ "shasum not found on PATH"
TR_BIN=$(command -v tr)   || die 9 NO-PREREQ "tr not found on PATH"
CUT_BIN=$(command -v cut) || die 9 NO-PREREQ "cut not found on PATH"
command -v perl >/dev/null || die 9 NO-PREREQ "perl not found on PATH (pane classifier)"
UUIDGEN_BIN=$(command -v uuidgen) || die 9 NO-PREREQ "uuidgen not found on PATH (lane session id)"
CLAUDE_BIN="${LANE_CLAUDE_BIN:-$(command -v claude)}"
[ -n "$CLAUDE_BIN" ] && [ -x "$CLAUDE_BIN" ] || die 9 NO-PREREQ "claude CLI not found (PATH or LANE_CLAUDE_BIN)"
# The server-side token check is opt-in (LANE_VALIDATE_TOKEN=1). It sends the account's subscription
# OAuth token straight to Anthropic's API, outside Claude Code, which Anthropic's terms may not allow, so
# by default no request is made and the lane is recorded as validated=skipped.
# The endpoint is a literal URL on purpose: ANTHROPIC_BASE_URL is swept from the lane, and a validation
# that could be redirected would hand the bearer token to whoever it was redirected to. The
# LANE_VALIDATE_URL seam is honoured only for loopback or RFC 5737 TEST-NET hosts, so setting it cannot
# reach Anthropic and counts as opting in.
VALIDATE_URL="https://api.anthropic.com/v1/messages/count_tokens"
VALIDATE_MODEL="${LANE_VALIDATE_MODEL:-claude-haiku-4-5}"
[[ "$VALIDATE_MODEL" =~ ^[A-Za-z0-9._:-]{1,64}$ ]] || die 2 INVALID-OVERRIDE "LANE_VALIDATE_MODEL must match [A-Za-z0-9._:-]{1,64}; got '$VALIDATE_MODEL'"
VALIDATE_BODY="{\"model\":\"$VALIDATE_MODEL\",\"messages\":[{\"role\":\"user\",\"content\":\"x\"}]}"
VALIDATE_TOKEN=0
case "${LANE_VALIDATE_TOKEN:-}" in ""|0) ;; 1) VALIDATE_TOKEN=1 ;; *) die 2 INVALID-OVERRIDE "LANE_VALIDATE_TOKEN must be 1 or 0; got '$LANE_VALIDATE_TOKEN'" ;; esac
REQUIRE_VALIDATED=0
case "${LANE_REQUIRE_VALIDATED:-}" in ""|0) ;; 1) REQUIRE_VALIDATED=1 ;; *) die 2 INVALID-OVERRIDE "LANE_REQUIRE_VALIDATED must be 1 or 0; got '$LANE_REQUIRE_VALIDATED'" ;; esac
if [ -n "${LANE_VALIDATE_URL:-}" ]; then
  [[ "$LANE_VALIDATE_URL" =~ ^https?://(127\.0\.0\.1|localhost|\[::1\]|192\.0\.2\.[0-9]{1,3}|198\.51\.100\.[0-9]{1,3}|203\.0\.113\.[0-9]{1,3})(:[0-9]{1,5})?(/[A-Za-z0-9._/-]*)?$ ]] \
    || die 2 INVALID-OVERRIDE "LANE_VALIDATE_URL must be a loopback or TEST-NET (192.0.2/198.51.100/203.0.113) http(s) URL; got '$LANE_VALIDATE_URL'"
  VALIDATE_URL="$LANE_VALIDATE_URL"
  VALIDATE_TOKEN=1
fi
[ "$REQUIRE_VALIDATED" -eq 1 ] && [ "$VALIDATE_TOKEN" -eq 0 ] \
  && die 2 INVALID-OVERRIDE "LANE_REQUIRE_VALIDATED=1 needs the token check, which is off by default; set LANE_VALIDATE_TOKEN=1 as well (see the README: it sends your subscription token to Anthropic's API outside Claude Code)"
CURL_BIN=""
if [ -n "$ACCOUNT" ] && [ "$VALIDATE_TOKEN" -eq 1 ]; then
  CURL_BIN=$(command -v curl) || die 9 NO-PREREQ "curl not found on PATH (token validation)"
fi

# Idempotent: '=' forces an exact session name (a bare `-t demo` also matches demo2).
if [ "$DRY" -eq 0 ] && "$TMUX_BIN" has-session -t "=$SESSION" 2>/dev/null; then
  echo "[lane] session $SESSION already running; attach with: tmux attach -t $SESSION"
  exit 0
fi

LOG="$_final_log"
if [ "$DRY" -eq 0 ]; then
  mkdir -p "$(dirname "$LOG")" "$STATE_DIR" || die 9 NO-PREREQ "cannot create log/state dir"
  chmod 700 "$STATE_DIR" 2>/dev/null
fi

_ov=""
for _v in LANES_HOME LANE_ACCOUNT_RESOLVER LANE_VALIDATE_TOKEN LANE_VALIDATE_URL LANE_VALIDATE_MODEL LANE_REQUIRE_VALIDATED LANE_CLAUDE_BIN \
          LANE_ALLOWED_TOOLS LANE_MODE_TIMEOUT LANE_STATUS_TIMEOUT LANE_POST_BRIEF_SECS LANE_ATM_INTERVAL LANE_ATM_STALL_SECS; do
  eval "_val=\${$_v-}"
  [ -n "$_val" ] && _ov+=" $_v=$_val"
done
[ -n "$_ov" ] && say "overrides active:$_ov"

# Each launch writes <slug>.<launcher-pid>.status and removes it on exit. A launcher killed with SIGKILL
# cannot, so a status file whose launcher pid is gone is swept here. A live pid's file is never touched.
if [ "$DRY" -eq 0 ]; then
  for _f in "$STATE_DIR"/*.status; do
    [ -e "$_f" ] || continue
    _b=${_f##*/}
    [[ "$_b" =~ ^[A-Za-z0-9_-]+\.([0-9]+)\.status$ ]] || continue
    kill -0 "${BASH_REMATCH[1]}" 2>/dev/null || rm -f "$_f"
  done
fi

if [ -z "$ACCOUNT" ]; then
  say "no --account: this lane uses the CLI's default login (whatever 'claude' is signed in as). No token is injected."
else
  say "account=$ACCOUNT resolved in the lane by LANE_ACCOUNT_RESOLVER"
  [ "$VALIDATE_TOKEN" -eq 0 ] && say "token check with the server is off (the default); no request is made. LANE_VALIDATE_TOKEN=1 turns it on (see the README first)."
fi

sq() {
  local v="$1" a="'" b="'\\''"
  case "$v" in
    "" | *[!A-Za-z0-9_./:=,@%+-]*) printf "'%s'" "${v//$a/$b}" ;;
    *) printf '%s' "$v" ;;
  esac
}
sqw() { local a out=""; for a in "$@"; do out+="$(sq "$a") "; done; printf '%s' "${out% }"; }
reader_cmd() { printf '%s %s' "$(sq "$RESOLVER")" "$(sq "$ACCOUNT")"; }

# The opt-in in-lane server-side token check (VALIDATE_TOKEN=1 only), run after the read checks and
# before the OK verdict. The bearer reaches curl only as a config file on stdin (`-K -`), never argv, env
# or a variable; `-q` first so no curlrc can add a proxy or tracing. POST /v1/messages/count_tokens
# counts tokens and generates nothing.
# 401 -> AUTH-FAIL (exit 22) and 403 -> FORBIDDEN (exit 24), claude never starts; 200 -> validated.
# Any other answer (no connection, 5xx, 404 for a retired model, 429) says nothing about the token: the
# launch proceeds marked validated=unreachable with a warning, or fails (exit 25) with
# LANE_REQUIRE_VALIDATED=1.
token_validation_stmt() {  # $1 = quoted status file, $2 = quoted response-body file
  local st="$1" bf="$2" R t req=""; R=$(reader_cmd)
  [ "$REQUIRE_VALIDATED" -eq 1 ] && req='if [ "$vr" = unreachable ]; then echo "UNVALIDATED $vc $wk $em" > @ST@; echo "[lane] token NOT validated (http $vc) and LANE_REQUIRE_VALIDATED=1; claude not started"; exit 25; fi;'
  IFS= read -r -d '' t <<'LANE_EOF'   # not $(cat <<...): bash 3.2 mis-parses case ')' inside $( heredoc )
: token_validation count-tokens;
vc=$( { printf 'header = "Authorization: Bearer '; @R@ | @TR@ -d '\r\n'; printf '"\n'; } | @CURL@ -q -sS -o @BF@ -w '%{http_code}' --noproxy '*' -X POST -H 'Content-Type: application/json' -H 'anthropic-version: 2023-06-01' -H 'anthropic-beta: oauth-2025-04-20' --data @BODY@ --connect-timeout 5 --max-time 10 -K - @URL@ 2>/dev/null );
et=$(@JQ@ -r '.error.type // empty' @BF@ 2>/dev/null | @TR@ -cd 'a-z_' | @CUT@ -c1-40);
em=$(@JQ@ -r '[.error.type, .error.message] | map(select(. != null)) | join(": ")' @BF@ 2>/dev/null | @TR@ -cd '[:print:]' | @CUT@ -c1-160); rm -f @BF@;
if [[ "$em" == *sk-ant* || "$em" =~ [A-Za-z0-9_-]{32,} ]]; then em='(server message withheld)'; fi;
case "$et:$vc" in authentication_error:*|*:401) vk=auth;; permission_error:*|*:403) vk=forbidden;; not_found_error:*|*:404) vk=model;; :200) vk=ok;; *) vk=none;; esac;
case "$vk" in
 auth) sh=$(@R@ | LC_ALL=C awk '{t=t $0} END{n=length(t); c=gsub(/[[:cntrl:]]/,"",t); sp=gsub(/ /,"",t); printf "len=%d lines=%d spaces=%d ctl=%d", n, NR, sp, c}'); echo "AUTH-FAIL $em [token shape, no value: $sh]" > @ST@; echo '[lane] token REJECTED by the server (401); claude not started'; exit 22;;
 forbidden) echo "FORBIDDEN $vc $em" > @ST@; echo '[lane] token FORBIDDEN by the server (permission_error); claude not started'; exit 24;;
 ok) vr=count-tokens:200; wk=-;;
 model) vr=unreachable; wk=model; echo "[lane] WARNING: validation model not found (http $vc); launching UNVALIDATED";;
 *) vr=unreachable; wk=net; echo "[lane] WARNING: token validation got no verdict (http $vc); launching UNVALIDATED";;
esac;
@REQ@
LANE_EOF
  t=${t//@REQ@/"$req"}
  t=${t//@ST@/"$st"}; t=${t//@BF@/"$bf"}; t=${t//@R@/"$R"}
  t=${t//@TR@/"$(sq "$TR_BIN")"}; t=${t//@CUT@/"$(sq "$CUT_BIN")"}; t=${t//@JQ@/"$(sq "$JQ_BIN")"}
  t=${t//@CURL@/"$(sq "$CURL_BIN")"}; t=${t//@BODY@/"$(sq "$VALIDATE_BODY")"}; t=${t//@URL@/"$(sq "$VALIDATE_URL")"}
  # One line, no trailing ';': statements are joined with "; " and ";;" followed by "; ;" is a syntax error.
  t=$(printf '%s' "$t" | tr '\n' ' ' | sed -e 's/[[:space:]]*$//' -e 's/;$//'); printf '%s' "$t"
}
VALIDATED="none"
VALIDATE_CODE=""

# ---------------------------------------------------------------------------------------------
# The lane command runs as `/bin/bash -c <script>` through tmux's argv form, so no outer shell re-parses
# it. No token value can appear in it: only the resolver path and the label.
# ---------------------------------------------------------------------------------------------
STATUS_FILE="$STATE_DIR/$SESSION.$$.status"
claude_args=(--permission-mode auto)
[ -n "$MODEL" ]  && claude_args+=(--model "$MODEL")
[ -n "$EFFORT" ] && claude_args+=(--effort "$EFFORT")
# The runtime id is the transcript id atm.py watches. A fresh lane gets one up front via --session-id;
# without it atm.py would fall back to the newest transcript in the project dir, which can belong to
# another session sharing the worktree.
if [ -n "$RESUME" ]; then
  RUNTIME_ID="$RESUME"; claude_args+=(--resume "$RESUME")
else
  RUNTIME_ID=$("$UUIDGEN_BIN" | tr 'A-Z' 'a-z'); claude_args+=(--session-id "$RUNTIME_ID")
fi
claude_args+=(--allowedTools "$TOOLS")
claude_q=$(sqw "$CLAUDE_BIN" "${claude_args[@]}")

# A pane inherits the tmux server's global environment, a snapshot of whatever started the server (a
# desktop or IDE session can leave CLAUDE_CODE_* variables there that hand the lane another login). So
# every CLAUDE*/ANTHROPIC* variable is dropped, along with proxy and CA overrides that could route or
# terminate the lane's TLS elsewhere, and only what the lane needs is set.
ST=('set +x' 'unset CLAUDE_CODE_OAUTH_TOKEN CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR'
    'for v in $(compgen -e); do case "$v" in CLAUDE*|ANTHROPIC*) unset "$v";; esac; done; unset v'
    'unset http_proxy HTTP_PROXY https_proxy HTTPS_PROXY all_proxy ALL_PROXY no_proxy NO_PROXY CURL_CA_BUNDLE SSL_CERT_FILE SSL_CERT_DIR NODE_EXTRA_CA_CERTS NODE_TLS_REJECT_UNAUTHORIZED')
if [ -z "$ACCOUNT" ]; then
  ST+=("export CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1" "exec $claude_q")
else
  R=$(reader_cmd)
  st=$(sq "$STATUS_FILE")
  ST+=("echo '[lane] reading the credential for account $ACCOUNT'")
  ST+=("fp=\$(set -o pipefail; $R | $(sq "$TR_BIN") -d '\\r\\n' | $(sq "$SHASUM_BIN") -a 256 | $(sq "$CUT_BIN") -c1-16) || { echo READ-FAIL > $st; echo '[lane] credential read FAILED'; exit 11; }")
  ST+=("[[ \"\$fp\" =~ ^[0-9a-f]{16}\$ ]] || { echo READ-FAIL > $st; echo '[lane] credential read FAILED (malformed)'; exit 11; }")
  ST+=("if [ \"\$fp\" = $EMPTY_FP ]; then echo EMPTY > $st; echo '[lane] credential EMPTY'; exit 12; fi")
  if [ "$VALIDATE_TOKEN" -eq 1 ]; then
    ST+=("$(token_validation_stmt "$st" "$(sq "$STATUS_FILE.body")")")
  else
    ST+=("vr=skipped; vc=-; wk=-; em=")
  fi
  ST+=("echo \"OK \$fp \$vr \$vc \$wk \$em\" > $st")
  ST+=("exec 3< <($R | $(sq "$TR_BIN") -d '\\r\\n')")
  ST+=("export CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1" "CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR=3 exec $claude_q")
fi
S=""; for x in "${ST[@]}"; do S+="${S:+; }$x"; done

TMUX_ARGV=(new-session -d -s "$SESSION" -c "$WORKTREE_ABS" -x 220 -y 60 /bin/bash -c "$S")
PIPE_CMD="cat >> $(printf '%q' "$LOG")"
ATM_LOG="$(dirname "$LOG")/$SESSION.atm.log"
# Monitor sessions start from the tmux server's environment, not this shell's, so the settings they
# need are passed explicitly.
DOG_LOG="$(dirname "$LOG")/$SESSION.dog.log"
MON_ENV=(env "PATH=$PATH" "LANES_HOME=$LANES_HOME")
for _v in NOTIFY_COMMAND LANES_NOTIFY_LOG LANES_CLI_CONFIG_DIR LANE_WATCHDOG_INTERVAL LANE_STALL_SECS LANE_CRED_IDLE_SECS \
          LANE_ATM_STALE_SECS LANE_NOTIFY_COOLDOWN LANE_NUDGE_MAX LANE_NUDGE_TEXT LANE_NUDGE_PAUSE_SECS; do
  eval "_val=\${$_v-}"
  [ -n "$_val" ] && MON_ENV+=("$_v=$_val")
done
ATM_INTERVAL="${LANE_ATM_INTERVAL:-30}"; ATM_STALL="${LANE_ATM_STALL_SECS:-300}"
case "$ATM_INTERVAL$ATM_STALL" in *[!0-9]*) die 2 INVALID-OVERRIDE "LANE_ATM_INTERVAL and LANE_ATM_STALL_SECS must be whole seconds" ;; esac
MON_CMD="$(printf '%q ' "${MON_ENV[@]}" python3 "$ATM" --tmux "$SESSION" --runtime-id "$RUNTIME_ID" --log "$LOG" --cwd "$WORKTREE_ABS" --interval "$ATM_INTERVAL" --stall-secs "$ATM_STALL" --quote-agents)2>&1 | tee -a $(printf '%q' "$ATM_LOG")"
DOG_CMD="$(printf '%q ' "${MON_ENV[@]}" "$WATCHDOG" "$SESSION" "$LOG" "$ATM_LOG")2>&1 | tee -a $(printf '%q' "$DOG_LOG")"

if [ "$DRY" -eq 1 ]; then
  echo "[lane] DRY-RUN: nothing below is executed; no tmux, no resolver call"
  echo "tmux $(sqw "${TMUX_ARGV[@]}")"
  echo "tmux pipe-pane -o -t =$SESSION: $(sq "$PIPE_CMD")"
  echo "[lane] then: wait for the in-lane credential checks, verify 'auto mode' via capture-pane, write the provenance line to $LOG"
  if [ "$MONITORS" -eq 1 ]; then
    _path_q=$(printf '%q' "PATH=$PATH")
    echo "tmux new-session -d -s $SESSION-mon /bin/bash -c $(sq "${MON_CMD/"$_path_q"/PATH=<your PATH>}")"
    echo "tmux new-session -d -s $SESSION-dog /bin/bash -c $(sq "${DOG_CMD/"$_path_q"/PATH=<your PATH>}")"
  fi
  if [ -n "$PROMPT_FILE" ]; then
    # A newline typed into the CLI would submit the brief early, so it is sent as one line.
    _brief=$(tr '\n' ' ' < "$PROMPT_FILE" | sed 's/[[:space:]]*$//')
    [ "${#_brief}" -gt 300 ] && _brief="${_brief:0:300} ...(${#_brief} characters in all)"
    echo "tmux send-keys -t =$SESSION: -l $(sq "$_brief")   (from $PROMPT_FILE, newlines folded to spaces)"
    echo "tmux send-keys -t =$SESSION: Enter"
  fi
  echo "[lane] lane script (bash -c):"
  printf '    %s\n' "${ST[@]}"
  exit 0
fi

# ---------------------------------------------------------------------------------------------
# Start, and log the PANE: piping claude's stdout would switch it to non-interactive print mode.
# ---------------------------------------------------------------------------------------------
trap '[ -n "$STATUS_FILE" ] && rm -f "$STATUS_FILE" "$STATUS_FILE.body"' EXIT
log_line "---- lane.sh $(date -u +%Y-%m-%dT%H:%M:%SZ) session=$SESSION worktree=$WORKTREE_ABS account=${ACCOUNT:-default}"
"$TMUX_BIN" "${TMUX_ARGV[@]}" 2>/dev/null || die 7 TMUX-FAIL "tmux new-session failed for '$SESSION'"
SESSION_STARTED=1
"$TMUX_BIN" pipe-pane -o -t "=$SESSION:" "$PIPE_CMD" 2>/dev/null
say "started session=$SESSION worktree=$WORKTREE_ABS log=$LOG"

safe_fp() { if [[ "$1" =~ ^[0-9a-f]{16}$ ]]; then printf '%s' "$1"; else printf '<malformed>'; fi; }
pane() { "$TMUX_BIN" capture-pane -p -t "=$SESSION:" 2>/dev/null; }
alive() { "$TMUX_BIN" has-session -t "=$SESSION" 2>/dev/null; }

FP_GOT=""
if [ -n "$ACCOUNT" ]; then
  waited=0
  while [ ! -s "$STATUS_FILE" ] && [ "$waited" -lt "$STATUS_TIMEOUT" ]; do sleep 1; waited=$((waited+1)); done
  verdict=$(cat "$STATUS_FILE" 2>/dev/null)
  case "$verdict" in
    "OK "*)       read -r _ FP_GOT VALIDATED VALIDATE_CODE VKIND VMSG <<<"$verdict"
                  case "$VALIDATED" in count-tokens:200|unreachable|skipped) ;; *) VALIDATED="unparsed" ;; esac
                  if [ "$VALIDATED" = unreachable ]; then
                    if [ "$VKIND" = model ]; then
                      say "WARNING: token for '$ACCOUNT' NOT validated: count_tokens model '$VALIDATE_MODEL' not found (http ${VALIDATE_CODE:-?}): ${VMSG:-(no body)}. Set LANE_VALIDATE_MODEL to a current model id. Launching anyway."
                    else
                      say "WARNING: token for '$ACCOUNT' NOT validated: no verdict from $VALIDATE_URL (http ${VALIDATE_CODE:-?}): ${VMSG:-(no body)}. Launching anyway (LANE_REQUIRE_VALIDATED=1 fails closed instead)."
                    fi
                  fi ;;
    FORBIDDEN*)   die 24 FORBIDDEN "the server refused the token for account '$ACCOUNT' (permission_error; checked before claude started): $("$CUT_BIN" -d' ' -f3- <<<"$verdict")" ;;
    UNVALIDATED*) _m=$("$CUT_BIN" -d' ' -f4- <<<"$verdict")
                  die 25 VALIDATE-UNREACHABLE "the token for account '$ACCOUNT' could not be validated (http $("$CUT_BIN" -d' ' -f2 <<<"$verdict")) and LANE_REQUIRE_VALIDATED=1; claude was never started. Server said: ${_m:-(no body)}" ;;
    READ-FAIL)    die 11 ACCOUNT-READ-FAIL "the resolver failed or printed nothing usable for account '$ACCOUNT'" ;;
    EMPTY)        die 12 ACCOUNT-EMPTY "the resolver printed an empty token for account '$ACCOUNT'" ;;
    AUTH-FAIL*)   die 22 AUTH-FAIL "the server rejected the token for account '$ACCOUNT' (checked before claude started):${verdict#AUTH-FAIL}" ;;
    *)
      if [ "$(pane | classify)" = KEYCHAIN-PROMPT ]; then
        die 13 KEYCHAIN-PROMPT "the resolver is blocked on a keychain prompt after ${waited}s"
      fi
      die 13 NO-VERDICT "no credential verdict from the lane after ${waited}s (the resolver may be waiting on a prompt, or validation was slower than LANE_STATUS_TIMEOUT)" ;;
  esac
  [[ "$FP_GOT" =~ ^[0-9a-f]{16}$ ]] || die 11 ACCOUNT-READ-FAIL "lane reported a malformed fingerprint $(safe_fp "$FP_GOT")"
fi

# Permission mode is passed as --permission-mode auto; verify it on screen.
state=UNKNOWN; waited=0; streak=0; last=""
while [ "$waited" -lt "$MODE_TIMEOUT" ]; do
  alive || die 14 LANE-GONE "session '$SESSION' exited during startup; see $LOG"
  state=$(pane | classify)
  # --resume replays the transcript, and a replayed "⎿ You've hit your session limit" or 401 from an
  # earlier turn looks exactly like a live one. Nothing has been sent yet, so classify_live() decides;
  # a real limit or 401 still shows after the brief (post-brief check below).
  if [ -n "$RESUME" ] && { [ "$state" = USAGE-LIMIT ] || [ "$state" = AUTH-FAIL ]; }; then
    _pre_state="$state"
    state=$(pane | classify_live)
    if [ "$state" != "$_pre_state" ] && [ -z "${_hist_said:-}" ]; then
      say "resumed history shows $_pre_state text above the input box; treated as REPLAYED HISTORY, not this launch"
      _hist_said=1
    fi
  fi
  case "$state" in
    AUTO) break ;;
    TRUST-GATE)      die 20 TRUST-GATE "'$WORKTREE_ABS' is not a trusted workspace (\"Yes, I trust this folder\" is on screen). Trust it once interactively (cd there; claude), then relaunch." ;;
    AUTH-FAIL)       die 22 AUTH-FAIL "the lane's credential was rejected (401/expired/revoked) for account '${ACCOUNT:-default}'" ;;
    USAGE-LIMIT)     die 23 USAGE-LIMIT "account '${ACCOUNT:-default}' is at its usage limit" ;;
    KEYCHAIN-PROMPT) die 13 KEYCHAIN-PROMPT "a keychain prompt is on the lane's screen" ;;
    ACCEPT-EDITS|PLAN|MANUAL)
      if [ "$state" = "$last" ]; then streak=$((streak+1)); else streak=1; fi
      [ "$streak" -ge 3 ] && die 21 MODE-FAIL "lane came up in $state, not auto; it would block on its first tool call" ;;
  esac
  last="$state"; sleep 1; waited=$((waited+1))
done
[ "$state" = AUTO ] || die 21 MODE-FAIL "no 'auto mode on' line within ${MODE_TIMEOUT}s (last state: $state)"
say "MODE-OK: auto"

ts=$(date -u +%Y-%m-%dT%H:%M:%SZ)
if [ -n "$ACCOUNT" ]; then
  _p_acct="$ACCOUNT"; _p_fp="$FP_GOT"; _p_auth=oauth_token; _p_val="$VALIDATED"
else
  _p_acct=default; _p_fp=none; _p_auth=cli-default; _p_val=none
fi
say "account=$_p_acct token_fp=$_p_fp auth=$_p_auth validated=$_p_val asserted=$ts"
# Durable provenance record: the same facts plus the absolute log path, worktree and runtime id, so
# lanes.py and resume_lanes.sh find a lane's account and log without guessing. Written atomically,
# never removed on exit; the next successful launch of the same session name overwrites it.
_pj="$STATE_DIR/$SESSION.json"
_mon=false; [ "$MONITORS" -eq 1 ] && _mon=true
if "$JQ_BIN" -n --arg session "$SESSION" --arg account "$_p_acct" --arg token_fp "$_p_fp" --arg log "$LOG" \
     --arg asserted "$ts" --arg validated "$_p_val" --arg worktree "$WORKTREE_ABS" --arg runtime_id "$RUNTIME_ID" \
     --arg model "$MODEL" --argjson monitors "$_mon" \
     '{session: $session, account: $account, token_fp: $token_fp, log: $log, asserted: $asserted, validated: $validated,
       worktree: $worktree, runtime_id: $runtime_id, model: $model, monitors: $monitors}' \
     > "$_pj.tmp.$$" 2>/dev/null && mv -f "$_pj.tmp.$$" "$_pj"; then
  say "provenance record: $_pj"
else
  rm -f "$_pj.tmp.$$"; say "WARNING: could not write provenance record $_pj; the log line above is the only record"
fi

if [ "$MONITORS" -eq 1 ]; then
  "$TMUX_BIN" kill-session -t "=$SESSION-mon" 2>/dev/null
  "$TMUX_BIN" kill-session -t "=$SESSION-dog" 2>/dev/null
  MON_STARTED=1
  "$TMUX_BIN" new-session -d -s "$SESSION-mon" /bin/bash -c "$MON_CMD" || die 7 TMUX-FAIL "could not start $SESSION-mon"
  sleep 2
  "$TMUX_BIN" new-session -d -s "$SESSION-dog" /bin/bash -c "$DOG_CMD" || die 7 TMUX-FAIL "could not start $SESSION-dog"
  say "monitors up: $SESSION-mon (atm.py -> $ATM_LOG) + $SESSION-dog (lane_watchdog.sh -> $DOG_LOG)"
fi

# Only now the brief: typed literally (-l), then Enter as a separate key.
if [ -n "$PROMPT_FILE" ]; then
  msg=$(tr '\n' ' ' < "$PROMPT_FILE" | sed 's/[[:space:]]*$//')
  "$TMUX_BIN" send-keys -t "=$SESSION:" -l "$msg"; sleep 2
  "$TMUX_BIN" send-keys -t "=$SESSION:" Enter
  BRIEF_SENT=1
  say "brief sent from $PROMPT_FILE"
  sleep "$POST_BRIEF_SECS"
  case "$(pane | after_echo "$msg" | classify)" in
    AUTH-FAIL)   die 22 AUTH-FAIL "the lane's credential was rejected after the brief (account '${ACCOUNT:-default}')" ;;
    USAGE-LIMIT) die 23 USAGE-LIMIT "account '${ACCOUNT:-default}' hit its usage limit on the first turn" ;;
  esac
fi

say "attach: tmux attach -t $SESSION"
exit 0
