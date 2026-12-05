/*
 * phonelink (plan docs/PLANS/done/ide-phone/2026-09-22-phonelink-the-phone-address-
 * says-bookmark-me.md, D2, D4, D6, D7, and the SUPERVISOR addendum): step 5 of
 * the Tailscale guide says "bookmark me", when the address was made, how long
 * the phone stays signed in and what changes the address; it is green only
 * while the phone is OPEN on the IDE; it refreshes itself; and "Make a new key"
 * updates the address, the code and "Address made" in place.
 *
 * The fixtures carry every field GET /api/phonemode sends this PC, phone_seen
 * and phone_link included. Fixture values only: no real key, no real name.
 *
 * Run: node --test tests/settings_redesign/test_phonelink_step5.js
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
const NOW = Date.UTC(2026, 8, 22, 19, 0);
const MADE = Date.UTC(2026, 8, 20, 15, 30);
const UNTIL = Date.UTC(2026, 9, 22, 19, 0);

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

function status(link, seen) {
    return {
        on: true, locked_by_launcher: false, locked_note: '', text: {},
        wifi_url: 'http://192.0.2.8:8765/?k=' + KEY,
        anywhere_url: 'http://' + NAME + ':8765/?k=' + KEY,
        loop_url: '', loop_problem: '',
        tailscale: { installed: true, ready: true, name: NAME, address: '100.101.102.103',
            source: 'cli', name_source: 'cli' },
        phone_seen: Object.assign({ reached_at: null, signed_in_at: null, last_seen_at: null }, seen || {}),
        phone_link: Object.assign({ open_now: false, key_made_at: MADE, address_made_at: MADE,
            address_changed: false, signed_in_until: null }, link || {})
    };
}

function offStatus() {
    return {
        on: false, locked_by_launcher: false, locked_note: '', text: {},
        wifi_url: '', anywhere_url: '', loop_url: '', loop_problem: '',
        tailscale: { installed: false, ready: false, name: null, address: null,
            source: null, name_source: null },
        phone_seen: { reached_at: null, signed_in_at: null, last_seen_at: null },
        phone_link: { open_now: false, key_made_at: null, address_made_at: null,
            address_changed: false, signed_in_until: null }
    };
}

const step = (host, id) => host.querySelector('[data-tailscale-step="' + id + '"]');
const pill = (host, id) => step(host, id).querySelector('[data-tailscale-pill]');
const five = (host) => step(host, 'address');

function answer(body) {
    return { ok: true, status: 200, json: async () => body };
}

test('D2. step 5 says bookmark it, when it was made, how long the phone stays signed in, what changes it', async () => {
    installDom();
    const tail = await load(TAIL_REL);
    const host = document.createElement('div');
    tail.renderTailscaleGuide(host, status({ signed_in_until: UNTIL }, { last_seen_at: NOW - 600000, signed_in_at: NOW - 900000 }));
    const blob = textOf(five(host));
    assert.ok(blob.indexOf('Bookmark this page on your phone -- open it any time phone mode is on, no need to scan again.') !== -1, blob);
    const made = five(host).querySelector('[data-tailscale-made]');
    assert.ok(made && /^Address made: \S/.test(made.textContent), textOf(made));
    assert.ok(made.textContent.indexOf('before this was tracked') === -1);
    const until = five(host).querySelector('[data-tailscale-until]');
    assert.ok(until && /^Your phone stays signed in until \S.* and renews each time you open it\.$/.test(until.textContent), textOf(until));
    assert.ok(blob.indexOf('This address only changes if you make a new key or rename this computer in Tailscale; then scan the new code and replace your bookmark.') !== -1, blob);
    assert.equal(blob.indexOf(KEY), -1, 'the key was painted');
    assert.equal(blob.indexOf('?k='), -1, 'an address with the key was painted');
});

test('D2/D3. an older key says it was made before this was tracked; no sign-in yet says 30 days', async () => {
    installDom();
    const tail = await load(TAIL_REL);
    const host = document.createElement('div');
    tail.renderTailscaleGuide(host, status({ key_made_at: null, address_made_at: null }));
    const made = five(host).querySelector('[data-tailscale-made]');
    assert.equal(made.textContent, 'Address made: before this was tracked.');
    const until = five(host).querySelector('[data-tailscale-until]');
    assert.equal(until.textContent, 'Your phone stays signed in for 30 days after you last open it, and renews each time you open it.');
});

test('D2. the address facts are not shown when there is no address', async () => {
    installDom();
    const tail = await load(TAIL_REL);
    const host = document.createElement('div');
    tail.renderTailscaleGuide(host, offStatus());
    assert.equal(five(host).querySelector('[data-tailscale-made]'), null);
    assert.equal(textOf(five(host)).indexOf('Bookmark this page'), -1);
});

test('D6. green only while the phone is open now', async () => {
    installDom();
    const tail = await load(TAIL_REL);
    const host = document.createElement('div');
    tail.renderTailscaleGuide(host, status({ open_now: true }, { last_seen_at: NOW - 3000, signed_in_at: NOW - 60000, reached_at: NOW - 60000 }));
    assert.equal(pill(host, 'address').getAttribute('data-pill'), 'open');
    assert.equal(pill(host, 'address').textContent, 'Open now');
    const seen = five(host).querySelector('[data-tailscale-seen]');
    assert.equal(seen && seen.textContent, 'Your phone is open on the IDE now.');
});

test('D6. a phone that closed is neutral, not red, and says when it was last seen', async () => {
    installDom();
    const tail = await load(TAIL_REL);
    const host = document.createElement('div');
    tail.renderTailscaleGuide(host, status({ open_now: false }, { last_seen_at: NOW - 600000, signed_in_at: NOW - 900000, reached_at: NOW - 900000 }));
    const p = pill(host, 'address');
    assert.equal(p.getAttribute('data-pill'), 'away');
    assert.equal(p.textContent, 'Not open now');
    assert.ok(!/cannot-detect|not-yet|done/.test(p.className), p.className);
    const seen = five(host).querySelector('[data-tailscale-seen]');
    assert.ok(seen && /^Not open on your phone right now -- last seen \S/.test(seen.textContent), textOf(seen));
});

test('D6. never seen says Waiting for your phone, even after another device reached the PC', async () => {
    installDom();
    const tail = await load(TAIL_REL);
    const host = document.createElement('div');
    tail.renderTailscaleGuide(host, status({}, { reached_at: NOW - 60000 }));
    assert.equal(pill(host, 'address').getAttribute('data-pill'), 'waiting');
    assert.equal(pill(host, 'address').textContent, 'Waiting for your phone');
});

test('D4. a renamed computer turns step 5 amber and says to replace the bookmark', async () => {
    installDom();
    const tail = await load(TAIL_REL);
    const host = document.createElement('div');
    tail.renderTailscaleGuide(host, status({ address_changed: true, open_now: true }, { last_seen_at: NOW }));
    const p = pill(host, 'address');
    assert.equal(p.getAttribute('data-pill'), 'changed');
    assert.equal(p.textContent, 'Address changed');
    const note = five(host).querySelector('[data-tailscale-changed]');
    assert.equal(note && note.textContent, 'Your computer\'s address changed -- scan the new code and replace your bookmark.');
    const host2 = document.createElement('div');
    tail.renderTailscaleGuide(host2, status({ address_changed: false }));
    assert.equal(five(host2).querySelector('[data-tailscale-changed]'), null, 'amber with nothing changed');
});

// qrstep D3: the old step 6's help line moved into step 5 with it.
test('addendum 1. the sign-in help no longer sends the person to Check again', async () => {
    installDom();
    const tail = await load(TAIL_REL);
    const host = document.createElement('div');
    tail.renderTailscaleGuide(host, status());
    const help = textOf(five(host).querySelector('.hr-tailscale-help'));
    assert.ok(!/Check again/.test(help), help);
    assert.ok(/restart/i.test(help) && /by itself/.test(help), help);
});

function attach(host) {
    document.body.appendChild(host);
    return host;
}

test('D6. the guide refreshes itself while it is open, without a Checking flash, and stops when closed', async () => {
    installDom();
    const tail = await load(TAIL_REL);
    const host = attach(document.createElement('div'));
    const queued = [];
    let body = status();
    let calls = 0;
    const fetchImpl = async () => { calls += 1; return answer(body); };
    await tail.loadAndRender(host, fetchImpl, { schedule: (fn, ms) => { queued.push({ fn, ms }); } });
    assert.equal(calls, 1);
    assert.equal(queued.length, 1, 'no refresh was scheduled');
    assert.ok(queued[0].ms > 0 && queued[0].ms <= 10000, 'refresh every ' + queued[0].ms + 'ms');
    assert.equal(pill(host, 'address').getAttribute('data-pill'), 'waiting');

    body = status({ open_now: true }, { last_seen_at: NOW, signed_in_at: NOW, reached_at: NOW });
    const guideBefore = host.querySelector('[data-tailscale-guide]');
    await queued.shift().fn();
    assert.equal(calls, 2);
    assert.equal(pill(host, 'address').getAttribute('data-pill'), 'open', 'the refresh did not repaint');
    assert.notEqual(host.querySelector('[data-tailscale-guide]'), guideBefore);
    assert.equal(queued.length, 1, 'the refresh did not keep going');

    // Nothing changed: no repaint, so nothing the person is looking at moves.
    const guideSame = host.querySelector('[data-tailscale-guide]');
    await queued.shift().fn();
    assert.equal(host.querySelector('[data-tailscale-guide]'), guideSame, 'an unchanged answer repainted');

    // Settings closed: the next tick stops.
    document.body.removeChild(host);
    const before = calls;
    await queued.shift().fn();
    assert.equal(calls, before, 'a closed guide kept asking the PC');
    assert.equal(queued.length, 0, 'a closed guide kept scheduling');
});

// qrstep D1: the code is always on screen in step 5 while phone mode is on,
// so what this pins now is that a refresh keeps it there and redraws it.
test('D6. the code stays on screen across a refresh, and a new address redraws it', async () => {
    installDom();
    const tail = await load(TAIL_REL);
    const host = attach(document.createElement('div'));
    const queued = [];
    let body = status();
    await tail.loadAndRender(host, async () => answer(body), { schedule: (fn) => { queued.push(fn); } });
    const firstSrc = five(host).querySelector('img').getAttribute('src');
    body = status({ address_made_at: MADE + 60000, key_made_at: MADE + 60000 });
    await new Promise((r) => setTimeout(r, 2));
    await queued.shift()();
    const img = five(host).querySelector('img');
    assert.ok(img, 'the refresh took the code off the screen');
    assert.notEqual(img.getAttribute('src'), firstSrc, 'the code was not redrawn for the new key');
    assert.equal(host.querySelector('[data-tailscale-show-code]'), null, 'the code is behind a button again');
    document.body.removeChild(host);
});

test('D7. Make a new key asks once, makes the key, and updates everything in place', async () => {
    installDom();
    const tail = await load(TAIL_REL);
    const host = attach(document.createElement('div'));
    const posts = [];
    let made = MADE;
    const fetchImpl = async (url, init) => {
        if (init && init.method === 'POST') {
            posts.push(url);
            made = NOW;
            return answer(Object.assign(status({ key_made_at: made, address_made_at: made }), { ok: true, problem: '' }));
        }
        return answer(status({ key_made_at: made, address_made_at: made }));
    };
    await tail.loadAndRender(host, fetchImpl, { schedule: () => {} });
    const button = five(host).querySelector('[data-tailscale-new-key]');
    assert.ok(button, 'step 5 has no Make a new key button');
    assert.equal(button.textContent, 'Make a new key');
    const madeBefore = five(host).querySelector('[data-tailscale-made]').textContent;

    button.click();
    assert.equal(posts.length, 0, 'the key changed without asking');
    const confirm = five(host).querySelector('[data-tailscale-new-key-confirm]');
    const cancel = five(host).querySelector('[data-tailscale-new-key-cancel]');
    assert.ok(confirm && cancel, 'no confirm step');
    assert.ok(/bookmark/.test(textOf(five(host).querySelector('[data-tailscale-new-key-ask]'))));

    cancel.click();
    assert.equal(posts.length, 0);
    assert.equal(five(host).querySelector('[data-tailscale-new-key-confirm]'), null, 'cancel left the question up');

    five(host).querySelector('[data-tailscale-new-key]').click();
    await five(host).querySelector('[data-tailscale-new-key-confirm]').click();
    await new Promise((r) => setTimeout(r, 5));
    assert.deepEqual(posts, ['/api/phonemode/reset']);
    const madeAfter = five(host).querySelector('[data-tailscale-made]').textContent;
    assert.notEqual(madeAfter, madeBefore, 'Address made did not update');
    const done = five(host).querySelector('[data-tailscale-new-key-done]');
    assert.ok(done && /scan the new code/i.test(done.textContent) && /bookmark/.test(done.textContent), textOf(done));
    assert.ok(five(host).querySelector('img'), 'the new code was not put in front of the person');
    assert.equal(textOf(host).indexOf(KEY), -1, 'the key was painted');
    document.body.removeChild(host);
});

test('D7. a refused new key says why and changes nothing on screen', async () => {
    installDom();
    const tail = await load(TAIL_REL);
    const host = attach(document.createElement('div'));
    const fetchImpl = async (url, init) => {
        if (init && init.method === 'POST') {
            return answer(Object.assign(status(), { ok: false, problem: 'Phone mode is off, so there is no key to reset.' }));
        }
        return answer(status());
    };
    await tail.loadAndRender(host, fetchImpl, { schedule: () => {} });
    five(host).querySelector('[data-tailscale-new-key]').click();
    await five(host).querySelector('[data-tailscale-new-key-confirm]').click();
    await new Promise((r) => setTimeout(r, 5));
    const failed = five(host).querySelector('[data-tailscale-new-key-failed]');
    assert.ok(failed && /no key to reset/.test(failed.textContent), textOf(failed));
    document.body.removeChild(host);
});

test('D7. no Make a new key when phone mode is off', async () => {
    installDom();
    const tail = await load(TAIL_REL);
    const host = document.createElement('div');
    tail.renderTailscaleGuide(host, offStatus());
    assert.equal(five(host).querySelector('[data-tailscale-new-key]'), null);
});

test('addendum 2 (phoneparity + phoneview). the phone reads the real status; the code stays on the PC', async () => {
    // The route answers the phone as it answers the PC and says which one
    // asked (at_this_pc, from the connection). The phone keeps every check the
    // PC sees, step 4 and step 5's "Open now" included; only the code gives way
    // to "bookmark this page" (SUPERVISOR ruling 2026-09-24: a code on the
    // phone is a picture of the screen the person is holding).
    installDom();
    global.window.location = { hostname: NAME, href: 'http://' + NAME + ':8765/' };
    const tail = await load(TAIL_REL);
    const phone = document.createElement('div');
    await tail.loadAndRender(phone, async () => answer(Object.assign(status({ open_now: true }), { at_this_pc: false })),
        { schedule: () => {} });
    const blob = textOf(phone);
    assert.equal(pill(phone, 'name').getAttribute('data-pill'), 'done', 'step 4 reads the real name');
    assert.ok(blob.indexOf(NAME) !== -1, 'step 4 shows the name the status carries');
    assert.equal(pill(phone, 'address').getAttribute('data-pill'), 'open', 'step 5 on the phone that is open');
    assert.equal(five(phone).querySelector('img'), null, 'the phone was shown the code to scan');
    assert.equal(five(phone).querySelector('[data-tailscale-code]'), null);
    assert.equal(five(phone).querySelector('[data-tailscale-type-toggle]'), null, 'the phone was offered the typed path');
    assert.ok(five(phone).querySelector('[data-tailscale-bookmark]'), 'no bookmark line on the phone');
    assert.equal(textOf(five(phone)).indexOf('You are on your phone now'), -1, 'the bookmark line was said twice');
    assert.ok(phone.querySelector('[data-tailscale-on-phone]'), 'the intro is not marked as the phone view');
    assert.ok(five(phone).querySelector('[data-tailscale-seen]'), 'the Open now line is gone on the phone');
    assert.equal(phone.querySelector('[data-tailscale-failed]'), null);
    // Arrived over the tailnet: steps 1-3 say the phone's arrival proves its half.
    ['install', 'same-account', 'launcher'].forEach((id) => {
        assert.equal(pill(phone, id).getAttribute('data-pill'), 'done', id);
        assert.ok(step(phone, id).querySelector('[data-tailscale-phone-reason]'), id);
    });
    // Control, the other polarity: the same status at the PC draws the code.
    for (const pc of [true, undefined]) {
        const host = document.createElement('div');
        const body = status({ open_now: true });
        if (pc !== undefined) body.at_this_pc = pc;
        await tail.loadAndRender(host, async () => answer(body), { schedule: () => {} });
        assert.ok(five(host).querySelector('[data-tailscale-code]') && five(host).querySelector('img'), 'no code at the PC (at_this_pc=' + pc + ')');
        assert.equal(host.querySelector('[data-tailscale-on-phone]'), null);
        assert.equal(host.querySelector('[data-tailscale-phone-reason]'), null);
    }
    delete global.window.location;
    // A refusal that says "not this PC" is still the phone (phoneview's view);
    // one that says "this PC" or nothing is only a failed read.
    const refused = document.createElement('div');
    await tail.loadAndRender(refused, async () => ({
        ok: false, status: 403, json: async () => ({ ok: false, at_this_pc: false, this_pc: false })
    }), { schedule: () => {} });
    assert.ok(textOf(refused).indexOf('You are on your phone now -- bookmark this page.') !== -1);
    assert.equal(refused.querySelector('img'), null);
    for (const body of [{ ok: false, at_this_pc: false, this_pc: true }, { ok: false }]) {
        const host = document.createElement('div');
        await tail.loadAndRender(host, async () => ({ ok: false, status: 403, json: async () => body }),
            { schedule: () => {} });
        assert.ok(host.querySelector('[data-tailscale-failed]'), JSON.stringify(body));
        assert.equal(textOf(host).indexOf('You are on your phone'), -1, JSON.stringify(body));
    }
});

// ------------------------------------------------ addendum 3: step 3's switch
// The LA: "there should be an on/off button right there in the settings". It is
// the top bar's own call (window.PhoneMode.turnOn/turnOff) and its busy state.

function fakePhoneMode(opts) {
    const calls = [];
    let release = null;
    const pm = {
        busy: !!(opts && opts.busy),
        isBusy() { return pm.busy; },
        turnOn() { calls.push('on'); return pending(); },
        turnOff() { calls.push('off'); return pending(); },
        refresh() { return Promise.resolve(null); },
        announce() {}
    };
    function pending() {
        pm.busy = true;
        return new Promise((resolve) => { release = () => { pm.busy = false; resolve(null); }; });
    }
    return { pm, calls, finish: () => release && release() };
}

const three = (host) => step(host, 'launcher');
const switchOf = (host) => three(host).querySelector('[data-tailscale-switch]');
const tick = () => new Promise((r) => setTimeout(r, 5));

test('addendum 3. step 3 carries the phone mode switch, and it flips through PhoneMode', async () => {
    installDom();
    const fake = fakePhoneMode();
    window.PhoneMode = fake.pm;
    try {
        const tail = await load(TAIL_REL);
        const host = attach(document.createElement('div'));
        let on = false;
        const fetchImpl = async () => answer(on ? status() : offStatus());
        await tail.loadAndRender(host, fetchImpl, { schedule: () => {} });
        let button = switchOf(host);
        assert.ok(button, 'step 3 has no on/off switch');
        assert.equal(button.textContent, 'Turn phone mode on');
        assert.equal(button.getAttribute('data-state'), 'off');
        assert.equal(button.disabled, false);

        button.click();
        assert.deepEqual(fake.calls, ['on'], 'the switch did not make the top bar\'s call');
        button = switchOf(host);
        assert.equal(button.textContent, 'Working...', 'no busy state while it flips');
        assert.equal(button.disabled, true);
        assert.equal(button.getAttribute('aria-busy'), 'true');
        button.click();
        assert.deepEqual(fake.calls, ['on'], 'a second press while busy flipped again');

        on = true;
        fake.finish();
        await tick();
        button = switchOf(host);
        assert.equal(pill(host, 'launcher').getAttribute('data-pill'), 'done', 'step 3 did not turn green');
        assert.equal(button.textContent, 'Turn phone mode off');
        assert.equal(button.getAttribute('data-state'), 'on');
        assert.equal(three(host).querySelector('[data-tailscale-switch-failed]'), null);

        button.click();
        assert.deepEqual(fake.calls, ['on', 'off']);
        on = false;
        fake.finish();
        await tick();
        assert.equal(pill(host, 'launcher').getAttribute('data-pill'), 'not-yet');
        assert.equal(switchOf(host).textContent, 'Turn phone mode on');
        assert.equal(textOf(host).indexOf(KEY), -1, 'the key was painted');
        document.body.removeChild(host);
    } finally {
        delete window.PhoneMode;
    }
});

test('phoneparity. Off answered No on the phone is a cancel, never "did not turn off"', async () => {
    // PhoneMode.turnOff on the phone asks first; a No resolves { declined: true }
    // and nothing is sent. The guide must not report that as a failure (walk
    // screenshot run1 06 did). The control: the same unmoved state with no
    // decline DOES say it did not turn off.
    installDom();
    const tail = await load(TAIL_REL);
    for (const declined of [true, false]) {
        window.PhoneMode = {
            isBusy() { return false; },
            turnOn() { return Promise.resolve(null); },
            turnOff() { return Promise.resolve(declined ? { on: true, declined: true } : null); },
            refresh() { return Promise.resolve(null); },
            announce() {}
        };
        try {
            const host = attach(document.createElement('div'));
            await tail.loadAndRender(host, async () => answer(status()), { schedule: () => {} });
            switchOf(host).click();
            await tick();
            await tick();
            const failed = three(host).querySelector('[data-tailscale-switch-failed]');
            if (declined) assert.equal(failed, null, 'a No was reported as a failure: ' + textOf(failed));
            else assert.ok(failed && /did not turn off/.test(failed.textContent), 'control: ' + textOf(failed));
            document.body.removeChild(host);
        } finally {
            delete window.PhoneMode;
        }
    }
});

test('phoneparity (ruling 2026-09-23). Off on the phone asks inline, caret on Cancel; never confirm()', async () => {
    // The same pattern as Make a new key: the question replaces the switch,
    // Cancel has the caret (a Yes cannot be undone from the phone), a No puts
    // the switch back and sends nothing, a Yes flips with { confirmed: true }.
    // The control: at the PC (offNeedsAsk false) Off flips at once, no ask.
    installDom();
    const tail = await load(TAIL_REL);
    for (const onPhone of [true, false]) {
        const calls = [];
        window.confirm = () => { throw new Error('the browser confirm() was used'); };
        window.PhoneMode = {
            isBusy() { return false; },
            turnOn() { calls.push(['on']); return Promise.resolve(null); },
            turnOff(opts) { calls.push(['off', opts]); return Promise.resolve({ on: false }); },
            offNeedsAsk() { return onPhone; },
            offAskWords() {
                return { ask: 'Turn phone mode off? This phone will lose the IDE until phone mode is turned back on at the PC.',
                    yes: 'Yes, turn it off', cancel: 'Cancel' };
            },
            refresh() { return Promise.resolve(null); },
            announce() {}
        };
        try {
            const host = attach(document.createElement('div'));
            await tail.loadAndRender(host, async () => answer(status()), { schedule: () => {} });
            switchOf(host).click();
            await tick();
            if (!onPhone) {
                assert.deepEqual(calls, [['off', undefined]], 'control: at the PC Off flips at once');
                assert.equal(three(host).querySelector('[data-tailscale-off-ask]'), null, 'control: asked at the PC');
                document.body.removeChild(host);
                continue;
            }
            assert.deepEqual(calls, [], 'the first press on the phone sent Off');
            const ask = three(host).querySelector('[data-tailscale-off-ask]');
            assert.ok(ask && /This phone will lose the IDE/.test(textOf(ask)), 'no inline ask: ' + textOf(three(host)));
            assert.equal(switchOf(host), null, 'the ask replaces the switch');
            const cancel = three(host).querySelector('[data-tailscale-off-cancel]');
            assert.equal(document.activeElement, cancel, 'the caret is not on Cancel');
            cancel.click();
            await tick();
            assert.deepEqual(calls, [], 'Cancel sent Off');
            assert.equal(three(host).querySelector('[data-tailscale-off-ask]'), null, 'Cancel left the ask up');
            assert.equal(document.activeElement, switchOf(host), 'the caret did not go back to the switch');
            assert.equal(three(host).querySelector('[data-tailscale-switch-failed]'), null, 'a No read as a failure');
            switchOf(host).click();
            await tick();
            three(host).querySelector('[data-tailscale-off-confirm]').click();
            await tick();
            assert.deepEqual(calls, [['off', { confirmed: true }]], 'a Yes did not flip with the answer');
            document.body.removeChild(host);
        } finally {
            delete window.PhoneMode;
            delete window.confirm;
        }
    }
});

test('addendum 3. a switch that did not move says so, and a flip elsewhere shows busy', async () => {
    installDom();
    const fake = fakePhoneMode();
    window.PhoneMode = fake.pm;
    try {
        const tail = await load(TAIL_REL);
        const host = attach(document.createElement('div'));
        await tail.loadAndRender(host, async () => answer(offStatus()), { schedule: () => {} });
        switchOf(host).click();
        fake.finish();
        await tick();
        const failed = three(host).querySelector('[data-tailscale-switch-failed]');
        assert.ok(failed && /did not turn on/.test(failed.textContent), textOf(failed));
        assert.equal(failed.getAttribute('role'), 'alert');
        assert.equal(switchOf(host).disabled, false, 'the switch stayed dead after a failure');

        // The top bar's switch mid-flip: the guide's copy of it is busy too.
        fake.pm.busy = true;
        const host2 = document.createElement('div');
        tail.renderTailscaleGuide(host2, offStatus());
        assert.equal(switchOf(host2).disabled, true);
        assert.equal(switchOf(host2).textContent, 'Working...');
        document.body.removeChild(host);
    } finally {
        delete window.PhoneMode;
    }
});

test('addendum 3. a launcher-held switch is disabled and says why', async () => {
    installDom();
    window.PhoneMode = fakePhoneMode().pm;
    try {
        const tail = await load(TAIL_REL);
        const host = document.createElement('div');
        const note = 'Phone mode was started by the launcher window. Close that window to turn it off.';
        tail.renderTailscaleGuide(host, Object.assign(status(), { locked_by_launcher: true, locked_note: note }));
        const button = switchOf(host);
        assert.equal(button.disabled, true, 'a launcher-held switch can be pressed');
        const why = three(host).querySelector('[data-tailscale-switch-locked]');
        assert.ok(why && why.textContent === note, textOf(why));
        // Not held: no reason left behind.
        const host2 = document.createElement('div');
        tail.renderTailscaleGuide(host2, status());
        assert.equal(switchOf(host2).disabled, false);
        assert.equal(three(host2).querySelector('[data-tailscale-switch-locked]'), null);
    } finally {
        delete window.PhoneMode;
    }
});

test('addendum 3. no switch on a refused or failed read, or without PhoneMode', async () => {
    installDom();
    window.PhoneMode = fakePhoneMode().pm;
    try {
        const tail = await load(TAIL_REL);
        const refused = (thisPc) => async () => ({ ok: false, status: 403,
            json: async () => ({ ok: false, at_this_pc: false, this_pc: thisPc }) });
        for (const fetchImpl of [refused(false), refused(true), async () => { throw new Error('down'); }]) {
            const host = document.createElement('div');
            await tail.loadAndRender(host, fetchImpl, { schedule: () => {} });
            assert.equal(switchOf(host), null, 'a switch was offered where it cannot work');
        }
        const host = document.createElement('div');
        tail.renderTailscaleGuide(host, offStatus());
        assert.ok(switchOf(host), 'positive control: the PC read does carry the switch');
        delete window.PhoneMode;
        const host2 = document.createElement('div');
        tail.renderTailscaleGuide(host2, offStatus());
        assert.equal(switchOf(host2), null, 'a switch with nothing behind it was offered');
    } finally {
        delete window.PhoneMode;
    }
});
