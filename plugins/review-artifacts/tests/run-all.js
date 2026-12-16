#!/usr/bin/env node
/**
 * Runs every review-artifacts test and exits non-zero if any of them fails.
 *
 *   NODE_PATH=/path/to/tools/node_modules node plugins/review-artifacts/tests/run-all.js
 *
 * Each test needs jsdom; see the plugin README for installing it outside the repo.
 */
"use strict";

const path = require("path");
const { spawnSync } = require("child_process");

const PLUGIN = path.resolve(__dirname, "..");
const SUITES = [
  path.join(PLUGIN, "skills", "response-artifact", "test-harness.js"),
  path.join(PLUGIN, "skills", "smoke-test-checklist", "test-copy-buttons.js"),
  path.join(PLUGIN, "tests", "test-templates.js"),
];

let failed = 0;
SUITES.forEach(function (file) {
  const r = spawnSync(process.execPath, [file], { encoding: "utf8", env: process.env });
  const out = (r.stdout || "") + (r.stderr || "");
  const summary = out.split("\n").filter(function (l) { return /^(PASSED|FAILED):/.test(l); }).pop();
  const name = path.relative(PLUGIN, file);
  if (r.status === 0 && summary && /^PASSED/.test(summary)) {
    console.log("ok    " + name + "  (" + summary + ")");
  } else {
    failed++;
    console.log("FAIL  " + name + "  (exit " + r.status + ")");
    console.log(out.split("\n").filter(function (l) { return /FAIL|Could not|crash/.test(l); }).join("\n"));
  }
});

console.log(failed ? "FAILED: " + failed + " of " + SUITES.length + " suites" : "PASSED: " + SUITES.length + " suites");
process.exit(failed ? 1 : 0);
