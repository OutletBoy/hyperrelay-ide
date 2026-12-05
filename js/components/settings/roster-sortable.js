/*
 * roster-sortable.js -- moving a model in the roster by mouse, finger, pen or keys.
 *
 * Plan: docs/PLANS/ide-phone/2026-09-26-rosterdrag-dragging-a-model-card-reorders-the-list.md
 *
 * One way to drag for every pointer, the way sortable lists in the big apps
 * work: the card follows the pointer and the other cards slide out of its
 * way, so the person sees where it will land before letting go. The browser's
 * own drag-and-drop is not used: it does not start from a finger on every
 * phone, it cannot show the other cards making room, and it ended in the
 * whole list repainting several seconds after the drop.
 *
 *   - MOUSE or PEN: press the grip and move.
 *   - FINGER: press and hold the grip (a long-press), or press and slide.
 *     The grip is touch-action: none, so the slide is never a scroll.
 *   - BUTTONS: each card's Move up / Move down (persona-b2s), for every pointer
 *     and the keyboard (Tab, then Enter or Space).
 *   - KEYS: with the grip focused, Alt+Up and Alt+Down move the card one place.
 *     Plain arrows do nothing here, so a grip that kept the focus after a
 *     click never moves a model when the person only meant to scroll.
 *
 * Near the top or bottom edge of the scrolling panel the panel scrolls, so a
 * long list can be reordered end to end. Letting go well outside the list,
 * pressing Escape, or letting go where the card started puts it back and
 * saves nothing. Saving is the caller's (roster-cards.js): this module only
 * reports { oldIds, newIds, movedId, how }.
 */
'use strict';

var SLIDE_PX = 6;          /* less than this is a click or a tap, not a move */
var HOLD_MS = 300;         /* a finger held this long lifts the card */
var EDGE_PX = 56;          /* the auto-scroll band at the scroller's edges */
var MAX_STEP_PX = 18;      /* scroll per frame at the very edge */
var OUTSIDE_PX = 72;       /* let go this far outside the list: put it back */

function isCard(node) {
    return !!(node && node.nodeType === 1 && node.hasAttribute('data-roster-card'));
}

function cardId(card) {
    return card ? card.getAttribute('data-roster-card') : null;
}

function allCards(list) {
    return Array.prototype.filter.call(list.children, isCard);
}

function shownCards(list) {
    return allCards(list).filter(function (c) { return !c.hidden; });
}

function idsOf(list) {
    return allCards(list).map(cardId);
}

function scrollerOf(node) {
    var n = node && node.parentElement;
    while (n && n !== document.body && n !== document.documentElement) {
        var s = window.getComputedStyle(n);
        if (/(auto|scroll)/.test(s.overflowY) && n.scrollHeight > n.clientHeight + 1) return n;
        n = n.parentElement;
    }
    return document.scrollingElement || document.documentElement;
}

function edgesOf(scroller) {
    if (scroller === document.scrollingElement || scroller === document.documentElement) {
        return { top: 0, bottom: window.innerHeight };
    }
    var r = scroller.getBoundingClientRect();
    return { top: Math.max(0, r.top), bottom: Math.min(window.innerHeight, r.bottom) };
}

/* Move *card* so that it sits at index *to* among the shown cards. */
function placeAt(list, card, to) {
    var others = shownCards(list).filter(function (c) { return c !== card; });
    if (to < others.length) list.insertBefore(card, others[to]);
    else if (others.length) list.insertBefore(card, others[others.length - 1].nextSibling);
}

/* ---- Move up / Move down (persona-b2s, 2026-12-03) ----------------------
 * Each card's two buttons (roster-cards.js paintMoves) move it one place
 * among ALL the cards, hidden ones under "Show all" included, so the last
 * card shown is never called "at the bottom" while more sit below it. The
 * end buttons stay focusable, dimmed (roster-order.css), and say why. */
var MOVE_TITLE = { up: 'Move up', down: 'Move down' };
var END_TITLE = {
    one: 'Add another model to reorder the list',
    top: 'Already at the top',
    bottom: 'Already at the bottom'
};

function setMove(card, way, end) {
    var b = card.querySelector('[data-card-move="' + way + '"]');
    if (!b) return;
    if (end) {
        b.setAttribute('aria-disabled', 'true');
        b.setAttribute('title', END_TITLE[end]);
    } else {
        b.removeAttribute('aria-disabled');
        b.setAttribute('title', MOVE_TITLE[way]);
    }
}

