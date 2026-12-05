/*
 * settingslift S2, addendum 5 (attempt 4) -- N1: customizations saves share
 * one version number, so two quick changes must go one at a time.
 * Dispatch: docs/superpowers/dispatch-queue/2026-09-23-settingslift-s2-implement.md
 * Plan: docs/PLANS/ide-phone/2026-09-22-settingslift-build-the-eight-slices.md (S2)
 *
 * Every write goes through the PRODUCTION writer (settings-stores.js, no
 * setAdapter). The server is a model of POST /api/customizations
 * (server/engine/customizations.py patch_customizations + the route in
 * server/routes/settings.py): it checks the section value first (400), then
 * expected_version against its own version (409), shallow-merges the section,
 * and answers new_version. Requests are HELD and answered in arrival order,
 * each one judged against the server's state at the moment it is answered.
 *
 * Run: node --test tests/settings_redesign/test_settingslift_s2_n1.js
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

async function mods() {
    const imp = (f) => import(pathToFileURL(path.join(SET, f)).href);
    return {
        reg: await imp('settings-registry.js'),
        save: await imp('settings-save.js'),
        row: await imp('settings-row.js')
    };
}

const tick = () => new Promise((r) => setTimeout(r, 0));
async function settle() { for (let i = 0; i < 10; i++) await tick(); }

/* The customizations server. `refuse(body)` returns a reason to answer 400. */
function customizationsServer(refuse) {
    const server = { version: 3, rules: { enabled: false }, workflows: { enabled: false } };
    const calls = [];
    const held = [];
    function judge(body) {
        const why = refuse ? refuse(body) : null;
        if (why) return { status: 400, json: { ok: false, error: 'validation_error', message: why } };
        if (body.expected_version != null && body.expected_version !== server.version) {
            return { status: 409, json: { ok: false, error: 'version_conflict',
                current_version: server.version,
                message: 'Data was modified by another client. Please reload.' } };
        }
        const cur = server[body.section];
        if (cur && typeof cur === 'object' && body.value && typeof body.value === 'object') {
            Object.assign(cur, body.value);
        } else {
            server[body.section] = body.value;
        }
        server.version += 1;
        return { status: 200, json: { ok: true, new_version: server.version } };
    }
    window.fetch = function (u, opts) {
        opts = opts || {};
        const body = opts.body ? JSON.parse(opts.body) : undefined;
        const bare = String(u).split('?')[0];
        calls.push({ url: bare, body });
        if ((opts.method || 'GET').toUpperCase() !== 'POST' || bare !== '/api/customizations') {
            return Promise.resolve({ ok: false, status: 404, json: async () => ({}) });
        }
        return new Promise((resolve) => {
            held.push({
                body,
                answered: false,
                answer() {
                    this.answered = true;
                    const o = judge(body);
                    resolve({ ok: o.status >= 200 && o.status < 300, status: o.status,
                        json: async () => o.json });
                }
            });
        });
    };
    global.fetch = window.fetch;
    /* Answer every held request, oldest first, until none is left. */
    async function drain() {
        for (let guard = 0; guard < 20; guard++) {
            await settle();
            const next = held.find((h) => !h.answered);
            if (!next) return;
            next.answer();
        }
        throw new Error('the page kept sending');
    }
    return { server, calls, held, judge, drain };
}

function freshPage() {
    installDom();
    global.localStorage = window.localStorage;
    window.aiConfig = { tools: { terminal_enabled: false } };
    window.customizations = { version: 3, rules: { enabled: false }, workflows: { enabled: false } };
    window.customizationsVersion = 3;
}

function mount(m, id, opts) {
    let desc = m.reg.getSetting(id);
    assert.ok(desc, 'no registry row ' + id);
    assert.equal(desc.save.store, 'customizations', id + ' no longer saves to customizations');
    if (opts && opts.live) desc = Object.assign({}, desc, { comingSoon: false });
    const host = document.createElement('div');
    document.body.appendChild(host);
    m.row.renderRow(host, desc, {});
    return host;
}

const sw = (row) => row.querySelector('[role=switch]');
const on = (row) => sw(row).getAttribute('aria-checked') === 'true';
const state = (row) => row.getAttribute('data-save-state');
const errorText = (row) => {
    const e = row.querySelector('.hr-setting-error');
    return e && !e.hidden ? e.textContent : null;
};
const posts = (srv) => srv.calls.filter((c) => c.url === '/api/customizations' && c.body);
const RULES = 'behaviour.rules-enabled';
const WORKFLOWS = 'behaviour.workflows-enabled';

test('N1: three quick changes on one customizations row end on the latest value', async () => {
    freshPage();
    const m = await mods();
    const srv = customizationsServer();
    const row = mount(m, RULES);
    sw(row).click();                 // on
    await settle();                  // ... and on its way to the server
    sw(row).click();                 // off
    sw(row).click();                 // on -- the latest choice
    await srv.drain();
    await settle();
    assert.equal(on(row), true, 'the switch is not on the latest choice');
    assert.equal(srv.server.rules.enabled, true, 'the server does not hold the latest choice');
    assert.equal(state(row), 'saved', 'the row says ' + state(row) + ': ' + errorText(row));
    assert.equal(errorText(row), null);
    assert.equal(window.customizations.rules.enabled, true, 'the page copy disagrees with the server');
    assert.equal(window.customizationsVersion, srv.server.version, 'the page lost the server version');
    const sent = posts(srv).map((c) => c.body.value.enabled);
    assert.deepEqual(sent, [true, true],
        'the middle value was sent instead of skipped: ' + JSON.stringify(sent));
});

