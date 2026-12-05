/*
 * settingslift S2, addendum 4 -- the code-quality fixes B1-B6.
 * Dispatch: docs/superpowers/dispatch-queue/2026-09-23-settingslift-s2-implement.md
 * Plan: docs/PLANS/ide-phone/2026-09-22-settingslift-build-the-eight-slices.md (S2)
 *
 * Every write here goes through the PRODUCTION writers (no setAdapter): the
 * server is a stubbed window.fetch that records each request and, where a
 * test needs overlap, holds the answer until the test releases it.
 *
 * Run: node --test tests/settings_redesign/test_settingslift_s2_cq.js
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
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
        row: await imp('settings-row.js'),
        shelf: await imp('settings-shelf.js'),
        undo: await imp('settings-undo.js')
    };
}

const tick = () => new Promise((r) => setTimeout(r, 0));
async function settle() { for (let i = 0; i < 8; i++) await tick(); }

/* A recording server. routes: "METHOD /path" -> (body) -> {status, json}.
 * A route answering 'hold' parks the request in `held` until answered. */
function stubServer(routes) {
    const calls = [];
    const held = [];
    window.fetch = function (u, opts) {
        opts = opts || {};
        const method = (opts.method || 'GET').toUpperCase();
        const bare = String(u).split('?')[0];
        const body = opts.body ? JSON.parse(opts.body) : undefined;
        calls.push({ method, url: bare, body });
        const fn = routes[method + ' ' + bare];
        const out = fn ? fn(body) : { status: 404, json: { error: 'not found' } };
        const respond = (o) => ({
            ok: o.status >= 200 && o.status < 300, status: o.status,
            json: async () => o.json, text: async () => JSON.stringify(o.json)
        });
        if (out === 'hold') {
            return new Promise((resolve) => {
                held.push({ body, answer: (o) => resolve(respond(o)) });
            });
        }
        return Promise.resolve(respond(out));
    };
    global.fetch = window.fetch;
    return { calls, held };
}

const OK = { status: 200, json: { ok: true } };
const REFUSED = (msg) => ({ status: 400, json: { message: msg } });

function freshState() {
    installDom();
    global.localStorage = window.localStorage;
    window.aiConfig = {
        tools: { terminal_enabled: false },
        feature_flags: {
            agentic_max_ticks: 60, agentic_max_ticks_enabled: false,
            agentic_max_ticks_user_override: true, prompt_version: 'v2'
        },
        security: { skill_scanning: { stage3_llm_review_enabled: false } },
        rag: { enabled: false, openai_api_key: '' }
    };
    window.customizations = {
        version: 3, rules: { enabled: false }, workflows: { enabled: false }
    };
    window.customizationsVersion = 3;
}

function mount(m, id) {
    const desc = m.reg.getSetting(id);
    assert.ok(desc, 'no registry row ' + id);
    const host = document.createElement('div');
    document.body.appendChild(host);
    m.row.renderRow(host, desc, {});
    return host;
}

const sw = (row) => row.querySelector('[role=switch]');
const changed = (row) => row.getAttribute('data-modified') === '1';
const errorText = (row) => {
    const e = row.querySelector('.hr-setting-error');
    return e && !e.hidden ? e.textContent : null;
};
// A live config switch (the terminal switch is parked: review B2, S6).
const TERMINAL = 'behaviour.tool-ceiling-enabled';

// ------------------------------------------------ B1 overlapping saves

async function twoTerminalSaves(order, secondOutcome, firstOutcome) {
    freshState();
    const m = await mods();
    const srv = stubServer({ 'POST /api/config/key': () => 'hold' });
    const row = mount(m, TERMINAL);
    sw(row).click();                 // request 1: on
    sw(row).click();                 // request 2: off (the latest choice)
    await settle();
    assert.equal(srv.held.length, 2, 'two writes were not sent');
    assert.deepEqual(srv.held.map((h) => h.body.value), [true, false]);
    const [first, second] = srv.held;
    const answers = order === 'in-order'
        ? [[first, firstOutcome || OK], [second, secondOutcome || OK]]
        : [[second, secondOutcome || OK], [first, firstOutcome || OK]];
    const seen = [];
    for (const [req, outcome] of answers) {
        req.answer(outcome);
        await settle();
        seen.push(row.getAttribute('data-save-state'));
    }
    return { row, seen };
}

