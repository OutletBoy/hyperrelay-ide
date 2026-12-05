/*
 * Model roster for Settings > Model & providers (sf-1c redesign).
 *
 * One compact row per model: a neutral provider tile, name, provider + model
 * id (mono, full id on hover), one status pill (Ready / Needs a key / Not
 * working), an on/off switch and a "..." menu (edit, duplicate, remove).
 * Everything else lives in the row's edit view (roster-edit.js), titled
 * "Defaults for <model>". "Add a model" at the top opens a focused dialog
 * (roster-add-dialog.js). settingslift S5 (spec C7).
 *
 * Presentation only over sf-1b: same agent ids, same routes
 * (/api/agents, /api/agents/keys, /api/agents/manage), same fields.
 */
'use strict';

import { populateModelDropdown } from './roster-model-list.js';
import { AZURE_ID, isAzureAgent } from './roster-azure.js';
import { openAddDialog, paintKeySelect } from './roster-add-dialog.js';
import { paintEditView, openEdit } from './roster-edit.js';
import { bindRosterOrder } from './roster-order-sync.js';
import { pill } from './settings-status.js';
import { NAME_CAP } from './settings-dialog-fields.js';
import { onKeysChangedElsewhere } from './api-keys-shared.js';

var AGENTS_URL = '/api/agents?include_disabled=true';
var KEYS_URL = '/api/agents/keys';
var MANAGE_URL = '/api/agents/manage';
var KEYLESS = {
    claude_code: true,
    ollama: true,
    lmstudio: true,
    openai_compat: true
};

var PROVIDERS = [
    { id: 'anthropic', label: 'Anthropic Claude' },
    { id: 'openai', label: 'OpenAI' },
    { id: 'google', label: 'Google AI Studio' },
    { id: 'vertex', label: 'Google Vertex AI' },
    { id: 'xai', label: 'xAI Grok' },
    { id: 'deepseek', label: 'DeepSeek' },
    { id: 'claude_code', label: 'Claude Code' },
    { id: 'ollama', label: 'Ollama' },
    { id: 'lmstudio', label: 'LM Studio' },
    { id: 'openai_compat', label: 'OpenAI-compatible' },
    { id: AZURE_ID, label: 'Azure OpenAI' }
];

/* The letters in each provider's tile. One neutral tile for every provider
 * (settingslift S5, spec C7: no per-provider colour). */
var MARKS = {
    anthropic: 'A', openai: 'O', google: 'G', vertex: 'V', xai: 'X', deepseek: 'D',
    claude_code: 'CC', ollama: 'OL', lmstudio: 'LM', openai_compat: 'OC'
};
MARKS[AZURE_ID] = 'AZ';

/* The status in plain words, as a C5 pill; data-state keeps the machine value. */
var CHIP = {
    ready: { text: 'Ready', tone: 'ok' },
    'key-missing': { text: 'Needs a key', tone: 'off' },
    // keypool-b2a: the model's key pool was deleted (on another device, say)
    'pool-gone': { text: 'Key pool gone', tone: 'off' },
    error: { text: 'Not working', tone: 'err' }
};
/* Longer lists show this many rows, then "Show all N models" (mockup-v2). */
var SHOW_FIRST = 8;

function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
}

function empty(node) {
    if (!node) return;
    while (node.children && node.children.length) node.removeChild(node.children[0]);
}

function show(node, on) {
    node.hidden = !on;
    if (on) node.removeAttribute('hidden');
    else node.setAttribute('hidden', 'true');
}

async function readJson(url, opts) {
    var resp = await fetch(url, opts);
    if (!resp.ok) {
        var err = new Error('http ' + resp.status);
        err.status = resp.status;
        throw err;
    }
    return resp.json();
}

function postManage(body) {
    return fetch(MANAGE_URL, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body)
    });
}

/* opts.onUndo: this message's own Undo (the reorder's); without it there is
 * no Undo, as nothing here pushes an entry on the settings undo stack.
 * opts.tone 'warn': something did not happen. */
