/*
 * pf3-parity: every scalar persists through the new shell AND the original
 * storage path. A planted setting whose save is a no-op fails.
 *
 * Run: node --test tests/settings_redesign/test_original_settings_persistence.js
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');
const { pathToFileURL } = require('url');
const { installDom } = require('./dom-shim');

const ROOT = path.join(__dirname, '..', '..');
const INV_PATH = path.join(__dirname, 'original-settings-inventory.json');
const SAVE_PATH = path.join(ROOT, 'js', 'components', 'settings', 'settings-save.js');
const REG_PATH = path.join(ROOT, 'js', 'components', 'settings', 'settings-registry.js');

function loadInventory() {
    return JSON.parse(fs.readFileSync(INV_PATH, 'utf8'));
}

async function loadSave() {
    installDom();
    return import(pathToFileURL(SAVE_PATH).href + '?t=' + Date.now());
}

async function loadRegistry() {
    return import(pathToFileURL(REG_PATH).href + '?t=' + Date.now());
}

function uniqueScalars(inventory) {
    const seen = new Set();
    const out = [];
    for (const row of inventory.rows) {
        if (row.kind !== 'scalar') continue;
        const key = row.registryId;
        if (seen.has(key)) continue;
        seen.add(key);
        out.push(row);
    }
    return out;
}

function nonDefaultFor(row, current) {
    const pathKey = row.storage.path;
    if (pathKey.endsWith('allowed_weekdays')) return [7, 6, 5];
    if (typeof current === 'boolean') return !current;
    if (typeof current === 'number') return current === 0 ? 11 : current + 1;
    if (pathKey === 'feature_flags.prompt_version') return current === 'v2' ? 'v1_slim' : 'v2';
    if (pathKey === 'heartbeat.planner.context_mode') return current === 'full' ? 'light' : 'full';
    if (pathKey === 'heartbeat.planner.model_override.mode') return 'agent_override';
    if (pathKey.endsWith('start_local_time') || pathKey.endsWith('end_local_time')) return '07:15';
    if (row.storage.store === 'secret' || row.storage.path.indexOf('api_key') !== -1
        || row.storage.path === 'bot_token' || row.storage.path === 'openai_api_key') {
        return 'sk-persist-not-default';
    }
    if (typeof current === 'string' && current !== '') return current + '-x';
    return 'persist-non-default';
}

function getByPath(blob, dotted) {
    const parts = dotted.split('.');
    let cur = blob;
    for (const part of parts) {
        if (cur == null || typeof cur !== 'object') return undefined;
        cur = cur[part];
    }
    return cur;
}

function setByPath(blob, dotted, value) {
    const parts = dotted.split('.');
    let cur = blob;
    for (let i = 0; i < parts.length - 1; i++) {
        const part = parts[i];
        if (cur[part] == null || typeof cur[part] !== 'object') cur[part] = {};
        cur = cur[part];
    }
    cur[parts[parts.length - 1]] = value;
}

function makeOriginalStores() {
    const stores = {
        config: {},
        customizations: {},
        telegram: {},
        rag: {},
        local: window.localStorage
    };
    return stores;
}

function originalRead(row, stores) {
    if (row.storage.store === 'local') {
        const raw = stores.local.getItem(row.storage.path);
        if (raw === 'true') return true;
        if (raw === 'false') return false;
        return raw;
    }
    if (row.storage.store === 'config') return getByPath(stores.config, row.storage.path);
    if (row.storage.store === 'customizations') return getByPath(stores.customizations, row.storage.path);
    if (row.storage.store === 'telegram') return stores.telegram[row.storage.path];
    if (row.storage.store === 'rag') return stores.rag[row.storage.path];
    if (row.storage.store === 'readaloud') {
        const raw = stores.local.getItem('hr.readAloud.settings');
        if (!raw) return undefined;
        try { return JSON.parse(raw)[row.storage.path]; } catch (_err) { return undefined; }
    }
    return undefined;
}

function originalWrite(row, stores, value) {
    if (row.storage.store === 'local') {
        if (typeof value === 'boolean') stores.local.setItem(row.storage.path, value ? 'true' : 'false');
        else stores.local.setItem(row.storage.path, String(value));
        return;
    }
    if (row.storage.store === 'config') setByPath(stores.config, row.storage.path, value);
    else if (row.storage.store === 'customizations') setByPath(stores.customizations, row.storage.path, value);
    else if (row.storage.store === 'telegram') stores.telegram[row.storage.path] = value;
    else if (row.storage.store === 'rag') stores.rag[row.storage.path] = value;
    else if (row.storage.store === 'readaloud') {
        let blob = {};
        try {
            const raw = stores.local.getItem('hr.readAloud.settings');
            if (raw) blob = JSON.parse(raw);
        } catch (_err) { blob = {}; }
        blob[row.storage.path] = value;
        stores.local.setItem('hr.readAloud.settings', JSON.stringify(blob));
    }
}

function bindAdapters(save, stores, { noopId } = {}) {
    const write = async (desc, nextValue) => {
        if (noopId && desc.id === noopId) return;
        const row = {
            storage: { store: desc.save.store, path: desc.save.path }
        };
        originalWrite(row, stores, nextValue);
    };
    ['config', 'customizations', 'telegram', 'rag', 'local', 'a3', 'agents', 'timeouts', 'readaloud']
        .forEach((store) => save.setAdapter(store, write));
}

function valuesEqual(a, b) {
    if (Array.isArray(a) || Array.isArray(b)) return JSON.stringify(a) === JSON.stringify(b);
    if (typeof a === 'boolean' || typeof b === 'boolean') return Boolean(a) === Boolean(b);
    if (a == null && b == null) return true;
    return String(a) === String(b);
}

async function persistScalar(row, save, stores) {
    const setting = (await loadRegistry()).getSetting(row.registryId);
    assert.ok(setting, 'persist scalar missing from registry: ' + row.registryId);
    const current = originalRead(row, stores);
    const seed = current === undefined ? setting.defaultValue : current;
    const next = nonDefaultFor(row, seed);
    const applied = await save.applySetting(row.registryId, next);
    assert.equal(applied.ok, true, 'applySetting failed for ' + row.registryId);
    const fromShell = save.readPrev(setting);
    const fromOriginal = originalRead(row, stores);
    if (setting.control && setting.control.type === 'secret') {
        // settingssave: the page keeps only that a key is set, never the key.
        assert.deepEqual(fromShell, { isSet: true },
            'new shell lost ' + row.registryId + ' after save; got ' + JSON.stringify(fromShell));
        assert.equal(JSON.stringify(fromShell).indexOf(String(next)), -1,
            'new shell kept the secret value for ' + row.registryId);
        assert.ok(valuesEqual(fromOriginal, next),
            'original storage path lost ' + row.registryId);
        return;
    }
    assert.ok(valuesEqual(fromShell, next),
        'new shell lost ' + row.registryId + ' after save; got ' + JSON.stringify(fromShell));
    assert.ok(valuesEqual(fromOriginal, next),
        'original storage path lost ' + row.registryId
        + ' key=' + row.storage.store + ':' + row.storage.path
        + ' got ' + JSON.stringify(fromOriginal));
}

test('every original scalar persists through the new shell and the original key', async () => {
    const save = await loadSave();
    const stores = makeOriginalStores();
    bindAdapters(save, stores);
    window.localStorage.removeItem('audioNotificationsEnabled');
    const scalars = uniqueScalars(loadInventory());
    assert.ok(scalars.length >= 15, 'too few unique scalars to persist');
    for (const row of scalars) {
        await persistScalar(row, save, stores);
    }
});

test('compaction registry scalars persist through save and original path', async () => {
    const save = await loadSave();
    const reg = await loadRegistry();
    const stores = makeOriginalStores();
    bindAdapters(save, stores);
    const compaction = (reg.SETTINGS_REGISTRY || []).filter((s) => s.section === 'compaction'
        && s.kind === 'row' && s.save && s.save.path);
    assert.ok(compaction.length >= 5, 'compaction section has no persistable rows');
    for (const desc of compaction) {
        const row = {
            id: desc.id,
            registryId: desc.id,
            storage: { store: desc.save.store, path: desc.save.path }
        };
        await persistScalar(row, save, stores);
    }
});

test('a planted setting whose save is a no-op fails persistence', async () => {
    const save = await loadSave();
    const stores = makeOriginalStores();
    bindAdapters(save, stores, { noopId: 'appearance.audio-notifications' });
    const row = {
        id: 'audio-toggle',
        registryId: 'appearance.audio-notifications',
        storage: { store: 'local', path: 'audioNotificationsEnabled' }
    };
    window.localStorage.setItem('audioNotificationsEnabled', 'true');
    await assert.rejects(
        () => persistScalar(row, save, stores),
        /original storage path lost|new shell lost|applySetting failed/
    );
});
