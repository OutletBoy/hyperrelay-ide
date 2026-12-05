/**
 * persona b2 -- the one-time notice after the move of today's souls, dreams,
 * personalities and roles into the persona home:
 *   "Your personas now live in <home>. A backup is in <backup>."  Undo   Dismiss
 * with a line for every profile left bound to a persona the home does not have.
 * Shown once per move (the move's own time is kept with the persona settings on the
 * server when it is dismissed or undone, so every device knows: fix1 F7);
 * never shown when nothing moved. Undo puts every file back (POST /api/persona/move/undo);
 * a failed Undo says so and the notice stays. It sits at the top of the chat pane, in
 * the page's flow, and covers nothing (persona-movefix).
 *
 * Guide: docs/Master-Project-Guide/rebuild/frontend/persona-move-notice.md
 */
(function () {
    'use strict';
    var SEEN = 'hr-persona-move-seen';

    function h(tag, attrs, kids) {
        var n = document.createElement(tag);
        Object.keys(attrs || {}).forEach(function (k) {
            var v = attrs[k];
            if (v === null || v === undefined || v === false) return;
            if (k === 'text') n.textContent = v;
            else if (k === 'class') n.className = v;
            else if (k === 'on') Object.keys(v).forEach(function (e) { n.addEventListener(e, v[e]); });
            else n.setAttribute(k, v === true ? '' : String(v));
        });
        (kids || []).forEach(function (c) { if (c) n.appendChild(typeof c === 'string' ? document.createTextNode(c) : c); });
        return n;
    }
    function call(url, method) {
        return fetch(url, { method: method || 'GET', headers: { 'Content-Type': 'application/json' }, cache: 'no-store',
            body: method === 'POST' ? '{}' : undefined }).then(function (r) {
            return r.json().catch(function () { return {}; }).then(function (d) { return { ok: r.ok && d.ok !== false, data: d }; });
        }, function () { return { ok: false, data: { error: 'HyperRelay could not be reached. Check the connection and try again.' } }; });
    }
    /* fix1 F7: "seen" is kept with the person's persona settings on the server, so a
     * dismissal on one device holds on the others; this device's own memory (all there
     * was before) still counts, and is carried to the server. */
    function seenHere(at) { try { return window.localStorage.getItem(SEEN) === String(at); } catch (e) { return false; } }
    function remember(at) {
        try { window.localStorage.setItem(SEEN, String(at)); } catch (e) { /* the server keeps it */ }
        return fetch('/api/persona/move/seen', { method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ at: String(at) }) }).catch(function () { /* this device still remembers */ });
    }
    function join(home, part) {
        var sep = String(home).indexOf('\\') !== -1 ? '\\' : '/';
        return String(home).replace(/[\\/]+$/, '') + sep + part;
    }
    function nameOf(agents, key) {
        var a = (agents || []).filter(function (x) { return x && x.id === key; })[0];
        return a ? (a.name || a.id) : key;
    }

    /* persona-movefix: the notice is a banner at the top of the chat pane, in the page's
     * flow (GitHub's dismissible notice), between the chat's head and its messages: it
     * pushes the messages down and covers nothing -- not the chat box, not the phone's
     * tools button, no control. Never a floating box over the page. */
    function place() {
        var thread = document.getElementById('chat-history');
        return thread && thread.parentNode ? thread : null;
    }

    function show(move, lost, agents) {
        var thread = place();
        if (!thread) return false;   /* no chat pane: shown on a later load, never over the page */
        var old = document.querySelector('[data-pm]');
        if (old) old.remove();
        var err = h('p', { class: 'pm-error', role: 'alert', 'data-pm-error': '', hidden: true });
        var words = h('p', { class: 'pm-words', 'data-pm-words': '',
            text: 'Your personas now live in ' + move.home + '. A backup is in ' + join(move.home, move.backup) + '.' });
        var lostBox = lost.length ? h('ul', { class: 'pm-lost', 'data-pm-lost': '' }, lost.map(function (l) {
            return h('li', { text: nameOf(agents, l.agent_id) + ': ' + l.words });
        })) : null;
        var undo = h('button', { type: 'button', class: 'pm-btn', 'data-pm-undo': '', text: 'Undo',
            'aria-label': 'Undo the move: put every file back where it was' });
        var box = h('div', { class: 'pm', role: 'status', 'aria-live': 'polite', 'data-pm': '' }, [
            h('i', { class: 'ri-folder-transfer-line pm-icon', 'aria-hidden': 'true' }),
            h('div', { class: 'pm-body' }, [words, lostBox, err]),
            h('div', { class: 'pm-acts' }, [undo,
                h('button', { type: 'button', class: 'pm-btn pm-ghost', 'data-pm-close': '', text: 'Dismiss',
                    'aria-label': 'Dismiss this notice', on: { click: function () { remember(move.at); box.remove(); } } })])]);
        undo.addEventListener('click', function () {
            undo.disabled = true;
            err.hidden = true;
            call('/api/persona/move/undo', 'POST').then(function (r) {
                undo.disabled = false;
                if (!r.ok) {
                    err.textContent = 'The move could not be undone just now. ' + (r.data.error || 'Try again.');
                    err.hidden = false;
                    return;
                }
                remember(move.at);
                words.textContent = 'Undone: every file is back where it was. The personas folder stays, with nothing moved into it.';
                undo.remove();
                if (lostBox) lostBox.remove();
                document.dispatchEvent(new CustomEvent('hr:personaHomeChanged'));
            });
        });
        thread.parentNode.insertBefore(box, thread);
        return true;
    }

    function check() {
        return call('/api/persona/move').then(function (r) {
            var move = r.ok && r.data.move;
            if (!move || move.state !== 'done' || !(move.moved > 0) || !move.home || !move.backup) return null;
            if (r.data.seen === String(move.at)) return null;
            if (seenHere(move.at)) { remember(move.at); return null; }
            return Promise.all([call('/api/persona/personas'), call('/api/agents?include_disabled=true')]).then(function (all) {
                var lost = (all[0].ok && all[0].data.lost) || [];
                var agents = (all[1].ok && all[1].data.agents) || [];
                return show(move, lost, agents) ? move : null;
            });
        });
    }
    function boot() { setTimeout(check, 600); }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
    else boot();

    window.PersonaMoveNotice = { check: check };
})();
