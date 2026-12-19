---
name: summarize
description: >-
  Give the user a brief, non-technical briefing on the current session: what the work is for, where
  it stands, what is blocked, and what only they can decide. Use when the user says "summarize",
  "what's going on in this session", "catch me up", "where are we", asks for a summary of one thing
  ("/summarize the latest updates on this phase"), or comes back to a session after a while. Read-only: it changes nothing, starts nothing and spends nothing.
argument-hint: "[what to summarize]"
---

# summarize

The user may run many sessions and forget the details of one they have not touched lately. Give
them the picture in under a minute of reading: plain words, no jargon, no code, no file paths unless
they ask.

## Topic requested: $ARGUMENTS

If text follows "Topic requested:" above (or the user named a specific thing in their message),
summarize ONLY that thing. Same plain words, same verify rules, gathering only what bears on it. Skip
the four headings in section 3: lead with the answer about that thing in about 150 words or less,
adding a blocker or a decision needed from the user only if it concerns that thing. If it is unclear
what they mean, say which reading you took. If you find nothing about it, say so and where you looked;
do not fall back to the whole-session briefing.

With no topic, brief the whole session as below.

## 1. Gather (read-only, cheap)

Use what is already in the conversation first. Only if the conversation is thin or was just resumed,
check the session's own records, in this order, and stop as soon as you can answer:

1. The session checkpoint, if this plugin's `/checkpoint` wrote one. Find it with
   `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/checkpoint_dir.py"`: it prints JSON with `file` and
   `file_exists` for this session's checkpoint and `latest_auto`, the newest automatic breadcrumb.
2. Any plan, status or handoff files the session has been working from (newest first).
3. Git state of the working directory: current branch and `git log --oneline -5`.
4. The open pull request, only if a tool for it is available: a pull-request status tool if this
   session has one, else `gh pr view --json title,state,url` if the GitHub CLI is installed and
   signed in. If neither is available, skip this line silently.
5. Anything running in the background that the conversation already knows about. Do not start,
   stop or poll anything.

Never run tests, paid jobs, agents or scripts beyond the read-only lookups above to answer. If
something cannot be known without running it, say so.

## 2. Verify before saying "running" or "done"

- "Running" needs evidence of progress (output growing, new files, a counter moving), not just that
  a process exists. If you only know it is alive, say "I haven't confirmed it is making progress".
- "Done" needs the result seen, not assumed. If a file was written but nobody looked at it, say
  "written, not checked".
- If you did not check something, say so.

## 3. Write the briefing

About 150 words. Use exactly these four headings, one to three short lines each:

**What this is**: what the work is for and why it matters, in everyday language. Use an analogy if
the mechanism is technical. Define any unavoidable term in one plain clause.

**Where it stands**: what is finished, what is happening now, and the headline result in one line
(numbers only if they are the point).

**What's stuck or risky**: anything blocked, failing or waiting on someone. Write "nothing" if
nothing.

**What I need from you**: the specific decisions only the user can make, each as a plain question
with what each answer would mean. If none, say "nothing, safe to leave".

## Rules

- Short sentences, plain verbs. No acronyms without a plain-words gloss, no branch or PR numbers
  unless the user needs them to act, no code, no tool names.
- Lead with the most important thing. Do not narrate how you gathered the information.
- If the session covers several unrelated workstreams, give one line per workstream under "What this
  is" instead of one long block.
- Honest over reassuring: failures, unconfirmed claims and lost data are stated plainly.
- Do not offer follow-up work, start anything, or update any plan. If the user wants detail, they
  will ask.
- Add one closing line only if the user would otherwise have to hunt for it: where the full detail
  lives (the checkpoint file, or the file the session works from).
