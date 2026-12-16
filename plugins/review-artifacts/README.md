# review-artifacts

Self-contained HTML pages for review work, with the interaction layer already written and tested:
pages that collect answers, manual smoke-test checklists, clickable process flowcharts, and a short
results log for a series of experiments.

> **Unofficial, no support.** Published as-is by Stak Technologies, Inc. under the MIT license. Not
> made or endorsed by Anthropic.

## What you get

| Skill | Use it when | What it makes |
| --- | --- | --- |
| `response-artifact` | You have N questions or findings and need the owner's answer to each | A page with per-question choices and notes, a free-form notes box, a progress bar, and Copy/Download export that never fails silently |
| `smoke-test-checklist` | A branch, pull request or plan needs manual testing | A Pass/Partial/Fail checklist with notes, dictation, screenshots, click-to-copy commands, a findings box, and a Markdown export |
| `interactive-flowchart` | Someone needs to understand a process step by step | One HTML file for the repo's docs folder: expandable steps, draggable boxes, arrowed connectors, a legend, an optional estimator |
| `results-brief` | You are running experiments E1, E2, ... | A `RESULTS_BRIEF.md` with one plain-language entry per experiment |

Each HTML template is one file with no dependencies. It works opened from disk, in a sandboxed
viewer, and with scripts off (it then says it needs a browser instead of looking broken).

## How the pages reach you

- **Desktop app, or any session with an artifact publishing tool:** the skill publishes the tested
  page with that tool and gives you the link.
- **Plain CLI, or the publish is declined:** the skill writes the page to a local file and prints
  its absolute path. Open it in
  any browser. When you are done, use the page's Copy or Download button and paste the result back
  into the chat.

Nothing else differs between the two: the page is the same tested file.

## Install

```
claude plugin marketplace add Stak-Technologies/peanutstack
claude plugin install review-artifacts@peanutstack
```

Then ask in plain words, for example "make a smoke test checklist for this branch" or "turn these
open questions into a response page".

## Testing the templates

The tests run the real templates in [jsdom](https://github.com/jsdom/jsdom). Install jsdom once,
in any folder outside the repo, and point Node at it:

```
npm i --prefix /tmp/jsdom jsdom
NODE_PATH=/tmp/jsdom/node_modules node plugins/review-artifacts/tests/run-all.js
```

`JSDOM_FROM=<path to a node_modules folder>` works instead of `NODE_PATH`. `run-all.js` runs:

- `skills/response-artifact/test-harness.js`: rendering, progress, export contents, every clipboard
  path, scripts-off rendering, storage that throws, and downloads that are silently blocked;
- `skills/smoke-test-checklist/test-copy-buttons.js`: the command heuristic both ways, entity and
  inline-HTML rendering, the findings box, progress counts, and every copy path including the export
  dialog with the clipboard denied;
- `tests/test-templates.js`: no template loads anything from the network, and the flowchart example
  renders with scripts off, ends every connector on its box edge, and its estimator, drag guard and
  reset work.

Both skill harnesses take a path to check a filled-in page instead of the template:
`node <harness> /path/to/your.html` (or `TEMPLATE=/path/to/your.html`).

## Network use

The templates make no network requests: no remote scripts, styles, fonts, images or API calls.
Dictation uses the browser's built-in speech recognition, which some browsers implement with their
own online service; the page itself sends nothing. The only URL in any template is the SVG namespace
identifier `http://www.w3.org/2000/svg` in the flowchart's `<svg xmlns=...>`, which browsers never
fetch. `tests/test-templates.js` fails on any other URL.

## License

MIT. See the repository `LICENSE`.
