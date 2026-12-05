/*
 * settingssave: every setting saves for real, or says it cannot.
 * Plan: docs/PLANS/done/ide-phone/2026-09-23-settingssave-every-setting-saves-for-real.md
 *
 * These tests use the PRODUCTION writers: no setAdapter anywhere in this file.
 * The server is a stubbed window.fetch that records every request, so a test
 * sees exactly what would go over the wire.
 *
 * Run: node --test tests/settings_redesign/test_settingssave.js
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('path');
const { pathToFileURL } = require('url');
const { installDom, makeEl } = require('./dom-shim');

const ROOT = path.join(__dirname, '..', '..');
const SET = path.join(ROOT, 'js', 'components', 'settings');
const url = (rel) => pathToFileURL(path.join(ROOT, rel)).href;

installDom();
global.localStorage = window.localStorage;

async function mods() {
    const reg = await import(pathToFileURL(path.join(SET, 'settings-registry.js')).href);
    const save = await import(pathToFileURL(path.join(SET, 'settings-save.js')).href);
    const row = await import(pathToFileURL(path.join(SET, 'settings-row.js')).href);
    return { reg, save, row };
}

/* A recording server. `routes` maps "METHOD path" to a responder
 * (body) -> {status, json}. Unrouted requests answer 404. */
function stubServer(routes) {
    const calls = [];
    window.fetch = async function (u, opts) {
        opts = opts || {};
        const method = (opts.method || 'GET').toUpperCase();
        const bare = String(u).split('?')[0];
        const body = opts.body ? JSON.parse(opts.body) : undefined;
        calls.push({ method, url: bare, body });
        const fn = routes[method + ' ' + bare];
        const out = fn ? fn(body) : { status: 404, json: { error: 'not found' } };
        return {
            ok: out.status >= 200 && out.status < 300,
            status: out.status,
            json: async () => out.json,
            text: async () => JSON.stringify(out.json)
        };
    };
    // Legacy editors call the bare global fetch; point it at the same stub.
    global.fetch = window.fetch;
    return calls;
}

const ok = (json) => () => ({ status: 200, json: json || { ok: true } });
const fail = (status, json) => () => ({ status, json: json || { error: 'disk is full' } });
const tick = () => new Promise((r) => setTimeout(r, 0));
async function settle() { for (let i = 0; i < 6; i++) await tick(); }

function freshWindowState() {
    window.aiConfig = {
        tools: { terminal_enabled: false },
        feature_flags: { agentic_max_ticks: 25, prompt_version: 'v1' },
        heartbeat: { interval_minutes: 30 },
        rag: { enabled: false, openai_api_key: '' },
        web_search: { delegate_agent_id: '' }
    };
    window.customizations = {
        version: 7,
        rules: { enabled: true, text: 'keep this text' },
        workflows: { enabled: true, items: [] }
    };
    window.customizationsVersion = 7;
}

/* Rows whose control can reach applySetting: a toggle, select, number or
 * slider draws a commit; a secret commits through Replace; Reset walks the
 * resettable rows. Derived rows (timeouts, review classes) are included. */
function writableRows(reg) {
    const derived = reg.deriveTimeoutSettings([{ key: 'bash', label: 'Bash' }])
        .concat(reg.deriveReviewSettings([{ group_id: 'network', label: 'Network' }]));
    const all = reg.SETTINGS_REGISTRY.concat(derived);
    const committing = new Set(['toggle', 'select', 'number', 'slider', 'secret']);
    return all.filter((s) => s.kind === 'row' && committing.has(s.control && s.control.type));
}

// ---------------------------------------------------------------- D6 guard

