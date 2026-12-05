// tests/test_file_diff_card_path_chips.js
//
// Sprint 12 Wave 3 Task 3-1 -- Unit tests for the path-chips sibling
// extracted from file-diff-card.js.
//
// Coverage (6 groups, 28 assertions):
//   1. Module surface -- all 5 exports available on window.FileDiffCardPathChips
//   2. fdcFindChipFromTarget -- walk-up to data-fdc-path-chip, miss, null guard
//   3. fdcOpenPathInEditor -- delegates to ToolResultCardRenderer, window.openFileInEditor, warn
//   4. handleFdcPathChipActivation -- click fires open, keydown Enter/Space fire, other keys skip
//   5. fdcInstallPathChipDelegation -- idempotent; sets __fdcPathChipDelegationInstalled guard
//   6. fdcInstallClickDelegation -- idempotent; sets __fdcRevertDelegationInstalled guard
//
// Run: node tests/test_file_diff_card_path_chips.js

'use strict';

var fs   = require('fs');
var path = require('path');

// ============================================================================
// Minimal DOM + window shim
// ============================================================================

function makeMockEl(tag, attrs) {
    var el = {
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
        addEventListener: function () {},
        removeEventListener: function () {},
    };
    return el;
}

var _docListeners = {};
var mockDocument = {
    createElement: function (tag) { return makeMockEl(tag); },
    getElementById: function () { return null; },
    head: makeMockEl('HEAD'),
    body: makeMockEl('BODY'),
    querySelectorAll: function () { return []; },
    addEventListener: function (type, fn) {
        if (!_docListeners[type]) _docListeners[type] = [];
        _docListeners[type].push(fn);
    },
};

global.document = mockDocument;
global.window = {
    matchMedia: function (_q) {
        return { matches: false, addEventListener: function () {}, removeEventListener: function () {} };
    },
    // __fdcPathChipDelegationInstalled and __fdcRevertDelegationInstalled
    // are set by the module; we start without them.
};

global.requestAnimationFrame = function (fn) { return setTimeout(fn, 0); };
global.setTimeout = setTimeout;

// ============================================================================
// Load module under test
// ============================================================================

var filePath = path.join(__dirname, '..', 'js', 'components', 'file-diff-card-path-chips.js');
var src = fs.readFileSync(filePath, 'utf-8');
// Strip named-export block.
src = src.replace(/export\s*\{[\s\S]*?\};?/g, '');
eval(src);

var PC = global.window.FileDiffCardPathChips || {};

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
// Tests
// ============================================================================

Promise.resolve()

.then(function () {
    // --- Group 1: Module surface ---
    process.stdout.write('\nGroup 1: Module surface\n');
    assert(typeof PC === 'object' && PC !== null,
        '1.1 window.FileDiffCardPathChips is an object');
    var expected = [
        'fdcFindChipFromTarget', 'fdcOpenPathInEditor', 'handleFdcPathChipActivation',
        'fdcInstallPathChipDelegation', 'fdcInstallClickDelegation',
    ];
    assert(expected.every(function (k) { return typeof PC[k] === 'function'; }),
        '1.2 all 5 exports are functions');
})

.then(function () {
    // --- Group 2: fdcFindChipFromTarget ---
    process.stdout.write('\nGroup 2: fdcFindChipFromTarget\n');
    var fn = PC.fdcFindChipFromTarget;
    var MARKER = 'data-fdc-path-chip';

    // Direct hit: target is the chip itself.
    var chip = makeMockEl('SPAN');
    chip._attrs[MARKER] = '';
    assert(fn(chip, MARKER) === chip,
        '2.1 returns the target element when it carries the marker attribute');

    // Walk-up: target is a child of the chip.
    var outer = makeMockEl('DIV');
    outer._attrs[MARKER] = '';
    var inner = makeMockEl('SPAN');
    inner.parentNode = outer;
    assert(fn(inner, MARKER) === outer,
        '2.2 walks up to ancestor carrying the marker attribute');

    // Miss: no ancestor with marker.
    var plain = makeMockEl('DIV');
    assert(fn(plain, MARKER) === null,
        '2.3 returns null when no ancestor carries the marker');

    // Null guard.
    assert(fn(null, MARKER) === null,
        '2.4 returns null for null target');
})

.then(function () {
    // --- Group 3: fdcOpenPathInEditor ---
    process.stdout.write('\nGroup 3: fdcOpenPathInEditor\n');
    var fn = PC.fdcOpenPathInEditor;

    // Path A: delegates to window.ToolResultCardRenderer.openPathInEditor.
    var openedViaRenderer = null;
    global.window.ToolResultCardRenderer = {
        openPathInEditor: function (p) { openedViaRenderer = p; },
    };
    fn('src/main.js');
    assert(openedViaRenderer === 'src/main.js',
        '3.1 delegates to window.ToolResultCardRenderer.openPathInEditor when available');

    // Path B: falls back to window.openFileInEditor when TRC absent.
    delete global.window.ToolResultCardRenderer;
    var openedViaGlobal = null;
    global.window.openFileInEditor = function (p) { openedViaGlobal = p; };
    fn('js/app.js');
    assert(openedViaGlobal === 'js/app.js',
        '3.2 falls back to window.openFileInEditor when ToolResultCardRenderer absent');

    // Path C: no-op + console.warn when neither is available.
    delete global.window.openFileInEditor;
    var warned = false;
    var origWarn = console.warn;
    console.warn = function () { warned = true; };
    fn('some/path.ts');
    console.warn = origWarn;
    assert(warned,
        '3.3 emits console.warn when no open-path helper is available');

    // Guard: empty path is a no-op (no warn for blank).
    var warnedOnEmpty = false;
    console.warn = function () { warnedOnEmpty = true; };
    fn('');
    console.warn = origWarn;
    assert(!warnedOnEmpty,
        '3.4 empty path is silently ignored (no warn)');
})

