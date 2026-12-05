/*
 * api-key-pool-row.js -- keypool-b2a: one KEY POOL in the API keys list.
 *
 * Plan: docs/PLANS/ide-seats-in-the-loop/2026-10-28-keypool-b2a-pools-on-the-keys-page.md (items 1, 3, 4, 7)
 * Guide: docs/Master-Project-Guide/rebuild/frontend/api-key-pool.md
 *
 * A pool is ONE row of the list ("Work Google -- Key pool, Google AI Studio,
 * 4 keys"), never a single key with Check / Replace. Its name opens it, to
 * its keys in the order they are used: each key's name and preview (never a
 * key), its state chip (api-key-pool-words.js, the word map the chat card
 * shares), "In use now" on the current key, and Move up / Move down, Check
 * now and "..." (Rename, Remove; fix round 1). A key saved with no name is
 * called by its preview, said once. Drag by the grip orders the keys too; the
 * buttons are the keyboard's and the phone's way. Pool actions: Add a key, Rename,
 * Delete; an empty pool says "No keys yet" with Add a key.
 *
 * FRESH FROM WRITES (item 7). The list remembers the newest version of each
 * pool it has shown (env.byId). A write's answer (`pool`, `version`) redraws
 * the row at once; a re-read of GET /api/key-pools, a Check now answer
 * (cached up to 60 s) or any slower answer never puts an OLDER version back.
 * A "pool gone" / "key gone" answer (404) re-reads the list and says the
 * server's sentence in the list's status line.
 */
'use strict';

import { pill } from './settings-status.js';
import { isOpen as settingsDialogOpen } from './settings-dialog.js';
import { stateOf, firstBack, hhmm } from './api-key-pool-words.js';
import { askAddPoolKey, askRenamePool, askRemovePoolKey, askDeletePool, checkPoolKey,
    reorderPool } from './api-key-pool-dialogs.js';

var openIds = {};    // pool id -> true while its keys are shown; kept across re-reads
var notes = {};      // pool id -> the server's note from the last write on it
var results = {};    // pool id + ' ' + member id -> {text, ok} of the last Check now
var serial = 0;
var READY = { kind: '', streak: 0, ready_at: null, hour_wait: false };

function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
}

function icon(name) {
    var i = el('i', name);
    i.setAttribute('aria-hidden', 'true');
    return i;
}

function button(label, attr, className, glyph) {
    var b = el('button', 'hr-set-btn ' + (className || 'hr-set-btn-ghost') + ' hr-pool-btn');
    b.setAttribute('type', 'button');
    b.setAttribute(attr, '1');
    if (glyph) b.appendChild(icon(glyph));
    b.appendChild(el('span', 'hr-pool-btn-text', label));
    return b;
}

function keyCount(n) {
    return n + (n === 1 ? ' key' : ' keys');
}

function memberName(member, index) {
    return member.name || 'Key ' + (index + 1);
}

/* ---- the list's memory: never an older version back ---------------------- */

function makeEnv(opts) {
    return { byId: {}, refresh: opts.refresh, say: opts.say, toast: opts.toast, changed: opts.changed,
        root: opts.root, wake: null };
}

/* GET /api/key-pools as shown: each pool at the newest version seen (a write
 * may have answered after this read started); pools the read no longer has are
 * gone and forgotten. */
function rememberPools(env, pools) {
    var next = {};
    var shown = (pools || []).map(function (p) {
        var had = env.byId[p.id];
        var keep = had && had.version > p.version ? had : p;
        next[p.id] = keep;
        return keep;
    });
    env.byId = next;
    armWake(env);
    return shown;
}

/* A write's pool has no live state: each key keeps the state it was shown
 * with; a new key is ready. */
function withState(pool, before) {
    var old = {};
    ((before && before.members) || []).forEach(function (m) { old[m.id] = m; });
    var out = Object.assign({}, pool, { used_by: pool.used_by || (before && before.used_by) || [] });
    out.members = (pool.members || []).map(function (m) {
        var had = old[m.id];
        return Object.assign({ state: had ? had.state : READY, current: had ? !!had.current : false }, m);
    });
    return out;
}

