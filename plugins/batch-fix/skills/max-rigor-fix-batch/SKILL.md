---
name: max-rigor-fix-batch
description: >-
  Given a list of fixes the owner has said are ALL complex or high-stakes, run EVERY item
  through the full pipeline (prior-art search, a builder agent plus a separate test agent,
  and an independent red-team review) with no complexity triage. Use only when the owner
  explicitly asks for the expensive, thorough treatment on a whole list ("run the full agent
  suite on all of these", "these are all complex, I want the full treatment", "no shortcuts on
  this batch"). For a mixed list where some items are small and some large, use
  tiered-fix-batch instead: that is the default, and this skill is the deliberate,
  explicitly requested exception.
---

# Max-rigor fix batch

The sibling of tiered-fix-batch (this plugin), for when the owner (the person who handed you the
list) has already decided every item deserves the expensive treatment: no triage, no
small/medium/large sorting. Every item gets prior art, a builder + tester pair, and an
independent red-team review, the same as the LARGE tier there.

**Only use this when the owner has said so explicitly for the whole list.** Otherwise that is
tiered-fix-batch's job; do not default to maximum ceremony just because a batch of fixes came
up. Over-applying this skill is the exact failure the pair exists to prevent. If a batch arrives
with no stated rigor level, ask which one the owner wants: the cost difference is real and worth
one question.

## Step 1: normalize the input into independent items

Same as tiered-fix-batch Step 1: turn whatever you were handed (a list, a checklist export, a set
of follow-up tasks) into discrete items, verify each is still open (read or grep before spending a
full pipeline on something already fixed), and dedupe near-identical reports into one item that
cites every source.

No complexity classification: every surviving item goes through the full pipeline. If an item
turns out to be trivially small (a one-line rename), still run it through; that is what was asked
for. Say so plainly when you report it ("this one was a one-liner; ran the full pipeline anyway as
you asked") so the owner can recalibrate next time.

## Step 2: per-item pipeline

For **every** item, in this order:

1. **Prior-art search.** Before any new code is written, dispatch the `prior-art` agent from
   plan-to-prod. It is read-only and returns a reuse verdict (EXACT, NEAR, ADJACENT or NONE) with
   file:line. If plan-to-prod is not installed, do the search yourself: grep the repo, its other
   branches and worktrees by concept and by component name, not only by the item's own words,
   and record which places you searched. Skip this step only for a pure bug fix in code you are
   already touching that adds no new component, helper or route, and say so.
2. **Builder agent + test agent.** The builder implements the fix; a separate test agent writes
   and runs the tests for it: unit and regression tests, plus integration or contract tests when
   the item touches an I/O boundary or an external provider. If your environment lets agents
   message each other directly (for example a SendMessage tool), run them as named peers: the
   builder reports what changed, the tester reports pass/fail, the builder iterates, capped at a
   few round trips, and a stalled pair escalates to you. Otherwise run them in sequence: builder,
   then tester, then a fresh builder with the tester's report if anything failed. The tester
   reports counts, not just "passed"; the test-run guard in this plugin
   (one command: `zsh -c 'source ${CLAUDE_PLUGIN_ROOT}/scripts/test-run-guard/run.zsh; run "<label>" <paths...>'`,
   where `${CLAUDE_PLUGIN_ROOT}` is this plugin's folder, two levels above this skill's folder)
   prints the collected count in front of the result and refuses to report on zero. Whichever
   way they run, the tester's results must come from the builder's finished change, not from a
   run started while the builder was still editing.
3. **Independent red-team**, once the pair reports done and green: a fresh agent that did not
   write the fix reviews the diff for unstated assumptions, missed edge cases, weak assertions, and
   partial failures (for example a write that succeeds while its response fails, so the caller sees
   an error for work that was actually done). Rate findings critical, material or minor. Reconcile them in one pass: accept and fix,
   or record each dismissal with a one-line reason. An unresolved critical blocks the item;
   escalate to the owner instead of shipping around it.
4. **End-to-end or visual check** when the item changes behavior a person needs to see, using the
   project's own e2e or visual smoke process. Skip it only for items with no user-visible
   surface, and say so.

## Step 3: overlap items, do not serialize the whole batch

Items are independent. As soon as item N's red-team clears, start item N+1's prior-art search and
builder + tester pair, rather than waiting for item N's end-to-end check, which can run
concurrently. If an end-to-end finding on item N is severe enough to change how item N+1 should be
designed, stop and reconcile with the owner before N+1 goes further; do not let it quietly absorb
a defect that should have changed its own approach.

Track every item's stage (prior art, build and test, red-team, end-to-end, merged) in your task
list tool, if your environment has one, or in a short table you keep updated. This pipeline runs
many agents at once, and losing track of which item is where is the main risk.

## Step 4: merge discipline

When several agents share one worktree, check `git status --short` before any `add` or `commit`,
and hand off the index explicitly rather than assuming it is clear. Merge each item as its
pipeline completes instead of batching every merge to the end: a finished, green, reviewed item
should not sit unmerged waiting on a slower sibling.

If two items' runs need the same shared resource (a test database, a staging environment), take
the lock in this plugin around each run so they cannot corrupt each other's data:
`python3 ${CLAUDE_PLUGIN_ROOT}/scripts/shared-resource-lock/lock.py acquire --resource <name> --pid $$`
(`--pid` must be a process that lives for the whole run, else the live-holder check is void) prints a token or exits 1 with the holder's details; `release --resource <name> --token <token>`
when done. Run it with `--help` for heartbeat and status.

## Step 5: report back per item, not just in aggregate

The owner asked for every item to come out right, so the report has to let them check that, not
take your word for it. For each item: what changed, what the red-team found and how each finding
was resolved, which tests cover it, and its merge status. Do not compress this into "N items
shipped"; that defeats the reason this skill costs more than tiered-fix-batch.

## Related

- tiered-fix-batch (this plugin): the default; use it unless the owner explicitly asked for
  maximum rigor on the whole list.
- plan-to-prod: provides the `prior-art` agent used in Step 2. Its `dev-plan` skill describes the
  same build, test and review stages in more detail. It is a declared dependency of this plugin;
  the steps above say what to do without it.
