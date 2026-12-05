// tests/test_vertexroster_ui.js -- vertexroster, the Add Model list EXECUTED.
//
// Runs the real modules under the settings dom shim (no browser): the live
// Add Model <select> names the serving key kind per row, never a key; the
// shared model-pick source keeps served_by and gives a Vertex agent's LIVE
// list the routable publishers/ form. Run by tests/test_vertexroster.py
// (node --test), so the slice's check command executes it.
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');
const { pathToFileURL } = require('url');
const { installDom, makeEl } = require('./settings_redesign/dom-shim');

const ROOT = path.join(__dirname, '..');
const PICKS = path.join(ROOT, 'js', 'components', 'settings-tabs', 'agent-add-flow-pick-lists.js');
const MPS = path.join(ROOT, 'js', 'services', 'model-pick-source.js');

async function loadPicks() {
    return import(pathToFileURL(PICKS).href + '?t=' + Date.now() + Math.random());
}

function mountSelect() {
    installDom();
    const sel = makeEl('select');
    sel.setAttribute('id', 'aaf-model-select');
    document.body.appendChild(sel);
    return sel;
}

const FP_V = 'a1b2c3d4e5f6';
const FP_S = '0123456789ab';

test('each live row names the key kind that lists it', async () => {
    const sel = mountSelect();
    const picks = await loadPicks();
    picks.populateModelSelect([
        { model_id: 'gemini-a', display_name: 'Gemini A',
          served_by: [{ kind: 'vertex', fingerprint: FP_V }] },
        { model_id: 'gemini-b', display_name: 'Gemini B',
          served_by: [{ kind: 'ai_studio', fingerprint: FP_S },
                      { kind: 'vertex', fingerprint: FP_V }] },
        { model_id: 'gemini-c', display_name: '',
          served_by: [{ kind: 'ai_studio', fingerprint: FP_S }] },
    ]);
    const opts = sel.children.slice(1);
    assert.deepEqual(opts.map((o) => o.value), ['gemini-a', 'gemini-b', 'gemini-c']);
    assert.deepEqual(opts.map((o) => o.textContent), [
        'Gemini A (Vertex)', 'Gemini B (Vertex + AI Studio)', 'gemini-c (AI Studio)']);
    assert.equal(opts[0].title, 'Listed by your Vertex key (key id ' + FP_V + ')');
    assert.equal(opts[1].title, 'Listed by your AI Studio key (key id ' + FP_S
        + '); Listed by your Vertex key (key id ' + FP_V + ')');
});

test('a row without served_by renders exactly as before', async () => {
    const sel = mountSelect();
    const picks = await loadPicks();
    picks.populateModelSelect([{ model_id: 'claude-x', display_name: 'Claude X' }]);
    const opt = sel.children[1];
    assert.equal(opt.textContent, 'Claude X');
    assert.equal(opt.title, undefined);
});

test('a malformed or unknown served_by never crashes and never shows a raw token', async () => {
    const sel = mountSelect();
    const picks = await loadPicks();
    const leaked = 'AQ.Ab8RN6-this-looks-like-a-key';
    picks.populateModelSelect([
        { model_id: 'g1', display_name: 'G1', served_by: 'vertex' },
        { model_id: 'g2', display_name: 'G2', served_by: [null, 7, { kind: 'future_kind', fingerprint: FP_V }] },
        { model_id: 'g3', display_name: 'G3', served_by: [{ kind: 'vertex', fingerprint: leaked }] },
    ]);
    const opts = sel.children.slice(1);
    assert.deepEqual(opts.map((o) => o.textContent), ['G1', 'G2', 'G3 (Vertex)']);
    assert.equal(opts[0].title, undefined);
    assert.equal(opts[1].title, undefined);
    assert.equal(opts[2].title, 'Listed by your Vertex key');
    opts.forEach((o) => {
        assert.ok(!String(o.textContent).includes(leaked));
        assert.ok(!String(o.title || '').includes(leaked));
    });
});

// --- model-pick-source (the in-chat + settings switchers) -------------------

function loadModelPickSource(fetchImpl) {
    installDom();
    global.fetch = fetchImpl;
    delete global.window.ModelPickSource;
    const src = fs.readFileSync(MPS, 'utf8');
    // Classic <script>: evaluate it against the shim's window.
    new Function('window', 'document', 'fetch', 'console', src)(global.window, global.document, fetchImpl, console);
    return global.window.ModelPickSource;
}

function refreshReturning(models) {
    return async (url) => {
        if (String(url).indexOf('/api/agents/refresh-capabilities') !== -1) {
            return { ok: true, json: async () => ({ models: models, absent_model_ids: [] }) };
        }
        return { ok: true, json: async () => ({ models: [] }) };
    };
}

