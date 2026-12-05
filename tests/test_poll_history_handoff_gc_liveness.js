// tests/test_poll_history_handoff_gc_liveness.js
//
// FIX2 (2026-07-20 handoff-stream-liveness): Tripwire for the poll-history.js
// garbage collector's two-part guard against deleting an actively-streaming
// Rebuild relay-handoff bubble mid-stream (js/components/poll-history.js
// renderHistory()'s cleanup pass).
//
// ROOT CAUSE this guards (full writeup:
// docs/superpowers/handbacks/2026-07-20-handoff-stream-liveness-handback.md):
// a forced pollHistory(true) reconciliation (fired ~50ms after the SOURCE
// agent's own turn completes, session-lifecycle.js doneHandler) ran its GC
// pass while the TARGET agent's handoff bubble (relay-orchestrator.js,
// id="rebuild-handoff-<ts>-<rand>") was still mid-stream. The bubble's id
// was not on the GC allowlist, so it was deleted out from under the live
// onText callbacks -- the chat looked dead until the full reply landed at
// once from the next reconciliation.
//
// TWO independent guards were added to renderHistory()'s cleanup predicate:
//   (a) a structural `data-live-stream` marker -- any element carrying it
//       survives GC regardless of id scheme (future-proof, not allowlist
//       maintenance).
//   (b) an explicit `rebuild-handoff-*` id-prefix floor -- belt-and-suspenders,
//       also covers the brief finished-but-not-yet-synced window after the
//       marker is cleared but before the target's message is persisted.
//
// MUTATIONS CAUGHT (non-vacuity, 3-way contrast over the SAME empty-history
// GC pass):
//   - Delete/break the `isLiveStreamMarked` guard -> Test 1's marked node
//     (id deliberately NOT rebuild-handoff-prefixed, to prove the marker
//     protects by construction, not by id) gets collected -> Test 1 fails.
//   - Delete/break the `isRebuildHandoffStream` prefix guard -> Test 2's
//     unmarked, prefix-only node gets collected -> Test 2 fails.
//   - Break the GC into a no-op (protects everything) -> Test 3's plain
//     stale node incorrectly survives -> Test 3 fails.
// All three run against ONE renderHistory([]) call so a vacuous "GC does
// nothing" mutation is caught by Test 3 while a vacuous "GC removes
// everything" mutation is caught by Tests 1 and 2.
//
// Harness: eval-strip pattern matching tests/test_stream_controller_msg_id.js
// -- strips ES module import/export so poll-history.js runs in Node without
// a bundler. Because the driving renderHistory([]) call passes an EMPTY
// server history, the "3. Append-Only Logic" insertion loop (SequentialRenderer,
// buildTurnShell, formatAIResponseSafe, etc.) never executes -- only the GC
// cleanup pass (under test) and the post-render reorder/scroll/widget-init
// tail run, all of which are covered by the minimal shims below.
//
// Run: node tests/test_poll_history_handoff_gc_liveness.js

'use strict';

const fs = require('fs');
const path = require('path');

let _passed = 0;
let _failed = 0;

function assert(condition, label) {
    if (condition) {
        _passed += 1;
        console.log(`  PASS  ${label}`);
    } else {
        _failed += 1;
        console.log(`  FAIL  ${label}`);
    }
}

// -----------------------------------------------------------------------
// Minimal DOM shim -- a flat registry of "elements currently in the
// document" is sufficient for exercising the GC cleanup pass; nothing here
// needs a real node tree since the append-only loop never runs (history=[]).
// -----------------------------------------------------------------------

let registry = [];

function makeMsgEl(id, msgId, liveMarker) {
    const el = {
        id: id,
        dataset: { msgId: msgId },
        _attrs: {},
        hasAttribute(name) {
            return Object.prototype.hasOwnProperty.call(this._attrs, name);
        },
        setAttribute(name, val) { this._attrs[name] = val; },
        removeAttribute(name) { delete this._attrs[name]; },
        remove() {
            const idx = registry.indexOf(el);
            if (idx > -1) registry.splice(idx, 1);
        },
    };
    if (liveMarker) el._attrs['data-live-stream'] = '1';
    registry.push(el);
    return el;
}