.then(function () {
    // --- Group 4: handleFdcPathChipActivation ---
    process.stdout.write('\nGroup 4: handleFdcPathChipActivation\n');
    var fn = PC.handleFdcPathChipActivation;

    // Restore a known open-path helper so we can track calls.
    var openedPaths = [];
    global.window.openFileInEditor = function (p) { openedPaths.push(p); };

    // Build a chip element.
    var chip = makeMockEl('SPAN', {
        'data-fdc-path-chip': '',
        'data-fdc-path': '/workspace/notes.txt',
    });

    // click event fires the path opener.
    fn({ type: 'click', target: chip });
    assert(openedPaths.length === 1 && openedPaths[0] === '/workspace/notes.txt',
        '4.1 click event fires fdcOpenPathInEditor with the chip path');

    // keydown Enter fires the opener.
    openedPaths = [];
    var prevDefault = false;
    fn({ type: 'keydown', key: 'Enter', target: chip, preventDefault: function () { prevDefault = true; } });
    assert(openedPaths.length === 1,
        '4.2 keydown Enter fires fdcOpenPathInEditor');
    assert(prevDefault,
        '4.3 Enter keydown calls preventDefault');

    // keydown Space fires the opener.
    openedPaths = [];
    fn({ type: 'keydown', key: ' ', target: chip, preventDefault: function () {} });
    assert(openedPaths.length === 1,
        '4.4 keydown Space fires fdcOpenPathInEditor');

    // keydown other key is a no-op.
    openedPaths = [];
    fn({ type: 'keydown', key: 'Tab', target: chip, preventDefault: function () {} });
    assert(openedPaths.length === 0,
        '4.5 keydown Tab is a no-op (non-activation key)');

    // Non-chip target is a no-op.
    openedPaths = [];
    var nonChip = makeMockEl('DIV'); // no data-fdc-path-chip attribute
    fn({ type: 'click', target: nonChip });
    assert(openedPaths.length === 0,
        '4.6 click on non-chip target is a no-op');

    // Null evt guard.
    var threw = false;
    try { fn(null); } catch (_) { threw = true; }
    assert(!threw, '4.7 null evt does not throw');

    // Clean up.
    delete global.window.openFileInEditor;
})

.then(function () {
    // --- Group 5: fdcInstallPathChipDelegation ---
    process.stdout.write('\nGroup 5: fdcInstallPathChipDelegation\n');

    // Reset the guard so we can test installation.
    delete global.window.__fdcPathChipDelegationInstalled;
    _docListeners = {};

    PC.fdcInstallPathChipDelegation();
    assert(global.window.__fdcPathChipDelegationInstalled === true,
        '5.1 sets __fdcPathChipDelegationInstalled = true after first call');
    var clickCount1 = (_docListeners['click'] || []).length;
    var keydownCount1 = (_docListeners['keydown'] || []).length;
    assert(clickCount1 >= 1, '5.2 registers a document click listener');
    assert(keydownCount1 >= 1, '5.3 registers a document keydown listener');

    // Second call must be idempotent (guard prevents double-binding).
    PC.fdcInstallPathChipDelegation();
    var clickCount2 = (_docListeners['click'] || []).length;
    var keydownCount2 = (_docListeners['keydown'] || []).length;
    assert(clickCount2 === clickCount1 && keydownCount2 === keydownCount1,
        '5.4 second call does not add duplicate listeners (idempotency guard)');
})

.then(function () {
    // --- Group 6: fdcInstallClickDelegation ---
    process.stdout.write('\nGroup 6: fdcInstallClickDelegation\n');

    delete global.window.__fdcRevertDelegationInstalled;
    // Track click listener count before install.
    var beforeCount = (_docListeners['click'] || []).length;

    PC.fdcInstallClickDelegation();
    assert(global.window.__fdcRevertDelegationInstalled === true,
        '6.1 sets __fdcRevertDelegationInstalled = true after first call');
    var afterCount = (_docListeners['click'] || []).length;
    assert(afterCount > beforeCount,
        '6.2 registers a document click listener for revert delegation');

    // Second call is idempotent.
    PC.fdcInstallClickDelegation();
    var afterCount2 = (_docListeners['click'] || []).length;
    assert(afterCount2 === afterCount,
        '6.3 second call does not add duplicate click listener (idempotency guard)');
})

.then(function () {
    process.stdout.write('\n=========================================\n');
    process.stdout.write('file-diff-card-path-chips.js -- Unit Tests\n');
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
