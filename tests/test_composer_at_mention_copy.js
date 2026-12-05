// tests/test_composer_at_mention_copy.js
//
// LA-reported 2026-07-05 (Helper-verified at source): in the COMPOSER input
// field, an @-selected file becomes an atomic chip. A native mouse select +
// Ctrl+C (or right-click Copy) DROPS the chip's '@filename' from the clipboard.
//
// Root cause (verified):
//   - js/components/composer.css:202  ->  .at-mention { user-select: none; }
//     (atomic-chip UX). The browser's NATIVE selection copy honors
//     user-select:none, so the chip's '@filename' text is excluded.
//   - js/components/composer-input.js had a paste handler but NO copy/cut
//     handler, so native copy fell through to the (chip-dropping) default.
//
// Fix under test: composer-input.js now installs copy/cut handlers on
// #prompt-input. When the selection contains an .at-mention chip they
// serialize it via the module's own _extractText (the SAME walk
// getComposerText uses to build the SENT message), so a copied @-mention
// matches what would be sent. Plain-text/image-only selections are left to
// the browser untouched -- no ordinary-copy regression.
//
// This proves the OVERRIDE's serialization + the handler wiring (chip-gate,
// setData, preventDefault, cut-deletion) with a DOM shim. The one thing a
// headless script CANNOT prove is that native copy drops the chip WITHOUT the
// handler -- that is a rendered-layout (user-select) property with no meaning
// outside a real browser; it is covered by the manual recipe in the commit
// body. jsdom is not a project dependency (matches the sibling copy tests).
//
// Run: node tests/test_composer_at_mention_copy.js

'use strict';

const fs = require('fs');
const path = require('path');

let _passed = 0;
let _failed = 0;
function assert(condition, label) {
    if (condition) { _passed += 1; console.log(`  PASS  ${label}`); }
    else { _failed += 1; console.log(`  FAIL  ${label}`); }
}

// ----------------------------------------------------------------------
// Minimal DOM shim -- REAL recursive .textContent (like a browser), plus the
// node shapes _extractText inspects: text nodes, BR, DIV/P, SPAN.at-mention.
// ----------------------------------------------------------------------

function textNode(data) {
    return { nodeType: 3, nodeName: '#text', data, get textContent() { return this.data; }, childNodes: [] };
}
function brNode() {
    return { nodeType: 1, nodeName: 'BR', childNodes: [], get textContent() { return ''; },
             classList: { contains: () => false } };
}
function elNode(tag, cls) {
    const set = new Set(cls ? String(cls).split(/\s+/).filter(Boolean) : []);
    const attrs = {};
    return {
        nodeType: 1,
        nodeName: String(tag).toUpperCase(),
        childNodes: [],
        classList: { contains: (x) => set.has(x), add: (x) => set.add(x) },
        setAttribute(k, v) { attrs[k] = String(v); },
        getAttribute(k) { return Object.prototype.hasOwnProperty.call(attrs, k) ? attrs[k] : null; },
        append(...kids) { kids.forEach((k) => this.childNodes.push(k)); return this; },
        get textContent() {
            let out = '';
            for (const c of this.childNodes) out += (c.textContent || '');
            return out;
        },
    };
}
function chip(filename) {
    // Mirrors at-autocomplete.js:166-170 -- <span class="at-mention"
    // data-file="filename" contenteditable="false">@filename</span>.
    const span = elNode('span', 'at-mention');
    span.setAttribute('data-file', filename);
    span.setAttribute('contenteditable', 'false');
    span.append(textNode('@' + filename));
    return span;
}

// A DocumentFragment-like: childNodes + querySelector(.class) descendant scan.
function fragment(children) {
    const nodes = children.slice();
    return {
        nodeType: 11,
        nodeName: '#document-fragment',
        childNodes: nodes,
        querySelector(sel) {
            if (typeof sel !== 'string' || !sel.startsWith('.')) return null;
            const cls = sel.slice(1);
            const dfs = (list) => {
                for (const c of list) {
                    if (c.classList && c.classList.contains && c.classList.contains(cls)) return c;
                    const hit = c.childNodes && c.childNodes.length ? dfs(c.childNodes) : null;
                    if (hit) return hit;
                }
                return null;
            };
            return dfs(nodes);
        },
    };
}

// ----------------------------------------------------------------------
// Load the REAL composer-input.js via the eval-strip pattern (matches
// tests/test_message_copy_clipboard_reference_fidelity.js).
// ----------------------------------------------------------------------

const PROJECT_ROOT = path.join(__dirname, '..');
const srcPath = path.join(PROJECT_ROOT, 'js', 'components', 'composer-input.js');
const src = fs.readFileSync(srcPath, 'utf-8');

global.Node = { TEXT_NODE: 3 };

