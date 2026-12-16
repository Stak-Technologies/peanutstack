---
description: Resume from a saved session checkpoint and restart any background work it paused
argument-hint: "[name]"
---
# /checkpoint-resume

## 1. Find the checkpoint

Run:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/checkpoint_dir.py" --name "$ARGUMENTS"
```

It prints JSON resolved the same way `/checkpoint` resolves it: `file` (this session's checkpoint)
and `file_exists`, `checkpoints` (all saved names, newest first), `latest_auto` (the newest automatic
breadcrumb for this name) and `latest_paused` (the newest pause manifest dir). Use these fields
rather than listing the directory: it is usually outside the project, where listing may need
approval.

If `file_exists` is false, show the `checkpoints` names (resume one with `/checkpoint-resume <name>`)
and stop. If there is no curated checkpoint but `latest_auto` is set, mention it, but do not treat it
as a handoff: it holds git state and no narrative.

Otherwise summarize where the work left off in one paragraph and list the **Next Steps** from the file
verbatim.

## 2. Resume paused background work

If the checkpoint's restart kit names a manifest dir (or `latest_paused` is set and its notes match
this work), resume what it paused, in this order, without
asking unless something is ambiguous:

1. Show the plan: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/resume_work.py" --dry-run <manifest dir>`. It
   lists what relaunches, what it skips because it is already running, and that restarted jobs
   start their deadlines from zero.
2. Check the preconditions the notes name (credentials still valid, Docker running, ports free,
   branch and HEAD unchanged). Fix or report before relaunching.
3. Run it for real: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/resume_work.py" <manifest dir>`. It relaunches
   the stopped processes (or continues frozen ones) and prints the session-side items it cannot do
   from a shell.
4. Do each printed session-side item, using the tools this session has: re-create scheduled jobs
   (`CronCreate`, if available) and message paused subagents (if a messaging tool is available;
   otherwise start a new subagent from its handoff file). If the agent-lanes plugin is installed,
   resume lanes with the commands the restart kit records. Anything you cannot do, list for the
   user.
5. Verify each resumed process or agent is making progress with two independent signals (its output
   growing, new files appearing, CPU time rising, a counter advancing). A live process id alone does
   not prove progress; say "running, progress not yet confirmed" until you have the signals.

Then ask whether to continue with the Next Steps or change direction.
