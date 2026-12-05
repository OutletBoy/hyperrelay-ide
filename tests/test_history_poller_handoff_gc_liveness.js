// tests/test_history_poller_handoff_gc_liveness.js
//
// FIX3 (2026-07-20 handoff-stream-liveness): Tripwire for js/features/
// history-poller.js's detach-before-swap / re-append-after-swap guard,
// which protects an actively-streaming Rebuild relay-handoff bubble from
// the wholesale `chatContainer.innerHTML = _sanitized` rebuild in
// pollHistory()'s fingerprint-changed branch.
//
// ROOT CAUSE this guards (full writeup:
// docs/superpowers/handbacks/2026-07-20-handoff-stream-liveness-FIX2-handback.md,
// "Part 2"): the shell-mode IDE (window.__HYPERRELAY_SHELL__) binds
// window.pollHistory to THIS file, not js/components/poll-history.js (the
// file FIX2 patched). This file has no per-element GC allowlist concept --
// it rebuilds #chat-history purely from the server-persisted `history`
// array via a wholesale innerHTML string-replace. A Rebuild relay-handoff
// bubble (relay-orchestrator.js, id="rebuild-handoff-<ts>-<rand>",
// data-live-stream="1") is not yet in server history while its stream is
// running, so every fingerprint-triggered rebuild silently discarded it --
// not via .remove()/.removeChild() (nothing to catch), it just was never
// part of the replacement string. FIX3 detaches any matching node BEFORE
// the innerHTML assignment and re-appends the SAME node reference after it.
//
// MARKER-ONLY, NOT an id-prefix floor (revised same round, live-confirm
// finding): an earlier revision of this fix ALSO matched a bare
// `[id^="rebuild-handoff-"]` prefix as an unconditional floor, independent
// of the data-live-stream marker. Live-confirm testing a multi-hop relay
// chain (5+ consecutive handoffs) showed that floor protects a bubble
// FOREVER, even long after its stream (and the marker) finished -- ghost
// nodes accumulate unboundedly at the container's tail. Those ghost nodes
// carry the same `.chat-message.ai-msg` classes as real turns, and
// js/components/message-affordances.js's computeLastIndices() (still live,
// wired via js/app.js) scans ALL `.chat-message`/`.ai-msg` elements -- not
// scoped to `.chat-turn` -- to find "the last AI message" for its own
// regenerate/copy mounting. A trailing ghost node became that "last"
// element instead of the real last turn, misplacing the regenerate
// affordance and starving later real turns of their tray (observed live).
// The fix: match ONLY `[data-live-stream]`. The marker is scoped exactly to
// the live-streaming window (set at bubble creation, cleared the instant
// the stream finalizes in relay-orchestrator.js's onDone/onError) -- exactly
// the window this guard needs to cover -- so this closes the accumulation
// without reopening the original bug.
//
// MUTATIONS CAUGHT (each verified by hand against a temporarily-mutated
// copy of the real file, then restored -- see the FIX3 handback for the
// verbatim before/after run output):
//   - Delete the pre-swap detach loop (or the post-swap re-append loop) ->
//     Test 1's data-live-stream node is wiped by the innerHTML swap along
//     with everything else -> Test 1 fails (this is the exact bug FIX3
//     closes: the swap wipes it because nothing pulled it out first / put
//     it back after).
//   - Re-widen the selector back to an id-prefix floor (the exact
//     regression this round found and reverted) -> Test 2's unmarked
//     rebuild-handoff-*-id node incorrectly survives -> Test 2 fails.
//   - Break the selector so it also matches plain nodes (e.g. widen to `*`)
//     -> Test 3's ordinary stale node also survives the rebuild it should
//     have been cleared by -> Test 3 fails.
//   - Break the selector so it matches nothing (e.g. an always-empty
//     selector) -> Test 1 fails identically to the no-guard case.
//   - Re-introduce eternal (non-expiring) id-prefix protection in any form
//     -> Test 4's node, live through swap 1 then cleared before swap 2,
//     incorrectly survives swap 2 -> Test 4 fails. This is the exact
//     accumulation-across-multiple-swaps shape of the live-observed
//     regression, not just a single-swap snapshot.
//
// Harness: eval-strip pattern matching tests/test_poll_history_handoff_gc_
// liveness.js and tests/test_stream_controller_msg_id.js -- strips ES
// module import/export so history-poller.js runs in Node without a
// bundler. The driving fixture uses an EMPTY server `history` array (mocked
// API.getChatHistory), so the "3. Append-Only Logic" render loop in
// pollHistory produces html='' and the entire rest of the file's
// post-swap walks (tool-card remount, error-card remount, diff-card
// staleness, thought-accordion restore) either no-op on an empty history
// or are gated behind `window.X` globals this harness deliberately leaves
// undefined -- only the fingerprint-changed branch's detach/swap/re-append
// sequence (under test) actually does anything observable.
//
// Run: node tests/test_history_poller_handoff_gc_liveness.js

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
// Minimal DOM shim. `chatContainer.innerHTML = val` models real DOM
// semantics: it detaches every node CURRENTLY in `children` (parentNode set
// to null, array cleared). A node already pulled out via removeChild()
// before the setter runs is untouched by it, exactly like a real browser --
// this is what lets the fix's detach-before-swap step work at all.
// -----------------------------------------------------------------------

