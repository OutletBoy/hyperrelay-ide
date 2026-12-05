// tests/test_composer_at_mention_paste.js
//
// LA-requested 2026-07-05: pasting text that contains '@filename' into the
// composer should re-hydrate each @-mention into the SAME atomic chip the
// autocomplete dropdown creates (so a copied @-mention round-trips), instead
// of landing as inert plain text.
//
// Fix under test (js/components/composer-input.js):
//   - _segmentAtMentions(text, fileSet): pure tokenizer. Splits pasted text
//     into ordered text/chip segments. '@' starts a chip ONLY at a word
//     boundary AND only when the maximal non-whitespace run after it is
//     EXACTLY a member of fileSet (the real workspace files, window.projectFiles
//     -- the same set the dropdown offers). Non-files, emails, and
//     trailing-punctuation tokens stay text -> never a broken chip.
//   - _pasteWithAtMentions(text): builds a fragment of text nodes + .at-mention
//     chips and inserts it at the caret; returns false (caller falls back to
//     the undo-compatible plain-text insert) when nothing matched, so ordinary
//     paste is unchanged.
//
// This proves the tokenizer contract + the chip construction. jsdom is not a
// project dependency; a DOM shim is used (matches the sibling copy tests).
//
// Run: node tests/test_composer_at_mention_paste.js

'use strict';

const fs = require('fs');
const path = require('path');

let _passed = 0;
let _failed = 0;
function assert(condition, label) {
    if (condition) { _passed += 1; console.log(`  PASS  ${label}`); }
    else { _failed += 1; console.log(`  FAIL  ${label}`); }
}

// ---- minimal DOM shim (only what _pasteWithAtMentions touches) ----
function makeFragment() {
    return {
        nodeType: 11,
        childNodes: [],
        appendChild(n) { this.childNodes.push(n); return n; },
        get lastChild() { return this.childNodes[this.childNodes.length - 1] || null; },
    };
}
function makeEl(tag) {
    const attrs = {};
    return {
        nodeType: 1, nodeName: String(tag).toUpperCase(),
        className: '', textContent: '', childNodes: [],
        setAttribute(k, v) { attrs[k] = String(v); },
        getAttribute(k) { return Object.prototype.hasOwnProperty.call(attrs, k) ? attrs[k] : null; },
        appendChild(n) { this.childNodes.push(n); return n; },
    };
}
function textNode(data) { return { nodeType: 3, nodeName: '#text', data, textContent: data }; }

let _inserted = null;   // captures the fragment handed to range.insertNode
function installDom() {
    global.document = {
        createDocumentFragment: () => makeFragment(),
        createElement: (t) => makeEl(t),
        createTextNode: (d) => textNode(d),
        createRange: () => ({ setStartAfter() {}, collapse() {} }),
    };
    global.Event = function (t) { this.type = t; };
    global.window = {
        projectFiles: [],
        getSelection: () => ({
            rangeCount: 1,
            getRangeAt: () => ({ deleteContents() {}, insertNode(f) { _inserted = f; } }),
            removeAllRanges() {}, addRange() {},
        }),
    };
}

// ---- eval-strip load of the REAL composer-input.js ----
const PROJECT_ROOT = path.join(__dirname, '..');
const srcPath = path.join(PROJECT_ROOT, 'js', 'components', 'composer-input.js');
const src = fs.readFileSync(srcPath, 'utf-8');

global.Node = { TEXT_NODE: 3 };
installDom();