/* Every card's buttons for its place now. Runs on every change of order. */
function syncMoves(list) {
    var cards = allCards(list);
    var one = cards.length < 2;
    cards.forEach(function (c, i) {
        setMove(c, 'up', one ? 'one' : (i === 0 ? 'top' : ''));
        setMove(c, 'down', one ? 'one' : (i === cards.length - 1 ? 'bottom' : ''));
    });
}

/*
 * deps: { commit(change), onLift(), onSettle(), onEnd(card, way, alone) }
 *   change = { oldIds, newIds, movedId, how: 'drag'|'key'|'button', from, to }
 *   onSettle: a lifted card has come down, moved or not.
 *   onEnd: a Move button pressed at the end of the list (nothing moved).
 */
function bindSortable(list, deps) {
    var press = null;      /* a pointer is down on a grip, not yet lifted */
    var drag = null;       /* a card is lifted */
    var frame = 0;

    function stopAutoScroll() {
        if (frame) window.cancelAnimationFrame(frame);
        frame = 0;
    }

    function clearStyles() {
        allCards(list).forEach(function (c) {
            c.style.transform = '';
            c.style.transition = '';
            c.removeAttribute('data-shift');
            c.removeAttribute('data-dragging');
        });
        list.removeAttribute('data-sorting');
        list.removeAttribute('data-sort-to');
    }

    function listY(clientY) {
        return clientY - list.getBoundingClientRect().top;
    }

    function lift(ev) {
        var card = press.card;
        var shown = shownCards(list);
        var from = shown.indexOf(card);
        if (from < 0) { press = null; return; }
        var top = list.getBoundingClientRect().top;
        var slots = shown.map(function (c) {
            var r = c.getBoundingClientRect();
            return { card: c, top: r.top - top, height: r.height };
        });
        if (deps.onLift) deps.onLift();
        drag = {
            card: card, from: from, to: from, slots: slots,
            /* from where the pointer went DOWN: a card lifted by sliding
             * stays under the finger instead of trailing it by the slide */
            startY: press.listY, lastX: press.lastX, lastY: press.lastY,
            pointerId: press.pointerId, oldIds: idsOf(list)
        };
        press = null;
        list.setAttribute('data-sorting', '1');
        list.setAttribute('data-sort-to', String(from));
        card.setAttribute('data-dragging', '1');
        /* the lifted card follows the pointer at once; the others slide
         * (roster.css, which also honours reduced motion) */
        card.style.transition = 'none';
        if (ev && ev.pointerType === 'touch' && navigator.vibrate) {
            try { navigator.vibrate(10); } catch (e) { /* not every phone */ }
        }
        follow();
    }

    /* Lay the cards out for the pointer's current place. */
    function follow() {
        if (!drag) return;
        var dy = listY(drag.lastY) - drag.startY;
        var moving = drag.slots[drag.from];
        drag.card.style.transform = 'translateY(' + dy + 'px)';
        var centre = moving.top + moving.height / 2 + dy;
        /* it lands in the place of the card whose centre is nearest its own
         * (its own place included): held over the middle of a card, it takes
         * that card's place. Counting only the centres it had passed left a
         * drop dead on a card one place short (nightlyred, 2026-10-09). */
        var to = drag.from;
        var best = Infinity;
        drag.slots.forEach(function (s, i) {
            var gap = Math.abs(s.top + s.height / 2 - centre);
            if (gap < best) { best = gap; to = i; }
        });
        drag.to = to;
        list.setAttribute('data-sort-to', String(to));
        /* the gap a card leaves is its own height plus the space to the next */
        var next = drag.slots[drag.from + 1];
        var prev = drag.slots[drag.from - 1];
        var span = next ? next.top - moving.top : (prev ? moving.top - prev.top : moving.height);
        drag.slots.forEach(function (s, i) {
            if (i === drag.from) return;
            var shift = 0;
            if (drag.from < to && i > drag.from && i <= to) shift = -span;
            if (to < drag.from && i >= to && i < drag.from) shift = span;
            s.card.style.transform = shift ? 'translateY(' + shift + 'px)' : '';
            if (shift) s.card.setAttribute('data-shift', shift < 0 ? 'up' : 'down');
            else s.card.removeAttribute('data-shift');
        });
    }

    function autoScroll() {
        frame = 0;
        if (!drag) return;
        var scroller = scrollerOf(list);
        var edge = edgesOf(scroller);
        var y = drag.lastY;
        var step = 0;
        if (y < edge.top + EDGE_PX) step = -Math.ceil(MAX_STEP_PX * (edge.top + EDGE_PX - y) / EDGE_PX);
        else if (y > edge.bottom - EDGE_PX) step = Math.ceil(MAX_STEP_PX * (y - (edge.bottom - EDGE_PX)) / EDGE_PX);
        step = Math.max(-MAX_STEP_PX, Math.min(MAX_STEP_PX, step));
        if (step) {
            var before = scroller.scrollTop;
            scroller.scrollTop = before + step;
            /* at the end of the list there is nothing left to scroll */
            if (scroller.scrollTop === before) return;
            follow();
            frame = window.requestAnimationFrame(autoScroll);
        }
    }

    function settle() {
        if (deps.onSettle) deps.onSettle();
    }

    function putBack() {
        stopAutoScroll();
        drag = null;
        clearStyles();
        settle();
    }

    function drop(clientX, clientY) {
        var d = drag;
        stopAutoScroll();
        drag = null;
        var connected = d.card.isConnected && list.isConnected;
        var r = list.getBoundingClientRect();
        var outside = clientY < r.top - OUTSIDE_PX || clientY > r.bottom + OUTSIDE_PX ||
            clientX < r.left - OUTSIDE_PX || clientX > r.right + OUTSIDE_PX;
        clearStyles();
        if (connected && !outside && d.to !== d.from) {
            placeAt(list, d.card, d.to);
            deps.commit({ oldIds: d.oldIds, newIds: idsOf(list), movedId: cardId(d.card),
                how: 'drag', from: d.from, to: d.to });
        }
        settle();
    }

    function gripOf(target) {
        var grip = target && target.closest ? target.closest('.hr-roster-grip') : null;
        return grip && list.contains(grip) ? grip : null;
    }

    /* The grip is touch-action: none, and inside a phone sheet that same mark
     * means "drag the sheet" (phone-sheet-controls.js ownsGesture). The grip's
     * gesture is the grip's: its pointer events stop here. */
    list.addEventListener('pointerdown', function (ev) {
        var grip = gripOf(ev.target);
        if (!grip) return;
        ev.stopPropagation();
        if (press || drag) return;
        if (ev.pointerType === 'mouse' && ev.button !== 0) return;
        var card = grip.closest('[data-roster-card]');
        if (!card || shownCards(list).length < 2) return;
        press = { pointerId: ev.pointerId, card: card, grip: grip, x: ev.clientX, y: ev.clientY,
            listY: listY(ev.clientY), lastX: ev.clientX, lastY: ev.clientY, timer: 0 };
        try { grip.setPointerCapture(ev.pointerId); } catch (e) { /* not fatal */ }
        if (ev.pointerType === 'touch') {
            var held = press;
            held.timer = window.setTimeout(function () {
                if (press === held) lift({ pointerType: 'touch' });
            }, HOLD_MS);
        }
        /* no text selection, no focus ring from a mouse press */
        ev.preventDefault();
    });

    list.addEventListener('pointermove', function (ev) {
        if (press && ev.pointerId === press.pointerId) {
            ev.stopPropagation();
            press.lastX = ev.clientX;
            press.lastY = ev.clientY;
            if (Math.abs(ev.clientY - press.y) >= SLIDE_PX || Math.abs(ev.clientX - press.x) >= SLIDE_PX) {
                window.clearTimeout(press.timer);
                lift(ev);
            }
            ev.preventDefault();
            return;
        }
        if (!drag || ev.pointerId !== drag.pointerId) return;
        ev.stopPropagation();
        ev.preventDefault();
        drag.lastX = ev.clientX;
        drag.lastY = ev.clientY;
        follow();
        if (!frame) frame = window.requestAnimationFrame(autoScroll);
    });

    function end(ev, cancelled) {
        if (press && ev.pointerId === press.pointerId) {
            ev.stopPropagation();
            window.clearTimeout(press.timer);
            press = null;
            return;
        }
        if (!drag || ev.pointerId !== drag.pointerId) return;
        ev.stopPropagation();
        if (cancelled) putBack();
        else drop(ev.clientX, ev.clientY);
    }

    list.addEventListener('pointerup', function (ev) { end(ev, false); });
    list.addEventListener('pointercancel', function (ev) { end(ev, true); });
    list.addEventListener('lostpointercapture', function (ev) {
        if (drag && ev.pointerId === drag.pointerId) putBack();
    });

    list.addEventListener('keydown', function (ev) {
        if (ev.key === 'Escape' && drag) {
            ev.preventDefault();
            ev.stopPropagation();
            putBack();
            return;
        }
        if (!ev.altKey || (ev.key !== 'ArrowUp' && ev.key !== 'ArrowDown')) return;
        var grip = gripOf(ev.target);
        if (!grip || drag) return;
        ev.preventDefault();
        var card = grip.closest('[data-roster-card]');
        var shown = shownCards(list);
        var from = shown.indexOf(card);
        var to = from + (ev.key === 'ArrowUp' ? -1 : 1);
        if (from < 0 || to < 0 || to >= shown.length) return;
        var oldIds = idsOf(list);
        placeAt(list, card, to);
        grip.focus();
        deps.commit({ oldIds: oldIds, newIds: idsOf(list), movedId: cardId(card),
            how: 'key', from: from, to: to });
    });

    /* Move up / Move down: click, Enter or Space, or a tap. */
    list.addEventListener('click', function (ev) {
        var b = ev.target && ev.target.closest ? ev.target.closest('[data-card-move]') : null;
        if (!b || !list.contains(b)) return;
        var card = b.closest('[data-roster-card]');
        if (!card || press || drag) return;
        var way = b.getAttribute('data-card-move');
        var cards = allCards(list);
        var from = cards.indexOf(card);
        var to = from + (way === 'up' ? -1 : 1);
        if (from < 0) return;
        if (to < 0 || to >= cards.length) {
            if (deps.onEnd) deps.onEnd(card, way, cards.length < 2);
            return;
        }
        var oldIds = idsOf(list);
        /* the neighbour moves, not this card: a moved node loses the focus */
        var other = cards[to];
        list.insertBefore(other, way === 'up' ? card.nextSibling : card);
        syncMoves(list);
        /* at the end now: the focus goes to the button that can still move it */
        var keep = b.getAttribute('aria-disabled') === 'true'
            ? card.querySelector('[data-card-move="' + (way === 'up' ? 'down' : 'up') + '"]') : b;
        if (keep && document.activeElement !== keep) keep.focus();
        deps.commit({ oldIds: oldIds, newIds: idsOf(list), movedId: cardId(card),
            how: 'button', from: from, to: to });
    });

    /* Every change of order -- a drop, a key, a button, Undo, a failed save
     * put back, another window's order -- resets the end buttons. */
    syncMoves(list);
    if (typeof MutationObserver === 'function') {
        new MutationObserver(function () { syncMoves(list); }).observe(list, { childList: true });
    }

    /* Escape reaches the document when the grip is not focused (a mouse drag). */
    function onDocKey(ev) {
        if (!list.isConnected) { document.removeEventListener('keydown', onDocKey, true); return; }
        if (ev.key === 'Escape' && drag) {
            ev.preventDefault();
            ev.stopPropagation();
            putBack();
        }
    }
    document.addEventListener('keydown', onDocKey, true);

    return {
        busy: function () { return !!(press || drag); },
        cancel: function () { if (press) { window.clearTimeout(press.timer); press = null; } if (drag) putBack(); }
    };
}

/* Put the cards of *list* in the order of *ids*; cards not named keep their
 * order, after the named ones. Returns true when anything moved. */
function applyOrder(list, ids) {
    var before = idsOf(list).join('\n');
    var byId = {};
    allCards(list).forEach(function (c) { byId[cardId(c)] = c; });
    var tail = allCards(list).filter(function (c) { return ids.indexOf(cardId(c)) < 0; });
    var anchor = null;
    ids.concat(tail.map(cardId)).forEach(function (id) {
        var c = byId[id];
        if (!c) return;
        /* a card already in its place is not touched: moving a node takes
         * the keyboard focus off it (and would close a dialog inside it) */
        var want = anchor ? anchor.nextSibling : list.firstChild;
        if (c !== want) list.insertBefore(c, want);
        anchor = c;
    });
    return idsOf(list).join('\n') !== before;
}

export { bindSortable, applyOrder, idsOf };
