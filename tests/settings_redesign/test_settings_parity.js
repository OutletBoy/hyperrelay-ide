/*
 * PF-3 ADR-072: every desktop setting appears exactly once.
 * Spec section 13 / section 17 item 1. Lane 1 ships this file.
 *
 * phoneIds comes from SettingsPhoneSheet.collectRenderedIds(fixture).
 *
 * Run: node --test tests/settings_redesign/test_settings_parity.js
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');
const { pathToFileURL } = require('url');
const { installDom } = require('./dom-shim');

const ROOT = path.join(__dirname, '..', '..');
const SHELL_PATH = path.join(ROOT, 'js', 'components', 'settings', 'settings-shell.js');
const PHONE_PATH = path.join(ROOT, 'js', 'components', 'settings', 'settings-phone-sheet.js');
const REG_PATH = path.join(ROOT, 'js', 'components', 'settings', 'settings-registry.js');

const FIXTURE = {
    timeoutRows: [
        { key: 'repl', label: 'Python code runs', help_text: 'How long Python may run.' },
        { key: 'bash', label: 'Bash commands', help_text: 'How long bash may run.' }
    ],
    reviewGroups: [
        { group_id: 'shell', label: 'Runs commands or code' },
        { group_id: 'net', label: 'Talks to the network' }
    ]
};

function asSet(ids) {
    return [...new Set(ids)].sort();
}

function assertParity(desktopIds, phoneIds, registryIds) {
    const d = asSet(desktopIds);
    const p = asSet(phoneIds);
    const r = asSet(registryIds);
    assert.equal(registryIds.length, r.length, 'registryIds has duplicates');
    assert.deepEqual(d, r, 'desktop layout ids drifted from the registry');
    assert.deepEqual(p, r, 'phone layout ids drifted from the registry');
}

async function loadRegistry() {
    return import(pathToFileURL(REG_PATH).href);
}

async function loadShell() {
    assert.ok(fs.existsSync(SHELL_PATH),
        'js/components/settings/settings-shell.js is missing; the parity test has nothing to collect from');
    installDom();
    return import(pathToFileURL(SHELL_PATH).href + '?t=' + Date.now());
}

async function loadPhoneSheet() {
    assert.ok(fs.existsSync(PHONE_PATH),
        'js/components/settings/settings-phone-sheet.js is missing; phoneIds has nothing to collect from');
    installDom();
    return import(pathToFileURL(PHONE_PATH).href + '?t=' + Date.now());
}

test('absence arm: a registry-only descriptor with no renderer fails', () => {
    const registryIds = ['a.visible', 'planted.absent'];
    const desktopIds = ['a.visible'];
    const phoneIds = ['a.visible'];
    assert.throws(
        () => assertParity(desktopIds, phoneIds, registryIds),
        /desktop layout ids drifted from the registry/
    );
});

test('extra arm: a layout-only data-setting-id with no registry entry fails', () => {
    const registryIds = ['a.visible'];
    const desktopIds = ['a.visible', 'hand-added'];
    const phoneIds = ['a.visible'];
    assert.throws(
        () => assertParity(desktopIds, phoneIds, registryIds),
        /desktop layout ids drifted from the registry/
    );
});

test('shipping desktop shell renders every registry id including derived rows', async () => {
    const reg = await loadRegistry();
    const registryIds = reg.getAllSettingIds(FIXTURE);
    assert.ok(registryIds.includes('advanced.timeout.repl'));
    assert.ok(registryIds.includes('behaviour.review.shell'));
    assert.equal(registryIds.length, new Set(registryIds).size);

    const shell = await loadShell();
    const phone = await loadPhoneSheet();
    const desktopIds = shell.collectRenderedIds(FIXTURE);
    const phoneIds = phone.collectRenderedIds(FIXTURE);
    assertParity(desktopIds, phoneIds, registryIds);
});

test('a third planted timeout that desktop collect misses fails arm 1', async () => {
    const reg = await loadRegistry();
    const three = {
        timeoutRows: FIXTURE.timeoutRows.concat([
            { key: 'planted', label: 'Planted timeout', help_text: 'Should fail if desktop misses it.' }
        ]),
        reviewGroups: FIXTURE.reviewGroups
    };
    const registryIds = reg.getAllSettingIds(three);
    assert.ok(registryIds.includes('advanced.timeout.planted'));
    const shell = await loadShell();
    const desktopIds = shell.collectRenderedIds(FIXTURE);
    const phone = await loadPhoneSheet();
    const phoneIds = phone.collectRenderedIds(FIXTURE);
    assert.equal(desktopIds.includes('advanced.timeout.planted'), false);
    assert.throws(
        () => assertParity(desktopIds, phoneIds, registryIds),
        /desktop layout ids drifted from the registry/
    );
});

test('TAB_ALIASES every alias points at a live section', async () => {
    const reg = await loadRegistry();
    const tabs = ['security', 'models', 'customizations', 'cost', 'presets'];
    for (const tab of tabs) {
        const alias = reg.TAB_ALIASES[tab];
        assert.ok(alias, 'TAB_ALIASES missing ' + tab);
        assert.ok(reg.SECTION_IDS.includes(alias.section),
            'alias section is not live: ' + tab);
        if (alias.settingId) {
            assert.ok(reg.getSetting(alias.settingId),
                'alias settingId is not live: ' + tab);
        }
    }
});
