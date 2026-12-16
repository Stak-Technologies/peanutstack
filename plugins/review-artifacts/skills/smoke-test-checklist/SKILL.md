---
name: smoke-test-checklist
description: >-
  Generate an interactive HTML smoke-test checklist (Pass/Partial/Fail per item, notes, screenshots,
  progress bar, export to clipboard or download) scoped to the current work: the active branch diff,
  a named pull request, or a plan. Use whenever the owner asks for "a list of smoke tests to run",
  "a smoke test checklist", "smoke tests for this PR/branch", or wants to track pass/fail on manual
  testing.
---

# Smoke test checklist

Produces a self-contained, stateful HTML page for walking through a set of manual smoke tests and
recording the results: one checklist item per user journey, each with a three-way
**Pass / Partial / Fail** toggle and an optional note, a live progress bar, and an **Export results**
button that copies a clean Markdown summary or downloads it. State autosaves in the browser as you go,
so a refresh does not lose progress.

Shared mechanics, nothing to configure per checklist:
- a **dictation** (speech-to-text) mic on every note, using the browser's built-in Web Speech API;
- **screenshots** per item: drag an image onto the card, paste one into the note, or pick a file;
  shown as removable thumbnails, saved with the rest of the state, listed in the export;
- **click-to-copy commands**: a runnable command written in backticks gets its own block with a copy
  button, so the tester pastes it instead of retyping it;
- a **free-form "Anything else you noticed" box** below the last section (and a *Note something else*
  button in the sidebar that jumps to it), for findings no item asked about.

**The free-form findings box is standard; never remove it.** A real smoke pass always turns up things
the checklist did not anticipate (copy that reads wrong, text that is too big, a layout that looks
off), and per-item notes have nowhere to put them. It autosaves under the reserved `__extraNotes` key
and exports as a final `## Anything else you noticed` section.

