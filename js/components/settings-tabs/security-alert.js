// js/components/settings-tabs/security-alert.js
//
// The deny-default SECURITY ALERT (rider 15(e); census E2/E3).
//
// WHAT IT IS FOR. The a3-config route stages any safety-state write that arrives
// with no human present in the Security tab. This is the surface that tells the user
// it happened -- and it exists because of one specific human failure mode: a NEUTRAL
// "confirm disable?" dialog is exactly what a card-fatigued person waves through, so
// an attacker who could raise one would have gained almost nothing from the round
// trip. The alarm has to be unmistakably NOT a routine confirm, and its safe answer
// has to be the one the hands find first.
//
// THREE DELIBERATE DIVERGENCES FROM EVERY OTHER DIALOG IN THIS APP:
//
//   1. DENY HOLDS FOCUS. Enter and Space land on the safe answer. The sibling
//      a3-disable modal focuses Cancel for the same reason; here the forward act is
//      not merely destructive, it is unattributed, so the bias is stronger still.
//
//   2. ESCAPE AND THE BACKDROP MEAN DENY, not "dismiss". Everywhere else in the app
//      Escape means "changed nothing" -- and here "changed nothing" IS deny, so the
//      proposal is ANSWERED rather than left pending. Waving the alarm away must not
//      quietly leave the staged write alive in the store.
//
//   3. IT DOES NOT WAIT FOR SETTINGS TO BE OPEN. The attack happens mid-chat, so the
//      component owns a slow poll of the pending-proposal route and raises itself.
//      Polling is read-only by construction: listing prunes expired proposals and
//      applies nothing, so watching can only make a staged write LESS likely to land.
//
// Foundation-then-scoping (frontend-design sec-8): this is a MODAL first -- same
// overlay, same focus trap, same dismissal plumbing as the rest of the family -- with
// the alarm theme layered on top as an eyebrow, the rose destructive family, and the
// focus inversion above. It is not a bespoke organism.
//
// Built with createElement throughout (sec-9: no structural innerHTML), matching the
// sibling settings-tab components' Tailwind-utility idiom. Every string that comes
// from the wire lands via textContent -- a staged write is attacker-adjacent data
// arriving at a DOM sink.
//
// SHARED: s3 and s4 reuse this component for their own staged safety writes; it takes
// the proposal shape the route returns and nothing else.

