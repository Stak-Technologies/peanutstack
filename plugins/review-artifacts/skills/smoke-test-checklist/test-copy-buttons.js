#!/usr/bin/env node
/**
 * Tests the shared mechanics of template.html in this folder: click-to-copy
 * commands, entity and inline-HTML rendering, the free-form findings box, the
 * progress summary, and the export modal's Copy button.
 *
 * Two halves, and both matter:
 *
 *  1. The command heuristic, in both directions. A detector that only ever
 *     says "yes" is as broken as one that only says "no": a copy button on
 *     `default: ""` is noise, and a copy button on a command containing "..."
 *     pastes something broken.
 *
 *  2. Every copy path, including the failure modes. `navigator.clipboard` can,
 *     in a sandboxed iframe, neither resolve nor reject; a bare
 *     .then(ok, fail) then fires neither callback and the button silently does
 *     nothing while looking fine. So success is asserted only when observed.
 *
 * Run:
 *   node test-copy-buttons.js                  (the template itself)
 *   node test-copy-buttons.js /path/to/your-filled-in.html
 *   TEMPLATE=/path/to/your-filled-in.html node test-copy-buttons.js
 *
 * Needs jsdom. Install it outside your project (for example
 * `npm i jsdom` in a tools folder) and point NODE_PATH or JSDOM_FROM at that
 * folder's node_modules.
 */
"use strict";

const fs = require("fs");
const path = require("path");

function loadJsdom() {
  const from = process.env.JSDOM_FROM;
  if (from) {
    try { return require(path.join(from, "jsdom")).JSDOM; } catch (e) { /* reported below */ }
  }
  try { return require("jsdom").JSDOM; } catch (e) { /* reported below */ }
  console.error("Could not load jsdom" + (from ? " from JSDOM_FROM=" + from : "") + ".");
  console.error("Install it in any folder outside your project, e.g. `npm i --prefix /tmp/jsdom jsdom`,");
  console.error("then re-run with NODE_PATH=/tmp/jsdom/node_modules (or JSDOM_FROM=the same path).");
  process.exit(2);
}
const JSDOM = loadJsdom();

const TEMPLATE = process.argv[2] || process.env.TEMPLATE || path.join(__dirname, "template.html");

let pass = 0;
let fail = 0;
function ok(cond, label, detail) {
  if (cond) { pass++; console.log("  ok   " + label); }
  else { fail++; console.log("  FAIL " + label + (detail ? "  -> " + detail : "")); }
}
function section(name) { console.log("\n" + name); }
function sleep(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }

const PROBE_ITEMS = [
  // [item text, the code span, should it be copyable]
  ["`cd /some/path && npm run lint`", "cd /some/path && npm run lint", true],
  ["`npx jest src/foo.test.ts`", "npx jest src/foo.test.ts", true],
  ["`/usr/local/bin/python3 -m pytest tests -q`", "/usr/local/bin/python3 -m pytest tests -q", true],
  ["`LOG_LEVEL=debug npm run start -- --port=8080`", "LOG_LEVEL=debug npm run start -- --port=8080", true],
  ["`terraform plan -var-file=example.tfvars`", "terraform plan -var-file=example.tfvars", true],
  ["`git show HEAD~3:some/file.ts > /tmp/old.ts`", "git show HEAD~3:some/file.ts > /tmp/old.ts", true],
  ["`export API_HOST=127.0.0.1:8080`", "export API_HOST=127.0.0.1:8080", true],
  ["`docker compose up -d postgres`", "docker compose up -d postgres", true],
  ["`kubectl get pods -n prod`", "kubectl get pods -n prod", true],
  ["`grep -n ParseError src/orders/save.ts`", "grep -n ParseError src/orders/save.ts", true],
  // negatives: value-shaped spans that must stay inline tokens
  ['`default: ""`', 'default: ""', false],
  ['`pattern: "^(0|1)$"`', 'pattern: "^(0|1)$"', false],
  ["`0`", "0", false],
  ["`SOME_FEATURE_FLAG_ENABLED`", "SOME_FEATURE_FLAG_ENABLED", false],
  ["`docker run ... --env KEY=`", "docker run ... --env KEY=", false],
  ["`cd x`", "cd x", false],
  ["`src/orders/save.ts:76`", "src/orders/save.ts:76", false],
  ["`p95`", "p95", false],
  // HTML entities in item text must render as characters, not as their source
  ["an em dash &mdash; here", "\u0000entity-mdash", false],
  ["counts 1&hellip;2&hellip;3 climbing", "\u0000entity-hellip", false],
  ["a range 20&ndash;30 commits", "\u0000entity-ndash", false],
  ["an arrow A&rarr;B here", "\u0000entity-rarr", false],
  ["a dot sep A &middot; B", "\u0000entity-middot", false],
  ["a literal amp Tom &amp; Jerry", "\u0000entity-amp", false],
  // a small whitelist of inline HTML renders; everything else stays escaped
  ["bold <b>Important.</b> here", "\u0000inline-b", false],
  ["first line<br><br>second line", "\u0000inline-br", false],
  ["emphasis <i>slanted</i> and <em>stressed</em>", "\u0000inline-i", false],
  ["danger <img src=x onerror=alert(1)> stays escaped", "\u0000inline-img", false],
];