function focusIn(env, poolId, spec) {
    if (settingsDialogOpen()) return;
    var root = env.root();
    var row = root && root.querySelector('[data-pool-row="' + poolId + '"]');
    if (!row) return;
    var scope = spec && spec.member ? row.querySelector('[data-pool-key="' + spec.member + '"]') : row;
    var attrs = (spec && spec.attrs) || [];
    for (var i = 0; scope && i < attrs.length; i++) {
        var target = scope.querySelector('[' + attrs[i] + ']');
        if (target && !target.disabled) { target.focus(); return; }
    }
    var open = row.querySelector('[data-pool-open]');
    if (open) open.focus();
}

/* Redraw one pool's row from a write's answer -- only when it is not older
 * than what is shown. */
function apply(env, pool, focus) {
    var had = env.byId[pool.id];
    if (had && had.version > pool.version) return false;
    env.byId[pool.id] = withState(pool, had);
    var root = env.root();
    var row = root && root.querySelector('[data-pool-row="' + pool.id + '"]');
    if (row) row.parentNode.replaceChild(paintPoolRow(env.byId[pool.id], env), row);
    if (focus) focusIn(env, pool.id, focus);
    armWake(env);
    return true;
}

function repaint(env, poolId, focus) {
    var pool = env.byId[poolId];
    var root = env.root();
    var row = root && root.querySelector('[data-pool-row="' + poolId + '"]');
    if (pool && row) row.parentNode.replaceChild(paintPoolRow(pool, env), row);
    if (focus) focusIn(env, poolId, focus);
    armWake(env);
}

/* A WAIT THAT HAS PASSED REDRAWS (fix round 2, CQ 3). One timer per list,
 * set for the earliest moment a resting key is back; it repaints the pool
 * rows then, so "waiting until 14:00" turns to "Ready" at 14:00 with no
 * re-read. Every paint sets it again (the old one cleared); a list no longer
 * on the page sets no next one. A row with its "..." menu open or a key being
 * dragged is left alone for a second, so nothing closes under the person. */
var WAKE_SLACK_MS = 250;
var WAKE_MAX_MS = 6 * 3600 * 1000;   // never past the browser's timer limit; a far wait is looked at again

function armWake(env) {
    clearTimeout(env.wake);
    env.wake = null;
    var now = Date.now() / 1000;
    var soonest = null;
    Object.keys(env.byId).forEach(function (id) {
        (env.byId[id].members || []).forEach(function (m) {
            var at = stateOf(m, now).readyAt;
            if (at !== null && (soonest === null || at < soonest)) soonest = at;
        });
    });
    if (soonest === null) return;
    env.wake = setTimeout(function () { wakeUp(env); },
        Math.min(WAKE_MAX_MS, Math.max(0, (soonest - now) * 1000) + WAKE_SLACK_MS));
}

function rowBusy(row) {
    return !!row.querySelector('.is-dragging, [data-pool-key-more][aria-expanded="true"]');
}

function wakeUp(env) {
    env.wake = null;
    var root = env.root();
    if (!root || root.isConnected === false) return;   // the list left the page
    var active = typeof document !== 'undefined' ? document.activeElement : null;
    var spot = poolFocusSpot(active);
    var held = false;
    Object.keys(env.byId).forEach(function (id) {
        var row = root.querySelector('[data-pool-row="' + id + '"]');
        if (!row) return;
        if (rowBusy(row)) { held = true; return; }
        row.parentNode.replaceChild(paintPoolRow(env.byId[id], env), row);
    });
    if (active && active.isConnected === false) restorePoolFocus(env, spot);   // its row was redrawn
    if (held) { env.wake = setTimeout(function () { wakeUp(env); }, 1000); return; }
    armWake(env);
}

/* Every write ends one of three ways: cancelled (focus back where it was),
 * gone (re-read, say why) or made (redraw from the answer). */
function after(env, pool, focus, done) {
    return function (outcome) {
        if (!outcome) { focusIn(env, pool.id, focus); return; }
        if (outcome.gone !== undefined) { env.refresh({ gone: outcome.gone }); return; }
        notes[pool.id] = outcome.answer.note || '';
        done(outcome.answer);
        env.changed();
    };
}

/* ---- the actions -------------------------------------------------------- */

function addKey(env, pool) {
    var focus = { attrs: ['data-pool-add-key'] };
    askAddPoolKey(pool).then(after(env, pool, focus, function (answer) {
        openIds[pool.id] = true;
        apply(env, answer.pool, focus);
        env.toast('Added a key to ' + pool.name + '.');
    }));
}

