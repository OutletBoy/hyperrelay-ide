/*
 * sf-1: Model roster cards + API keys (settingslift S4 replaced the
 * provider groups with one named key list, and Test with Check key).
 * Plan: docs/PLANS/ide-phone/2026-09-19-pf3c-settings-feedback-wave-2-...
 * Dispatch done-tests 1-4, both polarities. Rule 8: every AND/OR operand
 * has its own negative.
 *
 * Run: node --test tests/settings_redesign/test_sf1_roster_and_keys.js
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');
const { pathToFileURL } = require('url');
const { installDom } = require('./dom-shim');

const ROOT = path.join(__dirname, '..', '..');
const KNOBS_REL = 'js/components/settings/roster-knobs.js';
const CARDS_REL = 'js/components/settings/roster-cards.js';
const KEYS_REL = 'js/components/settings/api-keys-surface.js';

function abs(rel) {
    return path.join(ROOT, ...rel.split('/'));
}

async function load(rel) {
    const file = abs(rel);
    assert.ok(fs.existsSync(file), rel + ' is missing');
    return import(pathToFileURL(file).href + '?t=' + Date.now());
}

function textOf(node) {
    if (!node) return '';
    if (node.nodeType === 3) return node.textContent || node.data || '';
    let s = node.textContent || '';
    (node.children || []).forEach((c) => { s += textOf(c); });
    return s;
}

function dumpDom(node) {
    let s = '';
    function walk(n) {
        if (!n) return;
        if (n.nodeType === 3) {
            s += n.data || n.textContent || '';
            return;
        }
        if (n.value != null) s += String(n.value);
        s += n.textContent || '';
        const attrs = ['value', 'placeholder', 'aria-label', 'title', 'data-secret'];
        attrs.forEach((k) => {
            if (typeof n.getAttribute === 'function') {
                const v = n.getAttribute(k);
                if (v) s += v;
            }
        });
        (n.children || []).forEach(walk);
    }
    walk(node);
    return s;
}

function host() {
    const { document } = installDom();
    const el = document.createElement('div');
    document.body.appendChild(el);
    return el;
}

function jsonOk(body) {
    return {
        ok: true,
        status: 200,
        json: async () => body
    };
}

function jsonFail(status) {
    return {
        ok: false,
        status: status || 500,
        json: async () => ({ error: 'no' })
    };
}

function installFetch(handler) {
    const prevG = global.fetch;
    const prevW = global.window && global.window.fetch;
    global.fetch = handler;
    if (global.window) global.window.fetch = handler;
    return function restore() {
        global.fetch = prevG;
        if (global.window) global.window.fetch = prevW;
    };
}

function click(el) {
    assert.ok(el, 'click target missing');
    el.click();
}

function fire(el, type) {
    assert.ok(el, type + ' target missing');
    el.dispatchEvent({ type: type, target: el, preventDefault() {}, stopPropagation() {} });
}

const FULL_MANIFEST = {
    temperature_supported: true,
    temperature_max: 2,
    top_p_supported: true,
    max_output_tokens: 8192,
    max_output_tokens_supported: true,
    thinking_supported: true,
    effort_supported: true,
    supports_reasoning_effort: true,
    supports_thinking_config: true,
    supports_extended_thinking: true,
    context_window: 128000,
    context_window_supported: true,
    streaming_supported: true,
    tool_calling: true,
    timeout_supported: true,
    system_prompt_supported: true,
    stop_sequences_supported: true,
    seed_supported: true
};

const KNOB_IDS = [
    'temperature',
    'top_p',
    'max_tokens',
    'thinking',
    'context_window',
    'streaming',
    'tool_use',
    'request_timeout',
    'stop_sequences',
    'seed'
];

const FLAG_FOR = {
    temperature: 'temperature_supported',
    top_p: 'top_p_supported',
    max_tokens: 'max_output_tokens_supported',
    thinking: 'thinking_supported',
    context_window: 'context_window_supported',
    streaming: 'streaming_supported',
    tool_use: 'tool_calling',
    request_timeout: 'timeout_supported',
    stop_sequences: 'stop_sequences_supported',
    seed: 'seed_supported'
};

test('roster knob modules exist', () => {
    assert.ok(fs.existsSync(abs(KNOBS_REL)), KNOBS_REL + ' is missing');
    assert.ok(fs.existsSync(abs(CARDS_REL)), CARDS_REL + ' is missing');
    assert.ok(fs.existsSync(abs(KEYS_REL)), KEYS_REL + ' is missing');
});

test('every roster knob renders when the manifest declares support', async () => {
    installDom();
    const knobs = await load(KNOBS_REL);
    const root = host();
    knobs.renderKnobPanel(root, FULL_MANIFEST, {});
    KNOB_IDS.forEach((id) => {
        assert.ok(root.querySelector('[data-knob="' + id + '"]'),
            'supported knob did not render: ' + id);
    });
});

test('a knob for an unsupported capability does not render', async () => {
    installDom();
    const knobs = await load(KNOBS_REL);
    const root = host();
    const denied = Object.assign({}, FULL_MANIFEST, { tool_calling: false });
    knobs.renderKnobPanel(root, denied, {});
    assert.equal(root.querySelector('[data-knob="tool_use"]'), null,
        'unsupported tool_use knob rendered');
    assert.ok(root.querySelector('[data-knob="temperature"]'),
        'supported sibling disappeared when another flag was false');
});

KNOB_IDS.forEach((id) => {
    test('negative: ' + id + ' does not render when its flag is false', async () => {
        installDom();
        const knobs = await load(KNOBS_REL);
        const root = host();
        const flag = FLAG_FOR[id];
        const denied = Object.assign({}, FULL_MANIFEST, { [flag]: false });
        if (id === 'thinking') {
            denied.supports_reasoning_effort = false;
            denied.supports_thinking_config = false;
            denied.supports_extended_thinking = false;
            denied.effort_supported = false;
        }
        if (id === 'temperature') denied.temperature_max = null;
        if (id === 'max_tokens') denied.max_output_tokens = null;
        knobs.renderKnobPanel(root, denied, {});
        assert.equal(root.querySelector('[data-knob="' + id + '"]'), null,
            id + ' rendered when ' + flag + ' was false');
    });
});

['supports_reasoning_effort', 'supports_thinking_config',
    'supports_extended_thinking', 'thinking_supported', 'effort_supported'
].forEach((flag) => {
    test('thinking knob renders when only ' + flag + ' is true', async () => {
        installDom();
        const knobs = await load(KNOBS_REL);
        const root = host();
        const m = {
            temperature_supported: false,
            supports_reasoning_effort: false,
            supports_thinking_config: false,
            supports_extended_thinking: false,
            thinking_supported: false,
            effort_supported: false
        };
        m[flag] = true;
        knobs.renderKnobPanel(root, m, {});
        assert.ok(root.querySelector('[data-knob="thinking"]'),
            'thinking hidden when only ' + flag + ' was true');
    });
});

// settingslift S5: the Rebuild request reads Effort and Longest reply from a
// model's saved settings, and (aimakeup-d) Temperature and Top-p; every other
// knob is PARKED: it shows its saved value and Coming soon, cannot be
// changed, and is never written back.
const OPUS_DEFAULTS = {
    display_name: 'Claude Opus 5.5',
    effort: { wired: true, levels: ['low', 'medium', 'high', 'xhigh', 'max'], default: 'medium' },
    longest_reply: { wired: true, model_max: 128000 }
};
const LIVE_IDS = ['thinking', 'max_tokens', 'temperature', 'top_p'];
const PARKED_IDS = KNOB_IDS.filter((id) => LIVE_IDS.indexOf(id) === -1);

test('a parked knob shows Coming soon and one help line, and nothing to change', async () => {
    installDom();
    const knobs = await load(KNOBS_REL);
    const root = host();
    knobs.renderKnobPanel(root, Object.assign({ roster_defaults: OPUS_DEFAULTS }, FULL_MANIFEST), { request_timeout: 45 });
    const row = root.querySelector('[data-knob="request_timeout"]');
    assert.ok(row, 'request timeout knob missing');
    assert.equal(row.getAttribute('data-knob-parked'), '1');
    assert.ok(textOf(row).indexOf('Coming soon') !== -1, 'no Coming soon pill');
    assert.ok(row.querySelector('[data-knob-help]'), 'help missing');
    assert.equal(row.querySelector('[data-knob-reset]'), null, 'a parked knob offers Reset');
    const input = row.querySelector('[data-knob-input]');
    assert.equal(String(input.disabled), 'true', 'a parked knob can be edited');
    assert.equal(String(input.value), '45', 'the saved value is not shown');
});

// aimakeup-d fix 1: Temperature and Top-p are sent now, so they are live rows
// shaped like their neighbours: the saved value, Reset, empty = the model's own.
['temperature', 'top_p'].forEach((id) => {
    test(id + ' is live: editable, no Coming soon, empty follows the model', async () => {
        installDom();
        const knobs = await load(KNOBS_REL);
        const root = host();
        const saved = id === 'temperature' ? { temperature: 0.4 } : { top_p: 0.9 };
        knobs.renderKnobPanel(root, Object.assign({ roster_defaults: OPUS_DEFAULTS }, FULL_MANIFEST), saved);
        const row = root.querySelector('[data-knob="' + id + '"]');
        assert.ok(row, id + ' missing');
        assert.equal(row.getAttribute('data-knob-parked'), null, id + ' is parked');
        assert.equal(textOf(row).indexOf('Coming soon'), -1, id + ' says Coming soon');
        assert.ok(textOf(row).indexOf('Default: the model\'s own') !== -1, textOf(row));
        const input = row.querySelector('[data-knob-input]');
        assert.notEqual(String(input.disabled), 'true', id + ' cannot be edited');
        assert.equal(String(input.value), id === 'temperature' ? '0.4' : '0.9');
        assert.equal(knobs.readKnobValues(root)[id], id === 'temperature' ? 0.4 : 0.9);
        input.value = '0.5';
        fire(input, 'change');
        assert.equal(knobs.readKnobValues(root)[id], 0.5, 'a changed value is not written');
        click(row.querySelector('[data-knob-reset]'));
        assert.equal(String(input.value), '', 'Reset does not go back to the model\'s own');
        const out = knobs.readKnobValues(root);
        assert.ok(Object.prototype.hasOwnProperty.call(out, id) && out[id] === undefined,
            'an empty ' + id + ' is not cleared to the model default');
        assert.equal(knobs.knobsInvalid(root), false, 'empty is not a valid choice');
    });
});

test('negative: an untouched Temperature and Top-p send nothing; out of range blocks the save', async () => {
    installDom();
    const knobs = await load(KNOBS_REL);
    const root = host();
    knobs.renderKnobPanel(root, Object.assign({ roster_defaults: OPUS_DEFAULTS }, FULL_MANIFEST), {});
    const out = knobs.readKnobValues(root);
    assert.equal(out.temperature, undefined, 'an untouched temperature is written');
    assert.equal(out.top_p, undefined, 'an untouched top-p is written');
    const temp = root.querySelector('[data-knob="temperature"]').querySelector('[data-knob-input]');
    assert.equal(temp.getAttribute('placeholder'), 'Model default');
    temp.value = '3';
    fire(temp, 'change');
    assert.equal(knobs.knobsInvalid(root), true, 'a temperature above the model max saves');
});

test('Top-p goes where Temperature goes: hidden for a model that takes no sampling', async () => {
    installDom();
    const knobs = await load(KNOBS_REL);
    const root = host();
    // the real preview payload: temperature_max null, no *_supported flags
    knobs.renderKnobPanel(root, { temperature_max: null, max_output_tokens: 8192 }, {});
    // booleans, not nodes: a failing assert must not print a whole DOM tree
    assert.equal(!!root.querySelector('[data-knob="temperature"]'), false);
    assert.equal(!!root.querySelector('[data-knob="top_p"]'), false, 'top-p offered where it is never sent');
    const shown = host();
    knobs.renderKnobPanel(shown, { temperature_max: 1, max_output_tokens: 8192 }, {});
    assert.ok(shown.querySelector('[data-knob="top_p"]'), 'top-p hidden where it is sent');
});

test('negative: no parked knob is ever written on save', async () => {
    installDom();
    const knobs = await load(KNOBS_REL);
    const root = host();
    knobs.renderKnobPanel(root, Object.assign({ roster_defaults: OPUS_DEFAULTS }, FULL_MANIFEST), {});
    const out = knobs.readKnobValues(root);
    const paths = knobs.ROSTER_KNOBS.filter((k) => PARKED_IDS.indexOf(k.id) !== -1).map((k) => k.path);
    paths.forEach((p) => assert.equal(Object.prototype.hasOwnProperty.call(out, p), false, p + ' was written'));
});

test('aimakeup b2: the parked Custom instructions knob is gone (its words are the System prompt layer)', async () => {
    installDom();
    const knobs = await load(KNOBS_REL);
    const root = host();
    knobs.renderKnobPanel(root, FULL_MANIFEST, {});
    assert.equal(root.querySelector('[data-knob="system_prompt"]'), null, 'the retired knob is still drawn');
    assert.equal(knobs.ROSTER_KNOBS.some((k) => k.id === 'system_prompt'), false, 'the retired knob is still listed');
    assert.equal(textOf(root).indexOf('Custom instructions are coming'), -1, 'the parked line is still shown');
});

test('the rare knobs sit in a closed More options fold; effort and Longest reply lead', async () => {
    installDom();
    const knobs = await load(KNOBS_REL);
    const root = host();
    knobs.renderKnobPanel(root, Object.assign({ roster_defaults: OPUS_DEFAULTS }, FULL_MANIFEST), {});
    const more = root.querySelector('[data-knob-more]');
    const body = root.querySelector('[data-knob-more-body]');
    assert.ok(more && body, 'fold missing');
    assert.equal(more.getAttribute('aria-expanded'), 'false');
    assert.equal(body.getAttribute('hidden'), 'true');
    assert.equal(body.querySelector('[data-knob="thinking"]'), null, 'effort folded away');
    assert.equal(body.querySelector('[data-knob="max_tokens"]'), null, 'Longest reply folded away');
    assert.ok(body.querySelector('[data-knob="seed"]'), 'seed not in the fold');
    assert.equal(root.children[0].getAttribute('data-knob'), 'thinking', 'effort is not first');
    click(more);
    assert.equal(more.getAttribute('aria-expanded'), 'true');
    assert.equal(body.getAttribute('hidden'), null);
});

test('effort marks the model default, and an untouched effort is not written', async () => {
    installDom();
    const knobs = await load(KNOBS_REL);
    const root = host();
    knobs.renderKnobPanel(root, Object.assign({ roster_defaults: OPUS_DEFAULTS }, FULL_MANIFEST), {});
    const def = root.querySelector('[data-effort-default]');
    assert.equal(def.getAttribute('data-effort-level'), 'medium');
    assert.equal(def.getAttribute('aria-checked'), 'true');
    assert.equal(root.querySelector('[data-effort-cost]'), null, 'a cost chip with no citation');
    assert.equal(knobs.readKnobValues(root).reasoning_effort, undefined);
    click(root.querySelector('[data-effort-level="xhigh"]'));
    assert.equal(knobs.readKnobValues(root).reasoning_effort, 'xhigh');
});

test('inline validation rejects a Longest reply above the model limit', async () => {
    installDom();
    const knobs = await load(KNOBS_REL);
    const root = host();
    knobs.renderKnobPanel(root, Object.assign({ roster_defaults: OPUS_DEFAULTS }, FULL_MANIFEST),
        { max_tokens_mode: 'custom', max_tokens: 4000 });
    assert.equal(knobs.knobsInvalid(root), false, 'a valid number was refused');
    const input = root.querySelector('[data-reply-custom]');
    input.value = '999999';
    fire(input, 'input');
    const row = root.querySelector('[data-knob="max_tokens"]');
    assert.equal(row.getAttribute('data-invalid'), '1', 'out-of-range reply was not marked invalid');
    assert.equal(knobs.knobsInvalid(root), true, 'save would go ahead with a bad number');
});

test('model dropdown populates from a mocked known-models response', async () => {
    installDom();
    const cards = await load(CARDS_REL);
    const restore = installFetch(async (url) => {
        const u = String(url);
        if (u.indexOf('/api/engine-rebuild/agent-capabilities/known-models') !== -1) {
            return jsonOk({
                provider: 'anthropic',
                models: [
                    { model_id: 'claude-opus-4', display_name: 'Opus 4' },
                    { model_id: 'claude-sonnet-4', display_name: 'Sonnet 4' }
                ]
            });
        }
        return jsonOk({});
    });
    const sel = global.document.createElement('select');
    sel.setAttribute('data-model-select', '1');
    global.document.body.appendChild(sel);
    await cards.populateModelDropdown(sel, 'anthropic');
    restore();
    const opts = sel.querySelectorAll('option');
    const values = [];
    for (let i = 0; i < opts.length; i++) values.push(opts[i].value);
    assert.ok(values.indexOf('claude-opus-4') !== -1, 'live Opus id missing');
    assert.ok(values.indexOf('claude-sonnet-4') !== -1, 'live Sonnet id missing');
    assert.equal(sel.parentNode
        && sel.parentNode.querySelector('[data-typed-not-verified]'), null,
        'typed-not-verified shown on a successful list');
});

test('fallback path renders typed, not verified when the mock returns !ok', async () => {
    installDom();
    const cards = await load(CARDS_REL);
    const restore = installFetch(async (url) => {
        if (String(url).indexOf('known-models') !== -1) return jsonFail(502);
        return jsonOk({});
    });
    const wrap = host();
    const sel = global.document.createElement('select');
    wrap.appendChild(sel);
    await cards.populateModelDropdown(sel, 'openai');
    restore();
    const label = wrap.querySelector('[data-typed-not-verified]');
    assert.ok(label, 'fallback label missing on !ok');
    assert.ok(textOf(label).indexOf('typed, not verified') !== -1,
        'label text was not "typed, not verified"');
    assert.ok(wrap.querySelector('[data-model-free-text]'),
        'free-text fallback input missing on !ok');
});

test('fallback path renders typed, not verified when the mock throws', async () => {
    installDom();
    const cards = await load(CARDS_REL);
    const restore = installFetch(async (url) => {
        if (String(url).indexOf('known-models') !== -1) throw new Error('offline');
        return jsonOk({});
    });
    const wrap = host();
    const sel = global.document.createElement('select');
    wrap.appendChild(sel);
    await cards.populateModelDropdown(sel, 'google');
    restore();
    const label = wrap.querySelector('[data-typed-not-verified]');
    assert.ok(label, 'fallback label missing on throw');
    assert.ok(textOf(label).indexOf('typed, not verified') !== -1,
        'label text was not "typed, not verified" on throw');
});

test('key select shows only that provider\'s keys', async () => {
    installDom();
    const cards = await load(CARDS_REL);
    const keys = [
        { id: 'k-g', provider: 'google', name: 'Studio', key_preview: 'AIza***abcd' },
        { id: 'k-o', provider: 'openai', name: 'Platform', key_preview: 'sk-1***wxyz' }
    ];
    const sel = global.document.createElement('select');
    global.document.body.appendChild(sel);
    cards.paintKeySelect(sel, keys, 'google');
    const opts = sel.querySelectorAll('option');
    const values = [];
    const labels = [];
    for (let i = 0; i < opts.length; i++) {
        values.push(opts[i].value);
        labels.push(textOf(opts[i]));
    }
    assert.ok(values.indexOf('k-g') !== -1, 'google key missing');
    assert.equal(values.indexOf('k-o'), -1, 'openai key leaked into google select');
    assert.ok(labels.join(' ').indexOf('sk-1') === -1,
        'foreign key preview leaked into google select');
});

function ticks(n) {
    let p = Promise.resolve();
    for (let i = 0; i < (n || 8); i++) p = p.then(() => new Promise((r) => setTimeout(r, 0)));
    return p;
}

test('Add a new key inside Add a model saves to the key list by name; the value leaves the DOM', async () => {
    installDom();
    const cards = await load(CARDS_REL);
    const SECRET = 'sk-live-secret-NEVER-RENDER';
    const added = [];
    const managed = [];
    const restore = installFetch(async (url, opts) => {
        const u = String(url);
        if (u.indexOf('/api/agents/keys/add') !== -1) {
            added.push(JSON.parse(opts && opts.body ? opts.body : '{}'));
            return jsonOk({ key: { id: 'k-new', name: 'Work key', provider: 'anthropic' } });
        }
        if (u.indexOf('/api/agents/keys') !== -1) {
            return jsonOk({ keys: [{ id: 'k-old', name: 'Home', provider: 'anthropic', preview: 'sk-ant-...abcd' }] });
        }
        if (u.indexOf('/api/agents?') !== -1 || u.endsWith('/api/agents')) {
            return jsonOk({ agents: [] });
        }
        if (u.indexOf('/api/engine-rebuild/agent-capabilities/known-models') !== -1) {
            return jsonOk({ provider: 'anthropic', models: [{ model_id: 'claude-opus-4', display_name: 'Opus 4' }] });
        }
        if (u.indexOf('/api/engine-rebuild/agent-capabilities/preview') !== -1) {
            return jsonOk(Object.assign({ provider: 'anthropic', model: 'claude-opus-4' }, FULL_MANIFEST));
        }
        if (u.indexOf('/api/agents/manage') !== -1) {
            managed.push(JSON.parse(opts && opts.body ? opts.body : '{}'));
            return jsonOk({ success: true, message: 'ok' });
        }
        return jsonOk({});
    });
    try {
        const root = host();
        await cards.renderRoster(root, {});
        click(root.querySelector('[data-add-model]'));
        const provider = root.querySelector('[data-add-provider]');
        assert.ok(provider, 'provider select missing');
        provider.value = 'anthropic';
        fire(provider, 'change');
        await ticks();
        const keySel = root.querySelector('[data-add-key-select]');
        assert.ok(keySel, 'key select missing');
        keySel.value = '__new__';
        fire(keySel, 'change');
        const name = root.querySelector('[data-add-key-name]');
        const value = root.querySelector('[data-add-key-value]');
        assert.ok(name && value, 'add-key fields missing');
        // no name: refused in words, nothing sent, the typed key kept for a retry
        value.value = SECRET;
        click(root.querySelector('[data-add-key-save]'));
        await ticks();
        assert.equal(added.length, 0, 'a key without a name was sent');
        assert.ok(textOf(root.querySelector('[data-add-key-note]')).indexOf('name') !== -1, 'no reason given');
        assert.equal(value.value, SECRET, 'the typed key was lost on a refusal');
        name.value = 'Work key';
        click(root.querySelector('[data-add-key-save]'));
        await ticks();
        assert.equal(added.length, 1, 'add-new-key did not POST to the key list');
        assert.equal(added[0].api_key, SECRET);
        assert.equal(added[0].name, 'Work key');
        assert.equal(added[0].provider, 'anthropic');
        assert.equal(keySel.value, 'k-new', 'the new key is not the chosen one');
        assert.equal(managed.length, 0, 'saving a key made a model');
        const after = dumpDom(root);
        assert.equal(after.indexOf(SECRET), -1, 'secret still in the DOM after save: ' + after.slice(0, 200));
    } finally {
        restore();
    }
});

const KEY_LIST = [
    { id: 'k1', name: 'Studio', provider: 'google', preview: 'AIza...abcd', created_at: '2026-09-01',
        agent_ids: ['g1', 'g2'], agent_names: ['Gemini', 'Gemini Flash'] },
    { id: 'k2', name: 'Platform', provider: 'openai', preview: 'sk-proj-...wxyz', created_at: '2026-08-01',
        agent_ids: [], agent_names: [] }
];

function keysFetch(check) {
    return installFetch(async (url, opts) => {
        const u = String(url);
        if (u.indexOf('/api/agents/keys/check') !== -1) return check(JSON.parse(opts.body));
        if (u.indexOf('/api/agents/keys') !== -1) return jsonOk({ keys: KEY_LIST.map((k) => Object.assign({}, k)) });
        return jsonOk({});
    });
}

function rowOf(root, id) {
    return root.querySelector('[data-key-row="' + id + '"]');
}

test('keys are one named list, each row with its provider, preview, date, users and state', async () => {
    installDom();
    const keysMod = await load(KEYS_REL);
    const restore = keysFetch(() => jsonOk({}));
    try {
        const root = host();
        await keysMod.renderApiKeys(root, {});
        assert.equal(root.querySelector('[data-provider-group]'), null, 'keys are grouped by provider again');
        assert.ok(textOf(root.querySelector('[data-keys-count]')).indexOf('2 keys') !== -1);
        const row = rowOf(root, 'k1');
        assert.ok(row, 'key row missing');
        assert.ok(textOf(row.querySelector('[data-key-name]')).indexOf('Studio') !== -1, 'name missing');
        const meta = textOf(row.querySelector('[data-key-meta]'));
        assert.ok(meta.indexOf('AIza...abcd') !== -1, 'preview missing: ' + meta);
        assert.ok(meta.indexOf('added') !== -1, 'date missing: ' + meta);
        const used = textOf(row.querySelector('[data-key-used-by]'));
        assert.ok(used.indexOf('Used by Gemini and Gemini Flash') !== -1, used);
        assert.ok(textOf(rowOf(root, 'k2').querySelector('[data-key-used-by]')).indexOf('Not used by a model yet') !== -1);
        assert.ok(textOf(row.querySelector('[data-key-status]')).indexOf('Not checked') !== -1, 'no state pill');
        assert.ok(textOf(row.querySelector('[data-key-check]')).indexOf('Check key') !== -1);
        assert.equal(row.querySelector('[data-key-test]'), null, 'a Test button is left');
    } finally {
        restore();
    }
});

test('usedByText names up to three models, then counts the rest', async () => {
    installDom();
    const row = await load('js/components/settings/api-keys-row.js');
    assert.equal(row.usedByText([]), 'Not used by a model yet.');
    assert.equal(row.usedByText(['A']), 'Used by A');
    assert.equal(row.usedByText(['A', 'B', 'C']), 'Used by A, B and C');
    assert.equal(row.usedByText(['A', 'B', 'C', 'D', 'E']), 'Used by A, B, C and 2 more');
});

test('Check key: a working key says so inline and the pill turns Working', async () => {
    installDom();
    const keysMod = await load(KEYS_REL);
    const asked = [];
    const restore = keysFetch((body) => {
        asked.push(body);
        return jsonOk({ ok: true, kind: 'ok', reason: 'Google accepted this key. The model list was refreshed (3 models).' });
    });
    try {
        const root = host();
        await keysMod.renderApiKeys(root, {});
        click(rowOf(root, 'k1').querySelector('[data-key-check]'));
        await ticks();
        assert.deepEqual(asked, [{ id: 'k1' }], 'the check is asked by key id only');
        const result = rowOf(root, 'k1').querySelector('[data-key-result]');
        assert.equal(result.getAttribute('data-ok'), '1', 'success result was not marked ok');
        assert.ok(textOf(result).indexOf('model list was refreshed') !== -1);
        assert.ok(textOf(rowOf(root, 'k1').querySelector('[data-key-status]')).indexOf('Working') !== -1);
    } finally {
        restore();
    }
});

test('Check key: a refused key says why once, and a check that never answered leaves the state alone', async () => {
    installDom();
    const keysMod = await load(KEYS_REL);
    const WHY = 'This account has no credits. Add credits with OpenAI, then check again. The model list was not refreshed.';
    const restore = keysFetch((body) => (body.id === 'k2'
        ? jsonOk({ ok: false, kind: 'credits', reason: WHY })
        : jsonFail(500)));
    try {
        const root = host();
        await keysMod.renderApiKeys(root, {});
        const row = rowOf(root, 'k2');
        click(row.querySelector('[data-key-check]'));
        await ticks();
        const result = row.querySelector('[data-key-result]');
        assert.equal(result.getAttribute('data-ok'), '0', 'failure result was not marked failed');
        assert.ok(textOf(result).indexOf('This account has no credits') !== -1);
        assert.ok(textOf(row.querySelector('[data-key-status]')).indexOf('Not working') !== -1);
        assert.equal(row.querySelector('[data-key-help]').hidden, true, 'the reason is printed twice');
        // the other polarity: the route failed, so nothing is known about the key
        const other = rowOf(root, 'k1');
        click(other.querySelector('[data-key-check]'));
        await ticks();
        assert.equal(other.querySelector('[data-key-result]').getAttribute('data-ok'), '0');
        assert.ok(textOf(other.querySelector('[data-key-result]')).length > 0, 'a failed check says nothing');
        assert.ok(textOf(other.querySelector('[data-key-status]')).indexOf('Not checked') !== -1,
            'a check that never answered changed the state');
    } finally {
        restore();
    }
});

test('roster card shows key present, last used, last error, disable, duplicate', async () => {
    installDom();
    const cards = await load(CARDS_REL);
    const restore = installFetch(async (url) => {
        const u = String(url);
        if (u.indexOf('/api/agents') !== -1 && u.indexOf('manage') === -1) {
            return jsonOk({
                agents: [{
                    id: 'a1', name: 'Opus', provider: 'anthropic',
                    model: 'claude-opus-4', api_key: 'sk-1***abcd',
                    enabled: true, last_used: '2026-09-18', last_error: '429 rate limit',
                    parameters: {}
                }]
            });
        }
        if (u.indexOf('known-models') !== -1) {
            return jsonOk({ provider: 'anthropic', models: [] });
        }
        if (u.indexOf('/api/agents/keys') !== -1) {
            return jsonOk({ keys: [{ key_preview: 'sk-1***abcd', provider: 'anthropic', agent_ids: ['a1'] }] });
        }
        return jsonOk({});
    });
    const root = host();
    await cards.renderRoster(root, {});
    restore();
    const card = root.querySelector('[data-roster-card="a1"]');
    assert.ok(card, 'roster card missing');
    assert.ok(card.querySelector('[data-card-status="key"]'), 'key status missing');
    assert.ok(card.querySelector('[data-card-status="last-used"]'), 'last used missing');
    assert.ok(card.querySelector('[data-card-status="last-error"]'), 'last error missing');
    assert.ok(card.querySelector('[data-card-disable]'), 'disable-without-delete missing');
    assert.ok(card.querySelector('[data-card-duplicate]'), 'duplicate missing');
    assert.ok(card.querySelector('[data-card-drag]'), 'drag handle missing');
});


test('a reload keeps the list on screen until the new one is ready, and the newest reload wins', async () => {
    installDom();
    const keysMod = await load(KEYS_REL);
    const waiting = [];
    const restore = installFetch((url) => new Promise((resolve) => { waiting.push({ url: String(url), resolve }); }));
    const list = (names) => jsonOk({ keys: names.map((n, i) => ({ id: 'k' + i, name: n, provider: 'openai',
        preview: 'sk-proj-...000' + i, created_at: '2026-08-01', agent_ids: [], agent_names: [] })) });
    const names = (root) => Array.from(root.querySelectorAll('[data-key-name]')).map((n) => textOf(n).trim());
    try {
        const root = host();
        const first = keysMod.renderApiKeys(root, {});
        await ticks();
        assert.ok(textOf(root.querySelector('[data-keys-count]')).indexOf('Loading') !== -1, 'the first paint says it is loading');
        waiting.shift().resolve(list(['One']));
        await first;
        assert.deepEqual(names(root), ['One']);
        // two reloads at once (two changes in a row); the older answer comes back last
        const older = keysMod.renderApiKeys(root, {});
        const newer = keysMod.renderApiKeys(root, {});
        await ticks();
        assert.deepEqual(names(root), ['One'], 'the list went blank while it reloaded');
        assert.equal(waiting.length, 2);
        const [a, b] = waiting.splice(0, 2);
        b.resolve(list(['One', 'Two']));
        await newer;
        assert.deepEqual(names(root), ['One', 'Two']);
        a.resolve(list(['Stale']));
        await older;
        await ticks();
        assert.deepEqual(names(root), ['One', 'Two'], 'an older reload replaced a newer one');
        assert.equal(root.querySelectorAll('[data-keys-surface]').length, 1, 'two key lists on screen');
    } finally {
        restore();
    }
});


test('a check still running when the list repaints shows its answer on the new row', async () => {
    installDom();
    const keysMod = await load(KEYS_REL);
    let answerCheck = null;
    const restore = installFetch((url, opts) => {
        const u = String(url);
        if (u.indexOf('/api/agents/keys/check') !== -1) {
            return new Promise((resolve) => { answerCheck = resolve; });
        }
        return Promise.resolve(jsonOk({ keys: KEY_LIST.map((k) => Object.assign({}, k)) }));
    });
    try {
        const root = host();
        await keysMod.renderApiKeys(root, {});
        const oldRow = rowOf(root, 'k1');
        click(oldRow.querySelector('[data-key-check]'));
        await ticks();
        // another change repaints the list while the provider is still answering
        await keysMod.renderApiKeys(root, {});
        const row = rowOf(root, 'k1');
        assert.notEqual(row, oldRow, 'the list did not repaint');
        assert.ok(textOf(row.querySelector('[data-key-check]')).indexOf('Checking...') !== -1,
            'the new row forgot the check is running');
        assert.equal(row.querySelector('[data-key-check]').disabled, true, 'a second check can start on the new row');
        answerCheck(jsonOk({ ok: true, kind: 'ok', reason: 'Google accepted this key. The model list was refreshed (3 models).' }));
        await ticks();
        const now = rowOf(root, 'k1');
        assert.equal(now.querySelector('[data-key-result]').getAttribute('data-ok'), '1', 'the answer was lost');
        assert.ok(textOf(now.querySelector('[data-key-status]')).indexOf('Working') !== -1);
        assert.ok(textOf(now.querySelector('[data-key-check]')).indexOf('Check key') !== -1);
        assert.equal(now.querySelector('[data-key-check]').disabled, false);
        // the answer stays through the next repaint, too
        await keysMod.renderApiKeys(root, {});
        assert.equal(rowOf(root, 'k1').querySelector('[data-key-result]').getAttribute('data-ok'), '1');
    } finally {
        restore();
    }
});

/* The page's prefix table is the server's (server/api_key_prefixes.json),
 * handed over with the key list; the shared module the dialogs import is the
 * one without a cache-busting query, so this sets the table they read. */
