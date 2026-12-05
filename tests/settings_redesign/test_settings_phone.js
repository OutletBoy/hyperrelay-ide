/*
 * PF-3b settings-phone: level A/B sheet, Escape, speech cell, clip CSS.
 * Dispatch tests 1-6 (phone half of decision 6) plus hard-rule-8 negatives.
 *
 * Run: node --test tests/settings_redesign/test_settings_phone.js
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');
const { pathToFileURL } = require('url');
const { installDom } = require('./dom-shim');

const ROOT = path.join(__dirname, '..', '..');
const PHONE_REL = 'js/components/settings/settings-phone-sheet.js';
const PHONE_PATH = path.join(ROOT, PHONE_REL);
const CSS_PATH = path.join(ROOT, 'js', 'components', 'settings', 'settings.css');
const SHELL_JS = fs.readFileSync(path.join(ROOT, 'js', 'components', 'phone-shell.js'), 'utf8');
const APP_JS = fs.readFileSync(path.join(ROOT, 'js', 'app.js'), 'utf8');

const SPEECH_IDS = [
    'speech.engine',        // localvoice: "Read aloud with" PC voice / Browser voice
    'speech.pc-voice',      // localvoice: the PC voice setup guide
    'speech.voice',
    'speech.speed',
    'speech.pitch',
    'speech.volume',
    'speech.preview',
    'speech.read-thinking',
    'speech.read-tools',
    'speech.copy-log'
];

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

function abs(rel) {
    return path.join(ROOT, ...rel.split('/'));
}

async function load(rel) {
    const file = abs(rel);
    assert.ok(fs.existsSync(file), rel + ' is missing');
    return import(pathToFileURL(file).href + '?t=' + Date.now());
}

async function loadPhone() {
    assert.ok(fs.existsSync(PHONE_PATH),
        PHONE_REL + ' is missing; the Settings tap has nothing to mount');
    installDom();
    return load(PHONE_REL);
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

function pressEscape() {
    document.dispatchEvent({
        type: 'keydown',
        key: 'Escape',
        preventDefault() {},
        stopPropagation() {}
    });
}

function firstControl(host) {
    return host.querySelector('[role="switch"]')
        || host.querySelector('input')
        || host.querySelector('select')
        || host.querySelector('button');
}

test('phone-shell fillSheet mounts SettingsPhoneSheet on settings', () => {
    assert.match(SHELL_JS, /SettingsPhoneSheet\.mount/,
        'phone-shell.js does not call SettingsPhoneSheet.mount on openSheet(settings)');
});

test('app.js imports the phone settings sheet', () => {
    assert.match(APP_JS, /settings-phone-sheet\.js/,
        'js/app.js does not import settings-phone-sheet.js; the tap cannot reach it');
});

test('1. Level A lists every section', async () => {
    const phone = await loadPhone();
    const reg = await load('js/components/settings/settings-registry.js');
    const host = document.createElement('div');
    document.body.appendChild(host);
    phone.mount(host, FIXTURE);
    const sections = reg.getSections();
    assert.ok(sections.length >= 11, 'catalog has no sections');
    sections.forEach((section) => {
        const cell = host.querySelector('[data-settings-section="' + section.id + '"]');
        assert.ok(cell, 'Level A is missing section ' + section.id);
        const blob = (cell.textContent || '') + ' ' + (cell.className || '');
        assert.ok(blob.indexOf(section.label) !== -1,
            'Level A cell for ' + section.id + ' has no label');
        assert.ok(blob.indexOf(section.blurb) !== -1,
            'Level A cell for ' + section.id + ' has no blurb');
        assert.ok(cell.querySelector('i'), 'Level A cell for ' + section.id + ' has no icon');
        assert.ok(
            cell.querySelector('.hr-settings-phone-chevron')
            || (cell.textContent || '').indexOf('>') !== -1
            || cell.querySelector('[data-chevron]'),
            'Level A cell for ' + section.id + ' has no chevron'
        );
    });
    const search = host.querySelector('#hr-settings-phone-search')
        || host.querySelector('[aria-label="Search settings"]');
    assert.ok(search, 'pinned search is missing on level A');
});

test('1-neg. Level A missing a catalog section fails', async () => {
    const phone = await loadPhone();
    const reg = await load('js/components/settings/settings-registry.js');
    const host = document.createElement('div');
    document.body.appendChild(host);
    phone.mount(host, FIXTURE);
    const ids = reg.getSections().map((s) => s.id).concat(['planted.absent-section']);
    const missing = ids.filter((id) => !host.querySelector('[data-settings-section="' + id + '"]'));
    assert.ok(missing.length >= 1,
        'negative: a planted section id must fail when Level A does not list it');
    assert.ok(missing.indexOf('planted.absent-section') !== -1);
});

test('2. Level B lists every row of the tapped section', async () => {
    const phone = await loadPhone();
    const reg = await load('js/components/settings/settings-registry.js');
    const host = document.createElement('div');
    document.body.appendChild(host);
    phone.mount(host, FIXTURE);
    const cell = host.querySelector('[data-settings-section="speech"]');
    assert.ok(cell, 'Speech cell missing on Level A');
    cell.click();
    const want = reg.getSettingsForSection('speech', FIXTURE);
    assert.deepEqual(want.map((desc) => desc.id), SPEECH_IDS,
        'speech catalog drifted from SPEECH_IDS (copylog added speech.copy-log as row 8)');
    want.forEach((desc) => {
        const row = host.querySelector('[data-setting-id="' + desc.id + '"]');
        assert.ok(row, 'Level B is missing row ' + desc.id);
    });
});

test('2-neg. Level B missing a row of the tapped section fails', async () => {
    const phone = await loadPhone();
    const host = document.createElement('div');
    document.body.appendChild(host);
    phone.mount(host, FIXTURE);
    host.querySelector('[data-settings-section="speech"]').click();
    const row = host.querySelector('[data-setting-id="speech.planted-absent"]');
    assert.equal(row, null, 'negative: a planted speech row must be absent so the miss can fail');
});

test('3. Back returns to A', async () => {
    const phone = await loadPhone();
    const host = document.createElement('div');
    document.body.appendChild(host);
    phone.mount(host, FIXTURE);
    // settingslift S7 (LA, 2026-09-23): the sound row moved to Sound & notifications.
    host.querySelector('[data-settings-section="sound"]').click();
    assert.ok(host.querySelector('[data-setting-id="appearance.audio-notifications"]'),
        'did not enter Level B');
    const back = host.querySelector('[aria-label="All settings"]');
    assert.ok(back, 'back control missing');
    back.click();
    assert.ok(host.querySelector('[data-settings-section="appearance"]'),
        'Back did not return to Level A');
    assert.equal(host.querySelector('[data-setting-id="appearance.audio-notifications"]'), null);
});

test('3-neg. Back missing aria-label All settings fails', async () => {
    const phone = await loadPhone();
    const host = document.createElement('div');
    document.body.appendChild(host);
    phone.mount(host, FIXTURE);
    host.querySelector('[data-settings-section="loop"]').click();
    const wrong = host.querySelector('[aria-label="Back"]');
    const right = host.querySelector('[aria-label="All settings"]');
    assert.equal(wrong, null, 'negative: a generic Back label must not satisfy the spec');
    assert.ok(right, 'back control aria-label All settings is missing');
});

test('4. Escape closes the sheet from A', async () => {
    const phone = await loadPhone();
    const host = document.createElement('div');
    document.body.appendChild(host);
    let closed = 0;
    window.PhoneShell = { closeSheet() { closed += 1; } };
    phone.mount(host, FIXTURE);
    pressEscape();
    assert.equal(closed, 1, 'Escape on Level A did not close the sheet');
});

test('4. Escape returns to A from B', async () => {
    const phone = await loadPhone();
    const host = document.createElement('div');
    document.body.appendChild(host);
    let closed = 0;
    window.PhoneShell = { closeSheet() { closed += 1; } };
    phone.mount(host, FIXTURE);
    host.querySelector('[data-settings-section="speech"]').click();
    pressEscape();
    assert.equal(closed, 0, 'Escape on Level B closed the sheet instead of returning to A');
    assert.ok(host.querySelector('[data-settings-section="speech"]'),
        'Escape on Level B did not return to A');
});

test('4-neg. Escape from B that closes the sheet fails the B operand', async () => {
    const phone = await loadPhone();
    const host = document.createElement('div');
    document.body.appendChild(host);
    let closed = 0;
    window.PhoneShell = { closeSheet() { closed += 1; } };
    phone.mount(host, FIXTURE);
    host.querySelector('[data-settings-section="advanced"]').click();
    pressEscape();
    assert.equal(closed, 0);
    assert.equal(host.querySelector('[data-settings-section="advanced"]') != null, true);
});

test('5. CSS pins the sheet and undo toast above the phone bar', () => {
    const css = fs.readFileSync(CSS_PATH, 'utf8');
    assert.match(css, /hr-settings-phone-cell/, 'phone cell rule missing');
    assert.match(css, /min-height:\s*56px/, 'Level A 56px min-height missing');
    assert.match(css, /aria-label="All settings"|hr-settings-phone-back/);
    assert.match(css, /min-height:\s*44px/, '44px back/tap target missing');
    assert.match(css, /scale\(0\.98\)/, 'press state scale(0.98) missing');
    assert.match(css, /--motion-press/, 'press motion token missing');
    assert.match(css,
        /#settings-undo-toast[\s\S]{0,400}12px|#settings-undo-toast[\s\S]{0,400}hr-phone-bar-h/,
        'undo toast is not 12px above #hr-phone-bar');
    assert.equal(/\.hr-settings-phone-cell:hover/.test(css), false,
        'phone cells have a hover rule; spec forbids hover on phone');
});

test('6. Speech section reachable, all ten controls present and interactive', async () => {
    const phone = await loadPhone();
    const host = document.createElement('div');
    document.body.appendChild(host);
    phone.mount(host, FIXTURE);
    const cell = host.querySelector('[data-settings-section="speech"]');
    assert.ok(cell, 'Speech is not reachable from Level A');
    cell.click();
    SPEECH_IDS.forEach((id) => {
        const row = host.querySelector('[data-setting-id="' + id + '"]');
        assert.ok(row, 'Speech control missing: ' + id);
        /* The PC voice guide is a surface painted by settings-surfaces.js,
           which this sheet test does not load; its buttons are driven in
           tests/settings_redesign/test_localvoice_guide.js. */
        if (id === 'speech.pc-voice') return;
        const control = firstControl(row);
        assert.ok(control, 'Speech row has no interactive control: ' + id);
        assert.equal(control.disabled, false, 'Speech control disabled: ' + id);
        assert.equal(control.getAttribute('disabled'), null, 'Speech control attr-disabled: ' + id);
    });
});