function renamePool(env, pool) {
    var focus = { attrs: ['data-pool-rename'] };
    askRenamePool(pool).then(after(env, pool, focus, function (answer) {
        apply(env, answer.pool, focus);
        env.toast('Renamed the pool.');
    }));
}

function deletePool(env, pool) {
    var focus = { attrs: ['data-pool-delete'] };
    askDeletePool(env.byId[pool.id] || pool).then(function (outcome) {
        if (!outcome) { focusIn(env, pool.id, focus); return; }
        if (outcome.gone !== undefined) { env.refresh({ gone: outcome.gone }); return; }
        // HyperRelay could not be asked whether a model uses it: said, nothing sent
        if (outcome.failed) { env.say(outcome.failed); focusIn(env, pool.id, focus); return; }
        // the server says a model uses it: the list re-reads, so the row knows the models
        if (outcome.inUse) { env.refresh({}); return; }
        delete env.byId[pool.id];
        delete openIds[pool.id];
        delete notes[pool.id];
        env.toast('Deleted the pool ' + pool.name + '.');
        env.changed();
        env.refresh({ focusMake: true });
    });
}

function renameKey(env, pool, member) {
    var focus = { member: member.id, attrs: ['data-pool-key-more'] };
    askRenamePool(pool, member).then(after(env, pool, focus, function (answer) {
        apply(env, answer.pool, focus);
        env.toast('Renamed the key.');
    }));
}

function removeKey(env, pool, member, near) {
    askRemovePoolKey(pool, member).then(after(env, pool, { member: member.id, attrs: ['data-pool-key-more'] },
        function (answer) {
            delete results[pool.id + ' ' + member.id];
            apply(env, answer.pool, near ? { member: near, attrs: ['data-pool-key-more'] }
                : { attrs: ['data-pool-add-key'] });
            env.toast('Removed the key from ' + pool.name + '.');
        }));
}

/* ONE REORDER AT A TIME (fix round 2, CQ 4). While a new order is on its
 * way, the pool's key list says it is busy (aria-busy), drag is off, and a
 * Move up / Move down press waits its turn: when the answer lands, the next
 * press is worked out from the NEWEST copy (env.byId), so two quick Move
 * downs move a key two steps -- never the same order sent twice, never a
 * press that undoes a drag still being saved. The buttons are not disabled:
 * a disabled button drops the keyboard's focus. A failed save drops the
 * waiting presses with it (the order on screen goes back to the saved one). */
var moving = {};     // pool id -> the presses waiting while its reorder is on its way

function showMoving(env, poolId) {
    var root = env.root();
    var list = root && root.querySelector('[data-pool-row="' + poolId + '"] [data-pool-keys]');
    if (list) list.setAttribute('aria-busy', moving[poolId] ? 'true' : 'false');
}

function move(env, pool, ids, focus) {
    moving[pool.id] = moving[pool.id] || [];
    showMoving(env, pool.id);
    reorderPool(pool, ids).then(function (answer) {
        var waiting = moving[pool.id] || [];
        delete moving[pool.id];
        if (answer.status === 200) {
            apply(env, answer.body.pool, focus);
            env.changed();
            while (waiting.length) {
                var next = waiting.shift();
                if (moveBy(env, env.byId[pool.id], next.member, next.step)) {
                    moving[pool.id] = moving[pool.id].concat(waiting);
                    return;
                }
            }
            showMoving(env, pool.id);
            return;
        }
        if (answer.status === 404) { env.refresh({ gone: answer.body.error || '' }); return; }
        repaint(env, pool.id, focus);   // the order on screen goes back to the saved one
        env.say((answer.body && answer.body.error) || 'The new order was not saved. Try again.');
    });
}

/* One step up (-1) or down (+1) for one key, from the newest copy of the
 * pool; true when a reorder was sent or the press waits its turn. */
function moveBy(env, pool, memberId, step) {
    pool = pool && (env.byId[pool.id] || pool);
    if (!pool) return false;
    if (moving[pool.id]) { moving[pool.id].push({ member: memberId, step: step }); return true; }
    var ids = (pool.members || []).map(function (m) { return m.id; });
    var at = ids.indexOf(memberId);
    var to = at + step;
    if (at === -1 || to < 0 || to >= ids.length) return false;
    ids.splice(at, 1);
    ids.splice(to, 0, memberId);
    var edge = to === 0 || to === ids.length - 1;
    var attr = step < 0 ? 'data-pool-key-up' : 'data-pool-key-down';
    var other = step < 0 ? 'data-pool-key-down' : 'data-pool-key-up';
    move(env, pool, ids, { member: memberId, attrs: edge ? [attr, other] : [attr] });
    return true;
}

