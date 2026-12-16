---
name: response-artifact
description: Build an interactive HTML page the owner answers directly: questions with per-item choices, per-item notes, a required free-form notes box, a sticky progress bar, and an export that always works. Use for any page whose purpose is to collect a response, such as review verdicts, go/no-go rulings, design feedback, fix-batch triage, or open questions from a plan. Do not hand-roll the interaction layer; this template is tested.
---

# Response artifact

When work is ready for review and the owner needs to answer a set of questions, give them a page they
can click through and answer, not a wall of chat prose. This skill is the known-good way to build one.

Use it for anything shaped like "here are N things, tell me what you think": review verdicts,
go/no-go rulings, open questions from a plan, mockup feedback, triage of a batch of fixes.

**Do not write the interaction layer by hand.** Hand-rolled versions tend to fail in the same two
ways, a progress bar that never moves and a Copy button that silently does nothing, and both look
correct when you read the code. Use `template.html` and run `test-harness.js`.

The `smoke-test-checklist` skill in this plugin is the pass/fail-per-test variant of the same shape.
If the question is "did this test pass", use that. If it is "what do you want to do", use this.

The files live next to this SKILL.md, in `${CLAUDE_PLUGIN_ROOT}/skills/response-artifact/`
(`${CLAUDE_PLUGIN_ROOT}` is this plugin's install folder).

## How to build one

1. **Copy `template.html`** to a scratch or temp folder under a descriptive name. Do not write it into
   the user's repo unless they ask for that.
2. **Edit only the marked config block** at the top of the `<script>`:
   - `STORAGE_KEY`: unique per page. It namespaces the browser's saved answers and the download filename.
   - `EXPORT_TITLE`: first line of the exported text.
   - `DATA`: the questions, as a declarative array. Each entry:
     `{ id, heading, help, blocking?, options:[{value,label}] }`
3. **Set `<title>`, `#eyebrow` and `#title`.** Leave `#nojs`, `#qFallback` and the static
   `#counter`/`#pcount` placeholder text alone: they are what a viewer without scripts shows
   (failure mode 3 below). Do not replace them with a numeric `0 of 0` or `0/0` placeholder.
4. **Put the findings and context into `#content`** as ordinary static markup: tables, `.finding`
   blocks, `.pill` badges. Available classes: `.finding.crit/.warn/.ok`, `.pill.p-crit/.p-warn/.p-ok/.p-info`,
   `.scroll` (wraps wide tables), `.quiet`.
5. **Run the test against your file**, not just the template:
   ```
   node ${CLAUDE_PLUGIN_ROOT}/skills/response-artifact/test-harness.js /path/to/your.html
   ```
   It needs jsdom. If it says it cannot load jsdom, install it once in any folder outside the project
   (for example `npm i --prefix /tmp/jsdom jsdom`) and re-run with
   `NODE_PATH=/tmp/jsdom/node_modules` set. The last line must read `PASSED`. If your session asks
   for permission before running `node`, that is this test; approve it or run the command yourself.
6. **Deliver it** (next section).

## Delivering the page

- **If an artifact publishing tool is available in this session** (for example the desktop app's
  Artifact tool), publish the tested file with it and give the owner the link. Keep the same
  title and icon across republishes.
- **Otherwise (plain CLI, no such tool, or the publish was refused or declined):** keep the tested
  HTML as a local file in a folder you can write to (your session's scratch folder, or the system temp
  folder) and print its absolute path. Do not retry a declined publish. Say plainly that the page was
  not published, and that the page opens in any browser (double-click it, or
  `open <path>` on macOS, `xdg-open <path>` on Linux). The answers come back when the owner clicks
  Copy or Download and pastes the text into the chat.

Either way, the page must be the same tested file: nothing in it depends on where it is shown.

## Non-negotiables

- **A free-form notes box, always.** Somewhere to say things that belong to no question: objections,
  missing context, a correction to how a question was framed. It is often worth more than the
  choices. The template includes it and the test asserts the export carries it.
- **Questions live in one declarative `DATA` array; export lives in one function.** If the transport
  later changes, only the transport changes, not the page.
- **Ask only what cannot be answered from the code, the data, or research.** Anything derivable is
  your job. Every question states why it is being asked and what changes based on the answer.
- **Export must be pure ASCII.** Build punctuation from `\u` escapes if needed. A local file has no
  HTTP charset header, so curly quotes and em dashes in JavaScript string literals can mis-decode
  into `â€"`, both on screen and in the answers copied back. HTML-body entities (`&mdash;`) are fine.
  The test asserts this.
- **Never claim a download succeeded.** A page-initiated download is silently dropped in some
  sandboxed viewers: the click throws nothing and no file arrives. The template therefore always
  also reveals the selectable text, with a message covering both cases. Do not add a "Downloaded"
  message.
- **Never touch `localStorage` directly.** Use the `store` shim. In Safari, opening a local file can
  make the property access `window.localStorage` itself throw a `SecurityError`, so a bare
  `localStorage.setItem` outside a try/catch takes the page down. The shim falls back to memory, so
  answers still survive within the page's life. The test asserts no raw call bypasses it.
- **Verify the export, not just the page.** Render it, click it, run the export, read what actually
  lands, and look at it once with scripts off (a file preview pane does this).

## The four failure modes this harness prevents

**1. Copy that silently does nothing.** `navigator.clipboard.writeText` can, in a sandboxed iframe,
neither resolve nor reject, so a `.then(ok, fail)` fires neither callback and the button looks inert.
The harness therefore:
- tries `document.execCommand('copy')` **first**: synchronous, inside the user gesture, and it returns
  a boolean;
- falls back to `navigator.clipboard` **behind a 1.2 second timeout**, so a promise that never settles
  cannot strand it;
- and if neither is *confirmed*, reveals a pre-selected textarea with the full text.
There is always a way to get the text out.

**2. A dead page from init timing.** The usual
`if (readyState==='loading') on DOMContentLoaded else init()` is not safe in an embedded host: if
the markup is injected after DOMContentLoaded, init never runs again; if the script runs before the
nodes exist, init runs against an empty DOM. Either way: no questions, no progress bar, no working
buttons. The harness runs an **idempotent** `init()` from four angles (immediately, `setTimeout 0`,
`DOMContentLoaded`, `load`) and only latches once it has actually rendered something. Event wiring
is doubled too: delegated listeners on `document` and direct listeners on each input.

**3. A dead-looking shell where scripts do not run.** A viewer that does not execute scripts (a
file preview pane, a chat side-panel preview) renders the raw markup. The template ships a visible
`#nojs` notice saying the page is interactive and should be opened in a browser, a `#qFallback`
line in the empty question area, and neutral placeholder text in both counters. `init()` hides the
notice once the questions are on screen, so it is visible exactly when it is true.

**4. A Download button that fails green.** A click on a blob link is inert in a sandboxed viewer:
no error, no file. The template never reports download success; it always also reveals the text,
saying "Download started. If no file arrived, this view blocks downloads...". Clipboard access is
read at click time behind a try/catch, since `navigator.clipboard` can itself throw in a restricted
context.

## Testing

`test-harness.js` is the gate: 48 assertions in two halves.

*Sections 1-7, does it work at all:* rendering from `DATA`, the progress bar advancing on selection,
both counters, export contents (answer, per-question note, free-form notes), ASCII-safety, and the
clipboard paths (execCommand success, promise rejection, promise never settling, no clipboard API).

*Sections 8-11, hostile environments:*
- **8. Scripts never run:** the `#nojs` notice is present, visible, and says to open the page in a
  browser; the question area explains itself; no `0 of 0` or `0/0` placeholder survives.
- **9. Poisoned storage:** `localStorage`/`sessionStorage` access throws `SecurityError` and there is
  no clipboard; the page must still render, answer and export, and the shim must round-trip through
  memory.
- **10. Inert download:** the link click is silently swallowed, or `createObjectURL` throws. Neither
  may say "Downloaded"; both must reveal the full text.
- **11. Config hygiene:** the whole document is ASCII, and no raw `localStorage` call bypasses the shim.

If you change the harness, add an assertion. If you find a new failure mode in the wild, add the
assertion first, watch it fail, then fix it.
