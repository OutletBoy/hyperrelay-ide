/*
 * Production writers and live readers for every Settings store that lives on
 * the server. settingssave D2/D3: one key per write through the route that
 * already owns the data; a failed write REJECTS so the row never says Saved;
 * rows paint the stored value, read from the same place the writer writes.
 *
 * `local` and `readaloud` are written by settings-save.js itself. `agents`
 * and `none` hold only panels that save through their own code, so a scalar
 * write into them is refused rather than dropped.
 */
'use strict';

import { A3_DISABLE_CONFIRM_WORD } from '../a3-disable-copy.js';

var CONFIG_KEY_URL = '/api/config/key';
var CONFIG_URL = '/api/config';
var DELEGATE_URL = '/api/engine-rebuild/web-search-delegate';
var CUSTOMIZATIONS_URL = '/api/customizations';
var A3_URL = '/api/engine-rebuild/a3-config';
var A3_PRESENCE_URL = '/api/engine-rebuild/security-interaction';
var RAG_URL = '/api/rag/config';
var TIMEOUTS_URL = '/api/engine-rebuild/tool-timeouts';
var DELEGATES_URL = '/api/engine-rebuild/web-search-delegates';
var SCAN_URL = '/api/skills/scan-settings';
var DELEGATE_PATH = 'web_search.delegate_agent_id';
var SCAN_PROVIDER_PATH = 'security.skill_scanning.scan_provider_id';
/* A timeout row's value when it runs with no limit (settingslift S6). The
 * server takes "no limit" as its own field, never as a number. */
var NO_LIMIT = 'unlimited';
var REDACTED = '__REDACTED__';

/* Registry path -> the field the overseer route takes. Anything else in the
 * a3 store is a review-class id, written through disabled_classes. */
var A3_FIELDS = Object.freeze({
    enabled: 'enabled',
    reviewer: 'reviewer_agent_id',
    fallback: 'fallback_reviewer_id',
    sensitivity: 'sensitivity'
});

var SURFACE_ONLY = Object.freeze({
    agents: 'Models and keys are saved from their own panel.',
    none: 'This guide has nothing to save.'
});

var cache = { a3: null, timeouts: null, delegates: null, scan: null };

function win() {
    return typeof window !== 'undefined' ? window : {};
}

function getByPath(blob, dotted) {
    if (!dotted) return blob;
    var parts = String(dotted).split('.');
    var cur = blob;
    for (var i = 0; i < parts.length; i++) {
        if (cur == null || typeof cur !== 'object') return undefined;
        cur = cur[parts[i]];
    }
    return cur;
}

function setByPath(blob, dotted, value) {
    var parts = String(dotted).split('.');
    var cur = blob;
    for (var i = 0; i < parts.length - 1; i++) {
        if (cur[parts[i]] == null || typeof cur[parts[i]] !== 'object') cur[parts[i]] = {};
        cur = cur[parts[i]];
    }
    cur[parts[parts.length - 1]] = value;
}

/* settingslift S2 B1: a row may send a second save before the first answers.
 * The caller passes opts.isLatest; an older request's answer still counts on
 * the server, but it never overwrites the page's copy of the value. */
function stale(opts) {
    return !!(opts && typeof opts.isLatest === 'function' && !opts.isLatest());
}

function fetchFn() {
    var w = win();
    if (typeof w.fetch !== 'function') throw new Error('Cannot reach HyperRelay to save this.');
    return w.fetch.bind(w);
}

async function readJson(resp) {
    try { return await resp.json(); } catch (_err) { return {}; }
}

/* A plain sentence for a failed save. A refusal (4xx) carries the server's
 * named reason; a server fault (5xx) carries raw exception text -- file paths
 * and the like -- so the person gets a sentence instead. */
function reason(status, body) {
    // permsafe-B R2: a refused save (409) carries the sentence to show, as is.
    if (status && status < 500 && body && typeof body.message === 'string' && body.message) {
        return body.message;
    }
    if (status >= 500 || !status) {
        return 'HyperRelay could not write this setting to disk. Try again; '
            + 'if it keeps failing, restart HyperRelay.';
    }
    var said = body && (body.message || body.error);
    if (said && typeof said === 'string') return said.replace(/_/g, ' ');
    return 'HyperRelay refused this change (error ' + status + ').';
}

