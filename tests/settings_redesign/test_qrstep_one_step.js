/*
 * qrstep (plan docs/PLANS/done/ide-phone/2026-09-22-qrstep-the-code-belongs-where-
 * the-phone-opens-the-ide.md, D1-D4): the code to scan lives in the step where
 * the phone opens the IDE. One scan opens the IDE AND signs the phone in, so
 * the guide no longer tells a person to type an address and only then offers
 * the thing that would have done it for them.
 *
 *   D1 one step, "Open the IDE on your phone", with the code shown in it --
 *      no button in front of it -- and the status lines beside it;
 *   D2 the typed path stays, behind "Or type the address instead";
 *   D3 the old step 6 is a status line in the same step; the steps renumber;
 *      on the phone itself the code gives way to "bookmark this page";
 *   D4 the guide's "Make a new key" and the Phone mode panel's button ask the
 *      same question in the same words (the panel half is in
 *      tests/test_phone_mode_components.js), and the amber state does not
 *      promise a sign-in the rename already ended.
 *
 * Every fixture is fictional: no real Tailscale name, address or key.
 *
 * Run: node --test tests/settings_redesign/test_qrstep_one_step.js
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
const LINK_REL = 'js/components/settings/settings-tailscale-link.js';
const KEY = 'SECRETKEYVALUE0123456789abcdef';
const NAME = 'sample-pc.tail0000.ts.net';
const SIGNED = Date.UTC(2026, 8, 22, 18, 41);

async function load(rel) {
    const file = path.join(ROOT, ...rel.split('/'));
    assert.ok(fs.existsSync(file), rel + ' is missing');
    return import(pathToFileURL(file).href + '?t=' + Date.now() + Math.random());
}

/* The ruled copy, read out of server/phonemode.py rather than retyped. */
function uiText() {
    const source = fs.readFileSync(path.join(ROOT, 'server', 'phonemode.py'), 'utf-8');
    const start = source.indexOf('UI_TEXT = {');
    const block = source.slice(start, source.indexOf('\n}\n', start));
    const out = {};
    const re = /"([a-z0-9_]+)":\s*((?:"(?:[^"\\]|\\.)*"\s*)+|\(\s*(?:"(?:[^"\\]|\\.)*"\s*)+\))/g;
    let m;
    while ((m = re.exec(block)) !== null) {
        const pieces = m[2].match(/"(?:[^"\\]|\\.)*"/g) || [];
        out[m[1]] = pieces.map((p) => JSON.parse(p)).join('');
    }
    return out;
}

function textOf(n) {
    if (!n) return '';
    if (n.nodeType === 3) return n.textContent || n.data || '';
    let s = n._text || '';
    (n.children || []).forEach((c) => { s += ' ' + textOf(c); });
    return s;
}

/* Every element under `root`, in document order. */
function flat(root) {
    const out = [];
    (function walk(n) { (n.children || []).forEach((c) => { out.push(c); walk(c); }); }(root));
    return out;
}

function status(extra) {
    return Object.assign({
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
        phone_seen: { reached_at: null, signed_in_at: null },
        phone_link: { open_now: false, address_made_at: null, address_changed: false,
            signed_in_until: null }
    }, extra || {});
}

function offStatus() {
    return status({ on: false, wifi_url: '', anywhere_url: '',
        tailscale: { installed: true, ready: true, name: NAME, address: '100.101.102.103',
            source: 'cli', name_source: 'cli' } });
}

function step(host, id) {
    return host.querySelector('[data-tailscale-step="' + id + '"]');
}

async function guide(st) {
    installDom();
    const tail = await load(TAIL_REL);
    const host = document.createElement('div');
    tail.renderTailscaleGuide(host, st);
    return { tail, host };
}

// ---------------------------------------------------------------- D1