function toast(text, opts) {
    opts = opts || {};
    if (window.SettingsUndo && typeof window.SettingsUndo.showToast === 'function') {
        window.SettingsUndo.showToast(text, typeof opts.onUndo === 'function'
            ? { onUndo: opts.onUndo, tone: opts.tone }
            : { noUndo: true, tone: opts.tone });
        return;
    }
    if (typeof window.showToast === 'function') {
        window.showToast(text, opts.tone === 'warn' ? 'error' : 'success');
    }
}

function providerId(agent) {
    return isAzureAgent(agent) ? AZURE_ID : (agent.provider || '');
}

function providerLabel(id) {
    var i;
    for (i = 0; i < PROVIDERS.length; i++) {
        if (PROVIDERS[i].id === id) return PROVIDERS[i].label;
    }
    return id || 'Unknown provider';
}

function keyPresent(agent) {
    var k = agent && agent.api_key;
    return !!(k && k !== 'Not set');
}

/* keypool-b2a: a model on a key pool HAS a key -- the pool's -- and names the
 * pool, never a key. Its pool missing from a key list that answered
 * (keys.loaded) is a pool deleted elsewhere: "Key pool gone". */
function poolOf(agent, keys) {
    var id = agent && agent.api_key_pool;
    if (!id) return null;
    var hit = (keys || []).filter(function (k) { return k.kind === 'pool' && k.id === id; })[0];
    return { id: id, name: hit ? hit.name : '', gone: !hit && !!(keys && keys.loaded) };
}

function rowInfo(agent, keys) {
    var pid = providerId(agent);
    var keyless = !!KEYLESS[pid];
    var pool = poolOf(agent, keys);
    var hasKey = pool ? !pool.gone : keyPresent(agent);
    var state = 'ready';
    if (pool && pool.gone) state = 'pool-gone';
    else if (agent.last_error) state = 'error';
    else if (!keyless && !hasKey) state = 'key-missing';
    return { providerId: pid, providerLabel: providerLabel(pid), keyless: keyless,
        hasKey: hasKey, state: state, poolName: pool && !pool.gone ? pool.name : '',
        poolGone: !!(pool && pool.gone) };
}

function isOn(agent) {
    return agent.enabled !== false;
}

/* ---- the "..." menu --------------------------------------------------- */

var openMenus = [];

function closeMenus(except) {
    openMenus.slice().forEach(function (m) {
        if (m === except) return;
        show(m.list, false);
        show(m.confirm, false);
        show(m.items, true);
        m.button.setAttribute('aria-expanded', 'false');
        openMenus.splice(openMenus.indexOf(m), 1);
    });
}

/* settingslift S4: the key list shows who uses each key, and this list shows
 * "Needs a key": each tells the other when it changes (window events). */
function modelsChanged() {
    if (typeof window.dispatchEvent === 'function' && typeof CustomEvent === 'function') {
        window.dispatchEvent(new CustomEvent('hr:models-changed'));
    }
}

var liveRoster = null;
function onKeysChanged() {
    var live = liveRoster;
    if (!live || !live.container.isConnected) return;
    // never repaint under an open dialog (Add a model saves keys too); repaint when it closes
    if (live.container.querySelector('dialog[open]')) {
        live.stale = true;
        return;
    }
    renderRoster(live.container, live.opts);
}

var docBound = false;
function bindDocumentOnce() {
    if (docBound || typeof document === 'undefined' || !document.addEventListener) return;
    docBound = true;
    if (typeof window.addEventListener === 'function') window.addEventListener('hr:keys-changed', onKeysChanged);
    // another tab (or window of this browser) changed a key: "Needs a key" is re-read here too
    onKeysChangedElsewhere(onKeysChanged);
    document.addEventListener('click', function (ev) {
        var t = ev && ev.target;
        closeMenus(openMenus.filter(function (m) {
            return t && m.wrap.contains && m.wrap.contains(t);
        })[0]);
    });
    document.addEventListener('keydown', function (ev) {
        if (ev && ev.key === 'Escape' && openMenus.length) {
            var last = openMenus[openMenus.length - 1];
            closeMenus();
            if (last.button.focus) last.button.focus();
        }
    });
}