The files live next to this SKILL.md, in `${CLAUDE_PLUGIN_ROOT}/skills/smoke-test-checklist/`
(`${CLAUDE_PLUGIN_ROOT}` is this plugin's install folder). `template.html` is about 1,800 lines, most
of it shared mechanics below the `// ================================ END EDIT ZONE` line that you
should not touch. Do not read the whole file: search it for `REPLACE` and `EDIT` to find every spot you
change (title, sidebar eyebrow and subtitle, intro callouts, `STORAGE_KEY`, `DATA`, `NOTES_CALLOUT`,
and the download filename), and read only around those lines.

## Step 1: scope the checklist

Work out what needs smoke testing before writing anything. In order of specificity:

1. **The user named a pull request, branch or plan**: use that.
2. **No target named, but there is an obvious active diff** (uncommitted changes, a branch ahead of
   its base, a pull request discussed in the conversation): use that. If several candidates are
   plausible, ask the user which one rather than guessing.
3. **The user points at a plan or a written handoff**: read it for what was built or changed and
   scope the checklist to that.

Then gather what actually changed:
- `git diff <base>...<branch>` or `gh pr diff <n>`: which pages, components and endpoints are touched.
- Plan or handoff docs: user-facing behaviour changes, known edge cases, anything flagged as "still
  needs manual verification".
- A data migration or backend change with no direct UI still has a surface that reads the changed
  data. Test that surface rather than skipping smoke testing because "it is backend-only".

## Step 2: write concrete, specific items

This is what makes the checklist useful. Every item is one **specific click path** a person can follow
in a couple of minutes, ending in something they can see. Bad: "verify orders still work." Good:
*"Open the `Orders` page, open an order with several line items, and confirm each line still shows the
right product and an unchanged amount."*

Structure, following the `DATA` shape in `template.html`:
- **Sections** (`Part 1`, `Part 2`, ...) group by risk or phase. A good default: read-only display
  checks first (cheap, catch most regressions), then write and round-trip checks (the real test), then
  anything cross-cutting or higher-risk. Give each section a one-line `sub` saying why it is grouped
  that way.
- **Groups** within a section cluster by page, feature or subsystem. Add a short `refcount` annotation
  when a concrete number helps the tester gauge risk (for example "12 rows" from a migration's output).
  For a flat list with no natural subgroups, leave out the `title` key entirely.
- **Items** are plain strings; `` `code` `` and `**bold**` both render. Name concrete data where you
  have it (a record name, an id, an expected value) so the tester is not guessing what "correct" means.

Callouts are plain HTML, so commands only get a copy button inside items: put a setup command (start
the server, seed the data) in the first item, not in a callout. Keep machine-specific absolute paths
out of commands unless the checklist is only for this machine.

Add an intro `callout` (what this checklist covers, one or two sentences) and, only when there is a
real precondition or trap, a `callout warn` ("before you start, confirm X"). Add a trailing
`NOTES_CALLOUT` when there are known non-issues a tester might otherwise report as bugs. Leave either
out when there is nothing worth saying.

**Every item must be performable.** If it depends on a state the tester cannot create by clicking, the
item must say exactly how to create it, or say plainly that it cannot be done by hand and give the
runnable alternative. Before writing an item that depends on an **induced state** (a failure, a
conflict, a partial result, a race, an expired token, a legacy-shaped record), answer "how does the
tester actually get there?" and put the answer in the item:

- **A real mechanism exists** (seed script, feature flag, a specific fixture record, a DevTools
  override, a CLI command): give the exact command, path, flag or record id, and name the concrete
  data: *"order 3 is the one that fails"*, never *"one of them fails"*.
- **The state only exists inside an automated test** (route interception, a mocked response): say so,
  give the command to run that test headed so the tester can watch the real UI, and scope the claim:
  a network-level fake exercises the frontend only, so name where the backend half is proven.
- **It genuinely cannot be reproduced**: do not write it as an item. Put it in the intro callout as
  "verified automatically" or "not verified", so the gap is visible instead of sitting there as an
  item nobody can check.

Backend items follow the same rule: an item is performable only if it states the start command, the
environment variables, the exact test invocation, the seeded state, and what the correct result looks
like. *"Run the integration tests"* is not an item.

**Commands in single backticks become click-to-copy.** A code span is promoted to a copyable command
block when it starts like one (`cd`, `npx`, `npm`, `git`, `grep`, `export`, `docker`, `kubectl`,
`python`, a `VAR=value` prefix, an absolute interpreter path, and so on). Two consequences:

- **Give the whole command in one span**, including the `cd` into the right folder and any flags it
  needs. The tester clicks once and pastes; a command split across two spans, or one that assumes a
  working directory stated in prose, defeats that.
- **A command you are warning against must not be in backticks.** A copy button is a one-click
  affordance, and putting one on "do not run this" is a trap. Describe it in prose instead.

Value-shaped spans are left alone: `default: ""`, `p95`, `0`, a bare variable name, or a
`file.ts:76` reference stay inline tokens. So does any span containing `...`, which shows a command's
shape rather than a command to run.

Do not silently under-cover. If the diff touches N distinct pages or endpoints, aim for at least one
item per meaningfully changed surface. If you deliberately leave something out (too low-risk, out of
scope, covered by automated tests), say so in the intro callout.

## Step 3: fill the template

1. Copy `template.html` to a scratch or temp folder (not the user's repo unless they ask). If `cp`
   from the plugin folder is refused, `cat <template> > <new file>` with literal paths does the same.
2. Set `<title>`, the sidebar eyebrow, `h1` and `.subtitle` line, and the `<main>` intro `h1` (it must
   match the sidebar `h1`; it is hidden by CSS but used for the export header, accessibility and print).
3. Give `STORAGE_KEY` a unique value (slug plus date, for example `smoke_checkout-flow_2026-01-15_v1`)
   so two checklists opened in the same browser never overwrite each other's progress.
4. Replace `DATA` and `NOTES_CALLOUT` per Step 2. If there are no non-issues to list, leave
   `NOTES_CALLOUT.lines` empty; its render is conditional.
5. Set the `downloadBtn` filename to something that identifies this checklist.
6. Leave everything below the `END EDIT ZONE` marker untouched.
7. Run the mechanics test against your file:
   ```
   node ${CLAUDE_PLUGIN_ROOT}/skills/smoke-test-checklist/test-copy-buttons.js /path/to/your.html
   ```
   It needs jsdom. If it says it cannot load jsdom, install it once in any folder outside the project
   (for example `npm i --prefix /tmp/jsdom jsdom`) and re-run with
   `NODE_PATH=/tmp/jsdom/node_modules` set. If your session asks for permission before running
   `node`, that is this test; approve it or run the command yourself. The probe items replace your
   `DATA` for the run, so a pass means your edits did not break the shared mechanics.

## Step 4: deliver it

- **If an artifact publishing tool is available in this session** (for example the desktop app's
  Artifact tool), publish the filled-in file with it, with a short stable title and a one-sentence
  description of what is being tested, and give the owner the link.
- **Otherwise (plain CLI, no such tool, or the publish was refused or declined):** keep the file
  in a folder you can write to (your session's scratch folder, or the system temp folder) and print
  its absolute path. Do not retry a declined publish. Say plainly that the page was not published and that the page opens in any browser (double-click it, or
  `open <path>` on macOS, `xdg-open <path>` on Linux).

Tell the owner how results come back: **Export results** opens a dialog with **Copy to clipboard** and
**Download .md**. Either way, they paste or attach the output in the chat, and it becomes the input
for whatever fixes come out of the pass.

## Notes

- This is for **human-driven manual smoke testing**: a person clicking through the app and recording
  what they saw. It does not replace automated visual capture or the project's test suites; use those
  for what they are built for, and this for judgement calls a person makes in the live app.
- **Dictation** uses the browser's built-in Web Speech API (Chrome, Edge, Safari). The page itself
  makes no network calls. The mic appends to what is already typed, shows interim text live, keeps
  listening through pauses until toggled off, and only one note records at a time. In browsers without
  support (Firefox) the mic buttons hide themselves. First use asks for microphone permission; if the
  page is embedded in a frame that denies it, a hint says to open the page in its own tab.
- **Click-to-copy commands and the export Copy button** use the same ordering as the
  `response-artifact` harness: `document.execCommand` first (synchronous, inside the user gesture,
  returns a boolean), then `navigator.clipboard` behind a 1.2 second timeout, because in a sandboxed
  frame that promise can neither resolve nor reject. If neither path is confirmed, the text is left
  selected and the label reads *Press Cmd+C*. Success is never reported unless observed.
- **Test the mechanics after any change to them** with `test-copy-buttons.js` (Step 3). It checks the
  command heuristic in both directions (real commands promoted, value-shaped spans left alone), entity
  decoding on screen and in the export, inline HTML, the findings box, the progress counts, and every
  clipboard path for both the command buttons and the export dialog, including a promise that never
  settles. If you find a new failure mode, add the assertion first, watch it fail, then fix it.
- **Screenshots** are downscaled (longest edge 1400px, JPEG about 0.82 quality) on a `<canvas>` and
  stored as data URIs with the rest of the state, so there is no network and it works in a local file.
  The export lists `screenshots (n): <id>.jpg` per item, and a **Download screenshots** button saves the
  image files named by item id. Data URIs are heavy, so the browser's storage quota (about 5MB) can
  fill: the save is wrapped in try/catch, the in-memory copy keeps working, and the sidebar warns
  "storage full: export before closing".
- **HTML entities in item text work** (`&mdash;`, `&hellip;`, `&ndash;`, `&rarr;`, `&middot;`, `&amp;`,
  and numeric forms like `&#8212;`). They are decoded before escaping, on screen and in the exported
  Markdown. An unknown name is left alone, so a typo shows as `&foo;` instead of vanishing.
- **Simple inline HTML in item text works** (`<b> <strong> <i> <em> <u> <code> <br> <sup> <sub>`): it
  renders on screen and is stripped in the export, with `<br>` becoming a newline. Anything outside
  that list stays escaped, so item text is not an HTML injection point.
- Keep the `<meta charset="utf-8" />` at the top. A local file gets no HTTP charset header, and without
  it any non-ASCII text in `DATA` mis-decodes on screen and in the export.
- Keep items short. If an item needs three paragraphs, the feature is probably under-specified: say so
  in the intro callout rather than writing a long item.
