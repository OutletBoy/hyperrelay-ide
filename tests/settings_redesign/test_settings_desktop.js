/*
 * PF-3 lane 1 desktop done-tests (spec section 17 items 3 and 4,
 * Fable condition 1). Search, live-apply, undo, Reset, secrets, Ctrl+,.
 *
 * Run: node --test tests/settings_redesign/test_settings_desktop.js
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');
const { pathToFileURL } = require('url');
const { installDom } = require('./dom-shim');

const ROOT = path.join(__dirname, '..', '..');
const read = (...parts) => fs.readFileSync(path.join(ROOT, ...parts), 'utf-8');

function abs(rel) {
    return path.join(ROOT, ...rel.split('/'));
}

async function load(rel) {
    const file = abs(rel);
    assert.ok(fs.existsSync(file), rel + ' is missing');
    return import(pathToFileURL(file).href + '?t=' + Date.now());
}

test('search matching label alone finds audio-notifications', async () => {
    const search = await load('js/components/settings/settings-search.js');
    const hits = search.filterSettings('Sound on');
    assert.ok(hits.some((h) => h.id === 'appearance.audio-notifications'),
        'label query "Sound on" did not hit appearance.audio-notifications');
    assert.equal(hits.some((h) => (h.description || '').includes('Sound on')), false);
});

test('search matching description alone finds audio-notifications', async () => {
    const search = await load('js/components/settings/settings-search.js');
    const hits = search.filterSettings('chime');
    const audio = hits.find((h) => h.id === 'appearance.audio-notifications');
    assert.ok(audio, 'description query "chime" did not hit appearance.audio-notifications');
    assert.equal(audio.label.toLowerCase().includes('chime'), false,
        'label also contains chime; this is no longer a description-only token');
});

test('empty search returns the full index and no-hit query is empty', async () => {
    const search = await load('js/components/settings/settings-search.js');
    const all = search.filterSettings('');
    const none = search.filterSettings('zzzxq-no-such-setting');
    assert.ok(all.length > 10, 'empty query should keep the full index');
    assert.equal(none.length, 0);
});

test('typing in the search box filters painted rows by description', async () => {
    installDom();
    const shell = await load('js/components/settings/settings-shell.js');
    const host = document.createElement('div');
    document.body.appendChild(host);
    shell.mount(host, {});
    const search = host.querySelector('#settings-search') || document.getElementById('settings-search');
    assert.ok(search, 'search box missing');
    search.value = 'chime';
    search.dispatchEvent({ type: 'input', target: search });
    const audio = host.querySelector('[data-setting-id="appearance.audio-notifications"]');
    const terminal = host.querySelector('[data-setting-id="behaviour.terminal-tool"]');
    assert.ok(audio);
    assert.equal(audio.style.display === 'none', false);
    assert.ok(terminal);
    assert.equal(terminal.style.display, 'none');
});

function domBlob(node) {
    const parts = [];
    function walk(n) {
        if (!n) return;
        if (n.nodeType === 3) {
            parts.push(n.textContent || n.data || '');
            return;
        }
        parts.push(n.textContent || '');
        parts.push(n.value || '');
        parts.push(n.className || '');
        if (n.dataset) {
            Object.keys(n.dataset).forEach((k) => { parts.push(String(n.dataset[k])); });
        }
        if (typeof n.getAttribute === 'function') {
            ['id', 'aria-label', 'title', 'placeholder', 'name', 'data-setting-id'].forEach((k) => {
                const v = n.getAttribute(k);
                if (v) parts.push(v);
            });
        }
        (n.children || []).forEach(walk);
    }
    walk(node);
    return parts.join(' ');
}

test('secret-kind row never contains the raw stored value', async () => {
    installDom();
    const rowMod = await load('js/components/settings/settings-row.js');
    const secret = 'sk-live-secret-value-DO-NOT-RENDER';
    const host = document.createElement('div');
    document.body.appendChild(host);
    const desc = {
        id: 'advanced.rag-api-key',
        label: 'RAG API key',
        description: 'OpenAI embedding key.',
        kind: 'row',
        control: { type: 'secret' }
    };
    rowMod.renderRow(host, desc, { value: secret });
    const blob = domBlob(host);
    assert.equal(blob.includes(secret), false, 'initial render leaked the secret into the DOM');
    const fp = host.querySelector('[data-secret-fingerprint]');
    assert.ok(fp, 'secret row has no fingerprint');
    assert.equal((fp.textContent || '').includes(secret), false);
    const replace = host.querySelector('[data-secret-replace]');
    assert.ok(replace, 'secret row has no Replace action');
    replace.click();
    const input = host.querySelector('input');
    assert.ok(input, 'Replace did not offer an input');
    assert.equal(input.value, '', 'Replace prefilled the stored secret');
    const cancel = host.querySelector('[data-secret-cancel]');
    assert.ok(cancel, 'Replace flow has no Cancel');
    cancel.click();
    const blobAfter = domBlob(host);
    assert.equal(blobAfter.includes(secret), false,
        'Replace-flow cancel leaked the secret into the DOM');
    assert.ok(host.querySelector('[data-secret-fingerprint]'),
        'cancel did not restore the fingerprint');
});

test('toggling appearance.audio-notifications persists through applySetting', async () => {
    installDom();
    const save = await load('js/components/settings/settings-save.js');
    window.localStorage.removeItem('audioNotificationsEnabled');
    const first = await save.applySetting('appearance.audio-notifications', false);
    assert.equal(first.ok, true);
    assert.equal(window.localStorage.getItem('audioNotificationsEnabled'), 'false');
    const second = await save.applySetting('appearance.audio-notifications', true);
    assert.equal(second.ok, true);
    assert.equal(window.localStorage.getItem('audioNotificationsEnabled'), 'true');
});

test('Undo restores the prior value', async () => {
    installDom();
    const save = await load('js/components/settings/settings-save.js');
    const undo = window.SettingsUndo;
    undo.resetStack();
    window.localStorage.setItem('audioNotificationsEnabled', 'true');
    const result = await save.applySetting('appearance.audio-notifications', false);
    assert.equal(result.ok, true);
    assert.equal(window.localStorage.getItem('audioNotificationsEnabled'), 'false');
    const undone = await undo.undoLast();
    assert.equal(undone.ok, true);
    assert.equal(window.localStorage.getItem('audioNotificationsEnabled'), 'true');
});

test('Undo is suppressed on a failed write', async () => {
    installDom();
    const save = await load('js/components/settings/settings-save.js');
    const undo = window.SettingsUndo;
    undo.resetStack();
    save.setAdapter('config', async () => {
        throw new Error('boom');
    });
    const result = await save.applySetting('behaviour.terminal-tool', true);
    assert.equal(result.ok, false);
    assert.equal(undo.stackLength(), 0, 'failed write pushed an undo entry');
    save.setAdapter('config', null);
});

test('Reset on Sound & notifications restores the shipped audio default', async () => {
    // settingslift S7 (LA, 2026-09-23): the sound row moved to Sound & notifications.
    installDom();
    const save = await load('js/components/settings/settings-save.js');
    window.localStorage.setItem('audioNotificationsEnabled', 'false');
    const result = await save.resetSection('sound');
    assert.equal(result.ok, true);
    assert.equal(window.localStorage.getItem('audioNotificationsEnabled'), 'true');
});

test('Reset is omitted on a section with no resettable rows', async () => {
    installDom();
    const shell = await load('js/components/settings/settings-shell.js');
    const host = document.createElement('div');
    document.body.appendChild(host);
    shell.mount(host, {});
    const mp = host.querySelector('[data-settings-section="model-providers"]');
    // settingslift S7 (LA, 2026-09-23): Appearance rows are all Coming soon (nothing to
    // reset); the sound row, which resets, is in Sound & notifications.
    const appearance = host.querySelector('[data-settings-section="sound"]');
    assert.ok(mp && appearance);
    const mpReset = mp.querySelector('[data-reset-section]');
    const appReset = appearance.querySelector('[data-reset-section]');
    assert.equal(mpReset, null, 'Model & providers has no resettable rows; Reset should be omitted');
    assert.ok(appReset, 'Sound & notifications Reset is missing');
    const look = host.querySelector('[data-settings-section="appearance"]');
    assert.equal(look.querySelector('[data-reset-section]'), null,
        'Appearance holds only Coming soon rows; Reset should be omitted');
});

test('Ctrl+, is registered to open settings and focus search', () => {
    const src = read('js', 'components', 'shortcut-registrations.js');
    assert.match(src, /id:\s*'open-settings'/);
    assert.match(src, /key:\s*','/);
    assert.match(src, /modifiers:\s*\[\s*'ctrl'\s*\]/);
    assert.match(src, /focus:\s*'search'/);
});

test('settings-ui no longer paints the six-tab bar', () => {
    const src = read('js', 'components', 'settings-tabs', 'settings-ui.js');
    assert.equal(/data-settings-tab="models"/.test(src), false,
        'settings-ui.js still paints the Models tab; the shell owns nav now');
});
