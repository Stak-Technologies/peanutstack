---
name: run-autonomously
description: >-
  Finish the current task without stopping for the user: a separate advisor agent answers open
  questions, and monitors restart anything that stalls. Use only when the user types
  /run-autonomously, optionally followed by the task or a goal ("by morning").
disable-model-invocation: true
argument-hint: "[task or goal]"
---

# Run autonomously

The user is stepping away. Finish the task (the arguments, or else the current one) without waiting
for them, and lose no time to questions or stalled processes.

## Start

State in a few lines the goal, what "done" looks like, and what you will not do (see Limits). Write
that and the step list to a notes file, and keep it current so a fresh or compacted session can
carry on.

## Questions

When you would have asked the user, spawn a read-only advisor agent on the strongest model
available (Fable if you have it) with high effort. Give it the question, the evidence paths and the
options. Take its recommendation, record question, answer and how to undo it in the notes file, and
continue. Never end a turn on a question or on "shall I continue".

## Monitors

For every long-running job:

- run it in the background so that it always leaves a done marker with its exit code, success or
  failure;
- arm a monitor that reports finish **and** stall (no output growth and no CPU for about 20
  minutes), and re-arm it when it expires;
- schedule one sparse fallback check in case no notification arrives;
- on a stall or crash, stop that job's processes (only ones you started, children first), fix the
  cause and restart it. After two failed restarts, record it and move to other work.

A live process is not progress: check output, files or CPU before saying something is running. Keep
the machine awake if it would otherwise sleep.

## Limits

This skill removes waiting, not permission rules. An advisor agent's answer is never the user's
approval. Anything that needs their explicit yes (merging to the main branch, releasing or
publishing, spending money, sending messages, deleting data, entering credentials, changing access
or security settings) is prepared up to that step and listed for them, unless they already approved
it in this session. Keep going on everything that does not depend on it.

## Finish

Report what is done, what is verified and how, every decision taken for them, and the exact steps
left for them. Stop the monitors and anything else you started.
