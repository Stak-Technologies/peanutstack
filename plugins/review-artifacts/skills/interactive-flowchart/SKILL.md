---
name: interactive-flowchart
description: Build an interactive, version-controlled HTML flowchart that walks a reader through a process step by step, with expandable steps, draggable boxes, arrowed connectors, a legend, and an optional estimator that turns inputs into a time or cost projection. Use when the owner says "create a flowchart for X", "make a flowchart of the X process", "diagram how X works", "walk me through X visually", or asks for a process explainer they can click through and keep. Produces one self-contained HTML file in the repo's docs folder.
---

# Interactive process flowchart

One self-contained HTML file, committed next to the code it describes, that follows one subject
through a process. A working example is `reference.html` next to this SKILL.md, in
`${CLAUDE_PLUGIN_ROOT}/skills/interactive-flowchart/` (`${CLAUDE_PLUGIN_ROOT}` is this plugin's install
folder). It charts an invented library process; copy it and replace the content, keeping the
mechanics.

## Before writing anything

1. **Pick the repo and folder.** The chart lives with the code it describes, usually in a `docs/`
   folder. Match the naming already used there (for example `<process>-walkthrough.html`). If there is
   no `docs/` folder, ask where it should go.
2. **Get the facts from the code, not from memory.** Every step should trace to a real function,
   route, job or field. A flowchart describing what you assume happens is worse than none, because it
   will be believed.
3. **Ask what the reader is trying to decide.** "How does this work" and "how long will this take"
   are different documents. The estimator only earns its place when there is a real quantity someone
   wants projected.

## HTML, not PDF

**Always HTML.** A PDF is a binary file: every regeneration is an unreadable diff, so you lose what
version control is for. An HTML diff shows exactly which step's wording changed. It is one file, no
dependencies, and it renders in any browser.

Make a PDF only for someone who cannot open HTML, and never make the PDF the source of truth.

## Five traps

**1. It must render with JavaScript off.** Some viewers (file previews, chat side panels) show local
files as static snapshots with scripts disabled. A chart whose boxes are created by JavaScript shows
an empty canvas there. Author every box and connector as real HTML/SVG in the markup. JavaScript may
only enhance: redraw connectors on drag, recompute the estimator on input. Prefill the estimator's
default answer in the markup too.

**2. It needs its own `<meta charset="utf-8">`.** A file opened from disk gets no charset header.
Browsers may guess `windows-1252`, and every em dash becomes `â€"`. Write a full document:
`<!doctype html>`, `<html lang="en">`, `<head>` with charset and viewport.

**3. Use native `<details>`/`<summary>` for expansion.** Click-to-reveal driven by JavaScript dies
with trap 1. `<details>` works with scripts off and gives the chevron for free. Give every `summary`
the same fixed height: a uniform collapsed height is what makes authored connector coordinates exact
instead of estimated.

**4. Anchor connectors to the summary header, never the whole box.** An expanded box grows downward
and overlaps its neighbour; a connector measured from the whole box can then point upward and draw
the arrow backwards. The header height never changes. Every connector gets a `marker-end` arrowhead
coloured to its lane and ends exactly on the box edge (worst-case gap `0.0px`).

**5. `<details>` fires `toggle` asynchronously.** A class set in a toggle handler lags the real
state, so the page can look draggable while the guard is already refusing drags. Drive the locked
styling with CSS `:has()`, which reads the real state with no event:
```css
#board:has(.step[open]) .step > summary { cursor: pointer; }
#board:not(:has(.step[open])) .step > summary { cursor: grab; }
```
Keep the functional guard in JavaScript (`if (anyOpen()) return;` at `pointerdown`).

## Structure

- **Legend first.** Explain every box style before the reader meets one. Encode something true (lane,
  milestone, decision), not decoration, and say in the legend what colour means.
- **Boxes carry a title and a one-line monospace subtitle**; the expanded body carries a kicker, a
  plain-language paragraph, and one to three `facts` lines with specifics.
- **Two themes** via tokens on `:root`, redefined under both `prefers-color-scheme: dark` and
  `:root[data-theme="dark"]` / `[data-theme="light"]`.
- **Animate the disclosure** with `grid-template-rows: 0fr` to `1fr` (`height: auto` is not
  animatable), fade the body in behind it, and turn it all off under `prefers-reduced-motion: reduce`.

## Writing the copy

**Plain language, from the reader's side of the screen.** "The book is set aside for you", not
"hold placed via `place_hold()`". Function and field names belong in the subtitle and facts lines,
as reference.

**Say what is not known.** If numbers are estimates, put a caveat block at the foot saying where they
came from and what would make them real. A chart that presents guesses as measurements is the failure
this style exists to avoid.

## Verify in a browser before committing

Reading the source is not verification; layout defects are invisible in source and obvious in a
browser. Serve the folder and drive it:
```bash
cd <repo>/docs && python3 -m http.server --bind 127.0.0.1   # port 8000 unless you pass another
```
Then check, and quote the results in the commit or pull request:
- `document.characterSet` is `UTF-8` and there is no mojibake;
- box count, connector count and arrowhead count all match;
- worst-case connector gap is `0.0px`, with a step open and with all closed;
- no connector is reversed (end above start);
- the estimator recomputes on `input`: change a value and read the result back;
- drag is refused while a step is open and works again when all are closed;
- `Reset layout` restores every position.

The plugin's `tests/test-templates.js` runs the static and scripted versions of these checks against
`reference.html` under jsdom; copy its geometry check when you adapt the example.

A headless browser may not advance CSS transitions. To check an animation, turn the transition off,
confirm the end state is reachable, and say that you verified the end state, not the animation.

## Commit

Own file, own branch, a pull request to the branch the owner names. State in the description what
was verified in a browser and what was not. Do not merge unless asked.