/* Check now. The answer may be the server's cached one (up to 60 s) with an
 * older version: its sentence is shown, but it never rolls the pool back. */
function check(env, pool, member, btn) {
    var spot = pool.id + ' ' + member.id;
    btn.disabled = true;
    btn.querySelector('.hr-pool-btn-text').textContent = 'Checking...';
    checkPoolKey(pool, member).then(function (answer) {
        var body = answer.body || {};
        var focus = { member: member.id, attrs: ['data-pool-key-check'] };
        if (answer.status === 404) { env.refresh({ gone: body.error || '' }); return; }
        if (answer.status !== 200) {
            results[spot] = { text: body.error || 'The key could not be checked. Try again.', ok: false };
            repaint(env, pool.id, focus);
            return;
        }
        results[spot] = { text: body.reason || '', ok: !!body.ok };
        // fix round 2 (CQ 5): a fresh check's newer `version` is stamped on the
        // keys shown here (only last_check changes). A slower reorder or add-key
        // answer between the two versions is then skipped by apply(); the
        // keysChanged() re-read below (about 100 ms later) puts it on screen.
        var now = env.byId[pool.id];
        if (now && typeof body.version === 'number' && body.version >= now.version) {
            var next = Object.assign({}, now, { version: body.version });
            next.members = now.members.map(function (m) {
                return m.id !== member.id ? m : Object.assign({}, m, {
                    last_check: { ok: !!body.ok, kind: body.kind, reason: body.reason, at: body.at } });
            });
            env.byId[pool.id] = next;
        }
        repaint(env, pool.id, focus);
        if (!body.cached) env.changed();   // a cached answer wrote nothing: nothing to tell
    });
}

/* Drag by the grip (mouse, finger, pen): the key follows the pointer; on
 * release a changed order is saved. The moves are heard on the window, not
 * the grip: moving the key in the list takes the grip out of the page for a
 * moment, which ends a pointer capture, so the grip alone would miss the
 * release. */
function bindDrag(env, pool, li, grip) {
    grip.addEventListener('pointerdown', function (ev) {
        // a reorder on its way: drag waits (one reorder at a time)
        if (ev.button !== 0 || pool.members.length < 2 || moving[pool.id]) return;
        ev.preventDefault();
        var list = li.parentNode;
        var start = [].map.call(list.children, function (n) { return n.getAttribute('data-pool-key'); });
        var pointer = ev.pointerId;
        li.classList.add('is-dragging');
        function follow(e) {
            if (e.pointerId !== pointer) return;
            var others = [].slice.call(list.children).filter(function (n) { return n !== li; });
            var before = null;
            for (var i = 0; i < others.length; i++) {
                var r = others[i].getBoundingClientRect();
                if (e.clientY < r.top + r.height / 2) { before = others[i]; break; }
            }
            if (before && li.nextSibling !== before) list.insertBefore(li, before);
            else if (!before && list.lastChild !== li) list.appendChild(li);
        }
        function end(e) {
            if (e.pointerId !== pointer) return;
            window.removeEventListener('pointermove', follow);
            window.removeEventListener('pointerup', end);
            window.removeEventListener('pointercancel', end);
            li.classList.remove('is-dragging');
            var ids = [].map.call(list.children, function (n) { return n.getAttribute('data-pool-key'); });
            var focus = { member: li.getAttribute('data-pool-key'), attrs: ['data-pool-key-up', 'data-pool-key-down'] };
            if (e.type === 'pointercancel') { repaint(env, pool.id, focus); return; }
            if (ids.join(' ') !== start.join(' ')) move(env, pool, ids, focus);
        }
        window.addEventListener('pointermove', follow);
        window.addEventListener('pointerup', end);
        window.addEventListener('pointercancel', end);
    });
}

/* ---- painting ------------------------------------------------------------ */

