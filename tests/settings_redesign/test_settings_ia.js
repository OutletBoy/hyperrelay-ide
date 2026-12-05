/*
 * PF-3b settings-ia: groups, Coming-later shelf, search path, speech rows.
 * Dispatch tests 1-5 (desktop / registry half of decision 6).
 *
 * Run: node --test tests/settings_redesign/test_settings_ia.js
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');
const { pathToFileURL } = require('url');
const { installDom } = require('./dom-shim');

const ROOT = path.join(__dirname, '..', '..');
const REG_PATH = path.join(ROOT, 'js', 'components', 'settings', 'settings-registry.js');
const SHELL_PATH = path.join(ROOT, 'js', 'components', 'settings', 'settings-shell.js');
const ROW_PATH = path.join(ROOT, 'js', 'components', 'settings', 'settings-row.js');
const SAVE_PATH = path.join(ROOT, 'js', 'components', 'settings', 'settings-save.js');
const SEARCH_PATH = path.join(ROOT, 'js', 'components', 'settings', 'settings-search.js');
const INV_PATH = path.join(__dirname, 'original-settings-inventory.json');

const COMING_LATER_COPY = 'Not finished yet. Planned for a later update.';

const SECTION_ORDER = [
    'model-providers',
    'behaviour',
    'chat-history',
    'compaction',
    'speech',
    'appearance',
    'sound',
    'shortcuts',
    'loop',
    'integrations',
    'agent-identity',
    'usage-cost',
    'advanced'
];

function abs(rel) {
    return path.join(ROOT, ...rel.split('/'));
}

async function load(rel) {
    const file = abs(rel);
    assert.ok(fs.existsSync(file), rel + ' is missing');
    return import(pathToFileURL(file).href + '?t=' + Date.now());
}

async function loadRegistry() {
    return import(pathToFileURL(REG_PATH).href + '?t=' + Date.now());
}

function firstControl(host) {
    return host.querySelector('[role="switch"]')
        || host.querySelector('button')
        || host.querySelector('input')
        || host.querySelector('select')
        || host.querySelector('textarea');
}

function findGroup(reg, sectionId, groupId) {
    const groups = reg.GROUPS || [];
    for (let i = 0; i < groups.length; i++) {
        if (groups[i].section === sectionId && groups[i].id === groupId) return groups[i];
    }
    return null;
}

function assertDescriptorHomed(reg, desc) {
    assert.ok(desc && desc.id, 'descriptor has no id');
    assert.ok([...reg.SECTION_IDS].includes(desc.section),
        'stray descriptor has no matching section: ' + desc.id
        + ' section=' + (desc.section || ''));
    assert.ok(desc.group && desc.group.id && desc.group.label != null
        && desc.group.order != null,
        'stray descriptor has no group (label + order): ' + desc.id);
    const group = findGroup(reg, desc.section, desc.group.id);
    assert.ok(group,
        'stray descriptor has no matching group: ' + desc.id
        + ' section=' + desc.section + ' group=' + desc.group.id);
    assert.equal(desc.group.label, group.label,
        'descriptor group label drifted from catalog: ' + desc.id);
    assert.equal(desc.group.order, group.order,
        'descriptor group order drifted from catalog: ' + desc.id);
}

function collectControls(root) {
    const out = [];
    function walk(n) {
        if (!n || n.nodeType === 3 || typeof n.getAttribute !== 'function') return;
        const tag = n.tagName;
        if (tag === 'BUTTON' || tag === 'INPUT' || tag === 'SELECT' || tag === 'TEXTAREA') {
            out.push(n);
        } else if (n.getAttribute('role') === 'switch') {
            out.push(n);
        }
        (n.children || []).forEach(walk);
    }
    walk(root);
    return out;
}

function assertComingLaterGroupDisabled(root) {
    const group = root.querySelector('[data-coming-later]');
    assert.ok(group, 'Coming later group is missing');
    const blob = (function textOf(n) {
        if (!n) return '';
        if (n.nodeType === 3) return n.textContent || n.data || '';
        let s = n.textContent || '';
        (n.children || []).forEach((c) => { s += textOf(c); });
        return s;
    })(group);
    assert.ok(blob.indexOf(COMING_LATER_COPY) !== -1,
        'Coming later group is missing the "' + COMING_LATER_COPY + '" label');
    const controls = collectControls(group);
    assert.ok(controls.length > 0, 'Coming later group has no controls to disable');
    for (let i = 0; i < controls.length; i++) {
        const c = controls[i];
        const disabled = c.disabled === true
            || c.getAttribute('disabled') != null
            || c.getAttribute('aria-disabled') === 'true';
        assert.ok(disabled,
            'enabled control inside Coming later: '
            + (c.getAttribute('aria-label') || c.getAttribute('data-setting-id') || c.tagName));
    }
}

function mockSpeech() {
    const uttered = [];
    const synth = {
        speaking: false,
        paused: false,
        _current: null,
        getVoices() { return []; },
        speak(u) {
            uttered.push(u);
            this._current = u;
            this.speaking = true;
        },
        cancel() { this.speaking = false; this._current = null; },
        addEventListener() {}
    };
    function Utterance(text) {
        this.text = text;
        this.rate = 1;
        this.pitch = 1;
        this.volume = 1;
        this.voice = null;
        this.lang = 'en';
    }
    global.window.speechSynthesis = synth;
    global.window.SpeechSynthesisUtterance = Utterance;
    return { uttered, synth };
}

test('every shipping descriptor has a live section and a live group, in order', async () => {
    const reg = await loadRegistry();
    assert.ok(Array.isArray(reg.GROUPS) && reg.GROUPS.length > 0,
        'GROUPS catalog is missing');
    assert.deepEqual([...reg.SECTION_IDS], SECTION_ORDER);
    const sections = reg.getSections();
    assert.equal(sections.length, SECTION_ORDER.length);
    const ids = sections.map((s) => s.id);
    assert.deepEqual(ids, SECTION_ORDER);
    const derived = []
        .concat(reg.deriveTimeoutSettings([{ key: 'repl', label: 'Python' }]))
        .concat(reg.deriveReviewSettings([{ group_id: 'shell', label: 'Shell' }]));
    const all = (reg.SETTINGS_REGISTRY || []).concat(derived);
    assert.ok(all.length > 40, 'registry was truncated');
    for (const desc of all) assertDescriptorHomed(reg, desc);
});

test('a stray descriptor with no matching section fails the home check', async () => {
    const reg = await loadRegistry();
    const planted = {
        id: 'planted.homeless-section',
        section: 'does-not-exist',
        group: { id: 'roster', label: 'Roster', order: 10 },
        label: 'Planted'
    };
    assert.throws(() => assertDescriptorHomed(reg, planted), /no matching section/);
});

test('a stray descriptor with no matching group fails the home check', async () => {
    const reg = await loadRegistry();
    const planted = {
        id: 'planted.homeless-group',
        section: 'appearance',
        group: { id: 'no-such-group', label: 'Ghost', order: 1 },
        label: 'Planted'
    };
    assert.throws(() => assertDescriptorHomed(reg, planted), /no matching group/);
});

test('a descriptor whose group exists only on another section fails', async () => {
    const reg = await loadRegistry();
    const planted = {
        id: 'planted.wrong-section-group',
        section: 'appearance',
        group: { id: 'roster', label: 'Roster', order: 10 },
        label: 'Planted'
    };
    assert.throws(() => assertDescriptorHomed(reg, planted), /no matching group/);
});

test('a descriptor with no group object fails the home check', async () => {
    const reg = await loadRegistry();
    const planted = {
        id: 'planted.no-group',
        section: 'appearance',
        label: 'Planted'
    };
    assert.throws(() => assertDescriptorHomed(reg, planted), /no group/);
});

test('Coming later group renders disabled with the unfinished label', async () => {
    installDom();
    const shell = await load('js/components/settings/settings-shell.js');
    const host = document.createElement('div');
    document.body.appendChild(host);
    shell.mount(host, {});
    assertComingLaterGroupDisabled(host);
    const plugins = host.querySelector('[data-setting-id="integrations.plugins"]');
    assert.ok(plugins, 'integrations.plugins is not in Coming later');
});

test('a Coming later row still round-trips its value on save/reload', async () => {
    installDom();
    const save = await load('js/components/settings/settings-save.js');
    const reg = await loadRegistry();
    const desc = reg.getSetting('integrations.plugins');
    assert.ok(desc, 'integrations.plugins missing');
    assert.equal(!!desc.comingLater, true, 'plugins is not marked comingLater');
    const next = 'persist-coming-later';
    const applied = await save.applySetting('integrations.plugins', next);
    assert.equal(applied.ok, true, 'Coming later applySetting failed');
    const rowMod = await load('js/components/settings/settings-row.js');
    const host = document.createElement('div');
    document.body.appendChild(host);
    rowMod.renderRow(host, desc, { value: save.readPrev(desc) });
    const control = firstControl(host);
    assert.ok(control, 'Coming later row has no control');
    const disabled = control.disabled === true
        || control.getAttribute('disabled') != null
        || control.getAttribute('aria-disabled') === 'true';
    assert.ok(disabled, 'Coming later control is enabled after reload');
    assert.equal(save.readPrev(desc), next,
        'Coming later value did not round-trip');
});

test('negative: an enabled control inside Coming later fails the check', () => {
    installDom();
    const host = document.createElement('div');
    const group = document.createElement('div');
    group.setAttribute('data-coming-later', '1');
    const line = document.createElement('p');
    line.textContent = COMING_LATER_COPY;
    group.appendChild(line);
    const btn = document.createElement('button');
    btn.textContent = 'On';
    group.appendChild(btn);
    host.appendChild(group);
    assert.throws(() => assertComingLaterGroupDisabled(host), /enabled control/);
});

test('negative: Coming later without the unfinished label fails the check', () => {
    installDom();
    const host = document.createElement('div');
    const group = document.createElement('div');
    group.setAttribute('data-coming-later', '1');
    const btn = document.createElement('button');
    btn.disabled = true;
    btn.setAttribute('disabled', 'true');
    group.appendChild(btn);
    host.appendChild(group);
    assert.throws(() => assertComingLaterGroupDisabled(host), /missing the/);
});

test('search returns the Section > Group > Row path', async () => {
    const search = await load('js/components/settings/settings-search.js');
    const hits = search.filterSettings('Sound on');
    const audio = hits.find((h) => h.id === 'appearance.audio-notifications');
    assert.ok(audio, 'label query missed appearance.audio-notifications');
    // settingslift S7 (LA, 2026-09-23): the sound row moved to Sound & notifications.
    assert.equal(audio.path, 'Sound & notifications > Sounds > Play a sound when a reply is ready',
        'search path is not Section > Group > Row; got ' + JSON.stringify(audio.path));
});

test('search path drops if the group segment is missing', async () => {
    const search = await load('js/components/settings/settings-search.js');
    const hits = search.filterSettings('Sound on');
    const audio = hits.find((h) => h.id === 'appearance.audio-notifications');
    assert.ok(audio);
    const parts = String(audio.path || '').split(' > ');
    assert.equal(parts.length, 3, 'path does not have three segments');
    assert.equal(parts[1], 'Sounds', 'group segment missing from path');
});

test('desktop each section renders its group headers in catalog order', async () => {
    installDom();
    const reg = await loadRegistry();
    const shell = await load('js/components/settings/settings-shell.js');
    const host = document.createElement('div');
    document.body.appendChild(host);
    shell.mount(host, {});
    for (const section of reg.getSections()) {
        const pane = host.querySelector('[data-settings-section="' + section.id + '"]');
        assert.ok(pane, 'section pane missing: ' + section.id);
        const headers = pane.querySelectorAll('[data-settings-group]');
        const painted = [];
        for (let i = 0; i < headers.length; i++) {
            painted.push(headers[i].getAttribute('data-settings-group'));
        }
        const expected = (reg.getGroupsForSection(section.id) || [])
            .filter((g) => (reg.getSettingsForSection(section.id) || [])
                .some((s) => s.group && s.group.id === g.id))
            .sort((a, b) => a.order - b.order)
            .map((g) => g.id);
        assert.deepEqual(painted, expected,
            'group headers out of order in ' + section.id
            + ' painted=' + painted.join(',')
            + ' expected=' + expected.join(','));
        assert.ok(painted.length > 0, 'section has no group headers: ' + section.id);
    }
});

test('speech rows live in the Speech section of the registry', async () => {
    const reg = await loadRegistry();
    const ids = [
        'speech.voice',
        'speech.speed',
        'speech.pitch',
        'speech.volume',
        'speech.preview',
        'speech.read-thinking',
        'speech.read-tools',
        'speech.copy-log'
    ];
    for (const id of ids) {
        const desc = reg.getSetting(id);
        assert.ok(desc, 'speech registry missing ' + id);
        assert.equal(desc.section, 'speech');
        assertDescriptorHomed(reg, desc);
    }
});

test('a speech row change reaches the next utterance', async () => {
    installDom();
    mockSpeech();
    /* rasettings-split: the settings parts load before the entry, as in index.html. */
    const settingsPartSrcs = [
        fs.readFileSync(path.join(ROOT, 'js', 'components', 'read-aloud-settings-core.js'), 'utf8'),
        fs.readFileSync(path.join(ROOT, 'js', 'components', 'read-aloud-settings-voices.js'), 'utf8'),
        fs.readFileSync(path.join(ROOT, 'js', 'components', 'read-aloud-settings-voice-wait.js'), 'utf8'),
        fs.readFileSync(path.join(ROOT, 'js', 'components', 'read-aloud-settings-picker.js'), 'utf8'),
        fs.readFileSync(path.join(ROOT, 'js', 'components', 'read-aloud-settings-diagnostics.js'), 'utf8')
    ];
    const settingsSrc = fs.readFileSync(
        path.join(ROOT, 'js', 'components', 'read-aloud-settings.js'), 'utf8');
    const controlsSrc = fs.readFileSync(
        path.join(ROOT, 'js', 'components', 'read-aloud-controls.js'), 'utf8');
    const queueSrc = fs.readFileSync(
        path.join(ROOT, 'js', 'components', 'read-aloud-queue.js'), 'utf8');
    const playerSrc = fs.readFileSync(
        path.join(ROOT, 'js', 'components', 'read-aloud.js'), 'utf8');
    for (const partSrc of settingsPartSrcs) eval(partSrc);
    eval(settingsSrc);
    /* index.html loads the engine chooser before the player (localvoice). */
    eval(fs.readFileSync(path.join(ROOT, 'js', 'components', 'read-aloud-engine.js'), 'utf8'));
    eval(controlsSrc);
    eval(queueSrc);
    eval(playerSrc);
    const save = await load('js/components/settings/settings-save.js');
    window.localStorage.removeItem('hr.readAloud.settings');
    const applied = await save.applySetting('speech.speed', 1.25);
    assert.equal(applied.ok, true, 'speech.speed applySetting failed');
    assert.equal(window.ReadAloudSettings.get().rate, 1.25,
        'speech.speed did not write the readaloud store');
    window.ReadAloud.preview();
    const uttered = window.speechSynthesis._current
        || null;
    assert.ok(uttered, 'Preview did not speak');
    assert.equal(uttered.rate, 1.25,
        'speech.speed did not change the next utterance; still ' + uttered.rate);
});

test('frozen inventory never shrinks; new group rows are additive', () => {
    const inv = JSON.parse(fs.readFileSync(INV_PATH, 'utf8'));
    assert.ok(inv.rows.length >= 351,
        'frozen inventory shrank below 351; got ' + inv.rows.length);
    // A row leaves only as 'retired' under an LA ruling (telegramretire); it
    // is never deleted, so the count above still holds. The full ruling check
    // lives in test_original_settings_coverage.js.
    const unruled = inv.rows.filter((r) => r.kind === 'retired'
        && !(r.retiredBy && /^LA /.test(String(r.retiredBy.ruling || ''))));
    assert.deepEqual(unruled.map((r) => r.id), [], 'a row was retired without the LA');
    const groupRows = inv.rows.filter((r) => String(r.id).indexOf('group:') === 0);
    assert.ok(groupRows.length >= 1,
        'oracle was not amended by adding rows for the new groups');
});