test('D1-1. the steps are five, and step 5 is "Open the IDE on your phone"', async () => {
    const { tail, host } = await guide(status());
    assert.deepEqual(tail.STEPS.map((s) => s.id), ['install', 'same-account', 'launcher', 'name', 'address']);
    const nums = host.querySelectorAll('.hr-tailscale-step-num').map((n) => n.textContent);
    assert.deepEqual(nums, ['1', '2', '3', '4', '5']);
    assert.equal(step(host, 'key'), null, 'the old step 6 is still a step of its own');
    assert.equal(textOf(step(host, 'address').querySelector('.hr-tailscale-step-title')).trim(),
        'Open the IDE on your phone');
});

test('D1-2. the code is IN step 5, on screen without pressing anything, and says what one scan does', async () => {
    const { host } = await guide(status());
    const five = step(host, 'address');
    assert.equal(host.querySelector('[data-tailscale-show-code]'), null,
        'the code is still behind a button');
    const img = five.querySelector('img');
    assert.ok(img, 'step 5 has no code on screen');
    assert.ok(/^\/api\/phonemode\/qr\?which=anywhere(&|$)/.test(img.getAttribute('src')),
        'not the from-anywhere code route: ' + img.getAttribute('src'));
    assert.ok(img.getAttribute('alt'), 'the code has no alt text');
    const caption = textOf(five.querySelector('[data-tailscale-code]'));
    assert.ok(caption.indexOf('Point your phone\'s camera at this code. It opens the IDE and signs your phone in.') !== -1,
        caption);
    assert.equal(host.querySelectorAll('img').length, 1, 'the code is drawn more than once');
});

test('D1-3. the code comes BEFORE the typed address: the scan is the first thing step 5 offers', async () => {
    const { host } = await guide(status());
    const five = step(host, 'address');
    const order = flat(five);
    const code = order.indexOf(five.querySelector('[data-tailscale-code]'));
    const typed = order.indexOf(five.querySelector('[data-tailscale-type-toggle]'));
    assert.ok(code !== -1 && typed !== -1, 'code ' + code + ', typed ' + typed);
    assert.ok(code < typed, 'the typed address is offered before the code');
});

test('D1-4. the status lines sit beside the code in the same step', async () => {
    const { host } = await guide(status({
        phone_seen: { reached_at: SIGNED, signed_in_at: SIGNED, last_seen_at: Date.now() },
        phone_link: { open_now: true, address_made_at: SIGNED, address_changed: false,
            signed_in_until: SIGNED + 30 * 86400000 }
    }));
    const five = step(host, 'address');
    const beside = five.querySelector('[data-tailscale-open-facts]');
    assert.ok(beside, 'no status column beside the code');
    ['data-tailscale-seen', 'data-tailscale-signed-in', 'data-tailscale-bookmark',
        'data-tailscale-made', 'data-tailscale-until'].forEach((attr) => {
        assert.ok(beside.querySelector('[' + attr + ']'), attr + ' is not beside the code');
    });
    assert.ok(five.querySelector('[data-tailscale-new-key]'), 'Make a new key left step 5');
    assert.equal(textOf(beside.querySelector('[data-tailscale-seen]')).trim(), 'Your phone is open on the IDE now.');
});

test('D1-5. with phone mode off there is no code and nothing to type -- step 3 comes first', async () => {
    const { host } = await guide(offStatus());
    const five = step(host, 'address');
    assert.equal(five.querySelector('img'), null, 'a code was drawn with phone mode off');
    assert.equal(five.querySelector('[data-tailscale-code]'), null);
    assert.equal(five.querySelector('[data-tailscale-type-toggle]'), null);
    assert.equal(five.querySelector('[data-tailscale-pill]').getAttribute('data-pill'), 'not-yet');
});

test('D1-6. a code that will not draw leaves a sentence, never a broken picture', async () => {
    const { host } = await guide(status());
    const five = step(host, 'address');
    five.querySelector('img').dispatchEvent({ type: 'error' });
    assert.equal(five.querySelector('img'), null, 'a broken picture was left in place');
    const words = textOf(five.querySelector('[data-tailscale-code]'));
    assert.ok(/Phone mode/.test(words) && /type the address/i.test(words), words);
});

// ---------------------------------------------------------------- D2

