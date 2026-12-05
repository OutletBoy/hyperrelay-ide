/*
 * permsafe-B review round 2 (spec R2-4, fix 8): every Settings screen shows the
 * refusal, and none shows "saved" when the save was refused.
 * Dispatch: docs/superpowers/dispatch-queue/2026-09-30-permsafe-b-fix-2-implement.md
 *
 * A save is REFUSED when a command still running changed the settings file:
 * HyperRelay puts the change back and the server answers 409 with a sentence
 * the person can act on. Each row below drives a screen's REAL save code
 * against a recording fetch that answers that 409, and reads what the screen
 * said. Controls: the same save answered 200 still says "saved", and a 500
 * still says the screen's own generic line (a raw exception is not for people).
 *
 * Run: node --test tests/settings_redesign/test_permsafe_b_save_refusal.js
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const { pathToFileURL } = require('url');
const { installDom, makeEl } = require('./dom-shim');

const ROOT = path.join(__dirname, '..', '..');

installDom();
global.localStorage = window.localStorage;

const REFUSED = 'Not saved: a command that is still running changed config.json, and '
    + 'HyperRelay put that change back. Wait for the command to finish, then save again.';
const REFUSAL = { ok: false, error: REFUSED, message: REFUSED, reason: 'tampered_during_save' };

function reply(status, body) {
    const text = JSON.stringify(body);
    return {
        status: status,
        ok: status >= 200 && status < 300,
        json: async () => JSON.parse(text),
        text: async () => text,
        clone() { return reply(status, body); },
    };
}

/* [method, url prefix, (opts) => reply] -- the first match answers. */
let routes = [];
const calls = [];
async function fakeFetch(url, opts) {
    const method = (opts && opts.method) || 'GET';
    calls.push({ method: method, url: String(url) });
    const hit = routes.find((r) => r[0] === method && String(url).indexOf(r[1]) === 0);
    if (!hit) throw new Error('no route for ' + method + ' ' + url);
    return hit[2](opts);
}
global.fetch = fakeFetch;
window.fetch = fakeFetch;

const said = [];
function toast(msg, type) { said.push({ msg: String(msg), type: type }); }
global.showToast = toast;
window.showToast = toast;
global.showNotification = toast;

function reset(r) {
    routes = r;
    calls.length = 0;
    said.length = 0;
}
const tick = () => new Promise((r) => setTimeout(r, 0));

function loadClassic(rel) {
    vm.runInThisContext(fs.readFileSync(path.join(ROOT, rel), 'utf-8'), { filename: rel });
}
const imp = (rel) => import(pathToFileURL(path.join(ROOT, rel)).href);

loadClassic('js/utils/save-refusal.js');

function el(id, props) {
    const e = makeEl(props && props.tag || 'input');
    Object.assign(e, props || {});
    document._byId[id] = e;
    return e;
}

// ---------------------------------------------------------------------------
// The shared helper
// ---------------------------------------------------------------------------

test('the helper: saved says nothing; a refusal says its sentence', async () => {
    assert.equal(await window.hrSaveRefusal(reply(200, { status: 'saved' }), 'F'), '');
    assert.equal(await window.hrSaveRefusal(reply(409, REFUSAL), 'F'), REFUSED);
    assert.equal(await window.hrSaveRefusal(reply(409, { error: REFUSED }), 'F'), REFUSED);
});

test('the helper: a raw failure keeps the screen line; a broken body is safe', async () => {
    assert.equal(await window.hrSaveRefusal(reply(500, { ok: false, error: 'Errno 13' }), 'F'), 'F');
    assert.equal(await window.hrSaveRefusal(reply(400, { error: 'value_required' }), 'F'), 'F');
    assert.equal(await window.hrSaveRefusal(reply(200, { ok: false }), 'F'), 'F');
    const broken = { status: 409, ok: false, clone() { return this; },
        json: async () => { throw new Error('not json'); } };
    assert.equal(await window.hrSaveRefusal(broken, 'F'), 'F');
    assert.equal(await window.hrSaveRefusal(null, 'F'), 'F');
    assert.equal(window.hrSaveRefusalOf(0, { error: 'network down' }, 'F'), 'F');
    assert.equal(window.hrSaveRefusalOf(202, { staged: true }, 'F'), '');
    // CQ-3 N1: a 5xx `message` is raw exception text, never shown
    assert.equal(window.hrSaveRefusalOf(500, { message: 'Traceback C:\\x' }, 'F'), 'F');
    assert.equal(window.hrSaveRefusalOf(409, { message: REFUSED }, 'F'), REFUSED);
});