function paintKey(env, pool, member, index) {
    var name = memberName(member, index);
    var li = el('li', 'hr-pool-key');
    li.setAttribute('data-pool-key', member.id);
    var grip = el('span', 'hr-pool-grip');
    grip.setAttribute('data-pool-key-grip', '1');
    grip.setAttribute('aria-hidden', 'true');
    grip.setAttribute('title', 'Drag to change the order');
    grip.appendChild(icon('ri-draggable'));
    li.appendChild(grip);

    var main = el('div', 'hr-pool-key-main');
    var title = el('span', 'hr-keys-name hr-pool-key-name', name);
    title.setAttribute('data-pool-key-name', '1');
    main.appendChild(title);
    // a key saved with no name is called by its preview: said once, not twice
    var detail = (member.name && member.name === member.preview ? [] : [member.preview])
        .concat(member.vertex_project ? [member.vertex_project] : []);
    if (detail.length) {
        var meta = el('span', 'hr-keys-meta');
        meta.setAttribute('data-pool-key-preview', '1');
        meta.textContent = detail.join(' · ');
        main.appendChild(meta);
    }
    if (member.current) {
        var cur = el('span', 'hr-pool-current', 'In use now');
        cur.setAttribute('data-pool-key-current', '1');
        main.appendChild(cur);
    }
    var result = el('p', 'hr-keys-result');
    result.setAttribute('data-pool-key-result', '1');
    result.setAttribute('role', 'status');
    var said = results[pool.id + ' ' + member.id];
    if (said) {
        result.textContent = said.text;
        result.setAttribute('data-ok', said.ok ? '1' : '0');
    }
    main.appendChild(result);
    li.appendChild(main);

    var st = stateOf(member);
    var chip = el('span', 'hr-pool-key-state');
    chip.setAttribute('data-pool-key-state', '1');
    chip.setAttribute('data-kind', st.kind);
    chip.appendChild(pill(st.tone, st.text));
    li.appendChild(chip);

    var actions = el('div', 'hr-pool-key-actions');
    var up = button('Move up', 'data-pool-key-up', null, 'ri-arrow-up-line');
    up.setAttribute('aria-label', 'Move ' + name + ' up');
    up.disabled = index === 0;
    var down = button('Move down', 'data-pool-key-down', null, 'ri-arrow-down-line');
    down.setAttribute('aria-label', 'Move ' + name + ' down');
    down.disabled = index === pool.members.length - 1;
    var chk = button('Check now', 'data-pool-key-check');
    chk.setAttribute('aria-label', 'Check ' + name + ' now');
    var ids = pool.members.map(function (m) { return m.id; });
    var near = ids[index + 1] || ids[index - 1] || '';
    // fix round 1 (design check): Rename and Remove sit in "...", as on the single keys above
    var menu = paintKeyMenu(name, [
        ['Rename', 'data-pool-key-rename', 'Rename ' + name, function () { renameKey(env, pool, member); }],
        ['Remove', 'data-pool-key-remove', 'Remove ' + name + ' from the pool',
            function () { removeKey(env, pool, member, near); }]]);
    [up, down, chk, menu].forEach(function (b) { actions.appendChild(b); });
    li.appendChild(actions);

    up.addEventListener('click', function () { moveBy(env, pool, member.id, -1); });
    down.addEventListener('click', function () { moveBy(env, pool, member.id, 1); });
    chk.addEventListener('click', function () { check(env, pool, member, chk); });
    bindDrag(env, pool, li, grip);
    return li;
}

/* A pool key's "..." menu (Rename, Remove): the menu-button pattern of the
 * single keys' "..." (api-keys-row.js). Opening focuses the first item; Up /
 * Down move and wrap, Home / End jump; Esc closes it (not Settings) and puts
 * focus back on "..."; Tab closes it and moves on; a click outside closes it.
 * Choosing an item puts focus back on "..." before its dialog opens, so the
 * dialog returns focus there on Cancel. A redraw drops the row and the menu
 * with it; its document listeners then let go at their next event. */