async function serverPrefixes() {
    const shared = await import(pathToFileURL(abs('js/components/settings/api-keys-shared.js')).href);
    const table = JSON.parse(fs.readFileSync(abs('server/api_key_prefixes.json'), 'utf8')).prefixes;
    shared.setKeyPrefixes(table);
    return shared;
}

test('Replace refuses only another provider\'s prefix; AIza fits both Google entries (minor 5)', async () => {
    installDom();
    const d = await load('js/components/settings/api-keys-dialogs.js');
    await serverPrefixes();
    const anthropic = { provider: 'anthropic', provider_label: 'Anthropic' };
    assert.equal(d.wrongProvider('sk-proj-abc123', anthropic),
        'This looks like an OpenAI key; this entry is for Anthropic.');
    assert.equal(d.wrongProvider('xai-abc123', anthropic), 'This looks like an xAI key; this entry is for Anthropic.');
    assert.equal(d.wrongProvider('AIzaabc123', anthropic),
        'This looks like a Google AI Studio key; this entry is for Anthropic.');
    assert.equal(d.wrongProvider('sk-ant-abc123', anthropic), null, 'its own prefix');
    assert.equal(d.wrongProvider('  sk-ant-abc123  ', anthropic), null, 'pasted with spaces');
    assert.equal(d.wrongProvider('sk-abc123', anthropic), null, 'a plain sk- is no one provider');
    assert.equal(d.wrongProvider('unknownshape', anthropic), null, 'an unknown shape is allowed');
    assert.equal(d.wrongProvider('', anthropic), null, 'empty is the required check\'s job');
    assert.equal(d.wrongProvider('AIzaabc123', { provider: 'google' }), null);
    assert.equal(d.wrongProvider('sk-proj-abc123', { provider: '' }), null, 'a key with no provider: nothing to compare');
    assert.equal(d.wrongProvider('AIzaabc123', { provider: 'vertex', provider_label: 'Google Vertex AI' }), null,
        'a Vertex key has Google\'s prefix');
    assert.equal(d.wrongProvider('sk-proj-abc', { provider: 'azure_openai', provider_label: 'Azure OpenAI' }),
        'This looks like an OpenAI key; this entry is for Azure OpenAI.');
});