test('the helper reads a copy: the caller can still read the reply', async () => {
    let reads = 0;
    const r = { status: 200, ok: true, json: async () => { reads += 1; return { soft_limit: 5 }; },
        clone() { return { json: async () => ({ soft_limit: 5 }) }; } };
    assert.equal(await window.hrSaveRefusal(r, 'F'), '');
    assert.deepEqual(await r.json(), { soft_limit: 5 });
    assert.equal(reads, 1);
});

// ---------------------------------------------------------------------------
// Each screen
// ---------------------------------------------------------------------------

function onlyError(label) {
    assert.deepEqual(said, [{ msg: REFUSED, type: 'error' }], label);
}

test('the Settings dialog save shows the refusal and stays open', async () => {
    const { SettingsModal } = await imp('js/components/settings-modal.js');
    let closed = 0;
    global.closeSettings = () => { closed += 1; };
    global.updateTargetSelector = () => {};
    global.aiConfig = { feature_flags: {} };
    reset([['POST', '/api/config', () => reply(409, REFUSAL)]]);
    await new SettingsModal().save();
    onlyError('dialog');
    assert.equal(closed, 0, 'a refused save does not close the dialog as if saved');
    reset([['POST', '/api/config', () => reply(200, { status: 'saved' })]]);
    await new SettingsModal().save();
    assert.equal(said[0].msg, 'Settings saved successfully!');
    reset([['POST', '/api/config', () => reply(500, { ok: false, error: 'Errno 13' })]]);
    await new SettingsModal().save();
    assert.deepEqual(said, [{ msg: 'Failed to save settings', type: 'error' }]);
});

test('the tool ceiling switch shows the refusal, not "set", and reloads', async () => {
    await imp('js/components/settings-tabs/settings-ui.js');
    const toggle = el('tool-ceiling-enabled', { checked: true });
    const slider = el('tool-ceiling-value', { value: '70' });
    const stored = { feature_flags: { agentic_max_ticks_enabled: false, agentic_max_ticks: 50 } };
    reset([['GET', '/api/config', () => reply(200, stored)],
        ['POST', '/api/config', () => reply(409, REFUSAL)]]);
    await window._saveToolCeiling();
    await tick();
    onlyError('tool ceiling');
    assert.equal(toggle.checked, false, 'the switch shows what is stored');
    assert.equal(String(slider.value), '50', 'and so does the slider');
    reset([['GET', '/api/config', () => reply(200, stored)],
        ['POST', '/api/config', () => reply(200, { status: 'saved' })]]);
    toggle.checked = true;
    slider.value = '70';
    await window._saveToolCeiling();
    assert.equal(said[0].msg, 'Tool ceiling set to 70');
});

test('the chat budget slider shows the refusal and keeps the stored budget', async () => {
    loadClassic('js/components/ContextWheel.js');
    loadClassic('js/components/context-wheel-budget-save.js');
    const ContextWheel = vm.runInThisContext('ContextWheel');
    const wheel = Object.create(ContextWheel.prototype);
    Object.assign(wheel, { softLimit: 40000, baselineOverhead: 1000, limit: 200000 });
    let redrawn = 0;
    wheel.updateWheel = () => { redrawn += 1; };
    reset([['POST', '/api/config/soft_limit', () => reply(409, REFUSAL)]]);
    await wheel.saveChatBudget(61000, 60000);
    onlyError('chat budget');
    assert.equal(wheel.softLimit, 40000);
    assert.equal(redrawn, 0);
    reset([['POST', '/api/config/soft_limit', () => reply(200, { soft_limit: 61000 })]]);
    await wheel.saveChatBudget(61000, 60000);
    assert.equal(wheel.softLimit, 61000);
    assert.match(said[0].msg, /^Chat budget set to/);
});

test('the Agent Safety section shows the refusal', async () => {
    const m = await imp('js/components/settings-tabs/agent-safety-editor.js');
    global.aiConfig = { feature_flags: {} };
    reset([['POST', '/api/config', () => reply(409, REFUSAL)]]);
    await m.saveAgentSafetySection();
    onlyError('agent safety');
    reset([['POST', '/api/config', () => reply(200, { status: 'saved' })]]);
    await m.saveAgentSafetySection();
    assert.equal(said[0].msg, 'Agent Safety settings saved');
});

