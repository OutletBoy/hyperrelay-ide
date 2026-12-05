// tests/test_file_diff_card_revert_state.js
//
// Sprint 12 Wave 3 Task 3-1 -- Unit tests for the revert-state sibling
// extracted from file-diff-card.js.
//
// Coverage (18 groups, 47 assertions):
//   1. Module surface -- all 21 exports available on window.FileDiffCardRevertState
//   2. fdcBasename -- POSIX + Windows paths, empty, null
//   3. fdcReducedMotion* -- no-op when matchMedia.matches is false
//   4. fdcRenderRevertButton -- class tokens, data-fdc-action, aria-label
//   5. fdcRenderRevertSlot -- outer footer container + idle state
//   6. fdcRenderConfirmSurface -- opLabel, filename, XSS guard, write operation
//   7. fdcRenderLoadingSurface -- aria-busy, copy
//   8. fdcRenderNoHistorySurface -- role=status, copy
//   9. fdcRenderBlockSurface -- role=alert, basename, dismiss action, XSS
//  10. fdcRenderFileMissingSurface -- heading, dismiss action
//  11. fdcRenderGenericErrorSurface -- custom errText, fallback copy, retry, XSS
//  12. fdcGetFooterEl -- hit, miss, null guard
//  13. fdcGetSessionId -- options > attribute > empty
//  14. fdcSetFooterHtml -- innerHTML + attribute mutation, null guard
//  15. fdcDispatchResponse -- kind routing (reverted, no_history, hash_mismatch, file_missing, error)
//  16. fdcCountAdditionsFromDom -- counts DOM lines, null guard
//  17. fdcBuildCardPreviewPayload -- payload shape, null guard
//  18. fdcResolveModalConstructor -- options > window > null
//
// Run: node tests/test_file_diff_card_revert_state.js

'use strict';

const fs   = require('fs');
const path = require('path');

// ============================================================================
// Minimal DOM shim
// ============================================================================

function makeMockEl(tag, attrs) {
    const el = {
        tagName: (tag || 'DIV').toUpperCase(),
        className: '',
        innerHTML: '',
        _attrs: Object.assign({}, attrs || {}),
        _children: [],
        parentNode: null,
        setAttribute: function (k, v) { this._attrs[k] = v; },
        getAttribute: function (k) {
            return this._attrs[k] != null ? this._attrs[k] : null;
        },
        hasAttribute: function (k) {
            return Object.prototype.hasOwnProperty.call(this._attrs, k);
        },
        appendChild: function (child) {
            child.parentNode = this;
            this._children.push(child);
            return child;
        },
        querySelector: function (sel) {
            var cls = sel.startsWith('.') ? sel.slice(1) : null;
            if (!cls) return null;
            for (var i = 0; i < this._children.length; i++) {
                var c = this._children[i];
                if (c.className && c.className.indexOf(cls) !== -1) return c;
            }
            return null;
        },
        querySelectorAll: function (sel) {
            var cls = sel.startsWith('.') ? sel.slice(1) : null;
            if (!cls) return [];
            var results = [];
            function walk(node) {
                (node._children || []).forEach(function (c) {
                    if (c.className && c.className.indexOf(cls) !== -1) results.push(c);
                    walk(c);
                });
            }
            walk(this);
            return results;
        },
        addEventListener: function () {},
        removeEventListener: function () {},
    };
    return el;
}

global.document = {
    createElement: function (tag) { return makeMockEl(tag); },
    getElementById: function () { return null; },
    head:  makeMockEl('HEAD'),
    body:  makeMockEl('BODY'),
    querySelectorAll: function () { return []; },
};

global.window = {
    matchMedia: function (_q) {
        return { matches: false, addEventListener: function () {}, removeEventListener: function () {} };
    },
};

global.requestAnimationFrame = function (fn) { return setTimeout(fn, 0); };
global.setTimeout = setTimeout;

// ============================================================================
// Load module under test
// ============================================================================

var filePath = path.join(__dirname, '..', 'js', 'components', 'file-diff-card-revert-state.js');
var src = fs.readFileSync(filePath, 'utf-8');
// Strip the named-export block so the eval doesn't trip on 'export {'.
src = src.replace(/export\s*\{[\s\S]*?\};?/g, '');
eval(src);

var RS = global.window.FileDiffCardRevertState || {};

// ============================================================================
// Test runner
// ============================================================================

