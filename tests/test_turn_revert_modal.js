// tests/test_turn_revert_modal.js
//
// 2026-07-26 -- THE DEAD-HANDLER GUARD.
//
// Bug under guard (LA-hit, live): kebab-menu.js's `revert` case called
// `window.openRevertModalForTurn(turn)` behind a `typeof === 'function'` guard,
// and that global was assigned NOWHERE in the codebase. Even had the menu item
// been reachable (it was not -- see tests/test_turn_revert_scope.js), the click
// would have silently done nothing. Identical class to the HOTFIX-theta defect
// at kebab-menu.js:189-193 (dead `window.forkFromMessage`), which the C4a CQ
// flagged as carry-forward #5 in 2026-05-20 and which was never closed.
//
// Fix under test: js/components/turn-revert-modal.js implements the handler and
// publishes the global. It drives the ONE REAL per-file revert path that already
// ships -- FileDiffCardRenderer.applyRevertAction(card, 'commit'), the same call
// the in-card Revert button folds into after its own confirmation -- once per
// revertable file-diff card in the turn. It introduces NO new transport: wiring a
// third parallel revert implementation on a data-loss surface is the defect this
// test also guards against (Group 5).
//
// Mutation proof this file kills:
//   (b) handler stubbed back to a typeof-guarded missing global -> Group 1 fails
//
// Run: node tests/test_turn_revert_modal.js

'use strict';

const fs = require('fs');
const path = require('path');

let _passed = 0;
let _failed = 0;
const _failures = [];

function assert(condition, label) {
    if (condition) { _passed += 1; process.stdout.write(`  PASS  ${label}\n`); }
    else { _failed += 1; _failures.push(label); process.stdout.write(`  FAIL  ${label}\n`); }
}

const PROJECT_ROOT = path.join(__dirname, '..');
const J = (...p) => path.join(PROJECT_ROOT, ...p);

// ---------------------------------------------------------------------------
// DOM shim (class + class[attr] selectors -- the forms the predicate uses)
// ---------------------------------------------------------------------------

function makeEl(tag, className, attrs) {
    const el = {
        nodeType: 1,
        _text: '',
        title: '',
        tagName: String(tag || 'div').toUpperCase(),
        className: className || '',
        _attrs: Object.assign({}, attrs || {}),
        children: [],
        parentNode: null,
        setAttribute(k, v) { this._attrs[k] = String(v); },
        getAttribute(k) {
            return Object.prototype.hasOwnProperty.call(this._attrs, k) ? this._attrs[k] : null;
        },
        removeAttribute(k) { delete this._attrs[k]; },
        hasAttribute(k) { return Object.prototype.hasOwnProperty.call(this._attrs, k); },
        appendChild(c) { c.parentNode = this; this.children.push(c); return c; },
        get classList() {
            const own = this;
            return { contains(x) { return String(own.className).split(/\s+/).indexOf(x) !== -1; } };
        },
        querySelector(sel) { return _all(this, sel)[0] || null; },
        querySelectorAll(sel) { return _all(this, sel); },
    };
    // textContent aggregates over descendants, as the real DOM does -- Group 2.8
    // reads it off a subtree the real row builder assembled.
    Object.defineProperty(el, 'textContent', {
        get() { return this._text + this.children.map((c) => c.textContent).join(''); },
        set(v) { this._text = String(v == null ? '' : v); this.children = []; },
    });
    return el;
}

function _matches(node, part) {
    const m = /^\.([A-Za-z0-9_-]+)(?:\[([A-Za-z0-9_-]+)\])?$/.exec(part.trim());
    if (!m) throw new Error('test shim: unsupported selector part ' + JSON.stringify(part));
    if (String(node.className).split(/\s+/).indexOf(m[1]) === -1) return false;
    if (m[2] && !node.hasAttribute(m[2])) return false;
    return true;
}

