---
name: phase-run
description: >-
  Run a reviewed development plan phase by phase as short, single-job agents linked by handoff files: a
  builder, then a different tester, then a different reviewer (every phase, or once at the end of a lite
  plan), each long job given an end marker and a deadline. Stages run as plain subagents, or each in an unattended tmux lane started with
  this plugin's lane.sh. Reads the plan folder format of the plan-to-prod plugin (schema 1), if installed.
  Use when the user says "execute the plan", "run phase 2", "run the plan in lanes", "build this plan stage
  by stage", or "keep the plan running unattended". Not for writing or reviewing a plan, and not for one
  lane with no plan (use the cli-lanes skill in this plugin).
---

# Run a plan phase by phase

You are the runner. You do not write the plan's code yourself: you start one short agent per stage, wait
for its handoff file, check it, and start the next. The plan says what to build; this skill says how to
drive it to the end without trusting anything you have not checked.

The plan format, the stage chain and the handoff file format belong to the plan-to-prod plugin: if
plan-to-prod is installed, read its dev-plan guidance first, in particular executing.md beside dev-plan's
SKILL.md (stages, briefs, handoff files, autonomy and hard stops). This skill does not repeat it. It adds
the runner's loop, a lane runtime, what to do when a stage does not hand off, and a fallback with no lanes.
Without plan-to-prod installed the rules below still hold; the plan folder must still have the shape in
"What it reads from the plan", and "If plan-to-prod is not installed" (below) gives the minimum you then
need.

## Rules

1. **The builder never certifies its own work.** Each phase gets a builder, then a different tester, then a
   different reviewer, each a fresh agent. If an independent tester or reviewer cannot be started, stop
   and tell the user. Never test or review in its place.
2. **One stage, one fresh agent, one deliverable.** It starts from files (the Charter, the phase spec, the
   previous handoff), writes its handoff file last, and exits. Start a new stage rather than continue a
   long conversation: every turn re-reads the whole context.
3. **A stage is done when its handoff exists and its evidence holds.** The handoff quotes each command it
   ran with the command's literal last lines. "Tests pass" with no output is "not verified": the stage
   is unfinished.
4. **Never trust a notification alone.** A finished job may not announce itself and a wedged one never
   does. Every long job (a test suite, a build, a wait) leaves an end marker with its exit code, success
   or failure, and has a deadline: `( trap 'echo $? > job.done' EXIT; <command> > job.log 2>&1 ) &`. Read
   the marker; silence proves nothing.
5. **Alive is not progressing.** Say "progressing" only with two independent signals, named, with
   numbers: output grew, new result files, CPU time rose, the job's own counter advanced. One moving
   signal is not progress; one still signal is not a stall (output comes in bursts). If you only know a
   process exists, say exactly that.
6. **Stop children before parents.** Stopping a parent alone leaves its worker running and writing. For
   a lane: its watchdog, then its monitor, then the lane.
7. **The tester never edits production code to make a test pass; the builder never edits a test to make
   it pass.** A test that is wrong is reported in the handoff with the reason, and you decide.
8. **At most three fix rounds per phase.** A fourth problem is yours to rule on (split the phase,
   re-scope, or stop for the user), not another retry.
9. **Model and effort are set explicitly** on every agent and every lane, from the plan's roles. Never
   rely on what a new agent inherits.

## What it reads from the plan

Only these fields. Anything else in the plan is ignored by this skill.

| Where | Field | Used for |
| --- | --- | --- |
| `00-context.md` or `PLAN.md` front matter | `schema` (must be 1), `tier` (`lite`, `standard`, `full`), `status` | refuse anything but schema 1; lite runs review once; set `executing` |
| Charter | `## Charter` | pasted verbatim into every brief |
| merge policy | `merge_policy.depth` | what you merge at a phase boundary (below) |
| execution | `execution.autonomy` (`stop-at-each-phase` or `autonomous`) | stop after each phase, or run on |
| execution | `execution.models`, `execution.orchestrator` | role to model; the runner's own role (optional) |
| execution | `execution.phase_models.<P>` keys `phase`, `test`, `red_team`, `est_pct` | model and effort per stage; rough size |
| execution | `execution.budget.stop_pct` (optional) | where to stop on usage |
| phase spec | `Blocked by`, `Exit tests`, `Out of bounds for this phase`, `Prior-art targets` | order, done condition, brief |
| lite plan | `## Scope` | phase order and exit tests (no phase specs) |
| execution | `execution.prior_art` key `per_phase` | when it says required, run the prior-art stage in every phase |
| review record | `red_team.yaml` `status`, `open_criticals` | the execute gate |

