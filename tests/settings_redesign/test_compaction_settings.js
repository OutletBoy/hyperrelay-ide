/*
 * pf3-parity Part B: Compaction registry section.
 * Rows persist; knobs without a merged engine render disabled with
 * "coming with compaction"; a disabled control cannot be interacted with.
 *
 * Run: node --test tests/settings_redesign/test_compaction_settings.js
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('path');
const { pathToFileURL } = require('url');
const { installDom } = require('./dom-shim');

const ROOT = path.join(__dirname, '..', '..');
const REG_PATH = path.join(ROOT, 'js', 'components', 'settings', 'settings-registry.js');
const SHELL_PATH = path.join(ROOT, 'js', 'components', 'settings', 'settings-shell.js');
const ROW_PATH = path.join(ROOT, 'js', 'components', 'settings', 'settings-row.js');

const COMPACTION_IDS = [
    'compaction.auto',
    'compaction.trigger-percent',
    'compaction.trigger-token-cap',
    'compaction.model',
    'compaction.focus',
    'compaction.keep-last-n',
    'compaction.summary-card',
    'compaction.summary-length',
    'compaction.context-usage',
    'compaction.history'
];

// settingslift S7 (LA, 2026-09-23): every not-yet-working row says the same two words.
const COMING = 'coming soon';

function firstControl(host) {
    return host.querySelector('[role="switch"]')
        || host.querySelector('button')
        || host.querySelector('input')
        || host.querySelector('select')
        || host.querySelector('textarea');
}

async function loadRegistry() {
    return import(pathToFileURL(REG_PATH).href + '?t=' + Date.now());
}

async function loadShell() {
    installDom();
    return import(pathToFileURL(SHELL_PATH).href + '?t=' + Date.now());
}

async function loadRow() {
    installDom();
    return import(pathToFileURL(ROW_PATH).href + '?t=' + Date.now());
}

test('Compaction is a live settings section', async () => {
    const reg = await loadRegistry();
    assert.ok(reg.SECTION_IDS.includes('compaction'),
        'SECTION_IDS is missing compaction');
    const section = reg.getSections().find((s) => s.id === 'compaction');
    assert.ok(section, 'getSections dropped Compaction');
    assert.equal(section.label, 'Compaction');
});

test('every compaction knob is in the registry', async () => {
    const reg = await loadRegistry();
    for (const id of COMPACTION_IDS) {
        const setting = reg.getSetting(id);
        assert.ok(setting, 'compaction registry missing ' + id);
        assert.equal(setting.section, 'compaction');
    }
});

test('desktop shell paints every compaction id', async () => {
    const shell = await loadShell();
    const ids = shell.collectRenderedIds({});
    for (const id of COMPACTION_IDS) {
        assert.ok(ids.includes(id), 'desktop shell dropped ' + id);
    }
});

test('engine-not-merged compaction knobs render disabled with coming-with-compaction', async () => {
    const reg = await loadRegistry();
    const rowMod = await loadRow();
    for (const id of COMPACTION_IDS) {
        const desc = reg.getSetting(id);
        assert.ok(desc, 'missing ' + id);
        const host = document.createElement('div');
        document.body.appendChild(host);
        rowMod.renderRow(host, desc, { value: desc.defaultValue });
        const note = host.querySelector('.hr-setting-coming-soon');
        assert.ok(note, id + ' is missing the "' + COMING + '" label');
        assert.ok((note.textContent || '').toLowerCase().includes(COMING),
            id + ' is missing the "' + COMING + '" label');
        if (desc.kind !== 'row') continue;
        const control = firstControl(host);
        assert.ok(control, id + ' has no control to disable');
        const disabled = control.disabled === true
            || control.getAttribute('disabled') != null
            || control.getAttribute('aria-disabled') === 'true';
        assert.ok(disabled, id + ' is not actually disabled (aria/disabled missing)');
    }
});

test('a disabled compaction control cannot be interacted with', async () => {
    const reg = await loadRegistry();
    const rowMod = await loadRow();
    const desc = reg.getSetting('compaction.auto');
    assert.ok(desc, 'compaction.auto missing');
    const host = document.createElement('div');
    document.body.appendChild(host);
    rowMod.renderRow(host, desc, { value: true });
    const sw = firstControl(host);
    assert.ok(sw, 'auto-compact control missing');
    const before = sw.getAttribute('aria-checked') || sw.checked;
    if (typeof sw.click === 'function') sw.click();
    const after = sw.getAttribute('aria-checked') || sw.checked;
    assert.equal(String(after), String(before),
        'disabled auto-compact still toggled on click');
    assert.equal(sw.disabled === true || sw.getAttribute('aria-disabled') === 'true', true,
        'disabled is only a grey style; the control is still enabled');
});

test('coming-with-compaction label operand is not optional', async () => {
    const rowMod = await loadRow();
    const desc = {
        id: 'compaction.auto',
        label: 'Auto-compact',
        description: 'Compact when the next request would exceed the window.',
        kind: 'row',
        control: { type: 'toggle' },
        comingSoon: true,
        comingSoonLabel: COMING,
        defaultValue: true
    };
    const host = document.createElement('div');
    rowMod.renderRow(host, desc, { value: true });
    const note = host.querySelector('.hr-setting-coming-soon');
    assert.ok(note, 'comingSoon descriptor rendered without the label');
    assert.ok((note.textContent || '').toLowerCase().includes(COMING),
        'comingSoon descriptor rendered without the label');
});