test('the Summarizer section shows the refusal', async () => {
    const m = await imp('js/components/settings-tabs/summarizer-editor.js');
    global.aiConfig = { summarizer: {} };
    reset([['POST', '/api/config', () => reply(409, REFUSAL)]]);
    await m.saveSummarizerSection();
    onlyError('summarizer');
    reset([['POST', '/api/config', () => reply(200, { status: 'saved' })]]);
    await m.saveSummarizerSection();
    assert.equal(said[0].msg, 'Summarizer settings saved');
});

test('the web search choice shows the refusal and goes back to what is stored', async () => {
    loadClassic('js/components/settings-tabs/web-search-delegate-settings.js');
    const select = makeEl('select');
    reset([['GET', '/api/engine-rebuild/web-search-delegates',
        () => reply(200, { delegates: [{ agent_id: 'a1', display_name: 'A1' }], current: '' })],
    ['POST', '/api/engine-rebuild/web-search-delegate', () => reply(409, REFUSAL)]]);
    await new window.WebSearchDelegateSettings().render(select);
    select.value = 'a1';
    select.dispatchEvent({ type: 'change', target: select });
    await tick();
    onlyError('web search');
    assert.equal(select.value, '', 'the dropdown shows what is really stored');
    routes[1] = ['POST', '/api/engine-rebuild/web-search-delegate',
        () => reply(200, { status: 'saved' })];
    said.length = 0;
    select.value = 'a1';
    select.dispatchEvent({ type: 'change', target: select });
    await tick();
    assert.deepEqual(said, []);
    assert.equal(select.value, 'a1');
});

test('the prompt mode and engine switches show the refusal and keep the stored value', async () => {
    window.ModelPickSource = window.ModelPickSource || { toggleRetiredBadge() {} };
    loadClassic('js/services/agent-roster.js');
    loadClassic('js/services/engine-mode.js');
    window.aiConfig = { feature_flags: { prompt_version: 'v2', engine_mode: 'stable' } };
    reset([['POST', '/api/config', () => reply(409, REFUSAL)]]);
    await window.setPromptVersion('v1');
    onlyError('prompt mode');
    assert.equal(window.aiConfig.feature_flags.prompt_version, 'v2');
    said.length = 0;
    await window.setEngineMode('rebuild');
    onlyError('engine mode');
    assert.equal(window.aiConfig.feature_flags.engine_mode, 'stable');
    reset([['POST', '/api/config', () => reply(200, { status: 'saved' })]]);
    await window.setEngineMode('rebuild');
    assert.equal(said[0].msg, 'Engine: Rebuild');
    assert.equal(window.aiConfig.feature_flags.engine_mode, 'rebuild');
});

test('the overseer settings show the refusal once; staged stays quiet', async () => {
    loadClassic('js/components/settings-tabs/a3-overseer-settings.js');
    const A3 = vm.runInThisContext('A3OverseerSettings');
    const w = new A3();
    reset([['POST', '/api/engine-rebuild/security-interaction', () => reply(200, {})],
        ['POST', '/api/engine-rebuild/a3-config', () => reply(409, REFUSAL)]]);
    const r = await w.post({ sensitivity: 'strict' });
    assert.equal(r.status, 409);
    onlyError('overseer');
    routes[1] = ['POST', '/api/engine-rebuild/a3-config', () => reply(202, { staged: true })];
    said.length = 0;
    await w.post({ sensitivity: 'strict' });
    assert.deepEqual(said, [], 'staged is not failed: the security alert speaks for it');
    routes[1] = ['POST', '/api/engine-rebuild/a3-config', () => reply(200, { enabled: true })];
    await w.post({ sensitivity: 'strict' });
    assert.deepEqual(said, []);
});

test('the active permissions panel shows a refused revoke', async () => {
    const root = makeEl('div');
    document._byId['active-grants-root'] = root;
    document.body.appendChild(root);
    const grant = { kind: 'reach', scope: 'project', target: 'C:/x' };
    reset([['GET', '/api/engine-rebuild/grants', () => reply(200, { grants: [grant] })],
        ['POST', '/api/engine-rebuild/grants/revoke', () => reply(409, REFUSAL)]]);
    loadClassic('js/components/active-grants-indicator.js');
    await tick();
    window.ActiveGrantsIndicator.open();
    await tick();
    const btn = document.body.querySelector('.agi-revoke');
    assert.ok(btn, 'the panel has a revoke button');
    said.length = 0;
    btn.click();
    await tick();
    await tick();
    onlyError('revoke');
    assert.ok(calls.some((c) => c.method === 'GET' && c.url.indexOf('/grants') !== -1));
});

