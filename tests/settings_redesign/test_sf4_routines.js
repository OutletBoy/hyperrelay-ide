/*
 * sf-4: the settings section once labelled "Loop" is labelled "Routines".
 * The section id stays `loop` (the frozen pf3-parity inventory, the phone
 * cells and four settings suites address it by id). Every row keeps its id,
 * storage key, label and help text; the fixture was captured before the
 * change. Search keeps five words that find the section.
 *
 * Plan: docs/PLANS/done/loop-cost-and-ops/2026-09-19-sf4-retire-the-loop-settings-section-move-the-heartbeat.md
 * Run:  node --test tests/settings_redesign/test_sf4_routines.js
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');
const { pathToFileURL } = require('url');
const { installDom } = require('./dom-shim');

const ROOT = path.join(__dirname, '..', '..');
const SETTINGS = path.join(ROOT, 'js', 'components', 'settings');
const FIXTURE_PATH = path.join(__dirname, 'sf4-routines-section-rows.json');
const EVIDENCE = path.join(ROOT, 'docs', 'superpowers', 'handbacks', 'sf-4-evidence');
const SHEET = path.join(EVIDENCE, 'contact-sheet.html');

const SECTION_ID = 'loop';
const LABEL = 'Routines';
const ALIASES = ['loop', 'heartbeat', 'schedule', 'cron', 'routine'];

function load(file) {
    return import(pathToFileURL(path.join(SETTINGS, file)).href + '?t=' + Date.now());
}

function loadFixture() {
    assert.ok(fs.existsSync(FIXTURE_PATH), 'pre-rename fixture missing: ' + FIXTURE_PATH);
    return JSON.parse(fs.readFileSync(FIXTURE_PATH, 'utf8'));
}

// -- operands (each has a planted negative below) ---------------------------

function assertNoLoopSectionLabel(sections) {
    assert.ok(Array.isArray(sections) && sections.length > 0, 'no settings sections to check');
    sections.forEach((s) => {
        assert.equal(/loop/i.test(String(s.label || '')), false,
            'settings section label contains Loop: ' + s.label);
    });
}

const IDENTITY_FIELDS = [
    ['id', (r) => r.id],
    ['store', (r) => r.save && r.save.store],
    ['path', (r) => r.save && r.save.path],
    ['label', (r) => r.label],
    ['description', (r) => r.description]
];

function assertRowIdentity(liveRows, fixtureRows) {
    assert.equal(liveRows.length, fixtureRows.length,
        'row count drifted: live=' + liveRows.length + ' fixture=' + fixtureRows.length);
    fixtureRows.forEach((want, i) => {
        IDENTITY_FIELDS.forEach(([field, read]) => {
            const got = read(liveRows[i]);
            assert.equal(got, want[field],
                field + ' drifted at row ' + i + ' (' + want.id + '): live='
                + JSON.stringify(got) + ' fixture=' + JSON.stringify(want[field]));
        });
    });
}

function aliasMisses(index) {
    const misses = [];
    ALIASES.forEach((alias) => {
        const hit = index.find((h) => h.sectionId === SECTION_ID && h.haystack.indexOf(alias) !== -1);
        if (!hit) misses.push(alias);
    });
    return misses;
}

function fixtureAsLive(rows) {
    return rows.map((r) => ({ id: r.id, label: r.label, description: r.description,
        save: { store: r.store, path: r.path } }));
}

// -- 1. label ---------------------------------------------------------------

test('1. no settings section label contains Loop; section loop reads Routines', async () => {
    const reg = await load('settings-registry.js');
    const sections = reg.getSections();
    assertNoLoopSectionLabel(sections);
    const s = sections.find((x) => x.id === SECTION_ID);
    assert.ok(s, 'section id loop is missing');
    assert.equal(s.label, LABEL);
});

test('1-neg. re-introducing a Loop section label fails the check', async () => {
    const reg = await load('settings-registry.js');
    const planted = reg.getSections().map((s) => (s.id === SECTION_ID ? Object.assign({}, s, { label: 'Loop' }) : s));
    assert.throws(() => assertNoLoopSectionLabel(planted), /contains Loop/);
});

// -- 2. rows ----------------------------------------------------------------

test('2. every row id, storage key, label and help text equals the pre-change fixture', async () => {
    const fixture = loadFixture();
    assert.equal(fixture.sectionId, SECTION_ID);
    assert.equal(fixture.rows.length, 14, 'fixture was captured with 14 rows');
    const reg = await load('settings-registry.js');
    assertRowIdentity(reg.getSettingsForSection(SECTION_ID), fixture.rows);
});

test('2-neg. a changed row id, store, path, label or help text each fails', () => {
    const rows = loadFixture().rows;
    const cases = [
        ['id', (r) => { r.id = 'routines.heartbeat-enabled'; }],
        ['store', (r) => { r.save.store = 'local'; }],
        ['path', (r) => { r.save.path = 'routines.enabled'; }],
        ['label', (r) => { r.label = 'Enable Routine'; }],
        ['description', (r) => { r.description = 'Changed.'; }]
    ];
    cases.forEach(([field, mutate]) => {
        const live = fixtureAsLive(rows);
        mutate(live[0]);
        assert.throws(() => assertRowIdentity(live, rows), new RegExp(field + ' drifted'),
            'mutating ' + field + ' did not fail identity');
    });
    const dropped = fixtureAsLive(rows).slice(1);
    assert.throws(() => assertRowIdentity(dropped, rows), /row count drifted/);
});

// -- 4. search --------------------------------------------------------------

test('4. search for loop, heartbeat, schedule, cron and routine each returns the section', async () => {
    const search = await load('settings-search.js');
    const misses = [];
    ALIASES.forEach((alias) => {
        const hits = search.filterSettings(alias).filter((h) => h.sectionId === SECTION_ID);
        if (!hits.length) { misses.push(alias + ': no hit'); return; }
        if (hits[0].path.indexOf(LABEL + ' > ') !== 0) {
            misses.push(alias + ': path ' + JSON.stringify(hits[0].path));
        }
    });
    assert.deepEqual(misses, [], 'alias misses: ' + misses.join('; '));
});

test('4-neg. the real index with each alias word scrubbed from the section fails that alias', async () => {
    const reg = await load('settings-registry.js');
    const real = reg.buildSearchIndex();
    assert.deepEqual(aliasMisses(real), [], 'baseline must pass before scrubbing');
    ALIASES.forEach((alias) => {
        const scrubbed = real.map((h) => (h.sectionId === SECTION_ID
            ? Object.assign({}, h, { haystack: h.haystack.split(alias).join('#') }) : h));
        assert.deepEqual(aliasMisses(scrubbed), [alias], 'scrubbing ' + alias + ' was not caught');
    });
});

test('4-scope. the alias words are added to section loop only', async () => {
    const reg = await load('settings-registry.js');
    const other = reg.buildSearchIndex().filter((h) => h.sectionId !== SECTION_ID
        && (h.haystack.indexOf('cron') !== -1 || h.haystack.indexOf('routine') !== -1));
    assert.deepEqual(other.map((h) => h.id), [], 'aliases leaked into other sections');
});

// -- 6. render --------------------------------------------------------------

test('6a. desktop rail and section title paint Routines above the heartbeat rows', async () => {
    installDom();
    const shell = await load('settings-shell.js');
    const host = document.createElement('div');
    document.body.appendChild(host);
    shell.mount(host, {});
    const tab = host.querySelector('[data-section-id="loop"]');
    assert.ok(tab, 'desktop rail missing section id loop');
    assert.equal(tab.querySelector('.hr-settings-rail-label').textContent.trim(), LABEL);
    const section = host.querySelector('[data-settings-section="loop"]');
    assert.ok(section, 'desktop pane missing section loop');
    assert.equal(section.querySelector('.hr-settings-section-title').textContent.trim(), LABEL);
    loadFixture().rows.forEach((r) => {
        assert.ok(section.querySelector('[data-setting-id="' + r.id + '"]'),
            'row ' + r.id + ' is not painted under Routines');
    });
});

test('6b. phone Level A cell paints Routines', async () => {
    installDom();
    const phone = await load('settings-phone-sheet.js');
    const host = document.createElement('div');
    document.body.appendChild(host);
    phone.mount(host, {});
    const cell = host.querySelector('[data-settings-section="loop"]');
    assert.ok(cell, 'phone cell missing section id loop');
    assert.equal(cell.querySelector('.hr-settings-phone-cell-label').textContent.trim(), LABEL);
});

function assertContactSheet(html) {
    ['desktop-1280', 'phone-390x844'].forEach((layout) => {
        const name = 'routines--' + layout + '.png';
        assert.ok(html.indexOf(name) !== -1, 'contact sheet missing tile ' + name);
        const png = path.join(EVIDENCE, name);
        assert.ok(fs.existsSync(png), 'png missing ' + name);
        assert.ok(fs.statSync(png).size > 1000, 'png too small: ' + name);
    });
    assert.ok(html.indexOf('Routines at 1280') !== -1, 'contact sheet does not caption Routines at 1280');
    assert.ok(html.indexOf('Routines at 390x844') !== -1, 'contact sheet does not caption Routines at 390x844');
}

test('6c. contact sheet carries the section at 1280 and 390x844', () => {
    assert.ok(fs.existsSync(SHEET), 'contact sheet missing: ' + SHEET);
    assertContactSheet(fs.readFileSync(SHEET, 'utf8'));
});

test('6c-neg. a sheet with only a Loop tile fails', () => {
    const planted = '<html><body><h2>Loop</h2><img src="loop--desktop-1280.png"></body></html>';
    assert.throws(() => assertContactSheet(planted), /missing tile/);
});
