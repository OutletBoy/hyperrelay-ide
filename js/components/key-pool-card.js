/*
 * key-pool-card.js -- keypool-c2a. The keys-paused card: what a person sees
 * when every key of a key pool is resting and the reply has paused.
 *
 * Plan: docs/PLANS/ide-seats-in-the-loop/2026-10-28-keypool-c2-the-page-draws-the-pool.md
 * Guide: docs/Master-Project-Guide/rebuild/frontend/key-pool-card.md
 *
 * WHAT IT SAYS. The server's sentence (`message`, written in the server's
 * clock), one row per key -- its NAME, why it rests in plain words, when it is
 * back in this browser's clock -- and when the first key is back. A reply the
 * person stopped while it waited says so instead ("You stopped this reply").
 * No key value is ever on the card: the server sends key names only.
 *
 * ONE CARD, TWO PATHS. Live: the stream handler
 * (js/features/streaming/handlers/key-pool.js) calls KeyPoolCard.build(),
 * which sets every word with textContent. Saved chats: renderer.js calls
 * KeyPoolCard.html() for a saved "key_pool_paused" part, every field escaped.
 * Both are drawn from one description (cardTree), so they cannot drift.
 *
 * TIMES. `back_at` / `first_back_at` are epoch seconds with no zone. The
 * server's sentence carries its own HH:MM; when it names a time and none of
 * its times is first_back_at in this browser's clock, the two clocks differ
 * and the rows name this browser's zone.
 *
 * CONTINUE (keypool-c2b). Every card carries a Continue button and, when its
 * rows name member ids, a key choice ("First key back" or a named key; a card
 * saved before the ids has the first one back only). The card only draws
 * them; js/features/streaming/continue-reply.js decides when they show (the
 * last reply only), when the button is enabled (an entry id known, nothing
 * sending), and sends the Continue. The card records who wrote the reply:
 * data-entry-id and data-agent-id from the saved entry the history redraw
 * passes (renderer.js), or live from the stream (the agent and the model the
 * paused send used; the entry id when turn_saved names it).
 *
 * Plan: docs/PLANS/ide-seats-in-the-loop/2026-10-28-keypool-c2b-continue-on-the-card.md
 *
 * ONE WORD MAP (keypool-b2b item 5). Why a key rests reads from the API keys
 * page's own map (settings/api-key-pool-words.js), so the card and the page
 * can never say different words. That makes this file an ES module
 * (index.html loads it with type="module"; it still sets window.KeyPoolCard,
 * which its callers read when they draw). CARD_KINDS are the kinds a reply
 * rests a key for; any other kind -- the page's "did not answer the last
 * check" or "cannot be checked yet" among them -- reads "resting".
 *
 * Plan: docs/PLANS/ide-seats-in-the-loop/2026-10-30-keypool-b2b-the-provider-guide.md
 */
import { kindWords } from './settings/api-key-pool-words.js';