var _passed = 0;
var _failed = 0;
var _failures = [];

function assert(condition, label) {
    if (condition) {
        _passed += 1;
        process.stdout.write('  PASS  ' + label + '\n');
    } else {
        _failed += 1;
        _failures.push(label);
        process.stdout.write('  FAIL  ' + label + '\n');
    }
}

// ============================================================================
// Tests -- sequential promise chain (CJS pattern; no top-level await)
// ============================================================================

Promise.resolve()

.then(function () {
    // --- Group 1: Module surface ---
    process.stdout.write('\nGroup 1: Module surface\n');
    assert(typeof RS === 'object' && RS !== null,
        '1.1 window.FileDiffCardRevertState is an object');
    var expected = [
        'fdcReducedMotionActive', 'fdcReducedMotionAttr', 'fdcReducedMotionClass',
        'fdcBasename', 'fdcRenderRevertSlot', 'fdcRenderRevertButton',
        'fdcRenderConfirmSurface', 'fdcRenderLoadingSurface', 'fdcRenderNoHistorySurface',
        'fdcRenderBlockSurface', 'fdcRenderFileMissingSurface', 'fdcRenderGenericErrorSurface',
        'fdcGetFooterEl', 'fdcGetSessionId', 'fdcSetFooterHtml',
        'fdcRenderRevertButtonHtml', 'fdcRenderConfirmHtml', 'fdcDispatchResponse',
        'fdcCountAdditionsFromDom', 'fdcBuildCardPreviewPayload', 'fdcResolveModalConstructor',
    ];
    assert(expected.every(function (k) { return typeof RS[k] === 'function'; }),
        '1.2 all 21 exports are functions');
})

.then(function () {
    // --- Group 2: fdcBasename ---
    process.stdout.write('\nGroup 2: fdcBasename\n');
    var fn = RS.fdcBasename;
    assert(fn('workspace/notes/file.txt') === 'file.txt',
        '2.1 forward-slash path returns basename');
    assert(fn('C:\\Users\\dev\\code.js') === 'code.js',
        '2.2 backslash path returns basename');
    assert(fn('file.txt') === 'file.txt',
        '2.3 no-separator path returns input unchanged');
    assert(fn('') === '',
        '2.4 empty string returns empty string');
    assert(fn(null) === '',
        '2.5 null input returns empty string');
    assert(fn('/leading/slash/file.py') === 'file.py',
        '2.6 leading-slash path returns basename');
})

.then(function () {
    // --- Group 3: fdcReducedMotion* ---
    process.stdout.write('\nGroup 3: fdcReducedMotion* helpers\n');
    assert(RS.fdcReducedMotionActive() === false,
        '3.1 fdcReducedMotionActive returns false when matchMedia.matches is false');
    assert(RS.fdcReducedMotionAttr() === '',
        '3.2 fdcReducedMotionAttr returns empty string when not active');
    assert(RS.fdcReducedMotionClass() === '',
        '3.3 fdcReducedMotionClass returns empty string when not active');
})

.then(function () {
    // --- Group 4: fdcRenderRevertButton ---
    process.stdout.write('\nGroup 4: fdcRenderRevertButton\n');
    var html = RS.fdcRenderRevertButton();
    assert(typeof html === 'string', '4.1 returns a string');
    assert(html.indexOf('fdc-revert-btn') !== -1,
        '4.2 carries the fdc-revert-btn class token');
    assert(html.indexOf('data-fdc-action="revert-init"') !== -1,
        '4.3 carries data-fdc-action=revert-init');
    assert(html.indexOf('aria-label="Revert this edit"') !== -1,
        '4.4 carries aria-label for accessibility');
    assert(html.indexOf('&#x21BA;') !== -1 || html.indexOf('↺') !== -1,
        '4.5 includes the revert glyph entity');
    assert(html.indexOf('fdc-revert-btn__label') !== -1 && html.indexOf('Revert') !== -1,
        '4.6 label span contains Revert text');
})

.then(function () {
    // --- Group 5: fdcRenderRevertSlot ---
    process.stdout.write('\nGroup 5: fdcRenderRevertSlot\n');
    var html = RS.fdcRenderRevertSlot({ path: 'demo.txt', operation: 'edit' });
    assert(html.indexOf('fdc-footer') !== -1,
        '5.1 outer element has fdc-footer class');
    assert(html.indexOf('data-fdc-slot="revert"') !== -1,
        '5.2 carries data-fdc-slot=revert');
    assert(html.indexOf('data-fdc-revert-state="idle"') !== -1,
        '5.3 initial revert state is idle');
    assert(html.indexOf('data-fdc-action="revert-init"') !== -1,
        '5.4 contains the revert-init button');
})