async function post(url, body) {
    var resp = await fetchFn()(url, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body)
    });
    var data = await readJson(resp);
    return { status: resp.status, ok: !!resp.ok && data.ok !== false, body: data };
}

async function getJson(url) {
    var resp = await fetchFn()(url);
    if (!resp.ok) throw new Error('HTTP ' + resp.status);
    return readJson(resp);
}

// ---------------------------------------------------------------- config

async function writeConfig(desc, value, opts) {
    var path = desc.save.path;
    var res = path === DELEGATE_PATH
        ? await post(DELEGATE_URL, { agent_id: value == null ? '' : String(value) })
        : await post(CONFIG_KEY_URL, { path: path, value: value });
    if (!res.ok) throw new Error(reason(res.status, res.body));
    var cfg = win().aiConfig;
    if (cfg && typeof cfg === 'object' && !stale(opts)) setByPath(cfg, path, value);
}

function readConfig(desc) {
    var cfg = win().aiConfig;
    if (!cfg || typeof cfg !== 'object') return { known: false };
    var v = getByPath(cfg, desc.save.path);
    return v === undefined ? { known: false } : { known: true, value: v };
}

// -------------------------------------------------------- customizations

/* settingslift S2 N1: every customizations write carries the one version
 * number the server checks, and the page learns the next number only from
 * the answer. So the writes go ONE AT A TIME: each waits for the answer
 * before it and sends the version that answer returned. A write whose row
 * has already started a newer save (opts.isLatest says false) when its turn
 * comes is not sent at all -- the row's newest value follows it in the queue. */
var customizationsQueue = Promise.resolve();

function superseded() {
    var err = new Error('A newer change to this setting replaced this one.');
    err.superseded = true;
    return err;
}

function customizationsBody(w, path, value) {
    var dot = path.indexOf('.');
    var section = dot === -1 ? path : path.slice(0, dot);
    var rest = dot === -1 ? '' : path.slice(dot + 1);
    var current = w.customizations && w.customizations[section];
    var next = value;
    if (rest) {
        next = JSON.parse(JSON.stringify(current && typeof current === 'object' ? current : {}));
        setByPath(next, rest, value);
    }
    return { section: section, value: next, expected_version: w.customizationsVersion };
}

/* One write. A 409 is another writer's change. When another panel on THIS
 * page moved the version while the write was on its way, the section is
 * rebuilt from the page copy (which holds that panel's change) and sent once
 * more; only a conflict from outside the page is reported as one. */
async function sendCustomizations(desc, value) {
    var w = win();
    var path = String(desc.save.path || '');
    var body = customizationsBody(w, path, value);
    var res = await post(CUSTOMIZATIONS_URL, body);
    if (res.status === 409 && w.customizationsVersion !== body.expected_version) {
        body = customizationsBody(w, path, value);
        res = await post(CUSTOMIZATIONS_URL, body);
    }
    if (res.status === 409) {
        throw new Error('Changed in another window. Close Settings, open it again, and retry.');
    }
    if (!res.ok) throw new Error(reason(res.status, res.body));
    // The server now holds this section, whether or not a newer save from the
    // row is queued behind it: the page copy and the version follow the server,
    // so the next write builds on it and a later refusal paints what is held.
    if (w.customizations) {
        w.customizations[body.section] = body.value;
        if (res.body.new_version != null) w.customizations.version = res.body.new_version;
    }
    if (res.body.new_version != null) w.customizationsVersion = res.body.new_version;
}

function writeCustomizations(desc, value, opts) {
    var turn = customizationsQueue.then(function () {
        if (stale(opts)) throw superseded();
        return sendCustomizations(desc, value);
    });
    customizationsQueue = turn.catch(function () { /* the next write still goes */ });
    return turn;
}

function readCustomizations(desc) {
    var c = win().customizations;
    if (!c || typeof c !== 'object') return { known: false };
    var v = getByPath(c, desc.save.path);
    return v === undefined ? { known: false } : { known: true, value: v };
}