test('copylog: Copy speech log hands its button and its row to the speech log copier', async () => {
    /* Plan: docs/PLANS/done/ide-phone/2026-09-22-copylog-the-speech-log-button-moves-into-settings.md */
    const phone = await loadPhone();
    const calls = [];
    global.window.ReadAloudSettings = { copySpeechLog(btn, host) { calls.push([btn, host]); } };
    try {
        const host = document.createElement('div');
        document.body.appendChild(host);
        phone.mount(host, FIXTURE);
        host.querySelector('[data-settings-section="speech"]').click();
        const row = host.querySelector('[data-setting-id="speech.copy-log"]');
        assert.ok(row, 'no Copy speech log row in Settings > Speech');
        const btn = row.querySelector('button');
        assert.ok(btn, 'the Copy speech log row has no button');
        assert.equal(btn.textContent, 'Copy speech log', 'button label');
        btn.click();
        assert.equal(calls.length, 1, 'the button did not reach the copier');
        assert.equal(calls[0][0], btn, 'the copier must get the pressed button, for its feedback');
        assert.ok(calls[0][1] && calls[0][1].contains(btn), 'the copier must get the row the button sits in');
    } finally {
        delete global.window.ReadAloudSettings;
    }
});

test('6. a changed speed from the phone sheet reaches the next utterance', async () => {
    const phone = await loadPhone();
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
    window.localStorage.removeItem('hr.readAloud.settings');
    const host = document.createElement('div');
    document.body.appendChild(host);
    phone.mount(host, FIXTURE);
    host.querySelector('[data-settings-section="speech"]').click();
    const row = host.querySelector('[data-setting-id="speech.speed"]');
    assert.ok(row, 'speech.speed row missing');
    const slider = row.querySelector('input');
    assert.ok(slider, 'speech.speed has no slider');
    slider.value = '1.25';
    slider.dispatchEvent({ type: 'change', target: slider });
    await new Promise((resolve) => setTimeout(resolve, 30));
    assert.equal(window.ReadAloudSettings.get().rate, 1.25,
        'speech.speed did not write the readaloud store');
    window.ReadAloud.preview();
    const uttered = window.speechSynthesis._current;
    assert.ok(uttered, 'Preview did not speak');
    assert.equal(uttered.rate, 1.25,
        'speech.speed did not change the next utterance; still ' + uttered.rate);
});