function paintKeyMenu(name, items) {
    var wrap = el('div', 'hr-roster-menu-wrap hr-pool-menu-wrap');
    var more = el('button', 'hr-roster-menu-btn hr-pool-more', '⋯');
    more.setAttribute('type', 'button');
    more.setAttribute('data-pool-key-more', '1');
    more.setAttribute('aria-haspopup', 'menu');
    more.setAttribute('aria-expanded', 'false');
    more.setAttribute('aria-label', 'More actions for ' + name);
    var list = el('div', 'hr-roster-menu hr-pool-menu');
    list.setAttribute('role', 'menu');
    list.setAttribute('data-pool-key-menu-list', '1');
    list.hidden = true;
    var buttons = [];
    function close(refocus) {
        list.hidden = true;
        more.setAttribute('aria-expanded', 'false');
        document.removeEventListener('click', outside, true);
        document.removeEventListener('keydown', onKey, true);
        if (refocus) more.focus();
    }
    function outside(ev) {
        if (wrap.isConnected === false || !wrap.contains(ev.target)) close(false);
    }
    function go(ev, to) {
        ev.preventDefault();
        ev.stopPropagation();
        buttons[(to + buttons.length) % buttons.length].focus();
    }
    function onKey(ev) {
        if (wrap.isConnected === false) { close(false); return; }
        var at = buttons.indexOf(document.activeElement);
        if (ev.key === 'Escape' || ev.key === 'Esc') {
            ev.stopPropagation();   // Esc closes the menu, not Settings
            close(true);
        } else if (ev.key === 'Tab') {
            close(true);            // no preventDefault: Tab then moves on from "..."
        } else if (ev.key === 'ArrowDown') {
            go(ev, at + 1);
        } else if (ev.key === 'ArrowUp') {
            go(ev, at < 0 ? buttons.length - 1 : at - 1);
        } else if (ev.key === 'Home') {
            go(ev, 0);
        } else if (ev.key === 'End') {
            go(ev, buttons.length - 1);
        }
    }
    items.forEach(function (it) {
        var b = el('button', 'hr-roster-menu-item' + (it[1] === 'data-pool-key-remove' ? ' is-danger' : ''), it[0]);
        b.setAttribute('type', 'button');
        b.setAttribute('role', 'menuitem');
        b.setAttribute('tabindex', '-1');   // one Tab stop: the arrows move inside
        b.setAttribute(it[1], '1');
        b.setAttribute('aria-label', it[2]);
        b.addEventListener('click', function () { close(true); it[3](); });
        buttons.push(b);
        list.appendChild(b);
    });
    more.addEventListener('click', function () {
        if (!list.hidden) { close(false); return; }
        list.hidden = false;
        more.setAttribute('aria-expanded', 'true');
        document.addEventListener('click', outside, true);
        document.addEventListener('keydown', onKey, true);
        buttons[0].focus();
    });
    wrap.appendChild(more);
    wrap.appendChild(list);
    return wrap;
}

function paintBody(env, pool, body) {
    var members = pool.members || [];
    if (!members.length) {
        var box = el('div', 'hr-settings-empty-state hr-pool-empty');
        box.setAttribute('data-pool-empty', '1');
        box.appendChild(el('p', 'hr-settings-empty-reason', 'No keys yet'));
        box.appendChild(el('p', 'hr-settings-empty-next',
            'Add a ' + (pool.provider_label || '') + ' key to start the pool. A model on it waits until then.'));
        var first = button('Add a key', 'data-pool-add-key', 'hr-set-btn-secondary', 'ri-add-line');
        first.addEventListener('click', function () { addKey(env, pool); });
        box.appendChild(first);
        body.appendChild(box);
    } else {
        var list = el('ol', 'hr-pool-keys');
        list.setAttribute('data-pool-keys', '1');
        list.setAttribute('aria-label', 'Keys in ' + pool.name + ', in the order they are used');
        list.setAttribute('aria-busy', moving[pool.id] ? 'true' : 'false');
        members.forEach(function (m, i) { list.appendChild(paintKey(env, pool, m, i)); });
        body.appendChild(list);
    }
    var bar = el('div', 'hr-pool-actions');
    if (members.length) {
        var add = button('Add a key', 'data-pool-add-key', 'hr-set-btn-secondary', 'ri-add-line');
        add.addEventListener('click', function () { addKey(env, pool); });
        bar.appendChild(add);
    }
    var ren = button('Rename pool', 'data-pool-rename');
    ren.addEventListener('click', function () { renamePool(env, pool); });
    var del = button('Delete pool', 'data-pool-delete', 'hr-set-btn-ghost hr-pool-btn-danger');
    del.addEventListener('click', function () { deletePool(env, pool); });
    bar.appendChild(ren);
    bar.appendChild(del);
    body.appendChild(bar);
}

