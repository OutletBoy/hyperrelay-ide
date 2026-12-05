/**
 * ChatSteerBubble -- how a message sent while an answer arrives looks.
 *
 * phonesend-3 (docs/PLANS/ide-phone/2026-09-24-phonesend3-type-and-send-while-a-reply-streams.md).
 * Drawing only; chat-steer.js decides what is waiting and talks to the server.
 * A waiting message is the person's own message box with, under it:
 *   - a note saying when the AI reads it: "at its next step, or right after
 *     this reply" (the answering model can take it between steps; if the
 *     reply ends first, the follow-up starts at once) or "right after this
 *     reply" (it cannot take it mid-reply);
 *     "Sending..." until the server has it and has said which;
 *   - a Cancel button (a real <button>: Tab reaches it, Enter or Space
 *     presses it, a screen reader names it), until it is read or handed on;
 *   - "Not cancelled yet" while a Cancel is still trying to reach the server.
 * It also gives cancelled words back to the text box without losing a draft
 * already there.
 *
 * Loaded before chat-steer.js (both imported by stream-controller.js).
 */
(function (root) {
    'use strict';

    var MARKS = {
        steer: 'The AI will read this at its next step, or right after this reply',
        wait: 'The AI will read this right after this reply',
    };
    // Until the server has it, nobody knows yet which of the two is true.
    var SENDING = 'Sending...';
    var CANCEL_LABEL = 'Cancel';
    var CANCEL_NAME = 'Cancel this waiting message';
    var NOT_CANCELLED = 'Not cancelled yet. Trying again...';

    function historyEl() {
        return typeof document === 'undefined' ? null : document.getElementById('chat-history');
    }

    function find(id) {
        var history = historyEl();
        if (!history) return null;
        var nodes = history.querySelectorAll('[data-steer-id]');
        for (var i = 0; i < nodes.length; i++) {
            if (nodes[i].getAttribute('data-steer-id') === id) return nodes[i];
        }
        return null;
    }

    function markText(item) {
        return item.sending ? SENDING : (MARKS[item.mode] || MARKS.wait);
    }

    /** The bubble for *id* ({text, state, mode}); drawn once, at the end. */
    function paint(id, item, onCancel) {
        var history = historyEl();
        if (!history || !item) return null;
        var node = find(id);
        if (node) return node;
        var body;
        if (typeof root.buildTurnShell === 'function') {
            var shell = root.buildTurnShell('user', null, null, false, id);
            node = shell.article;
            body = shell.body;
        } else {
            node = document.createElement('div');
            node.className = 'chat-message user-msg';
            node.setAttribute('data-msg-id', id);
            body = node;
        }
        node.setAttribute('data-steer-id', id);
        var text = document.createElement('div');
        text.className = 'text-sm text-gray-200 leading-relaxed msg-body';
        text.textContent = item.text;
        body.appendChild(text);
        history.appendChild(node);
        // The same box an ordinary message gets; the row goes under it.
        if (typeof root.applyUserBubbleCollapse === 'function') root.applyUserBubbleCollapse(node);
        body.appendChild(buildRow(id, onCancel));
        show(id, item);
        return node;
    }

    function buildRow(id, onCancel) {
        var row = document.createElement('div');
        row.className = 'steer-row';
        row.setAttribute('data-copy-exclude', '');
        var mark = document.createElement('span');
        mark.className = 'steer-mark';
        mark.setAttribute('role', 'status');
        row.appendChild(mark);
        var button = document.createElement('button');
        button.type = 'button';
        button.className = 'steer-cancel';
        button.textContent = CANCEL_LABEL;
        button.setAttribute('aria-label', CANCEL_NAME);
        button.addEventListener('click', function (e) {
            e.preventDefault();
            e.stopPropagation();
            if (typeof onCancel === 'function') onCancel(id);
        });
        row.appendChild(button);
        var retry = document.createElement('span');
        retry.className = 'steer-retry';
        retry.setAttribute('role', 'status');
        retry.hidden = true;
        row.appendChild(retry);
        return row;
    }

    /** Show *item*'s state: waiting (note + Cancel) or read (nothing). */
    function show(id, item) {
        var node = find(id);
        if (!node || !item) return;
        var waiting = item.state === 'pending';
        node.setAttribute('data-steer-state', waiting && item.sending ? 'sending' : item.state);
        node.setAttribute('data-steer-mode', item.mode || 'wait');
        var row = node.querySelector('.steer-row');
        if (row) row.hidden = !waiting;
        var mark = node.querySelector('.steer-mark');
        if (mark) {
            mark.textContent = markText(item);
            mark.hidden = !waiting;
        }
        var button = node.querySelector('.steer-cancel');
        if (button) {
            button.hidden = !waiting;
            button.disabled = !waiting;
        }
        notCancelled(id, waiting && !!item.cancelRetry);
    }

    function notCancelled(id, on) {
        var node = find(id);
        var retry = node && node.querySelector('.steer-retry');
        if (!retry) return;
        retry.textContent = on ? NOT_CANCELLED : '';
        retry.hidden = !on;
    }

    function remove(id) {
        var node = find(id);
        if (node && node.parentNode) node.parentNode.removeChild(node);
    }

    /** True when the history already shows the SAVED message for *id*: a
     *  read message is saved under its own id, so that copy, not this
     *  bubble, shows the words (a history redraw can land before or after
     *  the page hears that it was read). */
    function saved(id) {
        var history = historyEl();
        if (!history) return false;
        var nodes = history.querySelectorAll('[data-msg-id]');
        for (var i = 0; i < nodes.length; i++) {
            if (nodes[i].getAttribute('data-msg-id') === id
                && !nodes[i].hasAttribute('data-steer-id')) return true;
        }
        return false;
    }

    /**
     * Put *words* back in this page's text box, through the box's own
     * function (prependComposerText, js/components/composer-input.js): an
     * empty box takes them; a draft already there (text, pictures, file
     * chips) stays, with the words above it. False when there is no box.
     */
    function wordsBack(words) {
        if (!words || typeof root.prependComposerText !== 'function') return false;
        return root.prependComposerText(words) !== false;
    }

    root.ChatSteerBubble = {
        MARKS: MARKS,
        SENDING: SENDING,
        CANCEL_NAME: CANCEL_NAME,
        NOT_CANCELLED: NOT_CANCELLED,
        find: find,
        paint: paint,
        show: show,
        notCancelled: notCancelled,
        remove: remove,
        saved: saved,
        wordsBack: wordsBack,
    };
}(typeof window !== 'undefined' ? window : globalThis));
