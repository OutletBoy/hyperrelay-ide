/*
 * approval-pinned.js -- the approval buttons, where the thumb already is.
 *
 * Plan: docs/PLANS/away-from-home/
 *       2026-09-15-phonelayout-the-ide-knows-it-is-on-a-phone-and-lays-itself-out-for-a-thumb.md
 *       decision 3: "Approvals are never scrolled away. The pinned approval
 *       region is the one new component: it mirrors the newest pending
 *       approval card's controls; acting on it acts on the card."
 *
 * >>> IT FORWARDS THE CLICK. IT DOES NOT RE-IMPLEMENT THE DECISION. <<<
 *
 * This is the whole design and the reason the file is short. A mirrored
 * button here does exactly one thing: call .click() on the REAL button inside
 * the real approval card. It never calls the approve endpoint, never builds a
 * request body, never decides what "yes" means, and never learns a session id.
 *
 * That is deliberate. The card's own handler closes over the "Remember: this
 * session / for project" choice the person made, over the steering text, over
 * the tool-use id and over the card's loading and expired states. A second
 * implementation out here would have to copy all of that and would be wrong
 * the first time any of it changed -- on the one surface in this IDE where
 * being wrong means an action the person did not agree to. Forwarding the
 * click is the only wiring that cannot drift.
 *
 * The labels are copied off the real buttons too, as text, for the same
 * reason: whatever the card calls its buttons this week, the bottom of the
 * screen calls them the same thing.
 */