function menuItem(label, attr) {
    var b = el('button', 'hr-roster-menu-item', label);
    b.setAttribute('type', 'button');
    b.setAttribute('role', 'menuitem');
    b.setAttribute(attr, '1');
    return b;
}

function paintMenu(agent, actions) {
    var wrap = el('div', 'hr-roster-menu-wrap');
    var button = el('button', 'hr-roster-menu-btn', '⋯');
    button.setAttribute('type', 'button');
    button.setAttribute('data-card-menu', '1');
    button.setAttribute('aria-haspopup', 'menu');
    button.setAttribute('aria-expanded', 'false');
    button.setAttribute('aria-label', 'More actions for ' + (agent.name || 'this model'));
    var list = el('div', 'hr-roster-menu');
    list.setAttribute('role', 'menu');
    list.setAttribute('data-card-menu-list', '1');
    show(list, false);
    var items = el('div', 'hr-roster-menu-items');
    var edit = menuItem('Edit', 'data-card-edit');
    var dup = menuItem('Duplicate', 'data-card-duplicate');
    var remove = menuItem('Remove', 'data-card-remove');
    remove.className += ' is-danger';
    items.appendChild(edit);
    items.appendChild(dup);
    items.appendChild(remove);
    list.appendChild(items);

    var confirm = el('div', 'hr-roster-menu-confirm');
    confirm.setAttribute('data-card-remove-confirm', '1');
    show(confirm, false);
    confirm.appendChild(el('p', 'hr-roster-menu-confirm-text',
        'Remove ' + (agent.name || 'this model') + '? Its settings go with it.'));
    var yes = el('button', 'hr-roster-btn hr-roster-btn-danger', 'Remove');
    yes.setAttribute('type', 'button');
    yes.setAttribute('data-card-remove-yes', '1');
    var no = el('button', 'hr-roster-btn', 'Keep');
    no.setAttribute('type', 'button');
    confirm.appendChild(yes);
    confirm.appendChild(no);
    list.appendChild(confirm);
    wrap.appendChild(button);
    wrap.appendChild(list);

    var menu = { wrap: wrap, button: button, list: list, items: items, confirm: confirm };
    button.addEventListener('click', function () {
        var opening = list.hidden;
        closeMenus();
        if (!opening) return;
        show(list, true);
        button.setAttribute('aria-expanded', 'true');
        openMenus.push(menu);
        if (list.scrollIntoView) list.scrollIntoView({ block: 'nearest' });
        if (edit.focus) edit.focus();
    });
    edit.addEventListener('click', function () { closeMenus(); actions.edit(); });
    dup.addEventListener('click', function () { closeMenus(); actions.duplicate(); });
    remove.addEventListener('click', function () {
        show(items, false);
        show(confirm, true);
        if (no.focus) no.focus();
    });
    no.addEventListener('click', function () { closeMenus(); });
    yes.addEventListener('click', function () { closeMenus(); actions.remove(); });
    return wrap;
}

/* ---- one row ---------------------------------------------------------- */

function paintSwitch(agent, onRefresh) {
    var on = isOn(agent);
    var sw = el('button', 'hr-roster-switch');
    sw.setAttribute('type', 'button');
    sw.setAttribute('role', 'switch');
    sw.setAttribute('data-card-disable', '1');
    sw.setAttribute('aria-checked', on ? 'true' : 'false');
    sw.setAttribute('aria-label', (agent.name || 'Model') + (on ? ' is on' : ' is off'));
    sw.appendChild(el('span', 'hr-roster-switch-knob'));
    sw.addEventListener('click', function () {
        var next = !isOn(agent);
        sw.setAttribute('aria-checked', next ? 'true' : 'false');
        postManage({ action: 'update', agent_id: agent.id, agent: { enabled: next } })
            .then(function (res) {
                toast(res && res.ok ? (next ? 'Turned on.' : 'Turned off.') : 'Could not change it.');
                return onRefresh();
            });
    });
    return sw;
}

