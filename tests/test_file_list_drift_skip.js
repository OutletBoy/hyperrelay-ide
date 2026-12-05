// tests/test_file_list_drift_skip.js
//
// Track-3 S6c Task 6 -- behavioral coverage for the drift-protection
// "Keep" affordance in js/components/file-list.js.
//
// The shared modal file-list renderer gains a third row state beyond
// "will revert" and "failure": a PROTECTED "Keep" row for files the
// revert engine deliberately leaves untouched (a file the user edited
// out-of-band, or a binary file that cannot be text-reverted). The
// backend guarantees these records carry will_skip:true plus a
// skip_reason of 'user_edited' | 'binary' (see Tasks 1-5).
//
// Coverage (via the module's exported _internals, structure-independent):
//   Group 1: isWillRevertRecord -- a will_skip record is NOT counted as
//            will-revert.
//   Group 2: computeFooterText -- the mirrored "Will revert N, keep M"
//            summary when keeps exist; the legacy strings when none do.
//   Group 3: buildRowStats -- the two exact spec-mandated reason strings,
//            rendered on a NON-destructive protected chip.
//
// Run: node tests/test_file_list_drift_skip.js

'use strict';

const fs = require('fs');
const path = require('path');

let _passed = 0;
let _failed = 0;

function assert(condition, label) {
    if (condition) {
        _passed += 1;
        process.stdout.write('  PASS  ' + label + '\n');
    } else {
        _failed += 1;
        process.stdout.write('  FAIL  ' + label + '\n');
    }
}

// ---------------------------------------------------------------------------
// Minimal DOM shim -- enough surface to instantiate a stats span and query
// its children. Mirrors the shim in verification/test_file_list_render.py.
// ---------------------------------------------------------------------------

function createElement(tag) {
    const el = {
        tagName: String(tag).toUpperCase(),
        children: [],
        attributes: {},
        dataset: {},
        classList_: new Set(),
        style: {},
        textContent: '',
        title: '',
        id: '',
        get className() { return Array.from(this.classList_).join(' '); },
        set className(v) { this.classList_ = new Set(String(v).split(/\s+/).filter(Boolean)); },
        appendChild: function (child) { child.parentNode = this; this.children.push(child); return child; },
        setAttribute: function (k, v) {
            this.attributes[k] = String(v);
            if (k && k.indexOf('data-') === 0) {
                const camel = k.slice(5).replace(/-([a-z])/g, function (_, c) { return c.toUpperCase(); });
                this.dataset[camel] = String(v);
            }
        },
        getAttribute: function (k) {
            return Object.prototype.hasOwnProperty.call(this.attributes, k) ? this.attributes[k] : null;
        },
        querySelector: function (sel) { return _querySelector(this, sel); },
        querySelectorAll: function (sel) { return _querySelectorAll(this, sel); },
    };
    el.classList = {
        add: function () { for (let i = 0; i < arguments.length; i += 1) el.classList_.add(arguments[i]); },
        remove: function () { for (let i = 0; i < arguments.length; i += 1) el.classList_.delete(arguments[i]); },
        contains: function (c) { return el.classList_.has(c); },
    };
    return el;
}

function _matches(el, sel) {
    if (!el || !sel) return false;
    if (sel.charAt(0) === '.') return el.classList_.has(sel.slice(1));
    if (sel.charAt(0) === '#') return el.id === sel.slice(1);
    return el.tagName === sel.toUpperCase();
}

function _querySelector(root, sel) {
    for (let i = 0; i < root.children.length; i += 1) {
        const c = root.children[i];
        if (_matches(c, sel)) return c;
        const inner = _querySelector(c, sel);
        if (inner) return inner;
    }
    return null;
}

function _querySelectorAll(root, sel) {
    const out = [];
    (function walk(node) {
        for (let i = 0; i < node.children.length; i += 1) {
            const c = node.children[i];
            if (_matches(c, sel)) out.push(c);
            walk(c);
        }
    })(root);
    return out;
}

global.document = { createElement: createElement };
global.window = { addEventListener: function () {} };

// ---------------------------------------------------------------------------
// Load file-list.js -- strip ES module syntax for direct eval (the harness
// pattern established in verification/test_file_list_render.py).
// ---------------------------------------------------------------------------

const JS_PATH = path.resolve(__dirname, '..', 'js', 'components', 'file-list.js');
let src = fs.readFileSync(JS_PATH, 'utf-8');
src = src.replace(/^export\s*\{[\s\S]*?\};?\s*$/m, '');
src = src.replace(/^export\s+/gm, '');
src = src.replace(/^import[\s\S]*?;\s*$/gm, '');

const factory = new Function(
    'document', 'window', 'global',
    src + '\n;return {' +
        ' isWillRevertRecord: isWillRevertRecord,' +
        ' isWillSkipRecord: typeof isWillSkipRecord === "function" ? isWillSkipRecord : null,' +
        ' computeFooterText: computeFooterText,' +
        ' buildRowStats: buildRowStats' +
    ' };'
);
const M = factory(global.document, global.window, global);

// ---------------------------------------------------------------------------
// Group 1 -- isWillRevertRecord excludes protected (will_skip) records
// ---------------------------------------------------------------------------

console.log('Group 1: isWillRevertRecord excludes will_skip records');

const keptDrift = { path: 'edited.py', status: 'revertable', action: 'restore',
                    diff_stats: { added: 4, removed: 2 }, label: null,
                    will_skip: true, skip_reason: 'user_edited' };