test('D6: every store in the registry has a production writer', async () => {
    const { reg, save } = await mods();
    assert.equal(typeof save.writerKind, 'function', 'settings-save must export writerKind');
    const derived = reg.deriveTimeoutSettings([{ key: 'bash' }])
        .concat(reg.deriveReviewSettings([{ group_id: 'network' }]));
    const stores = new Set(reg.SETTINGS_REGISTRY.concat(derived).map((s) => s.save.store));
    assert.ok(stores.size >= 8, 'registry stores not derived: ' + [...stores].join(','));
    for (const store of stores) {
        assert.ok(save.writerKind(store), 'store "' + store + '" has no production writer');
    }
});

test('D6: every row that can commit a value has a store that really writes', async () => {
    const { reg, save } = await mods();
    const rows = writableRows(reg);
    assert.ok(rows.length >= 30, 'too few committing rows found: ' + rows.length);
    for (const desc of rows) {
        const kind = save.writerKind(desc.save.store);
        assert.ok(kind === 'builtin' || kind === 'adapter',
            desc.id + ' commits into store "' + desc.save.store + '" whose writer is ' + kind);
    }
});

test('D6: a store with no writer REJECTS instead of reporting ok', async () => {
    const { save, reg } = await mods();
    stubServer({});
    const planted = reg.getSetting('model-providers.roster');
    assert.ok(planted, 'surface-only fixture missing');
    const result = await save.applySetting('model-providers.roster', 'x');
    assert.equal(result.ok, false, 'a surface-only store reported ok:true for a write');
});

// ------------------------------------------- D2: one key, rejects on failure

const CASES = [
    {
        id: 'behaviour.terminal-tool', value: true, route: 'POST /api/config/key',
        expect: { path: 'tools.terminal_enabled', value: true }
    },
    {
        id: 'loop.heartbeat-interval', value: 45, route: 'POST /api/config/key',
        expect: { path: 'heartbeat.interval_minutes', value: 45 }
    },
    {
        id: 'model-providers.web-search-delegate', value: 'agent-7',
        route: 'POST /api/engine-rebuild/web-search-delegate', expect: { agent_id: 'agent-7' }
    },
    {
        id: 'behaviour.rules-enabled', value: false, route: 'POST /api/customizations',
        expect: { section: 'rules', value: { enabled: false, text: 'keep this text' }, expected_version: 7 }
    },
    {
        id: 'behaviour.overseer-sensitivity', value: 'strict',
        route: 'POST /api/engine-rebuild/a3-config', expect: { sensitivity: 'strict' }
    },
    {
        id: 'advanced.rag-enabled', value: true, route: 'POST /api/rag/config',
        expect: { enabled: true }
    }
];

for (const c of CASES) {
    test('D2: ' + c.id + ' writes exactly its one key through ' + c.route, async () => {
        const { save } = await mods();
        freshWindowState();
        const calls = stubServer({
            [c.route]: ok({ ok: true, status: 'saved', new_version: 8, updated_at: 'now' }),
            'POST /api/engine-rebuild/security-interaction': ok({ acknowledged: true })
        });
        const result = await save.applySetting(c.id, c.value);
        assert.equal(result.ok, true, c.id + ' failed: ' + result.error);
        const writes = calls.filter((k) => k.method + ' ' + k.url === c.route);
        assert.equal(writes.length, 1, c.id + ' did not reach ' + c.route);
        assert.deepEqual(writes[0].body, c.expect, c.id + ' sent more or other than its key');
        assert.equal(calls.some((k) => k.method === 'POST' && k.url === '/api/config'), false,
            c.id + ' posted the whole config object');
    });

    test('D2: ' + c.id + ' REJECTS when the server fails', async () => {
        const { save, reg } = await mods();
        freshWindowState();
        stubServer({
            [c.route]: fail(500),
            'POST /api/engine-rebuild/security-interaction': ok({ acknowledged: true })
        });
        const before = save.readPrev(reg.getSetting(c.id));
        const result = await save.applySetting(c.id, c.value);
        assert.equal(result.ok, false, c.id + ' said saved while the server failed');
        assert.ok(result.error && result.error.length > 3, 'no reason given');
        assert.deepEqual(save.readPrev(reg.getSetting(c.id)), before,
            c.id + ' painted the unsaved value as current');
    });
}

