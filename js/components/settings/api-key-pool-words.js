/*
 * api-key-pool-words.js -- keypool-b2a (fold 2): the ONE word map for why a
 * key of a key pool is not in use, shared by the API keys page's pool rows
 * and the chat page's keys-paused card (js/components/key-pool-card.js, which
 * imports kindWords from here since keypool-b2b; the fold-2 parity test is
 * retired: tests/settings_redesign/test_keypool_settings.py
 * test_the_chat_card_reads_the_pages_word_map checks the import).
 *
 * Plan: docs/PLANS/ide-seats-in-the-loop/2026-10-28-keypool-b2a-pools-on-the-keys-page.md
 * Guide: docs/Master-Project-Guide/rebuild/frontend/api-key-pool.md
 *
 * What a key's state chip says (stateOf):
 *   resting until a time  -> "<kind words>, waiting until HH:MM" (this browser's clock;
 *                            "HH:MM tomorrow" when the wait ends on the next day)
 *                            or "Waiting until HH:MM" when the server named no kind;
 *   ready, last Check now not ok -> the check's kind in words;
 *   otherwise             -> "Ready".
 * The sentences a check or a refusal shows are the SERVER's own; nothing here
 * repeats one.
 */
'use strict';

/* Word for word the card's (key-pool-card.js), plus Check now's two kinds. */
var KIND_WORDS = {
    rate: 'rate-limited',
    quota: 'over its usage limit',
    credit: 'out of credit',
    refused: 'turned down by the provider',
    cannot_reach_model: 'cannot use this model',
    no_answer: 'did not answer the last check',
    unknown: 'cannot be checked yet'
};

/* The tone of each chip (settings-status.js pill tones). */
var KIND_TONE = {
    rate: 'later', quota: 'later', credit: 'err', refused: 'err',
    cannot_reach_model: 'later', no_answer: 'later', unknown: 'off'
};

function pad(n) { return (n < 10 ? '0' : '') + n; }

/* An epoch-seconds time as HH:MM in this browser's clock; '' when not a time.
 * A wait may last up to a day (fix round 2, CQ 2): a time on the next day
 * says "HH:MM tomorrow", one on any other day names it ("HH:MM on Thu 30
 * Oct", the browser's own date words), so "14:00" at 15:00 never reads as
 * already past. nowSeconds: the clock to compare with (defaults to now). */
function hhmm(epochSeconds, nowSeconds) {
    if (typeof epochSeconds !== 'number' || !isFinite(epochSeconds)) return '';
    var d = new Date(epochSeconds * 1000);
    var at = pad(d.getHours()) + ':' + pad(d.getMinutes());
    var now = new Date((typeof nowSeconds === 'number' && isFinite(nowSeconds) ? nowSeconds : Date.now() / 1000) * 1000);
    if (d.toDateString() === now.toDateString()) return at;
    var next = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1);
    if (d.toDateString() === next.toDateString()) return at + ' tomorrow';
    return at + ' on ' + d.toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short' });
}

function kindWords(kind) {
    return Object.prototype.hasOwnProperty.call(KIND_WORDS, kind) ? KIND_WORDS[kind] : '';
}

function capital(text) {
    return text ? text.charAt(0).toUpperCase() + text.slice(1) : text;
}

/* One key of a pool, as GET /api/key-pools lists it -> {kind, tone, text}.
 * nowSeconds: the clock to compare ready_at with (defaults to now). */
function stateOf(member, nowSeconds) {
    var now = typeof nowSeconds === 'number' ? nowSeconds : Date.now() / 1000;
    var state = member && member.state && typeof member.state === 'object' ? member.state : {};
    var readyAt = typeof state.ready_at === 'number' && isFinite(state.ready_at) ? state.ready_at : null;
    if (readyAt !== null && readyAt > now) {
        var words = kindWords(state.kind);
        var until = 'waiting until ' + hhmm(readyAt, now);
        return { kind: state.kind || 'waiting', tone: KIND_TONE[state.kind] || 'later',
            text: capital(words ? words + ', ' + until : until), readyAt: readyAt };
    }
    var check = member && member.last_check && typeof member.last_check === 'object' ? member.last_check : null;
    if (check && check.kind && check.kind !== 'ok' && kindWords(check.kind)) {
        return { kind: check.kind, tone: KIND_TONE[check.kind] || 'later', text: capital(kindWords(check.kind)),
            readyAt: null };
    }
    return { kind: 'ready', tone: 'ok', text: 'Ready', readyAt: null };
}

/* Every key resting: the time the first is back; null when any key is ready
 * (or the pool has none). */
function firstBack(members, nowSeconds) {
    var list = Array.isArray(members) ? members : [];
    if (!list.length) return null;
    var first = null;
    for (var i = 0; i < list.length; i++) {
        var s = stateOf(list[i], nowSeconds);
        if (s.readyAt === null) return null;
        if (first === null || s.readyAt < first) first = s.readyAt;
    }
    return first;
}

export { KIND_WORDS, hhmm, kindWords, stateOf, firstBack };
