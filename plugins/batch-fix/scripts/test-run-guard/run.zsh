#!/usr/bin/env zsh
# test-run-guard: a test runner that cannot report a green it did not earn. Works when sourced
# into zsh or bash.
#
# THE FAILURE MODES IT CLOSES
#   1. zsh does not word-split an unquoted $VAR. `pytest $FILES` with two space-joined paths
#      passes ONE path that does not exist. Every path is checked before anything runs.
#   2. A pytest or jest path filter that matches ZERO tests can exit 0, so a typo'd directory
#      reports success. The guard counts what was collected first and refuses to report on zero.
#   3. A bare "passed" with no scope is not evidence. The collected count is printed in front
#      of the pass count so it cannot be omitted.
#   4. Reading the summary line is not reading the result. The function returns the test
#      runner's own exit status, so a failing run is non-zero even when its output is formatted.
#
# USAGE
#   source <path to this file>
#   run "unit" tests/test_a.py tests/test_b.py              # pytest
#   run_jest "ui" src/a.test.ts src/b.test.ts
#   TEST_RUN_GUARD_PYTHON picks the interpreter for pytest (default: python3).
#
# TWO WAYS A HARNESS STILL LIES
#   1. FORMATTING OUT-SHOUTS THE ERROR. A loop that redirects, greps and pretty-prints turns a
#      loud failure into blank cells in a tidy table, and a table of blanks reads as "no data".
#      Check exit status in verification loops, and never `2>/dev/null` a probe whose emptiness
#      you intend to interpret.
#   2. AN INJECTED CONTROL SHARES A CHANNEL WITH REAL FAILURES. If a deliberate bad-input probe
#      reports through the same marker as a genuine failure, a clean run looks broken and a
#      broken run can hide behind the control. Give the control its own channel, or assert its
#      exact expected failure and subtract it.
#
# COMPANION HABITS
#   * Take baselines from a detached worktree at a named commit, never from a tree a peer may be
#     writing to: the first write, not the first commit, invalidates a baseline.
#   * Mutations assert their anchor before replacing (`count(old) == 1` or abort). A drifted
#     anchor makes str.replace/sed a silent no-op, and every "kill" after it is measured against
#     unmutated code.

run() {
  local label="$1"; shift
  typeset -a S; S=("$@")
  local py="${TEST_RUN_GUARD_PYTHON:-python3}"
  local f
  for f in "${S[@]}"; do
    [[ -e $f ]] || { echo "$label -> MISSING $f"; return 1; }
  done
  local c
  c=$("$py" -m pytest "${S[@]}" --collect-only -q -o addopts= \
        -p no:cacheprovider --no-header 2>/dev/null \
        | grep -oE "^[0-9]+ tests? collected" | grep -oE "^[0-9]+")
  if [[ -z $c || $c -eq 0 ]]; then
    echo "$label -> ZERO COLLECTED, refusing to report"; return 1
  fi
  local out rc r
  out=$("$py" -m pytest "${S[@]}" -o addopts= -q -p no:cacheprovider \
        --no-header -p no:randomly 2>&1)
  rc=$?
  r=$(printf '%s\n' "$out" | grep -E "^[0-9]+ (passed|failed)|^[0-9]+ errors?" | tail -1)
  echo "$label | files=${#S[@]} | collected=$c | $r"
  return $rc
}

run_jest() {
  local label="$1"; shift
  typeset -a S; S=("$@")
  local f
  for f in "${S[@]}"; do
    [[ -e $f ]] || { echo "$label -> MISSING $f"; return 1; }
  done
  local listed
  listed=$(npx jest --listTests "${S[@]}" 2>/dev/null | grep -c .)
  if [[ -z $listed || $listed -eq 0 ]]; then
    echo "$label -> ZERO MATCHED, refusing to report"; return 1
  fi
  if [[ $listed -ne ${#S[@]} ]]; then
    echo "$label -> MATCHED $listed but DECLARED ${#S[@]}, refusing to report"; return 1
  fi
  local out rc r
  out=$(npx jest "${S[@]}" 2>&1)
  rc=$?
  r=$(printf '%s\n' "$out" | grep -E "^(Tests|Test Suites):" | tr '\n' ' ')
  echo "$label | files=${#S[@]} | matched=$listed | $r"
  return $rc
}
