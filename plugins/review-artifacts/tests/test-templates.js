#!/usr/bin/env node
/**
 * Checks every HTML file the skills ship:
 *  - no network loads: a template must work offline, as a local file and under a
 *    strict artifact CSP, so it may not fetch, link or embed anything remote.
 *    The only URLs allowed are listed in ALLOWED_URLS, and each one must be
 *    documented in the plugin README;
 *  - the interactive-flowchart reference renders with scripts off, its wires
 *    end exactly on the box edges, and its estimator, drag guard and reset work.
 *
 * Needs jsdom (NODE_PATH or JSDOM_FROM, see the plugin README).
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
  console.error("Could not load jsdom. Install it outside the repo and set NODE_PATH or JSDOM_FROM.");
  process.exit(2);
}
const JSDOM = loadJsdom();

const PLUGIN = path.resolve(__dirname, "..");
const SKILLS = path.join(PLUGIN, "skills");
const README = fs.readFileSync(path.join(PLUGIN, "README.md"), "utf8");

const ALLOWED_URLS = ["http://www.w3.org/2000/svg"];

let pass = 0, fail = 0;
function ok(cond, label, detail) {
  if (cond) { pass++; console.log("  ok   " + label); }
  else { fail++; console.log("  FAIL " + label + (detail ? "  -> " + detail : "")); }
}
function section(name) { console.log("\n" + name); }

function listHtml(dir) {
  let out = [];
  fs.readdirSync(dir, { withFileTypes: true }).forEach(function (e) {
    const p = path.join(dir, e.name);
    if (e.isDirectory()) out = out.concat(listHtml(p));
    else if (/\.html?$/i.test(e.name)) out.push(p);
  });
  return out;
}

const NETWORK_PATTERNS = [
  [/\b(?:https?|wss?|ftp):\/\/[^\s"'<>)]+/gi, "absolute URL"],
  [/(?:src|href|action|poster|data)\s*=\s*["']?\/\/[^\s"'>]+/gi, "protocol-relative URL"],
  [/url\(\s*["']?\/\//gi, "protocol-relative CSS url()"],
  [/@import\b/gi, "CSS @import"],
  [/<link\b[^>]*\bhref\s*=/gi, "<link href>"],
  [/<script\b[^>]*\bsrc\s*=/gi, "<script src>"],
  [/<iframe\b/gi, "<iframe>"],
  [/\bfetch\s*\(/g, "fetch()"],
  [/\bXMLHttpRequest\b/g, "XMLHttpRequest"],
  [/\bnew\s+WebSocket\b/g, "WebSocket"],
  [/\bEventSource\b/g, "EventSource"],
  [/\bsendBeacon\b/g, "sendBeacon"],
  [/\bimportScripts\b/g, "importScripts"],
  [/\bimport\s*\(/g, "dynamic import()"],
];

function networkFindings(text) {
  const found = [];
  NETWORK_PATTERNS.forEach(function (pair) {
    const re = new RegExp(pair[0].source, pair[0].flags);
    let m;
    while ((m = re.exec(text)) !== null) {
      if (pair[1] === "absolute URL" && ALLOWED_URLS.indexOf(m[0]) !== -1) continue;
      found.push(pair[1] + ": " + m[0].slice(0, 60));
    }
  });
  return found;
}

section("1. network scan finds what it should (self-test)");
{
  const bad = [
    '<img src="https://example.org/x.png">',
    '<link rel="stylesheet" href="style.css">',
    '<script src="//cdn.example.org/lib.js"></script>',
    "<style>@import 'x.css'; body{background:url(//e.example.org/a.png)}</style>",
    "<script>fetch('/api'); new WebSocket('ws://h.example'); navigator.sendBeacon('/b');</script>",
  ];
  bad.forEach(function (snippet) {
    ok(networkFindings(snippet).length > 0, "flags: " + snippet.slice(0, 50));
  });
  const good = [
    '<svg xmlns="http://www.w3.org/2000/svg"></svg>',
    "<script>// a comment with a slash // and data:image/png;base64,AAAA\nvar a = 1 // 2;</script>",
    "<style>.x{marker-end:url(#tip-base)}</style>",
  ];
  good.forEach(function (snippet) {
    ok(networkFindings(snippet).length === 0, "passes: " + snippet.slice(0, 50),
       networkFindings(snippet).join("; "));
  });
}

section("2. shipped templates load nothing from the network");
{
  const files = listHtml(SKILLS);
  ok(files.length >= 3, "found the shipped templates", String(files.length));
  files.forEach(function (f) {
    const rel = path.relative(PLUGIN, f);
    const findings = networkFindings(fs.readFileSync(f, "utf8"));
    ok(findings.length === 0, "no network URL in " + rel, findings.join("; "));
  });
  ALLOWED_URLS.forEach(function (u) {
    ok(README.indexOf(u) !== -1, "allowed URL is documented in README: " + u);
  });
}

section("3. interactive-flowchart reference");
const REF = path.join(SKILLS, "interactive-flowchart", "reference.html");
const refRaw = fs.readFileSync(REF, "utf8");
{
  ok(/^<!doctype html>/i.test(refRaw), "is a full document (doctype first)");
  ok(/<meta charset="utf-8">/i.test(refRaw), "declares its own utf-8 charset");
  ok(/<html lang="en">/.test(refRaw), "declares a language");

  const off = new JSDOM(refRaw, { runScripts: "outside-only" }).window.document;
  const steps = off.querySelectorAll("#board details.step");
  ok(steps.length >= 8, "steps are authored in the markup (render with scripts off)", String(steps.length));
  ok(Array.prototype.every.call(steps, function (s) { return !!s.querySelector(":scope > summary"); }),
     "every step is a <details> with a <summary>");
  ok(off.getElementById("outLocal").textContent.trim() !== "", "estimator answer is prefilled in the markup");
}

function geometry(doc) {
  const NODE_W = 220, HEAD_H = 73;
  const boxes = {};
  doc.querySelectorAll("#board .step").forEach(function (s) {
    boxes[s.getAttribute("data-id")] = { x: parseFloat(s.style.left), y: parseFloat(s.style.top) };
  });
  const wires = Array.prototype.map.call(doc.querySelectorAll("#wires path.wire"), function (p) {
    const nums = (p.getAttribute("d").match(/-?\d+(?:\.\d+)?/g) || []).map(Number);
    return {
      from: p.getAttribute("data-from"), to: p.getAttribute("data-to"),
      marker: p.getAttribute("marker-end"),
      start: { x: nums[0], y: nums[1] }, end: { x: nums[nums.length - 2], y: nums[nums.length - 1] },
    };
  });
  let worst = 0, reversed = 0, unknown = 0;
  wires.forEach(function (w) {
    const a = boxes[w.from], b = boxes[w.to];
    if (!a || !b) { unknown++; return; }
    worst = Math.max(worst,
      Math.abs(w.start.x - (a.x + NODE_W / 2)), Math.abs(w.start.y - (a.y + HEAD_H)),
      Math.abs(w.end.x - (b.x + NODE_W / 2)), Math.abs(w.end.y - b.y));
    if (w.end.y < w.start.y) reversed++;
  });
  return { boxes: boxes, wires: wires, worst: worst, reversed: reversed, unknown: unknown };
}

{
  const off = new JSDOM(refRaw, { runScripts: "outside-only" }).window.document;
  const g = geometry(off);
  ok(g.wires.length >= Object.keys(g.boxes).length - 1, "at least one wire per step after the first",
     g.wires.length + " wires, " + Object.keys(g.boxes).length + " steps");
  ok(g.unknown === 0, "every wire names two existing steps", String(g.unknown));
  const markerIds = Array.prototype.map.call(off.querySelectorAll("#wires marker"), function (m) { return m.id; });
  ok(g.wires.every(function (w) { return /^url\(#([\w-]+)\)$/.test(w.marker) && markerIds.indexOf(RegExp.$1) !== -1; }),
     "every wire has an arrowhead that exists");
  ok(g.worst === 0, "authored wires end exactly on the box edges (worst gap 0.0px)", g.worst.toFixed(1) + "px");
  ok(g.reversed === 0, "no wire points upward", String(g.reversed));
  ok(/\.step > summary \{[^}]*height:72px/.test(refRaw), "every summary has the same fixed height");
  ok(/#board:has\(\.step\[open\]\)/.test(refRaw) && /#board:not\(:has\(\.step\[open\]\)\)/.test(refRaw),
     "locked drag state is styled with :has(), not a toggle-handler class");
}

{
  const dom = new JSDOM(refRaw, { runScripts: "dangerously", pretendToBeVisual: true });
  const w = dom.window, d = w.document;
  ok(!!w.__FLOWCHART__, "script ran without throwing");
  const before = geometry(d);
  ok(before.worst === 0, "script redraw keeps the wires on the box edges", before.worst.toFixed(1) + "px");

  const prefilled = new JSDOM(refRaw, { runScripts: "outside-only" }).window.document.getElementById("outBranch").textContent;
  ok(d.getElementById("outBranch").textContent === prefilled,
     "prefilled estimator answer matches what the script computes", prefilled + " vs " + d.getElementById("outBranch").textContent);
  const van = d.getElementById("vanPerWeek");
  van.value = "7";
  van.dispatchEvent(new w.Event("input", { bubbles: true }));
  ok(d.getElementById("outBranch").textContent !== prefilled, "estimator recomputes on input",
     d.getElementById("outBranch").textContent);

  function dragBy(step, dx, dy) {
    const head = step.querySelector("summary");
    head.dispatchEvent(new w.MouseEvent("pointerdown", { bubbles: true, clientX: 100, clientY: 100 }));
    head.dispatchEvent(new w.MouseEvent("pointermove", { bubbles: true, clientX: 100 + dx, clientY: 100 + dy }));
    head.dispatchEvent(new w.MouseEvent("pointerup", { bubbles: true, clientX: 100 + dx, clientY: 100 + dy }));
  }
  const steps = d.querySelectorAll("#board .step");
  const target = steps[1];
  const start = { left: target.style.left, top: target.style.top };

  steps[0].setAttribute("open", "");
  dragBy(target, 40, 30);
  ok(target.style.left === start.left && target.style.top === start.top, "drag is refused while a step is open");
  steps[0].removeAttribute("open");

  dragBy(target, 40, 30);
  ok(target.style.left !== start.left, "drag works when every step is closed", target.style.left);
  const moved = geometry(d);
  ok(moved.worst === 0, "wires follow the dragged box", moved.worst.toFixed(1) + "px");

  d.getElementById("resetLayout").dispatchEvent(new w.MouseEvent("click", { bubbles: true }));
  ok(target.style.left === start.left && target.style.top === start.top, "Reset layout restores positions");
  ok(geometry(d).worst === 0, "wires are back on the edges after reset");
}

console.log("\n----------------------------------------------");
console.log((fail ? "FAILED: " : "PASSED: ") + pass + " passed, " + fail + " failed");
process.exit(fail ? 1 : 0);
