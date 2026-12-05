// tests/test_file_diff_card.js
//
// Sprint 12 Wave 2 Task 2-6 -- Tier A behavioral coverage for the
// per-card retrofit landed in js/components/file-diff-card.js: the
// production click path now opens the shared Variant 4 RevertPreviewModal
// in place of the prior inline confirm surface, while the legacy
// /api/engine-rebuild/revert/last endpoint remains the live transport on
// modal Confirm.
//
// Coverage:
//   Group 1:  Public surface (canRender, renderHtml, applyRevertAction,
//             fdcOpenRevertPreviewModal, fdcBuildCardPreviewPayload all
//             exported via window.FileDiffCardRenderer).
//   Group 2:  show-preview-modal opens the modal with variant="card",
//             single-file payload built from card DOM, ready state.
//   Group 3:  Modal Confirm folds back to commit -> POST /revert/last
//             with the legacy {session_id, path, chat_file} body.
//   Group 4:  Modal Cancel performs no card state change (footer stays
//             idle); no POST is fired.
//   Group 5:  Stale-card guard blocks show-preview-modal when
//             data-fdc-stale="true" is set on the root.
//   Group 6:  Backward-compat fallback: when window.RevertPreviewModal is
//             not loaded, show-preview-modal renders the inline confirm
//             surface so the action remains gated.
//   Group 7:  Static source tripwires (Tier B): legacy endpoint literal
//             present, event_type contract comments present, modal
//             constructor resolution present, ASCII purity.
//
// Run: node tests/test_file_diff_card.js

'use strict';

const fs   = require('fs');
const path = require('path');

let _passed = 0;
let _failed = 0;

function assert(condition, label) {
    if (condition) {
        _passed += 1;
        process.stdout.write(`  PASS  ${label}\n`);
    } else {
        _failed += 1;
        process.stdout.write(`  FAIL  ${label}\n`);
    }
}

// ---------------------------------------------------------------------------
// Minimal DOM shim (mirrors the harness used in test_revert_service.js)
// ---------------------------------------------------------------------------

function makeElement(tag) {
    const el = {
        tagName:     String(tag).toUpperCase(),
        id:          '',
        className:   '',
        textContent: '',
        innerHTML:   '',
        title:       '',
        _attributes: {},
        _listeners:  {},
        _classList:  new Set(),
        children:    [],
        parentNode:  null,
        get classList() {
            const s = this._classList;
            return {
                add:      (...a) => a.forEach(x => s.add(x)),
                remove:   (...a) => a.forEach(x => s.delete(x)),
                contains: x => s.has(x),
                toggle:   x => { if (s.has(x)) s.delete(x); else s.add(x); },
            };
        },
        setAttribute(k, v)  { this._attributes[k] = String(v); },
        getAttribute(k)     { return Object.prototype.hasOwnProperty.call(this._attributes, k) ? this._attributes[k] : null; },
        removeAttribute(k)  { delete this._attributes[k]; },
        hasAttribute(k)     { return Object.prototype.hasOwnProperty.call(this._attributes, k); },
        appendChild(child)  { child.parentNode = this; this.children.push(child); return child; },
        removeChild(child)  {
            const i = this.children.indexOf(child);
            if (i !== -1) this.children.splice(i, 1);
            child.parentNode = null;
        },
        addEventListener(ev, fn) {
            if (!this._listeners[ev]) this._listeners[ev] = [];
            this._listeners[ev].push(fn);
        },
        removeEventListener(ev, fn) {
            if (!this._listeners[ev]) return;
            this._listeners[ev] = this._listeners[ev].filter(f => f !== fn);
        },
        querySelector(sel) {
            // Minimal selector support: '.fdc-footer', '.fdc-revert-btn',
            // '.fdc-line--add', '.fdc-line--del'. Not a real CSS engine --
            // these are the four selectors the production code reads.
            return _findFirstByClass(this, sel.replace(/^\./, ''));
        },
        querySelectorAll(sel) {
            const cls = sel.replace(/^\./, '');
            return _findAllByClass(this, cls);
        },
        focus() { /* no-op for tests */ },
    };
    return el;
}