/* persona-b2s: Move up / Move down, seen on every card, beside the grip's drag
 * and Alt+arrows. roster-sortable.js moves the card and keeps each button's
 * "already at the top / bottom" state as the order changes. */
function paintMoves(agent) {
    var name = agent.name || agent.id;
    var box = el('span', 'hr-roster-moves');
    [['up', 'ri-arrow-up-s-line'], ['down', 'ri-arrow-down-s-line']].forEach(function (w) {
        var b = el('button', 'hr-roster-move');
        b.setAttribute('type', 'button');
        b.setAttribute('data-card-move', w[0]);
        b.setAttribute('aria-label', 'Move ' + name + ' ' + w[0]);
        var glyph = el('i', w[1]);
        glyph.setAttribute('aria-hidden', 'true');
        b.appendChild(glyph);
        box.appendChild(b);
    });
    return box;
}

function paintCard(agent, keys, onRefresh) {
    var info = rowInfo(agent, keys);
    var card = el('article', 'hr-roster-row');
    card.setAttribute('data-roster-card', agent.id);
    card.setAttribute('data-provider', info.providerId);
    if (!isOn(agent)) card.className += ' is-disabled';

    var grip = el('button', 'hr-roster-grip');
    grip.setAttribute('type', 'button');
    grip.setAttribute('data-card-drag', '1');
    grip.setAttribute('aria-label', 'Reorder ' + (agent.name || 'model'));
    grip.setAttribute('aria-keyshortcuts', 'Alt+ArrowUp Alt+ArrowDown');
    grip.setAttribute('title', 'Drag to reorder, or press Alt+Up / Alt+Down');
    card.appendChild(grip);

    var mark = el('span', 'hr-roster-mark', MARKS[info.providerId] || '?');
    mark.setAttribute('aria-hidden', 'true');
    card.appendChild(mark);

    var main = el('button', 'hr-roster-row-main');
    main.setAttribute('type', 'button');
    main.setAttribute('data-card-open', '1');
    main.setAttribute('aria-label', 'Edit ' + (agent.name || agent.id));
    main.appendChild(el('span', 'hr-roster-row-name', agent.name || agent.id));
    var sub = el('span', 'hr-roster-row-sub');
    sub.appendChild(el('span', 'hr-roster-row-provider', info.providerLabel));
    var modelId = el('span', 'hr-roster-row-model', agent.model || '');
    modelId.setAttribute('data-card-model-id', '1');
    modelId.setAttribute('title', agent.model || '');
    sub.appendChild(modelId);
    if (info.poolName) {
        var poolLine = el('span', 'hr-roster-row-pool', 'Key pool: ' + info.poolName);
        poolLine.setAttribute('data-card-pool', '1');
        sub.appendChild(poolLine);
    }
    main.appendChild(sub);
    card.appendChild(main);

    var chip = el('span', 'hr-roster-chip');
    chip.appendChild(pill(CHIP[info.state].tone, CHIP[info.state].text));
    chip.setAttribute('data-card-chip', '1');
    chip.setAttribute('data-state', info.state);
    if (info.state === 'error') chip.setAttribute('title', String(agent.last_error));
    card.appendChild(chip);

    card.appendChild(paintMoves(agent));
    card.appendChild(paintSwitch(agent, onRefresh));
    var view = paintEditView(card, agent, info, onRefresh);
    function edit() { openEdit(view, agent); }
    main.addEventListener('click', edit);
    if (info.poolGone) {
        // the pool went: one press to the edit view, which says so and offers the keys
        var choose = el('button', 'hr-roster-btn hr-roster-choose-key', 'Choose a key');
        choose.setAttribute('type', 'button');
        choose.setAttribute('data-card-choose-key', '1');
        choose.setAttribute('aria-label', 'Choose a key for ' + (agent.name || agent.id));
        choose.addEventListener('click', edit);
        chip.appendChild(choose);
    }
    card.appendChild(paintMenu(agent, {
        edit: edit,
        duplicate: function () { duplicateAgent(agent).then(modelsChanged).then(onRefresh); },
        remove: function () { removeAgent(agent).then(modelsChanged).then(onRefresh); }
    }));
    // The edit view is a top-layer dialog; keep it last so the row reads cleanly.
    card.removeChild(view.dialog);
    card.appendChild(view.dialog);
    // Reordering (mouse, finger, pen, keys) is bound once on the list:
    // roster-sortable.js, wired in renderRoster.
    return card;
}