function _all(root, sel) {
    const parts = String(sel).split(',');
    const out = [];
    (function walk(node) {
        (node.children || []).forEach(function (c) {
            for (let i = 0; i < parts.length; i += 1) {
                if (_matches(c, parts[i])) { out.push(c); break; }
            }
            walk(c);
        });
    })(root);
    return out;
}

global.window = {
    matchMedia() { return { matches: false, addEventListener() {}, removeEventListener() {} }; },
};
global.document = {
    createElement(t) { return makeEl(t); },
    getElementById() { return null; },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    addEventListener() {},
    removeEventListener() {},
    head: makeEl('head'),
    body: makeEl('body'),
};

// ---------------------------------------------------------------------------
// Load the real predicate module, then the module under test with its one
// import (openActionRevert) redirected to a recorder. The modal shell itself
// is NOT under test here -- what is under test is which seam the confirm
// click drives, and with what arguments.
// ---------------------------------------------------------------------------

const SCOPE_PATH = J('js', 'components', 'turn-revert-scope.js');
if (fs.existsSync(SCOPE_PATH)) eval(fs.readFileSync(SCOPE_PATH, 'utf-8'));

// The REAL row builder the modal's file list renders with. Loaded so Group 2.8
// can assert the payload produces a visible stat rather than trusting the
// payload's own field names -- the live defect was invisible at payload level.
{
    let payloadsSrc = fs.readFileSync(J('js', 'components', 'revert-preview-payloads.js'), 'utf-8')
        .replace(/^export\s+(async\s+)?(function|const|let|var|class)\s+/gm, '$1$2 ')
        .replace(/^export\s*\{[\s\S]*?\}\s*;?\s*$/gm, '');
    payloadsSrc += '\nglobal.__buildFileListRow = (typeof buildFileListRow === "function") ? buildFileListRow : null;';
    eval(payloadsSrc);
}

const MODAL_PATH = J('js', 'components', 'turn-revert-modal.js');
const MODAL_SRC = fs.existsSync(MODAL_PATH) ? fs.readFileSync(MODAL_PATH, 'utf-8') : '';

const modalCalls = [];
global.__openActionRevert = function (opts) {
    modalCalls.push(opts);
    return {
        setPayload(p) { opts._payload = p; },
        setError(m) { opts._error = m; },
        setExecuting() { opts._executing = true; },
        setFileListNode(n) { opts._fileListNode = n; },
        close() { opts._closed = true; },
    };
};

const revertCalls = [];
global.window.FileDiffCardRenderer = {
    applyRevertAction(card, action, options) {
        revertCalls.push({ path: card.getAttribute('data-fdc-path'), action, options });
        // Mirror the real state machine's post-commit root mutation so the
        // handler's outcome summary reads the same attribute production does.
        card.setAttribute('data-fdc-state', 'reverted');
        return Promise.resolve();
    },
    fdcBuildCardPreviewPayload(card) {
        return { path: card.getAttribute('data-fdc-path') || '', action: 'edit', diff_stats: { added: 2, removed: 1 } };
    },
};

const toasts = [];
global.window.showToast = function (msg, tone) { toasts.push({ msg, tone }); };