test('a Vertex agent live list gets the routable publishers/ form and keeps served_by', async () => {
    const served = [{ kind: 'vertex', fingerprint: FP_V }];
    const mps = loadModelPickSource(refreshReturning([
        { model_id: 'gemini-a', display_name: 'Gemini A', served_by: served },
        { model_id: 'gemini-b', display_name: 'Gemini B', served_by: served },
    ]));
    const res = await mps.resolveModels({
        id: 'v1', provider: 'google', model: 'publishers/google/models/gemini-a' });
    assert.equal(res.provenance, 'live');
    assert.deepEqual(res.models.map((m) => m.model_id), [
        'publishers/google/models/gemini-a', 'publishers/google/models/gemini-b']);
    // the current model is matched in its stored form -- not duplicated
    assert.equal(res.models.filter((m) => m.provenance === 'current').length, 0);
    assert.deepEqual(res.models[0].served_by, served);
    assert.equal(res.models[0].display_name, 'Gemini A');
});

test('an AI Studio agent live list keeps bare ids', async () => {
    const mps = loadModelPickSource(refreshReturning([
        { model_id: 'gemini-x', display_name: 'Gemini X',
          served_by: [{ kind: 'ai_studio', fingerprint: FP_S }] },
    ]));
    const res = await mps.resolveModels({ id: 'g1', provider: 'google_ai_studio', model: 'gemini-x' });
    assert.deepEqual(res.models.map((m) => m.model_id), ['gemini-x']);
    assert.equal(res.models[0].served_by[0].kind, 'ai_studio');
});

test('a non-Google live row carries no served_by', async () => {
    const mps = loadModelPickSource(refreshReturning([
        { model_id: 'claude-x', display_name: 'Claude X' }]));
    const res = await mps.resolveModels({ id: 'a1', provider: 'anthropic', model: 'claude-x' });
    assert.equal('served_by' in res.models[0], false);
});

test('an empty Vertex refresh still falls back to the catalog', async () => {
    const mps = loadModelPickSource(async (url) => {
        if (String(url).indexOf('refresh-capabilities') !== -1) {
            return { ok: true, json: async () => ({ models: [], absent_model_ids: [] }) };
        }
        return { ok: true, json: async () => ({ models: [{ model_id: 'gemini-k', display_name: 'K' }] }) };
    });
    const res = await mps.resolveModels({ id: 'v1', provider: 'vertex', model: 'publishers/google/models/gemini-k' });
    assert.equal(res.provenance, 'catalog');
    assert.deepEqual(res.models.map((m) => m.model_id), ['publishers/google/models/gemini-k']);
});

// --- F2 (addendum 1): a row the PASTED key cannot serve is never a normal choice

const FP_P = 'feedfacecafe';   // the pasted key's short id

test('a Vertex key: an AI Studio-only row from another saved key is disabled, last, in plain words', async () => {
    const sel = mountSelect();
    const picks = await loadPicks();
    const usable = picks.populateModelSelect([
        { model_id: 'gemini-s', display_name: 'Gemini S',
          served_by: [{ kind: 'ai_studio', fingerprint: FP_S }] },
        { model_id: 'gemini-a', display_name: 'Gemini A',
          served_by: [{ kind: 'vertex', fingerprint: FP_P }] },
        { model_id: 'gemini-b', display_name: 'Gemini B',
          served_by: [{ kind: 'vertex', fingerprint: FP_P }, { kind: 'ai_studio', fingerprint: FP_S }] },
        { model_id: 'gemini-d', display_name: 'Gemini D',
          served_by: [{ kind: 'ai_studio', fingerprint: FP_P }] },   // dual-valid: its OWN AI Studio list
    ], 'vertex', FP_P);
    assert.equal(usable, 3);
    const opts = sel.children.slice(1);
    assert.deepEqual(opts.map((o) => o.value), ['gemini-a', 'gemini-b', 'gemini-d', 'gemini-s']);
    assert.deepEqual(opts.map((o) => o.disabled), [false, false, false, true]);
    assert.equal(opts[3].textContent, 'Gemini S (needs your AI Studio key)');
    assert.ok(opts[3].title.indexOf('Paste that key') !== -1);
    assert.equal(opts[2].textContent, 'Gemini D (AI Studio)');
});

test('an AI Studio key: a Vertex-only row from a saved Vertex key needs your Vertex key', async () => {
    const sel = mountSelect();
    const picks = await loadPicks();
    const usable = picks.populateModelSelect([
        { model_id: 'gemini-v', display_name: 'Gemini V',
          served_by: [{ kind: 'vertex', fingerprint: FP_V }] },
        { model_id: 'gemini-x', display_name: 'Gemini X',
          served_by: [{ kind: 'ai_studio', fingerprint: FP_P }] },
    ], 'google_ai_studio', FP_P);
    assert.equal(usable, 1);
    const opts = sel.children.slice(1);
    assert.deepEqual(opts.map((o) => [o.value, o.disabled]), [['gemini-x', false], ['gemini-v', true]]);
    assert.equal(opts[1].textContent, 'Gemini V (needs your Vertex key)');
});

