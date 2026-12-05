// tests/test_turn_revert_scope.js
//
// 2026-07-26 -- THE GHOST-SELECTOR REGRESSION GUARD.
//
// Bug under guard (LA-hit, live): the kebab menu's "Revert this change" item was
// gated on `turn.querySelector('.action-card')` (kebab-menu.js:51) and NOTHING in
// the shipping tree ever renders class `action-card` -- it exists only in the
// non-shipping redesign mockup under `Pinpals UI REDISGN IDEAS/`. The item was
// therefore unreachable on every turn since C4a landed (2026-05-20). Two more
// consumers carried the same ghost (hover-tray.js:194 classification key,
// hover-tray.js:387 mutation-observer rebuild trigger), and the delete branch's
// own hasWork check (kebab-menu.js:240) used the REAL card classes but
// OVER-BROADLY -- `.trc-card` matches a read-only file_read card, so deleting a
// turn that only READ files claimed "This response contains file edits."
//
// Fix under test: one shared predicate module, js/components/turn-revert-scope.js,
// consumed by all four sites.
//
// THE STRUCTURAL PROPERTY THIS FILE EXISTS TO HOLD (Group 2):
//   the predicate's selector is checked against markup produced by the REAL
//   renderers (FileDiffCardRenderer.renderHtml nested inside
//   ToolResultCardRenderer.renderToolResultCardHtml), NOT against a hand-built
//   div carrying the class. A hand-built-fixture test would have passed against
//   the ghost selector for the last two months; this one fails the moment the
//   predicate names a class no renderer emits.
//
// Mutation proofs this file kills:
//   (a) predicate reverted to '.action-card'      -> Group 2 fails
//   (c) predicate widened to read-only trc cards  -> Group 3 fails
//
// Harness: node + eval-strip of the real modules (the established pattern from
// tests/test_tool_result_card.js). No jsdom in this repo; the renderers are
// pure string builders, so their output is asserted directly.
//
// Run: node tests/test_turn_revert_scope.js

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
// Minimal DOM shim -- element tree + class/attribute selector support.
//
// Used ONLY by the state-logic groups (4-5), which test reverted/stale
// filtering. The structural guard (Group 2) never touches it: it asserts
// against real renderer OUTPUT STRINGS.
// ---------------------------------------------------------------------------

function makeEl(tag, className, attrs) {
    const el = {
        nodeType: 1,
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
            return {
                contains(x) { return String(own.className).split(/\s+/).indexOf(x) !== -1; },
            };
        },
        querySelector(sel) { return _all(this, sel)[0] || null; },
        querySelectorAll(sel) { return _all(this, sel); },
    };
    return el;
}