(function () {
    'use strict';

    /* A card is PENDING while it still has its action buttons. The card
     * replaces the whole actions row with a status line the moment it starts
     * resolving (_racSetState in rebuild-approval-card.js), so "has buttons"
     * and "is still waiting for an answer" are the same question. */
    var CARD = '.rac-card';
    var ACTION_BTN = '.rac-actions .rac-btn';

    var host = null;
    var observer = null;
    var boundCardId = '';
    var renderedSignature = '';
    var frame = 0;

    function el(tag, props, kids) {
        var node = document.createElement(tag);
        Object.keys(props || {}).forEach(function (key) {
            if (key === 'class') { node.className = props[key]; return; }
            if (key === 'text') { node.textContent = props[key]; return; }
            node.setAttribute(key, props[key]);
        });
        (kids || []).forEach(function (kid) { if (kid) { node.appendChild(kid); } });
        return node;
    }

    function pendingCards() {
        var out = [];
        var thread = document.getElementById('chat-history');
        if (!thread) { return out; }
        var cards = thread.querySelectorAll(CARD);
        for (var i = 0; i < cards.length; i++) {
            if (cards[i].querySelector(ACTION_BTN)) { out.push(cards[i]); }
        }
        return out;
    }

    function ensureHost() {
        if (host && host.isConnected) { return host; }
        host = document.getElementById('hr-pinned-approval');
        if (!host) {
            host = el('section', {
                id: 'hr-pinned-approval',
                role: 'group',
                'aria-label': 'Approval waiting'
            });
            document.body.appendChild(host);
        }
        return host;
    }

    /* The mirrored card wears a marker so the stylesheet can take its own
     * buttons off screen -- one live set of approval buttons, never two.
     * Cleared off every other card on every render, because a card that keeps
     * the marker after the region moved on would have no buttons anywhere. */
    function markMirrored(card) {
        var all = document.querySelectorAll(CARD + '[data-pin-mirrored="1"]');
        for (var i = 0; i < all.length; i++) {
            if (all[i] !== card) { all[i].removeAttribute('data-pin-mirrored'); }
        }
        if (card) { card.setAttribute('data-pin-mirrored', '1'); }
    }

    function hide() {
        boundCardId = '';
        renderedSignature = '';
        markMirrored(null);
        var node = document.getElementById('hr-pinned-approval');
        if (node) {
            node.classList.remove('is-showing');
            node.textContent = '';
        }
    }

    function toolNameOf(card) {
        var name = card.querySelector('.rac-tool-name');
        return name ? (name.textContent || '').trim() : '';
    }

    /* Tapping a mirrored button presses the real one. Nothing else. */
    function mirror(realButton) {
        var role = 'other';
        if (realButton.classList.contains('rac-btn-yes')) { role = 'yes'; }
        else if (realButton.classList.contains('rac-btn-no')) { role = 'no'; }
        else if (realButton.classList.contains('rac-btn-rec')) { role = 'rec'; }

        var copy = el('button', {
            type: 'button',
            class: 'hr-pin-btn',
            'data-pin-role': role
        });
        copy.textContent = (realButton.textContent || '').trim();
        copy.addEventListener('click', function () {
            /* If the real control has gone -- the card resolved from another
             * device, or expired -- press nothing and re-read the world. */
            if (!realButton.isConnected) { render(); return; }
            realButton.click();
            /* "Deny with instructions" opens a text field INSIDE the card, so
             * that one has to take the person to the card. The other answers
             * are complete at the tap. */
            if (role === 'other') {
                if (window.PhoneShell && typeof window.PhoneShell.show === 'function') {
                    window.PhoneShell.show('chat');
                }
                var card = realButton.closest(CARD);
                if (card && typeof card.scrollIntoView === 'function') {
                    card.scrollIntoView({ block: 'center' });
                }
            }
            /* The card removes itself on success and the observer will catch
             * it; this is just the fast path so the bottom of the screen does
             * not sit on a stale question while the request is in flight. */
            setTimeout(render, 0);
        });
        return copy;
    }

    function render() {
        if (!window.PhoneShell || !window.PhoneShell.isPhone()) { hide(); return; }

        var cards = pendingCards();
        if (!cards.length) { hide(); return; }

        /* The NEWEST is the one on screen: it is the one the agent is waiting
         * on right now, and the one furthest down a thread the person has
         * probably not scrolled to. */
        var card = cards[cards.length - 1];
        var buttons = card.querySelectorAll(ACTION_BTN);
        if (!buttons.length) { hide(); return; }

        /* Nothing that matters has changed -- same card, same number waiting,
         * same buttons on it. Rebuilding anyway would blow away a button the
         * thumb is mid-tap on, every time a streaming token lands. */
        /* The labels too: a card that turns "Keep planning" into "Send" is re-read. */
        var labels = '';
        for (var b = 0; b < buttons.length; b++) { labels += '|' + (buttons[b].textContent || '').trim(); }
        var signature = (card.id || '') + '|' + cards.length + '|' + buttons.length + labels;
        var node = ensureHost();
        if (signature === renderedSignature && node.classList.contains('is-showing')) {
            return;
        }
        renderedSignature = signature;
        node.textContent = '';

        var head = el('div', { class: 'hr-pin-head' }, [
            el('i', { class: 'fa-solid fa-shield-halved', 'aria-hidden': 'true' }),
            el('span', { text: card.getAttribute('data-pin-title') || 'Approval needed' }),
            el('span', { class: 'hr-pin-tool', text: toolNameOf(card) })
        ]);
        /* Two waiting: say so, and say which one this is (plan edge case 2).
         * A count with no explanation reads as a badge; this reads as a fact. */
        if (cards.length > 1) {
            head.appendChild(el('span', {
                class: 'hr-pin-count',
                text: cards.length + ' waiting'
            }));
        }
        node.appendChild(head);

        /* Row one is the two fast answers. Anything the card offers beyond
         * them goes on a second row rather than being dropped -- the bottom of
         * the screen offers every answer the card offers. */
        var rowOne = el('div', { class: 'hr-pin-actions' });
        var rowTwo = el('div', { class: 'hr-pin-actions' });
        for (var i = 0; i < buttons.length; i++) {
            (i < 2 ? rowOne : rowTwo).appendChild(mirror(buttons[i]));
        }
        node.appendChild(rowOne);
        if (rowTwo.childNodes.length) {
            rowTwo.style.marginTop = '8px';
            node.appendChild(rowTwo);
        }

        boundCardId = card.id || '';
        markMirrored(card);
        node.classList.add('is-showing');
    }

    /* The chat thread mutates on every streaming token. One render per frame
     * at most, and render() itself is a no-op when nothing it shows has
     * changed. */
    function scheduleRender() {
        if (frame) { return; }
        frame = requestAnimationFrame(function () { frame = 0; render(); });
    }

    function watch() {
        var thread = document.getElementById('chat-history');
        if (!thread || observer) { return; }
        observer = new MutationObserver(scheduleRender);
        observer.observe(thread, { childList: true, subtree: true });
    }

    window.PinnedApproval = {
        refresh: render,
        /* what the region is currently mirroring, for the tests and for
         * anyone debugging a mis-wire */
        boundCard: function () { return boundCardId; },
        pendingCount: function () { return pendingCards().length; }
    };

    function boot() {
        watch();
        if (window.PhoneShell && typeof window.PhoneShell.onChange === 'function') {
            window.PhoneShell.onChange(render);
        }
        render();
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', boot);
    } else {
        boot();
    }
})();