function makeNode(id, attrs) {
    return {
        id,
        parentNode: null,
        _attrs: Object.assign({}, attrs),
        hasAttribute(name) {
            return Object.prototype.hasOwnProperty.call(this._attrs, name);
        },
        getAttribute(name) {
            return this._attrs[name];
        },
        setAttribute(name, val) {
            this._attrs[name] = val;
        },
        removeAttribute(name) {
            delete this._attrs[name];
        },
    };
}

const chatContainer = {
    id: 'chat-history',
    scrollTop: 0,
    scrollHeight: 0,
    children: [],
    _lastSetHTML: null,
    addEventListener() {},
    querySelectorAll(sel) {
        if (sel === '.chat-message[data-msg-id]') return [];
        // Generic-enough attribute-selector parser (comma-separated OR
        // clauses) so a mutation to the real selector string in
        // history-poller.js -- e.g. reintroducing the eternal
        // `[id^="rebuild-handoff-"]` floor -- is faithfully reflected here
        // instead of silently falling through to an empty match.
        const clauses = sel.split(',').map((s) => s.trim());
        const matchers = clauses.map((clause) => {
            const bareAttr = clause.match(/^\[([\w-]+)\]$/);
            if (bareAttr) {
                const attr = bareAttr[1];
                return (n) => n.hasAttribute(attr);
            }
            const prefixAttr = clause.match(/^\[([\w-]+)\^="([^"]*)"\]$/);
            if (prefixAttr) {
                const attr = prefixAttr[1];
                const prefix = prefixAttr[2];
                return (n) => {
                    const val = attr === 'id' ? n.id : n.getAttribute(attr);
                    return typeof val === 'string' && val.startsWith(prefix);
                };
            }
            return () => false;
        });
        return this.children.filter((n) => matchers.some((m) => m(n)));
    },
    querySelector() {
        return null; // no .chat-empty present after the swap in this fixture
    },
    insertAdjacentHTML() {
        // no-op: K7's .chat-empty re-injection is irrelevant to this guard
    },
    appendChild(node) {
        node.parentNode = this;
        this.children.push(node);
        return node;
    },
    removeChild(node) {
        const idx = this.children.indexOf(node);
        if (idx > -1) this.children.splice(idx, 1);
        node.parentNode = null;
        return node;
    },
    get innerHTML() {
        return this._lastSetHTML;
    },
    set innerHTML(val) {
        this._lastSetHTML = val;
        this.children.forEach((n) => {
            n.parentNode = null;
        });
        this.children = [];
    },
};

global.document = {
    getElementById(id) {
        return id === 'chat-history' ? chatContainer : null;
    },
};

global.window = {};
global.state = {
    currentChat: 'test-chat',
    isWaitingForAI: false,
    isSending: false,
    isStreaming: false,
    isFirstLoad: false,
};
global.API = {
    async getChatHistory() {
        return [];
    },
};
global.ChatRenderer = { formatAIResponseSafe: (t) => t };
global.escapeHtml = (t) => t;
global.wrapAtMentions = (t) => t;
// history-join.js (toolsfirst S4): the eval-strip drops its import, so it is stood in
// here as the identity -- this harness checks node GC, not the join.
global.joinNoteSplits = (h) => h;

// -----------------------------------------------------------------------
// Load history-poller.js via eval-strip
// -----------------------------------------------------------------------

