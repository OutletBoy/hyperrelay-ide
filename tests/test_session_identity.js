// tests/test_session_identity.js
//
// Approval-surface FIX D1 -- the SHARED session-identity resolver
// (js/components/session-identity.js).
//
// WHY THIS MODULE EXISTS. The audit-history panel and the active-grants chip
// each carried their OWN copy of the same two-source resolution
// (window.activeAgenticSessionId, else scrape a pending approval card). Both
// sources are empty on the Rebuild transport the moment a card resolves -- the
// Rebuild client never publishes a session id client-side -- so BOTH surfaces
// went silent together while the server still held every decision
// (docs/superpowers/handbacks/2026-07-24-approval-surface-smoke.md DEFECT-1).
// One rule in one place, plus a publish point, is the fix.
//
// WHAT IS INVISIBLE IN NORMAL USE, and therefore why this file exists:
//
//   THE STALE-ID TRAP. The obvious reload recovery -- read the long-lived
//   `lastAgenticSessionId` -- is WRONG on this surface. That key has three
//   writers (external-stream-handler.js:269, external-stream-heartbeat.js:32,
//   session-lifecycle.js:30) and is never cleared anywhere in js/ (verified by
//   grep). An unbounded fallback would render a PREVIOUS session's security
//   decisions as THIS session's, silently. On a trust surface that is worse
//   than showing nothing. So the stored id is STAMPED with the chat it belongs
//   to and honored ONLY on a match. Group 4 is that contract; mutation proof
//   (a) is its enforcer.
//
//   UNRESOLVED IS NOT EMPTY. resolve() returning '' means "no session could be
//   resolved", which is a DIFFERENT fact from "this session made no
//   decisions". The panel renders two different strings for the two states
//   (asserted in tests/test_audit_history_panel.js group 10); this file proves
//   the resolver actually produces the unresolved verdict rather than a
//   plausible-looking wrong id.
//
//   PRECEDENCE. Four sources in a fixed order. A test per source in isolation
//   would pass against ANY order, so group 5 asserts the precedence directly:
//   a LIVE global must beat a stale-but-chat-matching stored stamp.
//
// Harness note: session-identity.js is a CLASSIC script (an IIFE assigning
// window.HRSessionIdentity), like the two components it serves -- so this file
// uses a plain eval loader with no export-strip. The DOM shim is deliberately
// minimal: the resolver touches only querySelectorAll + getAttribute +
// localStorage, so a full nested-parsing shim would be dead weight here.
//
// Run: node tests/test_session_identity.js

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

// ----------------------------------------------------------------------
// Minimal shims -- only what the resolver actually reaches for.
// ----------------------------------------------------------------------

// Pending approval cards, as the DOM would carry them. Each entry is the
// server-issued session id pinned on `.rac-card[data-session-id]`.
let _cardIds = [];

function _cardNodes() {
    return _cardIds.map((sid) => ({
        getAttribute: (k) => (k === 'data-session-id' ? sid : null),
    }));
}

global.document = {
    readyState: 'complete',
    querySelectorAll: (sel) => (sel === '.rac-card[data-session-id]' ? _cardNodes() : []),
    addEventListener: () => {},
};

const _store = Object.create(null);
global.localStorage = {
    getItem: (k) => (Object.prototype.hasOwnProperty.call(_store, k) ? _store[k] : null),
    setItem: (k, v) => { _store[k] = String(v); },
    removeItem: (k) => { delete _store[k]; },
};

global.window = global;

// ----------------------------------------------------------------------
// Load the REAL module (classic IIFE script -- plain eval, no strip)
// ----------------------------------------------------------------------

const PROJECT_ROOT = path.join(__dirname, '..');
const modulePath = path.join(PROJECT_ROOT, 'js', 'components', 'session-identity.js');

if (!fs.existsSync(modulePath)) {
    assert(false, '0.1 js/components/session-identity.js exists (module not created yet)');
    console.log(`\n${_passed} passed, ${_failed} failed`);
    process.exit(1);
}
eval(fs.readFileSync(modulePath, 'utf-8'));