test('N1: changes made before the first is sent send only the newest', async () => {
    freshPage();
    const m = await mods();
    const srv = customizationsServer();
    const row = mount(m, RULES);
    sw(row).click();                 // on
    sw(row).click();                 // off
    sw(row).click();                 // on -- all three before anything was sent
    await srv.drain();
    await settle();
    assert.deepEqual(posts(srv).map((c) => c.body.value.enabled), [true],
        'an older value was sent after a newer one was chosen');
    assert.equal(on(row), true);
    assert.equal(srv.server.rules.enabled, true);
    assert.equal(state(row), 'saved');
});

test('N1: two rows of one section saved at once both save', async () => {
    freshPage();
    const m = await mods();
    const srv = customizationsServer();
    const rules = mount(m, RULES);
    // The Use workflows switch is parked (review B3, S6: no Rebuild code reads
    // it), so it is drawn live here only as the second customizations row: the
    // store's two-writes-at-once path is what this test holds, not that row.
    const workflows = mount(m, WORKFLOWS, { live: true });
    sw(rules).click();
    sw(workflows).click();
    await srv.drain();
    await settle();
    assert.equal(state(rules), 'saved', 'Rules: ' + errorText(rules));
    assert.equal(state(workflows), 'saved', 'Workflows: ' + errorText(workflows));
    assert.equal(srv.server.rules.enabled, true);
    assert.equal(srv.server.workflows.enabled, true);
    assert.equal(on(rules), true);
    assert.equal(on(workflows), true);
});

test('N1: the older save succeeds, the newer is refused -> the control shows the server value',
    async () => {
        freshPage();
        const m = await mods();
        const srv = customizationsServer((b) => (b.section === 'rules' && b.value.enabled === false
            ? 'Rules cannot be switched off in this project.' : null));
        const row = mount(m, RULES);
        sw(row).click();             // on: the server takes it
        await settle();              // ... on its way before the next change
        sw(row).click();             // off: the server refuses it
        await srv.drain();
        await settle();
        assert.equal(srv.server.rules.enabled, true);
        assert.equal(on(row), true, 'the switch went back to a value the server no longer holds');
        assert.equal(state(row), 'error');
        assert.ok((errorText(row) || '').indexOf('Rules cannot be switched off in this project.') !== -1,
            'the refusal does not give the server\'s reason: ' + errorText(row));
        assert.equal(row.getAttribute('data-modified') === '1', false,
            'Changed does not match the value shown (on is the default)');
        assert.equal(window.customizations.rules.enabled, true, 'the page copy disagrees with the server');
    });

test('N1: a write from another panel on this page is not called "another window"', async () => {
    freshPage();
    const m = await mods();
    const srv = customizationsServer();
    const row = mount(m, RULES);
    sw(row).click();
    await settle();
    assert.equal(srv.held.length, 1);
    // The Workflows panel on this page saves while the row's write is on its way
    // (customizations-shared.js saveCustomizationsSection: it sends the page's
    // version and moves the page to the new one).
    const panel = srv.judge({ section: 'workflows', value: { enabled: true }, expected_version: 3 });
    assert.equal(panel.status, 200);
    window.customizationsVersion = panel.json.new_version;
    window.customizations.version = panel.json.new_version;
    window.customizations.workflows.enabled = true;
    await srv.drain();
    await settle();
    assert.equal(errorText(row), null, 'an in-page write was reported as another window');
    assert.equal(state(row), 'saved');
    assert.equal(srv.server.rules.enabled, true);
    assert.equal(srv.server.workflows.enabled, true, 'the row wrote over the panel\'s change');
});

test('N1: a real change from outside this page still says so', async () => {
    freshPage();
    const m = await mods();
    const srv = customizationsServer();
    srv.server.version = 9;          // another window saved; this page never heard
    const row = mount(m, RULES);
    sw(row).click();
    await srv.drain();
    await settle();
    assert.equal(state(row), 'error');
    assert.ok((errorText(row) || '').indexOf('Changed in another window') !== -1,
        'an outside change was not named: ' + errorText(row));
    assert.equal(on(row), false, 'the switch kept a value the server refused');
    assert.equal(posts(srv).length, 1, 'an outside conflict was retried over the other window');
});

test('N1 wording: a coming soon panel that never held a value says "Coming soon." only', async () => {
    freshPage();
    const m = await mods();
    const desc = m.reg.getSetting('compaction.context-usage');
    assert.ok(desc && desc.kind === 'surface' && desc.comingSoon && !desc.comingLater,
        'the coming soon fixture moved');
    const row = document.createElement('div');
    document.body.appendChild(row);
    m.row.renderRow(row, desc, {});
    m.row.mountSurface(row, desc);
    const text = row.textContent;
    assert.equal(text.indexOf('Paused. Your value is kept.'), -1, 'it claims a kept value: ' + text);
    assert.ok(text.indexOf('Coming soon.') !== -1, 'it does not say Coming soon.: ' + text);
});