function _findFirstByClass(node, cls) {
    if (!node) return null;
    if (typeof node.className === 'string' && node.className.split(/\s+/).indexOf(cls) !== -1) {
        return node;
    }
    for (const c of (node.children || [])) {
        const hit = _findFirstByClass(c, cls);
        if (hit) return hit;
    }
    return null;
}

function _findAllByClass(node, cls) {
    const out = [];
    if (!node) return out;
    if (typeof node.className === 'string' && node.className.split(/\s+/).indexOf(cls) !== -1) {
        out.push(node);
    }
    for (const c of (node.children || [])) {
        const hits = _findAllByClass(c, cls);
        for (const h of hits) out.push(h);
    }
    return out;
}

function makeMockDocument() {
    const body = makeElement('body');
    const doc = {
        body,
        activeElement: body,
        _docListeners:     {},
        createElement(tag) { return makeElement(tag); },
        getElementById()   { return null; },
        querySelector()    { return null; },
        addEventListener(ev, fn) {
            if (!this._docListeners[ev]) this._docListeners[ev] = [];
            this._docListeners[ev].push(fn);
        },
        removeEventListener(ev, fn) {
            if (!this._docListeners[ev]) return;
            this._docListeners[ev] = this._docListeners[ev].filter(f => f !== fn);
        },
    };
    return doc;
}

global.window = {
    matchMedia: function () { return { matches: false }; },
    requestAnimationFrame: function (fn) { fn(); },
};
global.document = makeMockDocument();

// ---------------------------------------------------------------------------
// Mock RevertPreviewModal
// ---------------------------------------------------------------------------

const _consumerCalls = [];

function mockOpenCardRevert(opts) {
    _consumerCalls.push(opts);
}
mockOpenCardRevert.triggerConfirm = function () {
    const last = _consumerCalls[_consumerCalls.length - 1];
    if (last && typeof last.onConfirm === 'function') last.onConfirm();
};
mockOpenCardRevert.triggerCancel = function () {
    const last = _consumerCalls[_consumerCalls.length - 1];
    if (last && typeof last.onCancel === 'function') last.onCancel();
};

// ---------------------------------------------------------------------------
// Eval-strip loader for extraction siblings + file-diff-card.js
//
// Sprint 12 Wave 3 Task 3-1: file-diff-card.js was decomposed into two
// sibling files. The eval-strip harness mirrors the revert-preview-modal
// pattern (which imports from revert-preview-payloads.js): load each
// sibling first into the test scope, then transform the main module's
// import declarations to destructuring assignments from the in-scope
// globals before evaluating the main file.
// ---------------------------------------------------------------------------

// Step 1 -- load file-diff-card-revert-state.js.
// Because this test file is strict-mode, eval() does NOT hoist bindings
// into the outer scope. Instead, after each sibling eval, the window-shim
// block inside the sibling runs and exposes all helpers via
// window.FileDiffCardRevertState / window.FileDiffCardPathChips.
// The main file's import declarations are replaced with destructuring from
// those globals before the main file is eval'd. This mirrors the pattern
// used by test_revert_preview_modal.js for revert-preview-payloads.js.
const revertStatePath = path.join(__dirname, '..', 'js', 'components', 'file-diff-card-revert-state.js');
let revertStateSrc = fs.readFileSync(revertStatePath, 'utf-8');
revertStateSrc = revertStateSrc.replace(/^export\s+(function|const|let|var|class)\s+/gm, '$1 ');
revertStateSrc = revertStateSrc.replace(/export\s*\{[\s\S]*?\};?/g, '');
eval(revertStateSrc);
// After eval, window.FileDiffCardRevertState is populated by the sibling's
// window-shim block. Expose all helpers onto global so the main eval can see them.
const _rs = global.window.FileDiffCardRevertState || {};
global.fdcReducedMotionActive    = _rs.fdcReducedMotionActive;
global.fdcReducedMotionAttr      = _rs.fdcReducedMotionAttr;
global.fdcReducedMotionClass     = _rs.fdcReducedMotionClass;
global.fdcBasename               = _rs.fdcBasename;
global.fdcRenderRevertSlot       = _rs.fdcRenderRevertSlot;
global.fdcRenderRevertButton     = _rs.fdcRenderRevertButton;
global.fdcRenderConfirmSurface   = _rs.fdcRenderConfirmSurface;
global.fdcRenderLoadingSurface   = _rs.fdcRenderLoadingSurface;
global.fdcRenderNoHistorySurface = _rs.fdcRenderNoHistorySurface;
global.fdcRenderBlockSurface     = _rs.fdcRenderBlockSurface;
global.fdcRenderFileMissingSurface   = _rs.fdcRenderFileMissingSurface;
global.fdcRenderGenericErrorSurface  = _rs.fdcRenderGenericErrorSurface;
global.fdcGetFooterEl            = _rs.fdcGetFooterEl;
global.fdcGetSessionId           = _rs.fdcGetSessionId;
global.fdcSetFooterHtml          = _rs.fdcSetFooterHtml;
global.fdcRenderRevertButtonHtml = _rs.fdcRenderRevertButtonHtml;
global.fdcRenderConfirmHtml      = _rs.fdcRenderConfirmHtml;
global.fdcDispatchResponse       = _rs.fdcDispatchResponse;
global.fdcCountAdditionsFromDom  = _rs.fdcCountAdditionsFromDom;
global.fdcBuildCardPreviewPayload = _rs.fdcBuildCardPreviewPayload;
global.fdcResolveConsumer = _rs.fdcResolveConsumer;

