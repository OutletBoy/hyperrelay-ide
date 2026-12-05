// tests/test_revert_at_mention_rehydration.js
//
// LA-reported 2026-07-21: reverting to a user message that contains a
// dropdown-picked @file mention auto-fills the composer with the ORIGINAL
// text, but the @-mention landed as inert plain text instead of the same
// atomic .at-mention chip the autocomplete dropdown produces. On resend the
// server still resolved the plain "@file" text via its own regex scan (this
// was verified live and is NOT broken), but the DOM representation silently
// diverged from what a manually-typed/picked mention produces -- and the
// revert flow's OWN cursor-placement call (`input.setSelectionRange`, a
// method that does not exist on the contenteditable #prompt-input div) threw
// on every revert with an @-mention or otherwise, surfacing a spurious
// "Revert failed" toast even though the revert itself succeeded.
//
// Fix under test:
//   - js/components/composer-input.js: new exported setComposerTextWithAtMentions(text),
//     reusing the SAME _segmentAtMentions tokenizer _pasteWithAtMentions already
//     uses, so a revert-restored string reproduces the exact chip structure a
//     dropdown pick produces.
//   - js/features/time-travel/revert-to-message.js: calls
//     window.setComposerTextWithAtMentions(draftText) instead of raw
//     `input.value = draftText`, and guards the cursor-placement call so it no
//     longer crashes on a contenteditable div.
//
// CORRECTION (same day, LA live-tested and caught it): the fix above targets
// window.revertToMessage() / revert-to-message.js, which is NOT the function
// the live "REVERT CHAT AND FILES" kebab-menu item calls. kebab-menu.js's
// og_revert action calls window.revertService.previewRewind() instead
// (js/services/revert_service.js) -- previewRewind()'s post-success success
// handler calls a closure-local _populatePromptInput(anchorText) that had the
// SAME `input.value = safeText` bug, independently. revert-to-message.js's
// revertToMessage() is only reachable via the legacy `onclick="window.
// revertToMessage(...)"` HTML attribute path / direct programmatic calls --
// NOT the current kebab-menu UI. Both seams are now fixed; Group 8 below
// covers the ACTUAL production seam (revert_service.js) with a static wiring
// tripwire, live-verified against the real kebab-menu click-through flow.
//
// Mutation this test kills: reverting revert-to-message.js's autofill block
// back to plain `input.value = draftText` (Group 2 fails -- no chip produced);
// reverting the setSelectionRange guard (Group 3 static tripwire fails);
// reverting revert_service.js's _populatePromptInput back to plain
// `input.value = safeText` (Group 8 fails).
//
// Tier B (static wiring) + a jsdom-free behavioral proof of the tokenizer
// round-trip, matching the sibling test_composer_at_mention_paste.js pattern.
//
// Run: node tests/test_revert_at_mention_rehydration.js

'use strict';

const fs = require('fs');
const path = require('path');

let _passed = 0;
let _failed = 0;
function assert(condition, label) {
    if (condition) { _passed += 1; console.log(`  PASS  ${label}`); }
    else { _failed += 1; console.log(`  FAIL  ${label}`); }
}

// ---- minimal DOM shim (only what setComposerTextWithAtMentions touches) ----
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
function makeComposerEl() {
    return {
        innerHTML: '',
        childNodes: [],
        appendChild(n) { this.childNodes.push(n); return n; },
    };
}

function installDom() {
    global.document = {
        createElement: (t) => makeEl(t),
        createTextNode: (d) => textNode(d),
    };
    global.window = { projectFiles: [] };
}

// ---- eval-strip load of the REAL composer-input.js ----
const PROJECT_ROOT = path.join(__dirname, '..');
const composerSrcPath = path.join(PROJECT_ROOT, 'js', 'components', 'composer-input.js');
const composerSrc = fs.readFileSync(composerSrcPath, 'utf-8');
const revertSrcPath = path.join(PROJECT_ROOT, 'js', 'features', 'time-travel', 'revert-to-message.js');
const revertSrc = fs.readFileSync(revertSrcPath, 'utf-8');
const revertServiceSrcPath = path.join(PROJECT_ROOT, 'js', 'services', 'revert_service.js');
const revertServiceSrc = fs.readFileSync(revertServiceSrcPath, 'utf-8');

global.Node = { TEXT_NODE: 3 };
installDom();