test('D2: a derived timeout row writes one key to the timeouts route', async () => {
    const { save, reg } = await mods();
    const calls = stubServer({ 'POST /api/engine-rebuild/tool-timeouts': ok({ timeouts: [] }) });
    const desc = reg.deriveTimeoutSettings([{ key: 'bash', label: 'Bash' }])[0];
    await save.writeDescriptor(desc, 120);
    assert.deepEqual(calls[0].body, { key: 'bash', seconds: 120 });
    stubServer({ 'POST /api/engine-rebuild/tool-timeouts': fail(400, { error: 'unknown_timeout_key' }) });
    await assert.rejects(() => save.writeDescriptor(desc, 120));
});

test('D2: a staged overseer change is not reported as saved', async () => {
    const { save } = await mods();
    stubServer({
        'POST /api/engine-rebuild/security-interaction': ok({ acknowledged: true }),
        'POST /api/engine-rebuild/a3-config': () => ({ status: 202, json: { staged: true, proposal_id: 'p1' } })
    });
    const result = await save.applySetting('behaviour.overseer-sensitivity', 'strict');
    assert.equal(result.ok, false);
    assert.match(result.error, /confirm|OK|approve/i);
});

// ---------------------------------------------------- D3: first paint is live

test('D3: first paint shows the stored config value, not the default', async () => {
    const { reg, row } = await mods();
    freshWindowState();
    // registry default is true; no other test in this file writes this row
    window.aiConfig.security = { skill_scanning: { stage3_llm_review_enabled: false } };
    const host = makeEl('div');
    row.renderRow(host, reg.getSetting('behaviour.skill-scan'), {});
    const sw = host.querySelector('.hr-setting-switch');
    assert.equal(sw.getAttribute('aria-checked'), 'false', 'row painted the default');
});

test('D3: first paint shows the stored customizations value', async () => {
    const { reg, save } = await mods();
    freshWindowState();
    window.customizations.workflows.enabled = false; // registry default is true
    assert.equal(save.readPrev(reg.getSetting('behaviour.workflows-enabled')), false);
});

test('D3: first paint shows the stored number', async () => {
    const { reg, save } = await mods();
    freshWindowState();
    window.aiConfig.heartbeat.interval_minutes = 5; // registry default is 30
    assert.equal(save.readPrev(reg.getSetting('loop.heartbeat-interval')), 5);
});

test('D3: primeStores loads the overseer and fills the a3 rows', async () => {
    const { reg, save } = await mods();
    stubServer({
        'GET /api/engine-rebuild/a3-config': ok({ enabled: true, sensitivity: 'strict',
            reviewer_agent_id: 'r1', fallback_reviewer_id: 'auto', disabled_classes: [] }),
        'GET /api/engine-rebuild/tool-timeouts': ok({ timeouts: [{ key: 'bash', seconds: 99 }] })
    });
    await save.primeStores({ force: true });
    assert.equal(save.readPrev(reg.getSetting('behaviour.overseer-sensitivity')), 'strict');
    const t = reg.deriveTimeoutSettings([{ key: 'bash' }])[0];
    assert.equal(save.readPrev(t), 99);
});

// ------------------------------------------------ the row shows its outcome

test('a failed save shows the error state on the row, not Saved', async () => {
    const { reg, row } = await mods();
    freshWindowState();
    stubServer({ 'POST /api/config/key': fail(500) });
    const host = makeEl('div');
    row.renderRow(host, reg.getSetting('behaviour.tool-ceiling-enabled'), {});
    const sw = host.querySelector('.hr-setting-switch');
    sw.click();
    await settle();
    assert.equal(sw.getAttribute('aria-checked'), 'false', 'switch kept the unsaved value');
    assert.equal(host.getAttribute('data-save-state'), 'error');
    const msg = host.querySelector('.hr-setting-error');
    assert.ok(msg, 'no error message on the row');
    assert.match(msg.textContent, /Not saved/);
});