test('D2-1. "Or type the address instead" opens the address, Copy, and where the key comes from', async () => {
    const { host } = await guide(status());
    const five = step(host, 'address');
    const toggle = five.querySelector('[data-tailscale-type-toggle]');
    assert.ok(toggle, 'no typed path');
    assert.equal(toggle.tagName, 'BUTTON');
    assert.equal(toggle.textContent, 'Or type the address instead');
    assert.equal(toggle.getAttribute('aria-expanded'), 'false');
    assert.equal(five.querySelector('[data-tailscale-value="address"]'), null,
        'the typed path is open before anyone asked');

    toggle.click();
    const opened = step(host, 'address');
    const again = opened.querySelector('[data-tailscale-type-toggle]');
    assert.equal(again.getAttribute('aria-expanded'), 'true');
    const panel = opened.querySelector('[data-tailscale-type-panel]');
    assert.ok(panel, 'the typed path did not open');
    assert.equal(textOf(panel.querySelector('[data-tailscale-value="address"]')).trim(),
        'http://' + NAME + ':8765/');
    assert.ok(panel.querySelector('[data-tailscale-copy="address"]'), 'no Copy for the address');
    assert.ok(textOf(panel).indexOf('Your phone will ask for the key from Phone mode (the phone icon in the PC\'s top bar).') !== -1,
        textOf(panel));

    again.click();
    assert.equal(step(host, 'address').querySelector('[data-tailscale-type-panel]'), null, 'it did not close');
    assert.equal(step(host, 'address').querySelector('[data-tailscale-type-toggle]').getAttribute('aria-expanded'), 'false');
});

test('D2-2. the typed path stays open through the guide refreshing itself', async () => {
    installDom();
    const tail = await load(TAIL_REL);
    const host = document.createElement('div');
    let n = 0;
    const fetchImpl = async () => {
        n += 1;
        const body = n === 1 ? status() : status({ phone_link: { open_now: true, address_made_at: SIGNED,
            address_changed: false, signed_in_until: null } });
        return { ok: true, status: 200, json: async () => body };
    };
    await tail.loadAndRender(host, fetchImpl, { schedule: () => 0 });
    step(host, 'address').querySelector('[data-tailscale-type-toggle]').click();
    await tail.recheck(host);
    assert.equal(n, 2);
    assert.ok(step(host, 'address').querySelector('[data-tailscale-type-panel]'),
        'a refresh closed what the person had open');
});

test('D2-3. neither path paints the key', async () => {
    const { host } = await guide(status());
    step(host, 'address').querySelector('[data-tailscale-type-toggle]').click();
    const blob = textOf(host);
    assert.equal(blob.indexOf(KEY), -1, 'the key was painted');
    assert.equal(blob.indexOf('?k='), -1, 'an address with the key was painted');
});

// ---------------------------------------------------------------- D3

test('D3-1. a phone that signed in is a status line in step 5; none before it has', async () => {
    const before = await guide(status());
    assert.equal(step(before.host, 'address').querySelector('[data-tailscale-signed-in]'), null,
        'a sign-in time the PC never saw');
    const after = await guide(status({ phone_seen: { reached_at: SIGNED, signed_in_at: SIGNED } }));
    const line = step(after.host, 'address').querySelector('[data-tailscale-signed-in]');
    assert.ok(line && /^Your phone signed in at \S.*\.$/.test(textOf(line).trim()), textOf(line));
});