const raw = fs.readFileSync(TEMPLATE, "utf8");
const dataStart = raw.indexOf("  var DATA = [");
const dataEnd = raw.indexOf("  // EDIT: optional trailing callout");
if (dataStart === -1 || dataEnd === -1) {
  console.error("Could not locate the DATA block in " + TEMPLATE);
  process.exit(2);
}
const probeData =
  "  var DATA = [{ id: \"t\", title: \"Probe\", sub: \"probe\", groups: [{ id: \"g\", items: [" +
  PROBE_ITEMS.map((r) => JSON.stringify(r[0])).join(",") +
  "]}]}];\n\n";
const html =
  raw.slice(0, dataStart) +
  probeData +
  raw.slice(dataEnd).replace(/var STORAGE_KEY = "[^"]*";/, 'var STORAGE_KEY = "copybtn_probe_v1";');

function build() {
  const dom = new JSDOM(html, {
    runScripts: "dangerously",
    pretendToBeVisual: true,
    url: "https://example.test/",
  });
  return { w: dom.window, d: dom.window.document };
}

function click(w, node) {
  node.dispatchEvent(new w.MouseEvent("click", { bubbles: true }));
}

function setClipboard(w, value) {
  Object.defineProperty(w.navigator, "clipboard", { value: value, configurable: true });
}

function openExport(w, d) {
  click(w, d.getElementById("exportBtn"));
  return d.getElementById("exportText");
}