const SI = window.HRSessionIdentity;

/** Return every source to a known-absent state before each group. */
function reset() {
    _cardIds = [];
    window.activeAgenticSessionId = null;
    window.currentChat = '';
    Object.keys(_store).forEach((k) => { delete _store[k]; });
}

function run() {
    // --- 0 -------------------------------------------------------------------
    console.log('\n0. the module exposes ONE resolution rule as a reachable global');
    {
        assert(SI && typeof SI.resolve === 'function',
            '0.1 window.HRSessionIdentity.resolve is a function');
        assert(SI && typeof SI.publish === 'function',
            '0.2 window.HRSessionIdentity.publish is a function');
    }

    // --- 1 -------------------------------------------------------------------
    // '' is the UNRESOLVED verdict. It must be reachable: a resolver that
    // always found something would make the panel's unresolved copy dead code.
    console.log('\n1. with every source absent, resolve() reports UNRESOLVED (empty string)');
    {
        reset();
        assert(SI.resolve() === '',
            `1.1 no global, no card, no stored stamp -> '' (got ${JSON.stringify(SI.resolve())})`);
    }

    // --- 2 -------------------------------------------------------------------
    console.log('\n2. publish() makes the live id resolvable -- the seam the Rebuild transport lacked');
    {
        reset();
        window.currentChat = 'chat-a.json';
        SI.publish('sess-live-1', 'chat-a.json');
        assert(SI.resolve() === 'sess-live-1',
            `2.1 a published id resolves back (got ${JSON.stringify(SI.resolve())})`);
        assert(window.activeAgenticSessionId === 'sess-live-1',
            '2.2 publish also sets window.activeAgenticSessionId -- the pre-existing shared '
            + 'surface other consumers (diff-viewer, tool-result, revert_service) already read');
        assert(localStorage.getItem('lastAgenticSessionId') === null,
            '2.3 publish does NOT write the long-lived lastAgenticSessionId key -- that key has '
            + 'three other writers and is never cleared; this module adds its own stamped entry '
            + 'alongside rather than repurposing theirs');

        // An empty id is not an identity. Publishing one must not overwrite a
        // good id with nothing, or a late no-op event would blind the panel.
        SI.publish('', 'chat-a.json');
        assert(SI.resolve() === 'sess-live-1',
            `2.4 publish('') is a no-op -- it cannot erase a live id (got ${JSON.stringify(SI.resolve())})`);
    }

    // --- 3 -------------------------------------------------------------------
    // The source that carried the old surfaces while a card was open. It still
    // works, and it is still second in line.
    console.log('\n3. a PENDING approval card is a live source (provably live by construction)');
    {
        reset();
        _cardIds = ['sess-from-card'];
        assert(SI.resolve() === 'sess-from-card',
            `3.1 with no global, the pending card's server-issued id resolves (got ${JSON.stringify(SI.resolve())})`);

        // The most recent card wins: a lingering resolved/expired card must not
        // shadow the current one.
        _cardIds = ['sess-older', 'sess-newest'];
        assert(SI.resolve() === 'sess-newest',
            `3.2 with two cards in the DOM, the LAST one wins (got ${JSON.stringify(SI.resolve())})`);
    }

    // --- 4 -------------------------------------------------------------------
    // THE LOAD-BEARING GROUP. A reload clears window globals and removes every
    // card from the DOM, so 2 and 3 are both gone -- which is exactly the
    // reload half of DEFECT-1. The stamped entry recovers it, but ONLY for the
    // chat it was stamped against. Mutation proof (a) removes the chat check
    // and 4.2 must go red.
    console.log('\n4. RELOAD RECOVERY is bounded by the chat stamp -- never a stale cross-session id');
    {
        reset();
        window.currentChat = 'chat-a.json';
        SI.publish('sess-live-1', 'chat-a.json');

        // Simulate the reload: globals die, cards are gone, localStorage survives.
        window.activeAgenticSessionId = null;
        _cardIds = [];

        assert(SI.resolve() === 'sess-live-1',
            `4.1 after a reload IN THE SAME CHAT, the stamped id is honored (got ${JSON.stringify(SI.resolve())})`);

        // The user switched chats (or opened a different one) after the reload.
        // The stored id belongs to a DIFFERENT conversation's session.
        window.currentChat = 'chat-b.json';
        assert(SI.resolve() === '',
            '4.2 in a DIFFERENT chat the stamped id is REFUSED -- resolve() reports unresolved '
            + `rather than another session's id (got ${JSON.stringify(SI.resolve())})`);

        // "Which chat am I in?" unknown means the match cannot be PROVEN, and an
        // unprovable match on a trust surface resolves to nothing.
        window.currentChat = '';
        assert(SI.resolve() === '',
            `4.3 with the current chat unknown, the stamp is refused too (got ${JSON.stringify(SI.resolve())})`);

        // A corrupt / hand-edited entry must not throw into the caller.
        reset();
        window.currentChat = 'chat-a.json';
        localStorage.setItem('hrSessionIdentity', '{not valid json');
        let threw = null;
        let got = null;
        try { got = SI.resolve(); } catch (err) { threw = err; }
        assert(threw === null && got === '',
            `4.4 a malformed stored entry resolves to '' and throws nothing (got ${JSON.stringify(got)}, threw ${threw})`);
    }

    // --- 5 -------------------------------------------------------------------
    // Each source tested alone would pass under ANY precedence order. This
    // asserts the order itself: a live id must beat a chat-matching stale one.
    console.log('\n5. PRECEDENCE -- a live source outranks the stored stamp');
    {
        reset();
        window.currentChat = 'chat-a.json';
        SI.publish('sess-old-but-matching', 'chat-a.json');
        window.activeAgenticSessionId = 'sess-current';
        assert(SI.resolve() === 'sess-current',
            `5.1 the live global beats a chat-matching stored stamp (got ${JSON.stringify(SI.resolve())})`);

        window.activeAgenticSessionId = null;
        _cardIds = ['sess-from-card'];
        assert(SI.resolve() === 'sess-from-card',
            `5.2 a pending card also beats the stored stamp (got ${JSON.stringify(SI.resolve())})`);
    }

    // --- 6 -------------------------------------------------------------------
    // Both consumers call the SAME function, so there is exactly one rule to
    // reason about. This asserts the shared object is the one they can reach.
    console.log('\n6. the resolver survives a non-DOM / storage-less environment');
    {
        reset();
        const savedDoc = global.document;
        const savedStore = global.localStorage;
        global.document = undefined;
        global.localStorage = undefined;
        let threw = null;
        let got = null;
        try { got = SI.resolve(); } catch (err) { threw = err; }
        global.document = savedDoc;
        global.localStorage = savedStore;
        assert(threw === null && got === '',
            `6.1 with no document and no localStorage, resolve() returns '' and throws nothing `
            + `(got ${JSON.stringify(got)}, threw ${threw}) -- both consumers call this on every `
            + 'fetch, so it can never be the thing that breaks a panel open');

        let pubThrew = null;
        const savedDoc2 = global.localStorage;
        global.localStorage = undefined;
        try { SI.publish('sess-x', 'chat-a.json'); } catch (err) { pubThrew = err; }
        global.localStorage = savedDoc2;
        assert(pubThrew === null,
            `6.2 publish() with no localStorage throws nothing either (got ${pubThrew})`);
    }

    console.log(`\n${_passed} passed, ${_failed} failed`);
    process.exit(_failed > 0 ? 1 : 0);
}

try {
    run();
} catch (err) {
    console.log(`  FAIL  (harness) uncaught: ${err && err.stack ? err.stack : err}`);
    console.log(`\n${_passed} passed, ${_failed + 1} failed`);
    process.exit(1);
}