/* ---- settingslift S4 attempt 5 ------------------------------------------ */

function keyList(names) {
    return jsonOk({ keys: names.map((n, i) => ({ id: 'k' + i, name: n, provider: 'openai',
        preview: 'sk-proj-...000' + i, created_at: '2026-08-01', agent_ids: [], agent_names: [] })) });
}

function shownNames(root) {
    return Array.from(root.querySelectorAll('[data-key-name]')).map((n) => textOf(n).trim());
}

test('a background reload asked for during a load runs once when it ends, never dropped (minor 2)', async () => {
    installDom();
    const keysMod = await load(KEYS_REL);
    const waiting = [];
    const restore = installFetch((url) => new Promise((resolve) => { waiting.push({ url: String(url), resolve }); }));
    try {
        const root = host();
        const first = keysMod.renderApiKeys(root, {});
        await ticks();
        waiting.shift().resolve(keyList(['One']));
        await first;
        const fore = keysMod.renderApiKeys(root, {});           // a change here: a load is running
        await ticks();
        assert.equal(waiting.length, 1);
        // another tab changed a key twice while that load runs
        assert.equal(await keysMod.renderApiKeys(root, { background: true }), null);
        assert.equal(await keysMod.renderApiKeys(root, { background: true }), null);
        assert.equal(waiting.length, 1, 'a background reload cut across the running load');
        waiting.shift().resolve(keyList(['One']));
        await fore;
        await ticks();
        assert.equal(waiting.length, 1, 'the background reload was dropped (or ran twice)');
        waiting.shift().resolve(keyList(['One', 'From the other tab']));
        await ticks();
        assert.deepEqual(shownNames(root), ['One', 'From the other tab']);
        assert.equal(waiting.length, 0, 'the queued reload ran more than once');
    } finally {
        restore();
    }
});

