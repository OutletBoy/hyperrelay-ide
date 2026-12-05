/*
 * settingslift S6 -- what the Behaviour and Advanced rows send to the server.
 * Dispatch: docs/superpowers/dispatch-queue/2026-09-23-settingslift-s6-implement.md
 * Plan: docs/PLANS/ide-phone/2026-09-22-settingslift-build-the-eight-slices.md (S6)
 *
 * The browser suite (test_behaviour_advanced.py) proves the rows on the real
 * page; this file pins the request bodies and the "a person said no" path,
 * through the PRODUCTION writers and a recording window.fetch.
 *
 * Run: node --test tests/settings_redesign/test_settingslift_s6_stores.js
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('path');
const { pathToFileURL } = require('url');
const { installDom } = require('./dom-shim');

const ROOT = path.join(__dirname, '..', '..');
const SET = path.join(ROOT, 'js', 'components', 'settings');

installDom();
global.localStorage = window.localStorage;

const imp = (f) => import(pathToFileURL(path.join(SET, f)).href);
const stores = () => imp('settings-stores.js');
const copy = () => import(pathToFileURL(path.join(ROOT, 'js', 'components', 'a3-disable-copy.js')).href);

const A3 = {
    enabled: true, reviewer_agent_id: '', fallback_reviewer_id: '', sensitivity: 'balanced',
    disabled_classes: ['other_marker'],
    review_classes: [
        { group_id: 'grp_net', label: 'Network', toggleable: true, markers: ['net_a', 'net_b'] },
        { group_id: 'grp_locked', label: 'Locked', toggleable: false, markers: ['lock_a'] }
    ]
};

function stubServer(routes) {
    const calls = [];
    window.fetch = function (u, opts) {
        opts = opts || {};
        const method = (opts.method || 'GET').toUpperCase();
        const bare = String(u).split('?')[0];
        const body = opts.body ? JSON.parse(opts.body) : undefined;
        calls.push({ method, url: bare, body });
        const fn = routes[method + ' ' + bare];
        const out = fn ? fn(body) : { status: 404, json: { error: 'not found' } };
        return Promise.resolve({
            ok: out.status >= 200 && out.status < 300, status: out.status,
            json: async () => out.json, text: async () => JSON.stringify(out.json)
        });
    };
    global.fetch = window.fetch;
    return calls;
}

const ok = (json) => () => ({ status: 200, json });

async function primed(extra) {
    const s = await stores();
    const routes = Object.assign({
        'GET /api/engine-rebuild/a3-config': ok(JSON.parse(JSON.stringify(A3))),
        'GET /api/engine-rebuild/tool-timeouts': ok({ timeouts: [
            { key: 'bash', seconds: 120, default_seconds: 120, no_limit: false },
            { key: 'grep', seconds: null, default_seconds: 30, no_limit: true }] }),
        'GET /api/engine-rebuild/web-search-delegates': ok({ delegates: [] }),
        'GET /api/skills/scan-settings': ok({ available_providers: [] }),
        'GET /api/config': ok({}),
        'GET /api/customizations': ok({ customizations: { version: 1 } }),
        'POST /api/engine-rebuild/security-interaction': ok({ ok: true }),
        'POST /api/engine-rebuild/a3-config': ok(JSON.parse(JSON.stringify(A3))),
        'POST /api/engine-rebuild/tool-timeouts': ok({ timeouts: [] })
    }, extra || {});
    const calls = stubServer(routes);
    await s.primeStores({ force: true });
    return { s, calls };
}

const tdesc = (key, def) => ({ id: 'advanced.timeout.' + key, save: { store: 'timeouts', path: key }, defaultValue: def });
const posts = (calls, url) => calls.filter((c) => c.method === 'POST' && c.url === url).map((c) => c.body);

test('a timeout sends a number, No limit, or back-to-default as three different bodies', async () => {
    const { s, calls } = await primed();
    const write = s.productionWriter('timeouts');
    await write(tdesc('bash', 120), 300, {});
    await write(tdesc('bash', 120), s.NO_LIMIT, {});
    await write(tdesc('bash', 120), 120, {});
    await write(tdesc('bash', 120), null, {});
    assert.deepEqual(posts(calls, '/api/engine-rebuild/tool-timeouts'), [
        { key: 'bash', seconds: 300 },
        { key: 'bash', no_limit: true },
        { key: 'bash', reset: true },
        { key: 'bash', reset: true }
    ]);
});

test('a timeout row reads No limit from the server, not a number', async () => {
    const { s } = await primed();
    assert.deepEqual(s.readStore(tdesc('grep', 30)), { known: true, value: s.NO_LIMIT });
    assert.deepEqual(s.readStore(tdesc('bash', 120)), { known: true, value: 120 });
    assert.deepEqual(s.readStore(tdesc('nope', 1)), { known: false });
});

test('only switchable review reasons become rows', async () => {
    const { s } = await primed();
    const d = s.derivedInputs();
    assert.deepEqual(d.reviewGroups.map((g) => g.group_id), ['grp_net']);
    assert.equal(d.timeoutRows.length, 2);
});

test('a review reason switches ALL its checks, and keeps checks it does not own', async () => {
    const { s, calls } = await primed();
    let shown = 0;
    window.SecurityWarningModal = { open: (o) => { shown += 1; o.onConfirm(); } };
    const desc = { id: 'behaviour.review.grp_net', save: { store: 'a3', path: 'grp_net' } };
    await s.productionWriter('a3')(desc, false, {});
    await s.productionWriter('a3')(desc, true, {});
    const sent = posts(calls, '/api/engine-rebuild/a3-config');
    assert.deepEqual(sent[0].disabled_classes.slice().sort(), ['net_a', 'net_b', 'other_marker']);
    assert.deepEqual(sent[1].disabled_classes, ['other_marker']);
    assert.equal(shown, 1, 'the warning shows for OFF only');
});

test('a review reason reads OFF while any one of its checks is off', async () => {
    const { s } = await primed({
        'GET /api/engine-rebuild/a3-config': ok(Object.assign({}, A3, { disabled_classes: ['net_b'] }))
    });
    const desc = { id: 'behaviour.review.grp_net', save: { store: 'a3', path: 'grp_net' } };
    assert.deepEqual(s.readStore(desc), { known: true, value: false });
});

test('turning the overseer off sends the typed words from the shared copy', async () => {
    const { s, calls } = await primed();
    const { A3_DISABLE_CONFIRM_WORD } = await copy();
    window.A3DisableModal = { open: (o) => o.onConfirm() };
    await s.productionWriter('a3')({ id: 'behaviour.overseer', save: { store: 'a3', path: 'enabled' } }, false, {});
    const sent = posts(calls, '/api/engine-rebuild/a3-config');
    assert.deepEqual(sent[sent.length - 1], { enabled: false, consent: A3_DISABLE_CONFIRM_WORD });
});

test('Cancel in a safety prompt sends nothing and says so as a kept choice', async () => {
    const { s, calls } = await primed();
    window.A3DisableModal = { open: (o) => o.onCancel() };
    window.SecurityWarningModal = { open: (o) => o.onCancel() };
    const before = calls.length;
    for (const desc of [
        { id: 'behaviour.overseer', save: { store: 'a3', path: 'enabled' } },
        { id: 'behaviour.review.grp_net', save: { store: 'a3', path: 'grp_net' } }
    ]) {
        await assert.rejects(s.productionWriter('a3')(desc, false, {}), (err) => {
            assert.equal(err.cancelled, true);
            assert.match(err.message, /Nothing changed\.$/);
            return true;
        });
    }
    assert.equal(calls.length, before, 'a cancelled prompt still reached the server');
});

test('the skill checker and web delegate lists come from the server, each with its empty choice', async () => {
    const { s } = await primed({
        'GET /api/engine-rebuild/web-search-delegates': ok({ delegates: [{ agent_id: 'd1', display_name: 'Helper' }] }),
        'GET /api/skills/scan-settings': ok({ available_providers: [{ id: 'p1', display_name: 'Checker', model: 'm-1' }] })
    });
    const cfg = (p) => ({ save: { store: 'config', path: p } });
    assert.deepEqual(s.optionsFor(cfg('web_search.delegate_agent_id')),
        [{ value: '', label: 'Off' }, { value: 'd1', label: 'Helper' }]);
    assert.deepEqual(s.optionsFor(cfg('security.skill_scanning.scan_provider_id')),
        [{ value: '', label: 'Automatic' }, { value: 'p1', label: 'Checker (m-1)' }]);
});

test('with no lists on the server, the dropdowns still offer their empty choice', async () => {
    const { s } = await primed();
    const cfg = (p) => ({ save: { store: 'config', path: p } });
    assert.deepEqual(s.optionsFor(cfg('web_search.delegate_agent_id')), [{ value: '', label: 'Off' }]);
    assert.deepEqual(s.optionsFor(cfg('security.skill_scanning.scan_provider_id')), [{ value: '', label: 'Automatic' }]);
    assert.equal(s.optionsFor(cfg('some.other.path')), null);
});

test('How strict is a pair of buttons: one tab stop, a click saves through the overseer route', async () => {
    const { calls } = await primed();
    const reg = await imp('settings-registry.js');
    const rowMod = await imp('settings-row.js');
    const host = document.createElement('div');
    document.body.appendChild(host);
    rowMod.renderRow(host, reg.getSetting('behaviour.overseer-sensitivity'), { value: 'standard' });
    const grp = host.querySelector('[role=radiogroup]');
    assert.ok(grp, 'no radio group drawn');
    assert.equal(host.querySelector('select'), null, 'a dropdown is still drawn');
    const radios = grp.querySelectorAll('[role=radio]');
    assert.deepEqual(Array.from(radios).map((b) => b.textContent), ['Standard', 'Strict']);
    assert.deepEqual(Array.from(radios).map((b) => b.getAttribute('tabindex')), ['0', '-1']);
    radios[1].click();
    for (let i = 0; i < 12; i++) await new Promise((r) => setTimeout(r, 0));
    assert.deepEqual(Array.from(radios).map((b) => b.getAttribute('aria-checked')), ['false', 'true']);
    const sent = posts(calls, '/api/engine-rebuild/a3-config');
    assert.deepEqual(sent[sent.length - 1], { sensitivity: 'strict' });
});