.then(function () {
    // --- Group 6: fdcRenderConfirmSurface ---
    process.stdout.write('\nGroup 6: fdcRenderConfirmSurface\n');
    var html = RS.fdcRenderConfirmSurface({ path: 'notes.txt', operation: 'edit' });
    assert(html.indexOf('fdc-revert-confirm') !== -1,
        '6.1 carries fdc-revert-confirm class');
    assert(html.indexOf('role="group"') !== -1,
        '6.2 ARIA role=group for confirm region');
    assert(html.indexOf('notes.txt') !== -1,
        '6.3 basename appears in confirm copy');
    assert(html.indexOf('data-fdc-action="revert-commit"') !== -1,
        '6.4 Yes-revert button has revert-commit action');
    assert(html.indexOf('data-fdc-action="revert-cancel"') !== -1,
        '6.5 Cancel button has revert-cancel action');
    // XSS guard.
    var xss = RS.fdcRenderConfirmSurface({ path: '<script>x</script>', operation: 'edit' });
    assert(xss.indexOf('<script>') === -1,
        '6.6 script tag in path is escaped');
    // operation=write.
    var writeHtml = RS.fdcRenderConfirmSurface({ path: 'file.txt', operation: 'write' });
    assert(writeHtml.indexOf('write') !== -1,
        '6.7 operation=write surfaces "write" label');
})

.then(function () {
    // --- Group 7: fdcRenderLoadingSurface ---
    process.stdout.write('\nGroup 7: fdcRenderLoadingSurface\n');
    var html = RS.fdcRenderLoadingSurface();
    assert(html.indexOf('fdc-revert-loading') !== -1,
        '7.1 carries fdc-revert-loading class');
    assert(html.indexOf('aria-busy="true"') !== -1,
        '7.2 aria-busy=true for loading state');
    assert(html.indexOf('Reverting...') !== -1,
        '7.3 shows Reverting... copy');
})

.then(function () {
    // --- Group 8: fdcRenderNoHistorySurface ---
    process.stdout.write('\nGroup 8: fdcRenderNoHistorySurface\n');
    var html = RS.fdcRenderNoHistorySurface();
    assert(html.indexOf('fdc-revert-no-history') !== -1,
        '8.1 carries fdc-revert-no-history class');
    assert(html.indexOf('role="status"') !== -1,
        '8.2 role=status for assistive tech');
    assert(html.indexOf('Already reverted') !== -1,
        '8.3 surfaces already-reverted copy');
})

.then(function () {
    // --- Group 9: fdcRenderBlockSurface ---
    process.stdout.write('\nGroup 9: fdcRenderBlockSurface\n');
    var html = RS.fdcRenderBlockSurface('report.txt');
    assert(html.indexOf('fdc-revert-block') !== -1,
        '9.1 carries fdc-revert-block class');
    assert(html.indexOf('role="alert"') !== -1,
        '9.2 role=alert for out-of-band block');
    assert(html.indexOf('report.txt') !== -1,
        '9.3 basename shown in block copy');
    assert(html.indexOf('data-fdc-action="revert-dismiss-block"') !== -1,
        '9.4 dismiss button has revert-dismiss-block action');
    assert(html.indexOf('Revert blocked') !== -1,
        '9.5 heading reads "Revert blocked"');
    var xss = RS.fdcRenderBlockSurface('<img src=x onerror=alert(1)>');
    assert(xss.indexOf('<img ') === -1,
        '9.6 HTML in basename is escaped');
})

.then(function () {
    // --- Group 10: fdcRenderFileMissingSurface ---
    process.stdout.write('\nGroup 10: fdcRenderFileMissingSurface\n');
    var html = RS.fdcRenderFileMissingSurface();
    assert(html.indexOf('fdc-revert-error--missing') !== -1,
        '10.1 carries error--missing variant class');
    assert(html.indexOf('File no longer exists') !== -1,
        '10.2 heading copy is correct');
    assert(html.indexOf('data-fdc-action="revert-dismiss-block"') !== -1,
        '10.3 dismiss button has revert-dismiss-block action');
})