test('a key list request that never answers gives up, and the next reload is not blocked (minor 2)', async () => {
    installDom();
    const keysMod = await load(KEYS_REL);
    assert.equal(typeof keysMod.keysTiming.loadMs, 'number');
    assert.ok(keysMod.keysTiming.loadMs >= 5000, 'the page timeout is a real one');
    const saved = keysMod.keysTiming.loadMs;
    keysMod.keysTiming.loadMs = 40;
    const calls = [];
    const restore = installFetch((url) => {
        calls.push(String(url));
        if (calls.length === 1) return new Promise(() => {});   // hangs forever
        return Promise.resolve(keyList(['Back']));
    });
    try {
        const root = host();
        await keysMod.renderApiKeys(root, {});
        assert.ok(root.querySelector('[data-keys-error]'), 'a hung load did not end as an error');
        await keysMod.renderApiKeys(root, { background: true });
        await ticks();
        assert.equal(calls.length, 2, 'the hung request still blocks reloads');
        assert.deepEqual(shownNames(root), ['Back']);
    } finally {
        keysMod.keysTiming.loadMs = saved;
        restore();
    }
});

test('the status line never stacks its clear-on-click listeners (minor 10)', async () => {
    installDom();
    const keysMod = await load(KEYS_REL);
    const restore = installFetch(() => Promise.resolve(keyList(['One', 'Two'])));
    try {
        const root = host();
        await keysMod.renderApiKeys(root, {});
        // one paint that both selects a row with a note and says a key was gone
        const wrap = await keysMod.renderApiKeys(root, { select: 'k1', note: 'Picked.', gone: true });
        const clicks = (wrap._listeners && wrap._listeners.click) || [];
        assert.equal(clicks.length, 1, 'say() stacked ' + clicks.length + ' click listeners');
        assert.equal(textOf(wrap.querySelector('[data-keys-note]')).trim(),
            'That key was changed in another window. The list is up to date now.');
    } finally {
        restore();
    }
});

