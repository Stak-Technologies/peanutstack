# peanutstack

A small stack of Claude Code plugins for people who run long, multi-step coding work with agents:
keep a session's state when context runs out, work through a list of fixes at the right weight,
collect review answers on a tested HTML page, clean up old worktrees and tmux sessions, and run
unattended CLI sessions that you can actually tell are working.

It is one marketplace. Install the whole stack, or only the plugins you want.

> **Unofficial, no support.** Published as-is under the MIT license. Not made or endorsed by Anthropic.

## The plugins

| Plugin | What it gives you | When you use it | Depends on |
| --- | --- | --- | --- |
| [session-continuity](plugins/session-continuity/README.md) | `/checkpoint` and `/checkpoint-resume`, a plain-language session briefing, pause and resume of background work, an unattended `/run-autonomously` mode, automatic git-state breadcrumbs | Before `/clear`, a break, a restart, or handing work to a fresh session | nothing |
| [batch-fix](plugins/batch-fix/README.md) | Triage of a fix list into small, medium and large items (or full rigor for every item), a shared-resource lock, a test-run guard | You have a bug list, smoke-test results or review findings to work through | plan-to-prod |
| [review-artifacts](plugins/review-artifacts/README.md) | Tested HTML pages: answer pages for questions, smoke-test checklists, clickable flowcharts, a results brief for experiments | You need someone's verdict on a list of items, or a manual test pass | nothing |
| [repo-hygiene](plugins/repo-hygiene/README.md) | Read-only audits of git worktrees and tmux sessions, a finish-then-clean-up skill, shared ignored files across worktrees | Worktrees and sessions have piled up and you want to know what is safe to remove | nothing (the two audits need the separate cleanup_scan engine; its README says how) |
| [agent-lanes](plugins/agent-lanes/README.md) | Unattended CLI sessions ("lanes") in tmux, two monitors that tell progress from a stall, usage notices, pause and resume, a phase-by-phase plan runner | You want agents to work for hours without watching the screen | nothing (the plan runner works best with plan-to-prod) |
| [plan-to-prod](https://github.com/Stak-Technologies/plan-to-prod) | Look for existing code first, write a tested plan, have an independent agent attack it, build in stages, run a release gate | Before building a feature or a non-trivial fix | nothing |
| [peanutstack](plugins/peanutstack/README.md) | Nothing of its own: installing it installs all of the above | You want everything in one step | all of the above |

plan-to-prod lives in its own repository. It is listed here, pinned to a tested commit, so that
plugins which depend on it can install it from this one marketplace.

## Install

```
claude plugin marketplace add Stak-Technologies/peanutstack
claude plugin install peanutstack@peanutstack
```

The first line adds the catalogue from GitHub and installs nothing. The second installs the bundle,
which means every plugin. New to this? Start with one plugin instead, for example
`claude plugin install session-continuity@peanutstack` or `review-artifacts@peanutstack`; any
dependencies install with it. agent-lanes and batch-fix start agents that spend model usage, but only
when you ask them to.

Inside a session the same commands work as `/plugin marketplace add ...` and `/plugin install ...`.
Claude Code lists a plugin's commands and skills with the plugin's name in front, for example
`/session-continuity:checkpoint`; type that form if the short one is not offered.

If you already installed plan-to-prod from its own marketplace, keep one copy: uninstall one of them
(`claude plugin uninstall plan-to-prod@<marketplace>`) so its skills are not listed twice.

The install commands fetch from GitHub, not from a clone. To install from a clone, add its folder as
the marketplace instead: `claude plugin marketplace add ./peanutstack`. To try one plugin without
installing anything, run `claude --plugin-dir plugins/<name>` from the clone's top folder. That loads
only that plugin and none of its dependencies, so the bundle has nothing to try this way.

## How the pieces fit

```
 idea
  |
  v
 plan-to-prod ........ prior-art search -> plan with tests -> independent red-team
  |
  v
 agent-lanes phase-run  per phase: builder -> separate tester -> separate reviewer
  |                     (as subagents, or one tmux lane per stage with monitors on it)
  |-- review-artifacts   questions and smoke tests go on a page you answer
  |-- batch-fix          the findings that come back are triaged and fixed
  |-- session-continuity /checkpoint whenever the context or the day runs out
  v
 plan-to-prod ........ release gate: one verdict on the exact commit you ship
  |
  v
 repo-hygiene ........ remove the worktrees, branches and sessions the work left behind
```

Every plugin also works on its own. A plugin that can use another one says so ("if X is installed")
and skips that step when it is not there.

## Privacy

Nothing phones home. No plugin sends usage data, telemetry or your files to the authors or to any
third-party service. The only network calls are ones you would make yourself:

- `git`, and `gh` when it is installed and signed in, talking to your own git host (repo-hygiene,
  the session briefing, smoke-test checklists).
- agent-lanes `lane.sh --account` checks that a login works with one token-count request to
  Anthropic's API, which generates nothing. Notifications run only the command you set in
  `NOTIFY_COMMAND`; without it they are written to a local log.
- The review pages load nothing from the network. Dictation, if you use it, is your browser's own
  speech service.

What each plugin writes, and where:

| Plugin | Writes |
| --- | --- |
| session-continuity | Checkpoints, breadcrumbs and pause manifests in `$SESSION_CONTINUITY_DIR`, default `.claude/checkpoints` in your home folder |
| batch-fix | Lock files in `$SHARED_LOCK_DIR`, default `~/.local/state/shared-resource-lock`; the fixes themselves, in your repo |
| review-artifacts | One HTML file per page in a scratch or temp folder, or a `RESULTS_BRIEF.md` where you ask for it; a page is published only through an artifact tool your session already has |
| repo-hygiene | Audit reports in the folder you pass with `--out`; symlinks for worktree-links; the audits delete nothing unless you say so, and clean-session removes a session's worktrees and branches only after checking its work is merged |
| agent-lanes | Logs, lane state, notifications and usage records under `$LANES_HOME`, default `~/.local/state/agent-lanes` |
| plan-to-prod | Plan folders where you tell it to put them (see its README) |

## Requirements

- macOS or Linux. Windows is untested.
- Claude Code CLI. agent-lanes was tested with CLI 2.1.347; it reads the CLI's screen text, so a
  later CLI can break its start-up checks (its README explains).
- `git`, `python3` 3.9 or later (repo-hygiene needs 3.9; the others run on 3.8), `bash`.
- `tmux`, `jq`, `perl` and `uuidgen` for agent-lanes and the tmux audit.
- Only for running this repo's tests: `pytest` and `pyyaml`, Node 22 or later with `jsdom`, and a
  checkout of plan-to-prod. See [CONTRIBUTING.md](CONTRIBUTING.md).

## Limits

- These are workflow aids written for one way of working: many worktrees, tmux, long agent runs.
  They will not fit every setup.
- Agents still make mistakes. The skills add independent checks; you still need to read what gets
  merged.
- agent-lanes depends on the CLI's screen text and flags, which can change between CLI versions.
- Some steps use tools only the Claude desktop app has (publishing a page, listing sessions). Each
  has a plain-CLI fallback, described in the skill.
- Lanes and fix batches spend real model usage. agent-lanes can notify you at a usage threshold.

## Credits and licence

MIT. See [LICENSE](LICENSE). Every plugin in this marketplace is MIT licensed.

Not shipped here, credited with thanks:

- [ponytail](https://github.com/DietrichGebert/ponytail) by Dietrich Gebert (MIT, see its `LICENSE`
  file): a "simplest solution that works" coding mode that pairs well with these plugins. Install it
  from its own marketplace if you want it.
- plan-to-prod's `grill-me` interview skill is adapted from
  [Matt Pocock's skills](https://github.com/mattpocock/skills) (MIT); its licence notice is in that
  skill's file.

See [CONTRIBUTING.md](CONTRIBUTING.md) to help, and [SECURITY.md](SECURITY.md) to report a problem.
