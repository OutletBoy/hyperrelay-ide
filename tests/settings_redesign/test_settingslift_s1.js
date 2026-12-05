/*
 * settingslift S1 -- tokens, frame, navigation, section header, search
 * (spec docs/superpowers/audits/2026-09-22/settingslift/spec.md C1, C2, C12,
 * C16 and "Revision 2"). The browser half (the frame never changes size; the
 * phone sheet starts at the top of the screen) lives in
 * tests/test_sf2_settings_browser.py and tests/test_settings_phone.py.
 *
 * Run: node --test tests/settings_redesign/test_settingslift_s1.js
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');
const { pathToFileURL } = require('url');
const { installDom } = require('./dom-shim');

const ROOT = path.join(__dirname, '..', '..');
const TOKENS_REL = 'js/components/settings/settings-tokens.css';
const read = (rel) => fs.readFileSync(path.join(ROOT, ...rel.split('/')), 'utf8');

async function load(rel) {
    const file = path.join(ROOT, ...rel.split('/'));
    assert.ok(fs.existsSync(file), rel + ' is missing');
    return import(pathToFileURL(file).href + '?t=' + Date.now());
}

function same(a, b, msg) {
    assert.ok(a === b, msg || 'not the same element');
}

function wait(ms) {
    return new Promise((resolve) => setTimeout(resolve, ms));
}

function key(node, name, extra) {
    const evt = Object.assign({
        type: 'keydown', key: name, target: node,
        preventDefault() { evt.defaultPrevented = true; },
        stopPropagation() { evt.stopped = true; }
    }, extra || {});
    node.dispatchEvent(evt);
    return evt;
}

async function mountShell(opts) {
    installDom();
    const shell = await load('js/components/settings/settings-shell.js');
    const host = document.createElement('div');
    document.body.appendChild(host);
    shell.mount(host, opts || {});
    return host;
}

async function mountPhone() {
    installDom();
    const phone = await load('js/components/settings/settings-phone-sheet.js');
    const host = document.createElement('div');
    document.body.appendChild(host);
    phone.mount(host, {});
    return host;
}

function typeInto(search, value) {
    search.value = value;
    search.dispatchEvent({ type: 'input', target: search });
}

// ---- tokens -----------------------------------------------------------------

const REV2_TOKENS = {
    '--set-accent': '#8b5cf6',
    '--set-accent-strong': '#7c3aed',
    '--set-accent-hover': '#6d28d9',
    '--set-accent-ring': '#a78bfa',
    '--set-accent-text': '#c4b5fd'
};

function tokenBlockViolations(css) {
    // Every colour literal must sit inside the one :root block.
    const outside = css.replace(/:root\s*\{[^}]*\}/g, '');
    return (outside.match(/#[0-9a-fA-F]{3,8}\b|rgba?\(/g) || []);
}

test('S1 tokens: settings-tokens.css exists and carries the revision 2 accent ramp', () => {
    const file = path.join(ROOT, ...TOKENS_REL.split('/'));
    assert.ok(fs.existsSync(file), TOKENS_REL + ' is missing');
    const css = read(TOKENS_REL);
    Object.keys(REV2_TOKENS).forEach((name) => {
        const re = new RegExp(name + ':\\s*' + REV2_TOKENS[name] + '\\s*;', 'i');
        assert.match(css, re, name + ' is not ' + REV2_TOKENS[name]);
    });
    ['--set-frame-w', '--set-frame-h', '--set-nav-w', '--set-radius-lg', '--set-radius',
        '--set-radius-sm', '--set-pill', '--set-ctl-h', '--set-row-min-h', '--set-canvas',
        '--set-card', '--set-line', '--set-scrim', '--set-focus-ring'].forEach((name) => {
        assert.match(css, new RegExp(name + '\\s*:'), name + ' is not defined');
    });
    assert.deepEqual(tokenBlockViolations(css), [], 'colour literal outside :root');
});

test('S1 tokens negative: a hex literal outside :root is caught', () => {
    const bad = ':root { --a: #fff; }\n.x { color: #8b5cf6; }';
    assert.deepEqual(tokenBlockViolations(bad), ['#8b5cf6']);
});

test('S1 tokens: index.html links settings-tokens.css before settings.css', () => {
    const html = read('index.html');
    const t = html.indexOf('js/components/settings/settings-tokens.css');
    const s = html.indexOf('js/components/settings/settings.css');
    assert.ok(t !== -1, 'settings-tokens.css is not linked');
    assert.ok(t < s, 'settings-tokens.css must load before settings.css');
});

test('S1 tokens: violet enters Settings only through --set-accent tokens', () => {
    const css = read('js/components/settings/settings.css');
    const s1 = css.slice(css.indexOf('/* >>> settingslift S1'), css.indexOf('/* <<< settingslift S1'));
    assert.ok(s1.length > 100, 'the S1 block markers are missing in settings.css');
    assert.deepEqual((s1.match(/#[0-9a-fA-F]{3,8}\b|rgba?\(/g) || []), [],
        'the S1 block of settings.css carries a colour literal');
    const frame = read('js/components/settings/settings-frame.css');
    assert.deepEqual((frame.match(/#[0-9a-fA-F]{3,8}\b|rgba?\(/g) || []), [],
        'settings-frame.css carries a colour literal');
    assert.equal(/purple-|violet-/.test(read('js/components/settings/settings-shell.js')), false);
    assert.equal(/purple-|violet-/.test(read('js/components/settings/settings-phone-sheet.js')), false);
});

test('S1 tokens: index.html links settings-frame.css after settings.css', () => {
    const html = read('index.html');
    const s = html.indexOf('js/components/settings/settings.css');
    const f = html.indexOf('js/components/settings/settings-frame.css');
    assert.ok(f !== -1 && f > s, 'settings-frame.css is not linked after settings.css');
});

// ---- catalog: the section sentence -------------------------------------------

test('S1 catalog: every section carries one friendly sentence; blurb is its first clause', async () => {
    const cat = await load('js/components/settings/settings-catalog.js');
    assert.equal(cat.SECTIONS.length, 13);  // S7: + Sound & notifications, Keyboard shortcuts
    cat.SECTIONS.forEach((s) => {
        assert.ok(s.sentence && /\.$/.test(s.sentence), s.id + ' has no sentence');
        assert.equal(s.blurb, cat.firstClause(s.sentence), s.id + ' blurb is not derived');
    });
    const mp = cat.SECTIONS.find((s) => s.id === 'model-providers');
    assert.equal(mp.sentence,
        'Choose which AI models you chat with, and connect them with your API keys.');
    assert.equal(mp.blurb, 'Choose which AI models you chat with.');
    assert.equal(cat.firstClause('No comma here.'), 'No comma here.');
    assert.equal(cat.firstClause('Shape who it is: its voice, and more.'), 'Shape who it is.');
    assert.equal(cat.firstClause('Fine-tuning. The defaults, mostly.'), 'Fine-tuning.');
    // The LA (2026-09-23): the phone tiles are small, so each line fits one row.
    cat.SECTIONS.forEach((sec) => assert.ok(sec.blurb.length <= 44,
        sec.id + ' phone line is ' + sec.blurb.length + ' characters (max 44)'));
});

// ---- C1 frame and navigation --------------------------------------------------

test('S1 C1: the nav opens with the title and the welcome line, and every item has an icon', async () => {
    const host = await mountShell();
    const title = host.querySelector('#settings-title');
    assert.ok(title, 'the dialog title is gone');
    assert.equal(title.textContent, 'Settings');
    const hello = host.querySelector('.hr-settings-nav-hello');
    assert.ok(hello && /Changes save as you go\./.test(hello.textContent), 'nav welcome line missing');
    const tabs = host.querySelectorAll('[data-section-id]');
    assert.equal(tabs.length, 13);  // S7
    tabs.forEach((tab) => {
        const icon = tab.querySelector('i');
        assert.ok(icon && /\bri-/.test(icon.className), 'nav item without an icon: '
            + tab.getAttribute('data-section-id'));
        assert.equal(icon.getAttribute('aria-hidden'), 'true');
    });
    const foot = host.querySelector('.hr-settings-nav-foot');
    assert.ok(foot && foot.textContent === 'Every section has a Reset button.');
});

test('S1 C1: roving tabindex -- one tab stop; arrows, Home and End move it', async () => {
    const host = await mountShell();
    const tabs = host.querySelectorAll('[data-section-id]');
    const stops = tabs.filter((t) => t.getAttribute('tabindex') === '0');
    assert.equal(stops.length, 1, 'exactly one nav item is a tab stop');
    assert.equal(stops[0].getAttribute('data-section-id'), 'model-providers');
    const rail = host.querySelector('.hr-settings-rail');
    assert.equal(rail.getAttribute('aria-orientation'), 'vertical');
    key(tabs[0], 'ArrowDown');
    same(document.activeElement, tabs[1]);
    assert.equal(tabs[1].getAttribute('aria-selected'), 'true');
    assert.equal(tabs[1].getAttribute('tabindex'), '0');
    assert.equal(tabs[0].getAttribute('tabindex'), '-1');
    const pane = host.querySelector('[data-settings-section="behaviour"]');
    assert.notEqual(pane.style.display, 'none', 'ArrowDown did not show the next section');
    const lastTab = tabs[tabs.length - 1];  // S7: 13 sections
    key(tabs[1], 'End');
    same(document.activeElement, lastTab);
    key(lastTab, 'ArrowDown');
    same(document.activeElement, tabs[0], 'ArrowDown past the end wraps to the top');
    key(tabs[0], 'ArrowUp');
    same(document.activeElement, lastTab);
    key(lastTab, 'Home');
    same(document.activeElement, tabs[0]);
    key(tabs[0], 'ArrowRight');
    same(document.activeElement, host.querySelector('#settings-pane'),
        'Right does not move focus into the pane');
});

test('S1 C1: Escape clears the search first, then closes and returns focus to the opener', async () => {
    installDom();
    const gear = document.createElement('button');
    document.body.appendChild(gear);
    gear.focus();
    let closed = 0;
    window.settingsModal = { close() { closed += 1; } };
    const shell = await load('js/components/settings/settings-shell.js');
    const host = document.createElement('div');
    document.body.appendChild(host);
    shell.mount(host, {});
    const panel = host.querySelector('.hr-settings-panel');
    const search = host.querySelector('#settings-search');
    typeInto(search, 'chime');
    const first = key(panel, 'Escape');
    assert.equal(search.value, '', 'first Escape did not clear the search');
    assert.equal(closed, 0, 'first Escape closed Settings while the search had text');
    assert.ok(first.stopped, 'Escape leaked to the global shortcut (it stops a stream)');
    const terminal = host.querySelector('[data-setting-id="behaviour.terminal-tool"]');
    assert.notEqual(terminal.style.display, 'none', 'clearing did not restore the rows');
    key(panel, 'Escape');
    assert.equal(closed, 1, 'second Escape did not close Settings');
    same(document.activeElement, gear, 'focus did not return to the opener');
    delete window.settingsModal;
});

test('S1 C1: the close button closes and returns focus to the opener', async () => {
    installDom();
    const gear = document.createElement('button');
    document.body.appendChild(gear);
    gear.focus();
    let closed = 0;
    window.settingsModal = { close() { closed += 1; } };
    const shell = await load('js/components/settings/settings-shell.js');
    const host = document.createElement('div');
    document.body.appendChild(host);
    shell.mount(host, {});
    same(document.activeElement, host.querySelector('#settings-search'),
        'opening Settings did not move focus into the search');
    host.querySelector('.hr-settings-close').click();
    assert.equal(closed, 1);
    same(document.activeElement, gear);
    delete window.settingsModal;
});

test('S1 C1: Ctrl+K inside Settings focuses the search', async () => {
    const host = await mountShell();
    const panel = host.querySelector('.hr-settings-panel');
    host.querySelector('[data-section-id="speech"]').focus();
    const evt = key(panel, 'k', { ctrlKey: true });
    same(document.activeElement, host.querySelector('#settings-search'));
    assert.ok(evt.defaultPrevented && evt.stopped);
});

// ---- C2 section header --------------------------------------------------------

test('S1 C2: each section header has an icon tile, the title and the full sentence', async () => {
    const cat = await load('js/components/settings/settings-catalog.js');
    const host = await mountShell();
    cat.SECTIONS.forEach((s) => {
        const sec = host.querySelector('[data-settings-section="' + s.id + '"]');
        const tile = sec.querySelector('.hr-settings-section-icon');
        assert.ok(tile && tile.querySelector('i'), s.id + ' header has no icon tile');
        assert.equal(sec.querySelector('.hr-settings-section-title').textContent, s.label);
        assert.equal(sec.querySelector('.hr-settings-section-blurb').textContent, s.sentence);
    });
    const appearance = host.querySelector('[data-settings-section="appearance"]');
    assert.ok(appearance.querySelector('.hr-settings-zinc-note') === null,
        'the old zinc note repeats what the sentence now says');
});

// ---- C16 welcome ----------------------------------------------------------------

async function mountWithKeys(keys) {
    installDom();
    window.fetch = async (url) => {
        if (String(url).indexOf('/api/agents/keys') === 0) {
            return { ok: true, json: async () => ({ keys: keys }) };
        }
        return { ok: false, json: async () => ({}) };
    };
    const shell = await load('js/components/settings/settings-shell.js');
    const host = document.createElement('div');
    document.body.appendChild(host);
    shell.mount(host, {});
    await wait(20);
    delete window.fetch;
    return host;
}

test('S1 C16: no API key -> the welcome sits above Model & providers', async () => {
    const host = await mountWithKeys([]);
    const hello = host.querySelector('[data-settings-welcome]');
    assert.ok(hello, 'welcome missing with no keys');
    assert.equal(hello.querySelector('h3').textContent, 'Welcome to Settings');
    const items = hello.querySelectorAll('li').map((li) => li.textContent);
    assert.deepEqual(items, ['Changes save as you go', 'Every section can be reset',
        'Search finds any setting']);
    const section = host.querySelector('[data-settings-section="model-providers"]');
    same(section.children[0], hello, 'welcome is not the first thing in the section');
});

test('S1 C16: a saved key -> no welcome', async () => {
    const host = await mountWithKeys([{ provider: 'anthropic', key_preview: 'sk-ant-...4f2a' }]);
    assert.ok(host.querySelector('[data-settings-welcome]') === null, 'welcome shown with a key');
});

// ---- C12 search -----------------------------------------------------------------

test('S1 C12: the search teaches by example and shows the Ctrl K hint', async () => {
    const host = await mountShell();
    const search = host.querySelector('#settings-search');
    assert.equal(search.getAttribute('placeholder'), 'Search settings, like "voice" or "API key"');
    assert.equal(search.getAttribute('aria-label'), 'Search settings');
    const hint = host.querySelector('.hr-settings-search-kbd');
    assert.ok(hint && hint.textContent === 'Ctrl K');
    typeInto(search, 'voice');
    assert.equal(hint.textContent, 'Esc', 'the hint does not switch to Esc while typing');
});

test('S1 C12: results say how many matched, in words, and are announced', async () => {
    const host = await mountShell();
    const live = host.querySelector('#set-live');
    assert.ok(live, 'the shared live region #set-live is missing');
    assert.equal(live.getAttribute('aria-live'), 'polite');
    const search = host.querySelector('#settings-search');
    typeInto(search, 'chime');
    const summary = host.querySelector('#settings-search-summary');
    assert.ok(summary && summary.style.display !== 'none');
    assert.equal(summary.textContent, '1 setting matches \'chime\'.');
    await wait(160);
    assert.equal(live.textContent, '1 setting matches \'chime\'.');
    typeInto(search, 'voice');
    const m = /^(\d+) settings match 'voice'\.$/.exec(summary.textContent);
    assert.ok(m && Number(m[1]) > 1, 'plural count line wrong: ' + summary.textContent);
    typeInto(search, '');
    assert.equal(summary.style.display, 'none');
});

test('S1 C12: sections with no hits dim in the nav and stay clickable; counts show', async () => {
    const host = await mountShell();
    typeInto(host.querySelector('#settings-search'), 'chime');
    const hit = host.querySelector('[data-section-id="sound"]');  // S7: the chime moved
    const miss = host.querySelector('[data-section-id="behaviour"]');
    assert.notEqual(miss.style.display, 'none', 'a zero-hit section vanished from the nav');
    assert.equal(miss.getAttribute('data-search-miss'), '1');
    assert.equal(hit.getAttribute('data-search-miss'), null);
    assert.equal(hit.querySelector('.hr-settings-hit-count').textContent, '1');
    miss.click();
    assert.equal(host.querySelector('#settings-search').value, '', 'nav click did not leave search');
    assert.notEqual(host.querySelector('[data-settings-section="behaviour"]').style.display, 'none');
});

test('S1 C12: a hit found through a hidden word says what found it', async () => {
    const host = await mountShell();
    typeInto(host.querySelector('#settings-search'), 'guardrail');
    const rows = host.querySelectorAll('[data-setting-id]').filter((r) => r.style.display !== 'none');
    assert.ok(rows.length >= 1, 'guardrail found nothing');
    const found = rows[0].querySelector('.hr-setting-found-by');
    assert.ok(found, 'no Found by line on a keyword hit');
    assert.match(found.textContent, /^Found by: .*guardrail/i);
    const mark = found.querySelector('mark');
    assert.ok(mark && mark.textContent.toLowerCase() === 'guardrail', 'the matched word is not marked');
});

test('S1 C12: every visible group shows a breadcrumb while searching', async () => {
    const host = await mountShell();
    typeInto(host.querySelector('#settings-search'), 'chime');
    assert.ok(host.className.indexOf('is-searching') !== -1, 'the shell is not marked searching');
    const crumbs = host.querySelectorAll('.hr-settings-search-crumb');
    assert.ok(crumbs.length > 0, 'no breadcrumbs');
    assert.ok(crumbs.some((c) => c.textContent === 'Sound & notifications > Sounds'),  // S7
        'the Sound & notifications > Sounds breadcrumb is missing');
});

test('S1 C12: the Coming later chip keeps only parked settings', async () => {
    const host = await mountShell();
    // The chips sit with the results: search first (a broad word), then narrow.
    typeInto(host.querySelector('#settings-search'), 'e');
    const shown = () => host.querySelectorAll('[data-setting-id]').filter((r) => r.style.display !== 'none');
    assert.ok(shown().some((r) => r.getAttribute('data-parked') !== '1'),
        'control: the broad search must show live settings before the chip');
    assert.ok(shown().some((r) => r.getAttribute('data-parked') === '1'),
        'control: the broad search must show parked settings too');
    const chips = host.querySelectorAll('[data-search-chip]');
    assert.deepEqual(chips.map((c) => c.getAttribute('data-search-chip')), ['coming-later'],
        'only chips with a real filter ship (Changed and Needs a key wait for S2/S4 state)');
    const chip = chips[0];
    assert.equal(chip.getAttribute('aria-pressed'), 'false');
    chip.click();
    assert.equal(chip.getAttribute('aria-pressed'), 'true');
    const visible = shown();
    assert.ok(visible.length > 0, 'the chip hid everything');
    visible.forEach((r) => assert.equal(r.getAttribute('data-parked'), '1',
        'a live setting survived the Coming later chip: ' + r.getAttribute('data-setting-id')));
    chip.click();
    assert.equal(chip.getAttribute('aria-pressed'), 'false');
    assert.ok(shown().some((r) => r.getAttribute('data-parked') !== '1'),
        'turning the chip off did not restore the live rows');
});

// ---- phone ---------------------------------------------------------------------

test('S1 phone: level A opens with the welcome line and short section lines', async () => {
    const cat = await load('js/components/settings/settings-catalog.js');
    const host = await mountPhone();
    const intro = host.querySelector('.hr-settings-phone-intro');
    assert.ok(intro && /every section can be reset/.test(intro.textContent));
    cat.SECTIONS.forEach((s) => {
        const cell = host.querySelector('[data-settings-section="' + s.id + '"]');
        assert.equal(cell.querySelector('.hr-settings-phone-cell-blurb').textContent, s.blurb);
        assert.ok(cell.querySelector('.hr-settings-phone-cell-icon'), s.id + ' has no icon tile');
    });
});

test('S1 phone: level B shows the full sentence, and Reset sits at the bottom', async () => {
    const cat = await load('js/components/settings/settings-catalog.js');
    const host = await mountPhone();
    // settingslift S7 (LA, 2026-09-23): Appearance is all Coming soon (no Reset);
    // Sound & notifications holds a row that resets.
    host.querySelector('[data-settings-section="sound"]').click();
    const scroll = host.querySelector('[data-phone-scroll]');
    const appearance = cat.SECTIONS.find((s) => s.id === 'sound');
    assert.equal(scroll.querySelector('[data-section-intro]').textContent, appearance.sentence);
    const kids = scroll.children;
    const last = kids[kids.length - 1];
    assert.equal(last.getAttribute('data-reset-section'), 'sound',
        'Reset section is not the last thing in the section');
    const slot = host.querySelector('[data-phone-back-slot]');
    assert.ok(slot, 'the back row is missing');
    assert.ok(slot.querySelector('[data-reset-section]') === null, 'Reset is still in the back row');
});

test('S1 phone: search says how many matched', async () => {
    const host = await mountPhone();
    const search = host.querySelector('#hr-settings-phone-search');
    search.value = 'chime';
    search.dispatchEvent({ type: 'input', target: search });
    await wait(160);
    const summary = host.querySelector('.hr-settings-search-summary');
    assert.ok(summary, 'phone search has no count line');
    assert.equal(summary.textContent, '1 setting matches \'chime\'.');
});