if (MODAL_SRC) {
    let src = MODAL_SRC.replace(
        /import\s*\{[\s\S]*?\}\s*from\s*['"]\.\/revert-modal-consumer\.js['"];?/,
        'const openActionRevert = global.__openActionRevert;');
    src = src
        .replace(/^export\s+(async\s+)?(function|const|let|var|class)\s+/gm, '$1$2 ')
        .replace(/^export\s*\{[\s\S]*?\}\s*;?\s*$/gm, '');
    eval(src);
}

const KEBAB_SRC = fs.readFileSync(J('js', 'components', 'kebab-menu.js'), 'utf-8');
const INDEX_SRC = fs.readFileSync(J('index.html'), 'utf-8');

// Group 5 asserts on what the module DOES, so it must read executable source
// only. The header comment deliberately names both the live endpoint and the
// dead revertService path -- documenting which path is real and which is a
// trap is the point of that comment, and a source-text grep that cannot tell
// a comment from a call would punish it.
function codeOnly(src) {
    return String(src)
        .replace(/\/\*[\s\S]*?\*\//g, '')       // block comments
        .replace(/^[ \t]*\/\/.*$/gm, '');        // whole-line // comments
}
const MODAL_CODE = codeOnly(MODAL_SRC);

// ---------------------------------------------------------------------------

function buildTurn(cardSpecs) {
    const turn = makeEl('div', 'chat-turn chat-message');
    turn.setAttribute('data-role', 'assistant');
    turn.setAttribute('data-msg-id', 'm-42');
    const trc = makeEl('div', 'tool-result-card trc-card', { 'data-tool-name': 'file_edit' });
    turn.appendChild(trc);
    cardSpecs.forEach(function (s) {
        trc.appendChild(makeEl('div', 'file-diff-card fdc-root', s));
    });
    return turn;
}

function run() {
    process.stdout.write('Group 1: the handler EXISTS (the dead-global guard)\n');
    assert(MODAL_SRC.length > 0, '1.1 js/components/turn-revert-modal.js exists');
    assert(typeof global.window.openRevertModalForTurn === 'function',
        '1.2 window.openRevertModalForTurn is a live function after the module loads '
        + '(the kebab typeof guard now passes -- the click no longer no-ops)');
    if (typeof global.window.openRevertModalForTurn !== 'function') {
        process.stdout.write(`\n${_passed} passed, ${_failed} failed  (handler absent -- expected RED)\n`);
        process.exit(1);
    }
    assert(/window\.openRevertModalForTurn\s*=/.test(MODAL_SRC),
        '1.3 the module publishes the global the kebab reads');
    assert(/window\.openRevertModalForTurn\s*\(\s*turn\s*\)/.test(KEBAB_SRC),
        '1.4 kebab-menu.js still calls it with the turn element (seam not orphaned)');
    assert(/turn-revert-modal\.js/.test(INDEX_SRC) && /turn-revert-scope\.js/.test(INDEX_SRC),
        '1.5 both new modules are loaded by index.html (no orphan files -- CLAUDE.md sec-9 integration gate)');

    process.stdout.write('\nGroup 2: the modal lists the turn\'s revertable files\n');
    modalCalls.length = 0; revertCalls.length = 0; toasts.length = 0;
    const turn2 = buildTurn([
        { 'data-fdc-path': 'a.txt', 'data-fdc-operation': 'edit' },
        { 'data-fdc-path': 'b.txt', 'data-fdc-operation': 'create' },
    ]);
    global.window.openRevertModalForTurn(turn2);
    assert(modalCalls.length === 1, '2.1 exactly one confirmation modal opens');
    const opened = modalCalls[0] || {};
    const files = (opened.payload && opened.payload.affected_files) || [];
    assert(files.length === 2, `2.2 both revertable files are listed (got ${files.length})`);
    assert(files[0] && files[0].path === 'a.txt', '2.3 row 1 carries the real card path');
    // LIVE-CAUGHT (2026-07-26): the first cut labelled a create-revert 'delete'.
    // /revert/last never unlinks -- it writes the recorded pre_content, which for
    // a create is the empty string, so the file is EMPTIED in place (proven on
    // disk: a 48-byte created file came back as 0 bytes). A confirmation must not
    // promise a delete the server does not perform.
    assert(files.every((f) => f.net_action === 'restore'),
        '2.4 no row claims a delete -- this transport empties a created file, it does not remove it');
    // ... and the create case is disclosed where it can be stated plainly.
    assert(/emptied, not removed/.test((opened.payload || {}).cannotUndoText || ''),
        '2.5 a turn containing a CREATE says so explicitly in the warning');
    // LIVE-CAUGHT: forward stats (+2/-0 for a create) rendered an EMPTY stat cell,
    // because this row renders the effect of the REVERT, not of the original edit.
    assert(files[0] && files[0].diff_stats.added === 1 && files[0].diff_stats.removed === 2,
        `2.6 stats are flipped to revert direction (forward +2/-1 -> revert -2/+1); got `
        + JSON.stringify(files[0] && files[0].diff_stats));
    assert(revertCalls.length === 0, '2.7 nothing is reverted before the user confirms');

    // Render the row through the REAL builder to prove the payload actually
    // produces a visible action stat -- the bug was invisible at payload level.
    const realRow = global.__buildFileListRow ? global.__buildFileListRow(files[0]) : null;
    assert(realRow && /-2/.test(realRow.textContent || ''),
        `2.8 the REAL row builder renders a non-empty revert stat for this payload `
        + `(got ${realRow ? JSON.stringify(realRow.textContent) : 'no builder'})`);

    process.stdout.write('\nGroup 3: confirm drives the REAL per-card revert seam\n');
    opened.onConfirm();
    return Promise.resolve().then(() => Promise.resolve()).then(function () {
        assert(revertCalls.length === 2, `3.1 one commit per revertable card (got ${revertCalls.length})`);
        assert(revertCalls.every((c) => c.action === 'commit'),
            "3.2 each drives applyRevertAction(card, 'commit') -- the SAME seam the in-card "
            + 'Revert button folds into, not a parallel implementation');
        assert(revertCalls[0].path === 'a.txt' && revertCalls[1].path === 'b.txt',
            '3.3 driven in DOM order');
        assert(opened._executing === true, '3.4 the modal is put in its uninterruptible executing state first');
        assert(opened._closed === true, '3.5 the modal closes when the batch settles');
        assert(toasts.length >= 1 && /2/.test(toasts[toasts.length - 1].msg),
            `3.6 an outcome summary naming the real count is surfaced (got ${JSON.stringify(toasts)})`);

        process.stdout.write('\nGroup 4: nothing revertable -> no modal, honest message\n');
        modalCalls.length = 0; revertCalls.length = 0; toasts.length = 0;
        const spent = buildTurn([{ 'data-fdc-path': 'c.txt', 'data-fdc-state': 'reverted' }]);
        global.window.openRevertModalForTurn(spent);
        assert(modalCalls.length === 0, '4.1 no confirmation modal opens when there is nothing to revert');
        assert(revertCalls.length === 0, '4.2 no revert is attempted');
        assert(toasts.length === 1, '4.3 the user is told why nothing happened');

        process.stdout.write('\nGroup 5: cancel is inert + no new transport invented\n');
        modalCalls.length = 0; revertCalls.length = 0;
        const turn5 = buildTurn([{ 'data-fdc-path': 'd.txt' }]);
        global.window.openRevertModalForTurn(turn5);
        if (modalCalls[0] && typeof modalCalls[0].onCancel === 'function') modalCalls[0].onCancel();
        assert(revertCalls.length === 0, '5.1 cancel reverts nothing');
        assert(!/fetch\s*\(/.test(MODAL_CODE),
            '5.2 the handler issues NO fetch of its own -- transport stays owned by the existing card path');
        assert(!/\/api\//.test(MODAL_CODE),
            '5.3 the handler names NO endpoint -- a third parallel revert implementation is the defect this guards');
        assert(!/revertService/.test(MODAL_CODE),
            '5.4 it does not route through the dead revertService card scope '
            + '(previewCardRevert -> _previewAndExecute -> unbound RevertPreviewModal)');

        process.stdout.write(`\n${_passed} passed, ${_failed} failed\n`);
        if (_failures.length) {
            process.stdout.write('Failures:\n');
            _failures.forEach((f) => process.stdout.write(`  - ${f}\n`));
        }
        if (_failed > 0) process.exit(1);
    });
}

run();