function paintPoolRow(pool, env) {
    var row = el('article', 'hr-keys-row hr-pool-row');
    row.setAttribute('data-pool-row', pool.id);
    row.setAttribute('data-provider', pool.provider || '');
    row.setAttribute('data-pool-version', String(pool.version));
    row.setAttribute('role', 'listitem');
    row.setAttribute('tabindex', '-1');
    var mark = el('span', 'hr-roster-mark hr-keys-mark hr-pool-mark');
    mark.setAttribute('aria-hidden', 'true');
    mark.appendChild(icon('ri-stack-line'));
    row.appendChild(mark);

    var main = el('div', 'hr-keys-main hr-pool-main');
    var bodyId = 'hr-pool-body-' + (++serial);
    var isOpen = !!openIds[pool.id];
    var open = el('button', 'hr-pool-open');
    open.setAttribute('type', 'button');
    open.setAttribute('data-pool-open', '1');
    open.setAttribute('aria-expanded', isOpen ? 'true' : 'false');
    open.setAttribute('aria-controls', bodyId);
    var name = el('span', 'hr-keys-name hr-pool-name', pool.name);
    name.setAttribute('data-pool-name', '1');
    open.appendChild(name);
    var meta = el('span', 'hr-keys-meta hr-pool-meta');
    meta.setAttribute('data-pool-meta', '1');
    meta.textContent = 'Key pool · ' + (pool.provider_label || pool.provider || '') + ' · '
        + keyCount((pool.members || []).length);
    open.appendChild(meta);
    open.appendChild(icon('ri-arrow-down-s-line hr-pool-chevron'));
    main.appendChild(open);

    if (notes[pool.id]) {
        var note = el('p', 'hr-keys-note hr-pool-note', notes[pool.id]);
        note.setAttribute('data-pool-note', '1');
        note.setAttribute('role', 'status');
        main.appendChild(note);
    }
    var back = firstBack(pool.members);
    if (back !== null) {
        var rest = el('p', 'hr-pool-first-back', 'Every key is resting. The first is back at ' + hhmm(back) + '.');
        rest.setAttribute('data-pool-first-back', '1');
        main.appendChild(rest);
    }
    var body = el('div', 'hr-pool-body');
    body.id = bodyId;
    body.setAttribute('data-pool-body', '1');
    body.hidden = !isOpen;
    paintBody(env, pool, body);
    main.appendChild(body);
    row.appendChild(main);

    open.addEventListener('click', function () {
        var now = open.getAttribute('aria-expanded') !== 'true';
        if (now) openIds[pool.id] = true; else delete openIds[pool.id];
        open.setAttribute('aria-expanded', now ? 'true' : 'false');
        body.hidden = !now;
    });
    return row;
}

/* A pool just made: shown open, with the server's note beside it. */
function madePool(env, answer) {
    openIds[answer.pool.id] = true;
    notes[answer.pool.id] = answer.note || '';
    env.byId[answer.pool.id] = withState(answer.pool, null);
}

/* Where keyboard focus is inside a pool row, so a re-read can put it back. */
var POOL_ATTRS = ['data-pool-open', 'data-pool-add-key', 'data-pool-rename', 'data-pool-delete',
    'data-pool-key-up', 'data-pool-key-down', 'data-pool-key-check', 'data-pool-key-more'];

function poolFocusSpot(active) {
    var row = active && typeof active.closest === 'function' ? active.closest('[data-pool-row]') : null;
    if (!row) return null;
    var key = active.closest('[data-pool-key]');
    // inside a key's "..." menu: the redrawn menu is closed, so focus goes to its "..."
    var inMenu = !!active.closest('[data-pool-key-menu-list]');
    return { pool: row.getAttribute('data-pool-row'), member: key ? key.getAttribute('data-pool-key') : '',
        attrs: inMenu ? ['data-pool-key-more'] : POOL_ATTRS.filter(function (a) { return active.hasAttribute(a); }) };
}

function restorePoolFocus(env, spot) {
    if (spot) focusIn(env, spot.pool, { member: spot.member, attrs: spot.attrs });
}

function forgetPoolAnswers() {
    results = {};
    notes = {};
}

export { makeEnv, rememberPools, paintPoolRow, madePool, poolFocusSpot, restorePoolFocus,
    forgetPoolAnswers, withState };
