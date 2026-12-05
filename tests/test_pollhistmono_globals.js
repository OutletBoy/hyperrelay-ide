// tests/test_pollhistmono_globals.js
//
// pollhistmono (plan: docs/PLANS/ide-phone/2026-09-23-pollhistmono-split-the-chat-history-file.md)
// splits js/components/poll-history.js into modules behind a thin entry file.
// Other files and inline onclick strings reach this code BY NAME
// (window.pollHistory, onclick="runTerminalCommand(...)", ...), so the split
// is only safe if every name the old file published survives with the same
// parameters.
//
// D2 -- THE SURFACE IS DERIVED, NOT TYPED. The baseline is the file as it
// stood at BASE_SHA (read with `git show`), evaluated in a sandbox; whatever
// it assigned onto `window`, and whatever it exported, is the contract. The
// live surface is the entry file imported as the real ES module the browser
// loads. A name that goes missing, stops being a function, or changes its
// parameter list fails here.
//
// Run: node --test tests/test_pollhistmono_globals.js

'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');
const { execFileSync } = require('child_process');
const { pathToFileURL } = require('url');

const REPO = path.join(__dirname, '..');
const ENTRY = path.join(REPO, 'js', 'components', 'poll-history.js');
// The last commit before the split touched the file (plan commit, 2026-09-23).
const BASE_SHA = 'fc597d4d221452b3586e9c32271ce0777b991744';

function paramText(fn) {
    const src = Function.prototype.toString.call(fn);
    return src.slice(src.indexOf('(') + 1, src.indexOf(')')).replace(/\s+/g, ' ').trim();
}

function describeSurface(win, exportsObj) {
    const names = {};
    for (const key of Object.keys(win)) {
        const val = win[key];
        names[key] = typeof val === 'function'
            ? { type: 'function', length: val.length, params: paramText(val) }
            : { type: typeof val };
    }
    return { window: names, exports: Object.keys(exportsObj).sort() };
}

function baselineSurface() {
    const src = execFileSync('git', ['show', `${BASE_SHA}:js/components/poll-history.js`], {
        cwd: REPO, encoding: 'utf-8', maxBuffer: 8 * 1024 * 1024,
    });
    const exportMatch = src.match(/^export\s*\{([^}]*)\}\s*;?/m);
    const exportNames = exportMatch
        ? exportMatch[1].split(',').map((n) => n.trim()).filter(Boolean)
        : [];
    let body = src.replace(/import\s*\{[\s\S]*?\}\s*from\s*['"][^'"]+['"];?\n?/g, '');
    body = body.replace(/^export\s*\{[\s\S]*?\}\s*;?\s*\n?/gm, '');
    body += `\nreturn { ${exportNames.join(', ')} };\n`;
    const win = {};
    const exported = new Function('window', body)(win); // eslint-disable-line no-new-func
    return describeSurface(win, exported);
}

async function liveSurface() {
    globalThis.window = {};
    const mod = await import(pathToFileURL(ENTRY).href);
    return describeSurface(globalThis.window, mod);
}

let baseline;
let live;

test('setup: the baseline and live surfaces load', async () => {
    baseline = baselineSurface();
    live = await liveSurface();
    // Positive control: the scan finds the names the old file is known to
    // publish, so an empty or broken scan cannot pass the checks below.
    assert.ok(Object.keys(baseline.window).length >= 12,
        `baseline scan found only ${Object.keys(baseline.window).length} window names`);
    for (const known of ['pollHistory', 'runTerminalCommand', 'showRevertConfirmationModal']) {
        assert.equal(baseline.window[known] && baseline.window[known].type, 'function',
            `baseline scan missed ${known}`);
    }
    assert.deepEqual(baseline.exports, ['pollHistory']);
});

test('D2: every window name the old file published is still published', () => {
    for (const name of Object.keys(baseline.window)) {
        assert.ok(Object.prototype.hasOwnProperty.call(live.window, name),
            `window.${name} is no longer published by js/components/poll-history.js`);
    }
});

