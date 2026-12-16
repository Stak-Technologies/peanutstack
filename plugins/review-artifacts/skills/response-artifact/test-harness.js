#!/usr/bin/env node
/**
 * Test for the response-artifact harness (template.html in this folder).
 *
 * Why it exists: a hand-rolled response page can have a dead progress bar and
 * a Copy button that silently does nothing, while looking correct by
 * inspection. Sections 1-7 check that the page works at all; sections 8-11
 * check hostile viewers: scripts disabled (a preview pane), storage that throws
 * on access (Safari under file://), and page-initiated downloads that are
 * silently swallowed (a sandboxed viewer).
 *
 * Run:
 *   node test-harness.js                       (the template itself)
 *   node test-harness.js /path/to/your-page.html
 *   TEMPLATE=/path/to/your-page.html node test-harness.js
 *
 * Needs jsdom. Install it outside your project (for example
 * `npm i jsdom` in a tools folder) and point NODE_PATH or JSDOM_FROM at that
 * folder's node_modules.
 */
const fs = require('fs');
const path = require('path');

function loadJsdom() {
  const from = process.env.JSDOM_FROM;
  if (from) {
    try { return require(path.join(from, 'jsdom')).JSDOM; } catch (e) { /* reported below */ }
  }
  try { return require('jsdom').JSDOM; } catch (e) { /* reported below */ }
  console.error('Could not load jsdom' + (from ? ' from JSDOM_FROM=' + from : '') + '.');
  console.error('Install it in any folder outside your project, e.g. `npm i --prefix /tmp/jsdom jsdom`,');
  console.error('then re-run with NODE_PATH=/tmp/jsdom/node_modules (or JSDOM_FROM=the same path).');
  process.exit(2);
}
const JSDOM = loadJsdom();

const TEMPLATE = process.argv[2] || process.env.TEMPLATE
  || path.join(__dirname, 'template.html');

let pass = 0, fail = 0;
function check(name, cond, detail) {
  if (cond) { pass++; console.log('  ok   ' + name); }
  else { fail++; console.log('  FAIL ' + name + (detail ? '  -> ' + detail : '')); }
}
function section(name) { console.log('\n' + name); }
function sleep(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }

const RAW = fs.readFileSync(TEMPLATE, 'utf8');

/* Storage that behaves like Safari under Local File Restrictions: the PROPERTY
   ACCESS itself throws, before any method call is ever attempted. */
function poisonStorage(window, prop) {
  Object.defineProperty(window, prop, {
    configurable: true,
    get: function () {
      const e = new Error('The operation is insecure.');
      e.name = 'SecurityError';
      throw e;
    }
  });
}

function build(opts) {
  opts = opts || {};
  const dom = new JSDOM(
    '<!doctype html><html><head><meta charset="utf-8"></head><body>' + RAW + '</body></html>',
    {
      runScripts: opts.runScripts || 'dangerously',
      url: 'https://example.test/',
      beforeParse: function (window) {
        if (opts.poisonStorage) {
          poisonStorage(window, 'localStorage');
          poisonStorage(window, 'sessionStorage');
        }
        if (opts.noClipboard) {
          try {
            Object.defineProperty(window.navigator, 'clipboard',
              { configurable: true, get: function () { return undefined; } });
          } catch (e) { /* already absent in jsdom */ }
        }
        if (opts.beforeParse) opts.beforeParse(window);
      }
    }
  );
  const w = dom.window;
  // jsdom implements neither; the harness must cope with both being hostile.
  w.document.execCommand = opts.execCommand || function () { return false; };
  if (opts.clipboard) {
    Object.defineProperty(w.navigator, 'clipboard', {
      value: opts.clipboard, configurable: true
    });
  }
  return { dom, w, d: w.document };
}

function selectFirst(w, d, qIndex) {
  const q = d.querySelectorAll('.q[data-q]')[qIndex || 0];
  const r = q.querySelector('input[type="radio"]');
  r.checked = true;
  r.dispatchEvent(new w.Event('change', { bubbles: true }));
  return q;
}