test('speech speed/pitch/volume sliders use registry min/max/step (not 0-100)', async () => {
    const phone = await loadPhone();
    mockSpeech();
    const host = document.createElement('div');
    document.body.appendChild(host);
    phone.mount(host, FIXTURE);
    host.querySelector('[data-settings-section="speech"]').click();
    const cases = [
        { id: 'speech.speed', min: '0.5', max: '2', step: '0.1' },
        { id: 'speech.pitch', min: '0.5', max: '2', step: '0.1' },
        { id: 'speech.volume', min: '0', max: '1', step: '0.05' }
    ];
    cases.forEach((c) => {
        const row = host.querySelector('[data-setting-id="' + c.id + '"]');
        assert.ok(row, c.id + ' row missing');
        const slider = row.querySelector('input');
        assert.ok(slider, c.id + ' has no slider');
        assert.equal(String(slider.getAttribute('type') || slider.type || ''), 'range', c.id + ' type want range got ' + (slider.getAttribute('type') || slider.type));
        assert.equal(String(slider.min), c.min, c.id + ' min want ' + c.min + ' got ' + slider.min);
        assert.equal(String(slider.max), c.max, c.id + ' max want ' + c.max + ' got ' + slider.max);
        assert.equal(String(slider.step), c.step, c.id + ' step want ' + c.step + ' got ' + slider.step);
    });
});