test('D2: every published function keeps its type, arity and parameter list', () => {
    for (const [name, was] of Object.entries(baseline.window)) {
        const now = live.window[name];
        assert.ok(now, `window.${name} missing`);
        assert.equal(now.type, was.type, `window.${name} changed type`);
        if (was.type !== 'function') continue;
        assert.equal(now.length, was.length, `window.${name} arity ${was.length} -> ${now.length}`);
        assert.ok(sameOrDefaultedTail(was.params, now.params),
            `window.${name} parameters "${was.params}" -> "${now.params}"`);
    }
});

// A name may grow only by trailing parameters that carry a default: every
// caller that reaches it by name still passes a valid argument list
// (stopall-e added `cause = null` to runTerminalCommand). Anything else --
// a renamed, removed, reordered or required new parameter -- fails.
function sameOrDefaultedTail(was, now) {
    if (now === was) return true;
    const head = was ? was + ', ' : '';
    if (!now.startsWith(head)) return false;
    return now.slice(head.length).split(',').every((p) => /^\s*[A-Za-z_$][\w$]*\s*=\s*\S/.test(p));
}

test('D2: the parameter check allows only a defaulted tail (both ways)', () => {
    assert.ok(sameOrDefaultedTail('a, b = false', 'a, b = false'));
    assert.ok(sameOrDefaultedTail('a, b = false', 'a, b = false, cause = null'));
    assert.ok(sameOrDefaultedTail('', 'cause = null'));
    assert.ok(!sameOrDefaultedTail('a, b = false', 'a, b = false, cause'), 'a required new tail');
    assert.ok(!sameOrDefaultedTail('a, b = false', 'x, b = false, cause = null'), 'a renamed head');
    assert.ok(!sameOrDefaultedTail('a, b = false', 'a'), 'a removed parameter');
});

test('D2: the entry file still exports what it exported', () => {
    for (const name of baseline.exports) {
        assert.ok(live.exports.includes(name), `export ${name} missing from poll-history.js`);
    }
});

test('D2: the entry file is still the one app.js imports', () => {
    const app = fs.readFileSync(path.join(REPO, 'js', 'app.js'), 'utf-8');
    assert.match(app, /import '\.\/components\/poll-history\.js';/);
});

// ---------------------------------------------------------------------------
// REAL BROWSER (addendum 1, item 3). tests/lib_pollhistmono_browser.py starts
// the real server on an ephemeral port, opens the real page in Chromium with
// this file's own history path active, and prints one RESULT line. Each test
// below reads one fact from it. HR_POLLHIST_EVIDENCE=<folder> keeps
// screenshots.
// ---------------------------------------------------------------------------

let browserResult = null;

function runBrowserProbe() {
    if (browserResult) return browserResult;
    const { spawnSync } = require('child_process');
    const args = [path.join(__dirname, 'lib_pollhistmono_browser.py')];
    if (process.env.HR_POLLHIST_EVIDENCE) args.push('--evidence', process.env.HR_POLLHIST_EVIDENCE);
    const run = spawnSync('py', args, { cwd: REPO, encoding: 'utf-8', timeout: 480000, maxBuffer: 16 * 1024 * 1024 });
    const line = String(run.stdout || '').split(/\r?\n/).find((l) => l.startsWith('RESULT '));
    assert.ok(line, `browser probe printed no RESULT line (status ${run.status}, signal ${run.signal}):\n`
        + String(run.stderr || '').slice(-2000));
    browserResult = JSON.parse(line.slice('RESULT '.length));
    return browserResult;
}

function probe(t) {
    const r = runBrowserProbe();
    if (r.skip) { t.skip(r.skip); return null; }
    assert.equal(r.ok, true, `browser probe failed: ${r.error}\n${r.server_tail || ''}`);
    return r;
}

test('browser: history renders in server order on first paint', (t) => {
    const r = probe(t); if (!r) return;
    assert.ok(r.first_paint_count >= 30, `only ${r.first_paint_count} messages painted`);
    assert.equal(r.first_paint_order_ok, true);
});