test('the new Settings page shows the refusal as is', async () => {
    const stores = await imp('js/components/settings/settings-stores.js');
    const src = fs.readFileSync(path.join(ROOT, 'js', 'components', 'settings',
        'settings-stores.js'), 'utf-8');
    assert.ok(/function reason\(status, body\)/.test(src));
    const reason = vm.runInThisContext('(' + src.match(
        /function reason\(status, body\) \{[\s\S]*?\n\}/)[0] + ')');
    // a3_overseer.json: the old path turned every _ into a space, which
    // misspelled the file the person is told a command changed.
    const A3_REFUSED = REFUSED.replace('config.json', 'a3_overseer.json');
    assert.equal(reason(409, { ok: false, error: A3_REFUSED, message: A3_REFUSED }),
        A3_REFUSED, 'the sentence as the server wrote it');
    assert.match(reason(500, { error: 'Errno 13' }), /could not write this setting/);
    assert.match(reason(500, { message: 'Traceback C:\\x' }), /could not write this setting/);
    assert.equal(reason(400, { error: 'value_required' }), 'value required');
    assert.ok(stores, 'the module loads');
});

// ---------------------------------------------------------------------------
// Screens that already said the right thing: their save routes (RAG config,
// MCP environment) answer the 409 since this round, and these rows pin that the
// person sees the sentence, never "saved", and keeps what they typed.
// ---------------------------------------------------------------------------

test('the knowledge (RAG) switch and key show the refusal; the typed key stays', async () => {
    await imp('js/components/settings-tabs/customizations/sections/knowledge-section.js');
    document.body.setAttribute('data-sheet', 'settings');
    window.SettingsUndo = {
        showToast: (m, o) => toast(m, o && o.tone === 'warn' ? 'error' : 'success'),
    };
    const box = el('rag-enabled-toggle', { checked: true });
    reset([['POST', '/api/rag/config', () => reply(409, REFUSAL)]]);
    await window._ragToggleEnabled(true);
    assert.deepEqual(said, [{ msg: 'Failed: ' + REFUSED, type: 'error' }]);
    assert.equal(box.checked, false, 'the switch shows what is stored');
    const key = el('rag-api-key-input', { value: 'sk-typed' });
    reset([['POST', '/api/rag/config', () => reply(409, REFUSAL)]]);
    await window._ragSaveKey();
    assert.deepEqual(said, [{ msg: 'Failed: ' + REFUSED, type: 'error' }]);
    assert.equal(key.value, 'sk-typed', 'the typed key is kept');
    reset([['POST', '/api/rag/config', () => reply(200, { ok: true })]]);
    box.checked = true;
    await window._ragToggleEnabled(true);
    assert.deepEqual(said, [{ msg: 'RAG enabled', type: 'success' }]);
    document.body.removeAttribute('data-sheet');
    delete window.SettingsUndo;
});

test('the MCP environment save shows the refusal; the dialog and typed values stay', async () => {
    loadClassic('js/ui/mcp-marketplace.js');
    const input = makeEl('input');
    input.dataset.envKey = 'API_TOKEN';
    input.value = 'typed-token';
    const btn = makeEl('button');
    let closed = 0;
    document._byId['mcp-edit-env-modal'] = {
        querySelectorAll: (s) => (s === '[data-env-key]' ? [input] : []),
        querySelector: () => btn,
        remove() { closed += 1; },
    };
    reset([['POST', '/api/mcp/env', () => reply(409, REFUSAL)]]);
    await window.McpMarketplace._submitEditEnvModal('srv');
    assert.deepEqual(said, [{ msg: 'Failed to update env: ' + REFUSED, type: 'error' }]);
    assert.equal(closed, 0, 'the dialog stays open');
    assert.equal(input.value, 'typed-token', 'the typed value is kept');
    assert.equal(btn.disabled, false, 'Save can be pressed again');
    reset([['POST', '/api/mcp/env', () => reply(200, { ok: true, updated_keys: ['API_TOKEN'] })],
        ['GET', '/api/mcp/', () => reply(200, {})]]);
    await window.McpMarketplace._submitEditEnvModal('srv');
    assert.equal(closed, 1);
    assert.equal(said[0].msg, 'Updated 1 env var(s) for srv');
    delete document._byId['mcp-edit-env-modal'];
});
