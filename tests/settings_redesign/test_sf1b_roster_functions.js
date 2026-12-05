/*
 * sf-1b: "roster functions" -- the Add model dropdown fills from the LIVE list
 * for EVERY provider the roster offers (plan decision 11), and a provider
 * whose lists fail shows the typed fallback labelled "typed, not verified".
 * Both polarities; the provider set is read from roster-cards.js, never
 * hard-coded here, so a provider added there is covered without an edit.
 *
 * Run: node --test tests/settings_redesign/test_sf1b_roster_functions.js
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');
const { pathToFileURL } = require('url');
const { installDom } = require('./dom-shim');

const ROOT = path.join(__dirname, '..', '..');
const LIST_REL = 'js/components/settings/roster-model-list.js';
const CARDS_REL = 'js/components/settings/roster-cards.js';

function abs(rel) {
    return path.join(ROOT, ...rel.split('/'));
}

async function loadList() {
    return import(pathToFileURL(abs(LIST_REL)).href + '?t=' + Date.now());
}

/* The provider ids the roster's Provider select offers. Azure is the one
 * entry named through a constant; the dropdown for it is the deployments
 * list (roster-azure.js), not this module, so it is excluded here and
 * covered by test_sf1b_roster_listing_and_azure.py. */
function offeredProviders() {
    const src = fs.readFileSync(abs(CARDS_REL), 'utf-8');
    let block = src.slice(src.indexOf('var PROVIDERS = ['));
    block = block.slice(0, block.indexOf('];'));
    const ids = [...block.matchAll(/id: '([a-z_]+)'/g)].map((m) => m[1]);
    assert.ok(ids.length >= 8, 'parsed too few providers: ' + ids.join(','));
    assert.ok(block.includes('AZURE_ID'), 'Azure left the provider select');
    return ids;
}

function jsonOk(body) {
    return { ok: true, status: 200, json: async () => body };
}

function jsonFail(status) {
    return { ok: false, status, json: async () => ({ error: 'x' }) };
}

/* fetch stub: routes known-models (GET, provider in the query) / live-models
 * (POST, provider in the JSON body -- moved off GET 2026-09-23, livemodelsget)
 * per provider. `seen` records url + method so a test can assert the verb. */
function stubFetch(handlers) {
    const seen = [];
    global.fetch = async (url, opts) => {
        const method = (opts && opts.method) || 'GET';
        seen.push(method + ' ' + String(url));
        const u = new URL(String(url), 'http://x');
        const isLive = u.pathname.endsWith('/live-models');
        const provider = isLive
            ? (opts && opts.body ? JSON.parse(opts.body).provider : null)
            : u.searchParams.get('provider');
        const kind = isLive ? 'live' : 'known';
        return handlers(kind, provider);
    };
    return seen;
}

function mountSelect() {
    const { document } = installDom();
    const parent = document.createElement('div');
    const select = document.createElement('select');
    parent.appendChild(select);
    document.body.appendChild(parent);
    return { parent, select };
}

function optionValues(select) {
    return select.querySelectorAll('option').map((o) => o.getAttribute('value'));
}

for (const provider of offeredProviders()) {
    test('roster functions: ' + provider + ' populates from the live list', async () => {
        const liveId = provider + '-released-today';
        const seen = stubFetch((kind, p) => {
            assert.equal(p, provider);
            if (kind === 'known') return jsonOk({ models: [{ model_id: provider + '-known' }] });
            return jsonOk({
                models: [{ model_id: liveId, display_name: 'Live', sources: ['from ' + p] }],
                sources: [{ label: 'from ' + p, ok: true, count: 1, error: null }]
            });
        });
        const list = await loadList();
        const { parent, select } = mountSelect();
        await list.populateModelDropdown(select, provider);
        assert.ok(seen.some((u) => u.startsWith('POST ') && u.includes('/live-models')),
            'the live list was never POSTed');
        assert.ok(!seen.some((u) => u.startsWith('GET ') && u.includes('/live-models')),
            'live-models was fetched with GET; it is POST-only now');
        const values = optionValues(select);
        assert.ok(values.includes(liveId), 'live model missing: ' + values.join(','));
        assert.ok(values.includes(provider + '-known'), 'catalog model dropped');
        const liveOpt = select.querySelectorAll('option').find((o) => o.getAttribute('value') === liveId);
        assert.match(liveOpt.textContent, /from /, 'live option carries no source tag');
        assert.equal(parent.querySelectorAll('[data-typed-not-verified]').length, 0);
        const note = parent.querySelector('[data-model-list-note]');
        assert.ok(note && note.getAttribute('data-model-list-note') === 'live');
    });
}