test('a good save marks the row saved and clears an old error', async () => {
    const { reg, row } = await mods();
    freshWindowState();
    stubServer({ 'POST /api/config/key': fail(500) });
    const host = makeEl('div');
    row.renderRow(host, reg.getSetting('behaviour.tool-ceiling-enabled'), {});
    const sw = host.querySelector('.hr-setting-switch');
    sw.click();
    await settle();
    stubServer({ 'POST /api/config/key': ok({ ok: true }) });
    sw.click();
    await settle();
    assert.equal(sw.getAttribute('aria-checked'), 'true');
    assert.equal(host.getAttribute('data-save-state'), 'saved');
    const msg = host.querySelector('.hr-setting-error');
    assert.ok(!msg || msg.hidden, 'old error still showing after a good save');
    assert.equal(window.aiConfig.feature_flags.agentic_max_ticks_enabled, true, 'page copy of config not updated');
});

// ----------------------------------------------- D4: saved but unused rows

const UNUSED = [
    'loop.heartbeat-enabled', 'loop.heartbeat-dispatch', 'loop.planner-context-mode',
    'loop.planner-active-hours', 'loop.planner-weekdays', 'loop.planner-start',
    'loop.planner-end', 'loop.planner-timezone', 'loop.planner-override-mode',
    'loop.planner-donor', 'loop.planner-proactivity'
];

test('D4: a saved-but-unused row renders as Coming soon, not a live control', async () => {
    const { reg, row } = await mods();
    freshWindowState();
    for (const id of UNUSED) {
        const desc = reg.getSetting(id);
        assert.ok(desc, id + ' missing');
        assert.equal(desc.comingSoon, true, id + ' is offered as working');
        const host = makeEl('div');
        row.renderRow(host, desc, {});
        assert.match(host.textContent, /Coming soon/, id + ' does not say Coming soon');
        const live = ['button', 'select', 'input']
            .flatMap((tag) => host.querySelectorAll(tag))
            .filter((n) => !n.disabled);
        assert.equal(live.length, 0, id + ' still has a live control');
    }
});

test('D4: the interval row, which the heartbeat does read, stays live', async () => {
    const { reg } = await mods();
    assert.equal(!!reg.getSetting('loop.heartbeat-interval').comingSoon, false);
});

// ------------------------------------------------------- the secret row

test('secret: Replace offers a real Save that writes the key and never keeps it', async () => {
    const { reg, row, save } = await mods();
    freshWindowState();
    const calls = stubServer({ 'POST /api/rag/config': ok({ ok: true }) });
    const host = makeEl('div');
    row.renderRow(host, reg.getSetting('advanced.rag-api-key'), {});
    host.querySelector('[data-secret-replace]').click();
    const input = host.querySelector('.hr-setting-secret-input');
    const commit = host.querySelector('[data-secret-save]');
    assert.ok(commit, 'Replace has no Save');
    input.value = 'sk-test-not-a-real-key';
    commit.click();
    await settle();
    assert.deepEqual(calls.filter((c) => c.url === '/api/rag/config')[0].body,
        { openai_api_key: 'sk-test-not-a-real-key' });
    const shown = JSON.stringify(save.readPrev(reg.getSetting('advanced.rag-api-key')));
    assert.equal(shown.indexOf('sk-test'), -1, 'the key was kept in page memory');
    assert.equal(host.textContent.indexOf('sk-test'), -1, 'the key is on the page');
    assert.match(host.textContent, /Saved|Key saved|set/i);
});

test('secret: a stored key reads as set, never as Not set', async () => {
    const { reg, row } = await mods();
    freshWindowState();
    window.aiConfig.rag.openai_api_key = '__REDACTED__';
    const host = makeEl('div');
    row.renderRow(host, reg.getSetting('advanced.rag-api-key'), {});
    assert.equal(/Not set/.test(host.textContent), false, 'a saved key reads as Not set');
});