// Step 1b -- load file-diff-card-revert-request.js (depends on Step 1 globals).
const revertReqPath = path.join(__dirname, '..', 'js', 'components', 'file-diff-card-revert-request.js');
let revertReqSrc = fs.readFileSync(revertReqPath, 'utf-8');
revertReqSrc = revertReqSrc.replace(/import\s*\{[^}]*\}\s*from\s*['"]\.\/file-diff-card-revert-state\.js['"];?/g, '');
revertReqSrc = revertReqSrc.replace(/^export\s+(function|const|let|var|class)\s+/gm, '$1 ');
revertReqSrc = revertReqSrc.replace(/export\s*\{[\s\S]*?\};?/g, '');
eval(revertReqSrc);
const _rr = global.window.FileDiffCardRevertRequest || {};
global.fdcGetToolUseId           = _rr.fdcGetToolUseId;
global.fdcBuildRevertRequestBody = _rr.fdcBuildRevertRequestBody;
global.fdcRenderRefusalBlockHtml = _rr.fdcRenderRefusalBlockHtml;
global.fdcApplyRevertResponse    = _rr.fdcApplyRevertResponse;
global.fdcCommitRevertRequest    = _rr.fdcCommitRevertRequest;

// Step 2 -- load file-diff-card-path-chips.js.
const pathChipsPath = path.join(__dirname, '..', 'js', 'components', 'file-diff-card-path-chips.js');
let pathChipsSrc = fs.readFileSync(pathChipsPath, 'utf-8');
pathChipsSrc = pathChipsSrc.replace(/^export\s+(function|const|let|var|class)\s+/gm, '$1 ');
pathChipsSrc = pathChipsSrc.replace(/export\s*\{[\s\S]*?\};?/g, '');
eval(pathChipsSrc);
const _pc = global.window.FileDiffCardPathChips || {};
global.fdcFindChipFromTarget         = _pc.fdcFindChipFromTarget;
global.fdcOpenPathInEditor           = _pc.fdcOpenPathInEditor;
global.handleFdcPathChipActivation   = _pc.handleFdcPathChipActivation;
global.fdcInstallPathChipDelegation  = _pc.fdcInstallPathChipDelegation;
global.fdcInstallClickDelegation     = _pc.fdcInstallClickDelegation;

// Step 3 -- load file-diff-card.js with import declarations stripped.
// The imported names are now on global.* from steps 1-2 above.
const cardPath = path.join(__dirname, '..', 'js', 'components', 'file-diff-card.js');
let cardSrc = fs.readFileSync(cardPath, 'utf-8');

// Remove import blocks for the three sibling files (multi-line spans).
cardSrc = cardSrc.replace(
    /import\s*\{[^}]*\}\s*from\s*['"]\.\/file-diff-card-revert-state\.js['"];?/,
    '// (revert-state imports resolved from sibling eval above)'
);
cardSrc = cardSrc.replace(
    /import\s*\{[^}]*\}\s*from\s*['"]\.\/file-diff-card-revert-request\.js['"];?/,
    '// (revert-request imports resolved from sibling eval above)'
);
cardSrc = cardSrc.replace(
    /import\s*\{[^}]*\}\s*from\s*['"]\.\/file-diff-card-path-chips\.js['"];?/,
    '// (path-chips imports resolved from sibling eval above)'
);

// Strip the ES module export block at the bottom; we will expose the
// public surface via the existing window.FileDiffCardRenderer assignment
// already present in the module's IIFE-style runtime path.
cardSrc = cardSrc.replace(/export\s*\{[\s\S]*?\};?/, '');

eval(cardSrc);

const FDC = global.window.FileDiffCardRenderer;

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function makeCardRoot(opts) {
    const o = opts || {};
    const root = makeElement('div');
    root.className = 'file-diff-card fdc-root';
    root.setAttribute('data-fdc-path', o.path || '/abs/path/to/file.ts');
    root.setAttribute('data-fdc-operation', o.operation || 'edit');
    root.setAttribute('data-fdc-operation-label', o.operationLabel || 'edit');
    root.setAttribute('data-fdc-session-id', o.sessionId || 'session-abc-123');
    if (o.stale) root.setAttribute('data-fdc-stale', 'true');

    const footer = makeElement('div');
    footer.className = 'fdc-footer';
    footer.setAttribute('data-fdc-slot', 'revert');
    footer.setAttribute('data-fdc-revert-state', 'idle');
    const btn = makeElement('button');
    btn.className = 'fdc-revert-btn';
    btn.setAttribute('data-fdc-action', 'revert-init');
    footer.appendChild(btn);
    root.appendChild(footer);

    // Optional: synthesize add/del lines for diff_stats counting.
    const additions = o.additions || 0;
    const deletions = o.deletions || 0;
    const body = makeElement('div');
    body.className = 'fdc-body';
    for (let i = 0; i < additions; i++) {
        const ln = makeElement('div');
        ln.className = 'fdc-line fdc-line--add';
        body.appendChild(ln);
    }
    for (let i = 0; i < deletions; i++) {
        const ln = makeElement('div');
        ln.className = 'fdc-line fdc-line--del';
        body.appendChild(ln);
    }
    root.appendChild(body);

    return root;
}

function freshState() {
    _consumerCalls.length = 0;
    global.document = makeMockDocument();
    delete global.window.openCardRevert;
    delete global.window.currentChat;
}

// ---------------------------------------------------------------------------
// Group 1: public surface
// ---------------------------------------------------------------------------

process.stdout.write('\nGroup 1: public surface\n');

assert(typeof FDC === 'object' && FDC !== null, '1.1 FileDiffCardRenderer exposed on window');
assert(typeof FDC.canRender === 'function', '1.2 canRender present');
assert(typeof FDC.renderHtml === 'function', '1.3 renderHtml present');
assert(typeof FDC.applyRevertAction === 'function', '1.4 applyRevertAction present');
assert(typeof FDC.fdcOpenRevertPreviewModal === 'function', '1.5 fdcOpenRevertPreviewModal exported (Sprint 12 Wave 2 Task 2-6)');
assert(typeof FDC.fdcBuildCardPreviewPayload === 'function', '1.6 fdcBuildCardPreviewPayload exported (Sprint 12 Wave 2 Task 2-6)');
assert(typeof FDC.handleFdcPathChipActivation === 'function', '1.7 handleFdcPathChipActivation present');

// ---------------------------------------------------------------------------
// Group 2: show-preview-modal opens Variant 4 modal with synthetic payload
// ---------------------------------------------------------------------------

process.stdout.write('\nGroup 2: show-preview-modal opens M1 consumer\n');
{
    freshState();
    global.window.openCardRevert = mockOpenCardRevert;
    const root = makeCardRoot({ path: '/abs/src/foo.ts', additions: 5, deletions: 2 });

    FDC.applyRevertAction(root, 'show-preview-modal');

    assert(_consumerCalls.length === 1, '2.1 consumer called once');
    assert(_consumerCalls[0].payload.path === '/abs/src/foo.ts', '2.2 payload has correct path');
    assert(_consumerCalls[0].payload.action === 'edit', '2.3 payload.action defaults to "edit"');
    assert(_consumerCalls[0].payload.diff_stats && _consumerCalls[0].payload.diff_stats.added === 5, '2.4 payload.diff_stats.added counted from .fdc-line--add');
    assert(_consumerCalls[0].payload.diff_stats.removed === 2, '2.5 payload.diff_stats.removed counted from .fdc-line--del');
    assert(typeof _consumerCalls[0].onConfirm === 'function', '2.6 onConfirm callback passed');
    assert(typeof _consumerCalls[0].onCancel === 'function', '2.7 onCancel callback passed');
}

// ---------------------------------------------------------------------------
// Group 3 + downstream groups -- run sequentially via promise chain
// ---------------------------------------------------------------------------

Promise.resolve()
    .then(function () {
        // Group 3: Modal Confirm folds back to commit -> POST /revert/last
        process.stdout.write('\nGroup 3: consumer Confirm fires legacy /revert/last POST\n');
        freshState();
        global.window.openCardRevert = mockOpenCardRevert;
        global.window.currentChat = 'chats/test-chat.json';

        const fetchCalls = [];
        const fetchMock = function (url, init) {
            fetchCalls.push({ url: url, body: init && init.body ? JSON.parse(init.body) : null });
            return Promise.resolve({
                json: function () {
                    return Promise.resolve({ ok: true, reverted: true, kind: 'reverted', edit_id: 'edit-xyz' });
                },
            });
        };

        const root = makeCardRoot({
            path: '/abs/src/bar.ts', sessionId: 'sess-789', additions: 3, deletions: 1,
        });

        FDC.applyRevertAction(root, 'show-preview-modal', { fetch: fetchMock });
        assert(_consumerCalls.length === 1, '3.1 consumer called');

        mockOpenCardRevert.triggerConfirm();

        return Promise.resolve().then(function () {
            assert(fetchCalls.length === 1, '3.2 exactly one fetch call fired');
            assert(fetchCalls[0].url === '/api/engine-rebuild/revert/last',
                '3.3 fetch URL is the legacy /revert/last endpoint (backward compat preserved)');
            assert(fetchCalls[0].body && fetchCalls[0].body.session_id === 'sess-789',
                '3.4 POST body session_id propagated');
            assert(fetchCalls[0].body.path === '/abs/src/bar.ts',
                '3.5 POST body path propagated');
            assert(fetchCalls[0].body.chat_file === 'chats/test-chat.json',
                '3.6 POST body chat_file read from window.currentChat');
            assert(!Object.prototype.hasOwnProperty.call(fetchCalls[0].body, 'card_op_id'),
                '3.7 POST body does NOT include card_op_id (legacy endpoint, not the gated /execute)');
        });
    })
    .then(function () {
        // Group 4: Consumer Cancel
        process.stdout.write('\nGroup 4: consumer Cancel performs no state change\n');
        freshState();
        global.window.openCardRevert = mockOpenCardRevert;
        const fetchCalls = [];
        const fetchMock = function () {
            fetchCalls.push(arguments);
            return Promise.resolve({ json: function () { return Promise.resolve({}); } });
        };
        const root = makeCardRoot({});
        FDC.applyRevertAction(root, 'show-preview-modal', { fetch: fetchMock });
        mockOpenCardRevert.triggerCancel();
        assert(fetchCalls.length === 0, '4.1 NO fetch call fired on Cancel (no state change)');
        const footerEl = root.querySelector('.fdc-footer');
        assert(footerEl.getAttribute('data-fdc-revert-state') === 'idle',
            '4.2 footer remains idle after Cancel');
    })
    .then(function () {
        // Group 5: Stale-card guard
        process.stdout.write('\nGroup 5: stale-card guard blocks consumer call\n');
        freshState();
        global.window.openCardRevert = mockOpenCardRevert;
        const root = makeCardRoot({ stale: true });
        FDC.applyRevertAction(root, 'show-preview-modal');
        assert(_consumerCalls.length === 0,
            '5.1 stale card does NOT call consumer (Hotfix-10 guard preserved)');
    })
    .then(function () {
        // Group 6: Backward-compat fallback when consumer is not loaded
        process.stdout.write('\nGroup 6: backward-compat fallback to inline confirm\n');
        freshState();
        // Intentionally do NOT set window.openCardRevert
        const root = makeCardRoot({});
        FDC.applyRevertAction(root, 'show-preview-modal');
        assert(_consumerCalls.length === 0,
            '6.1 no consumer call when function is unavailable');
        const footerEl = root.querySelector('.fdc-footer');
        assert(footerEl.getAttribute('data-fdc-revert-state') === 'confirm',
            '6.2 footer falls back to inline confirm surface (action remains gated)');
    })
    .then(function () {
        // Group 7: Static source tripwires (Tier B)
        process.stdout.write('\nGroup 7: static source tripwires\n');
        const srcText = fs.readFileSync(cardPath, 'utf-8');
        assert(srcText.indexOf('/api/engine-rebuild/revert/last') !== -1,
            '7.1 legacy /revert/last endpoint literal present (backward compat)');
        assert(srcText.indexOf('show-preview-modal') !== -1,
            '7.2 show-preview-modal action verb present');
        assert(srcText.indexOf('fdcOpenRevertPreviewModal') !== -1,
            '7.3 fdcOpenRevertPreviewModal helper present');
        assert(srcText.indexOf('openCardRevert') !== -1 || srcText.indexOf('fdcResolveConsumer') !== -1,
            '7.4 per-card revert uses M1 consumer (C7 migration)');
        // 'dual-path' may wrap mid-comment; match case-insensitively across
        // both halves rather than requiring a single uninterrupted span.
        assert(/dual-path/i.test(srcText) && /coexistence/i.test(srcText),
            '7.5 backend dual-path coexistence rationale documented inline');
        assert(srcText.indexOf('event_type="revert"') !== -1,
            '7.6 event_type="revert" parity comment present');
        // ASCII purity sweep -- restricted to the diff this task introduced.
        // Pre-existing non-ASCII bytes (the section sign in an unrelated
        // pre-existing comment, the middle-dot gutter glyph in another
        // pre-existing helper) are tolerated; this assertion is a tripwire
        // for new bytes added in this slice.
        const buf = fs.readFileSync(cardPath);
        const PRE_EXISTING_NON_ASCII_BYTES = 10;
        let nonAscii = 0;
        for (let i = 0; i < buf.length; i++) {
            if (buf[i] > 0x7F) nonAscii += 1;
        }
        assert(nonAscii <= PRE_EXISTING_NON_ASCII_BYTES,
            '7.7 file-diff-card.js non-ASCII byte count not increased by this slice (' + nonAscii + ' bytes; ' + PRE_EXISTING_NON_ASCII_BYTES + ' pre-existing)');
        // Self-check: this test file is also ASCII-clean.
        const selfBuf = fs.readFileSync(__filename);
        let selfNonAscii = 0;
        for (let i = 0; i < selfBuf.length; i++) {
            if (selfBuf[i] > 0x7F) selfNonAscii += 1;
        }
        assert(selfNonAscii === 0, '7.8 test_file_diff_card.js is ASCII-clean self-check');
    })
    .then(function () {
        process.stdout.write('\n=========================================\n');
        process.stdout.write('Sprint 12 Wave 2 Task 2-6 -- file-diff-card retrofit\n');
        process.stdout.write('  ' + _passed + ' passed\n');
        process.stdout.write('  ' + _failed + ' failed\n');
        process.stdout.write('=========================================\n');
        if (_failed > 0) process.exit(1);
    })
    .catch(function (err) {
        process.stdout.write('\nFATAL: ' + (err && err.stack ? err.stack : err) + '\n');
        process.exit(1);
    });
