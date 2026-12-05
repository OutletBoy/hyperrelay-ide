/*
 * Shared per-message action row -- Copy, (Play slot), Fork, Revert, More.
 * Both desktop and phone render this from window.MessageActions.rowActionsFor.
 * PF-7 addendum decisions 4-7.
 */
(function () {
    'use strict';

    var ICONS = {
        copy: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="8" y="8" width="11" height="11" rx="2"/><path d="M5 15V6a2 2 0 0 1 2-2h9"/></svg>',
        check: '<svg viewBox="0 0 24 24" aria-hidden="true"><polyline points="20 6 9 17 4 12"/></svg>',
        cross: '<svg viewBox="0 0 24 24" aria-hidden="true"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>',
        fork: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="6" cy="6" r="2"/><circle cx="6" cy="18" r="2"/><circle cx="18" cy="12" r="2"/><path d="M8 7c4 0 4 4 8 4"/><path d="M8 17c4 0 4-4 8-4"/></svg>',
        revert: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 14l-4-4 4-4"/><path d="M5 10h8a6 6 0 1 1 0 12H9"/></svg>',
        more: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="6" cy="12" r="1.6"/><circle cx="12" cy="12" r="1.6"/><circle cx="18" cy="12" r="1.6"/></svg>',
        play: '<svg viewBox="0 0 24 24" aria-hidden="true"><polygon points="8,5 19,12 8,19"/></svg>',
        stop: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="6" y="6" width="12" height="12" rx="1"/></svg>'
    };
    var SUCCESS_DURATION = 1200;

    function iconHtml(id, def) {
        var key = (def && def.icon) || id;
        return ICONS[key] || ICONS.more;
    }

    function announce(row, text) {
        var region = row.querySelector('.hr-msg-actions-announce');
        if (!region) {
            region = document.createElement('span');
            region.className = 'hr-msg-actions-announce';
            region.setAttribute('aria-live', 'polite');
            region.setAttribute('aria-atomic', 'true');
            row.appendChild(region);
        }
        region.textContent = '';
        setTimeout(function () { region.textContent = text; }, 50);
    }

    function flash(btn, row, message, ok, original) {
        btn.setAttribute('data-state', ok ? 'success' : 'error');
        btn.innerHTML = ok ? ICONS.check : ICONS.cross;
        announce(row, message);
        if (!ok) console.warn('[message-actions]', message);
        setTimeout(function () {
            btn.removeAttribute('data-state');
            btn.innerHTML = original;
        }, SUCCESS_DURATION);
    }

    function isPhone() {
        return !!(document.body && document.body.getAttribute('data-shell') === 'phone');
    }

    function runAction(id, def, turn, btn, row) {
        if (def.action === 'stop') {
            if (typeof window.stopGeneration === 'function') window.stopGeneration();
            return;
        }
        if (def.action === 'copy') {
            var original = iconHtml(id, def);
            var copyFn = window.HoverTray && window.HoverTray.copyTurn;
            if (typeof copyFn !== 'function') {
                flash(btn, row, 'Copy failed.', false, original);
                return;
            }
            Promise.resolve(copyFn(turn)).then(
                function () { flash(btn, row, 'Copied to clipboard.', true, original); },
                function () { flash(btn, row, 'Copy failed.', false, original); }
            );
            return;
        }
        if (def.action === 'more') {
            if (isPhone() && window.PhoneMessageActions && typeof window.PhoneMessageActions.openSheet === 'function') {
                window.PhoneMessageActions.openSheet(turn);
            } else if (window.KebabMenu && typeof window.KebabMenu.open === 'function') {
                window.KebabMenu.open(btn, turn);
            }
            return;
        }
        if (typeof def.handler === 'function') {
            def.handler(turn, btn);
            return;
        }
        if (window.KebabMenu && typeof window.KebabMenu.activate === 'function') {
            var action = def.action;
            if (id === 'revert' && window.MessageActions
                && typeof window.MessageActions.rowRevertActionFor === 'function') {
                action = window.MessageActions.rowRevertActionFor(turn) || action;
            }
            window.KebabMenu.activate(action, turn);
        }
    }

    function makeButton(id, def, turn, row) {
        var btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'hr-msg-action';
        btn.setAttribute('data-action', def.action);
        btn.setAttribute('aria-label', def.label);
        btn.setAttribute('title', def.disabled ? (def.disabledTitle || def.label) : def.label);
        if (def.kind === 'destructive' || def.tone === 'destructive') {
            btn.setAttribute('data-tone', 'destructive');
        }
        if (def.disabled) {
            btn.disabled = true;
            btn.setAttribute('disabled', 'true');
        }
        btn.innerHTML = iconHtml(id, def);
        if (id === 'revert' && window.MessageActions
            && typeof window.MessageActions.rowRevertActionFor === 'function'
            && window.MessageActions.rowRevertActionFor(turn) === 'og_revert') {
            btn.setAttribute('aria-label', 'Rewind to before this reply');
            btn.setAttribute('title', 'Rewind to before this reply');
        } else if (id === 'fork' && window.MessageActions
            && typeof window.MessageActions.kebabItemsFor === 'function') {
            var kebab = window.MessageActions.kebabItemsFor(turn) || [];
            if (kebab.indexOf('fork_from_here') !== -1) {
                btn.setAttribute('aria-label', 'Fork from here');
                btn.setAttribute('title', 'Fork from here');
            }
        }
        btn.addEventListener('click', function (event) {
            event.stopPropagation();
            runAction(id, def, turn, btn, row);
        });
        return btn;
    }

    // The row must be IDEMPOTENT: boot() observes #chat-history for childList
    // changes and re-scans, and a remove-then-append of the row is itself such
    // a change. Rebuilding unconditionally made every scan schedule the next
    // (measured 2026-09-18: 3,172 mutations/s on an idle chat, the row node
    // replaced every frame, so a real mousedown/mouseup never met the same
    // button and no click ever fired). Keep the row when its action set is
    // unchanged; only a different set rebuilds it.
    function rowActionSet(row) {
        return Array.prototype.map.call(row.querySelectorAll('.hr-msg-action'), function (b) {
            return b.getAttribute('data-action') || '';
        });
    }

    // Another module may insert transient controls into the row (the speech
    // module adds its own pause and stop buttons while it speaks, LA report 2026-09-18
    // ~5:1x PM). Those must survive a scan, so the row is "unchanged" when
    // the registry's wanted actions appear IN ORDER as a subsequence of what
    // is there, extras allowed. Only a missing or reordered registry action
    // rebuilds the row.
    function rowCoversWanted(existingList, wantedList) {
        var i = 0;
        for (var j = 0; j < existingList.length && i < wantedList.length; j++) {
            if (existingList[j] === wantedList[i]) i++;
        }
        return i === wantedList.length;
    }

    function wantedActionSet(actions) {
        return actions.map(function (id) {
            var def = window.MessageActions.ROW_DEFS[id];
            return def ? def.action : '';
        }).filter(Boolean);
    }

    function isLiveStreaming(turn) {
        if (!turn || !turn.querySelector) return false;
        if (turn.querySelector('.streaming-cursor')) return true;
        if (turn.querySelector('.streaming-meta') || turn.querySelector('.streaming-wave')) return true;
        return false;
    }

    function clearStaleStreamingFlag(turn) {
        if (isLiveStreaming(turn) || !turn.querySelectorAll) return;
        var marked = turn.querySelectorAll('[data-streaming="true"]');
        for (var i = 0; i < marked.length; i++) {
            if (marked[i].removeAttribute) marked[i].removeAttribute('data-streaming');
        }
    }

    function mountTurn(turn) {
        if (!turn || !turn.classList || !turn.classList.contains('chat-turn')) return;
        clearStaleStreamingFlag(turn);
        var existing = turn.querySelector('.hr-msg-actions');
        var actions = (window.MessageActions && window.MessageActions.rowActionsFor)
            ? window.MessageActions.rowActionsFor(turn)
            : [];
        if (existing && actions.length && rowCoversWanted(rowActionSet(existing), wantedActionSet(actions))) return;
        if (existing) existing.remove();
        if (!actions.length) return;
        var row = document.createElement('div');
        row.className = 'hr-msg-actions';
        row.setAttribute('role', 'toolbar');
        row.setAttribute('aria-label', 'Message actions');
        actions.forEach(function (id) {
            var def = window.MessageActions.ROW_DEFS[id];
            if (!def) return;
            row.appendChild(makeButton(id, def, turn, row));
        });
        var body = turn.querySelector('.chat-body');
        if (body && body.parentNode === turn) {
            if (body.nextSibling) turn.insertBefore(row, body.nextSibling);
            else turn.appendChild(row);
        } else {
            turn.appendChild(row);
        }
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

    var pressTimer = null;
    var pressTurn = null;
    function clearPress() {
        if (pressTimer) {
            clearTimeout(pressTimer);
            pressTimer = null;
        }
        pressTurn = null;
    }

    function bindLongPress(root) {
        root.addEventListener('pointerdown', function (event) {
            if (!isPhone()) return;
            var turn = event.target && event.target.closest && event.target.closest('.chat-turn');
            if (!turn || event.pointerType === 'mouse') return;
            if (event.target.closest && event.target.closest('.hr-msg-action')) return;
            clearPress();
            pressTurn = turn;
            pressTimer = setTimeout(function () {
                var held = pressTurn;
                clearPress();
                if (held && window.PhoneMessageActions && typeof window.PhoneMessageActions.openSheet === 'function') {
                    window.PhoneMessageActions.openSheet(held);
                }
            }, 500);
        });
        root.addEventListener('pointerup', clearPress);
        root.addEventListener('pointercancel', clearPress);
        root.addEventListener('pointermove', function (event) {
            if (!pressTimer) return;
            if (Math.abs(event.movementX) + Math.abs(event.movementY) > 8) clearPress();
        });
        root.addEventListener('contextmenu', function (event) {
            if (!isPhone()) return;
            var turn = event.target && event.target.closest && event.target.closest('.chat-turn');
            if (!turn) return;
            event.preventDefault();
            if (window.PhoneMessageActions && typeof window.PhoneMessageActions.openSheet === 'function') {
                window.PhoneMessageActions.openSheet(turn);
            }
        });
    }

    function boot() {
        scan();
        var root = document.getElementById('chat-history');
        if (root) {
            if (typeof MutationObserver === 'function') {
                new MutationObserver(schedule).observe(root, { childList: true, subtree: true });
            }
            bindLongPress(root);
        }
        if (window.PhoneShell && typeof window.PhoneShell.onChange === 'function') {
            window.PhoneShell.onChange(schedule);
        }
    }

    if (window.MessageActions) {
        window.MessageActions.mountTurn = mountTurn;
        window.MessageActions.scan = scan;
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', boot);
    } else {
        boot();
    }
})();
