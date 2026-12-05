/*
 * Live-apply pipeline. Spec section 9. Failed writes do not push undo; Reset
 * walks getResettableSettings. settingssave: every store has a production
 * writer (settings-stores.js) or a built-in one here; a store with neither
 * REJECTS, so no row can say Saved while nothing was saved.
 */
'use strict';

import { getSetting, getResettableSettings } from './settings-registry.js';
import { bindApply, pushUndo } from './settings-undo.js';
import {
    productionWriter, storeWriterKind, readStore, primeStores, isPrimed, optionsFor
} from './settings-stores.js';

var BUILTIN_STORES = Object.freeze({ local: true, readaloud: true });

var adapters = Object.create(null);
var lastWritten = Object.create(null);

/* Tests and callers may override a store's writer; production needs none. */
function setAdapter(store, fn) {
    if (fn) adapters[store] = fn;
    else delete adapters[store];
}

function cacheKey(desc) {
    var store = desc.save && desc.save.store ? desc.save.store : '';
    var path = desc.save && desc.save.path ? desc.save.path : '';
    return store + ':' + path;
}

function remember(desc, value) {
    lastWritten[cacheKey(desc)] = value;
}

function readReadaloud(path) {
    if (typeof window !== 'undefined' && window.ReadAloudSettings
        && typeof window.ReadAloudSettings.get === 'function') {
        var cur = window.ReadAloudSettings.get();
        if (!path) return cur;
        return cur[path];
    }
    var raw = readLocal('hr.readAloud.settings');
    if (!raw) return path ? null : null;
    try {
        var parsed = typeof raw === 'string' ? JSON.parse(raw) : raw;
        if (!path) return parsed;
        return parsed[path];
    } catch (_err) {
        return null;
    }
}

function writeReadaloud(path, value) {
    if (typeof window !== 'undefined' && window.ReadAloudSettings
        && typeof window.ReadAloudSettings.set === 'function') {
        if (!path) return;
        var patch = {};
        patch[path] = value;
        window.ReadAloudSettings.set(patch);
        return;
    }
    var blob = readReadaloud('') || {};
    if (typeof blob !== 'object' || blob == null) blob = {};
    if (path) blob[path] = value;
    writeLocal('hr.readAloud.settings', JSON.stringify(blob));
}

function readLocal(path) {
    var ls = (typeof window !== 'undefined' && window.localStorage) || null;
    if (!ls) return null;
    if (path === 'audioNotificationsEnabled') {
        return ls.getItem('audioNotificationsEnabled') !== 'false';
    }
    var raw = ls.getItem(path);
    if (raw == null) return null;
    if (raw === 'true') return true;
    if (raw === 'false') return false;
    return raw;
}

function writeLocal(path, value) {
    var ls = (typeof window !== 'undefined' && window.localStorage) || null;
    if (!ls) throw new Error('localStorage is not available');
    if (typeof value === 'boolean') {
        ls.setItem(path, value ? 'true' : 'false');
    } else {
        ls.setItem(path, String(value));
    }
    // The chime reads a module flag; tell it now, not at the next reload.
    if (path === 'audioNotificationsEnabled' && typeof window !== 'undefined'
        && typeof window.setAudioNotificationsEnabled === 'function') {
        window.setAudioNotificationsEnabled(value !== false && value !== 'false');
    }
}

function isSecret(desc) {
    return !!(desc && desc.control && desc.control.type === 'secret');
}

/* 'builtin' | 'adapter' | 'surface-only' | null -- the production writer only. */
function writerKind(store) {
    if (BUILTIN_STORES[store]) return 'builtin';
    return storeWriterKind(store);
}

async function defaultWrite(desc, nextValue, opts) {
    var store = desc.save && desc.save.store;
    if (adapters[store]) {
        return adapters[store](desc, nextValue, opts);
    }
    if (store === 'local') {
        writeLocal(desc.save.path, nextValue);
        return;
    }
    if (store === 'readaloud') {
        writeReadaloud(desc.save.path, nextValue);
        return;
    }
    var writer = productionWriter(store);
    if (writer) return writer(desc, nextValue, opts);
    if (typeof adapters._default === 'function') {
        return adapters._default(desc, nextValue);
    }
    throw new Error('This setting has no place to be saved yet.');
}