// ------------------------------------------------------ D5: three mounts

test('D5: the sound toggle changes the live chime flag at once', async () => {
    const { save } = await mods();
    const audio = await import(url('js/services/audio-notifications.js'));
    window.localStorage.setItem('audioNotificationsEnabled', 'true');
    audio.setAudioNotificationsEnabled(true);
    const r = await save.applySetting('appearance.audio-notifications', false);
    assert.equal(r.ok, true);
    assert.equal(audio.isAudioNotificationsEnabled(), false, 'chime flag stayed on until reload');
});

test('D5: Usage & cost renders into the container it is given', async () => {
    await mods();
    stubServer({
        'GET /api/cost/cache-telemetry': ok({ ok: true, record_count: 3,
            totals: { record_count: 3, cache_read_tokens: 900, cache_written_tokens: 100,
                uncached_input_tokens: 0, hit_ratio: 0.9 },
            by_provider: { anthropic: { record_count: 3, cache_read_tokens: 900,
                cache_written_tokens: 100, uncached_input_tokens: 0, hit_ratio: 0.9 } } })
    });
    await import(url('js/components/settings/settings-cost-surface.js'));
    await import(url('js/components/settings/settings-surfaces.js'));
    assert.equal(typeof window.CostDashboard.render, 'function', 'CostDashboard is not defined');
    const host = makeEl('div');
    await window.SettingsSurfaces['advanced.cost'](host);
    await settle();
    assert.ok(host.children.length > 0, 'Usage & cost painted nothing');
    assert.match(host.textContent, /90%/);
    assert.match(host.textContent, /anthropic/i);
});

test('D5: Usage & cost says why it is empty when there are no requests yet', async () => {
    await mods();
    stubServer({ 'GET /api/cost/cache-telemetry': ok({ ok: true, record_count: 0, totals: {}, by_provider: {} }) });
    await import(url('js/components/settings/settings-cost-surface.js'));
    const host = makeEl('div');
    await window.CostDashboard.render(host);
    assert.match(host.textContent, /No replies yet|nothing yet|No requests/i);
});

test('D5: Memories refreshes into the container it was given', async () => {
    await mods();
    window.showToast = function () {};
    window._infoTip = function () { return ''; };
    window.SettingsDialog = { confirm: async () => true };
    let items = [{ id: 'm1', text: 'first', category: 'project_fact', version: 1 }];
    stubServer({
        'GET /api/memories': () => ({ status: 200, json: { ok: true, memories: { version: 1, items } } }),
        'POST /api/memories': () => { items = []; return { status: 200, json: { ok: true } }; }
    });
    const ed = await import(url('js/components/settings-tabs/memories-learning-editor.js'));
    const host = makeEl('div');
    await ed.renderMemoriesEditor(host);
    assert.match(host.innerHTML, /first/);
    await ed.p17DeleteMemoryItem('m1', 1);
    await settle();
    assert.equal(/first/.test(host.innerHTML), false, 'list did not refresh in its own container');
});

test('D5: Learning refreshes into the container it was given', async () => {
    await mods();
    window.showToast = function () {};
    window._infoTip = function () { return ''; };
    window.SettingsDialog = { confirm: async () => true };
    let items = [{ id: 'l1', title: 'lesson-one', text: 't', enabled: true, version: 1 }];
    stubServer({
        'GET /api/learning': () => ({ status: 200, json: { ok: true, learning: { version: 1, items } } }),
        'POST /api/learning': () => { items = []; return { status: 200, json: { ok: true } }; }
    });
    const ed = await import(url('js/components/settings-tabs/memories-learning-editor.js'));
    const host = makeEl('div');
    await ed.renderLearningEditor(host);
    assert.match(host.innerHTML, /lesson-one/);
    await ed.p19DeleteLearningItem('l1', 1);
    await settle();
    assert.equal(/lesson-one/.test(host.innerHTML), false, 'list did not refresh in its own container');
});

