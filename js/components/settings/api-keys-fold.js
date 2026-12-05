/*
 * api-keys-fold.js -- persona-d2: Settings > Model & providers > "API keys and
 * providers" folds away, so Your models sits right at the top.
 *
 * Plan: docs/PLANS/ide-chat-experience/2026-12-02-persona-redesign-the-who-it-is-panel.md
 *       (design point 7; Part d, "persona-d2")
 * Guide: docs/Master-Project-Guide/rebuild/frontend/settings-api-keys.md
 *
 * ONE FOLD holds the key list, the key pools and "Set up a provider": the API
 * keys surface (api-keys-surface.js) paints all of them into foldBody(). It is
 * a <details> element, so a keyboard (Enter, Space) and a screen reader
 * (expanded / collapsed) work it with nothing added, and the desktop Settings
 * search opens it the way it opens the Coming-later shelf (settings-shell.js
 * revealShelf opens every <details> of a group with a hit, and closes again
 * only what it opened). The phone's search paints its hits afresh, so a fold
 * painted while a search is typed opens the same way.
 *
 * THE CLOSED LINE says what is inside without opening it: "4 keys --
 * Anthropic, Google AI Studio, OpenAI -- all working". It warns (an icon and
 * rose words) when a key's last check failed, when a turned-on model whose
 * provider takes a key has none, or when the key list could not be read. At
 * most NAMED providers are named, most keys first; the rest are counted.
 *
 * OPEN OR CLOSED. Folded by default. The person's own click is kept in this
 * browser (localStorage STORE_KEY); storage that is blocked or refuses only
 * means the choice is not kept. With no choice kept, the fold opens by itself
 * when the first answer shows no key and no pool at all (a first run). A
 * choice made in another window is read at this window's next fresh paint (a
 * reload), never pulled into a window already showing. Openings nobody asked
 * for -- a search, a first run, a failed check opening its guide (revealFold)
 * -- are never kept.
 */
'use strict';

import { KEY_PROVIDERS, labelFor, keysTiming } from './api-keys-shared.js';
import { statusOf } from './api-keys-row.js';

var STORE_KEY = 'hr-keys-fold-open';
var AGENTS_URL = '/api/agents?include_disabled=true';
var NAMED = 3;
var SEARCH_BOXES = ['settings-search', 'hr-settings-phone-search'];
var folds = [];

function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
}

function glyph(className) {
    var node = el('i', className);
    node.setAttribute('aria-hidden', 'true');
    return node;
}

function countText(n) {
    if (!n) return '0 keys';   // as the model list says "0 models"
    return n + (n === 1 ? ' key' : ' keys');
}

function poolCountText(n) {
    return n ? ', ' + n + (n === 1 ? ' key pool' : ' key pools') : '';
}

/* ---- what this browser remembers ------------------------------------- */

function readChoice() {
    try {
        var v = window.localStorage.getItem(STORE_KEY);
        return v === '1' ? true : (v === '0' ? false : null);
    } catch (err) {
        return null;   // blocked or refused: no choice kept
    }
}

function keepChoice(open) {
    try {
        window.localStorage.setItem(STORE_KEY, open ? '1' : '0');
    } catch (err) { /* refused: the fold still works, the choice is not kept */ }
}

function searchTyped() {
    return SEARCH_BOXES.some(function (id) {
        var box = typeof document !== 'undefined' ? document.getElementById(id) : null;
        return !!(box && String(box.value || '').trim());
    });
}

/* ---- the closed line ---------------------------------------------------- */

function providerWords(entries) {
    var counts = Object.create(null);
    var labels = [];
    entries.forEach(function (k) {
        var label = labelFor(k);
        if (!(label in counts)) { counts[label] = 0; labels.push(label); }
        counts[label] += 1;
    });
    labels.sort(function (a, b) {
        return (counts[b] - counts[a]) || a.toLowerCase().localeCompare(b.toLowerCase());
    });
    if (labels.length <= NAMED) return labels.join(', ');
    return labels.slice(0, NAMED).join(', ') + ' and ' + (labels.length - NAMED) + ' more';
}

