/*
 * rasettings-split D2: the public speech-settings surface does not move.
 *
 * window.ReadAloudSettings is read by the player, the device log, and the
 * Settings rows. Splitting read-aloud-settings.js must hand every caller the
 * same object: the same names, the same types, the same function arity, the
 * same constant values, and the same alias. The list below was recorded from
 * the unsplit file (1238 lines, master after speechdiag) before any move.
 *
 * The modules are loaded from index.html's own script list, in its order, so
 * this suite proves what the page actually loads -- not a list kept here.
 *
 * Plan: docs/PLANS/done/ide-phone/2026-09-22-rasettings-split-the-speech-settings-file-is-past-the-ceiling.md
 * Run: node --test tests/test_read_aloud_settings_surface.js
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');

const { read, installDom, mockSpeech } = require('./lib_read_aloud_harness.js');

/* name -> [typeof, arity or constant value]. Recorded 2026-09-22, unsplit. */
const EXPECTED = [
    ['KEY', 'string', 'hr.readAloud.settings'],
    ['INCLUDE_KEY', 'string', 'hr.readAloud.includeThinking'],
    ['PREVIEW_SENTENCE', 'string', 'This is how the current voice will sound.'],
    ['LANG_LEVEL_NOTE', 'string', 'This device offers one voice per language. Use pitch and speed below to change how it sounds, or add voices in your phone\'s text-to-speech settings.'],
    ['get', 'function', 0],
    ['set', 'function', 1],
    ['voices', 'function', 0],
    ['voicesGrouped', 'function', 0],
    ['medianVoicesPerLanguage', 'function', 1],
    ['pageLanguageVoiceCount', 'function', 2],
    ['voicesForPageLanguage', 'function', 2],
    ['languagePrefixes', 'function', 1],
    ['isLanguageLevelDevice', 'function', 1],
    ['voiceDisplayName', 'function', 1],
    ['displayVoiceName', 'function', 1],
    ['defaultVoice', 'function', 0],
    ['findVoice', 'function', 1],
    ['resolveVoice', 'function', 2],
    ['setVoiceWaitConfig', 'function', 1],
    ['fillVoiceSelect', 'function', 2],
    ['populateVoiceSelect', 'function', 2],
    ['detachVoicePicker', 'function', 1],
    ['mountSettings', 'function', 0],
    ['mountModelSheet', 'function', 0],
    ['unmountModelSheet', 'function', 0],
    ['watchSettings', 'function', 0],
    ['watchModelSheet', 'function', 0],
    ['fillControls', 'function', 1],
    ['migrateStrandedVoice', 'function', 0],
    ['recordLastUtterance', 'function', 1],
    ['refreshLangWarning', 'function', 1],
    /* copylog, 2026-09-22: the one name added on purpose since the split --
       Settings > Speech > Copy speech log. */
    ['copySpeechLog', 'function', 2],
];

/* Every speech-settings script index.html loads, in page order. */
function settingsScripts() {
    const index = read('index.html');
    const re = /<script src="(js\/components\/read-aloud-settings[^"]*\.js)"><\/script>/g;
    const out = [];
    let m;
    while ((m = re.exec(index)) !== null) out.push(m[1]);
    return out;
}

function loadSettingsAsThePageDoes() {
    installDom();
    mockSpeech();
    delete global.window.ReadAloudSettings;
    const scripts = settingsScripts();
    assert.ok(scripts.length >= 1, 'index.html loads no read-aloud-settings script');
    for (const rel of scripts) eval(read(...rel.split('/')));
    return global.window.ReadAloudSettings;
}

test('D2: window.ReadAloudSettings keeps every name, type, arity and value', () => {
    const s = loadSettingsAsThePageDoes();
    assert.ok(s && typeof s === 'object', 'window.ReadAloudSettings was not published');
    const got = Object.getOwnPropertyNames(s).map((k) => {
        const t = typeof s[k];
        return [k, t, t === 'function' ? s[k].length : s[k]];
    });
    assert.deepEqual(got, EXPECTED);
    assert.equal(Object.keys(s).length, EXPECTED.length,
        'a surface property became non-enumerable');
});

