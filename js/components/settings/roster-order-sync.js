/*
 * roster-order-sync.js -- saving the model roster's order, and keeping every
 * open window in it.
 *
 * Plan: docs/PLANS/ide-phone/2026-09-26-rosterdrag-dragging-a-model-card-reorders-the-list.md
 *
 * roster-sortable.js moves a card on the screen; this saves the new order in
 * ONE request (POST /api/agents/reorder, server/agent_roster_order.py) and:
 *
 *   - shows "Moved <model>." ("Moved <model> up." for a key or a Move button,
 *     persona-b2s), plus "<model> is first in the chat's model list now."
 *     when the top model changed, with an Undo that puts the old order back;
 *   - says "<model> is already at the top." for a Move button at the end;
 *   - if the save fails, puts the list back as it was and says why;
 *   - tells the rest of the page (the chat's model picker, agent-roster.js)
 *     through the 'hyperrelay:roster_order' event;
 *   - follows orders saved in OTHER windows (the server broadcasts each one):
 *     the last save wins, by the server's sequence number, so a late message
 *     never rolls the list back. While a card is being dragged, or a model's
 *     edit window is open, a new order waits and is applied after -- moving a
 *     card that holds an open dialog would close the dialog under the person.
 */
'use strict';

import { bindSortable, applyOrder, idsOf } from './roster-sortable.js';

var REORDER_URL = '/api/agents/reorder';
var ORDER_EVENT = 'hyperrelay:roster_order';

var current = null;    /* the roster on screen now */
var lastSeq = 0;       /* the newest order this page has shown */
var docBound = false;

async function saveOrder(ids) {
    var resp;
    try {
        resp = await fetch(REORDER_URL, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ order: ids, origin: 'settings' })
        });
    } catch (err) {
        throw new Error('HyperRelay could not be reached');
    }
    var body = null;
    try { body = await resp.json(); } catch (err) { body = null; }
    if (!resp.ok) throw new Error((body && body.error) || ('the server answered ' + resp.status));
    return {
        order: body && Array.isArray(body.order) ? body.order : ids,
        seq: body && typeof body.seq === 'number' ? body.seq : 0
    };
}

function announce(order, seq) {
    if (typeof CustomEvent !== 'function') return;
    document.dispatchEvent(new CustomEvent(ORDER_EVENT,
        { detail: { order: order, seq: seq, origin: 'local' } }));
}

function nameOf(list, id) {
    var card = list.querySelector('[data-roster-card="' + CSS.escape(id) + '"]');
    var name = card && card.querySelector('.hr-roster-row-name');
    return (name && name.textContent) || 'the model';
}

/* A short list shows its first N models until "Show all" (roster-cards.js). */
function fixVisibility(state) {
    var first = state.ctx.showFirst();
    if (!first) return;
    Array.prototype.filter.call(state.list.children, function (c) {
        return c.hasAttribute('data-roster-card');
    }).forEach(function (c, i) {
        c.hidden = i >= first;
        if (i >= first) c.setAttribute('hidden', 'true');
        else c.removeAttribute('hidden');
    });
}

function sameSet(a, b) {
    return a.slice().sort().join('\n') === b.slice().sort().join('\n');
}

function waiting(state) {
    return state.sortable.busy() || state.inflight > 0 || !!state.wrap.querySelector('dialog[open]');
}

function refreshKeepingFocus(state) {
    var active = document.activeElement;
    var card = active && active.closest ? active.closest('[data-roster-card]') : null;
    var keep = card && state.list.contains(card) && active.classList.contains('hr-roster-grip')
        ? card.getAttribute('data-roster-card') : null;
    return Promise.resolve(state.ctx.refresh()).then(function () {
        if (!keep || !current) return;
        var grip = current.list.querySelector('[data-roster-card="' + CSS.escape(keep) + '"] .hr-roster-grip');
        if (grip) grip.focus();
    });
}

/* Show *order* (the newest the server has said). */
function bringTo(state, order, seq) {
    if (seq && seq < lastSeq) return;          /* an older save, arriving late */
    if (seq) lastSeq = seq;
    if (!state.list.isConnected) return;
    if (waiting(state)) { state.pending = { order: order, seq: seq }; return; }
    state.pending = null;
    if (!sameSet(idsOf(state.list), order)) {  /* a model was added or removed */
        refreshKeepingFocus(state);
        return;
    }
    if (applyOrder(state.list, order)) fixVisibility(state);
}

function applyPending(state) {
    if (!state.pending || waiting(state)) return;
    var p = state.pending;
    state.pending = null;
    bringTo(state, p.order, p.seq);
}