**Roles.** A value is `<role>/<effort>`. The role is `strong`, `standard` or `cheap`, mapped to a model by
`execution.models`, else by the defaults strong=opus, standard=sonnet, cheap=haiku; a value may also
name a model directly (`opus/high`). Effort is one of low, medium, high, xhigh, max. Build uses the
phase row's `phase`, test uses `test`, review uses `red_team`.

An execution block this skill can run (two phases):

```yaml
execution:
  autonomy: stop-at-each-phase
  models: {strong: opus, standard: sonnet, cheap: haiku}
  orchestrator: standard/medium
  phase_models:
    P1: {phase: strong/medium, test: standard/medium, red_team: strong/high, reason: "new module and its tests"}
    P2: {phase: standard/medium, test: standard/low, red_team: strong/medium, reason: "small wiring change"}
```

```yaml
merge_policy:
  depth: to-plan-branch
```

**At each phase boundary, by depth.** `feature-only`: every phase commits on the plan branch and you merge
nothing; at the end push it and open one pull request into the integration branch (or tell the user it
is ready). `to-plan-branch`: each phase has its own branch cut from the plan branch; merge it into the
plan branch once its exit tests are green and its review has no open critical. `to-integration`: the same,
then merge the finished plan into the integration branch. `to-production`: never without the user's yes
on that pull request. Never bypass branch protection at any depth.

## Before the first phase

1. **Gate.** If plan-to-prod is installed, run its checker with `--gate execute`, exactly as dev-plan's
   guidance shows (the plan_lint.py in its scripts folder), and quote its last line. Exit 0 is the only
   pass. If plan-to-prod is not installed, check by hand that `red_team.yaml` says `status: reconciled`
   with `open_criticals: 0` and the front matter says `schema: 1`, and tell the user the gate was checked
   by hand, not by the script.
2. **Runtime.** Subagents (below) by default. Lanes ([lane-runtime.md](lane-runtime.md)) when the work
   should keep going with no session open, or stages are long. You can mix: one stage in a lane, the
   next as a subagent.
3. **Usage, optional.** If the plan sets `budget.stop_pct`, check usage at each phase boundary: with a
   usage tool, if your client has one, or, if this plugin's usage records are set up (cli-lanes skill,
   "Usage threshold"), with
   `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/usage_watch.py --account <label|default> --once --dry-notify`,
   which prints one reading. At or above `stop_pct` is a hard stop. With neither, say usage was not
   checked.
4. **Branch.** Code goes on one branch made for the plan, cut from the integration branch (for example
   `plan/<plan-slug>`), never straight onto it. With `to-plan-branch` each phase also gets its own branch
   cut from that one. Stage agents commit their own work.
5. Set the front matter `status: executing` and make sure `<plan-dir>/sessions/` exists. If the plan folder
   is inside the repository, commit its `sessions/` files and status changes on the plan branch at each
   phase boundary: they are the run's record, not a change to the code the Charter protects.

## Each phase

Order: phase specs by their `Blocked by` lines (a lite plan: the `## Scope` rows, top to bottom). For each
phase, run the stages in the order the plan-to-prod executing.md gives when plan-to-prod is installed:
prior-art, build, test, review, then fix rounds. A lite plan runs review and fix once, after its last
phase, on the whole diff, at the strongest `red_team` role in its rows.