// -------------------------------------------------------------------- a3

/* A person said no in a safety prompt: nothing was sent, nothing changed. */
function keptAsIs(what) {
    var err = new Error(what + ' Nothing changed.');
    err.cancelled = true;
    return err;
}

/* settingslift S6: turning the overseer OFF asks for the typed words, in the
 * same dialog the Security panel used (a3-disable-modal.js). */
function askTypedConsent() {
    var modal = win().A3DisableModal;
    if (!modal || typeof modal.open !== 'function') {
        return Promise.reject(keptAsIs('The overseer stays on: its confirmation could not be shown.'));
    }
    // The route no longer says the words; the dialog and this send share one home.
    return new Promise(function (resolve, reject) {
        modal.open({
            onConfirm: function () { resolve(A3_DISABLE_CONFIRM_WORD); },
            onCancel: function () { reject(keptAsIs('The overseer stays on.')); }
        });
    });
}

/* A review reason is a GROUP of checks. The server says which checks each
 * switch owns (review_classes[].markers); the page never keeps its own list. */
function reviewGroup(groupId) {
    var rows = cache.a3 && Array.isArray(cache.a3.review_classes) ? cache.a3.review_classes : [];
    for (var i = 0; i < rows.length; i++) {
        if (rows[i] && rows[i].group_id === groupId) return rows[i];
    }
    return null;
}

function reviewMarkers(groupId) {
    var g = reviewGroup(groupId);
    return g && Array.isArray(g.markers) && g.markers.length ? g.markers : [groupId];
}

/* Switching a reason OFF shows the three-part warning
 * (security-warning-modal.js), as the Security panel did; ON asks nothing. */
function askReasonOff(groupId) {
    var modal = win().SecurityWarningModal;
    var g = reviewGroup(groupId) || {};
    if (!modal || typeof modal.open !== 'function') {
        return Promise.reject(keptAsIs('This reason stays on: its warning could not be shown.'));
    }
    var a3 = cache.a3 || {};
    return new Promise(function (resolve, reject) {
        modal.open({
            title: 'Switch off "' + (g.label || groupId) + '"?',
            whyYouMight: g.why_you_might,
            dangers: g.dangers,
            whatYouLose: g.what_you_lose,
            consequence: g.consequence,
            footnote: a3.sub_toggle_footnote || '',
            disclaimer: a3.liability_disclaimer || '',
            confirmLabel: 'Switch this reason off',
            cancelLabel: 'Keep this reason on',
            onConfirm: function () { resolve(); },
            onCancel: function () { reject(keptAsIs('This reason stays on.')); }
        });
    });
}

async function writeA3(desc, value, opts) {
    var path = desc.save.path;
    var body = {};
    if (A3_FIELDS[path]) {
        body[A3_FIELDS[path]] = value;
        if (path === 'enabled' && value === false) body.consent = await askTypedConsent();
    } else {
        var members = reviewMarkers(path);
        if (!value) await askReasonOff(path);
        var off = (cache.a3 && Array.isArray(cache.a3.disabled_classes))
            ? cache.a3.disabled_classes.slice() : [];
        off = off.filter(function (m) { return members.indexOf(m) === -1; });
        if (!value) off = off.concat(members);
        body.disabled_classes = off;
    }
    // The overseer route applies a change only after a person is shown to be here.
    try { await post(A3_PRESENCE_URL, {}); } catch (_err) { /* the write then stages */ }
    var res = await post(A3_URL, body);
    if (res.status === 202 || (res.body && res.body.staged)) {
        throw new Error('Waiting for your OK: confirm the change in the security prompt to apply it.');
    }
    if (res.status === 400 && res.body && res.body.field === 'consent') {
        throw new Error('Turning the overseer off needs the typed words. Try again and type them exactly.');
    }
    if (!res.ok) throw new Error(reason(res.status, res.body));
    if (res.body && typeof res.body === 'object' && 'enabled' in res.body && !stale(opts)) {
        cache.a3 = res.body;
        announceA3();
    }
}

