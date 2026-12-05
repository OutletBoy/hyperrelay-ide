/*
 * PF-7 phonelayout-actions -- bottom action sheet for overflow.
 *
 * Decision 6: the shared message-actions row is the always-visible surface.
 * More / long-press open this sheet. Copy and Revert still dispatch through
 * HoverTray.copyTurn and KebabMenu.activate -- there is no second confirmation
 * path.
 */
(function () {
    'use strict';

    var openTurn = null;

    function sheetItemsFor(turn) {
        return window.MessageActions.sheetItemsFor(turn);
    }

    function mountTurn(turn) {
        // The shared .hr-msg-actions row replaced the corner "..." button.
        return;
    }

    function scan() {
        var root = document.getElementById('chat-history');
        if (!root) return;
        root.querySelectorAll('.chat-turn').forEach(mountTurn);
    }

    var pending = null;
    function schedule() {
        if (pending) return;
        pending = (typeof requestAnimationFrame === 'function')
            ? requestAnimationFrame(function () { pending = null; scan(); })
            : setTimeout(function () { pending = null; scan(); }, 0);
    }

    function ensureSheet() {
        if (document.getElementById('hr-msg-action-sheet')) return;
        var scrim = document.createElement('div');
        scrim.id = 'hr-msg-action-scrim';
        scrim.setAttribute('aria-hidden', 'true');
        scrim.addEventListener('click', closeSheet);
        var sheet = document.createElement('div');
        sheet.id = 'hr-msg-action-sheet';
        sheet.setAttribute('role', 'dialog');
        sheet.setAttribute('aria-modal', 'true');
        sheet.setAttribute('aria-labelledby', 'hr-msg-sheet-title');
        var handle = document.createElement('div');
        handle.id = 'hr-msg-sheet-handle';
        handle.setAttribute('aria-hidden', 'true');
        var title = document.createElement('h2');
        title.id = 'hr-msg-sheet-title';
        title.textContent = 'Message actions';
        var body = document.createElement('div');
        body.id = 'hr-msg-sheet-body';
        sheet.appendChild(handle);
        sheet.appendChild(title);
        sheet.appendChild(body);
        document.body.appendChild(scrim);
        document.body.appendChild(sheet);
    }

    function runAction(action, turn) {
        closeSheet();
        if (action === 'copy') {
            if (window.HoverTray && typeof window.HoverTray.copyTurn === 'function') {
                window.HoverTray.copyTurn(turn);
            }
            return;
        }
        if (action === 'regenerate') {
            var msgId = turn.getAttribute('data-msg-id');
            if (typeof window.regenerateMessage === 'function') {
                window.regenerateMessage(msgId);
            }
            return;
        }
        var def = window.MessageActions && window.MessageActions.ROW_DEFS
            && window.MessageActions.ROW_DEFS[action];
        if (def && typeof def.handler === 'function') {
            def.handler(turn);
            return;
        }
        if (window.KebabMenu && typeof window.KebabMenu.activate === 'function') {
            window.KebabMenu.activate(action, turn);
        }
    }

    function openSheet(turn) {
        if (!turn) return;
        ensureSheet();
        var body = document.getElementById('hr-msg-sheet-body');
        body.textContent = '';
        sheetItemsFor(turn).forEach(function (item) {
            var btn = document.createElement('button');
            btn.type = 'button';
            btn.className = 'hr-msg-sheet-item';
            btn.setAttribute('data-action', item.action);
            if (item.tone) btn.setAttribute('data-tone', item.tone);
            btn.textContent = item.label;
            btn.addEventListener('click', function (event) {
                event.stopPropagation();
                runAction(item.action, turn);
            });
            body.appendChild(btn);
        });
        document.getElementById('hr-msg-action-scrim').setAttribute('data-open', 'true');
        document.getElementById('hr-msg-action-sheet').setAttribute('data-open', 'true');
        openTurn = turn;
        var first = body.querySelector('.hr-msg-sheet-item');
        if (first) first.focus();
    }

    function closeSheet() {
        var scrim = document.getElementById('hr-msg-action-scrim');
        var sheet = document.getElementById('hr-msg-action-sheet');
        if (scrim) scrim.removeAttribute('data-open');
        if (sheet) sheet.removeAttribute('data-open');
        openTurn = null;
    }

    function boot() {
        ensureSheet();
        scan();
        var root = document.getElementById('chat-history');
        if (root && typeof MutationObserver === 'function') {
            new MutationObserver(schedule).observe(root, { childList: true, subtree: true });
        }
        if (window.PhoneShell && typeof window.PhoneShell.onChange === 'function') {
            window.PhoneShell.onChange(schedule);
        }
        document.addEventListener('keydown', function (event) {
            if (event.key === 'Escape' && openTurn) closeSheet();
        });
    }

    window.PhoneMessageActions = {
        mountTurn: mountTurn,
        scan: scan,
        sheetItemsFor: sheetItemsFor,
        openSheet: openSheet,
        closeSheet: closeSheet
    };

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', boot);
    } else {
        boot();
    }
})();