(function () {
    'use strict';

    var TITLE_PAUSED = 'This reply is paused';
    var TITLE_STOPPED = 'You stopped this reply';
    var HINT = 'When a key is back, send your message again to carry on.';
    var HINT_CONTINUE = 'When a key is back, press Continue to carry this reply on.';
    var ROW_CAP = 12;
    var CARD_KINDS = ['rate', 'quota', 'credit', 'refused', 'cannot_reach_model'];

    function esc(value) {
        return String(value == null ? '' : value)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
    }

    function text(v) { return typeof v === 'string' ? v : ''; }
    function finite(v) { return typeof v === 'number' && isFinite(v) ? v : null; }
    function isObj(v) { return !!v && typeof v === 'object'; }
    function pad(n) { return (n < 10 ? '0' : '') + n; }
    function hhmm(d) { return pad(d.getHours()) + ':' + pad(d.getMinutes()); }
    function dayStart(d) { return new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime(); }

    function zoneName(d) {
        try {
            var parts = new Intl.DateTimeFormat(undefined, { timeZoneName: 'short' }).formatToParts(d);
            for (var i = 0; i < parts.length; i++) {
                if (parts[i].type === 'timeZoneName') { return parts[i].value; }
            }
        } catch (e) { /* no Intl zone names: the time stands alone */ }
        return '';
    }

    function zoneDiffers(message, firstBackAt) {
        if (firstBackAt === null) { return false; }
        var times = message.match(/\b\d{2}:\d{2}\b/g);
        if (!times) { return false; }
        return times.indexOf(hhmm(new Date(firstBackAt * 1000))) === -1;
    }

    /** "back at 20:14", "back tomorrow at 09:00", "back now", or "" (no time). */
    function backWords(backAt, now, zone) {
        if (backAt === null) { return ''; }
        if (backAt * 1000 <= now) { return 'back now'; }
        var d = new Date(backAt * 1000);
        var at = hhmm(d) + (zone ? ' ' + zone : '');
        var days = Math.round((dayStart(d) - dayStart(new Date(now))) / 86400000);
        if (days <= 0) { return 'back at ' + at; }
        if (days === 1) { return 'back tomorrow at ' + at; }
        return 'back on ' + d.toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short' }) +
            ' at ' + at;
    }

    /** A known kind in plain words; no kind and no return time = "ready"; anything else = "resting". */
    function reasonWords(kind, backAt) {
        if (!kind) { return backAt === null ? 'ready' : 'resting'; }
        return CARD_KINDS.indexOf(kind) !== -1 ? (kindWords(kind) || 'resting') : 'resting';
    }

    /** Who wrote the reply: the saved entry (history) or the live stream's agent and model. */
    function identity(o) {
        var entry = isObj(o.entry) ? o.entry : null;
        return {
            entryId: entry ? text(entry.id) : text(o.entryId),
            agentId: entry ? text(entry.agent_id) : text(o.agentId),
            model: entry ? '' : text(o.model)
        };
    }

    /** What the card says, from a live payload or a saved part (both untrusted). */
    function model(part, opts) {
        var p = isObj(part) ? part : {};
        var o = isObj(opts) ? opts : {};
        var now = typeof o.now === 'number' ? o.now : Date.now();
        var stopped = p.stopped_by_you === true;
        var message = text(p.message).trim();
        var first = finite(p.first_back_at);
        var zone = zoneDiffers(message, first) ? zoneName(new Date(first * 1000)) : '';
        var raw = Array.isArray(p.reasons) ? p.reasons.filter(isObj) : [];
        var rows = raw.slice(0, ROW_CAP).map(function (r) {
            var back = finite(r.back_at);
            return {
                name: text(r.key).trim() || 'Unnamed key',
                reason: reasonWords(text(r.kind), back),
                back: backWords(back, now, zone)
            };
        });
        var more = raw.length - rows.length;
        var choices = raw.filter(function (r) { return text(r.id) !== ''; }).map(function (r) {
            return { id: text(r.id), name: text(r.key).trim() || 'Unnamed key' };
        });
        return {
            who: identity(o),
            choices: choices,
            stopped: stopped,
            title: stopped ? TITLE_STOPPED : TITLE_PAUSED,
            body: message || (stopped ? 'You stopped this reply while it waited for a key.'
                                      : 'Every key in this pool is resting.'),
            rows: rows,
            more: more > 0 ? 'and ' + more + ' more key' + (more === 1 ? '' : 's') : '',
            first: first === null ? '' : 'First key ' + backWords(first, now, zone),
            hint: HINT
        };
    }

    function node(tag, attrs, kids) { return { tag: tag, attrs: attrs || {}, kids: kids || [] }; }

    function cardTree(m) {
        var rows = m.rows.map(function (r) {
            var kids = [
                node('span', { 'class': 'kpc-key-name' }, [r.name]),
                node('span', { 'class': 'kpc-key-reason' }, [r.reason])
            ];
            if (r.back) { kids.push(node('span', { 'class': 'kpc-key-back' }, [r.back])); }
            return node('li', { 'class': 'kpc-key' }, kids);
        });
        if (m.more) { rows.push(node('li', { 'class': 'kpc-key kpc-key-more' }, [m.more])); }
        var kids = [
            node('div', { 'class': 'kpc-head' }, [
                node('i', { 'class': 'fa-solid ' + (m.stopped ? 'fa-circle-stop' : 'fa-pause') + ' kpc-glyph',
                            'aria-hidden': 'true' }),
                node('h3', { 'class': 'kpc-title' }, [m.title])
            ]),
            node('p', { 'class': 'kpc-body' }, [m.body])
        ];
        if (rows.length) { kids.push(node('ul', { 'class': 'kpc-keys', 'aria-label': 'Keys in this pool' }, rows)); }
        if (m.first) { kids.push(node('p', { 'class': 'kpc-first' }, [m.first])); }
        kids.push(node('p', { 'class': 'kpc-hint' }, [m.hint]));
        kids.push(actionsTree(m));
        kids.push(node('p', { 'class': 'kpc-status', 'data-kpc-status': '', 'role': 'status', 'aria-live': 'polite' }));
        var attrs = {
            'class': 'key-pool-card' + (m.stopped ? ' key-pool-card--stopped' : ''),
            'data-key-pool-card': '',
            'role': 'group',
            'aria-label': m.title
        };
        if (m.who.entryId) { attrs['data-entry-id'] = m.who.entryId; }
        if (m.who.agentId) { attrs['data-agent-id'] = m.who.agentId; }
        if (m.who.model) { attrs['data-model'] = m.who.model; }
        return node('div', attrs, kids);
    }

    /** Continue and the key choice: hidden and disabled until continue-reply.js says otherwise. */
    function actionsTree(m) {
        var kids = [];
        if (m.choices.length) {
            var options = [node('option', { 'value': '' }, ['First key back'])].concat(m.choices.map(function (c) {
                return node('option', { 'value': c.id }, [c.name]);
            }));
            kids.push(node('label', { 'class': 'kpc-choice' }, [
                node('span', { 'class': 'kpc-choice-text' }, ['Key']),
                node('select', { 'class': 'kpc-key-choice', 'data-kpc-key-choice': '' }, options)
            ]));
        }
        kids.push(node('button', { 'type': 'button', 'class': 'kpc-continue', 'data-kpc-continue': '',
                                   'disabled': '' }, ['Continue']));
        return node('div', { 'class': 'kpc-actions', 'data-kpc-actions': '', 'hidden': '' }, kids);
    }

    function toHtml(n) {
        if (typeof n === 'string') { return esc(n); }
        var attrs = '';
        Object.keys(n.attrs).forEach(function (k) { attrs += ' ' + k + '="' + esc(n.attrs[k]) + '"'; });
        return '<' + n.tag + attrs + '>' + n.kids.map(toHtml).join('') + '</' + n.tag + '>';
    }

    function toDom(n) {
        var el = document.createElement(n.tag);
        Object.keys(n.attrs).forEach(function (k) { el.setAttribute(k, n.attrs[k]); });
        if (n.kids.length === 1 && typeof n.kids[0] === 'string') {
            el.textContent = n.kids[0];
        } else {
            n.kids.forEach(function (k) { el.appendChild(toDom(k)); });
        }
        return el;
    }

    /** History path: escaped HTML for a saved "key_pool_paused" part. */
    function html(part, opts) { return toHtml(cardTree(model(part, opts))); }

    /** Live path: a DOM node, every word set with textContent. */
    function build(part, opts) { return toDom(cardTree(model(part, opts))); }

    window.KeyPoolCard = { html: html, build: build, model: model,
                           hints: { plain: HINT, continuable: HINT_CONTINUE } };
})();