const cleanRevert = { path: 'clean.py', status: 'revertable', action: 'restore',
                      diff_stats: { added: 4, removed: 2 }, label: null,
                      will_skip: false, skip_reason: null };

assert(M.isWillRevertRecord(keptDrift) === false,
    "1.1 a will_skip record is NOT a will-revert record");
assert(M.isWillRevertRecord(cleanRevert) === true,
    "1.2 a clean revertable+restore record stays will-revert");

// ---------------------------------------------------------------------------
// Group 2 -- computeFooterText renders the mirrored "Will revert N, keep M"
// ---------------------------------------------------------------------------

console.log('Group 2: computeFooterText mirrored keep summary');

const twoRevertOneKeep = [
    { path: 'a.py', status: 'revertable', action: 'restore', diff_stats: { added: 1, removed: 0 }, label: null, will_skip: false, skip_reason: null },
    { path: 'b.py', status: 'revertable', action: 'restore', diff_stats: { added: 0, removed: 1 }, label: null, will_skip: false, skip_reason: null },
    { path: 'c.py', status: 'revertable', action: 'restore', diff_stats: { added: 2, removed: 2 }, label: null, will_skip: true, skip_reason: 'user_edited' },
];
assert(M.computeFooterText(twoRevertOneKeep) === 'Will revert 2, keep 1',
    "2.1 keeps present -> 'Will revert 2, keep 1' (saw '" + M.computeFooterText(twoRevertOneKeep) + "')");

const oneRevertOneKeepOneFail = [
    { path: 'a.py', status: 'revertable', action: 'restore', diff_stats: { added: 1, removed: 0 }, label: null, will_skip: false, skip_reason: null },
    { path: 'b.png', status: 'binary', action: 'restore', diff_stats: null, label: null, will_skip: true, skip_reason: 'binary' },
    { path: 'c.py', status: 'missing_backup', action: 'skip', diff_stats: null, label: null, will_skip: false, skip_reason: null },
];
assert(M.computeFooterText(oneRevertOneKeepOneFail) === 'Will revert 1, keep 1',
    "2.2 revert+keep+failure -> 'Will revert 1, keep 1' (saw '" + M.computeFooterText(oneRevertOneKeepOneFail) + "')");

// No-regression: the legacy strings survive when there are zero keeps.
const noKeeps = [
    { path: 'a.py', status: 'revertable', action: 'restore', diff_stats: { added: 1, removed: 0 }, label: null, will_skip: false, skip_reason: null },
    { path: 'b.py', status: 'revertable', action: 'restore', diff_stats: { added: 0, removed: 1 }, label: null, will_skip: false, skip_reason: null },
];
assert(M.computeFooterText(noKeeps) === 'Will revert all 2 files.',
    "2.3 no keeps -> legacy 'Will revert all 2 files.' preserved");

const partialNoKeeps = [
    { path: 'a.py', status: 'revertable', action: 'restore', diff_stats: { added: 1, removed: 0 }, label: null, will_skip: false, skip_reason: null },
    { path: 'b.py', status: 'missing_backup', action: 'skip', diff_stats: null, label: null, will_skip: false, skip_reason: null },
];
assert(M.computeFooterText(partialNoKeeps) === 'Will revert 1 of 2 files.',
    "2.4 partial, no keeps -> legacy 'Will revert 1 of 2 files.' preserved");

// ---------------------------------------------------------------------------
// Group 3 -- buildRowStats renders the protected reason strings
// ---------------------------------------------------------------------------

console.log('Group 3: buildRowStats protected reason strings');

function keepChip(record) {
    const wrap = M.buildRowStats(record);
    return wrap && wrap.querySelector('.file-list-stat-keep');
}

const driftStats = keepChip({ path: 'e.py', status: 'revertable', action: 'restore',
    diff_stats: { added: 1, removed: 1 }, label: null, will_skip: true, skip_reason: 'user_edited' });
assert(driftStats && driftStats.textContent === 'Keep -- you edited this since',
    "3.1 skip_reason=user_edited -> 'Keep -- you edited this since'");

const binaryStats = keepChip({ path: 'logo.png', status: 'binary', action: 'restore',
    diff_stats: null, label: null, will_skip: true, skip_reason: 'binary' });
assert(binaryStats && binaryStats.textContent === "Keep -- binary file (can't text-revert)",
    "3.2 skip_reason=binary -> 'Keep -- binary file (can't text-revert)'");

// Default-safe: a will_skip record with no explicit reason falls to the
// drift copy rather than rendering a bare diff stat.
const defaultStats = keepChip({ path: 'x.py', status: 'revertable', action: 'restore',
    diff_stats: { added: 3, removed: 0 }, label: null, will_skip: true, skip_reason: null });
assert(defaultStats && defaultStats.textContent === 'Keep -- you edited this since',
    "3.3 will_skip with null reason -> drift copy (default-safe)");

// The protected chip must NOT carry the destructive failure tone (AC5).
assert(driftStats && driftStats.classList_.has('file-list-stat-failure') === false,
    "3.4 protected chip does NOT reuse the destructive failure style");

// A clean revert record is unchanged -- no protected chip on a normal row.
const cleanWrap = M.buildRowStats(cleanRevert);
assert(cleanWrap && cleanWrap.querySelector('.file-list-stat-keep') === null,
    "3.5 a clean revert record renders no protected chip (no-regression)");

// ---------------------------------------------------------------------------

console.log('');
console.log('Summary: ' + _passed + ' passed, ' + _failed + ' failed');
process.exit(_failed === 0 ? 0 : 1);