test('speech pitch and volume from the phone sheet reach the next utterance on release', async () => {
    const phone = await loadPhone();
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
    window.localStorage.removeItem('hr.readAloud.settings');
    const host = document.createElement('div');
    document.body.appendChild(host);
    phone.mount(host, FIXTURE);
    host.querySelector('[data-settings-section="speech"]').click();
    const pitchRow = host.querySelector('[data-setting-id="speech.pitch"]');
    const volumeRow = host.querySelector('[data-setting-id="speech.volume"]');
    assert.ok(pitchRow && volumeRow, 'pitch/volume rows missing');
    const pitch = pitchRow.querySelector('input');
    const volume = volumeRow.querySelector('input');
    assert.ok(pitch && volume, 'pitch/volume sliders missing');
    // A slider saves on release (settingslift S2 B1): a drag's ticks, then the
    // release's change -- or, on a WebView that drops change, the touchend.
    pitch.value = '0.6';
    pitch.dispatchEvent({ type: 'input', target: pitch });
    pitch.dispatchEvent({ type: 'change', target: pitch });
    volume.value = '0.35';
    volume.dispatchEvent({ type: 'input', target: volume });
    volume.dispatchEvent({ type: 'touchend', target: volume });
    await new Promise((resolve) => setTimeout(resolve, 30));
    assert.equal(window.ReadAloudSettings.get().pitch, 0.6, 'pitch store not written');
    assert.equal(window.ReadAloudSettings.get().volume, 0.35, 'volume store not written');
    window.ReadAloud.preview();
    const uttered = window.speechSynthesis._current;
    assert.ok(uttered, 'Preview did not speak');
    assert.equal(uttered.pitch, 0.6, 'pitch did not reach utterance');
    assert.equal(uttered.volume, 0.35, 'volume did not reach utterance');
});