/* The stored value: the store itself first, then what this page last wrote,
 * then the default. A secret reads as set / not set, never as the value. */
function readPrev(desc) {
    var store = desc.save && desc.save.store;
    if (store === 'local') return readLocal(desc.save.path);
    if (store === 'readaloud') return readReadaloud(desc.save.path);
    var live = readStore(desc);
    if (live.known) return live.value;
    var k = cacheKey(desc);
    if (Object.prototype.hasOwnProperty.call(lastWritten, k)) return lastWritten[k];
    if (desc.defaultValue !== undefined) return desc.defaultValue;
    return null;
}

/* opts.fromUndo: push no undo entry. opts.isLatest (settingslift S2 B1): a
 * row's newer save has started; when it says false at the answer, this one
 * is stale -- the page copy and the undo stack stay as the newer save left
 * them, and the result carries `stale: true` so the row paints nothing. */
function isStale(opts) {
    return typeof opts.isLatest === 'function' && !opts.isLatest();
}

async function applySetting(id, nextValue, opts) {
    opts = opts || {};
    var desc = getSetting(id);
    if (!desc) return { ok: false, error: 'unknown setting' };
    var secret = isSecret(desc);
    var prev = secret ? null : readPrev(desc);
    try {
        await defaultWrite(desc, nextValue, opts);
        if (isStale(opts)) return { ok: true, stale: true };
        // A secret is written and forgotten: the page keeps only that one is
        // set, never the value, and it gets no undo entry.
        if (secret) {
            remember(desc, { isSet: !!nextValue });
            return { ok: true };
        }
        remember(desc, nextValue);
        if (!opts.fromUndo) {
            pushUndo({ id: id, prev: prev, next: nextValue });
        }
        return { ok: true, prev: prev, next: nextValue };
    } catch (err) {
        var said = err && err.message ? err.message : String(err);
        var out = isStale(opts) ? { ok: false, stale: true, error: said } : { ok: false, error: said };
        // A person said no to a safety question (settings-stores.js): kept, not failed.
        if (err && err.cancelled) out.cancelled = true;
        return out;
    }
}

/* Every resettable row of the section goes back to its default. A refused
 * write does not stop the rest (settingslift S2 B6): `failures` names each
 * refused row with its reason, `rows` lists every row tried, and only the
 * rows that were written get an undo entry. */
async function resetSection(sectionId) {
    var rows = getResettableSettings(sectionId);
    var snapshot = [];
    var failures = [];
    var i;
    for (i = 0; i < rows.length; i++) {
        var prev = readPrev(rows[i]);
        var result = await applySetting(rows[i].id, rows[i].defaultValue, { fromUndo: true });
        if (result.ok) {
            snapshot.push({ id: rows[i].id, prev: prev, next: rows[i].defaultValue });
        } else {
            failures.push({ id: rows[i].id, error: result.error });
        }
    }
    snapshot.forEach(function (entry) { pushUndo(entry); });
    var out = { ok: failures.length === 0, snapshot: snapshot, failures: failures,
        rows: rows.map(function (r) { return r.id; }) };
    if (failures.length) out.stoppedAt = failures[0].id;
    return out;
}

bindApply(applySetting);

/* Write one descriptor that is not in the static registry (derived rows). */
async function writeDescriptor(desc, nextValue) {
    await defaultWrite(desc, nextValue);
    if (!isSecret(desc)) remember(desc, nextValue);
}

const api = {
    applySetting: applySetting,
    resetSection: resetSection,
    setAdapter: setAdapter,
    readPrev: readPrev,
    writerKind: writerKind,
    writeDescriptor: writeDescriptor,
    primeStores: primeStores,
    isPrimed: isPrimed,
    optionsFor: optionsFor
};

if (typeof window !== 'undefined') {
    window.SettingsSave = api;
}

export {
    applySetting, resetSection, setAdapter, readPrev, writerKind, writeDescriptor,
    primeStores, isPrimed, optionsFor
};
