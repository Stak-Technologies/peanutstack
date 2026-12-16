---
name: results-brief
description: >-
  Create and maintain RESULTS_BRIEF.md, a compact plain-language log for any body of work that runs a
  series of experiments or analyses labelled E1, E2, E3 (or similar). Use when starting such a series,
  when an experiment completes and its findings doc is being updated, or when the owner asks "where are
  we on the experiments", "summarize the experiment results", or wants a fresh session brought up to
  speed on a run of experiments. One short entry per experiment; it doubles as a check that decisions
  made match the pipeline, config and code actually in use.
---

# Experiment results brief (RESULTS_BRIEF.md)

For any body of work that runs a series of experiments or analyses (labelled E1, E2, ... or similar),
keep one compact **RESULTS_BRIEF.md** next to the detailed findings or experiment docs. It is the
skimmable log, and the file to hand a fresh session so it can catch up quickly.

- **One short entry per experiment, in plain language:** the **label**, a brief **what was tested**, a
  brief **what was found**, and a brief **what was decided**, plus a link to the detailed doc for the
  technical depth.
- Keep each entry to a line or two. The full detail lives in the findings docs, not here.
- Update it in the same pass that updates the detailed docs, as each experiment completes.
- Use it as an alignment check: if a decision recorded here is not reflected in the pipeline, config
  or code actually in use, that mismatch is worth raising.
- Name it `RESULTS_BRIEF.md` unless the project already uses another name, and place it next to the
  findings or experiment docs.

## Entry shape

```markdown
## E3: <short name>
- Tested: <one line>
- Found: <one line, with the key number if there is one>
- Decided: <one line>
- Detail: <path to the findings doc>, section E3
```

If there are no findings docs yet, create the brief anyway and fill the detail link when the doc
exists.