/* Turned-on models whose provider takes a key here (KEY_PROVIDERS; local
 * runtimes need none) and that have neither a key nor a pool that exists. */
function modelsWithoutKey(agents, list) {
    var takesKey = Object.create(null);
    KEY_PROVIDERS.forEach(function (p) { takesKey[p.id] = true; });
    var pools = Object.create(null);
    list.pools.forEach(function (p) { if (p && p.id) pools[p.id] = true; });
    return (agents || []).filter(function (a) {
        if (!a || a.enabled === false || !takesKey[a.provider]) return false;
        if (a.api_key_pool) return list.poolsKnown && !pools[a.api_key_pool];
        return !a.api_key || a.api_key === 'Not set';
    }).map(function (a) { return a.name || a.id; });
}

function problems(list, agents) {
    var out = [];
    var bad = list.keys.filter(function (k) { return statusOf(k.last_check).state === 'bad'; }).length;
    if (bad) out.push(bad + (bad === 1 ? ' key not working' : ' keys not working'));
    var bare = modelsWithoutKey(agents, list);
    if (bare.length === 1) out.push(bare[0] + ' has no key');
    else if (bare.length) out.push(bare.length + ' models have no key');
    return out;
}

/* {text, tone}: tone 'warn' (something needs the person), 'ok' (every key
 * passed its last check) or 'plain'. */
function closedLine(list, agents) {
    if (list === undefined) return { text: 'Loading your keys...', tone: 'plain' };
    if (list === null) return { text: 'Could not read your keys -- open to try again', tone: 'warn' };
    var trouble = problems(list, agents);
    if (!list.keys.length && !list.pools.length) {
        return trouble.length ? { text: 'No keys yet -- ' + trouble.join(', '), tone: 'warn' }
            : { text: 'No keys yet -- add one to start chatting', tone: 'plain' };
    }
    var head = countText(list.keys.length) + poolCountText(list.pools.length) + ' -- '
        + providerWords(list.keys.concat(list.pools));
    if (trouble.length) return { text: head + ' -- ' + trouble.join(', '), tone: 'warn' };
    var total = list.keys.length;
    if (!total) return { text: head, tone: 'plain' };
    var ok = list.keys.filter(function (k) { return statusOf(k.last_check).state === 'ok'; }).length;
    if (ok === total) return { text: head + ' -- all working', tone: 'ok' };
    if (!ok) return { text: head + ' -- not checked yet', tone: 'plain' };
    return { text: head + ' -- ' + ok + ' working, ' + (total - ok) + ' not checked yet', tone: 'plain' };
}

function paintLine(fold) {
    var st = fold.__keysFold;
    var said = closedLine(st.list, st.agents);
    st.line.textContent = said.text;
    st.line.setAttribute('data-tone', said.tone);
    st.warn.hidden = said.tone !== 'warn';
    var ready = st.list !== undefined && st.agents !== undefined;
    if (ready) fold.setAttribute('data-keys-fold-ready', '1');
}

/* ---- the models, for "has no key" ---------------------------------------- */

function readAgents() {
    var timer = null;
    var late = new Promise(function (resolve, reject) {
        timer = setTimeout(function () { reject(new Error('timed out')); }, keysTiming.loadMs);
    });
    var load = Promise.resolve().then(function () { return fetch(AGENTS_URL); }).then(function (resp) {
        if (!resp.ok) throw new Error('http ' + resp.status);
        return resp.json();
    });
    return Promise.race([load, late]).then(function (data) {
        clearTimeout(timer);
        return data && Array.isArray(data.agents) ? data.agents : [];
    }, function () {
        clearTimeout(timer);
        return null;   // unread: the line says nothing about models, never a guess
    });
}