/* The review status line (settings-review-status.js) repaints on this. */
function announceA3() {
    var w = win();
    if (typeof w.dispatchEvent === 'function' && typeof CustomEvent === 'function') {
        w.dispatchEvent(new CustomEvent('hr-settings-a3-changed'));
    }
}

/* The overseer's state as the server last reported it, or null. */
function overseerState() {
    return cache.a3;
}

function readA3(desc) {
    var s = cache.a3;
    if (!s) return { known: false };
    var path = desc.save.path;
    if (A3_FIELDS[path]) {
        var v = s[A3_FIELDS[path]];
        return v === undefined ? { known: false } : { known: true, value: v };
    }
    if (!path || !Array.isArray(s.disabled_classes)) return { known: false };
    var off = s.disabled_classes;
    // On only while none of the reason's checks is off.
    return { known: true, value: !reviewMarkers(path).some(function (m) { return off.indexOf(m) !== -1; }) };
}

// ------------------------------------------------------------------- rag

async function writeRag(desc, value, opts) {
    var body = {};
    body[desc.save.path] = value;
    var res = await post(RAG_URL, body);
    if (!res.ok) throw new Error(reason(res.status, res.body));
    var cfg = win().aiConfig;
    if (cfg && typeof cfg === 'object' && !stale(opts)) {
        if (!cfg.rag || typeof cfg.rag !== 'object') cfg.rag = {};
        // The page keeps only the fact that a key is set, never the key.
        cfg.rag[desc.save.path] = desc.control && desc.control.type === 'secret'
            ? (value ? REDACTED : '') : value;
    }
}

function readRag(desc) {
    var cfg = win().aiConfig;
    if (!cfg || !cfg.rag || typeof cfg.rag !== 'object') return { known: false };
    var v = cfg.rag[desc.save.path];
    if (v === undefined) return { known: false };
    if (desc.control && desc.control.type === 'secret') {
        return { known: true, value: v ? { isSet: true } : null };
    }
    return { known: true, value: v };
}

// -------------------------------------------------------------- timeouts

/* Three intents, each its own field on the route: a number, no limit, or
 * back to the shipped default. A value equal to the default is sent as the
 * default, so the row reads "default" again rather than "yours". */
async function writeTimeouts(desc, value, opts) {
    var key = desc.save.path;
    var body;
    if (value === NO_LIMIT) {
        body = { key: key, no_limit: true };
    } else if (value == null
            || (desc.defaultValue != null && Number(value) === Number(desc.defaultValue))) {
        body = { key: key, reset: true };
    } else {
        body = { key: key, seconds: Number(value) };
    }
    var res = await post(TIMEOUTS_URL, body);
    if (!res.ok) throw new Error(reason(res.status, res.body));
    if (res.body && Array.isArray(res.body.timeouts) && !stale(opts)) cache.timeouts = res.body.timeouts;
}

function readTimeouts(desc) {
    var rows = cache.timeouts;
    if (!Array.isArray(rows)) return { known: false };
    for (var i = 0; i < rows.length; i++) {
        if (rows[i] && rows[i].key === desc.save.path) {
            return { known: true, value: rows[i].no_limit ? NO_LIMIT : rows[i].seconds };
        }
    }
    return { known: false };
}

/* Choices for a dropdown whose list lives on the server, not in the registry.
 * null means this store has no list for the row. */
function configOptions(path) {
    if (path === DELEGATE_PATH) {
        var delegates = (cache.delegates && Array.isArray(cache.delegates.delegates))
            ? cache.delegates.delegates : [];
        // Empty is Off: the route reads '' as "no delegate".
        return [{ value: '', label: 'Off' }].concat(delegates.map(function (a) {
            return { value: a.agent_id, label: a.display_name || a.agent_id };
        }));
    }
    if (path === SCAN_PROVIDER_PATH) {
        var providers = (cache.scan && Array.isArray(cache.scan.available_providers))
            ? cache.scan.available_providers : [];
        // Empty is Automatic: the first model that has a key.
        return [{ value: '', label: 'Automatic' }].concat(providers.map(function (p) {
            var name = p.display_name || p.id;
            return { value: p.id, label: p.model ? name + ' (' + p.model + ')' : name };
        }));
    }
    return null;
}