// Supports the comma-separated `.class` and `.class[attr]` forms the predicate
// module uses. Deliberately narrow -- a wider fake selector engine would be a
// second implementation to keep honest.
function _matches(node, part) {
    const m = /^\.([A-Za-z0-9_-]+)(?:\[([A-Za-z0-9_-]+)\])?$/.exec(part.trim());
    if (!m) throw new Error('test shim: unsupported selector part ' + JSON.stringify(part));
    const cls = m[1];
    const attr = m[2];
    if (String(node.className).split(/\s+/).indexOf(cls) === -1) return false;
    if (attr && !node.hasAttribute(attr)) return false;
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
global.requestAnimationFrame = (fn) => setTimeout(fn, 0);

// ---------------------------------------------------------------------------
// Load the REAL renderers (eval-strip; mirrors tests/test_tool_result_card.js)
// ---------------------------------------------------------------------------

function stripExports(src) {
    return src
        .replace(/^export\s+(async\s+)?(function|const|let|var|class)\s+/gm, '$1$2 ')
        .replace(/^export\s*\{[\s\S]*?\}\s*;?\s*$/gm, '');
}

function loadRealRenderers() {
    // file-diff-card-revert-state.js
    let rsSrc = stripExports(fs.readFileSync(J('js', 'components', 'file-diff-card-revert-state.js'), 'utf-8'));
    eval(rsSrc);
    const _rs = global.window.FileDiffCardRevertState || {};
    Object.keys(_rs).forEach(function (k) { global[k] = _rs[k]; });

    // file-diff-card-path-chips.js
    let pcSrc = stripExports(fs.readFileSync(J('js', 'components', 'file-diff-card-path-chips.js'), 'utf-8'));
    eval(pcSrc);
    const _pc = global.window.FileDiffCardPathChips || {};
    Object.keys(_pc).forEach(function (k) { global[k] = _pc[k]; });

    // file-diff-card.js (import blocks resolved from the sibling evals above)
    let fdcSrc = fs.readFileSync(J('js', 'components', 'file-diff-card.js'), 'utf-8');
    fdcSrc = fdcSrc.replace(
        /import\s*\{[\s\S]*?\}\s*from\s*['"]\.\/file-diff-card-revert-state\.js['"];?/,
        '// (resolved from sibling eval)');
    fdcSrc = fdcSrc.replace(
        /import\s*\{[\s\S]*?\}\s*from\s*['"]\.\/file-diff-card-path-chips\.js['"];?/,
        '// (resolved from sibling eval)');
    eval(stripExports(fdcSrc));

    // tool-result-card.js
    eval(stripExports(fs.readFileSync(J('js', 'components', 'tool-result-card.js'), 'utf-8')));
}

loadRealRenderers();

// The predicate module under test -- a classic IIFE script (same load class as
// its two classic-script consumers, kebab-menu.js and hover-tray.js), so it
// evals verbatim with no export stripping.
const SCOPE_SRC_PATH = J('js', 'components', 'turn-revert-scope.js');
const SCOPE_SRC = fs.existsSync(SCOPE_SRC_PATH) ? fs.readFileSync(SCOPE_SRC_PATH, 'utf-8') : '';
if (SCOPE_SRC) eval(SCOPE_SRC);
const TRS = global.window.TurnRevertScope;

const KEBAB_SRC = fs.readFileSync(J('js', 'components', 'kebab-menu.js'), 'utf-8');
const TRAY_SRC = fs.readFileSync(J('js', 'components', 'hover-tray.js'), 'utf-8');
const REG_SRC = fs.readFileSync(J('js', 'components', 'message-actions-registry.js'), 'utf-8');
const TRC_SRC = fs.readFileSync(J('js', 'components', 'tool-result-card.js'), 'utf-8');

// ---------------------------------------------------------------------------
// Real-renderer fixtures
// ---------------------------------------------------------------------------

// A real file_edit envelope, shaped exactly as server/engine_rebuild/tools/
// file_edit.py::_wrap_envelope emits it.
const REAL_EDIT_ENVELOPE = JSON.stringify({
    summary: "applied edit to 'notes.md'",
    diff: {
        path: 'notes.md',
        operation: 'edit',
        lines: [
            { kind: 'context', old_lineno: 1, new_lineno: 1, text: 'alpha' },
            { kind: 'add', old_lineno: null, new_lineno: 2, text: 'beta' },
        ],
        old_line_count: 1,
        new_line_count: 2,
        is_create: false,
    },
    session_id: 'sess-real-1',
});

function renderRealWriteTurnHtml() {
    return global.window.ToolResultCardRenderer.renderToolResultCardHtml({
        toolUseId: 'tu-write-1',
        toolName: 'file_edit',
        toolInput: { path: 'notes.md' },
        content: REAL_EDIT_ENVELOPE,
        isError: false,
        state: 'complete',
    });
}

function renderRealReadTurnHtml() {
    return global.window.ToolResultCardRenderer.renderToolResultCardHtml({
        toolUseId: 'tu-read-1',
        toolName: 'file_read',
        toolInput: { path: 'notes.md' },
        content: 'alpha\nbeta\n',
        isError: false,
        state: 'complete',
    });
}

// Every `.class` token named by a selector string.
function classTokensOf(selector) {
    return (String(selector).match(/\.[A-Za-z0-9_-]+/g) || []).map((t) => t.slice(1));
}

// ---------------------------------------------------------------------------

function run() {
    process.stdout.write('Group 1: module surface\n');
    assert(!!TRS, '1.1 js/components/turn-revert-scope.js exists and publishes window.TurnRevertScope');
    if (!TRS) {
        process.stdout.write(`\n${_passed} passed, ${_failed} failed  (module absent -- expected RED)\n`);
        process.exit(1);
    }
    assert(typeof TRS.REVERTABLE_CARD_SELECTOR === 'string' && TRS.REVERTABLE_CARD_SELECTOR.length > 0,
        '1.2 REVERTABLE_CARD_SELECTOR exported as a string');
    assert(typeof TRS.MUTATION_CARD_SELECTOR === 'string' && TRS.MUTATION_CARD_SELECTOR.length > 0,
        '1.3 MUTATION_CARD_SELECTOR exported as a string');
    ['isWriteEffectTool', 'mayMutateTool', 'revertableCardsIn', 'turnHasRevertableWork',
        'turnMutationTier', 'isMutationCardNode'].forEach(function (fn) {
        assert(typeof TRS[fn] === 'function', `1.4 ${fn}() exported`);
    });

    process.stdout.write('\nGroup 2: STRUCTURAL GUARD -- predicate selector vs the REAL renderers\n');
    const writeHtml = renderRealWriteTurnHtml();
    assert(writeHtml.indexOf('fdc-root') !== -1,
        '2.0 precondition: the real trc renderer DID delegate to the real file-diff-card renderer');
    const revertableTokens = classTokensOf(TRS.REVERTABLE_CARD_SELECTOR);
    assert(revertableTokens.length > 0, '2.1 REVERTABLE_CARD_SELECTOR names at least one class');
    revertableTokens.forEach(function (cls) {
        assert(writeHtml.indexOf('"' + cls + ' ') !== -1
            || writeHtml.indexOf(' ' + cls + ' ') !== -1
            || writeHtml.indexOf(' ' + cls + '"') !== -1
            || writeHtml.indexOf('"' + cls + '"') !== -1,
            `2.2 class '${cls}' is EMITTED by the real renderer chain (ghost-selector guard)`);
    });
    const mutationTokens = classTokensOf(TRS.MUTATION_CARD_SELECTOR);
    mutationTokens.forEach(function (cls) {
        const inWrite = writeHtml.indexOf(cls) !== -1;
        const inRead = renderRealReadTurnHtml().indexOf(cls) !== -1;
        assert(inWrite || inRead,
            `2.3 class '${cls}' in MUTATION_CARD_SELECTOR is emitted by a real renderer`);
    });
    assert(TRS.REVERTABLE_CARD_SELECTOR.indexOf('action-card') === -1
        && TRS.MUTATION_CARD_SELECTOR.indexOf('action-card') === -1,
        '2.4 the ghost class `action-card` appears in NO predicate selector');

    process.stdout.write('\nGroup 3: read-only turn makes no file-edit claim\n');
    const readHtml = renderRealReadTurnHtml();
    assert(readHtml.indexOf('file-diff-card') === -1,
        '3.1 a real file_read result renders NO file-diff card');
    assert(/data-tool-name="file_read"/.test(readHtml),
        '3.2 the real trc renderer stamps data-tool-name so the tool is readable from the DOM');
    assert(/data-tool-name="file_edit"/.test(writeHtml),
        '3.3 ... and stamps it on the write card too');
    assert(TRS.isWriteEffectTool('file_read') === false, '3.4 file_read is NOT a write-effect tool');
    assert(TRS.mayMutateTool('file_read') === false, '3.5 file_read cannot mutate files');
    ['file_edit', 'file_write', 'edit_file', 'write_file', 'create_file', 'patch_file', 'file_delete']
        .forEach(function (t) {
            assert(TRS.isWriteEffectTool(t) === true, `3.6 ${t} IS a write-effect tool`);
        });
    ['grep', 'glob', 'list_dir', 'web_search', 'file_diff'].forEach(function (t) {
        assert(TRS.isWriteEffectTool(t) === false && TRS.mayMutateTool(t) === false,
            `3.7 ${t} is read-only in both tiers`);
    });
    assert(TRS.mayMutateTool('bash') === true && TRS.isWriteEffectTool('bash') === false,
        '3.8 bash MAY mutate (warning tier) but is not a definite write (no revert affordance)');

    // Read-only turn -> no revert item, and the delete warning must not claim edits.
    const readOnlyTurn = makeEl('div', 'chat-turn chat-message');
    readOnlyTurn.setAttribute('data-role', 'assistant');
    const readCard = makeEl('div', 'tool-result-card trc-card', { 'data-tool-name': 'file_read' });
    readOnlyTurn.appendChild(readCard);
    assert(TRS.turnHasRevertableWork(readOnlyTurn) === false,
        '3.9 read-only turn has NO revertable work (kebab shows no revert item)');
    assert(TRS.turnMutationTier(readOnlyTurn) === 'none',
        '3.10 read-only turn mutation tier is `none` (delete warning claims nothing)');

    process.stdout.write('\nGroup 4: revertable-set filtering (state logic)\n');
    function turnWith(cards) {
        const t = makeEl('div', 'chat-turn chat-message');
        t.setAttribute('data-role', 'assistant');
        const trc = makeEl('div', 'tool-result-card trc-card', { 'data-tool-name': 'file_edit' });
        t.appendChild(trc);
        cards.forEach((c) => trc.appendChild(c));
        return t;
    }
    const live = makeEl('div', 'file-diff-card fdc-root', { 'data-fdc-path': 'a.txt' });
    const reverted = makeEl('div', 'file-diff-card fdc-root', { 'data-fdc-path': 'b.txt', 'data-fdc-state': 'reverted' });
    const stale = makeEl('div', 'file-diff-card fdc-root', { 'data-fdc-path': 'c.txt', 'data-fdc-stale': 'true' });

    assert(TRS.revertableCardsIn(turnWith([live])).length === 1,
        '4.1 a live card counts as revertable');
    assert(TRS.revertableCardsIn(turnWith([reverted])).length === 0,
        '4.2 an ALREADY-REVERTED card is excluded (nothing left to undo)');
    assert(TRS.revertableCardsIn(turnWith([stale])).length === 0,
        '4.3 a STALE card is excluded -- revert/last pops the LATEST record for the path, so '
        + 'offering it here would revert a NEWER edit (the data-loss hazard the fdc stale guard blocks)');
    assert(TRS.revertableCardsIn(turnWith([live, reverted, stale])).length === 1,
        '4.4 mixed turn yields only the live card');
    assert(TRS.turnHasRevertableWork(turnWith([reverted, stale])) === false,
        '4.5 a turn whose every card is spent shows NO revert item');
    assert(TRS.turnMutationTier(turnWith([reverted])) === 'definite',
        '4.6 ... but the delete warning still fires -- the edits happened, spent or not');

    process.stdout.write('\nGroup 5: mutation tiers + observer node test\n');
    const shellTurn = makeEl('div', 'chat-turn chat-message');
    shellTurn.appendChild(makeEl('div', 'tool-result-card trc-card', { 'data-tool-name': 'bash' }));
    assert(TRS.turnMutationTier(shellTurn) === 'possible',
        '5.1 a shell-only turn is `possible` -- commands can change files, the DOM cannot say');
    assert(TRS.turnHasRevertableWork(shellTurn) === false,
        '5.2 ... and carries no revert affordance (no card the revert machinery can drive)');
    assert(TRS.isMutationCardNode(makeEl('div', 'file-diff-card fdc-root')) === true,
        '5.3 observer recognises a file-diff card');
    assert(TRS.isMutationCardNode(makeEl('div', 'tool-result-card trc-card')) === true,
        '5.4 observer recognises a tool-result card');
    assert(TRS.isMutationCardNode(makeEl('div', 'action-card')) === false,
        '5.5 observer does NOT recognise the ghost class');

    process.stdout.write('\nGroup 6: consumer wiring -- one predicate, four sites\n');
    assert(/TurnRevertScope/.test(KEBAB_SRC),
        '6.1 kebab-menu.js consumes the shared predicate module');
    assert(/TurnRevertScope/.test(TRAY_SRC),
        '6.2 hover-tray.js consumes the shared predicate module');
    const shippingJs = [KEBAB_SRC, TRAY_SRC, SCOPE_SRC, REG_SRC];
    shippingJs.forEach(function (src, i) {
        assert(!/querySelector\([^)]*action-card/.test(src) && !/contains\(\s*'action-card'/.test(src),
            `6.3.${i + 1} no shipping consumer queries the ghost class any more`);
    });
    assert(/data-tool-name/.test(TRC_SRC),
        '6.4 tool-result-card.js stamps data-tool-name at render time (the discriminator source)');
    assert(/turnHasRevertableWork/.test(KEBAB_SRC) || /turnHasRevertableWork/.test(REG_SRC),
        '6.5 the kebab revert item is gated on turnHasRevertableWork');
    assert(/turnMutationTier/.test(KEBAB_SRC),
        '6.6 the delete warning is gated on turnMutationTier (not on a bare .trc-card count)');

    process.stdout.write(`\n${_passed} passed, ${_failed} failed\n`);
    if (_failures.length) {
        process.stdout.write('Failures:\n');
        _failures.forEach((f) => process.stdout.write(`  - ${f}\n`));
    }
    if (_failed > 0) process.exit(1);
}

run();
