/*
 * roster-order-follow.js -- the chat's model picker follows the model order
 * saved in Settings (rosterdrag, 2026-09-26).
 *
 * Plan: docs/PLANS/ide-phone/2026-09-26-rosterdrag-dragging-a-model-card-reorders-the-list.md
 *
 * A save in this window or any other ends in the document event
 * 'hyperrelay:roster_order' (external-stream-handler.js relays the server's
 * broadcast; roster-order-sync.js announces this window's own). GET
 * /api/agents answers in the saved order, so a re-read is all it takes:
 * window._cachedAgents (the phone's model sheet reads it) is replaced and the
 * picker is redrawn by agent-roster.js populateTargetSelector, which keeps
 * the selection. Orders arriving during a re-read cause exactly one more.
 * Classic script; loads after agent-roster.js (index.html).
 */
(function () {
    'use strict';
    var inFlight = null;
    var again = false;

    function reload() {
        if (inFlight) { again = true; return; }
        inFlight = fetch('/api/agents')
            .then(function (res) { return res.ok ? res.json() : null; })
            .then(function (data) {
                if (!data || !Array.isArray(data.agents)) return;
                window._cachedAgents = data.agents;
                if (document.getElementById('target-selector') &&
                    typeof window.populateTargetSelector === 'function') {
                    window.populateTargetSelector(data.agents);
                }
            })
            .catch(function (err) { console.warn('[Relay] could not re-read the model order', err); })
            .then(function () {
                inFlight = null;
                if (again) { again = false; reload(); }
            });
    }

    document.addEventListener('hyperrelay:roster_order', reload);
})();