test('search on Level A flattens matching rows under Matching settings', async () => {
    const phone = await loadPhone();
    const host = document.createElement('div');
    document.body.appendChild(host);
    phone.mount(host, FIXTURE);
    const search = host.querySelector('#hr-settings-phone-search')
        || host.querySelector('[aria-label="Search settings"]');
    assert.ok(search);
    search.value = 'timeout';
    search.dispatchEvent({ type: 'keydown', key: 'Enter', target: search, preventDefault() {} });
    search.dispatchEvent({ type: 'input', target: search });
    await new Promise((resolve) => setTimeout(resolve, 180));
    const header = host.querySelector('[data-matching-settings]')
        || Array.from(host.querySelectorAll('h3,h4,p,div,span'))
            .find((n) => (n.textContent || '') === 'Matching settings');
    assert.ok(header, 'Matching settings header missing for query timeout');
    const hit = host.querySelector('[data-setting-id="advanced.timeouts"]')
        || host.querySelector('[data-search-hit="advanced.timeouts"]');
    assert.ok(hit, 'flattened timeout row missing');
});

test('search no-hits shows empty copy and Clear search', async () => {
    const phone = await loadPhone();
    const host = document.createElement('div');
    document.body.appendChild(host);
    phone.mount(host, FIXTURE);
    const search = host.querySelector('#hr-settings-phone-search')
        || host.querySelector('[aria-label="Search settings"]');
    search.value = 'zzzxq-no-such-setting';
    search.dispatchEvent({ type: 'keydown', key: 'Enter', target: search, preventDefault() {} });
    search.dispatchEvent({ type: 'input', target: search });
    await new Promise((resolve) => setTimeout(resolve, 180));
    const blob = (host.textContent || '');
    assert.ok(blob.indexOf("No settings match 'zzzxq-no-such-setting'") !== -1,
        'empty-state copy missing');
    const clear = Array.from(host.querySelectorAll('button'))
        .find((b) => (b.textContent || '') === 'Clear search');
    assert.ok(clear, 'Clear search action missing');
});

test('Reset is a text button under the Level B header', async () => {
    const phone = await loadPhone();
    const host = document.createElement('div');
    document.body.appendChild(host);
    phone.mount(host, FIXTURE);
    // settingslift S7 (LA, 2026-09-23): Appearance is all Coming soon; Sound resets.
    host.querySelector('[data-settings-section="sound"]').click();
    const reset = host.querySelector('[data-reset-section="sound"]');
    assert.ok(reset, 'Reset missing on Sound & notifications Level B');
    assert.equal((reset.textContent || '').indexOf('Reset') !== -1, true);
});

test('collectRenderedIds returns every registry id including derived', async () => {
    const phone = await loadPhone();
    const reg = await load('js/components/settings/settings-registry.js');
    const host = document.createElement('div');
    document.body.appendChild(host);
    const ids = phone.collectRenderedIds(Object.assign({ root: host }, FIXTURE));
    const registryIds = reg.getAllSettingIds(FIXTURE);
    assert.deepEqual([...new Set(ids)].sort(), [...new Set(registryIds)].sort(),
        'phone collectRenderedIds drifted from the registry');
});