const chatContainerMock = {
    id: 'chat-history',
    scrollTop: 0,
    scrollHeight: 0,
    querySelectorAll(sel) {
        if (sel === '[data-msg-id]') return registry.slice();
        return [];
    },
    appendChild(el) { return el; },
};

global.document = {
    querySelectorAll(sel) {
        if (sel === '[data-msg-id]') return registry.slice();
        return [];
    },
    getElementById(id) {
        return id === 'chat-history' ? chatContainerMock : null;
    },
};

global.window = {
    addEventListener() {},
};
global.requestAnimationFrame = () => {};

// -----------------------------------------------------------------------
// Load poll-history.js via eval-strip
// -----------------------------------------------------------------------

function loadPollHistory() {
    // pollhistmono (2026-09-25): poll-history.js is a thin entry file and the
    // code sits behind it in js/components/poll-history/. Evaluate the modules
    // and the entry file as ONE script (imports/exports stripped) so
    // renderHistory sees the scrollToBottom / initializeDynamicWidgets it
    // imports in the browser.
    const componentDir = path.join(__dirname, '..', 'js', 'components');
    const moduleDir = path.join(componentDir, 'poll-history');
    const parts = fs.existsSync(moduleDir)
        ? fs.readdirSync(moduleDir).filter((f) => f.endsWith('.js')).sort()
            .map((f) => path.join(moduleDir, f))
        : [];
    parts.push(path.join(componentDir, 'poll-history.js'));
    const src = parts.map((p) => fs.readFileSync(p, 'utf-8')).join('\n');

    let cjs = 'const unwrapChatEnvelope = (p) => p;\n' + src.replace(
        /import\s*\{[\s\S]*?\}\s*from\s*['"][^'"]+['"];?\n?/g,
        ''
    );
    cjs = cjs.replace(/^export\s*\{[\s\S]*?\}\s*;?\s*\n?/gm, '');

    cjs += '\nglobal.__renderHistory = renderHistory;\n';

    eval(cjs); // eslint-disable-line no-eval
}

loadPollHistory();
const renderHistory = global.__renderHistory;

// -----------------------------------------------------------------------
// Test: 3-way GC contrast over a single empty-history renderHistory() pass
// -----------------------------------------------------------------------

console.log('\nTripwire: poll-history.js GC liveness guard (2026-07-20 FIX2)');

registry = [];
const elLiveMarked = makeMsgEl('future-live-scheme-9001', 'future-live-scheme-9001', true);
const elHandoffPrefix = makeMsgEl('rebuild-handoff-1784519599199-960', 'rebuild-handoff-1784519599199-960', false);
const elStale = makeMsgEl('some-old-id', 'some-old-id', false);

renderHistory([]); // empty server history -> validIds is empty; every unprotected node is GC'd

assert(
    registry.includes(elLiveMarked),
    'Test 1: data-live-stream-marked node (non-handoff id scheme) survives GC -- catches a broken/deleted isLiveStreamMarked guard'
);
assert(
    registry.includes(elHandoffPrefix),
    'Test 2: unmarked rebuild-handoff-* node survives GC -- catches a broken/deleted isRebuildHandoffStream prefix guard'
);
assert(
    !registry.includes(elStale),
    'Test 3: plain unmarked/unprefixed stale node IS collected -- catches a GC turned into a no-op (vacuous protect-everything)'
);

// -----------------------------------------------------------------------
// Summary
// -----------------------------------------------------------------------

console.log(`\n${'='.repeat(60)}`);
console.log(`Poll-History Handoff GC Liveness: ${_passed} passed, ${_failed} failed (${_passed + _failed} total)`);
console.log('='.repeat(60));
if (_failed > 0) process.exit(1);