test('D2: displayVoiceName is still the same function as voiceDisplayName', () => {
    const s = loadSettingsAsThePageDoes();
    assert.equal(s.displayVoiceName, s.voiceDisplayName);
});

test('D2: a second page load starts from fresh settings state', () => {
    let s = loadSettingsAsThePageDoes();
    s.set({ rate: 1.7 });
    assert.equal(s.get().rate, 1.7);
    global.window.localStorage.removeItem('hr.readAloud.settings');
    s = loadSettingsAsThePageDoes();
    assert.equal(s.get().rate, 1, 'the reloaded module kept the previous load\'s cached settings');
});

/* ---- rasettings-split D1 / D3: the split itself ---- */

const fs = require('fs');
const path = require('path');
const { ROOT } = require('./lib_read_aloud_harness.js');

/* Core first (it creates the shared namespace), the entry last (it publishes
 * window.ReadAloudSettings); every part between the splitter and controls. */
const SPLIT_ORDER = [
    'js/components/read-aloud-settings-core.js',
    'js/components/read-aloud-settings-voices.js',
    'js/components/read-aloud-settings-voice-wait.js',
    'js/components/read-aloud-settings-picker.js',
    'js/components/read-aloud-settings-diagnostics.js',
    'js/components/read-aloud-settings.js',
];

test('D1: index.html loads the settings parts in the pinned order', () => {
    assert.deepEqual(settingsScripts(), SPLIT_ORDER);
    const index = read('index.html');
    const splitAt = index.indexOf('js/components/read-aloud-split.js');
    const ctlAt = index.indexOf('js/components/read-aloud-controls.js');
    const firstAt = index.indexOf(SPLIT_ORDER[0]);
    const lastAt = index.indexOf('"' + SPLIT_ORDER[SPLIT_ORDER.length - 1] + '"');
    assert.ok(splitAt !== -1 && splitAt < firstAt, 'settings parts must load after the splitter');
    assert.ok(lastAt !== -1 && lastAt < ctlAt, 'the settings entry must load before the controls');
});

test('D1: every settings module is at most 400 lines and carries no TODO: EXTRACT', () => {
    for (const rel of SPLIT_ORDER) {
        const text = read(...rel.split('/'));
        const lines = text.split(/\r?\n/).length - (text.endsWith('\n') ? 1 : 0);
        assert.ok(lines <= 400, rel + ' is ' + lines + ' lines (cap 400)');
        assert.ok(!/TODO: EXTRACT/.test(text), rel + ' still carries a TODO: EXTRACT marker');
    }
});

/* A node suite that evals the settings entry without its parts would fail on
 * a missing namespace -- or, worse, a partial load would quietly take a
 * fallback path in the Settings rows. Every test loader that names the entry
 * names every part before it. */
test('D1: every test loader that loads the settings entry loads all its parts first', () => {
    const parts = SPLIT_ORDER.slice(0, -1).map((rel) => "'" + path.basename(rel) + "'");
    const entry = "'read-aloud-settings.js'";
    const files = [];
    (function walk(dir) {
        for (const name of fs.readdirSync(dir)) {
            const full = path.join(dir, name);
            if (fs.statSync(full).isDirectory()) walk(full);
            else if (name.endsWith('.js') && full !== __filename) files.push(full);
        }
    })(path.join(ROOT, 'tests'));
    let loaders = 0;
    for (const file of files) {
        const text = fs.readFileSync(file, 'utf8');
        let from = 0;
        let at;
        while ((at = text.indexOf(entry, from)) !== -1) {
            loaders += 1;
            const before = text.slice(from, at);
            let prev = -1;
            for (const p of parts) {
                const pAt = before.lastIndexOf(p);
                assert.ok(pAt > prev, path.relative(ROOT, file) + ' loads the settings entry without '
                    + p + ' before it, in index.html order');
                prev = pAt;
            }
            from = at + entry.length;
        }
    }
    assert.ok(loaders >= 4, 'expected at least 4 test loaders of the settings entry, found ' + loaders);
});