test('B1: overlapping saves answered in order end on the latest choice', async () => {
    const { row, seen } = await twoTerminalSaves('in-order');
    assert.equal(seen[0], 'saving', 'the older answer painted over the latest request: ' + seen);
    assert.equal(sw(row).getAttribute('aria-checked'), 'false');
    assert.equal(row.getAttribute('data-save-state'), 'saved');
    assert.equal(changed(row), false, 'Changed shows for a value equal to the default');
    assert.equal(window.aiConfig.feature_flags.agentic_max_ticks_enabled, false);
});

test('B1: overlapping saves answered out of order end on the latest choice', async () => {
    const { row } = await twoTerminalSaves('reversed');
    assert.equal(sw(row).getAttribute('aria-checked'), 'false');
    assert.equal(row.getAttribute('data-save-state'), 'saved');
    assert.equal(changed(row), false, 'the older answer switched Changed back on');
    assert.equal(window.aiConfig.feature_flags.agentic_max_ticks_enabled, false,
        'the older answer wrote its value into the page copy');
});

test('B1: a screen reader hears the latest outcome, not a stale "Saving"', async () => {
    freshState();
    const live = document.createElement('div');
    live.setAttribute('id', 'set-live');
    document.body.appendChild(live);
    const m = await mods();
    const srv = stubServer({ 'POST /api/config/key': () => 'hold' });
    const row = mount(m, TERMINAL);
    sw(row).click();
    sw(row).click();                 // the same "Saving" words twice in a row
    srv.held[1].answer(OK);
    await settle();
    srv.held[0].answer(OK);
    await new Promise((r) => setTimeout(r, 80));
    // The row's own label (the terminal row is parked since S6 review B2).
    assert.equal(live.textContent, 'Saved: Limit tool use per turn.',
        'the live region went back to an older message');
});

test('B1: an older save failing late never repaints the latest saved choice', async () => {
    const { row } = await twoTerminalSaves('reversed', OK, REFUSED('late refusal'));
    assert.equal(sw(row).getAttribute('aria-checked'), 'false');
    assert.equal(row.getAttribute('data-save-state'), 'saved', 'the stale failure painted Not saved');
    assert.equal(errorText(row), null);
});

test('B1: Retry re-sends the row\'s current choice, never the captured one', async () => {
    freshState();
    const m = await mods();
    let mode = 'fail';
    // settingslift S6 parked prompt version (ruling 2); the skill checker is
    // the dropdown that saves through the same route, its list from the server.
    const srv = stubServer({
        'POST /api/config/key': () => (mode === 'fail' ? REFUSED('nope') : 'hold'),
        'GET /api/skills/scan-settings': () => ({ status: 200, json: { available_providers: [
            { id: 'v1_slim', display_name: 'First' }, { id: 'v1', display_name: 'Second' }] } })
    });
    await m.save.primeStores({ force: true });
    const row = mount(m, 'behaviour.skill-scan-provider');
    const sel = row.querySelector('select');
    sel.value = 'v1_slim';
    sel.dispatchEvent({ type: 'change' });
    await settle();
    assert.ok(errorText(row), 'the refusal did not show');
    const retry = row.querySelector('[data-setting-retry]');
    mode = 'hold';
    sel.value = 'v1';                         // a newer choice, still in flight
    sel.dispatchEvent({ type: 'change' });
    await settle();
    retry.click();                            // the Retry left from the refusal
    await settle();
    const sent = srv.calls.filter((c) => c.url === '/api/config/key').map((c) => c.body.value);
    assert.equal(sent[sent.length - 1], 'v1', 'Retry re-sent the stale value: ' + JSON.stringify(sent));
    srv.held.forEach((h) => h.answer(OK));
    await settle();
    assert.equal(sel.value, 'v1');
});