let cjs = src;
cjs = cjs.replace(/^export\s+(async\s+)?(function|const|let|var|class)\s+/gm, '$1$2 ');
cjs = cjs.replace(/^export\s*\{[\s\S]*?\}\s*;?\s*$/gm, '');
cjs = cjs.replace(/^['"]use strict['"];?\s*$/m, '');
// Expose the module-scoped internals + a setter for the module's _el. Guarded
// with typeof so that on PRE-FIX source (where _handleComposerClipboard does
// not exist) the eval does not throw -- the tests then fail as clean
// assertions (a proper RED), not a stack trace.
cjs += '\nglobal.__extractText = (typeof _extractText === "function") ? _extractText : null;';
cjs += '\nglobal.__handleComposerClipboard = (typeof _handleComposerClipboard === "function") ? _handleComposerClipboard : null;';
cjs += '\nglobal.__setEl = function (v) { try { _el = v; } catch (e) {} };';
eval(cjs);

// Named to NOT collide with the eval'd source symbols (_extractText,
// _handleComposerClipboard) -- a same-scope const of the same name puts the
// eval's reference in the temporal dead zone.
const extractText = global.__extractText;
const handleClip = global.__handleComposerClipboard;

function run() {
    console.log('Group 0: source loaded + internals reachable');
    assert(typeof extractText === 'function', '0.1 _extractText reachable after eval-strip');
    assert(typeof handleClip === 'function', '0.2 _handleComposerClipboard reachable');

    console.log('Group 1: static wiring tripwires (the fix is installed)');
    assert(/addEventListener\(\s*'copy'/.test(src), "1.1 a 'copy' listener is registered on the composer");
    assert(/addEventListener\(\s*'cut'/.test(src), "1.2 a 'cut' listener is registered on the composer");
    assert(/clipboardData\.setData\(\s*'text\/plain'/.test(src), '1.3 handler writes text/plain to the clipboard');
    assert(/querySelector\(\s*'\.at-mention'\s*\)/.test(src), '1.4 handler gates on an .at-mention chip being present');

    console.log('Group 2: _extractText serializes chips to @filename (the override core)');
    // Selection: "hey " + @alpha.txt + " and " + @beta.txt
    const frag2 = fragment([
        textNode('hey '), chip('alpha.txt'), textNode(' and '), chip('beta.txt'),
    ]);
    const out2 = extractText(frag2);
    assert(out2 === 'hey @alpha.txt and @beta.txt',
        `2.1 chips serialize inline in position (got: ${JSON.stringify(out2)})`);
    assert(out2.includes('@alpha.txt') && out2.includes('@beta.txt'),
        '2.2 BOTH @-references present (the reported drop is fixed)');

    console.log('Group 3: multi-line + chip selection keeps newline + mention');
    const frag3 = fragment([textNode('line1'), brNode(), chip('gamma.txt')]);
    const out3 = extractText(frag3);
    assert(out3 === 'line1\n@gamma.txt', `3.1 BR -> newline, chip preserved (got: ${JSON.stringify(out3)})`);

    if (typeof handleClip !== 'function') {
        // PRE-FIX guard: the handler does not exist yet -> the wiring is absent.
        // Fail the remaining behavioral groups as clean assertions (RED) instead
        // of crashing on a null call.
        assert(false, '4-7 handler behavior UNTESTABLE -- _handleComposerClipboard is not wired (pre-fix RED)');
        console.log(`\n${_passed} passed, ${_failed} failed`);
        process.exit(1);
    }

    console.log('Group 4: handler end-to-end -- chip selection overrides native copy');
    const writes = [];
    let prevented = false;
    const el = {
        contains: () => true,
        dispatchEvent: () => {},
    };
    _setEnv(el, fragment([textNode('x '), chip('alpha.txt')]));
    const e4 = {
        clipboardData: { setData: (type, data) => writes.push([type, data]) },
        preventDefault: () => { prevented = true; },
    };
    handleClip(e4, false);
    assert(writes.length === 1 && writes[0][0] === 'text/plain',
        '4.1 handler wrote exactly one text/plain payload');
    assert(writes[0][1] === 'x @alpha.txt',
        `4.2 payload carries the chip inline (got: ${JSON.stringify(writes[0] && writes[0][1])})`);
    assert(prevented === true, '4.3 handler preventDefault()ed the native (chip-dropping) copy');

    console.log('Group 5: no-regression -- plain-text selection is left to the browser');
    const writes5 = [];
    let prevented5 = false;
    _setEnv({ contains: () => true, dispatchEvent: () => {} }, fragment([textNode('just plain words')]));
    const e5 = {
        clipboardData: { setData: (type, data) => writes5.push([type, data]) },
        preventDefault: () => { prevented5 = true; },
    };
    handleClip(e5, false);
    assert(writes5.length === 0 && prevented5 === false,
        '5.1 no chip in selection -> handler does NOT touch the clipboard or preventDefault (native copy stands)');

    console.log('Group 6: collapsed selection (nothing selected) is a no-op');
    const writes6 = [];
    _setEnvCollapsed();
    const e6 = { clipboardData: { setData: (t, d) => writes6.push([t, d]) }, preventDefault: () => {} };
    handleClip(e6, false);
    assert(writes6.length === 0, '6.1 collapsed selection writes nothing');

    console.log('Group 7: cut deletes the selection after copying');
    const writes7 = [];
    let deleted = false;
    global.document = { execCommand: (cmd) => { if (cmd === 'delete') deleted = true; return true; } };
    global.Event = function (t) { this.type = t; };
    _setEnv({ contains: () => true, dispatchEvent: () => {} }, fragment([chip('alpha.txt')]));
    const e7 = { clipboardData: { setData: (t, d) => writes7.push([t, d]) }, preventDefault: () => {} };
    handleClip(e7, true);
    assert(writes7.length === 1 && writes7[0][1] === '@alpha.txt', '7.1 cut wrote the chip payload');
    assert(deleted === true, '7.2 cut removed the selection via execCommand(delete) (undo-compatible)');

    console.log(`\n${_passed} passed, ${_failed} failed`);
    if (_failed > 0) process.exit(1);
}

// --- selection-environment helpers (stub window.getSelection + _el) ---
function _setEnv(el, frag) {
    global.__setEl(el);
    global.window = {
        getSelection: () => ({
            rangeCount: 1,
            isCollapsed: false,
            getRangeAt: () => ({ commonAncestorContainer: {}, cloneContents: () => frag }),
        }),
    };
}
function _setEnvCollapsed() {
    global.window = {
        getSelection: () => ({ rangeCount: 0, isCollapsed: true, getRangeAt: () => ({}) }),
    };
}

run();