// The server keeps the order (server/agent_roster_order.py) and /api/agents
// answers in it; the page sorts too, so a list read from an older server, or
// a stub, still paints in the saved order. No saved order: file order.
function savedOrder(agent) {
    var o = agent && agent.parameters ? agent.parameters.roster_order : null;
    return typeof o === 'number' && isFinite(o) ? o : Infinity;
}

function orderAgents(agents) {
    return agents.map(function (a, i) { return { a: a, i: i }; })
        .sort(function (x, y) {
            var ox = savedOrder(x.a);
            var oy = savedOrder(y.a);
            if (ox !== oy) return ox < oy ? -1 : 1;
            return x.i - y.i;
        })
        .map(function (e) { return e.a; });
}

/* A copy's name inside the 60-character cap (modelname-b): a long name is
 * shortened before ' copy', so a duplicate is never refused for its name. */
function copyName(base) {
    var b = String(base || '').replace(/\s+/g, ' ').trim();
    return (b.length > NAME_CAP - 5 ? b.slice(0, NAME_CAP - 5).trim() : b) + ' copy';
}

async function duplicateAgent(agent) {
    var copy = {
        id: (agent.id || 'agent') + '-copy-' + Date.now().toString(36),
        name: copyName(agent.name || agent.id),
        provider: agent.provider,
        model: agent.model,
        api_key: '',
        enabled: agent.enabled !== false,
        parameters: Object.assign({}, agent.parameters || {})
    };
    // The copy keeps the original's key: the server copies it, the page never
    // sees it. keypool-b2a: a model on a key pool -- the copy gets the POOL.
    if (keyPresent(agent) || agent.api_key_pool) copy.api_key_from_agent = agent.id;
    var res = await postManage({ action: 'add', agent: copy });
    toast(res && res.ok ? 'Duplicated ' + (agent.name || 'model') + '.' : 'Could not duplicate it.');
}

async function removeAgent(agent) {
    var res = await postManage({ action: 'delete', agent_id: agent.id });
    toast(res && res.ok ? 'Removed ' + (agent.name || 'model') + '.' : 'Could not remove it.');
}

async function loadKeys() {
    try {
        var data = await readJson(KEYS_URL);
        var list = (data && data.keys) || [];
        var keys = list.map(function (k, i) {
            return {
                id: k.id || ('k-' + i + '-' + (k.preview || '')),
                kind: k.kind || 'key',   // keypool-b2a: 'pool' for a key pool
                count: k.count,
                provider: k.provider,
                name: k.name || k.agent_names && k.agent_names[0] || 'Saved key',
                preview: k.preview,
                agent_ids: k.agent_ids || []
            };
        });
        keys.loaded = true;   // an answer: a pool missing from it is gone
        return keys;
    } catch (err) {
        return [];
    }
}

/* ---- the list --------------------------------------------------------- */

function paintState(wrap, reason, next, attr) {
    var box = el('div', 'hr-settings-empty-state hr-roster-state');
    box.setAttribute(attr, '1');
    box.appendChild(el('p', 'hr-settings-empty-reason', reason));
    var n = el('p', 'hr-settings-empty-next', next);
    n.setAttribute('data-empty-next', '1');
    box.appendChild(n);
    wrap.appendChild(box);
    return box;
}

function countText(agents) {
    var on = agents.filter(isOn).length;
    var word = agents.length === 1 ? ' model' : ' models';
    return agents.length + word + (agents.length ? ', ' + on + ' on' : '');
}

