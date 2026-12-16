# batch-fix

Work through a long list of fixes (smoke-test results, a bug list, review findings) at the
right weight, plus two small scripts that keep test runs honest.

## What you get

| Piece | Kind | What it does |
| --- | --- | --- |
| `tiered-fix-batch` | skill | The default. Checks each item is still open, dedupes, sorts items into SMALL (fix directly), MEDIUM (at most one agent) and LARGE (builder + tester + independent review), shows you the triage, then works tier by tier |
| `max-rigor-fix-batch` | skill | Only when you say every item is high-stakes: each item gets a prior-art search, a builder and a separate tester, an independent red-team review, and an end-to-end check where something visible changed |
| `fast-worker` | agent | A cheap Haiku agent for self-contained, deterministic chores (run a command, scan files, format output) |
| `scripts/shared-resource-lock/lock.py` | script | An advisory lock for a resource that two runs must not use at once (a test database, a staging environment) |
| `scripts/test-run-guard/run.zsh` | script | Shell functions `run` (pytest) and `run_jest` that refuse to report when zero tests ran and return the runner's real exit status |

## Install

This plugin depends on [plan-to-prod](https://github.com/Stak-Technologies/plan-to-prod) (for its
`prior-art` agent and its planning skills). The peanutstack marketplace lists plan-to-prod too,
so one marketplace is enough:

```
claude plugin marketplace add Stak-Technologies/peanutstack
claude plugin install batch-fix@peanutstack
```

Installing batch-fix installs plan-to-prod with it. If you already installed plan-to-prod from its
own marketplace, keep one copy (uninstall the other) so its skills are not listed twice. The skills
also say what to do when the `prior-art` agent is not available, for setups that load this plugin
directly from a folder.

## Use

Paste or point at the list and ask in plain words:

- "Here are the smoke test results, go through them" uses `tiered-fix-batch`.
- "These are all high-stakes, give every one the full treatment" uses `max-rigor-fix-batch`.

The triage is always shown before work starts. Unless you ask to approve it first, work starts
right after; redirect it if a call looks wrong.

## Scripts

### Shared-resource lock

```
LOCK=<plugin>/scripts/shared-resource-lock/lock.py      # <plugin> is this plugin's folder
python3 $LOCK acquire --resource test-db --what "nightly e2e" --pid $$   # prints a token, or exits 1 with the holder
python3 $LOCK heartbeat --resource test-db --token <token> &    # keeps it fresh; exits 1 if the lock is lost
python3 $LOCK release --resource test-db --token <token>
python3 $LOCK status [--json] [--peers 'pytest'] [--ports 9000-9010]
```

- Pass `--pid` with a process that stays alive for the whole run (`$$` is your shell). Without it the holder is
  the lock script itself, which exits at once, so the live-holder protection below does nothing.
- Locks live in `$SHARED_LOCK_DIR`, else `$XDG_STATE_HOME/shared-resource-lock`, else
  `~/.local/state/shared-resource-lock`, one `<resource>.lock` JSON file each.
- A lock is taken over only when its heartbeat is more than 10 minutes old **and** its holder
  process is gone. A stale heartbeat with a live holder is reported as a STALL and left alone.
- `renew` and `release` check the token, so a run cannot refresh or remove someone else's lock.
- `--peers` and `--ports` only report; nothing is ever killed.

### Test-run guard

```
source <plugin>/scripts/test-run-guard/run.zsh     # zsh or bash
run "unit" tests/test_a.py tests/test_b.py
# unit | files=2 | collected=14 | 14 passed in 0.31s
run_jest "ui" src/a.test.ts src/b.test.ts
```

From an agent's shell tool, where each command starts a fresh shell, source and run in one line:
`TEST_RUN_GUARD_PYTHON=python3 zsh -c 'source <plugin>/scripts/test-run-guard/run.zsh; run "unit" tests'`.

It fails (non-zero, no pass line) when a path is missing, when two paths were passed as one
space-joined string, when nothing was collected, or when jest matched fewer files than you
named. Set `TEST_RUN_GUARD_PYTHON` to pick the interpreter that has pytest (default `python3`).

## Tests

From the repository root: `python3 -m unittest discover -s tests` (the guard tests need pytest
importable by `python3`, `python`, or `$TEST_RUN_GUARD_PYTHON`).