test('B1: a slider saves on release, not on every tick', async () => {
    freshState();
    const m = await mods();
    stubServer({});
    const row = mount(m, 'speech.speed');
    const num = row.querySelector('input');
    ['1.1', '1.2', '1.3'].forEach((v) => {
        num.value = v;
        num.dispatchEvent({ type: 'input' });
    });
    await settle();
    assert.equal(row.getAttribute('data-save-state'), null, 'a drag tick saved');
    assert.equal(window.localStorage.getItem('hr.readAloud.settings'), null, 'a drag tick wrote');
    num.dispatchEvent({ type: 'change' });
    await settle();
    assert.equal(row.getAttribute('data-save-state'), 'saved');
    assert.equal(JSON.parse(window.localStorage.getItem('hr.readAloud.settings')).rate, 1.3);
});

// ------------------------------------------------ B2 no Undo that undoes something else

test('B2: Undo after a secret save leaves the other setting alone', async () => {
    freshState();
    const m = await mods();
    m.undo.resetStack();
    const srv = stubServer({ 'POST /api/config/key': () => OK, 'POST /api/rag/config': () => OK });
    const term = mount(m, TERMINAL);
    sw(term).click();
    await settle();
    assert.equal(window.aiConfig.feature_flags.agentic_max_ticks_enabled, true);
    const key = mount(m, 'advanced.rag-api-key');
    key.querySelector('[data-secret-replace]').click();
    key.querySelector('input').value = 'sk-planted-not-a-key';
    key.querySelector('[data-secret-save]').click();
    await settle();
    const toast = document.getElementById('settings-undo-toast');
    assert.ok(toast && toast.textContent.indexOf('RAG API key saved.') !== -1, 'no saved toast');
    const undoBtn = toast.querySelector('.hr-settings-undo-btn');
    if (undoBtn) undoBtn.click();
    await settle();
    const offWrites = srv.calls.filter((c) => c.url === '/api/config/key' && c.body.value === false);
    assert.equal(offWrites.length, 0, 'the secret toast\'s Undo reverted Enable Terminal Tool');
    assert.equal(window.aiConfig.feature_flags.agentic_max_ticks_enabled, true);
    assert.equal(undoBtn, null, 'the secret toast offers an Undo');
});

test('B2: panel toasts that push no undo entry offer no Undo', () => {
    for (const f of ['api-keys-surface.js', 'roster-cards.js', 'roster-add-dialog.js']) {
        const src = fs.readFileSync(path.join(SET, f), 'utf8');
        const calls = src.match(/SettingsUndo\.showToast\([^)]*\)/g) || [];
        assert.ok(calls.length > 0, f + ' has no SettingsUndo toast (the operand moved)');
        calls.forEach((c) => assert.ok(/noUndo:\s*true/.test(c), f + ': ' + c));
    }
});

// ------------------------------------------------ B3 panel Revert

function framedPanel(m, labels) {
    const row = document.createElement('div');
    document.body.appendChild(row);
    const body = document.createElement('div');
    const clicks = [];
    labels.forEach((label) => {
        const b = document.createElement('button');
        b.textContent = label;
        b.addEventListener('click', () => clicks.push(label));
        body.appendChild(b);
    });
    m.shelf.wrapSurfaceCard(row, { id: 'test.panel', label: 'Planted panel' }, body);
    return { row, clicks };
}

test('B3: a panel Revert never undoes another setting', async () => {
    freshState();
    const m = await mods();
    m.undo.resetStack();
    const srv = stubServer({ 'POST /api/config/key': () => OK });
    const term = mount(m, TERMINAL);
    sw(term).click();
    await settle();
    assert.equal(window.aiConfig.feature_flags.agentic_max_ticks_enabled, true);
    const { row } = framedPanel(m, ['Save Rules']);
    const revert = row.querySelector('[data-surface-revert]');
    revert.click();
    await settle();
    const offWrites = srv.calls.filter((c) => c.url === '/api/config/key' && c.body.value === false);
    assert.equal(offWrites.length, 0, 'the panel Revert reverted Enable Terminal Tool');
    assert.equal(window.aiConfig.feature_flags.agentic_max_ticks_enabled, true);
    assert.equal(revert.hidden, true, 'a panel with no revert of its own shows a Revert');
});