/* first: the model now at the top when the move put a different one there.
 * The top model is first in the chat's model picker (roster-order-follow.js);
 * a new chat keeps the model it was on, so the words say only the first. */
function movedText(name, change, first) {
    var text = change.how === 'key' || change.how === 'button'
        ? 'Moved ' + name + (change.to < change.from ? ' up.' : ' down.')
        : 'Moved ' + name + '.';
    if (first) text += ' ' + first + ' is first in the chat\'s model list now.';
    return text;
}

/* A button move can carry a card past the "Show all" fold: the whole list
 * shows, so the card the person is moving never vanishes under it. */
function revealMoved(state, id) {
    fixVisibility(state);
    var card = state.list.querySelector('[data-roster-card="' + CSS.escape(id) + '"]');
    if (!card || !card.hidden) return;
    var all = state.wrap.querySelector('[data-roster-show-all]');
    if (all) all.click();
}

/* The polite line a screen reader reads (and tests read back). */
function sayLine(wrap) {
    var say = document.createElement('p');
    say.className = 'hr-roster-say';
    say.setAttribute('data-roster-say', '1');
    say.setAttribute('role', 'status');
    say.setAttribute('aria-live', 'polite');
    wrap.appendChild(say);
    return function (text) {
        say.textContent = '';
        window.setTimeout(function () { say.textContent = text; }, 30);
    };
}

function bindDocumentOnce() {
    if (docBound || typeof document === 'undefined') return;
    docBound = true;
    /* Orders saved elsewhere (external-stream-handler.js relays the server's
     * broadcast). This page's own saves are shown already. */
    document.addEventListener(ORDER_EVENT, function (ev) {
        var d = ev && ev.detail;
        if (!d || d.origin === 'local' || !Array.isArray(d.order) || !current) return;
        bringTo(current, d.order, typeof d.seq === 'number' ? d.seq : 0);
    });
}

/*
 * ctx: { refresh() -> Promise, closeMenus(), showFirst() -> number (0 = all),
 *        toast(text, { onUndo, tone }) }
 */
function bindRosterOrder(wrap, list, ctx) {
    bindDocumentOnce();
    var state = { wrap: wrap, list: list, ctx: ctx, sortable: null, pending: null,
        saving: Promise.resolve(), inflight: 0 };

    function commit(change) {
        var name = nameOf(list, change.movedId);
        var first = !change.undo && change.newIds[0] !== change.oldIds[0]
            ? nameOf(list, change.newIds[0]) : '';
        if (change.how === 'button') revealMoved(state, change.movedId);
        state.inflight += 1;
        state.saving = state.saving.then(function () {
            return saveOrder(change.newIds);
        }).then(function (saved) {
            state.inflight -= 1;
            announce(saved.order, saved.seq);
            if (!state.inflight) {
                /* this save, unless another window saved after it */
                bringTo(state, saved.order, saved.seq);
                applyPending(state);
            }
            if (change.undo) {
                ctx.toast('Order put back.');
                return;
            }
            ctx.toast(movedText(name, change, first), { onUndo: function () {
                var now = idsOf(list);
                applyOrder(list, change.oldIds);
                fixVisibility(state);
                commit({ oldIds: now, newIds: change.oldIds, movedId: change.movedId,
                    how: change.how, from: change.to, to: change.from, undo: true });
            } });
        }, function (err) {
            state.inflight -= 1;
            applyOrder(list, change.oldIds);
            fixVisibility(state);
            ctx.toast('The new order did not save: ' + err.message + '. The list is back as it was.',
                { tone: 'warn' });
            applyPending(state);
        });
        return state.saving;
    }

    var say = sayLine(wrap);
    state.sortable = bindSortable(list, {
        commit: commit,
        onLift: function () { ctx.closeMenus(); },
        onSettle: function () { applyPending(state); },
        onEnd: function (card, way, alone) {
            var who = nameOf(list, card.getAttribute('data-roster-card'));
            say(alone ? 'Add another model to reorder the list.'
                : who + ' is already at the ' + (way === 'up' ? 'top.' : 'bottom.'));
        }
    });

    /* One model: there is nothing to reorder, and the grip says so. */
    var grips = list.querySelectorAll('.hr-roster-grip');
    if (grips.length < 2) {
        Array.prototype.forEach.call(grips, function (g) {
            g.setAttribute('aria-disabled', 'true');
            g.setAttribute('title', 'Add another model to reorder the list');
        });
    }

    /* A model's edit window closing lets a waiting order in. 'close' does not
     * bubble, so listen on the way down. */
    wrap.addEventListener('close', function () {
        window.setTimeout(function () { applyPending(state); }, 0);
    }, true);

    current = state;
    return state;
}

export { bindRosterOrder, saveOrder, ORDER_EVENT };
