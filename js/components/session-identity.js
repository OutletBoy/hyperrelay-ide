// js/components/session-identity.js
// Approval-surface FIX D1 -- the ONE place the frontend answers "which agentic
// session is live right now?".
//
// WHY THIS EXISTS. The audit-history panel and the active-grants chip each
// carried their own copy of the same two-source resolution: the
// `window.activeAgenticSessionId` global, else scrape a pending approval card's
// `data-session-id`. On the Rebuild transport BOTH sources are empty the moment
// a card resolves -- the Rebuild client emits no session_start event, so
// sessionStartHandler (the global's setter on the chat path) never fires, and
// the card is removed from the DOM on resolve. So the panel showed "no
// decisions recorded this session" while the server held every decision, and
// the grants chip hid itself while a grant was live
// (docs/superpowers/handbacks/2026-07-24-approval-surface-smoke.md DEFECT-1).
// Two copies of a rule fail twice; one rule with a publish seam fails nowhere.
//
// UNRESOLVED IS A REAL ANSWER. resolve() returns '' to mean "no session could
// be resolved" -- which is a DIFFERENT fact from "this session decided
// nothing", and consumers must render it differently. Returning a
// plausible-looking wrong id instead would be the worst outcome available on a
// trust surface, which is the whole reason for the bound below.
//
// WHY NOT JUST READ `lastAgenticSessionId`. That long-lived key is the obvious
// reload recovery and it is the wrong one here. It has three writers
// (external-stream-handler.js:269, external-stream-heartbeat.js:32,
// session-lifecycle.js:30) and is never cleared anywhere in js/ (verified by
// grep), so an unbounded read would render a PREVIOUS session's security
// decisions as this session's -- silently, on the one surface a user consults
// to find out what was allowed. This module therefore keeps its OWN entry,
// STAMPED with the chat it belongs to, and honors it only on a match. The
// existing key is left untouched: diff-viewer.js and tool-result.js still read
// it for their own recovery, and repurposing it would break them.
//
// Classic IIFE global (window.HRSessionIdentity), wired in index.html BEFORE
// both consumers. Deliberately not an ES module: both consumers are classic
// scripts, and the load-order pin in index.html is the whole dependency graph.
(function () {
    'use strict';

    // This module's own key -- NOT `lastAgenticSessionId` (see the header).
    var STORAGE_KEY = 'hrSessionIdentity';

    // Source 1: the shared global. Set by the Stable/external transports, by the
    // remote state sync, and (as of this fix) by the Rebuild client's publish
    // seam. Read first because it is the only source that is live by definition.
    function _fromGlobal() {
        try {
            return window.activeAgenticSessionId ? String(window.activeAgenticSessionId) : '';
        } catch (_) { return ''; }
    }

    // Source 2: a pending approval card. Its id is server-issued and the card
    // exists in the DOM exactly while an approval is outstanding, so it is a
    // live session by construction. The most recent card wins -- a resolved card
    // lingering in an error/expired state still carries the current session id.
    function _fromPendingCard() {
        try {
            var cards = document.querySelectorAll('.rac-card[data-session-id]');
            for (var i = cards.length - 1; i >= 0; i--) {
                var sid = cards[i].getAttribute('data-session-id');
                if (sid) return String(sid);
            }
        } catch (_) { /* non-DOM env / query unsupported -- stay best-effort */ }
        return '';
    }

    function _currentChat() {
        try {
            return window.currentChat ? String(window.currentChat) : '';
        } catch (_) { return ''; }
    }

    // Source 3: BOUNDED reload recovery. A page reload clears source 1 and
    // removes every card, so without this a reload blinds both surfaces. The
    // bound is the chat stamp: an id is honored only while the user is still in
    // the chat it was minted for. An unknown current chat means the match cannot
    // be PROVEN, and an unprovable match resolves to nothing rather than to
    // someone else's session.
    function _fromStampedStore() {
        var chat = _currentChat();
        if (!chat) return '';
        try {
            var raw = localStorage.getItem(STORAGE_KEY);
            if (!raw) return '';
            var parsed = JSON.parse(raw);
            if (!parsed || typeof parsed !== 'object') return '';
            if (!parsed.sessionId) return '';
            if (String(parsed.chatId || '') !== chat) return '';   // the bound
            return String(parsed.sessionId);
        } catch (_) {
            // Absent storage, a quota error, or a hand-edited/corrupt entry: all
            // resolve to unresolved. This runs on every panel open and every
            // grants fetch, so it can never be the thing that throws.
            return '';
        }
    }

    /**
     * The live agentic session id, or '' when none can be resolved.
     * '' is a meaningful verdict -- consumers must not render it as "empty session".
     * @returns {string}
     */
    function resolve() {
        return _fromGlobal() || _fromPendingCard() || _fromStampedStore();
    }

    /**
     * Announce the live session id. Called by the transport at stream start and
     * on the first approval card of a turn (the Rebuild engine's session id is
     * server-issued, so the card event is where the client first learns it).
     *
     * Publishing sets the shared global -- the surface diff-viewer.js,
     * tool-result.js and revert_service.js already read -- and records the
     * chat-stamped reload entry. An empty id is a no-op: a late no-op event must
     * never be able to erase a good id and blind the surfaces again.
     *
     * @param {string} sessionId
     * @param {string} [chatId]  -- defaults to the current chat
     */
    function publish(sessionId, chatId) {
        var sid = sessionId ? String(sessionId) : '';
        if (!sid) return;
        try { window.activeAgenticSessionId = sid; } catch (_) { /* non-window env */ }
        var chat = chatId ? String(chatId) : _currentChat();
        if (!chat) return;   // an unstamped entry could never be honored, so don't write one
        try {
            localStorage.setItem(STORAGE_KEY, JSON.stringify({ sessionId: sid, chatId: chat }));
        } catch (_) { /* storage unavailable / full -- the global still carries the id */ }
    }

    window.HRSessionIdentity = {
        resolve: resolve,
        publish: publish,
        STORAGE_KEY: STORAGE_KEY,
    };
})();
