/*
 * tsguide-2 (plan docs/PLANS/done/ide-phone/2026-09-22-tsguide2-steps-turn-green-
 * before-the-phone-ever-connects.md, D2-D4): the Tailscale guide's steps 5
 * and 6 say "Done" only after the PC has seen a phone arrive and sign in. Since
 * qrstep the two are one step 5 with the code in it and the sign-in as a line.
 *
 * The status the guide reads is the one GET /api/phonemode answers this PC:
 * the fixtures below carry every field it sends, phone_seen included.
 *
 * Run: node --test tests/settings_redesign/test_tsguide2_phone_arrival.js
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');
const { pathToFileURL } = require('url');
const { installDom } = require('./dom-shim');

const ROOT = path.join(__dirname, '..', '..');
const TAIL_REL = 'js/components/settings/settings-tailscale.js';
const KEY = 'SECRETKEYVALUE0123456789abcdef';
const NAME = 'sample-pc.tail0000.ts.net';

async function load(rel) {
    const file = path.join(ROOT, ...rel.split('/'));
    assert.ok(fs.existsSync(file), rel + ' is missing');
    return import(pathToFileURL(file).href + '?t=' + Date.now() + Math.random());
}

function textOf(n) {
    if (!n) return '';
    if (n.nodeType === 3) return n.textContent || n.data || '';
    let s = n._text || '';
    (n.children || []).forEach((c) => { s += ' ' + textOf(c); });
    return s;
}

function status(seen) {
    return {
        on: true,
        locked_by_launcher: false,
        locked_note: '',
        text: {},
        wifi_url: 'http://192.0.2.8:8765/?k=' + KEY,
        anywhere_url: 'http://' + NAME + ':8765/?k=' + KEY,
        loop_url: '',
        loop_problem: '',
        tailscale: { installed: true, ready: true, name: NAME, address: '100.101.102.103',
            source: 'cli', name_source: 'cli' },
        phone_seen: seen || { reached_at: null, signed_in_at: null }
    };
}

function offStatus() {
    return {
        on: false, locked_by_launcher: false, locked_note: '', text: {},
        wifi_url: '', anywhere_url: '', loop_url: '', loop_problem: '',
        tailscale: { installed: false, ready: false, name: null, address: null,
            source: null, name_source: null },
        phone_seen: { reached_at: null, signed_in_at: null }
    };
}

function step(host, id) {
    return host.querySelector('[data-tailscale-step="' + id + '"]');
}

function pill(host, id) {
    return step(host, id).querySelector('[data-tailscale-pill]');
}

const REACHED = Date.UTC(2026, 8, 22, 18, 40);
const SIGNED = Date.UTC(2026, 8, 22, 18, 41);

// qrstep D3 (2026-09-22): the old step 6 ("Enter the phone key") is now a
// status line in step 5 -- one scan of the code opens the IDE AND signs the
// phone in. What these pinned about step 6 is pinned here about that line.
test('D4-1. with no phone seen, step 5 is NOT done -- it waits for the phone -- and claims no sign-in', async () => {
    installDom();
    const tail = await load(TAIL_REL);
    const host = document.createElement('div');
    tail.renderTailscaleGuide(host, status());
    assert.notEqual(pill(host, 'address').getAttribute('data-pill'), 'done',
        'step 5 says Done before any phone reached this PC');
    assert.equal(pill(host, 'address').getAttribute('data-pill'), 'waiting');
    assert.equal(pill(host, 'address').textContent, 'Waiting for your phone');
    assert.equal(step(host, 'address').querySelector('[data-tailscale-signed-in]'), null,
        'a sign-in before any phone signed in');
    // The steps the PC CAN check alone are untouched.
    ['install', 'same-account', 'launcher', 'name'].forEach((id) => {
        assert.equal(pill(host, id).getAttribute('data-pill'), 'done', id);
    });
});

// phonelink D6 (2026-09-22) supersedes ruling 3 for step 5: it is green only
// while a phone that PASSED THE GATE is open on the IDE now (phone_link.open_now),
// so it may say "your phone" -- it held the key.
test('D4-2. with both times and the phone open now, step 5 is open and says so, sign-in time included', async () => {
    installDom();
    const tail = await load(TAIL_REL);
    const host = document.createElement('div');
    const s = status({ reached_at: REACHED, signed_in_at: SIGNED, last_seen_at: SIGNED });
    s.phone_link = { open_now: true, key_made_at: null, address_made_at: null,
        address_changed: false, signed_in_until: null };
    tail.renderTailscaleGuide(host, s);
    assert.equal(pill(host, 'address').getAttribute('data-pill'), 'open');
    const five = step(host, 'address').querySelector('[data-tailscale-seen]');
    const signed = step(host, 'address').querySelector('[data-tailscale-signed-in]');
    assert.equal(five && five.textContent, 'Your phone is open on the IDE now.');
    const fiveAll = textOf(step(host, 'address'));
    assert.ok(/turns green while your phone has the IDE open/.test(fiveAll), 'step 5 help: ' + fiveAll);
    assert.ok(signed && /Your phone signed in at \S/.test(signed.textContent), textOf(signed));
});

test('D4-3. a phone that reached the PC but was refused: step 5 still waiting, no sign-in claimed (phonelink D6)', async () => {
    installDom();
    const tail = await load(TAIL_REL);
    const host = document.createElement('div');
    tail.renderTailscaleGuide(host, status({ reached_at: REACHED, signed_in_at: null }));
    assert.equal(pill(host, 'address').getAttribute('data-pill'), 'waiting');
    assert.equal(step(host, 'address').querySelector('[data-tailscale-signed-in]'), null,
        'step 5 claims a sign-in time it does not have');
});

test('D4-4. with phone mode off, nothing is waiting on a phone yet', async () => {
    installDom();
    const tail = await load(TAIL_REL);
    const host = document.createElement('div');
    tail.renderTailscaleGuide(host, offStatus());
    assert.equal(pill(host, 'address').getAttribute('data-pill'), 'not-yet');
    assert.equal(step(host, 'key'), null, 'the old step 6 came back');
});

// SUPERVISOR addendum 1 (phonelink): the guide refreshes itself, so the help
// line says the check comes back by itself rather than pointing at a button.
test('D4-5. the help line says a restart clears the sign-in time and it comes back by itself', async () => {
    installDom();
    const tail = await load(TAIL_REL);
    const host = document.createElement('div');
    tail.renderTailscaleGuide(host, status());
    const help = textOf(step(host, 'address').querySelector('.hr-tailscale-help'));
    assert.ok(/restart/i.test(help), 'step 5 help does not say a restart clears it: ' + help);
    assert.ok(/by itself/.test(help) && !/Check again/.test(help), 'step 5 help: ' + help);
});

test('D4-6. Check again re-reads the times', async () => {
    installDom();
    const tail = await load(TAIL_REL);
    const host = document.createElement('div');
    let calls = 0;
    const fetchImpl = async () => {
        calls += 1;
        const body = calls === 1 ? status()
            : status({ reached_at: REACHED, signed_in_at: SIGNED });
        return { ok: true, status: 200, json: async () => body };
    };
    await tail.loadAndRender(host, fetchImpl);
    assert.equal(step(host, 'address').querySelector('[data-tailscale-signed-in]'), null);
    await tail.recheck(host);
    assert.equal(calls, 2);
    assert.ok(step(host, 'address').querySelector('[data-tailscale-signed-in]'), 'the re-read sign-in is not shown');
});

// qrstep D1: the code is in step 5 without a button in front of it.
test('D4-7. step 5 shows the code from the code route without being asked; the key is never text', async () => {
    installDom();
    const tail = await load(TAIL_REL);
    const host = document.createElement('div');
    tail.renderTailscaleGuide(host, status());
    const five = step(host, 'address');
    assert.equal(host.querySelector('[data-tailscale-show-code]'), null, 'the code is behind a button');
    const img = five.querySelector('img');
    assert.ok(img, 'step 5 drew no code');
    assert.ok(/^\/api\/phonemode\/qr\?which=anywhere(&|$)/.test(img.getAttribute('src')),
        'the code is not the from-anywhere code route: ' + img.getAttribute('src'));
    assert.ok(img.getAttribute('alt'), 'the code has no alt text');
    const caption = textOf(five.querySelector('[data-tailscale-code]'));
    assert.ok(caption.indexOf('Point your phone\'s camera at this code.') !== -1, caption);
    const blob = textOf(host);
    assert.equal(blob.indexOf(KEY), -1, 'the key was painted');
    assert.equal(blob.indexOf('?k='), -1, 'an address with the key was painted');
});

test('D4-8. a code that will not draw says where to find it instead of a broken picture', async () => {
    installDom();
    const tail = await load(TAIL_REL);
    const host = document.createElement('div');
    tail.renderTailscaleGuide(host, status());
    const five = step(host, 'address');
    const img = five.querySelector('img');
    img.dispatchEvent({ type: 'error' });
    assert.equal(five.querySelector('img'), null, 'a broken picture was left in place');
    assert.ok(/Phone mode/.test(textOf(five.querySelector('[data-tailscale-code]'))),
        'no sentence replaced the code that did not draw');
});

test('D4-9. no code when there is no from-anywhere code to show', async () => {
    installDom();
    const tail = await load(TAIL_REL);
    const host = document.createElement('div');
    tail.renderTailscaleGuide(host, offStatus());
    assert.equal(step(host, 'address').querySelector('[data-tailscale-code]'), null,
        'a code that does not exist was drawn');
});

test('D4-10 (phoneparity). on the phone the guide reads the real status, step 4 included', async () => {
    // Until 2026-09-23 the route refused the phone and step 5 said "bookmark
    // this page" while steps 1-4 read "can't detect". The route now answers
    // the phone with the same status as the PC, so the phone sees the checks.
    installDom();
    const tail = await load(TAIL_REL);
    const host = document.createElement('div');
    await tail.loadAndRender(host, async () => ({ ok: true, status: 200, json: async () => status() }),
        { schedule: () => 0 });
    assert.equal(textOf(host).indexOf('You are on your phone'), -1, textOf(host));
    ['install', 'same-account', 'launcher', 'name'].forEach((id) => {
        assert.equal(pill(host, id).getAttribute('data-pill'), 'done', id);
    });
    assert.ok(textOf(step(host, 'name')).indexOf(NAME) !== -1, 'step 4 shows the name');
});

test('D4-11. a plain refusal or a failed read is still "cannot detect" everywhere', async () => {
    installDom();
    const tail = await load(TAIL_REL);
    const host = document.createElement('div');
    await tail.loadAndRender(host, async () => ({ ok: false, status: 403, json: async () => ({ ok: false }) }));
    ['install', 'same-account', 'launcher', 'name', 'address'].forEach((id) => {
        assert.equal(pill(host, id).getAttribute('data-pill'), 'cannot-detect', id);
    });
    assert.equal(textOf(host).indexOf('You are on your phone now'), -1);
});