.then(function () {
    // --- Group 11: fdcRenderGenericErrorSurface ---
    process.stdout.write('\nGroup 11: fdcRenderGenericErrorSurface\n');
    var htmlWithErr = RS.fdcRenderGenericErrorSurface('Server returned 500');
    assert(htmlWithErr.indexOf('Server returned 500') !== -1,
        '11.1 custom error text is surfaced');
    assert(htmlWithErr.indexOf('data-fdc-action="revert-retry"') !== -1,
        '11.2 retry button has revert-retry action');
    assert(htmlWithErr.indexOf('Revert failed') !== -1,
        '11.3 heading reads "Revert failed"');
    var htmlEmpty = RS.fdcRenderGenericErrorSurface('');
    assert(htmlEmpty.indexOf('Revert failed. Please try again.') !== -1,
        '11.4 empty errText falls back to default copy');
    var xss = RS.fdcRenderGenericErrorSurface('<script>bad()</script>');
    assert(xss.indexOf('<script>') === -1,
        '11.5 script tag in errText is escaped');
})

.then(function () {
    // --- Group 12: fdcGetFooterEl ---
    process.stdout.write('\nGroup 12: fdcGetFooterEl\n');
    var fn = RS.fdcGetFooterEl;

    var footer = makeMockEl('DIV'); footer.className = 'fdc-footer';
    var root1 = makeMockEl('DIV');
    root1.appendChild(footer);
    assert(fn(root1) === footer,
        '12.1 returns .fdc-footer child when present');

    var root2 = makeMockEl('DIV');
    assert(fn(root2) === null,
        '12.2 returns null when no footer child');

    assert(fn(null) === null,
        '12.3 returns null for null rootEl');

    assert(fn('string') === null,
        '12.4 returns null for non-object input');
})

.then(function () {
    // --- Group 13: fdcGetSessionId ---
    process.stdout.write('\nGroup 13: fdcGetSessionId\n');
    var fn = RS.fdcGetSessionId;

    var root = makeMockEl('DIV', { 'data-fdc-session-id': 'attr-val' });
    assert(fn({ sessionId: 'opts-val' }, root) === 'opts-val',
        '13.1 options.sessionId wins over attribute');
    assert(fn({}, root) === 'attr-val',
        '13.2 attribute used when options.sessionId absent');

    var rootNoAttr = makeMockEl('DIV');
    assert(fn({}, rootNoAttr) === '',
        '13.3 returns empty string when no session source available');
    assert(fn(null, root) === 'attr-val',
        '13.4 null options falls through to attribute');
})

.then(function () {
    // --- Group 14: fdcSetFooterHtml ---
    process.stdout.write('\nGroup 14: fdcSetFooterHtml\n');
    var fn = RS.fdcSetFooterHtml;

    var el = makeMockEl('DIV');
    fn(el, '<span>test</span>', 'confirm');
    assert(el.innerHTML === '<span>test</span>',
        '14.1 innerHTML is updated to provided html');
    assert(el.getAttribute('data-fdc-revert-state') === 'confirm',
        '14.2 data-fdc-revert-state attribute is set');

    var threw = false;
    try { fn(null, 'html', 'state'); } catch (_) { threw = true; }
    assert(!threw, '14.3 does not throw when footerEl is null');
})

.then(function () {
    // --- Group 15: fdcDispatchResponse ---
    process.stdout.write('\nGroup 15: fdcDispatchResponse -- kind routing\n');
    var fn = RS.fdcDispatchResponse;

    function makeCard(pathAttr) {
        var root = makeMockEl('DIV', { 'data-fdc-path': pathAttr || '' });
        var footer = makeMockEl('DIV'); footer.className = 'fdc-footer';
        root.appendChild(footer);
        return { root: root, footer: footer };
    }

    var c1 = makeCard('a.txt');
    fn(c1.root, c1.footer, { kind: 'reverted' });
    assert(c1.root.getAttribute('data-fdc-state') === 'reverted',
        '15.1 reverted: root gets data-fdc-state=reverted');
    assert(c1.footer.innerHTML === '',
        '15.2 reverted: footer innerHTML is cleared');
    assert(c1.footer.getAttribute('data-fdc-revert-state') === 'reverted',
        '15.3 reverted: footer revert-state is "reverted"');

    var c2 = makeCard('b.txt');
    fn(c2.root, c2.footer, { kind: 'no_history' });
    assert(c2.footer.innerHTML.indexOf('Already reverted') !== -1,
        '15.4 no_history: footer shows already-reverted copy');

    var c3 = makeCard('c.txt');
    fn(c3.root, c3.footer, { kind: 'hash_mismatch' });
    assert(c3.footer.innerHTML.indexOf('Revert blocked') !== -1,
        '15.5 hash_mismatch: footer shows block surface');

    var c4 = makeCard('d.txt');
    fn(c4.root, c4.footer, { kind: 'file_missing' });
    assert(c4.footer.innerHTML.indexOf('File no longer exists') !== -1,
        '15.6 file_missing: footer shows file-missing surface');

    var c5 = makeCard('e.txt');
    fn(c5.root, c5.footer, { kind: 'internal', error: 'Something went wrong' });
    assert(c5.footer.innerHTML.indexOf('Revert failed') !== -1,
        '15.7 internal error: footer shows generic error surface');
    assert(c5.footer.innerHTML.indexOf('Something went wrong') !== -1,
        '15.8 internal error: custom error text is surfaced');
})

