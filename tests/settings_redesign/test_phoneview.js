/*
 * phoneview (plan docs/PLANS/ide-phone/2026-09-23-phoneview-the-phone-shows-
 * what-its-arrival-proves.md, D1-D4): on the phone itself, Settings >
 * Integrations > Tailscale steps 1-3 (install, same-account, launcher) read
 * Done when the page itself arrived over Tailscale -- its host is the
 * tailnet address (100.64.0.0/10) or a name ending .ts.net -- because that
 * arrival already proves them. Reached some other way (a home-network
 * address), steps 1-3 stay "Can't detect" with a reason line, never a false
 * Done. The PC view (a real status read) is untouched.
 *
 * GROK-TWIN trace: docs/superpowers/handbacks/2026-09-23-phoneview-grok-trace.md
 * (root cause + fix seam, re-checked at source by SUPERVISOR and again here).
 *
 * Run: node --test tests/settings_redesign/test_phoneview.js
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

function step(host, id) {
    return host.querySelector('[data-tailscale-step="' + id + '"]');
}

function pill(host, id) {
    return step(host, id).querySelector('[data-tailscale-pill]');
}

function reason(host, id) {
    return step(host, id).querySelector('[data-tailscale-phone-reason]');
}

const NAME = 'sample-pc.tail0000.ts.net';

function pcStatus() {
    return {
        on: true,
        locked_by_launcher: false,
        locked_note: '',
        text: {},
        wifi_url: 'http://192.0.2.8:8765/?k=SECRETKEYVALUE0123456789abcdef',
        anywhere_url: 'http://' + NAME + ':8765/?k=SECRETKEYVALUE0123456789abcdef',
        loop_url: '',
        loop_problem: '',
        tailscale: { installed: true, ready: true, name: NAME, address: '100.101.102.103',
            source: 'cli', name_source: 'cli' },
        phone_seen: { reached_at: null, signed_in_at: null }
    };
}

// The route's own 403 shape for a caller that is not this PC (server/routes/
// phonemode.py:_refuse_elsewhere). Only used to drive the client onPhone path
// in these tests; the server route itself is read-only reference here.
function onPhoneFetch() {
    return async () => ({
        ok: false, status: 403,
        json: async () => ({ ok: false, error: 'Phone mode is only switched on the PC that is running the IDE.',
            at_this_pc: false, this_pc: false })
    });
}

/* ---- D1/D2: isTailnetHost -- pure function, both polarities at the range edges ---- */

test('D1-1. isTailnetHost: the CGNAT /10 range Tailscale assigns, at its edges', async () => {
    const tail = await load(TAIL_REL);
    assert.equal(tail.isTailnetHost('100.63.255.255'), false, 'just below the range');
    assert.equal(tail.isTailnetHost('100.64.0.0'), true, 'the first address in range');
    assert.equal(tail.isTailnetHost('100.127.255.255'), true, 'the last address in range');
    assert.equal(tail.isTailnetHost('100.128.0.0'), false, 'just above the range');
});

test('D1-2. isTailnetHost: a name ending .ts.net is a tailnet host', async () => {
    const tail = await load(TAIL_REL);
    assert.equal(tail.isTailnetHost('fixture-pc.tail0000.ts.net'), true);
    assert.equal(tail.isTailnetHost('FIXTURE-PC.TAIL0000.TS.NET'), true, 'case-insensitive');
});

test('D1-3. isTailnetHost: a home-network address or plain name is not tailnet', async () => {
    const tail = await load(TAIL_REL);
    assert.equal(tail.isTailnetHost('192.168.1.20'), false);
    assert.equal(tail.isTailnetHost('10.0.0.5'), false);
    assert.equal(tail.isTailnetHost('localhost'), false);
    assert.equal(tail.isTailnetHost(''), false);
    assert.equal(tail.isTailnetHost(null), false);
    assert.equal(tail.isTailnetHost(undefined), false);
});

/* ---- D1: on the phone, arrived over the tailnet -- steps 1-3 read Done ---- */