test('the key list hands the page the server\'s prefix table (one source, minor 9)', async () => {
    installDom();
    const keysMod = await load(KEYS_REL);
    const shared = await import(pathToFileURL(abs('js/components/settings/api-keys-shared.js')).href);
    shared.setKeyPrefixes([]);
    assert.equal(shared.prefixOf('sk-ant-abc'), null, 'the page kept a table of its own');
    const table = JSON.parse(fs.readFileSync(abs('server/api_key_prefixes.json'), 'utf8')).prefixes;
    const restore = installFetch(() => Promise.resolve(jsonOk({ keys: [], key_prefixes: table })));
    try {
        await keysMod.renderApiKeys(host(), {});
        assert.equal(shared.prefixOf('  sk-ant-abc').provider, 'anthropic');
        assert.deepEqual(shared.prefixOf('AIzaXYZ').also, ['vertex']);
        assert.equal(shared.prefixOf('sk-plain'), null);
    } finally {
        restore();
    }
});

test('a newer check is known by the server\'s number, even within one second (minor 6)', async () => {
    installDom();
    const row = await load('js/components/settings/api-keys-row.js');
    const same = '2026-09-27T10:00:00.000+00:00';
    const c = (seq, at) => ({ answer: { check: { ok: true, at: at, seq: seq } }, serverAt: '' });
    assert.equal(row.serverIsNewer({ at: same, seq: 8 }, c(7, same)), true, 'same time, higher number');
    assert.equal(row.serverIsNewer({ at: same, seq: 7 }, c(7, same)), false, 'the same check');
    assert.equal(row.serverIsNewer({ at: '2026-09-27T10:00:00.250+00:00' }, c(undefined, same)), true,
        'no numbers: the later millisecond');
    assert.equal(row.serverIsNewer({ at: same }, c(undefined, '2026-09-27T10:00:00.250+00:00')), false);
});

