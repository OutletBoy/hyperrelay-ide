/*
 * pf3-parity: original-settings inventory is the oracle.
 * Coverage: every scalar resolves to a registry setting with the SAME
 * storage key; every panel is mounted under a live section; a planted
 * homeless row fails (mutation proof). A row leaves only as kind 'retired',
 * naming the LA's ruling and a plan file on disk, and a retired row must be
 * GONE from the registry and the shell (telegramretire, 2026-09-22).
 *
 * Run: node --test tests/settings_redesign/test_original_settings_coverage.js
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
const REG_PATH = path.join(ROOT, 'js', 'components', 'settings', 'settings-registry.js');
const SHELL_PATH = path.join(ROOT, 'js', 'components', 'settings', 'settings-shell.js');

function loadInventory() {
    assert.ok(fs.existsSync(INV_PATH),
        'tests/settings_redesign/original-settings-inventory.json is missing');
    return JSON.parse(fs.readFileSync(INV_PATH, 'utf8'));
}

async function loadRegistry() {
    return import(pathToFileURL(REG_PATH).href + '?t=' + Date.now());
}

async function loadShell() {
    installDom();
    return import(pathToFileURL(SHELL_PATH).href + '?t=' + Date.now());
}

function assertScalarCovered(row, reg) {
    const setting = reg.getSetting(row.registryId);
    assert.ok(setting, 'homeless scalar has no registry setting: ' + row.id);
    assert.ok(setting.save, 'scalar has no save block: ' + row.id);
    assert.equal(setting.save.store, row.storage.store,
        'scalar store drifted from original: ' + row.id
        + ' original=' + row.storage.store
        + ' registry=' + setting.save.store);
    assert.equal(setting.save.path, row.storage.path,
        'scalar path drifted from original: ' + row.id
        + ' original=' + row.storage.path
        + ' registry=' + setting.save.path);
}

function assertPanelCovered(row, mounted, liveSections, reg) {
    assert.ok(liveSections.has(row.section),
        'panel section is not live: ' + row.id + ' section=' + row.section);
    // settingslift S7 (LA, 2026-09-23): the old cleanup panel's two buttons became one
    // "Clean up" action row (checkpoints and undo copies together), so a panel
    // may also be homed by a live action row with the same id.
    const home = reg ? reg.getSetting(row.mountsAs) : null;
    const actionHome = !!(home && home.control && home.control.type === 'action'
        && liveSections.has(home.section));
    assert.ok(mounted.has(row.mountsAs) || actionHome,
        'homeless panel is not mounted: ' + row.id + ' mountsAs=' + row.mountsAs);
}

//: The retirements the LA has ruled, by what every retired row must name.
//: A new retirement is a new ruling: add it here in the same change.
const RULED_RETIREMENTS = Object.freeze([
    { match: /telegram/i, plan: 'docs/PLANS/done/ide-phone/2026-09-22-telegramretire-remove-telegram-tailscale-replaced-it.md',
        rows: 21 }
]);

function assertRetiredByTheLa(row) {
    const by = row.retiredBy || {};
    assert.ok(typeof by.ruling === 'string' && by.ruling.startsWith('LA '),
        'retired row names no LA ruling (retired needs the LA): ' + row.id);
    assert.ok(typeof by.plan === 'string' && fs.existsSync(path.join(ROOT, by.plan)),
        'retired row names no plan on disk: ' + row.id + ' plan=' + by.plan);
    // Match on what the row WAS, never on retiredBy (its plan path names the ruling).
    const what = JSON.stringify({ id: row.id, source: row.source, registryId: row.registryId,
        mountsAs: row.mountsAs, storage: row.storage });
    const ruled = RULED_RETIREMENTS.find((r) => r.plan === by.plan && r.match.test(what));
    assert.ok(ruled, 'retired row is outside every ruled retirement: ' + row.id);
    assert.ok(row.retiredKind === 'scalar' || row.retiredKind === 'panel',
        'retired row lost what it was: ' + row.id);
}

function assertRetiredGone(row, reg, mounted) {
    assertRetiredByTheLa(row);
    if (row.registryId) {
        assert.ok(!reg.getSetting(row.registryId),
            'retired row is still live in the registry: ' + row.id + ' -> ' + row.registryId);
    }
    if (row.mountsAs) {
        assert.ok(!mounted.has(row.mountsAs),
            'retired panel is still mounted: ' + row.id + ' -> ' + row.mountsAs);
    }
}

function assertInventoryCovered(inventory, reg, mountedIds) {
    const live = new Set([...reg.SECTION_IDS]);
    const mounted = new Set(mountedIds);
    for (const row of inventory.rows) {
        if (row.kind === 'scalar') assertScalarCovered(row, reg);
        else if (row.kind === 'panel') assertPanelCovered(row, mounted, live);
        else if (row.kind === 'retired') assertRetiredGone(row, reg, mounted);
        else {
            assert.fail('inventory row is not scalar or panel (retired needs the LA): ' + row.id);
        }
    }
}

test('the frozen inventory exists and names the pre-merge oracle commit', () => {
    const inv = loadInventory();
    assert.equal(inv.oracleRev, '95b16327^1');
    assert.equal(inv.oracleCommit, 'e0c827d7ac14409b9a33c6ed423e3fef4d6e9268');
    assert.ok(inv.rows.length > 40, 'inventory was truncated');
    assert.ok(inv.rows.some((r) => r.kind === 'scalar'));
    assert.ok(inv.rows.some((r) => r.kind === 'panel' && String(r.id).startsWith('module:')));
    const retired = inv.rows.filter((r) => r.kind === 'retired');
    retired.forEach(assertRetiredByTheLa);
    RULED_RETIREMENTS.forEach((ruling) => {
        const count = retired.filter((r) => r.retiredBy.plan === ruling.plan).length;
        assert.equal(count, ruling.rows, 'retired rows under ' + ruling.plan + ': ' + count);
    });
});

test('every retired row is gone from the registry and the shell', async () => {
    const inv = loadInventory();
    const reg = await loadRegistry();
    const shell = await loadShell();
    const mounted = new Set(shell.collectMountedPanelIds({}));
    const retired = inv.rows.filter((r) => r.kind === 'retired');
    assert.ok(retired.length > 0, 'no retired rows; this test checks nothing');
    retired.forEach((row) => assertRetiredGone(row, reg, mounted));
});

test('a retired row with no LA ruling fails (mutation proof)', () => {
    const row = { id: 'planted.retired', kind: 'retired', retiredKind: 'scalar',
        registryId: 'planted.retired' };
    assert.throws(() => assertRetiredByTheLa(row), /retired needs the LA/);
});

test('a retired row outside every ruled retirement fails (mutation proof)', () => {
    const row = { id: 'audio-toggle', kind: 'retired', retiredKind: 'scalar',
        registryId: 'appearance.audio-notifications',
        retiredBy: { ruling: 'LA someday', plan: RULED_RETIREMENTS[0].plan } };
    assert.throws(() => assertRetiredByTheLa(row), /outside every ruled retirement/);
});

test('a retired row that is still live in the registry fails (mutation proof)', async () => {
    const reg = await loadRegistry();
    const row = { id: 'tg-planted', kind: 'retired', retiredKind: 'scalar',
        registryId: 'appearance.audio-notifications', source: 'telegram-planted',
        retiredBy: { ruling: 'LA planted', plan: RULED_RETIREMENTS[0].plan } };
    assert.throws(() => assertRetiredGone(row, reg, new Set()), /still live in the registry/);
});

test('every scalar row resolves to a registry setting with the same storage key', async () => {
    const inv = loadInventory();
    const reg = await loadRegistry();
    const scalars = inv.rows.filter((r) => r.kind === 'scalar');
    assert.ok(scalars.length >= 20, 'too few scalars; extractor dropped the census');
    for (const row of scalars) assertScalarCovered(row, reg);
});

test('every panel row is mounted under a live section', async () => {
    const inv = loadInventory();
    const reg = await loadRegistry();
    const shell = await loadShell();
    assert.equal(typeof shell.collectMountedPanelIds, 'function',
        'settings-shell.js has no collectMountedPanelIds; leftover panels cannot be proven mounted');
    const mounted = shell.collectMountedPanelIds({});
    const live = new Set([...reg.SECTION_IDS]);
    const panels = inv.rows.filter((r) => r.kind === 'panel');
    for (const row of panels) assertPanelCovered(row, new Set(mounted), live, reg);
});

test('planted inventory row with no home fails coverage', async () => {
    const reg = await loadRegistry();
    const plantedRow = {
        id: 'planted.homeless',
        kind: 'scalar',
        source: 'test',
        section: 'appearance',
        registryId: 'planted.homeless',
        storage: { store: 'config', path: 'planted.path' }
    };
    assert.throws(
        () => assertScalarCovered(plantedRow, reg),
        /homeless scalar/
    );
});

test('scalar store mismatch alone fails coverage', async () => {
    const reg = await loadRegistry();
    const row = {
        id: 'audio-toggle',
        kind: 'scalar',
        registryId: 'appearance.audio-notifications',
        storage: { store: 'config', path: 'audioNotificationsEnabled' }
    };
    assert.throws(() => assertScalarCovered(row, reg), /store drifted/);
});

test('scalar path mismatch alone fails coverage', async () => {
    const reg = await loadRegistry();
    const row = {
        id: 'audio-toggle',
        kind: 'scalar',
        registryId: 'appearance.audio-notifications',
        storage: { store: 'local', path: 'wrong-key' }
    };
    assert.throws(() => assertScalarCovered(row, reg), /path drifted/);
});

test('panel whose mountsAs is missing from the shell fails coverage', () => {
    const row = {
        id: 'module:leftover.js',
        kind: 'panel',
        section: 'advanced',
        mountsAs: 'planted.unmounted'
    };
    assert.throws(
        () => assertPanelCovered(row, new Set(['advanced.cost']), new Set(['advanced'])),
        /homeless panel/
    );
});

test('panel whose section is not live fails coverage', () => {
    const row = {
        id: 'module:leftover.js',
        kind: 'panel',
        section: 'planted-section',
        mountsAs: 'advanced.cost'
    };
    assert.throws(
        () => assertPanelCovered(row, new Set(['advanced.cost']), new Set(['advanced'])),
        /section is not live/
    );
});