async function main() {
console.log('\nresponse-artifact harness\n' + '-'.repeat(46));

/* 1. renders from DATA -------------------------------------------------- */
section('1. rendering');
{
  const { d } = build();
  check('renders a question block per DATA entry',
    d.querySelectorAll('.q[data-q]').length >= 1,
    'found ' + d.querySelectorAll('.q[data-q]').length);
  check('each question has a notes textarea',
    !!d.querySelector('.q[data-q] textarea'));
  check('free-form notes field exists (required on every response artifact)',
    !!d.getElementById('freeform'));
}

/* 2. PROGRESS: selecting an option must move the progress bar ----------- */
section('2. progress bar and counters');
{
  const { w, d } = build();
  const before = d.getElementById('pbar').style.width;
  selectFirst(w, d, 0);
  const after = d.getElementById('pbar').style.width;
  check('progress bar advances when an option is selected',
    after !== before && after !== '' && after !== '0%',
    'before=' + JSON.stringify(before) + ' after=' + JSON.stringify(after));
  check('sticky counter updates', /1\//.test(d.getElementById('pcount').textContent),
    d.getElementById('pcount').textContent);
  check('header counter updates', /^1 of /.test(d.getElementById('counter').textContent),
    d.getElementById('counter').textContent);
}

/* 3. export contains answers, per-question notes, and free-form ---------- */
section('3. export contents');
{
  const { w, d } = build();
  const q = selectFirst(w, d, 0);
  const ta = q.querySelector('textarea');
  ta.value = 'per-question note';
  ta.dispatchEvent(new w.Event('input', { bubbles: true }));
  const ff = d.getElementById('freeform');
  ff.value = 'a thought that fits no question';
  ff.dispatchEvent(new w.Event('input', { bubbles: true }));

  const text = w.__RA__.asText();
  check('export includes the chosen answer', /answer: \S/.test(text));
  check('export includes the per-question note', text.indexOf('per-question note') !== -1);
  check('export includes FREE-FORM NOTES section', text.indexOf('FREE-FORM NOTES') !== -1);
  check('export includes the free-form text',
    text.indexOf('a thought that fits no question') !== -1);
  check('export is pure ASCII (survives being emailed / opened as a local file)',
    !/[^\x00-\x7F]/.test(text),
    JSON.stringify((text.match(/[^\x00-\x7F]/g) || []).slice(0, 5)));
}

/* 4. SILENT FAILURE: clipboard must never fail quietly ------------------ */
section('4. clipboard promise never settles');
{
  // execCommand false AND a clipboard promise that never settles -> the exact
  // shape that makes a naive Copy button do nothing at all.
  const neverSettles = { writeText: function () { return new Promise(function () {}); } };
  const { w, d } = build({ clipboard: neverSettles });
  d.getElementById('copy').dispatchEvent(new w.Event('click', { bubbles: true }));
  const shownImmediately = d.getElementById('manual').classList.contains('show');
  check('does not claim success when copy cannot be confirmed',
    d.getElementById('copy').textContent.indexOf('Copied') === -1);
  // after the guard timeout the manual escape hatch must appear
  await sleep(1500);
  const shown = d.getElementById('manual').classList.contains('show');
  check('reveals a manual-copy textarea when the clipboard promise never settles',
    shown, 'manual shown=' + shown + ' (immediate=' + shownImmediately + ')');
  check('manual textarea carries the full export text',
    (d.getElementById('manualText').value || '').indexOf('FREE-FORM NOTES') !== -1);
}

/* 5. rejecting clipboard -> immediate manual fallback -------------------- */
section('5. clipboard rejects / execCommand succeeds');
{
  const rejects = { writeText: function () { return Promise.reject(new Error('blocked')); } };
  const b = build({ clipboard: rejects });
  b.d.getElementById('copy').dispatchEvent(new b.w.Event('click', { bubbles: true }));
  await sleep(60);
  check('reveals manual-copy when the clipboard API rejects',
    b.d.getElementById('manual').classList.contains('show'));

  /* 6. execCommand succeeding -> reports Copied, no manual box ----------- */
  const c = build({ execCommand: function () { return true; } });
  c.d.getElementById('copy').dispatchEvent(new c.w.Event('click', { bubbles: true }));
  check('reports success when execCommand confirms the copy',
    c.d.getElementById('copy').textContent.indexOf('Copied') !== -1,
    c.d.getElementById('copy').textContent);
  check('does not show the manual box when copy succeeded',
    !c.d.getElementById('manual').classList.contains('show'));
}

/* 7. no console errors on a clean load ---------------------------------- */
section('7. clean load');
{
  const e = build();
  check('no uncaught error left the page without a wired copy button',
    typeof e.w.__RA__ === 'object' && typeof e.w.__RA__.asText === 'function');
}

/* ======================================================================== *
 * HOSTILE ENVIRONMENTS
 * ======================================================================== */

/* 8. NO SCRIPTS AT ALL: Quick Look / chat side-panel preview -------------
   A preview pane that does not run scripts renders the static placeholders;
   the page must read as un-run, not as broken.                             */
section('8. hostile: scripts do not run (Quick Look / preview pane)');
{
  const { d } = build({ runScripts: 'outside-only' });
  const nojs = d.getElementById('nojs');
  check('a no-JS notice element is present', !!nojs);
  check('the notice tells the reader to open it in a browser',
    !!nojs && /open it in a browser/i.test(nojs.textContent)
          && /interactive/i.test(nojs.textContent),
    nojs && nojs.textContent.trim().slice(0, 90));
  check('the notice is NOT hidden without JS',
    !!nojs && !/display\s*:\s*none/.test(nojs.getAttribute('style') || ''));
  check('the static markup has no dead "0 of 0" shell',
    !/0 of 0 answered/.test(RAW)
    && d.getElementById('counter').textContent.indexOf('0 of 0') === -1,
    d.getElementById('counter').textContent);
  check('the static progress count is neutral, not a fake "0/0"',
    d.getElementById('pcount').textContent.indexOf('0/0') === -1,
    JSON.stringify(d.getElementById('pcount').textContent));
  check('the empty question area explains itself',
    /questions appear once this[\s\S]{0,20}page is open in a browser/i
      .test(d.getElementById('questions').textContent),
    d.getElementById('questions').textContent.trim().slice(0, 80));
}

/* 9. POISONED STORAGE: Safari file:// Local File Restrictions ------------
   `window.localStorage` THROWS on property access, before any method call.
   Autosave must degrade to memory; the page must still render and answer.  */
section('9. hostile: localStorage property access throws SecurityError');
{
  let b;
  try { b = build({ poisonStorage: true, noClipboard: true }); }
  catch (e) { check('page survives load with poisoned storage', false, e.message); b = null; }
  if (b) {
    const { w, d } = b;
    check('page survives load with poisoned storage', true);
    const qs = d.querySelectorAll('.q[data-q]');
    check('questions still render', qs.length > 0, 'rendered ' + qs.length);
    check('the no-JS notice was hidden by init',
      d.getElementById('nojs').style.display === 'none',
      JSON.stringify(d.getElementById('nojs').style.display));
    check('the fallback paragraph was replaced by the real questions',
      !d.getElementById('qFallback'));

    const r = qs[0].querySelector('input[type="radio"]');
    r.checked = true;
    r.dispatchEvent(new w.Event('change', { bubbles: true }));
    check('selecting an answer updates the counter (autosave degraded, not fatal)',
      /^1 of /.test(d.getElementById('counter').textContent),
      d.getElementById('counter').textContent);
    check('sticky counter updates', /^1\//.test(d.getElementById('pcount').textContent),
      d.getElementById('pcount').textContent);

    const ta = qs[0].querySelector('textarea');
    ta.value = 'poisoned-env note';
    ta.dispatchEvent(new w.Event('input', { bubbles: true }));
    check('typing a note does not throw', ta.value === 'poisoned-env note');

    // The shim is exposed only for this test. A page that was not built from
    // this template will not have it - report that, do not crash on it.
    const shim = w.__RA__ && w.__RA__.store;
    check('the storage shim fell back to memory and still round-trips',
      !!shim && shim.get('__probe__') === null
      && (shim.set('__probe__', 'x'), shim.get('__probe__') === 'x'),
      shim ? 'round-trip failed' : 'no __RA__.store - this page was not built from template.html');

    const text = w.__RA__.asText();
    check('export still builds',
      /FREE-FORM NOTES/.test(text) && /poisoned-env note/.test(text));
    check('export is still pure ASCII', !/[^\x00-\x7F]/.test(text));

    d.getElementById('copy').dispatchEvent(new w.Event('click', { bubbles: true }));
    check('copy falls back to the selectable textarea',
      d.getElementById('manual').classList.contains('show'));
    check('manual textarea carries the whole export',
      (d.getElementById('manualText').value || '').indexOf('FREE-FORM NOTES') !== -1);
    check('copy did NOT claim success',
      d.getElementById('copy').textContent.indexOf('Copied') === -1,
      d.getElementById('copy').textContent);
  }
}

/* 10. DOWNLOAD MUST NEVER FAIL GREEN ------------------------------------
   A sandboxed viewer (the claude.ai artifact host, some embedded previews)
   swallows a page-initiated download silently: the anchor click throws
   nothing and no file arrives. Success is therefore NOT observable and must
   never be claimed. Both branches are exercised.                          */
section('10. hostile: page-initiated download is inert');
{
  // 10a. the anchor click "works" (no throw) but the viewer swallowed it.
  const b = build({
    beforeParse: function (window) {
      window.URL.createObjectURL = function () { return 'blob:stub'; };
    }
  });
  const origClick = b.w.HTMLAnchorElement.prototype.click;
  b.w.HTMLAnchorElement.prototype.click = function () { /* swallowed */ };
  b.d.getElementById('dl').dispatchEvent(new b.w.Event('click', { bubbles: true }));
  b.w.HTMLAnchorElement.prototype.click = origClick;

  check('download never flashes success',
    b.d.getElementById('dl').textContent.indexOf('Downloaded') === -1
    && b.d.getElementById('copy').textContent.indexOf('Downloaded') === -1,
    b.d.getElementById('dl').textContent);
  check('download also reveals the selectable text',
    b.d.getElementById('manual').classList.contains('show'));
  check('the revealed text is the full export',
    (b.d.getElementById('manualText').value || '').indexOf('FREE-FORM NOTES') !== -1);
  check('the message covers BOTH cases (file arrived / nothing arrived)',
    /Download started/.test(b.d.getElementById('manualMsg').textContent)
    && /blocks downloads/.test(b.d.getElementById('manualMsg').textContent),
    b.d.getElementById('manualMsg').textContent.slice(0, 90));
  check('and it tells the reader what to do',
    /press Cmd\+C/.test(b.d.getElementById('manualMsg').textContent),
    b.d.getElementById('manualMsg').textContent.slice(0, 70));

  // 10b. building the blob URL throws outright.
  const c = build({
    beforeParse: function (window) {
      window.URL.createObjectURL = function () { throw new Error('blocked'); };
    }
  });
  c.d.getElementById('dl').dispatchEvent(new c.w.Event('click', { bubbles: true }));
  check('a throwing download path also reveals the text',
    c.d.getElementById('manual').classList.contains('show'));
  check('a throwing download path says it was blocked, not started',
    /Download was blocked/.test(c.d.getElementById('manualMsg').textContent),
    c.d.getElementById('manualMsg').textContent.slice(0, 70));
  check('a throwing download path still never claims success',
    c.d.getElementById('dl').textContent.indexOf('Downloaded') === -1);
}

/* 11. per-artifact config hygiene --------------------------------------- */
section('11. per-artifact config');
{
  check('exposes the storage shim for this test only',
    /store: store/.test(RAW),
    'build this page from template.html');
  check('the whole document is pure ASCII (no charset header on a local file)',
    !/[^\x00-\x7F]/.test(RAW),
    JSON.stringify((RAW.match(/[^\x00-\x7F]/g) || []).slice(0, 5)));
  check('no raw localStorage call bypasses the shim',
    !/[^.\w]localStorage\.(get|set)Item/.test(
      RAW.replace(/window\.localStorage\.(get|set)Item/g, 'SHIM')),
    (RAW.match(/\S*localStorage\.(get|set)Item/g) || []).join(' '));
}

console.log('\n' + '-'.repeat(46));
console.log((fail ? 'FAILED' : 'PASSED') + ': ' + pass + ' passed, ' + fail + ' failed\n');
process.exit(fail ? 1 : 0);
}

main().catch(function (e) {
  console.error('\nharness crashed: ' + (e && e.stack || e));
  process.exit(2);
});