test('a key gone while a dialog is open never moves focus out of it (minor 3)', async () => {
    installDom();
    const keysMod = await load(KEYS_REL);
    const restore = installFetch(() => Promise.resolve(keyList(['One', 'Two'])));
    try {
        const root = host();   // host() installs the document this test uses
        const document = global.document;
        await keysMod.renderApiKeys(root, {});
        // a dialog is open (Add a model is a <dialog open>), the person types in it
        const dialog = document.createElement('dialog');
        dialog.setAttribute('open', '');
        const field = document.createElement('input');
        dialog.appendChild(field);
        document.body.appendChild(dialog);
        field.focus();
        // a Check key answered 404: the list re-loads, says so, and would focus a neighbour
        await keysMod.renderApiKeys(root, { gone: true, focusNear: ['k1'] });
        assert.equal(document.activeElement, field, 'focus left the open dialog');
        assert.ok(textOf(root.querySelector('[data-keys-note]')).indexOf('changed in another window') !== -1);
        document.body.removeChild(dialog);
        await keysMod.renderApiKeys(root, { gone: true, focusNear: ['k1'] });
        assert.equal(document.activeElement, root.querySelector('[data-key-row="k1"]'), 'no dialog: the neighbour');
    } finally {
        restore();
    }
});

/* -- attempt 6 (addendum 6) ------------------------------------------------ */