| Stage | Agent | Model and effort |
| --- | --- | --- |
| `prior-art` | search for code to reuse; changes nothing, and you save its report as its handoff (plan-to-prod's prior-art agent if plan-to-prod is installed) | that agent's own; otherwise `standard/medium` |
| `build` | builder: code and the tests the spec lists | the row's `phase` |
| `test` | a different agent: runs the exit tests, adds missing failure and regression cases | the row's `test` |
| `review` | a different agent: reviews the frozen diff against the Charter and the spec | the row's `red_team` |
| `fix1`..`fix3` | a fresh builder for the review's findings; then `test` and `review` again on the new diff | the row's `phase` |

For every stage:

1. **Write the brief** to `<plan-dir>/sessions/<phase>-<stage>-brief.md`: the Charter verbatim; the one
   deliverable and how it is checked; the phase spec path (a lite plan: its `## Scope` row) and exit test ids; the handoff to read and the
   handoff to write, `<plan-dir>/sessions/<phase>-<stage>-handoff.md`; what is out of bounds and where an
   out-of-scope find goes; the worktree as an absolute path; "write the handoff file last, then stop". A
   stage that writes code also gets the project's comment rules, if it has any. Record the commit each
   phase starts from in the execution log: the review stage reviews `git diff <start>..<head>`, frozen.
   A lite plan's single review uses `all` as its phase: `all-review`, `all-fix1`.
2. **Start it** in the chosen runtime, with the model and effort from the table.
3. **Wait for the handoff file**, never for a message: a subagent's handoff is there when the call
   returns; a lane's, see [lane-runtime.md](lane-runtime.md).
4. **Check it.** Its `**State:**` line says done, partial or blocked. Read the evidence (rule 3). For
   `test`, any previously green test now red blocks the phase. For `review`, a critical finding gets a
   fix round, and material findings are fixed in that round (or one of their own, inside the bound of
   three); minor findings go into your report.
5. **Log it**: one line in `<plan-dir>/sessions/execution-log.md` (stage, model, state, handoff path); a
   decision you made without asking goes in `<plan-dir>/sessions/decisions.md` (what, why, how to undo).

Then the phase boundary: merge by depth (above), check usage if the plan asks, and with
`stop-at-each-phase` stop with a short plain-language summary of what the phase did and what the review
found. With `autonomous`, go on; only a hard stop halts the run.

## Starting a stage without a lane

Use your client's subagent tool (in Claude Code, the Agent tool): one call per stage, with the model and
effort set on the call, and a prompt that is the brief file's path plus "read it and do what it says".
The agent's reply is not the record; its handoff file is. If it returns and the handoff file is missing,
start one fresh agent with the same brief plus "the previous attempt left no handoff: check `git log` and
the worktree first". If that one also leaves none, it is a hard stop. If your client cannot set a model
on a subagent, record which model actually ran.

Long work inside a stage (a full suite, a build) runs in the background with an end marker and a
deadline (rule 4), and is checked by its marker, not polled in a tight loop. If your permission settings
refuse a compound shell command like the one in rule 4, put it in a small script file and run that.

## Starting a stage in a lane

See [lane-runtime.md](lane-runtime.md): one-time setup, launch, wait, collect, and what to do for each
state a lane can be found in.

## Hard stops and notices

Hard stops are the plan-to-prod list (executing.md, "Autonomy and hard stops"), if plan-to-prod is
installed: a merge past the depth, anything metered or irreversible, a missing prerequisite, an
unresolved critical, a change to the Charter. Add the runner's own: a permission prompt (never answer
one for the user), a rejected login, a folder the CLI does not trust, and a stage that left no handoff
twice.

On a hard stop:

1. Append an entry to `<plan-dir>/sessions/NEEDS-HUMAN.md` for the user: what is needed in plain words,
   the exact action to take, your recommendation where there is a choice, and what keeps running.
2. Send one notice. It always goes to `$LANES_HOME/notifications.log`, and to `NOTIFY_COMMAND` if the user
   set one (see this plugin's README.md, "Notifications"):

   ```bash
   python3 ${CLAUDE_PLUGIN_ROOT}/scripts/lanes_common.py notify --source phase-run --session <plan-slug> "<one plain sentence and where to look>"
   ```

   One notice per stop. No reminders, and no notice for things nobody has to act on (a slow stage, a
   finished phase).
3. Keep working on everything the stop does not block. When nothing is left, stop and say so.

## If plan-to-prod is not installed

- Stage order is the table in "Each phase", top to bottom.
- A handoff file has at least: `- **State:** done | partial | blocked`, the branch and commit, the files
  changed, each test command with its literal last lines, the next step, and open issues.
- Hard stops: a merge past `merge_policy.depth` or any merge to production; spending anything metered or
  doing anything irreversible; a missing prerequisite (an environment or credential you cannot reach); an
  unresolved critical finding; a change to the Charter. Plus the runner's own ("Hard stops and notices").
- The plan's checker cannot run: say every gate was checked by hand.

## End of the plan

For `standard` and `full`: one fresh review of the whole change and one full test-suite run on the exact
commit to be merged, then the close steps. For `lite`: after its one review and fix rounds, one full
test-suite run on the final commit, then the close steps (its `## Verify` section is filled at close).
Status moves to `merged` only when the code is merged; with `feature-only` the plan stays `executing`
until the user merges the pull request, and your report says so. If plan-to-prod is installed, its dev-plan guidance lists them,
and its checker's `--gate close` must pass. Report what was merged, where, and every decision in
`decisions.md`, so the user can overturn any of them.