(function () {
    'use strict';

    // How often to look for a staged write while the user is elsewhere. Slow on
    // purpose: this is a rare event, and the alert must never feel like chatter.
    var WATCH_INTERVAL_MS = 5000;
    var PROPOSALS_URL = '/api/engine-rebuild/security-proposals';
    var RESOLVE_URL = '/api/engine-rebuild/security-proposals/resolve';
    var INTERACTION_URL = '/api/engine-rebuild/security-interaction';

    var _overlay = null;
    var _openProposalId = null;
    var _lastFocused = null;
    var _onKeydown = null;
    var _watchTimer = null;

    function _mountRoot() {
        return document.getElementById('security-alert-root') || document.body;
    }

    function _teardown() {
        if (_onKeydown) {
            document.removeEventListener('keydown', _onKeydown, true);
            _onKeydown = null;
        }
        if (_overlay && _overlay.parentNode) _overlay.parentNode.removeChild(_overlay);
        _overlay = null;
        _openProposalId = null;
        if (_lastFocused && typeof _lastFocused.focus === 'function') {
            try { _lastFocused.focus(); } catch (e) { /* element gone -- non-fatal */ }
        }
        _lastFocused = null;
    }

    function _el(tag, className, text) {
        var node = document.createElement(tag);
        if (className) node.className = className;
        if (text != null) node.textContent = text;
        return node;
    }

    // The user-facing name of a staged field. Falls back to the raw key rather than
    // hiding an unmapped field: the user must be able to see WHAT was aimed at, even
    // if a later slice adds a field this map has not caught up with.
    var FIELD_LABELS = {
        enabled: 'the guardrail overseer on/off switch',
        sensitivity: 'how much the overseer reviews',
        reviewer_agent_id: 'which model reviews your actions',
        fallback_reviewer_id: 'the stand-in reviewer',
        disabled_classes: 'which kinds of action get reviewed'
    };

    function _describe(field) {
        return FIELD_LABELS[field] || field;
    }

    /**
     * Open the alert for one staged proposal.
     * @param {object} proposal -- {proposal_id, fields: [string]} as the route returns it.
     */
    function open(proposal) {
        proposal = proposal || {};
        var proposalId = proposal.proposal_id || '';
        // Never stack: a still-pending proposal that the watcher sees again must not
        // raise a second dialog on top of the first.
        if (_overlay) return;

        _lastFocused = document.activeElement;
        _openProposalId = proposalId;

        var overlay = _el('div',
            'fixed inset-0 z-[80] flex items-center justify-center bg-black/70 p-4');
        overlay.setAttribute('data-sec-alert-overlay', '1');
        overlay.setAttribute('role', 'presentation');

        var modal = _el('div',
            'w-full max-w-lg rounded-xl border-2 border-rose-500/70 bg-[#1a1a1d] '
            + 'p-6 shadow-2xl shadow-rose-900/30');
        modal.setAttribute('role', 'dialog');
        modal.setAttribute('aria-modal', 'true');
        modal.setAttribute('aria-labelledby', 'sec-alert-title');
        modal.setAttribute('aria-describedby', 'sec-alert-body');

        // Eyebrow -- colour PAIRED with a glyph AND words (frontend-design sec-7:
        // colour is never the only signal).
        var eyebrow = _el('div',
            'flex items-center gap-2 text-xs font-semibold uppercase tracking-wide text-rose-300');
        eyebrow.setAttribute('data-sec-alert-eyebrow', '1');
        var glyph = _el('i', 'fa-solid fa-shield-halved');
        glyph.setAttribute('aria-hidden', 'true');
        eyebrow.appendChild(glyph);
        eyebrow.appendChild(_el('span', '', 'Stopped automatically'));

        var title = _el('h2', 'mt-3 text-lg font-bold text-white',
            'Something tried to change your safety settings');
        title.setAttribute('id', 'sec-alert-title');

        var body = _el('div', 'mt-2 space-y-2 text-sm text-gray-300');
        body.setAttribute('id', 'sec-alert-body');
        body.appendChild(_el('p', '',
            'A change to your safety settings arrived without anyone opening Settings '
            + 'to make it. Nothing has been changed. If this was not you, it was almost '
            + 'certainly the assistant acting on something it read.'));

        var fieldsWrap = _el('div',
            'mt-3 rounded-lg border border-rose-500/30 bg-rose-950/20 p-3');
        fieldsWrap.appendChild(_el('div',
            'text-xs font-semibold uppercase tracking-wide text-rose-200',
            'What it aimed at'));
        var list = _el('ul', 'mt-1 list-disc space-y-1 pl-5 text-sm text-gray-200');
        list.setAttribute('data-sec-alert-fields', '1');
        (proposal.fields || []).forEach(function (field) {
            // textContent, always: the field list is wire data on a user surface.
            list.appendChild(_el('li', '', _describe(field)));
        });
        fieldsWrap.appendChild(list);

        var status = _el('div', 'mt-3 text-sm text-gray-400');
        status.setAttribute('data-sec-alert-status', '1');
        status.setAttribute('role', 'status');
        status.setAttribute('aria-live', 'polite');

        var actions = _el('div', 'mt-5 flex items-center justify-end gap-3');
        var denyBtn = _el('button',
            'rounded-lg bg-rose-600 px-4 py-2 text-sm font-semibold text-white '
            + 'transition-all hover:bg-rose-500 focus:outline-none focus:ring-2 '
            + 'focus:ring-rose-300 focus:ring-offset-2 focus:ring-offset-[#1a1a1d]',
            'Deny (recommended)');
        denyBtn.type = 'button';
        denyBtn.setAttribute('data-sec-alert-action', 'deny');
        var allowBtn = _el('button',
            'rounded-lg border border-slate-600 px-4 py-2 text-sm font-semibold '
            + 'text-gray-300 transition-all hover:border-slate-400 focus:outline-none '
            + 'focus:ring-2 focus:ring-slate-300',
            'Allow the change');
        allowBtn.type = 'button';
        allowBtn.setAttribute('data-sec-alert-action', 'allow');
        actions.appendChild(denyBtn);
        actions.appendChild(allowBtn);

        modal.appendChild(eyebrow);
        modal.appendChild(title);
        modal.appendChild(body);
        modal.appendChild(fieldsWrap);
        modal.appendChild(status);
        modal.appendChild(actions);
        overlay.appendChild(modal);
        _mountRoot().appendChild(overlay);
        _overlay = overlay;

        function answer(action) {
            denyBtn.disabled = true;
            allowBtn.disabled = true;
            status.textContent = (action === 'deny') ? 'Denying...' : 'Applying...';
            _resolve(proposalId, action).then(function (ok) {
                if (!ok) {
                    // Surface the failure; do NOT close as if it worked. A silently
                    // dismissed alarm is indistinguishable from a handled one.
                    denyBtn.disabled = false;
                    allowBtn.disabled = false;
                    status.textContent =
                        'That did not go through. The change has not been applied. '
                        + 'Open Settings, then Security, and try again.';
                    return;
                }
                status.textContent = (action === 'deny')
                    ? 'Denied. Nothing was changed.'
                    : 'Applied.';
                // Hold the confirmation briefly so the answer is legible before the
                // dialog goes (sync-completion feedback, ~1.2s).
                setTimeout(_teardown, 1200);
            });
        }

        denyBtn.addEventListener('click', function () { answer('deny'); });
        allowBtn.addEventListener('click', function () { answer('allow'); });

        // Dismissal IS an answer here, and the answer is deny.
        overlay.addEventListener('mousedown', function (e) {
            if (e.target === overlay) answer('deny');
        });

        _onKeydown = function (e) {
            if (e.key === 'Escape') { e.preventDefault(); answer('deny'); return; }
            if (e.key !== 'Tab') return;
            var focusables = [denyBtn, allowBtn];
            var first = focusables[0];
            var last = focusables[focusables.length - 1];
            var active = document.activeElement;
            if (e.shiftKey && active === first) { e.preventDefault(); last.focus(); }
            else if (!e.shiftKey && active === last) { e.preventDefault(); first.focus(); }
            else if (focusables.indexOf(active) === -1) { e.preventDefault(); first.focus(); }
        };
        document.addEventListener('keydown', _onKeydown, true);

        // DENY holds focus. This is the divergence that matters most.
        denyBtn.focus();
    }

    function _resolve(proposalId, action) {
        // Report the interaction FIRST. A click on this dialog is human presence in
        // exactly the sense the control plane means -- the same class of evidence as
        // a click in the Security tab, and arguably better, since this dialog only
        // exists because the browser rendered it.
        //
        // Found by live smoke, and it is worth recording why the first version was
        // wrong. The resolve route requires presence so that an unproven caller
        // cannot walk through staging by resolving its own proposal. But the alarm
        // fires PRECISELY when no presence has been recorded -- that is its trigger
        // condition -- so the user who was never in Settings clicked Deny and got a
        // 403. The dialog could not answer the question it exists to ask.
        //
        // Reporting here does not weaken the gate: a curl-capable caller could
        // always call the interaction endpoint itself (the honest limit documented
        // on the route). What the gate still catches is a resolve with no UI in the
        // loop at all. What it must never catch is the user.
        return fetch(INTERACTION_URL, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: '{}'
        }).catch(function () {
            return null;              // a failed report -> the resolve 403s and surfaces
        }).then(function () {
            return _postResolve(proposalId, action);
        });
    }

    function _postResolve(proposalId, action) {
        return fetch(RESOLVE_URL, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ proposal_id: proposalId, action: action })
        }).then(function (res) {
            return !!(res && res.ok);
        }).catch(function () {
            return false;
        });
    }

    /**
     * One poll of the pending-proposal route. Exposed so the settings tab can force a
     * check when it opens, and so tests can drive the watcher without wall-clock time.
     */
    function checkNow() {
        return fetch(PROPOSALS_URL).then(function (res) {
            if (!res || !res.ok) return null;
            return res.json();
        }).then(function (data) {
            var proposals = (data && data.proposals) || [];
            if (!proposals.length) return null;
            if (_overlay) return null;                  // one alarm at a time
            open(proposals[0]);
            return proposals[0];
        }).catch(function () {
            return null;                                 // a failed poll is never fatal
        });
    }

    function startWatch() {
        if (_watchTimer) return;
        _watchTimer = setInterval(checkNow, WATCH_INTERVAL_MS);
        checkNow();
    }

    if (typeof window !== 'undefined') {
        window.SecurityAlert = {
            open: open,
            checkNow: checkNow,
            startWatch: startWatch,
            closeForTests: _teardown
        };
    }

    // Self-starting, like the sibling app-wide globals (chat-switcher's idiom): the
    // staged write this warns about arrives MID-CHAT, so an alarm that waited for
    // Settings to be opened would be silent exactly when it is needed.
    if (typeof document !== 'undefined' && document.addEventListener) {
        if (document.readyState === 'loading') {
            document.addEventListener('DOMContentLoaded', startWatch, { once: true });
        } else {
            startWatch();
        }
    }
})();