function rereadModels(fold) {
    var st = fold.__keysFold;
    var seq = st.agentsSeq = (st.agentsSeq || 0) + 1;
    readAgents().then(function (agents) {
        if (st.agentsSeq !== seq) return;   // a newer read is on its way
        st.agents = agents;
        paintLine(fold);
    });
}

/* ---- the fold ------------------------------------------------------------ */

function makeFold() {
    var fold = el('details', 'hr-keys-fold');
    fold.setAttribute('data-keys-fold', '1');
    var summary = el('summary', 'hr-keys-fold-toggle');
    summary.setAttribute('data-keys-fold-toggle', '1');
    summary.appendChild(glyph('ri-arrow-right-s-line hr-keys-fold-chev'));
    var warn = glyph('ri-error-warning-line hr-keys-fold-warn');
    warn.hidden = true;
    summary.appendChild(warn);
    var line = el('span', 'hr-keys-fold-line');
    line.setAttribute('data-keys-fold-line', '1');
    summary.appendChild(line);
    var verb = el('span', 'hr-keys-fold-verb');
    verb.setAttribute('aria-hidden', 'true');
    verb.appendChild(el('span', 'hr-keys-fold-show', 'Show'));
    verb.appendChild(el('span', 'hr-keys-fold-hide', 'Hide'));
    summary.appendChild(verb);
    var body = el('div', 'hr-keys-fold-body');
    body.setAttribute('data-keys-fold-body', '1');
    fold.appendChild(summary);
    fold.appendChild(body);
    var choice = readChoice();
    fold.__keysFold = { body: body, line: line, warn: warn, choice: choice, list: undefined,
        agents: undefined, decided: false };
    // the person's click -- mouse, Enter or Space -- toggles after this runs
    summary.addEventListener('click', function () {
        fold.removeAttribute('data-search-opened');
        fold.__keysFold.choice = !fold.open;
        keepChoice(!fold.open);
    });
    if (searchTyped()) {
        fold.setAttribute('data-search-opened', '1');   // the shell's own mark: clearing the search closes it
        fold.open = true;
    } else if (choice === true) {
        fold.open = true;
    }
    paintLine(fold);
    return fold;
}

/* The body the keys surface paints into, the fold made once per container. */
function foldBody(container) {
    var fold = container.__keysFoldNode;
    if (!fold || fold.parentNode !== container) {
        while (container.firstChild) container.removeChild(container.firstChild);
        fold = makeFold();
        container.appendChild(fold);
        container.__keysFoldNode = fold;
        folds = folds.filter(function (f) { return f.isConnected !== false && f !== fold; });
        folds.push(fold);
    }
    return fold.__keysFold.body;
}

/* What the paint on screen shows: `list` {keys, pools, poolsKnown}, or null
 * when the key list could not be read. The first answer that reads decides a
 * first run. */
function showList(container, list) {
    var fold = container.__keysFoldNode;
    if (!fold) return;
    var st = fold.__keysFold;
    st.list = list;
    if (list && !st.decided) {
        st.decided = true;
        if (st.choice === null && !fold.open && !list.keys.length && !list.pools.length) fold.open = true;
    }
    paintLine(fold);
    rereadModels(fold);
}

/* A step that failed opens its guide; a fold the guide sits in opens too
 * (not kept: the person did not ask). */
function revealFold(node) {
    var fold = node && typeof node.closest === 'function' ? node.closest('[data-keys-fold]') : null;
    if (fold && !fold.open) fold.open = true;
}

if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
    // a model added, removed or given a key: the "has no key" words follow
    window.addEventListener('hr:models-changed', function () {
        folds.forEach(function (f) { if (f.isConnected !== false && f.__keysFold.list) rereadModels(f); });
    });
}

export { STORE_KEY, foldBody, showList, revealFold, closedLine, countText, poolCountText };