test('D1-4. phone arrived over a tailnet IP: steps 1-3 are Done with the reason, never a false address/name', async () => {
    installDom();
    global.window.location = { hostname: '100.64.12.34', href: 'http://100.64.12.34:8765/' };
    const tail = await load(TAIL_REL);
    const host = document.createElement('div');
    await tail.loadAndRender(host, onPhoneFetch());
    ['install', 'same-account', 'launcher'].forEach((id) => {
        assert.equal(pill(host, id).getAttribute('data-pill'), 'done', id);
        assert.ok(reason(host, id), id + ' has no reason line');
        assert.equal(textOf(reason(host, id)).trim(), 'Done -- this phone reached your PC over Tailscale.', id);
    });
    // step 4 (name) still needs a PC-side CLI read; step 5 (address) already Done.
    assert.equal(pill(host, 'name').getAttribute('data-pill'), 'cannot-detect');
    assert.equal(pill(host, 'address').getAttribute('data-pill'), 'done');
});

test('D1-5. phone arrived over a .ts.net name: same result as the raw tailnet IP', async () => {
    installDom();
    global.window.location = { hostname: 'fixture-pc.tail0000.ts.net', href: 'http://fixture-pc.tail0000.ts.net:8765/' };
    const tail = await load(TAIL_REL);
    const host = document.createElement('div');
    await tail.loadAndRender(host, onPhoneFetch());
    ['install', 'same-account', 'launcher'].forEach((id) => {
        assert.equal(pill(host, id).getAttribute('data-pill'), 'done', id);
    });
});

/* ---- D2: on the phone, reached some other way -- never a false Done ---- */

test('D2-1. phone arrived over a home-network address: steps 1-3 stay cannot-detect with a reason, never Done', async () => {
    installDom();
    global.window.location = { hostname: '192.168.1.42', href: 'http://192.168.1.42:8765/' };
    const tail = await load(TAIL_REL);
    const host = document.createElement('div');
    await tail.loadAndRender(host, onPhoneFetch());
    ['install', 'same-account', 'launcher'].forEach((id) => {
        assert.notEqual(pill(host, id).getAttribute('data-pill'), 'done', id + ' claims Done on a non-tailnet host');
        assert.equal(pill(host, id).getAttribute('data-pill'), 'cannot-detect', id);
        assert.ok(reason(host, id), id + ' has no reason line');
        assert.notEqual(textOf(reason(host, id)).indexOf('Can\'t detect from the phone'), -1, textOf(reason(host, id)));
    });
});

test('D2-2. no window.location at all (unknown arrival): steps 1-3 stay cannot-detect, never Done', async () => {
    installDom();
    // window.location is left unset -- the same as the pre-phoneview dom-shim default.
    const tail = await load(TAIL_REL);
    const host = document.createElement('div');
    await tail.loadAndRender(host, onPhoneFetch());
    ['install', 'same-account', 'launcher'].forEach((id) => {
        assert.equal(pill(host, id).getAttribute('data-pill'), 'cannot-detect', id);
    });
});

/* ---- D3: the PC view (a real status read) is unchanged by any of this ---- */

test('D3-1. on this PC with a real status, hostname is never consulted -- deriveSteps is untouched', async () => {
    installDom();
    // Even a tailnet-shaped hostname must not leak into the PC-status path:
    // deriveSteps reads the status body only, never window.location.
    global.window.location = { hostname: '100.64.12.34', href: 'http://100.64.12.34:8765/' };
    const tail = await load(TAIL_REL);
    const host = document.createElement('div');
    tail.renderTailscaleGuide(host, pcStatus());
    ['install', 'same-account', 'launcher', 'name', 'address'].forEach((id) => {
        assert.equal(reason(host, id), null, id + ' painted a phone-only reason line on the PC view');
    });
    assert.equal(pill(host, 'install').getAttribute('data-pill'), 'done');
    assert.equal(pill(host, 'same-account').getAttribute('data-pill'), 'done');
    assert.equal(pill(host, 'launcher').getAttribute('data-pill'), 'done');
});

/* ---- D4: the status route's non-PC refusal (this test pins the existing
   client contract with the server's 403 shape; the server route itself is
   untouched -- server/routes/phonemode.py:196-198 stays loopback-only) ---- */

test('D4-1. a plain refusal with no at_this_pc/this_pc fields stays cannot-detect everywhere, no reason claimed', async () => {
    installDom();
    global.window.location = { hostname: '100.64.12.34', href: 'http://100.64.12.34:8765/' };
    const tail = await load(TAIL_REL);
    const host = document.createElement('div');
    await tail.loadAndRender(host, async () => ({ ok: false, status: 403, json: async () => ({ ok: false }) }));
    ['install', 'same-account', 'launcher', 'name', 'address'].forEach((id) => {
        assert.equal(pill(host, id).getAttribute('data-pill'), 'cannot-detect', id);
        assert.equal(reason(host, id), null, id + ' painted a reason on a plain failed read');
    });
});