test('roster functions: a provider whose lists both fail shows the typed fallback', async () => {
    stubFetch(() => jsonFail(500));
    const list = await loadList();
    const { parent, select } = mountSelect();
    await list.populateModelDropdown(select, 'openai');
    const label = parent.querySelector('[data-typed-not-verified]');
    assert.ok(label, 'no typed fallback label');
    assert.equal(label.textContent, 'typed, not verified');
    assert.ok(parent.querySelector('[data-model-free-text]'), 'no free-text input');
    assert.deepEqual(optionValues(select), ['']);
});

test('roster functions: a live failure alone keeps the catalog and says so', async () => {
    stubFetch((kind) => (kind === 'known'
        ? jsonOk({ models: [{ model_id: 'gpt-known' }] })
        : jsonOk({ models: [], sources: [{ label: 'from openai', ok: false, count: 0, error: 'ConnectError' }] })));
    const list = await loadList();
    const { parent, select } = mountSelect();
    await list.populateModelDropdown(select, 'openai');
    assert.ok(optionValues(select).includes('gpt-known'));
    assert.equal(parent.querySelectorAll('[data-typed-not-verified]').length, 0);
    assert.equal(parent.querySelector('[data-model-list-note]').getAttribute('data-model-list-note'), 'catalog');
});

test('roster functions: a 405 (or other non-ok) on the live POST never silently empties it -- the catalog still fills and the note says so plainly', async () => {
    stubFetch((kind) => (kind === 'known'
        ? jsonOk({ models: [{ model_id: 'gpt-known' }] })
        : jsonFail(405)));
    const list = await loadList();
    const { parent, select } = mountSelect();
    await list.populateModelDropdown(select, 'openai');
    assert.ok(optionValues(select).includes('gpt-known'), 'catalog model dropped on a live 405');
    assert.equal(parent.querySelectorAll('[data-typed-not-verified]').length, 0);
    const note = parent.querySelector('[data-model-list-note]');
    assert.equal(note.getAttribute('data-model-list-note'), 'failed');
    assert.match(note.textContent, /[Cc]ould not reach the provider/,
        'a 405 must say "could not reach the provider", never look like an empty catalog-only list');
});

test('Gemini: an id served by AI Studio AND Vertex is ONE option naming both', async () => {
    stubFetch((kind) => (kind === 'known'
        ? jsonOk({ models: [{ model_id: 'gemini-2.5-pro' }] })
        : jsonOk({
            models: [
                { model_id: 'gemini-2.5-pro', sources: ['from AI Studio', 'from Vertex, global'] },
                { model_id: 'gemini-3-pro-preview', sources: ['from Vertex, global'] }
            ],
            sources: [{ label: 'from AI Studio', ok: true }, { label: 'from Vertex, global', ok: true }]
        })));
    const list = await loadList();
    const { select } = mountSelect();
    await list.populateModelDropdown(select, 'google');
    const values = optionValues(select).filter(Boolean);
    assert.deepEqual(values, ['gemini-2.5-pro', 'gemini-3-pro-preview']);
    const both = select.querySelectorAll('option').find((o) => o.getAttribute('value') === 'gemini-2.5-pro');
    assert.match(both.textContent, /from AI Studio \+ from Vertex, global/);
});

test('merge (negative): a duplicate id never yields a second option', async () => {
    const list = await loadList();
    const merged = list.mergeModelLists(
        [{ model_id: 'a' }, { model_id: 'a' }],
        [{ model_id: 'a', sources: ['from Vertex, global'] }, { model_id: 'a', sources: ['from AI Studio'] }]);
    assert.equal(merged.length, 1);
    assert.deepEqual(merged[0].sources, ['from Vertex, global', 'from AI Studio']);
});