// ------------------------------------------- dropdowns (found in the browser)

test('a dropdown shows its registry choices with the stored one selected', async () => {
    const { reg, row } = await mods();
    freshWindowState();
    window.aiConfig.feature_flags.prompt_version = 'v2';
    const host = makeEl('div');
    row.renderRow(host, reg.getSetting('advanced.prompt-version'), {});
    const sel = host.querySelector('select');
    const values = sel.querySelectorAll('option').map((o) => o.value);
    assert.deepEqual(values, ['v1', 'v1_slim', 'v2'], 'the dropdown was drawn empty');
    assert.equal(sel.value, 'v2');
    // settingslift S6 (settingssave ruling 2): no engine reads it yet, so it is
    // parked -- the choices and the stored value stay, the control is off.
    assert.equal(sel.disabled, true);
    assert.equal(host.getAttribute('data-row-state'), 'later');
    assert.match(host.textContent, /Coming soon/);
});

test('the overseer reviewer lists the agents the overseer reports', async () => {
    const { reg, row, save } = await mods();
    stubServer({
        'GET /api/engine-rebuild/a3-config': ok({ enabled: true, sensitivity: 'standard',
            reviewer_agent_id: 'r2', fallback_reviewer_id: 'auto', disabled_classes: [],
            current_reviewer_value: '__current__',
            available_agents: [{ agent_id: 'r1', display_name: 'Reviewer one', below_floor: false },
                { agent_id: 'r2', display_name: 'Local judge', below_floor: true }] })
    });
    await save.primeStores({ force: true });
    const host = makeEl('div');
    row.renderRow(host, reg.getSetting('behaviour.overseer-reviewer'), {});
    const sel = host.querySelector('select');
    const opts = sel.querySelectorAll('option');
    assert.deepEqual(opts.map((o) => o.value), ['', '__current__', 'r1', 'r2']);
    assert.match(opts[3].textContent, /below the trust floor/);
    assert.equal(sel.value, 'r2');
});

test('a dropdown with no list says so instead of offering an empty box', async () => {
    const { reg, row } = await mods();
    freshWindowState();
    const host = makeEl('div');
    // settingslift S6 gave the skill checker and the delegate lists of their
    // own (ruling 7), so a row with no source at all stands in for the rule.
    const listless = Object.assign({}, reg.getSetting('behaviour.skill-scan-provider'),
        { id: 'test.listless', save: { store: 'config', path: 'test.no_list', debounceMs: 0 } });
    row.renderRow(host, listless, {});
    const sel = host.querySelector('select');
    assert.equal(sel.disabled, true, 'an empty dropdown is offered as working');
    // settingslift S2: the row's status pill says it, and one line says why.
    assert.equal(host.getAttribute('data-row-state'), 'disabled');
    assert.match(host.textContent, /Not available/);
    assert.match(host.textContent, /nothing to pick from/);
});

test('a server fault is told in a sentence, never as the raw exception text', async () => {
    const { save } = await mods();
    freshWindowState();
    stubServer({ 'POST /api/config/key': fail(500, { ok: false,
        error: "[WinError 5] Access is denied: 'C:\\Users\\someone\\relay\\config.json'" }) });
    const r = await save.applySetting('behaviour.terminal-tool', true);
    assert.equal(r.ok, false);
    assert.equal(/Users|WinError|config\.json/.test(r.error), false, 'raw server text shown: ' + r.error);
    assert.match(r.error, /could not write/);
});

test('a refusal carries the server\'s named reason', async () => {
    const { save } = await mods();
    freshWindowState();
    stubServer({ 'POST /api/config/key': fail(400, { ok: false, error: 'path_conflict' }) });
    const r = await save.applySetting('behaviour.terminal-tool', true);
    assert.equal(r.ok, false);
    assert.equal(r.error, 'path conflict');
});