async function renderRoster(container, opts) {
    opts = opts || {};
    bindDocumentOnce();
    closeMenus();
    empty(container);
    var wrap = el('div', 'hr-roster');
    wrap.setAttribute('data-roster', '1');
    container.appendChild(wrap);
    function refresh() { return renderRoster(container, opts); }
    if (!liveRoster || liveRoster.container !== container) {
        container.addEventListener('close', function () {
            if (liveRoster && liveRoster.container === container && liveRoster.stale) {
                liveRoster.stale = false;
                setTimeout(onKeysChanged, 0);
            }
        }, true);   // a dialog's close does not bubble; the capture sees it
    }
    liveRoster = { container: container, opts: opts, stale: false };

    var bar = el('div', 'hr-roster-toolbar');
    var count = el('p', 'hr-roster-count', 'Loading your models...');
    count.setAttribute('data-roster-count', '1');
    bar.appendChild(count);
    var addBtn = el('button', 'hr-roster-btn hr-roster-add');
    var plus = el('i', 'ri-add-line');
    plus.setAttribute('aria-hidden', 'true');
    addBtn.appendChild(plus);
    addBtn.appendChild(el('span', null, 'Add a model'));
    addBtn.setAttribute('type', 'button');
    addBtn.setAttribute('data-add-model', '1');
    bar.appendChild(addBtn);
    wrap.appendChild(bar);
    // Live from the first paint: the dialog reads the saved keys itself, so a
    // click while the list is still loading is not lost (settingslift S4).
    var keys = [];
    addBtn.addEventListener('click', function () {
        openAddDialog(wrap, { providers: PROVIDERS, keys: keys, returnFocus: addBtn,
            // a new model lands at the end: show the whole list so it is seen
            onSaved: function () { opts.showAll = true; return refresh(); } });
    });

    var data;
    try {
        data = await readJson(AGENTS_URL);
    } catch (err) {
        count.textContent = '';
        var box = paintState(wrap, 'Could not load your models.',
            'Check that HyperRelay is still running, then try again.', 'data-roster-error');
        var retry = el('button', 'hr-roster-btn', 'Try again');
        retry.setAttribute('type', 'button');
        retry.setAttribute('data-roster-retry', '1');
        retry.addEventListener('click', refresh);
        box.appendChild(retry);
        return wrap;
    }
    var agents = orderAgents((data && data.agents) || []);
    keys = await loadKeys();
    count.textContent = countText(agents);
    if (!agents.length) {
        paintState(wrap, 'No models yet.',
            'Add a model to start chatting. You need the provider\'s API key, '
            + 'unless it runs on this PC.', 'data-empty-state');
    }
    var list = el('div', 'hr-roster-list');
    list.setAttribute('role', 'list');
    agents.forEach(function (agent, i) {
        var row = paintCard(agent, keys, refresh);
        row.setAttribute('role', 'listitem');
        if (!opts.showAll && i >= SHOW_FIRST) show(row, false);
        list.appendChild(row);
    });
    wrap.appendChild(list);
    if (!opts.showAll && agents.length > SHOW_FIRST) {
        var all = el('button', 'hr-roster-showall', 'Show all ' + agents.length + ' models');
        all.setAttribute('type', 'button');
        all.setAttribute('data-roster-show-all', '1');
        all.addEventListener('click', function () {
            opts.showAll = true;
            Array.prototype.forEach.call(list.children, function (r) { show(r, true); });
            if (all.parentNode) all.parentNode.removeChild(all);
        });
        wrap.appendChild(all);
    }
    // Drag, long-press, Alt+Up/Down, Move up / Move down; one save; Undo; live
    // from other windows.
    bindRosterOrder(wrap, list, {
        refresh: refresh,
        closeMenus: closeMenus,
        showFirst: function () { return opts.showAll ? 0 : SHOW_FIRST; },
        toast: toast
    });
    return wrap;
}

const api = {
    populateModelDropdown: populateModelDropdown,
    paintKeySelect: paintKeySelect,
    renderRoster: renderRoster,
    orderAgents: orderAgents,
    PROVIDERS: PROVIDERS
};

if (typeof window !== 'undefined') {
    window.RosterCards = api;
    window.renderRosterCards = renderRoster;
}

export {
    populateModelDropdown,
    paintKeySelect,
    renderRoster,
    orderAgents,
    PROVIDERS
};