test('nothing is disabled when the row or the provider cannot be judged', async () => {
    const sel = mountSelect();
    const picks = await loadPicks();
    const rows = [
        { model_id: 'claude-x', display_name: 'Claude X' },
        { model_id: 'g1', display_name: 'G1', served_by: 'vertex' },
        { model_id: 'g2', display_name: 'G2', served_by: [{ kind: 'future_kind', fingerprint: FP_V }] },
        { model_id: 'g3', display_name: 'G3', served_by: [{ kind: 'ai_studio', fingerprint: FP_S }] },
    ];
    assert.equal(picks.populateModelSelect(rows, 'anthropic', FP_P), 4);   // not a Google key
    assert.ok(sel.children.slice(1).every((o) => !o.disabled));
    assert.equal(picks.populateModelSelect(rows), 4);                      // no provider: as before
    assert.equal(picks.populateModelSelect(rows.slice(0, 3), 'vertex', FP_P), 3);
    assert.ok(sel.children.slice(1).every((o) => !o.disabled));
});

test('a malformed pasted-key id never unlocks another key row; all blocked returns 0', async () => {
    const sel = mountSelect();
    const picks = await loadPicks();
    const usable = picks.populateModelSelect([
        { model_id: 'gemini-s', display_name: 'S',
          served_by: [{ kind: 'ai_studio', fingerprint: 'AQ.not-an-id' }] },
    ], 'vertex', 'AQ.not-an-id');
    assert.equal(usable, 0);
    assert.equal(sel.children[1].disabled, true);
    assert.ok(sel.children[1].textContent.indexOf('AQ.') === -1);
    assert.ok(String(sel.children[1].title).indexOf('AQ.') === -1);
});

// --- the real Detect button, end to end (the add-flow core under the shim) -----

const FLOW_JS = path.join(ROOT, 'js', 'components', 'settings-tabs', 'agent-add-flow.js');

function mountAddFlow() {
    installDom();
    const ids = [['div', 'aaf-root'], ['input', 'agent-apikey'], ['button', 'aaf-detect-btn'],
        ['div', 'aaf-model-select-wrap'], ['select', 'aaf-model-select'],
        ['div', 'aaf-detect-manual-wrap'], ['select', 'aaf-detect-manual-select'],
        ['div', 'aaf-detect-manual-note'], ['div', 'aaf-detect-custom-wrap'],
        ['input', 'aaf-detect-manual-model']];
    const els = {};
    ids.forEach(([tag, id]) => {
        const el = makeEl(tag);
        el.setAttribute('id', id);
        if (id.endsWith('-wrap')) el.classList.add('hidden');
        document.body.appendChild(el);
        els[id] = el;
    });
    return els;
}

async function detectWith(detectBody) {
    const els = mountAddFlow();
    const calls = [];
    global.fetch = async (url) => {
        const u = String(url);
        calls.push(u);
        if (u.indexOf('/api/agents/detect-key') !== -1) return { ok: true, status: 200, json: async () => detectBody };
        if (u.indexOf('known-models') !== -1) {
            return { ok: true, json: async () => ({ models: [{ model_id: 'gemini-known', display_name: 'Known' }] }) };
        }
        if (u.indexOf('verify-models') !== -1) {
            return { ok: true, json: async () => ({ models: [{ model_id: 'gemini-ok', display_name: 'OK', verified: true }] }) };
        }
        return { ok: true, status: 200, json: async () => ({}) };
    };
    global.window.fetch = global.fetch;
    global.window.showToast = () => {};
    const mod = await import(pathToFileURL(FLOW_JS).href + '?t=' + Date.now() + Math.random());
    mod.initAddFlow();
    els['agent-apikey'].value = 'AQ.fixture-not-a-key';
    els['aaf-detect-btn'].click();
    for (let i = 0; i < 20; i += 1) await new Promise((r) => setTimeout(r, 5));
    return { els, calls };
}

test('Detect: a list the pasted Vertex key can use shows the live select', async () => {
    const { els, calls } = await detectWith({
        provider: 'vertex', confidence: 1, statuses: {}, manual_entry: false, key_fingerprint: FP_P,
        models: [{ model_id: 'gemini-a', display_name: 'A', served_by: [{ kind: 'vertex', fingerprint: FP_P }] }] });
    assert.equal(els['aaf-model-select-wrap'].classList.contains('hidden'), false);
    assert.equal(els['aaf-detect-manual-wrap'].classList.contains('hidden'), true);
    assert.equal(calls.some((u) => u.indexOf('verify-models') !== -1), false);
});

test('Detect: a list only other saved keys serve degrades to the verified grid', async () => {
    const { els, calls } = await detectWith({
        provider: 'vertex', confidence: 1, statuses: {}, manual_entry: false, key_fingerprint: FP_P,
        models: [{ model_id: 'gemini-s', display_name: 'S', served_by: [{ kind: 'ai_studio', fingerprint: FP_S }] }] });
    assert.equal(els['aaf-model-select-wrap'].classList.contains('hidden'), true);
    assert.equal(els['aaf-detect-manual-wrap'].classList.contains('hidden'), false);
    assert.ok(calls.some((u) => u.indexOf('verify-models') !== -1));
});