function optionsFor(desc) {
    var store = desc && desc.save && desc.save.store;
    if (store === 'config') return configOptions(desc.save.path);
    if (store !== 'a3' || !cache.a3) return null;
    var agents = Array.isArray(cache.a3.available_agents) ? cache.a3.available_agents : [];
    var listed = agents.map(function (a) {
        return {
            value: a.agent_id,
            label: (a.display_name || a.agent_id) + (a.below_floor ? ' (below the trust floor)' : '')
        };
    });
    if (desc.save.path === 'reviewer') {
        var head = [{ value: '', label: 'Automatic' }];
        if (cache.a3.current_reviewer_value) {
            head.push({ value: cache.a3.current_reviewer_value, label: 'The current chat model' });
        }
        return head.concat(listed);
    }
    if (desc.save.path === 'fallback') return [{ value: 'auto', label: 'Automatic' }].concat(listed);
    return null;
}

// ---------------------------------------------------------------- wiring

var WRITERS = Object.freeze({
    config: writeConfig,
    customizations: writeCustomizations,
    a3: writeA3,
    rag: writeRag,
    timeouts: writeTimeouts
});

var READERS = Object.freeze({
    config: readConfig,
    customizations: readCustomizations,
    a3: readA3,
    rag: readRag,
    timeouts: readTimeouts
});

function productionWriter(store) {
    if (WRITERS[store]) return WRITERS[store];
    if (SURFACE_ONLY[store]) {
        return function refuse() { return Promise.reject(new Error(SURFACE_ONLY[store])); };
    }
    return null;
}

function storeWriterKind(store) {
    if (WRITERS[store]) return 'adapter';
    if (SURFACE_ONLY[store]) return 'surface-only';
    return null;
}

function readStore(desc) {
    var store = desc && desc.save && desc.save.store;
    var fn = READERS[store];
    if (!fn) return { known: false };
    try { return fn(desc); } catch (_err) { return { known: false }; }
}

var priming = null;
var primed = false;

function isPrimed() {
    return primed;
}

/* Load what the rows read. Safe to call often: one load in flight at a time,
 * and a store that fails to load leaves its rows on their defaults. Settings
 * calls it with force on every open, so a value changed elsewhere shows. */
function primeStores(opts) {
    if (priming) return priming;
    if (primed && !(opts && opts.force)) return Promise.resolve();
    var w = win();
    var jobs = [
        getJson(A3_URL).then(function (b) { cache.a3 = b; announceA3(); }),
        getJson(TIMEOUTS_URL).then(function (b) {
            if (b && Array.isArray(b.timeouts)) cache.timeouts = b.timeouts;
        }),
        getJson(DELEGATES_URL).then(function (b) { cache.delegates = b; }),
        getJson(SCAN_URL).then(function (b) { cache.scan = b; })
    ];
    if (!w.aiConfig) {
        jobs.push(getJson(CONFIG_URL).then(function (b) { w.aiConfig = b; }));
    }
    if (!w.customizations) {
        jobs.push(getJson(CUSTOMIZATIONS_URL).then(function (b) {
            if (b && b.customizations) {
                w.customizations = b.customizations;
                w.customizationsVersion = b.customizations.version || 1;
            }
        }));
    }
    priming = Promise.all(jobs.map(function (j) {
        return j.catch(function () { /* that store keeps its defaults */ });
    })).then(function () { priming = null; primed = true; });
    return priming;
}

/* The server rows the registry derives settings from (settingssave ruling 1):
 * every timeout, and every review reason a person may switch. */
function derivedInputs() {
    var groups = cache.a3 && Array.isArray(cache.a3.review_classes) ? cache.a3.review_classes : [];
    return {
        timeoutRows: Array.isArray(cache.timeouts) ? cache.timeouts : [],
        reviewGroups: groups.filter(function (g) { return g && g.toggleable; })
    };
}

export {
    productionWriter, storeWriterKind, readStore, primeStores, isPrimed, optionsFor, SURFACE_ONLY,
    derivedInputs, overseerState, NO_LIMIT
};