test('D3-2. on the phone itself the code gives way to "bookmark this page"', async () => {
    // phoneview's rule (SUPERVISOR ruling 2026-09-24), both ways the phone can
    // be told: the route's real status saying at_this_pc: false (phoneparity),
    // and the older refusal shape. Neither draws the code or the typed path.
    installDom();
    const tail = await load(TAIL_REL);
    const answers = [
        async () => ({ ok: true, status: 200, json: async () => Object.assign(status(), { at_this_pc: false }) }),
        async () => ({ ok: false, status: 403,
            json: async () => ({ ok: false, error: 'refused', at_this_pc: false }) })
    ];
    for (const fetchImpl of answers) {
        const host = document.createElement('div');
        await tail.loadAndRender(host, fetchImpl, { schedule: () => 0 });
        const five = step(host, 'address');
        assert.equal(five.querySelector('img'), null, 'the phone was shown the code to scan');
        assert.equal(five.querySelector('[data-tailscale-type-toggle]'), null);
        // Said once: the status's own bookmark line, or -- with no status -- this one.
        const said = (textOf(five).indexOf('You are on your phone now -- bookmark this page.') !== -1 ? 1 : 0)
            + (five.querySelector('[data-tailscale-bookmark]') ? 1 : 0);
        assert.equal(said, 1, textOf(five));
        assert.equal(host.querySelector('[data-tailscale-failed]'), null);
        // The help line does not tell the phone to scan a code it is not shown.
        const help = textOf(five.querySelector('.hr-tailscale-help'));
        assert.ok(!/scan/i.test(help) && /by itself/.test(help), help);
    }
});

test('D3-3. the help line keeps the Wi-Fi test and says the sign-in check comes back by itself', async () => {
    const { host } = await guide(status());
    const help = textOf(step(host, 'address').querySelector('.hr-tailscale-help'));
    assert.ok(/Wi-Fi off/.test(help), help);
    assert.ok(/restart/i.test(help) && /by itself/.test(help), help);
    assert.ok(!/Check again/.test(help) && !/step 6/i.test(help), help);
});

test('D3-4. nothing in the guide still points at a step 6', async () => {
    const link = await load(LINK_REL);
    Object.keys(link.WORDS).forEach((k) => {
        assert.ok(!/step 6/i.test(link.WORDS[k]), k + ': ' + link.WORDS[k]);
    });
    assert.ok(/above/.test(link.WORDS.done), link.WORDS.done);
});

test('D3-5. Settings search and the Settings list count the steps the guide paints', async () => {
    const tail = await load(TAIL_REL);
    const words = ['zero', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine'];
    const want = words[tail.STEPS.length];
    ['js/components/settings/settings-catalog.js', 'js/components/settings/settings-registry.js'].forEach((rel) => {
        const source = fs.readFileSync(path.join(ROOT, ...rel.split('/')), 'utf-8');
        const said = (source.match(/\b(\w+) steps\b[^'\n]*phone|phone, anywhere\. (\w+) steps/gi) || []);
        assert.ok(said.length > 0, rel + ': no step count found for the Tailscale guide');
        said.forEach((s) => {
            const n = (s.match(/\b(zero|one|two|three|four|five|six|seven|eight|nine) steps/i) || [])[1];
            assert.equal((n || '').toLowerCase(), want, rel + ' says: ' + s);
        });
    });
});

// ---------------------------------------------------------------- D4

test('D4-1. the guide asks the same question, in the same words, as the Phone mode panel', async () => {
    const link = await load(LINK_REL);
    const ui = uiText();
    assert.equal(link.WORDS.newKey, ui.reset_key_label);
    assert.equal(link.WORDS.ask, ui.reset_key_ask);
    assert.equal(link.WORDS.yes, ui.reset_key_confirm_label);
    assert.equal(link.WORDS.cancel, ui.reset_key_cancel_label);
});

test('D4-2. after a rename (amber) step 5 does not promise the old sign-in; it says sign in again', async () => {
    const until = SIGNED + 30 * 86400000;
    const amber = await guide(status({
        phone_link: { open_now: false, address_made_at: SIGNED, address_changed: true, signed_in_until: until }
    }));
    const line = step(amber.host, 'address').querySelector('[data-tailscale-until]');
    const words = textOf(line).trim();
    assert.ok(!/stays signed in until/.test(words), 'amber still promises the old sign-in: ' + words);
    assert.ok(/new code/.test(words) && /sign/i.test(words), words);
    // The other polarity: with no rename, the date is still said.
    const plain = await guide(status({
        phone_link: { open_now: false, address_made_at: SIGNED, address_changed: false, signed_in_until: until }
    }));
    assert.ok(/stays signed in until/.test(textOf(step(plain.host, 'address').querySelector('[data-tailscale-until]'))));
});
