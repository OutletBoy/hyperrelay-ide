/*
 * dropoverlay: the model list honours the order a drag saves.
 * Plan: docs/PLANS/done/ide-phone/2026-09-22-dropoverlay-dragging-a-model-opens-the-image-drop-screen.md
 * (D3: "the new order holds after the drop").
 *
 * The drag-to-reorder in roster-cards.js saves parameters.roster_order on
 * every model; before this slice nothing read it, so the list repainted in
 * file order and a drop looked like it did nothing. Both polarities: saved
 * orders sort the list; models with no saved order keep their file order.
 *
 * Run: node --test tests/settings_redesign/test_roster_order.js
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('path');
const { pathToFileURL } = require('url');
const { installDom } = require('./dom-shim');

const CARDS = path.join(__dirname, '..', '..', 'js', 'components', 'settings', 'roster-cards.js');

async function load() {
    return import(pathToFileURL(CARDS).href + '?t=' + Date.now());
}

function agent(id, order) {
    const a = { id: id, name: id, provider: 'anthropic', model: 'm', api_key: '', enabled: true, parameters: {} };
    if (order !== undefined) a.parameters.roster_order = order;
    return a;
}

function ids(list) {
    return list.map(function (a) { return a.id; });
}

function jsonOk(body) {
    return { ok: true, status: 200, json: async () => body };
}

test('saved roster_order sorts the list', async () => {
    installDom();
    const cards = await load();
    assert.equal(typeof cards.orderAgents, 'function', 'orderAgents is not exported');
    const out = cards.orderAgents([agent('a', 2), agent('b', 0), agent('c', 1)]);
    assert.deepEqual(ids(out), ['b', 'c', 'a']);
});

test('models with no saved order keep file order, after the ordered ones', async () => {
    installDom();
    const cards = await load();
    const out = cards.orderAgents([agent('x'), agent('a', 1), agent('y'), agent('b', 0), agent('z')]);
    assert.deepEqual(ids(out), ['b', 'a', 'x', 'y', 'z']);
    // Negative polarity: nothing saved means nothing moves.
    const plain = cards.orderAgents([agent('p'), agent('q'), agent('r')]);
    assert.deepEqual(ids(plain), ['p', 'q', 'r']);
});

test('a bad saved order is treated as no order, never NaN-sorted', async () => {
    installDom();
    const cards = await load();
    const out = cards.orderAgents([agent('x', 'soon'), agent('a', 0), agent('y', null)]);
    assert.deepEqual(ids(out), ['a', 'x', 'y']);
});

test('the painted list follows the saved order', async () => {
    const { document } = installDom();
    const cards = await load();
    const roster = [agent('first', 2), agent('second', 0), agent('third', 1)];
    const prev = global.fetch;
    const handler = async (url) => {
        const u = String(url);
        if (u.indexOf('/api/agents/keys') !== -1) return jsonOk({ keys: [] });
        if (u.indexOf('/api/agents') !== -1) return jsonOk({ agents: roster });
        return jsonOk({});
    };
    global.fetch = handler;
    if (global.window) global.window.fetch = handler;
    try {
        const root = document.createElement('div');
        document.body.appendChild(root);
        await cards.renderRoster(root, {});
        const painted = root.querySelectorAll('[data-roster-card]').map
            ? root.querySelectorAll('[data-roster-card]').map(function (n) { return n.getAttribute('data-roster-card'); })
            : Array.prototype.map.call(root.querySelectorAll('[data-roster-card]'),
                function (n) { return n.getAttribute('data-roster-card'); });
        assert.deepEqual(painted, ['second', 'third', 'first']);
    } finally {
        global.fetch = prev;
        if (global.window) global.window.fetch = prev;
    }
});