let cjs = composerSrc;
cjs = cjs.replace(/^export\s+(async\s+)?(function|const|let|var|class)\s+/gm, '$1$2 ');
cjs = cjs.replace(/^export\s*\{[\s\S]*?\}\s*;?\s*$/gm, '');
cjs = cjs.replace(/^['"]use strict['"];?\s*$/m, '');
cjs += '\nglobal.__setComposerTextWithAtMentions = (typeof setComposerTextWithAtMentions === "function") ? setComposerTextWithAtMentions : null;';
cjs += '\nglobal.__setEl = function (v) { try { _el = v; } catch (e) {} };';
eval(cjs);

const setComposerTextWithAtMentions = global.__setComposerTextWithAtMentions;

function chipsOf(nodes) { return nodes.filter((n) => n.nodeType === 1 && n.className === 'at-mention'); }
function textOf(nodes) { return nodes.filter((n) => n.nodeType === 3).map((n) => n.data); }

function run() {
    console.log('Group 0: internals reachable');
    assert(typeof setComposerTextWithAtMentions === 'function',
        '0.1 setComposerTextWithAtMentions exported from composer-input.js');

    console.log('Group 1: static wiring tripwires (composer-input.js)');
    assert(/window\.setComposerTextWithAtMentions\s*=\s*setComposerTextWithAtMentions/.test(composerSrc),
        '1.1 setComposerTextWithAtMentions published on window');
    assert(/_segmentAtMentions\(text, new Set\(window\.projectFiles\)\)/.test(composerSrc),
        '1.2 reuses the SAME tokenizer _pasteWithAtMentions uses (no forked logic)');

    console.log('Group 2: static wiring tripwires (revert-to-message.js)');
    assert(/window\.setComposerTextWithAtMentions\s*\(\s*draftText\s*\)/.test(revertSrc),
        '2.1 revert autofill calls window.setComposerTextWithAtMentions(draftText)');
    // The plain `input.value = draftText` assignment legitimately survives as the
    // else-branch fallback for a legacy non-composer #user-input target; the fix
    // is that it is no longer the UNCONDITIONAL first thing the autofill does.
    assert(/setComposerTextWithAtMentions\(draftText\);\s*\n\s*\}\s*else\s*\{\s*\n\s*input\.value = draftText;/.test(revertSrc),
        '2.2 plain-text assignment demoted to the else branch (chip rehydration tried first)');

    console.log('Group 3: static wiring tripwire -- setSelectionRange crash guard');
    assert(/typeof input\.setSelectionRange === 'function'/.test(revertSrc),
        '3.1 setSelectionRange is feature-detected before use (contenteditable divs lack it)');
    assert(/window\.setComposerCursorOffset/.test(revertSrc),
        '3.2 falls back to the composer\'s own cursor API on a contenteditable input');

    if (typeof setComposerTextWithAtMentions !== 'function') {
        assert(false, '4-6 UNTESTABLE -- rehydration not wired (pre-fix RED)');
        console.log(`\n${_passed} passed, ${_failed} failed`);
        process.exit(1);
    }

    console.log('Group 4: revert-restored text with a real @file produces the SAME chip a pick does');
    global.window.projectFiles = ['a.txt', 'notes.md'];
    let el = makeComposerEl();
    global.__setEl(el);
    setComposerTextWithAtMentions('Please read @a.txt');
    const chips4 = chipsOf(el.childNodes);
    assert(chips4.length === 1, `4.1 exactly one .at-mention chip produced (got ${chips4.length})`);
    assert(chips4[0] && chips4[0].getAttribute('data-file') === 'a.txt',
        '4.2 chip data-file matches the workspace file');
    assert(chips4[0] && chips4[0].getAttribute('contenteditable') === 'false',
        '4.3 chip is atomic (contenteditable=false), matching the dropdown-picker chip');
    assert(chips4[0] && chips4[0].textContent === '@a.txt', '4.4 chip renders @filename');
    assert(textOf(el.childNodes)[0] === 'Please read ',
        `4.5 leading text preserved (got: ${JSON.stringify(textOf(el.childNodes))})`);
    // A trailing chip gets a caret landing spot after it (atomic chips are not
    // editable) -- mirrors the autocomplete/paste insertion flows exactly.
    assert(textOf(el.childNodes)[1] === ' ',
        '4.6 trailing caret-landing space added after a chip at the end (matches dropdown-pick behavior)');

    console.log('Group 5: multiple @-mentions in one reverted message all rehydrate');
    el = makeComposerEl();
    global.__setEl(el);
    setComposerTextWithAtMentions('compare @a.txt to @notes.md please');
    const chips5 = chipsOf(el.childNodes);
    assert(chips5.length === 2, `5.1 both mentions become chips (got ${chips5.length})`);
    assert(chips5.map((c) => c.getAttribute('data-file')).join(',') === 'a.txt,notes.md',
        '5.2 chip order + targets match the source text');

    console.log('Group 6: no-regression -- text with no matching @file stays plain (matches setComposerText)');
    el = makeComposerEl();
    global.__setEl(el);
    setComposerTextWithAtMentions('just a normal message');
    assert(chipsOf(el.childNodes).length === 0, '6.1 no chip fabricated when there is no @ at all');
    assert(el.childNodes.length === 1 && el.childNodes[0].nodeType === 3 && el.childNodes[0].data === 'just a normal message',
        '6.2 falls back to a single plain text node, same shape as setComposerText');

    console.log('Group 7: no-regression -- empty file registry never fabricates a chip');
    global.window.projectFiles = [];
    el = makeComposerEl();
    global.__setEl(el);
    setComposerTextWithAtMentions('Please read @a.txt');
    assert(chipsOf(el.childNodes).length === 0,
        '7.1 registry not loaded yet -> plain-text fallback, never a broken chip');
    assert(el.childNodes.length === 1 && el.childNodes[0].data === 'Please read @a.txt',
        '7.2 raw text preserved verbatim on fallback');

    console.log('Group 8: static wiring tripwires (revert_service.js -- the REAL production seam)');
    assert(/window\.setComposerTextWithAtMentions\s*\(\s*safeText\s*\)/.test(revertServiceSrc),
        '8.1 _populatePromptInput calls window.setComposerTextWithAtMentions(safeText)');
    assert(/setComposerTextWithAtMentions\(safeText\);\s*\n\s*\}\s*else\s*\{\s*\n\s*input\.value = safeText;/.test(revertServiceSrc),
        '8.2 plain-text assignment demoted to the else branch (chip rehydration tried first)');
    assert(/window\.setComposerCursorOffset\(window\.getComposerText\(\)\.length\)/.test(revertServiceSrc),
        '8.3 falls back to the composer cursor API when setSelectionRange is unavailable');
    assert(/_populatePromptInput\(anchorText\)/.test(revertServiceSrc),
        '8.4 previewRewind\'s post-success handler still calls _populatePromptInput(anchorText) (seam not orphaned)');

    console.log(`\n${_passed} passed, ${_failed} failed`);
    if (_failed > 0) process.exit(1);
}

run();