const SHARED_URL = pathToFileURL(abs('js/components/settings/api-keys-shared.js')).href;
const ADD_KEY_REL = 'js/components/settings/roster-add-key.js';

function optionValues(select) {
    return Array.from(select.querySelectorAll('option')).map((o) => o.value);
}

test('Add a model gives up on a key list that never answers (blocking 2)', async () => {
    installDom();
    const shared = await import(SHARED_URL);
    assert.equal(typeof shared.fetchKeyList, 'function', 'the timed key-list fetch is not in api-keys-shared.js');
    const addKey = await load(ADD_KEY_REL);
    const saved = shared.keysTiming.loadMs;
    shared.keysTiming.loadMs = 40;
    const restore = installFetch(() => new Promise(() => {}));   // never answers
    try {
        const parts = addKey.paintKeyStep(global.document.createElement('div'), []);
        const fallback = [{ id: 'k-f', provider: 'openai', name: 'Kept' }];
        const done = addKey.refreshKeyChoices(parts, 'openai', fallback).then(() => 'done');
        const outcome = await Promise.race([done, new Promise((r) => setTimeout(() => r('hung'), 1000))]);
        assert.equal(outcome, 'done', 'a key list that never answers holds Add a model forever');
        assert.ok(optionValues(parts.select).indexOf('k-f') !== -1, 'the keys already known were not offered');
    } finally {
        shared.keysTiming.loadMs = saved;
        restore();
    }
});

test('Add a model: an older, slower answer never fills the picker for a provider no longer chosen (blocking 2)',
    async () => {
        installDom();
        const addKey = await load(ADD_KEY_REL);
        const waiting = [];
        const restore = installFetch(() => new Promise((resolve) => { waiting.push(resolve); }));
        try {
            const parts = addKey.paintKeyStep(global.document.createElement('div'), []);
            const both = () => jsonOk({ keys: [{ id: 'k-o', provider: 'openai', name: 'Platform' },
                { id: 'k-g', provider: 'google', name: 'Studio' }] });
            const first = addKey.refreshKeyChoices(parts, 'openai');
            await ticks();
            const second = addKey.refreshKeyChoices(parts, 'google');
            await ticks();
            assert.equal(waiting.length, 2);
            waiting[1](both());   // the second switch answers first
            await second;
            waiting[0](both());   // the first switch's answer lands last
            await first;
            await ticks();
            const values = optionValues(parts.select);
            assert.ok(values.indexOf('k-g') !== -1, 'the chosen provider\'s key is missing');
            assert.equal(values.indexOf('k-o'), -1, 'an older answer filled the picker with another provider\'s key');
            assert.equal(parts.select.value, 'k-g');
        } finally {
            restore();
        }
    });

// Add a model's key picker while the provider's saved keys load (attempt 7:
// on a busy PC that read is slow, and the picker used to offer every
// provider's keys meanwhile, then throw away a choice made in that time).
const PICK_KNOWN = [
    { id: 'k-a', provider: 'anthropic', name: 'Work' },
    { id: 'k-o', provider: 'openai', name: 'Team' }
];

async function pickerLoading(extraHandler) {
    installDom();
    const addKey = await load(ADD_KEY_REL);
    const reads = [];
    const restore = installFetch((url, opts) => {
        const u = String(url);
        if (extraHandler) {
            const got = extraHandler(u, opts);
            if (got) return got;
        }
        return new Promise((resolve) => { reads.push(resolve); });
    });
    const parts = addKey.paintKeyStep(global.document.createElement('div'), PICK_KNOWN);
    addKey.bindKeyStep(parts, { value: 'anthropic' });
    const asked = addKey.refreshKeyChoices(parts, 'anthropic', PICK_KNOWN);
    return { addKey, parts, reads, restore, asked };
}

test('Add a model: while a provider\'s keys load, only that provider\'s keys are offered and it says so', async () => {
    const t = await pickerLoading();
    try {
        const during = optionValues(t.parts.select);
        assert.equal(during.indexOf('k-o'), -1, 'another provider\'s key is offered while the list loads');
        assert.ok(during.indexOf('k-a') !== -1, 'the keys already known are not offered while the list loads');
        assert.equal(t.parts.select.getAttribute('aria-busy'), 'true', 'the picker does not say it is loading');
        await ticks();
        t.reads.shift()(jsonOk({ keys: PICK_KNOWN.concat([{ id: 'k-a2', provider: 'anthropic', name: 'Home' }]) }));
        await t.asked;
        assert.ok(optionValues(t.parts.select).indexOf('k-a2') !== -1, 'the fresh list never arrived');
        assert.equal(t.parts.select.hasAttribute('aria-busy'), false, 'still says loading after the list arrived');
        assert.equal(t.parts.select.value, '', 'two keys: nobody chose, so nothing is chosen');
    } finally {
        t.restore();
    }
});

test('Add a model: a choice made while the keys load is kept when they arrive', async () => {
    const t = await pickerLoading();
    try {
        t.parts.select.value = '__new__';
        fire(t.parts.select, 'change');
        assert.equal(t.parts.inline.hidden, false, '"Add a new key" did not open');
        await ticks();
        t.reads.shift()(jsonOk({ keys: [PICK_KNOWN[0]] }));
        await t.asked;
        assert.equal(t.parts.select.value, '__new__', 'the list arriving threw away "Add a new key"');
        assert.equal(t.parts.inline.hidden, false, 'the new-key fields closed under the person');
    } finally {
        t.restore();
    }
});

test('Add a model: a key saved while an older list loads stays the chosen key', async () => {
    const t = await pickerLoading((u) => (u.indexOf('/api/agents/keys/add') !== -1
        ? Promise.resolve(jsonOk({ key: { id: 'k-new', name: 'Fresh', provider: 'anthropic' } })) : null));
    try {
        t.parts.select.value = '__new__';
        fire(t.parts.select, 'change');
        t.parts.value.value = 'sk-ant-api03-FIXTUREpickerRACEkey00112233445566';
        t.parts.name.value = 'Fresh';
        assert.equal(await t.addKey.saveInlineKey(t.parts, 'anthropic'), 'k-new');
        assert.equal(t.parts.select.value, 'k-new');
        await ticks();
        t.reads.shift()(jsonOk({ keys: PICK_KNOWN }));   // read before the save: no k-new in it
        await t.asked;
        assert.equal(t.parts.select.value, 'k-new', 'an older list took the saved key out of the picker');
        const fresh = Array.from(t.parts.select.querySelectorAll('option')).filter((o) => o.value === 'k-new');
        assert.equal(fresh.length, 1);
        assert.equal(textOf(fresh[0]).trim(), 'Fresh');
    } finally {
        t.restore();
    }
});