test('browser: a new message arrives and APPEARS, old nodes are not rebuilt', (t) => {
    const r = probe(t); if (!r) return;
    assert.equal(r.after_new_count, r.first_paint_count + 1);
    assert.equal(r.new_is_last, true, 'the new message is not the last one shown');
    assert.equal(r.old_nodes_kept, true, 'existing messages were re-created instead of kept');
});

test('browser: a scrolled-up reader stays put while polls bring nothing new', (t) => {
    const r = probe(t); if (!r) return;
    assert.equal(r.scrollable, true, 'the fixture chat does not scroll; the check would be vacuous');
    assert.ok(r.idle_polls_seen >= 2, `only ${r.idle_polls_seen} polls ran in the idle window`);
    assert.equal(r.scroll_top_after_idle, r.scroll_top_before_idle, 'an idle poll moved the scroll position');
});

// chatscroll (master e5297b91c, ported into widgets.js): scrollToBottom now
// follows a reader at the bottom and never pulls a reader above down.
test('browser: a new message leaves a reader above where they are and shows the badge', (t) => {
    const r = probe(t); if (!r) return;
    assert.equal(r.scroll_top_after_new, r.scroll_top_before_idle, 'a new message pulled a reader above down');
    assert.equal(r.badge_shown_after_new, true, 'the "new messages" badge did not show');
});

test('browser: a reader at the bottom follows the next new message', (t) => {
    const r = probe(t); if (!r) return;
    assert.equal(r.follow_count, r.after_new_count + 1);
    assert.equal(r.at_bottom_after_follow, true, 'a reader at the bottom was left behind');
});

test('browser: one Run click that the person cancels calls the handler exactly once', (t) => {
    const r = probe(t); if (!r) return;
    assert.equal(r.tool_shell_cancel_calls.length, 1,
        `runTerminalCommand ran ${r.tool_shell_cancel_calls.length} times: ${JSON.stringify(r.tool_shell_cancel_calls)}`);
    assert.match(r.tool_shell_cancel_calls[0][0], /pollhistmono-tool-widget/);
});

test('browser: one confirmed Run click runs the command exactly once', (t) => {
    const r = probe(t); if (!r) return;
    assert.equal(r.tool_shell_run_calls.length, 1, JSON.stringify(r.tool_shell_run_calls));
    assert.equal(r.tool_shell_terminal_hits, 1, 'the terminal endpoint was not called exactly once');
    assert.equal(r.tool_shell_output_shown, true);
});

test('browser: one Apply Patch click fires the patch handler exactly once', (t) => {
    const r = probe(t); if (!r) return;
    assert.equal(r.patch_calls, 1);
});

test('browser: the revert confirm window paints every section and closes every way', (t) => {
    const r = probe(t); if (!r) return;
    for (const text of ['Confirm Revert', 'Files (2):', 'src/kept.py', '+3 -1', 'src/gone.py',
        '1 artifact file(s) will be synced', 'plan.md', '2 checkpoint(s) after this point',
        'Cancel (esc)', 'Confirm']) {
        assert.ok(r.modal_text.includes(text), `revert window is missing "${text}"`);
    }
    assert.equal(r.modal_overlays, 1);
    assert.equal(r.modal_closed_by_escape, true);
    assert.equal(r.modal_closed_by_outside_click, true);
    assert.equal(r.modal_closed_by_cancel, true);
    assert.equal(r.revert_calls_before_confirm, 0, 'closing the window reverted anyway');
    assert.equal(r.revert_calls_after_confirm, 1);
    assert.equal(r.modal_gone_after_confirm, true);
    assert.equal(r.history_back_after_revert, r.follow_count);
});

test('browser: messages the server drops leave the page; an empty history empties it', (t) => {
    const r = probe(t); if (!r) return;
    assert.equal(r.after_drop_ids_ok, true, 'the page does not match the server list after two messages were dropped');
    assert.equal(r.after_drop_rest_kept, true, 'dropping two messages re-created the others');
    assert.equal(r.after_empty_count, 0, `${r.after_empty_count} messages left on screen for an empty history`);
});