test('B3: a panel with its own Cancel shows Revert and it clicks that Cancel', async () => {
    freshState();
    const m = await mods();
    const { row, clicks } = framedPanel(m, ['Save', 'Cancel']);
    const revert = row.querySelector('[data-surface-revert]');
    assert.equal(revert.hidden, false);
    revert.click();
    assert.deepEqual(clicks, ['Cancel']);
});

// ------------------------------------------------ B4 a parked panel is read-only

test('B4: a parked panel is shown paused and nothing on it can write', async () => {
    freshState();
    const m = await mods();
    const real = m.reg.getSetting('chat-history.summarizer');
    assert.ok(real && real.kind === 'surface' && real.comingLater, 'the parked fixture moved');
    let rendered = 0;
    const desc = Object.assign({}, real, {
        render(host) {
            rendered += 1;
            const input = document.createElement('input');
            host.appendChild(input);
            const save = document.createElement('button');
            save.textContent = 'Save';
            host.appendChild(save);
        }
    });
    const row = document.createElement('div');
    document.body.appendChild(row);
    m.row.renderRow(row, desc, {});
    m.row.mountSurface(row, desc);
    assert.equal(rendered, 0, 'the parked panel was drawn live');
    assert.equal(row.textContent.split('Paused. Your value is kept.').length - 1, 1,
        'the paused sentence is not said exactly once: ' + row.textContent);
    const live = ['button', 'input', 'select', 'textarea']
        .flatMap((t) => row.querySelectorAll(t)).filter((n) => !n.disabled);
    assert.deepEqual(live.map((n) => n.tagName + ':' + n.textContent), [],
        'a parked panel has a control that can write');
});

// ------------------------------------------------ B6 Reset section repaints

test('B6: after Reset section the rows show the defaults, a refusal says so', async () => {
    freshState();
    const m = await mods();
    stubServer({
        'POST /api/config/key': (b) => (b.path === 'feature_flags.agentic_max_ticks'
            ? REFUSED('The ceiling is locked by policy.') : OK),
        'POST /api/customizations': () => ({ status: 200, json: { ok: true, new_version: 4 } }),
        'POST /api/engine-rebuild/security-interaction': () => OK,
        'POST /api/engine-rebuild/a3-config': () => ({
            status: 200,
            json: { ok: true, enabled: true, sensitivity: 'standard', disabled_classes: [] }
        })
    });
    assert.equal(typeof m.row.resetSectionRows, 'function', 'settings-row has no resetSectionRows');
    const rows = m.reg.getResettableSettings('behaviour');
    const hosts = {};
    rows.forEach((d) => { hosts[d.id] = mount(m, d.id); });
    const result = await m.row.resetSectionRows('behaviour', document);
    await settle();
    assert.equal(result.ok, false);
    rows.forEach((d) => {
        const h = hosts[d.id];
        if (d.id === 'behaviour.tool-ceiling') {
            assert.ok((errorText(h) || '').indexOf('Not saved: The ceiling is locked by policy.') !== -1,
                'the refused row does not say why: ' + errorText(h));
            assert.equal(h.getAttribute('data-save-state'), 'error');
            return;
        }
        const type = d.control && d.control.type;
        // settingslift S6: a segmented row shows its value as the checked button.
        const shown = type === 'toggle'
            ? sw(h).getAttribute('aria-checked') === 'true'
            : type === 'segmented'
                ? Array.from(h.querySelectorAll('[role=radio]'))
                    .filter((b) => b.getAttribute('aria-checked') === 'true')[0].getAttribute('data-value')
                : h.querySelector(type === 'select' ? 'select' : 'input').value;
        assert.equal(String(shown), String(d.defaultValue), d.id + ' does not show its default');
        assert.equal(changed(h), false, d.id + ' still says Changed');
    });
    assert.equal(window.aiConfig.feature_flags.agentic_max_ticks_enabled, false);
    assert.equal(window.customizations.rules.enabled, true);
    const toast = document.getElementById('settings-undo-toast');
    assert.ok(toast && toast.textContent.indexOf('were not reset') !== -1, 'no word on the refusal');
    assert.equal(toast.getAttribute('data-tone'), 'warn', 'a partial reset shows a success tick');
    assert.equal(toast.querySelector('.hr-settings-undo-btn'), null, 'an Undo would undo one row only');
});