let cjs = src;
cjs = cjs.replace(/^export\s+(async\s+)?(function|const|let|var|class)\s+/gm, '$1$2 ');
cjs = cjs.replace(/^export\s*\{[\s\S]*?\}\s*;?\s*$/gm, '');
cjs = cjs.replace(/^['"]use strict['"];?\s*$/m, '');
cjs += '\nglobal.__segmentAtMentions = (typeof _segmentAtMentions === "function") ? _segmentAtMentions : null;';
cjs += '\nglobal.__pasteWithAtMentions = (typeof _pasteWithAtMentions === "function") ? _pasteWithAtMentions : null;';
cjs += '\nglobal.__setEl = function (v) { try { _el = v; } catch (e) {} };';
eval(cjs);

// Distinct names -> do not shadow the eval'd source symbols (TDZ trap).
const segmentFn = global.__segmentAtMentions;
const pasteFn = global.__pasteWithAtMentions;

function chipsOf(segs) { return segs.filter((s) => s.type === 'chip').map((s) => s.value); }
function textOf(segs) { return segs.filter((s) => s.type === 'text').map((s) => s.value); }

function run() {
    console.log('Group 0: internals reachable');
    assert(typeof segmentFn === 'function', '0.1 _segmentAtMentions reachable');
    assert(typeof pasteFn === 'function', '0.2 _pasteWithAtMentions reachable');

    console.log('Group 1: static wiring tripwires (paste rehydration installed)');
    assert(/_pasteWithAtMentions\(\s*text\s*\)/.test(src), '1.1 paste handler calls _pasteWithAtMentions(text)');
    assert(/insertTextAtCursor\(text\)/.test(src), '1.2 plain-text fallback (insertTextAtCursor) preserved');
    assert(/window\.projectFiles/.test(src), '1.3 matches against the real workspace file registry');

    if (typeof segmentFn !== 'function' || typeof pasteFn !== 'function') {
        assert(false, '2-7 UNTESTABLE -- rehydration not wired (pre-fix RED)');
        console.log(`\n${_passed} passed, ${_failed} failed`);
        process.exit(1);
    }

    const files = new Set(['alpha.txt', 'beta.txt', 'src/foo.js']);

    console.log('Group 2: round-trip -- @files become chips, in position');
    const s2 = segmentFn('hey @alpha.txt and @beta.txt', files);
    assert(JSON.stringify(chipsOf(s2)) === JSON.stringify(['alpha.txt', 'beta.txt']),
        `2.1 both @files -> chips (got: ${JSON.stringify(chipsOf(s2))})`);
    assert(textOf(s2).join('|') === 'hey | and ',
        `2.2 surrounding text preserved in order (got: ${JSON.stringify(textOf(s2))})`);

    console.log('Group 3: a nested-path @file with a slash is chipped');
    const s3 = segmentFn('see @src/foo.js now', files);
    assert(JSON.stringify(chipsOf(s3)) === JSON.stringify(['src/foo.js']), '3.1 @src/foo.js -> chip');

    console.log('Group 4: non-file @tokens stay TEXT (never a broken chip)');
    const s4 = segmentFn('@notafile is plain', files);
    assert(chipsOf(s4).length === 0 && textOf(s4).join('') === '@notafile is plain',
        '4.1 @notafile (not in registry) stays plain text');

    console.log('Group 5: an email is NOT chipped (@ not at a word boundary)');
    const s5 = segmentFn('mail me at a@beta.txt please', files);
    // 'a@beta.txt' -- the @ is preceded by 'a', not whitespace -> not a boundary.
    assert(chipsOf(s5).length === 0, '5.1 a@beta.txt is not treated as a mention');

    console.log('Group 6: trailing punctuation keeps the token as text (v1 boundary)');
    const s6 = segmentFn('grab @alpha.txt, thanks', files);
    // 'alpha.txt,' (with comma) is not an exact registry member -> text.
    assert(chipsOf(s6).length === 0, '6.1 @alpha.txt, (trailing comma) stays text');

    console.log('Group 7: plain text with no @ is a single text segment');
    const s7 = segmentFn('just some words', files);
    assert(s7.length === 1 && s7[0].type === 'text', '7.1 no @ -> one text segment');

    console.log('Group 8: _pasteWithAtMentions end-to-end');
    global.window.projectFiles = ['alpha.txt', 'beta.txt'];
    global.__setEl({ appendChild() {}, dispatchEvent() {} });
    _inserted = null;
    const handled = pasteFn('x @alpha.txt y');
    assert(handled === true, '8.1 returns true when a chip is created');
    assert(_inserted && Array.isArray(_inserted.childNodes), '8.2 a fragment was inserted at the caret');
    const chipEl = _inserted.childNodes.find((n) => n.nodeType === 1 && n.className === 'at-mention');
    assert(!!chipEl, '8.3 fragment contains an .at-mention chip element');
    assert(chipEl && chipEl.getAttribute('data-file') === 'alpha.txt',
        '8.4 chip data-file is the workspace file');
    assert(chipEl && chipEl.textContent === '@alpha.txt', '8.5 chip renders @filename');

    console.log('Group 9: no-regression -- no matching @file -> caller falls back');
    _inserted = null;
    global.window.projectFiles = ['alpha.txt'];
    const notHandled = pasteFn('just plain words with no mention');
    assert(notHandled === false && _inserted === null,
        '9.1 plain paste returns false (caller does the undo-compatible text insert)');

    console.log('Group 10: empty file registry -> no rehydration');
    global.window.projectFiles = [];
    assert(pasteFn('@alpha.txt') === false, '10.1 no registry loaded -> falls back, never a chip');

    console.log(`\n${_passed} passed, ${_failed} failed`);
    if (_failed > 0) process.exit(1);
}

run();