test('browser: a refused Recycle Bin delete asks, and only a yes deletes permanently', (t) => {
    const r = probe(t); if (!r) return;
    assert.deepEqual(r.delete_yes_bodies, [{ path: 'probe/gone.txt' }, { path: 'probe/gone.txt', permanent: true }]);
    assert.match(r.delete_yes_label, /Deleted/);
    assert.deepEqual(r.delete_no_bodies, [{ path: 'probe/gone.txt' }], 'a no still sent the permanent delete');
    assert.doesNotMatch(r.delete_no_label, /Deleted/, 'a declined delete was shown as Deleted');
});

test('browser: no uncaught page errors during the whole pass', (t) => {
    const r = probe(t); if (!r) return;
    assert.deepEqual(r.page_errors, []);
});

test('browser: a slow link paints the chat with no uncaught errors (poll timer waits for the module)', (t) => {
    const r = probe(t); if (!r) return;
    assert.equal(r.slow_load_count, r.first_paint_count, 'the chat did not paint over the slow link');
    assert.deepEqual(r.slow_load_errors, []);
});

test('event-delegation.js no longer calls runTerminalCommand (the inline onclick is the one path)', () => {
    const src = fs.readFileSync(path.join(REPO, 'js', 'components', 'event-delegation.js'), 'utf-8');
    const code = src.split('\n').filter((l) => !/^\s*(\/\/|\*)/.test(l)).join('\n');
    assert.doesNotMatch(code, /runTerminalCommand\s*\(/);
});

// ---------------------------------------------------------------------------
// SIZE CEILING (CLAUDE.md sec-9; addendum 1, item 4). Every file of the chat-
// history code is under the ~700-line soft ceiling and every function it
// defines -- the modules export all of theirs, so none escapes the count --
// is at most 120 lines. Every module behind the entry file is imported by
// the entry file or by another module (no orphans).
// ---------------------------------------------------------------------------

const MODULE_DIR = path.join(REPO, 'js', 'components', 'poll-history');

function moduleFiles() {
    return fs.readdirSync(MODULE_DIR).filter((f) => f.endsWith('.js')).sort();
}

test('ceiling: the entry file and every module are under 700 lines', () => {
    const files = [ENTRY, ...moduleFiles().map((f) => path.join(MODULE_DIR, f))];
    assert.ok(files.length >= 2, 'no modules behind the entry file');
    for (const file of files) {
        const lines = fs.readFileSync(file, 'utf-8').split('\n').length;
        assert.ok(lines <= 700, `${path.relative(REPO, file)} is ${lines} lines`);
    }
});

test('ceiling: every function in the modules is at most 120 lines, and all are counted', async () => {
    globalThis.window = globalThis.window || {};
    let counted = 0;
    for (const f of moduleFiles()) {
        const file = path.join(MODULE_DIR, f);
        const mod = await import(pathToFileURL(file).href);
        const src = fs.readFileSync(file, 'utf-8');
        const declared = [...src.matchAll(/^(?:async\s+)?function\s+(\w+)\s*\(/gm)].map((m) => m[1]);
        for (const name of declared) {
            assert.equal(typeof mod[name], 'function', `${f}: ${name} is declared but not exported, so it escapes the count`);
            const length = Function.prototype.toString.call(mod[name]).split('\n').length;
            assert.ok(length <= 120, `${f}: ${name} is ${length} lines`);
            counted++;
        }
    }
    // Positive control: the old file's 13 top-level functions all live here now.
    assert.ok(counted >= 13, `only ${counted} functions counted`);
});

test('ceiling: every module is imported by the entry file or another module', () => {
    const sources = [fs.readFileSync(ENTRY, 'utf-8'),
        ...moduleFiles().map((f) => fs.readFileSync(path.join(MODULE_DIR, f), 'utf-8'))].join('\n');
    for (const f of moduleFiles()) {
        assert.match(sources, new RegExp(`from '\./(?:poll-history/)?${f.replace('.', '\.')}'`),
            `js/components/poll-history/${f} is not imported anywhere`);
    }
});