function loadHistoryPoller() {
    const src = fs.readFileSync(
        path.join(__dirname, '..', 'js', 'features', 'history-poller.js'),
        'utf-8'
    );

    let cjs = src.replace(/^import\s*\{[^}]*\}\s*from\s*['"][^'"]+['"];?\s*\n/gm, '');
    cjs = cjs.replace(/^export\s+/gm, '');

    cjs += '\nglobal.__pollHistory = pollHistory;\n';
    cjs += 'global.__resetLastHistoryFingerprint = resetLastHistoryFingerprint;\n';

    eval(cjs); // eslint-disable-line no-eval
}

loadHistoryPoller();
const pollHistory = global.__pollHistory;
const resetLastHistoryFingerprint = global.__resetLastHistoryFingerprint;

// -----------------------------------------------------------------------
// Tests
// -----------------------------------------------------------------------

async function run() {
    console.log('\nTripwire: history-poller.js live-stream detach/re-append guard (2026-07-20 FIX3)');

    // --- Tests 1-3: single-swap survival contrast -----------------------
    chatContainer.children = [];
    const elLiveMarked = chatContainer.appendChild(makeNode('future-live-scheme-9001', { 'data-live-stream': '1' }));
    const elHandoffPrefixUnmarked = chatContainer.appendChild(makeNode('rebuild-handoff-1784519599199-960', {}));
    const elStale = chatContainer.appendChild(makeNode('some-old-id', {}));

    await pollHistory(true); // force=true; empty server history -> the rebuild wipes everything not preserved

    assert(
        chatContainer.children.includes(elLiveMarked) && elLiveMarked.parentNode === chatContainer,
        'Test 1: data-live-stream-marked node survives the innerHTML rebuild with SAME element identity -- catches the detach/re-append guard being deleted'
    );
    assert(
        !chatContainer.children.includes(elHandoffPrefixUnmarked) && elHandoffPrefixUnmarked.parentNode === null,
        'Test 2: unmarked rebuild-handoff-*-id node is REPLACED (not preserved) -- catches a regression back to the eternal id-prefix floor that caused the live-observed message-affordances.js "last AI message" misclassification'
    );
    assert(
        !chatContainer.children.includes(elStale) && elStale.parentNode === null,
        'Test 3: plain unmarked/unprefixed stale node is REPLACED (not preserved) by the rebuild -- catches the guard being widened into a vacuous protect-everything no-op'
    );

    // --- Test 4: cross-swap accumulation guard ---------------------------
    // Simulates the exact live-observed regression shape: a bubble is live
    // (marked) through one swap, then its stream finishes (marker cleared,
    // mirroring relay-orchestrator.js's onDone/onError removeAttribute call)
    // BEFORE the next swap fires. It must NOT be preserved into that next
    // swap -- an eternal id-prefix floor would keep it alive indefinitely
    // across arbitrarily many further swaps (the multi-hop accumulation bug).
    chatContainer.children = [];
    const elFinishesBetweenSwaps = chatContainer.appendChild(
        makeNode('rebuild-handoff-1784599999999-111', { 'data-live-stream': '1' })
    );

    await pollHistory(true); // swap 1: still marked -- must survive
    assert(
        chatContainer.children.includes(elFinishesBetweenSwaps),
        'Test 4a: node survives swap 1 while still marked live'
    );

    elFinishesBetweenSwaps.removeAttribute('data-live-stream'); // mirrors relay-orchestrator.js onDone/onError
    resetLastHistoryFingerprint(); // force swap 2 to actually run the rebuild branch (same-history fingerprint would otherwise short-circuit)

    await pollHistory(true); // swap 2: marker now cleared -- must NOT survive
    assert(
        !chatContainer.children.includes(elFinishesBetweenSwaps) && elFinishesBetweenSwaps.parentNode === null,
        'Test 4b: the SAME node, now unmarked, is dropped by swap 2 -- catches unbounded cross-swap accumulation (the live-observed multi-hop relay-chain regression)'
    );

    console.log(`\n${'='.repeat(60)}`);
    console.log(`History-Poller Handoff GC Liveness: ${_passed} passed, ${_failed} failed (${_passed + _failed} total)`);
    console.log('='.repeat(60));
    if (_failed > 0) process.exit(1);
}

run();
