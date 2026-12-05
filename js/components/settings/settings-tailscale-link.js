/*
 * Integrations > Tailscale, step 5 ("Open the IDE on your phone"): the status
 * lines beside the code about the phone address itself (phonelink, plan
 * docs/PLANS/done/ide-phone/2026-09-22-phonelink-the-phone-address-says-bookmark-
 * me.md, D2, D4, D7; placed beside the code by qrstep D1).
 *
 *   - "Bookmark this page on your phone" -- the address does not expire;
 *   - when the address was made (or that it was made before this was tracked);
 *   - how long the phone stays signed in, renewed on every visit -- or, once
 *     the address changed, that the phone signs in again from the new code
 *     (qrstep D4);
 *   - what changes the address, and, when it HAS changed (the computer was
 *     renamed in Tailscale), an amber line saying to replace the bookmark;
 *   - "Make a new key": asks once, then POST /api/phonemode/reset, the same
 *     action as the Phone mode panel's button, and the guide repaints from
 *     the answer so the address, "Address made" and the code update in place.
 *
 * Every fact is read from phone_link in GET /api/phonemode, which answers only
 * a caller at this PC. Render only: nothing is written to a file, to
 * localStorage or to a setting, and the key is never painted.
 */
'use strict';

const RESET_URL = '/api/phonemode/reset';

const WORDS = Object.freeze({
    bookmark: 'Bookmark this page on your phone -- open it any time phone mode is on, no need to scan again.',
    made: 'Address made: ',
    madeUntracked: 'Address made: before this was tracked.',
    untilPrefix: 'Your phone stays signed in until ',
    untilSuffix: ' and renews each time you open it.',
    untilUnknown: 'Your phone stays signed in for 30 days after you last open it, and renews each time you open it.',
    /* After a rename the phone's sign-in belonged to the old address, so the
       date it would have lasted until is no longer true (qrstep D4). */
    untilChanged: 'Your phone\'s sign-in was for the old address: scan the new code and it signs in again.',
    changesWhen: 'This address only changes if you make a new key or rename this computer in Tailscale; then scan the new code and replace your bookmark.',
    changed: 'Your computer\'s address changed -- scan the new code and replace your bookmark.',
    /* newKey, ask, yes and cancel are the Phone mode panel's words too
       (server/phonemode.py UI_TEXT reset_key_*), pinned equal by
       tests/settings_redesign/test_qrstep_one_step.js D4-1. */
    newKey: 'Make a new key',
    ask: 'Make a new key? The address and the code change, so your old bookmark and your phone\'s sign-in stop working until you scan the new code.',
    yes: 'Yes, make a new key',
    cancel: 'Cancel',
    busy: 'Making a new key...',
    done: 'New key made. Scan the new code above with your phone, then replace your bookmark.',
    failed: 'Could not make a new key. '
});

function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
}

function num(v) {
    return typeof v === 'number' && isFinite(v) ? v : null;
}

function localDateTime(ms) {
    var opts = { weekday: 'short', month: 'short', day: 'numeric', year: 'numeric', hour: 'numeric', minute: '2-digit' };
    try { return new Date(ms).toLocaleString(undefined, opts); } catch (_err) { return new Date(ms).toLocaleString(); }
}

function localDate(ms) {
    var opts = { month: 'long', day: 'numeric', year: 'numeric' };
    try { return new Date(ms).toLocaleDateString(undefined, opts); } catch (_err) { return new Date(ms).toDateString(); }
}

/* phone_link -> the plain facts step 5 shows. */
function linkFacts(status) {
    var link = (status && status.phone_link) || {};
    return {
        madeAt: num(link.address_made_at),
        until: num(link.signed_in_until),
        changed: link.address_changed === true,
        openNow: link.open_now === true
    };
}

function line(step, attr, text, extra) {
    var p = el('p', 'hr-tailscale-fact' + (extra ? ' ' + extra : ''), text);
    p.setAttribute(attr, '1');
    step.appendChild(p);
    return p;
}

function untilWords(facts) {
    if (facts.changed) return WORDS.untilChanged;
    return facts.until === null ? WORDS.untilUnknown : WORDS.untilPrefix + localDate(facts.until) + WORDS.untilSuffix;
}

function paintFacts(step, facts) {
    if (facts.changed) {
        var warn = line(step, 'data-tailscale-changed', WORDS.changed, 'hr-tailscale-changed');
        warn.setAttribute('role', 'status');
    }
    line(step, 'data-tailscale-bookmark', WORDS.bookmark, 'hr-tailscale-bookmark');
    line(step, 'data-tailscale-made',
        facts.madeAt === null ? WORDS.madeUntracked : WORDS.made + localDateTime(facts.madeAt) + '.');
    line(step, 'data-tailscale-until', untilWords(facts));
    line(step, 'data-tailscale-changes-when', WORDS.changesWhen);
}

function button(className, attr, text) {
    var b = el('button', className, text);
    b.setAttribute('type', 'button');
    b.setAttribute(attr, '1');
    return b;
}

/* The new-key control. Its phase lives on the guide's host so a repaint (the
   guide refreshes itself) keeps what the person was in the middle of. */
function paintNewKey(step, host, actions) {
    var phase = (host.__newKey && host.__newKey.phase) || 'idle';
    var row = el('div', 'hr-tailscale-new-key-row');
    if (phase === 'asking') {
        var ask = el('p', 'hr-tailscale-new-key-ask', WORDS.ask);
        ask.setAttribute('data-tailscale-new-key-ask', '1');
        row.appendChild(ask);
        var yes = button('hr-tailscale-new-key hr-tailscale-new-key--confirm', 'data-tailscale-new-key-confirm', WORDS.yes);
        yes.addEventListener('click', function () { return actions.confirm(); });
        var no = button('hr-tailscale-new-key', 'data-tailscale-new-key-cancel', WORDS.cancel);
        no.addEventListener('click', function () { actions.cancel(); });
        row.appendChild(yes);
        row.appendChild(no);
    } else {
        var busy = phase === 'busy';
        var make = button('hr-tailscale-new-key', 'data-tailscale-new-key', busy ? WORDS.busy : WORDS.newKey);
        if (busy) { make.disabled = true; make.setAttribute('aria-busy', 'true'); }
        make.addEventListener('click', function () { actions.ask(); });
        row.appendChild(make);
    }
    step.appendChild(row);
    if (phase === 'done') {
        line(step, 'data-tailscale-new-key-done', WORDS.done, 'hr-tailscale-new-key-note').setAttribute('role', 'status');
    } else if (phase === 'failed') {
        line(step, 'data-tailscale-new-key-failed', WORDS.failed + (host.__newKey.message || ''),
            'hr-tailscale-new-key-note hr-tailscale-changed').setAttribute('role', 'alert');
    }
    return row;
}

/* POST the reset and hand back the answer: { ok, status, message }. */
function requestNewKey(fetchImpl) {
    return Promise.resolve()
        .then(function () {
            return fetchImpl(RESET_URL, { method: 'POST', cache: 'no-store', credentials: 'same-origin' });
        })
        .then(function (res) {
            return Promise.resolve(res && typeof res.json === 'function' ? res.json() : null)
                .then(function (body) {
                    var ok = !!(res && res.ok && body && body.ok);
                    var message = (body && (body.problem || body.error)) || '';
                    return { ok: ok, status: ok ? body : null, message: message };
                });
        })
        .catch(function () { return { ok: false, status: null, message: '' }; });
}

export { WORDS, RESET_URL, linkFacts, paintFacts, paintNewKey, requestNewKey };