async function main() {
  console.log("smoke-test-checklist mechanics");
  console.log("----------------------------------------------");

  section("1. command heuristic, entities, inline html, findings box");
  {
    const { w, d } = build();
    await sleep(50);
    const btns = Array.from(d.querySelectorAll(".copy-btn"));
    const cmds = btns.map((b) => b.getAttribute("data-cmd"));

    PROBE_ITEMS.forEach(function (row) {
      const got = cmds.indexOf(row[1]) !== -1;
      ok(got === row[2], (row[2] ? "copyable:     " : "NOT copyable: ") + row[1].replace("\u0000", "(prose) ").slice(0, 54));
    });
    ok(btns.length > 0, "at least one copy button rendered");

    const sectionsEl = d.getElementById("sections");
    const bodyText = sectionsEl.textContent;
    ok(bodyText.indexOf("&mdash;") === -1 && bodyText.indexOf("—") !== -1,
       "entity: &mdash; renders as an em dash, not literal source");
    ok(bodyText.indexOf("&hellip;") === -1 && bodyText.indexOf("…") !== -1,
       "entity: &hellip; renders as an ellipsis");
    ok(bodyText.indexOf("&ndash;") === -1 && bodyText.indexOf("–") !== -1,
       "entity: &ndash; renders as an en dash");
    ok(bodyText.indexOf("&rarr;") === -1 && bodyText.indexOf("→") !== -1,
       "entity: &rarr; renders as an arrow");
    ok(bodyText.indexOf("&middot;") === -1 && bodyText.indexOf("·") !== -1,
       "entity: &middot; renders as a middle dot");
    ok(bodyText.indexOf("&amp;") === -1 && bodyText.indexOf("Tom & Jerry") !== -1,
       "entity: &amp; renders as a bare ampersand");

    ok(bodyText.indexOf("<b>") === -1 && bodyText.indexOf("</b>") === -1,
       "inline html: <b> does not appear as literal text");
    ok(sectionsEl.querySelectorAll("b").length > 0, "inline html: <b> produces a real bold element");
    ok(bodyText.indexOf("<br>") === -1, "inline html: <br> does not appear as literal text");
    ok(sectionsEl.querySelectorAll("br").length > 0, "inline html: <br> produces a real line break");
    ok(sectionsEl.querySelectorAll("i").length > 0 && sectionsEl.querySelectorAll("em").length > 0,
       "inline html: <i> and <em> render");
    ok(sectionsEl.querySelectorAll("img[onerror]").length === 0 &&
       bodyText.indexOf("<img src=x onerror=alert(1)>") !== -1,
       "inline html: non-whitelisted tags stay escaped (no injection)");

    const exported = openExport(w, d).value;
    ok(exported.indexOf("&mdash;") === -1 && exported.indexOf("&amp;") === -1,
       "export: entities are decoded, not pasted as source");
    ok(exported.indexOf("<b>") === -1 && exported.indexOf("<br>") === -1 && exported.indexOf("</b>") === -1,
       "export: inline html tags are stripped, not pasted as source");
    ok(exported.indexOf("Important.") !== -1, "export: the text inside stripped tags survives");

    const extraBox = d.getElementById("extraNotes");
    ok(!!extraBox, "findings: the free-form 'anything else' box exists");
    if (extraBox) {
      extraBox.value = "the page title is cut off on a narrow window";
      extraBox.dispatchEvent(new w.Event("input", { bubbles: true }));
      const exported2 = openExport(w, d).value;
      ok(exported2.indexOf("## Anything else you noticed") !== -1,
         "findings: free-form notes get their own export section");
      ok(exported2.indexOf("cut off on a narrow window") !== -1,
         "findings: the typed text survives into the export");
    }
  }

  section("2. progress counts items");
  {
    const { w, d } = build();
    await sleep(50);
    const items = d.querySelectorAll(".item");
    ok(d.getElementById("totalCount").textContent === String(PROBE_ITEMS.length),
       "total counts every item", d.getElementById("totalCount").textContent);
    ok(d.getElementById("doneCount").textContent === "0", "nothing checked on a fresh page");
    click(w, items[0].querySelector(".seg button[data-status='pass']"));
    click(w, items[1].querySelector(".seg button[data-status='fail']"));
    click(w, items[2].querySelector(".seg button[data-status='partial']"));
    ok(d.getElementById("doneCount").textContent === "3", "checked count follows the clicks",
       d.getElementById("doneCount").textContent);
    ok(d.getElementById("legendPass").textContent === "1" &&
       d.getElementById("legendFail").textContent === "1" &&
       d.getElementById("legendPartial").textContent === "1",
       "legend splits pass / partial / fail");
    ok(d.getElementById("legendUntested").textContent === String(PROBE_ITEMS.length - 3),
       "legend counts what is left");
    const w0 = parseFloat(d.getElementById("barPass").style.width);
    ok(w0 > 0 && Math.abs(w0 - 100 / PROBE_ITEMS.length) < 0.01, "pass segment of the bar advances",
       d.getElementById("barPass").style.width);
    const exported = openExport(w, d).value;
    ok(/\[PASS\]/.test(exported) && /\[FAIL\]/.test(exported) && /\[PARTIAL\]/.test(exported),
       "export carries each status");
  }

  section("3. command copy buttons");
  {
    const { w, d } = build();
    await sleep(50);
    const btns = Array.from(d.querySelectorAll(".copy-btn"));
    const target = btns.find((b) => b.getAttribute("data-cmd").indexOf("terraform plan") === 0);
    ok(!!target, "found a terraform command button to exercise");

    let taValue = null;
    d.execCommand = function () {
      const t = Array.from(d.querySelectorAll("textarea")).find((x) => x.style && x.style.position === "fixed");
      taValue = t ? t.value : null;
      return true;
    };
    click(w, target);
    ok(taValue === target.getAttribute("data-cmd"), "offscreen textarea carries the exact command");
    ok(target.querySelector(".copy-label").textContent === "Copied", "reports success when execCommand confirms");
    ok(target.classList.contains("copied"), "success state is styled");

    const t2 = btns.find((b) => b !== target);
    d.execCommand = function () { return false; };
    setClipboard(w, { writeText: function () { return new Promise(function () {}); } });
    click(w, t2);
    ok(t2.querySelector(".copy-label").textContent === "Copy", "does not claim success before the timeout elapses");
    await sleep(1400);
    ok(t2.querySelector(".copy-label").textContent === "Press Cmd+C",
       "falls back to manual copy when the clipboard promise never settles");
    ok(t2.classList.contains("copy-failed"), "failure state is styled, not silent");

    const t3 = btns.find((b) => b !== target && b !== t2);
    setClipboard(w, { writeText: function () { return Promise.reject(new Error("nope")); } });
    click(w, t3);
    await sleep(30);
    ok(t3.querySelector(".copy-label").textContent === "Press Cmd+C",
       "falls back to manual copy when the clipboard API rejects");
  }

  section("4. export modal: Copy to clipboard never fails silently");
  async function exportCopy(execResult, clipboard, waitMs) {
    const { w, d } = build();
    await sleep(50);
    d.execCommand = function () { return execResult; };
    if (clipboard !== undefined) setClipboard(w, clipboard);
    const ta = openExport(w, d);
    click(w, d.getElementById("copyBtn"));
    await sleep(waitMs);
    const flash = d.getElementById("copyFlash");
    return {
      shown: flash.classList.contains("show"),
      text: flash.textContent,
      selected: d.activeElement === ta && ta.selectionStart === 0 && ta.selectionEnd === ta.value.length,
    };
  }
  {
    const r = await exportCopy(true, undefined, 20);
    ok(r.shown && r.text === "Copied", "execCommand success reports Copied", JSON.stringify(r.text));
  }
  {
    const r = await exportCopy(false, { writeText: function () { return Promise.resolve(); } }, 30);
    ok(r.shown && r.text === "Copied", "clipboard API success reports Copied", JSON.stringify(r.text));
  }
  {
    const r = await exportCopy(false, { writeText: function () { return Promise.reject(new Error("denied")); } }, 30);
    ok(r.text.indexOf("Copied") === -1, "clipboard denied: does not claim Copied", JSON.stringify(r.text));
    ok(r.shown && /Press Cmd\+C/.test(r.text), "clipboard denied: tells the reader to press Cmd+C",
       JSON.stringify(r.text));
    ok(r.selected, "clipboard denied: the export text is focused and fully selected");
  }
  {
    const r = await exportCopy(false, null, 20);
    ok(r.text.indexOf("Copied") === -1 && /Press Cmd\+C/.test(r.text),
       "no clipboard API and execCommand refused: manual-copy message, no false success",
       JSON.stringify(r.text));
    ok(r.selected, "no clipboard API: the export text is selected");
  }
  {
    const never = { writeText: function () { return new Promise(function () {}); } };
    const early = await exportCopy(false, never, 20);
    ok(!early.shown || early.text.indexOf("Copied") === -1,
       "clipboard never settles: no success before the timeout");
    const r = await exportCopy(false, never, 1400);
    ok(r.shown && /Press Cmd\+C/.test(r.text),
       "clipboard never settles: manual-copy message after the timeout", JSON.stringify(r.text));
    ok(r.selected, "clipboard never settles: the export text is selected");
  }

  console.log("\n----------------------------------------------");
  console.log((fail ? "FAILED: " : "PASSED: ") + pass + " passed, " + fail + " failed");
  process.exit(fail ? 1 : 0);
}

main().catch(function (e) {
  console.error("\ntest crashed: " + (e && e.stack || e));
  process.exit(2);
});
