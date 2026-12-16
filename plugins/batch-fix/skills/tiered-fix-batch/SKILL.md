---
name: tiered-fix-batch
description: >-
  Given a long list of things to fix (smoke-test results, a bug list, review findings, a
  pile of follow-up tasks, anything with many discrete items), triage every item into a
  complexity tier (small / medium / large) and execute each tier with ceremony matched to
  its actual stakes: small items are fixed directly with no agent, medium items get at most
  one agent, and only genuinely large and high-stakes items get the full builder + tester +
  red-team pipeline. Use whenever the owner pastes or points at a batch of fixes ("go through
  this list", "here are the smoke test results", "there's a lot to fix here") and has not said
  every item is equally high-stakes. This is the DEFAULT batch-fix skill; use
  max-rigor-fix-batch only when the owner explicitly asks for the full treatment on every item.
---

# Tiered fix batch

Turns a raw list of things to fix into an executed set of changes, at a ceremony level matched
to each item's actual complexity and stakes, not a uniform process applied to everything
because "it's all one batch". "The owner" below means the person who handed you the list.

**Why this exists:** a full multi-agent pipeline (builder, tester, red-team) on every item of a
batch costs far more time and tokens than a fix that deletes one line deserves. Triage first, show
the triage, then execute each tier at its own weight.

## Step 1: recover and normalize the input

Turn whatever was handed to you into a flat list of discrete, addressable items.

- **A smoke-test checklist export** (if the review-artifacts plugin is installed, its
  smoke-test checklist produces one): one item per FAIL or PARTIAL row, plus one item per
  free-text note attached to a PASS. A note under a passing item is often a real follow-up,
  not commentary, so read every one.
- **A set of follow-up tasks or suggestion chips** your environment created earlier: if their
  contents are not in your current context, recover them from wherever they were recorded (a
  saved session note, a task list), or ask the owner which ones they mean. Never invent an
  item's content from a vague memory of the session.
- **A raw bug list, pull-request review comments, or code-review findings:** one item per
  finding.

**Verify each item is still open before triaging it.** Batches often sit for a while, and other
work fixes things in the meantime. Read or grep the relevant code before spending a triage slot
on something already fixed. Cut anything confirmed resolved and say so: "already fixed,
verified at file:line". Never drop an item silently.

**Dedupe.** Several report items are often the same underlying bug in different words (a
PASS-with-note and a separate FAIL describing one symptom). Collapse them into one work item
and cite every source that mentioned it.

## Step 2: classify every item

Two axes, both matter:

- **Complexity tier** decides how much agent ceremony the item gets (below).
- **Type or theme** decides how items are batched for execution (Step 4). Items that touch the
  same pattern ("swap this border token on N inputs", "rename this button on N banners") are
  grouped and fixed together in one pass, even if they came from different report rows.

### SMALL: direct, no agent, batch many into one sitting

- A style-only change with an obvious existing token to reuse (colour, border or spacing swap,
  especially when a sibling component already does it the right way: grep for the pattern
  first).
- A button or label rename, or removing a stray or duplicate element.
- A one-line logic fix whose root cause is obvious from reading the code.
- A stale test assertion after a refactor: fix the assertion to match the new, already correct
  shape. If the test is genuinely inapplicable (for example a wall-clock timing assertion that
  measures how busy the computer is, not correctness), **delete it**, never skip or xfail it,
  and say why in the commit body.

Do these yourself with Read, Edit and Bash, one item (or one same-type group) at a time. Run only
the directly relevant test file after each, and commit with a scoped message. No subagent. No
prior-art search unless something suggests a reusable component or helper already exists; then
a quick grep is cheaper than guessing wrong.

### MEDIUM: at most one agent, no pairing, no red-team

- A real bug whose root cause is not obvious yet and needs tracing through a few files.
- An item that looked small in Step 1 but turned out not to be once you opened the code.
  Reclassify it openly; do not force it into SMALL to avoid admitting the estimate was wrong,
  and do not escalate it to LARGE out of caution it does not need.
- A UI or flow bug bounded to one component or feature, not touching high-consequence logic
  (billing, permissions, data that is hard to restore) and not touching a shared state machine
  other features depend on.

Prefer doing it yourself; that is usually faster than spawning and waiting on an agent. Use a
single agent only when the investigation is long enough that running it in the background
while you work the rest of the batch is a real time win, or when it needs a fresh, uncluttered
context. **Never** run a paired builder + tester or an independent red-team for this tier.

### LARGE: the full pipeline

Reserve this for items that are genuinely complex **and** high-stakes:

- New or redesigned state-machine-shaped logic with several interacting states and
  cross-cutting business rules.
- Logic where a wrong result is costly or hard to undo (billing, permissions, data migrations).
- A confirmed regression with a wide blast radius: many call sites, many entities, or a bug
  class (for example "a date parsed in the wrong time zone") that likely recurs elsewhere.
- Anything spanning several files or subsystems where a wrong fix could quietly reintroduce the
  original bug in a different shape.

For these, run the same per-item pipeline as the max-rigor-fix-batch skill in this plugin
(its Step 2):

1. If the item adds new UI or logic that might already exist, dispatch the `prior-art` agent
   from plan-to-prod first. If plan-to-prod is not installed, do the search yourself: grep the
   repo, its other branches and worktrees by concept and by component name, not only by the
   feature's own words, and report which places you searched.
2. A builder agent implements the fix; when it reports done, a separate test agent writes and
   runs tests against that finished change (not in parallel with the builder).
3. An independent red-team review by a fresh agent that did not write the fix.
4. An end-to-end or visual check when the item changes behavior a person needs to see.

If one item is big enough to need a written plan of its own, write it with the `dev-plan` skill
and review it with the `plan-red-team` skill (both from plan-to-prod) before building.

Do not dilute this item's rigor because it is one line in a larger batch, and do not let the
other tiers' brevity make you shy about giving it the full treatment.

If you are genuinely unsure between MEDIUM and LARGE, say so when you present the triage in
Step 3 instead of silently picking one.

## Step 3: show the triage before executing anything

**Non-negotiable.** Show the owner which items landed in which tier, briefly why, and which
type groups you will batch together, before spending real tokens on execution. A short grouped
list is enough; no essay per item.

Unless the owner asked to approve the triage first, you do not need to wait for a reply: show
the grouping, then proceed, and let the owner redirect if a call looks wrong. The grouping must
be visible first, every time.

## Step 4: execute tier by tier

Order: **SMALL first, MEDIUM next, LARGE last.** Small items close fast and shrink the visible
batch; large items take longest and their outcome sometimes reshapes an item filed elsewhere.

- Within a tier, batch same-type items into one pass instead of round-tripping through each.
- Track the batch in your task list tool, if your environment has one: one task per tier or
  group, marked in progress and completed as you go, so nothing is lost and the owner has a
  progress view without asking.
- Commit each group as it lands, with scoped messages; do not let uncommitted work pile up
  across tiers. If an agent landed work on a separate branch or worktree, merge it in by the
  repo's usual conventions before starting fresh work on the same files.
- Run the directly relevant tests for each fix as it lands, not only at the end. To make a
  test run's result hard to misread, you can run it through the guard in this plugin, in one
  command (each shell command starts fresh, so source and run together):
  `zsh -c 'source ${CLAUDE_PLUGIN_ROOT}/scripts/test-run-guard/run.zsh; run "<label>" <test paths...>'`
  (`run_jest` instead of `run` for jest; `bash -c` works too). `${CLAUDE_PLUGIN_ROOT}` is this
  plugin's folder, two levels above this skill's folder. Prefix
  `TEST_RUN_GUARD_PYTHON=<interpreter>` when the interpreter with pytest is not `python3`. The
  guard refuses to report when nothing was collected and returns the runner's real exit status.

## Step 5: close the loop

- Run the full test suite once, after every tier is done.
- If the batch came from follow-up tasks or chips your environment tracks, mark them resolved
  (for example with a dismiss tool, if available) with a one-line reason.
- If the batch came from a published checklist, offer to update it with a "round N
  verification" that reflects what changed.
- Summarize what shipped, grouped by the same tiers you opened with, so the close mirrors the
  open and the owner can see the whole arc at a glance.

## Related

- max-rigor-fix-batch (this plugin): for when the owner says every item is high-stakes and
  should skip triage.
- plan-to-prod: provides the `prior-art` agent, and the `dev-plan` and `plan-red-team` skills
  for an item that needs its own plan. It is a declared dependency of this plugin. If it is not
  installed, the LARGE tier still works: search for prior art yourself as described above, and
  for an item that needs a plan, write a short one and have a fresh agent critique it before
  building.