.then(function () {
    // --- Group 16: fdcCountAdditionsFromDom ---
    process.stdout.write('\nGroup 16: fdcCountAdditionsFromDom\n');
    var fn = RS.fdcCountAdditionsFromDom;

    var root = makeMockEl('DIV');
    var a1 = makeMockEl('DIV'); a1.className = 'fdc-line fdc-line--add';
    var a2 = makeMockEl('DIV'); a2.className = 'fdc-line fdc-line--add';
    var d1 = makeMockEl('DIV'); d1.className = 'fdc-line fdc-line--del';
    root.appendChild(a1); root.appendChild(a2); root.appendChild(d1);

    var result = fn(root);
    assert(result.added === 2, '16.1 counts 2 addition lines');
    assert(result.removed === 1, '16.2 counts 1 deletion line');

    var r2 = fn(null);
    assert(r2.added === 0 && r2.removed === 0,
        '16.3 returns {added:0, removed:0} for null input');
})

.then(function () {
    // --- Group 17: fdcBuildCardPreviewPayload ---
    process.stdout.write('\nGroup 17: fdcBuildCardPreviewPayload\n');
    var fn = RS.fdcBuildCardPreviewPayload;

    var root = makeMockEl('DIV', { 'data-fdc-path': 'src/main.js' });
    var addLine = makeMockEl('DIV'); addLine.className = 'fdc-line fdc-line--add';
    root.appendChild(addLine);

    var p = fn(root);
    assert(p.path === 'src/main.js',
        '17.1 path matches data-fdc-path attribute');
    assert(p.action === 'edit',
        '17.2 action is always "edit"');
    assert(typeof p.diff_stats === 'object',
        '17.3 diff_stats is an object');
    assert(p.diff_stats.added === 1,
        '17.4 diff_stats.added matches DOM count');

    var p2 = fn(null);
    assert(p2.path === '' && p2.action === 'edit',
        '17.5 null rootEl returns path="" action="edit"');
})

.then(function () {
    // --- Group 18: fdcResolveModalConstructor ---
    process.stdout.write('\nGroup 18: fdcResolveModalConstructor\n');
    var fn = RS.fdcResolveModalConstructor;

    function FakeModal() {}

    assert(fn({ RevertPreviewModal: FakeModal }) === FakeModal,
        '18.1 options.RevertPreviewModal wins');

    global.window.RevertPreviewModal = FakeModal;
    assert(fn({}) === FakeModal,
        '18.2 window.RevertPreviewModal used when options do not inject');

    delete global.window.RevertPreviewModal;
    assert(fn({}) === null,
        '18.3 returns null when constructor unavailable on both paths');

    delete global.window.RevertPreviewModal;
})

.then(function () {
    process.stdout.write('\n=========================================\n');
    process.stdout.write('file-diff-card-revert-state.js -- Unit Tests\n');
    process.stdout.write('  ' + _passed + ' passed\n');
    process.stdout.write('  ' + _failed + ' failed\n');
    process.stdout.write('=========================================\n');
    if (_failed > 0) {
        _failures.forEach(function (f) { process.stdout.write('  FAIL: ' + f + '\n'); });
        process.exit(1);
    }
})

.catch(function (err) {
    process.stdout.write('\nFATAL: ' + (err && err.stack ? err.stack : String(err)) + '\n');
    process.exit(1);
});