test('Add a model: a key chosen while the keys load, then removed elsewhere, is let go and it says so', async () => {
    const t = await pickerLoading();
    try {
        t.parts.select.value = 'k-a';
        fire(t.parts.select, 'change');
        await ticks();
        t.reads.shift()(jsonOk({ keys: [PICK_KNOWN[1], { id: 'k-a2', provider: 'anthropic', name: 'Home' },
            { id: 'k-a3', provider: 'anthropic', name: 'Spare' }] }));   // Work was removed in another window
        await t.asked;
        assert.equal(optionValues(t.parts.select).indexOf('k-a'), -1, 'a key removed elsewhere is still offered');
        assert.equal(t.parts.select.value, '', 'a key removed elsewhere is still the chosen one');
        assert.ok(textOf(t.parts.note).indexOf('another window') !== -1, 'the choice went away without a word');
    } finally {
        t.restore();
    }
});

test('Add a model: one saved key for the provider is still chosen for the person (nothing chosen yet)', async () => {
    const t = await pickerLoading();
    try {
        await ticks();
        t.reads.shift()(jsonOk({ keys: PICK_KNOWN }));
        await t.asked;
        assert.equal(t.parts.select.value, 'k-a');
    } finally {
        t.restore();
    }
});

test('another tab\'s key change re-loads this tab\'s model list too (fix 5)', async () => {
    installDom();
    const cards = await load(CARDS_REL);
    let agentReads = 0;
    const restore = installFetch(async (url) => {
        const u = String(url);
        if (u.indexOf('/api/agents/keys') !== -1) return jsonOk({ keys: [] });
        if (u.indexOf('/api/agents') !== -1 && u.indexOf('manage') === -1) {
            agentReads += 1;
            return jsonOk({ agents: [] });
        }
        return jsonOk({});
    });
    const root = host();
    root.isConnected = true;   // the shim has no isConnected; the page's own check reads it
    try {
        await cards.renderRoster(root, {});
        const before = agentReads;
        assert.ok(before > 0, 'the model list never read its models');
        const other = new BroadcastChannel('hr-api-keys');   // another tab of this browser
        other.postMessage({ changed: 'keys' });
        other.close();
        for (let i = 0; i < 50 && agentReads === before; i++) await new Promise((r) => setTimeout(r, 20));
        assert.ok(agentReads > before, 'another tab changed a key and this tab\'s model list stayed as it was');
    } finally {
        root.isConnected = false;
        restore();
    }
});

test('a hidden tab whose timers the browser holds back still re-loads on another tab\'s key change', async () => {
    // Chrome delays (and under load all but stops) timers in a hidden tab; a
    // channel message still arrives there. The re-load it asks for -- and the
    // one queued behind a load already running -- must not wait on a timer.
    installDom();
    const keysMod = await load(KEYS_REL);
    const waiting = [];
    const restore = installFetch((url) => new Promise((resolve) => { waiting.push({ url: String(url), resolve }); }));
    const realSet = global.setTimeout;
    const pause = (ms) => new Promise((r) => realSet(r, ms));
    const held = [];
    const root = host();
    root.isConnected = true;   // the shim has no isConnected; the page's own check reads it
    const other = new BroadcastChannel('hr-api-keys');   // another tab of this browser
    try {
        const first = keysMod.renderApiKeys(root, {});
        await ticks();
        waiting.shift().resolve(keyList(['One']));
        await first;
        await ticks();
        assert.deepEqual(shownNames(root), ['One']);
        global.setTimeout = (fn, ms) => { held.push(ms); return 0; };   // the tab is hidden now
        if (global.window) global.window.setTimeout = global.setTimeout;
        other.postMessage({ changed: 'keys' });
        for (let i = 0; i < 50 && waiting.length === 0; i++) await pause(10);
        assert.equal(waiting.length, 1, 'the message arrived but the re-load waited on a held timer');
        other.postMessage({ changed: 'keys' });   // a second change while that load runs
        await pause(30);
        assert.equal(waiting.length, 1, 'a second re-load cut across the running one');
        waiting.shift().resolve(keyList(['One']));
        for (let i = 0; i < 50 && waiting.length === 0; i++) await pause(10);
        assert.equal(waiting.length, 1, 'the re-load queued behind the running one waited on a held timer');
        waiting.shift().resolve(keyList(['One', 'From the other tab']));
        for (let i = 0; i < 50 && shownNames(root).length < 2; i++) await pause(10);
        assert.deepEqual(shownNames(root), ['One', 'From the other tab']);
        assert.equal(waiting.length, 0, 'the queued re-load ran more than once');
    } finally {
        other.close();
        global.setTimeout = realSet;
        if (global.window) global.window.setTimeout = realSet;
        root.isConnected = false;
        restore();
    }
});

test('a re-added key restarts its count: a lower server number is judged by time (fix 6)', async () => {
    installDom();
    const row = await load('js/components/settings/api-keys-row.js');
    const c = (seq, at) => ({ answer: { check: { ok: true, at: at, seq: seq } }, serverAt: '' });
    const ten = '2026-09-27T10:00:00.000+00:00';
    assert.equal(row.serverIsNewer({ at: '2026-09-27T11:00:00.000+00:00', seq: 1 }, c(5, ten)), true,
        'a later check with a restarted count lost to an older one');
    assert.equal(row.serverIsNewer({ at: '2026-09-27T09:00:00.000+00:00', seq: 1 }, c(5, ten)), false,
        'an older check with a lower count won');
    assert.equal(row.serverIsNewer({ at: ten, seq: 6 }, c(5, ten)), true, 'a higher number still wins');
});

test('another window takes the focused LAST key: focus goes to the one before; none left: "Add a key" (blocking 1)',
    async () => {
        installDom();
        const keysMod = await load(KEYS_REL);
        const listOf = (ids) => jsonOk({ keys: ids.map((id) => ({ id: id, name: 'Key ' + id, provider: 'openai',
            preview: 'sk-proj-...' + id, created_at: '2026-08-01', agent_ids: [], agent_names: [] })) });
        let ids = ['a', 'b', 'c'];
        const restore = installFetch(() => Promise.resolve(listOf(ids)));
        try {
            const root = host();
            const document = global.document;
            await keysMod.renderApiKeys(root, {});
            const checkOf = (id) => root.querySelector('[data-key-row="' + id + '"]').querySelector('[data-key-check]');
            // the neighbour that must NOT move: a key still in the list keeps its own control
            checkOf('a').focus();
            ids = ['b', 'a', 'c'];
            await keysMod.renderApiKeys(root, { background: true });
            // assert.ok, not equal: a failing equal prints the whole element tree (the shim's is huge)
            assert.ok(document.activeElement === checkOf('a'), 'a key still saved lost its focus');
            // the last key shown goes: the one before it in the list as shown
            checkOf('c').focus();
            ids = ['b', 'a'];
            await keysMod.renderApiKeys(root, { background: true });
            assert.ok(document.activeElement === root.querySelector('[data-key-row="a"]'),
                'the focused last key went and focus did not go to the key before it');
            // every key goes: "Add a key"
            checkOf('b').focus();
            ids = [];
            await keysMod.renderApiKeys(root, { background: true });
            assert.ok(document.activeElement === root.querySelector('[data-add-key]'),
                'the last key went and focus did not go to "Add a key"');
        } finally {
            restore();
        }
    });
