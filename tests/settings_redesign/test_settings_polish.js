/*
 * PF-3b settings-polish: decision 3 row anatomy, 8px scale, framed
 * surfaces, empty next-action, search path regression, contact sheet.
 *
 * Run: node --test tests/settings_redesign/test_settings_polish.js
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');
const { pathToFileURL } = require('url');
const { installDom } = require('./dom-shim');

const ROOT = path.join(__dirname, '..', '..');
const CSS_PATH = path.join(ROOT, 'js', 'components', 'settings', 'settings.css');
const EVIDENCE = path.join(ROOT, 'docs', 'superpowers', 'handbacks',
    'settings-polish-evidence');
const SHEET = path.join(EVIDENCE, 'contact-sheet.html');

const SPOT_SECTIONS = [
    'appearance',
    'speech',
    'behaviour',
    'model-providers',
    'advanced'
];

const SECTION_IDS = [
    'model-providers',
    'behaviour',
    'chat-history',
    'compaction',
    'speech',
    'appearance',
    'loop',
    'integrations',
    'agent-identity',
    'usage-cost',
    'advanced'
];

const LONG_HELP = 'This help is deliberately longer than one line so the More '
    + 'disclosure has something to fold. A second sentence stays hidden until More.';
const SHORT_HELP = 'One short line.';

function abs(rel) {
    return path.join(ROOT, ...rel.split('/'));
}

async function load(rel) {
    const file = abs(rel);
    assert.ok(fs.existsSync(file), rel + ' is missing');
    return import(pathToFileURL(file).href + '?t=' + Date.now());
}

function textOf(node) {
    if (!node) return '';
    if (node.nodeType === 3) return node.textContent || node.data || '';
    let s = node.textContent || '';
    (node.children || []).forEach((c) => { s += textOf(c); });
    return s;
}

function assertRowAnatomy(row, id) {
    assert.ok(row, 'row missing: ' + id);
    const label = row.querySelector('.hr-setting-label');
    assert.ok(label, 'label missing on ' + id);
    assert.ok(String(label.textContent || '').trim().length > 0,
        'label is empty on ' + id);
    const help = row.querySelector('.hr-setting-help');
    assert.ok(help, 'one-line help missing on ' + id);
    const control = row.querySelector('.hr-setting-control');
    assert.ok(control, 'control missing on ' + id);
}

function assertFramedEditor(root) {
    const editors = [];
    function walk(n) {
        if (!n || n.nodeType === 3 || typeof n.getAttribute !== 'function') return;
        const tag = n.tagName;
        const cls = n.className || '';
        if (tag === 'TEXTAREA') editors.push(n);
        if (tag === 'PRE' && /json/i.test(cls + ' ' + (n.textContent || ''))) {
            editors.push(n);
        }
        (n.children || []).forEach(walk);
    }
    walk(root);
    editors.forEach((ed) => {
        let p = ed.parentNode;
        let card = null;
        while (p) {
            const cls = ' ' + (p.className || '') + ' ';
            if (cls.indexOf(' hr-settings-surface-card ') !== -1) {
                card = p;
                break;
            }
            p = p.parentNode;
        }
        assert.ok(card, 'raw textarea/JSON has no framed card');
        assert.ok(card.querySelector('.hr-settings-surface-card-title'),
            'framed card has no title');
        assert.ok(card.querySelector('[data-surface-save]'),
            'framed card has no Save');
        assert.ok(card.querySelector('[data-surface-revert]'),
            'framed card has no Revert');
    });
}

function assertEmptyHasNext(root) {
    const next = root.querySelector('[data-empty-next]');
    assert.ok(next, 'empty state has no next-action line');
    assert.ok(String(next.textContent || '').trim().length > 0,
        'next-action line is blank');
}

function assertEightPxToken(css) {
    const m = String(css).match(/--hr-settings-space:\s*(\d+)px/);
    assert.ok(m, '8px space token missing');
    assert.equal(m[1], '8', 'space token is not 8px; got ' + m[1]);
}

test('spot-check: appearance / speech / behaviour / model-providers / advanced '
    + 'rows use label, one-line help, control', async () => {
    installDom();
    const shell = await load('js/components/settings/settings-shell.js');
    const host = document.createElement('div');
    document.body.appendChild(host);
    shell.mount(host, {});
    SPOT_SECTIONS.forEach((sid) => {
        const pane = host.querySelector('[data-settings-section="' + sid + '"]');
        assert.ok(pane, 'section pane missing: ' + sid);
        const intro = pane.querySelector('.hr-settings-section-blurb');
        assert.ok(intro, 'section intro line missing: ' + sid);
        assert.ok(String(intro.textContent || '').trim().length > 0,
            'section intro is blank: ' + sid);
        const groups = pane.querySelectorAll('[data-settings-group]');
        assert.ok(groups.length > 0, 'no group headers in ' + sid);
        for (let i = 0; i < groups.length; i++) {
            const blurb = groups[i].querySelector('.hr-settings-group-blurb');
            assert.ok(blurb, 'group header missing blurb in ' + sid
                + ' group=' + groups[i].getAttribute('data-settings-group'));
        }
        // A bare surface (sf-1c roster, sf-2 Tailscale guide) is named by its
        // group heading and carries no row label by design.
        const rows = Array.from(pane.querySelectorAll('[data-setting-id]'))
            .filter((r) => r.getAttribute('data-setting-bare') !== '1');
        assert.ok(rows.length > 0, 'no rows in ' + sid);
        const sample = Math.min(rows.length, 3);
        for (let i = 0; i < sample; i++) {
            assertRowAnatomy(rows[i], rows[i].getAttribute('data-setting-id'));
        }
    });
});

test('negative: a row without one-line help fails the help operand', async () => {
    installDom();
    const host = document.createElement('div');
    host.className = 'hr-setting-row';
    host.setAttribute('data-setting-id', 'planted.no-help');
    const label = document.createElement('div');
    label.className = 'hr-setting-label';
    label.textContent = 'Planted';
    host.appendChild(label);
    const control = document.createElement('div');
    control.className = 'hr-setting-control';
    host.appendChild(control);
    assert.throws(() => assertRowAnatomy(host, 'planted.no-help'), /one-line help/);
});

test('negative: a row without a control fails the control operand', async () => {
    installDom();
    const host = document.createElement('div');
    host.className = 'hr-setting-row';
    host.setAttribute('data-setting-id', 'planted.no-control');
    const label = document.createElement('div');
    label.className = 'hr-setting-label';
    label.textContent = 'Planted';
    host.appendChild(label);
    const help = document.createElement('div');
    help.className = 'hr-setting-help';
    help.textContent = SHORT_HELP;
    host.appendChild(help);
    assert.throws(() => assertRowAnatomy(host, 'planted.no-control'), /control missing/);
});

test('negative: a row without a label fails the label operand', async () => {
    installDom();
    const host = document.createElement('div');
    host.className = 'hr-setting-row';
    host.setAttribute('data-setting-id', 'planted.no-label');
    const help = document.createElement('div');
    help.className = 'hr-setting-help';
    help.textContent = SHORT_HELP;
    host.appendChild(help);
    const control = document.createElement('div');
    control.className = 'hr-setting-control';
    host.appendChild(control);
    assert.throws(() => assertRowAnatomy(host, 'planted.no-label'), /label missing/);
});

test('long help folds under a More disclosure; short help has none', async () => {
    installDom();
    const rowMod = await load('js/components/settings/settings-row.js');
    const longHost = document.createElement('div');
    document.body.appendChild(longHost);
    rowMod.renderRow(longHost, {
        id: 'planted.long-help',
        label: 'Long help row',
        description: LONG_HELP,
        kind: 'row',
        control: { type: 'toggle' }
    }, { value: false });
    const more = longHost.querySelector('[data-setting-more]')
        || Array.from(longHost.querySelectorAll('button'))
            .find((b) => (b.textContent || '') === 'More');
    assert.ok(more, 'long help has no More disclosure');
    const extra = longHost.querySelector('.hr-setting-more-body');
    assert.ok(extra, 'More disclosure has no folded body');
    assert.equal(extra.style.display, 'none',
        'long help body is visible before More');
    more.click();
    assert.equal(extra.style.display === 'none', false,
        'More did not reveal the folded help');

    const shortHost = document.createElement('div');
    document.body.appendChild(shortHost);
    rowMod.renderRow(shortHost, {
        id: 'planted.short-help',
        label: 'Short help row',
        description: SHORT_HELP,
        kind: 'row',
        control: { type: 'toggle' }
    }, { value: false });
    const shortMore = shortHost.querySelector('[data-setting-more]')
        || Array.from(shortHost.querySelectorAll('button'))
            .find((b) => (b.textContent || '') === 'More');
    assert.ok(!shortMore, 'short help should not grow a More disclosure');
});

test('negative: long help without More fails the disclosure operand', async () => {
    installDom();
    const host = document.createElement('div');
    const help = document.createElement('div');
    help.className = 'hr-setting-help';
    help.textContent = LONG_HELP.slice(0, 40);
    host.appendChild(help);
    const more = host.querySelector('[data-setting-more]');
    assert.equal(more, null);
    assert.throws(() => {
        assert.ok(more, 'long help has no More disclosure');
    }, /More disclosure/);
});

test('phone Level B spot-check uses the same row anatomy', async () => {
    installDom();
    const phone = await load('js/components/settings/settings-phone-sheet.js');
    const host = document.createElement('div');
    document.body.appendChild(host);
    phone.mount(host, {});
    // settingslift S7 (LA, 2026-09-23): the sound row moved to Sound & notifications.
    const cell = host.querySelector('[data-settings-section="sound"]');
    assert.ok(cell, 'Sound & notifications cell missing on Level A');
    cell.click();
    const row = host.querySelector('[data-setting-id="appearance.audio-notifications"]');
    assertRowAnatomy(row, 'appearance.audio-notifications');
    const intro = host.querySelector('.hr-settings-section-blurb')
        || host.querySelector('[data-section-intro]');
    assert.ok(intro, 'phone Level B is missing the section intro line');
});

// settingslift S2: the row rule moved to settings-row.css and uses the
// Settings spacing ramp (settings-tokens.css --set-space-*), per spec Revision 2.
test('row padding uses the Settings space tokens', () => {
    const css = fs.readFileSync(CSS_PATH, 'utf8');
    assertEightPxToken(css);
    const rowCss = fs.readFileSync(path.join(path.dirname(CSS_PATH), 'settings-row.css'), 'utf8');
    const rowBlock = rowCss.match(/\n\.hr-setting-row\s*\{[^}]+\}/);
    assert.ok(rowBlock, '.hr-setting-row rule missing');
    assert.match(rowBlock[0], /padding:\s*var\(--set-space-\d\)\s+var\(--set-space-\d\)/,
        'row padding is not the Settings space tokens');
    assert.equal(/padding:\s*\d+px/.test(rowBlock[0]), false,
        'row still uses a one-off px padding');
});

test('negative: a 4px space token fails the 8px operand', () => {
    assert.throws(() => assertEightPxToken('--hr-settings-space: 4px;'), /not 8px/);
});

test('surface hosts sit in a framed card with title and Save/Revert', async () => {
    installDom();
    const shell = await load('js/components/settings/settings-shell.js');
    const host = document.createElement('div');
    document.body.appendChild(host);
    shell.mount(host, {});
    // sf-1c: the roster is bare (each action saves itself); settingslift S4:
    // so is API keys (no Save bar). Project rules is a framed surface.
    const panel = host.querySelector('[data-panel-id="behaviour.rules"]');
    assert.ok(panel, 'rules surface host missing');
    const ta = document.createElement('textarea');
    ta.value = '{"raw":true}';
    panel.appendChild(ta);
    assertFramedEditor(host);
    let p = panel.parentNode;
    let card = null;
    while (p) {
        if ((' ' + (p.className || '') + ' ').indexOf(' hr-settings-surface-card ') !== -1) {
            card = p;
            break;
        }
        p = p.parentNode;
    }
    assert.ok(card, 'rules surface is not inside a framed card');
    const title = card.querySelector('.hr-settings-surface-card-title');
    assert.ok(title, 'surface card has no title');
    assert.ok(String(title.textContent || '').trim().length > 0,
        'surface card title is blank');
});

test('negative: a raw textarea without a card fails the frame operand', () => {
    installDom();
    const pane = document.createElement('div');
    const ta = document.createElement('textarea');
    ta.value = '{"raw":true}';
    pane.appendChild(ta);
    assert.throws(() => assertFramedEditor(pane), /no framed card/);
});

test('negative: a card without Save fails that operand', () => {
    installDom();
    const card = document.createElement('div');
    card.className = 'hr-settings-surface-card';
    const title = document.createElement('h5');
    title.className = 'hr-settings-surface-card-title';
    title.textContent = 'Planted';
    card.appendChild(title);
    const revert = document.createElement('button');
    revert.setAttribute('data-surface-revert', '1');
    card.appendChild(revert);
    const ta = document.createElement('textarea');
    card.appendChild(ta);
    assert.throws(() => assertFramedEditor(card), /no Save/);
});

test('negative: a card without Revert fails that operand', () => {
    installDom();
    const card = document.createElement('div');
    card.className = 'hr-settings-surface-card';
    const title = document.createElement('h5');
    title.className = 'hr-settings-surface-card-title';
    title.textContent = 'Planted';
    card.appendChild(title);
    const save = document.createElement('button');
    save.setAttribute('data-surface-save', '1');
    card.appendChild(save);
    const ta = document.createElement('textarea');
    card.appendChild(ta);
    assert.throws(() => assertFramedEditor(card), /no Revert/);
});

test('search empty state names the next action', async () => {
    installDom();
    const shell = await load('js/components/settings/settings-shell.js');
    const host = document.createElement('div');
    document.body.appendChild(host);
    shell.mount(host, {});
    const search = host.querySelector('#settings-search');
    search.value = 'zzzxq-no-such-setting';
    search.dispatchEvent({ type: 'input', target: search });
    const emptyEl = host.querySelector('#settings-search-empty');
    assert.ok(emptyEl, 'search empty state missing');
    assertEmptyHasNext(emptyEl);
    const blob = textOf(emptyEl);
    assert.ok(blob.indexOf('Clear search') !== -1
        || blob.toLowerCase().indexOf('clear') !== -1,
        'search empty state has no Clear search action');
});

test('phone search empty state names the next action', async () => {
    installDom();
    const phone = await load('js/components/settings/settings-phone-sheet.js');
    const host = document.createElement('div');
    document.body.appendChild(host);
    phone.mount(host, {});
    const search = host.querySelector('#hr-settings-phone-search');
    search.value = 'zzzxq-no-such-setting';
    search.dispatchEvent({ type: 'keydown', key: 'Enter', target: search,
        preventDefault() {} });
    assertEmptyHasNext(host);
});

test('negative: an empty state without a next-action line fails', () => {
    installDom();
    const emptyEl = document.createElement('div');
    const p = document.createElement('p');
    p.textContent = 'Nothing here.';
    emptyEl.appendChild(p);
    assert.throws(() => assertEmptyHasNext(emptyEl), /next-action/);
});

test('empty surface panel still says what to do next', async () => {
    installDom();
    const shell = await load('js/components/settings/settings-shell.js');
    const host = document.createElement('div');
    document.body.appendChild(host);
    shell.mount(host, {});
    const panel = host.querySelector('[data-panel-id="model-providers.api-keys"]');
    assert.ok(panel, 'api-keys surface host missing');
    if (!panel.querySelector('[data-empty-next]')) {
        assertEmptyHasNext(panel);
    } else {
        assertEmptyHasNext(panel);
    }
});

test('search still returns Section > Group > Row', async () => {
    const search = await load('js/components/settings/settings-search.js');
    const hits = search.filterSettings('Sound on');
    const audio = hits.find((h) => h.id === 'appearance.audio-notifications');
    assert.ok(audio, 'label query missed appearance.audio-notifications');
    // settingslift S7 (LA, 2026-09-23): the sound row moved to Sound & notifications.
    assert.equal(audio.path, 'Sound & notifications > Sounds > Play a sound when a reply is ready',
        'search path is not Section > Group > Row; got ' + JSON.stringify(audio.path));
});

// settingslift S1 (spec C12, Revision 2): the desktop hit's place is the
// breadcrumb on its group (Section > Group, with the section icon) above the
// row, whose own label names the row; the per-row path line became the
// "Found by:" line that says which words found it.
test('desktop search results paint the Section > Group breadcrumb and Found by', async () => {
    installDom();
    const shell = await load('js/components/settings/settings-shell.js');
    const host = document.createElement('div');
    document.body.appendChild(host);
    shell.mount(host, {});
    const search = host.querySelector('#settings-search');
    search.value = 'Sound on';
    search.dispatchEvent({ type: 'input', target: search });
    const row = host.querySelector('[data-setting-id="appearance.audio-notifications"]');
    assert.ok(row && row.style.display !== 'none', 'audio row hidden after search');
    const group = row.closest('[data-settings-group]');
    const crumb = group && group.querySelector('.hr-settings-search-crumb');
    assert.ok(crumb, 'desktop search hit has no Section > Group breadcrumb');
    // settingslift S7 (LA, 2026-09-23): the sound row moved and says what it does.
    assert.equal(crumb.textContent, 'Sound & notifications > Sounds');
    assert.equal(row.querySelector('.hr-setting-label').textContent, 'Play a sound when a reply is ready');
    const found = row.querySelector('.hr-setting-found-by');
    assert.ok(found && found.textContent.indexOf('Found by: ') === 0, 'no Found by line');
    assert.equal(found.querySelector('mark').textContent, 'Sound on');
});

test('phone search hits still show Section > Group > Row', async () => {
    installDom();
    const phone = await load('js/components/settings/settings-phone-sheet.js');
    const host = document.createElement('div');
    document.body.appendChild(host);
    phone.mount(host, {});
    const search = host.querySelector('#hr-settings-phone-search');
    search.value = 'Sound on';
    search.dispatchEvent({ type: 'keydown', key: 'Enter', target: search,
        preventDefault() {} });
    const hit = host.querySelector('[data-search-hit="appearance.audio-notifications"]')
        || host.querySelector('[data-setting-id="appearance.audio-notifications"]');
    assert.ok(hit, 'phone search missed appearance.audio-notifications');
    const pathEl = hit.querySelector('.hr-settings-phone-hit-path');
    assert.ok(pathEl, 'phone search hit has no path');
    assert.equal(pathEl.textContent, 'Sound & notifications > Sounds > Play a sound when a reply is ready');  // S7: moved
});

test('contact sheet exists with one tile per section per layout', () => {
    assert.ok(fs.existsSync(SHEET),
        'contact sheet missing: ' + SHEET);
    const html = fs.readFileSync(SHEET, 'utf8');
    SECTION_IDS.forEach((sid) => {
        ['desktop-1280', 'phone-390x844'].forEach((layout) => {
            const name = sid + '--' + layout + '.png';
            assert.ok(html.indexOf(name) !== -1,
                'contact sheet missing tile ' + name);
            const png = path.join(EVIDENCE, name);
            assert.ok(fs.existsSync(png), 'png missing ' + name);
            assert.ok(fs.statSync(png).size > 100, 'png is empty: ' + name);
        });
    });
});

test('negative: a missing section tile fails the contact-sheet operand', () => {
    const planted = '<html><body></body></html>';
    assert.throws(() => {
        SECTION_IDS.forEach((sid) => {
            const name = sid + '--desktop-1280.png';
            assert.ok(planted.indexOf(name) !== -1,
                'contact sheet missing tile ' + name);
        });
    }, /missing tile/);
});

// ---------------------------------------------------------------------------
// settingslift S2 addendum 3: the panel card's own Save and Revert never claim
// a result the panel did not report. The inner Save is async; its own message
// (or its own error) is the truth, so the chrome shows no toast of its own.

function framedPanel(shelf, innerButtons) {
    const row = document.createElement('div');
    const body = document.createElement('div');
    const clicks = [];
    innerButtons.forEach((label) => {
        const b = document.createElement('button');
        b.textContent = label;
        b.addEventListener('click', () => { clicks.push(label); });
        body.appendChild(b);
    });
    document.body.appendChild(row);
    shelf.wrapSurfaceCard(row, { id: 'planted.panel', label: 'Planted panel' }, body);
    return { row, clicks };
}

function toastText() {
    const t = document.getElementById('settings-undo-toast');
    return t ? textOf(t) : null;
}

test('a3: the panel Save clicks the inner Save and shows no toast of its own', async () => {
    installDom();
    const shelf = await load('js/components/settings/settings-shelf.js');
    const { row, clicks } = framedPanel(shelf, ['Save Rules']);
    row.querySelector('[data-surface-save]').click();
    assert.deepEqual(clicks, ['Save Rules'], 'the inner Save was not clicked');
    assert.equal(toastText(), null, 'the card toasted before the panel reported: ' + toastText());
});

test('a3: a panel with no inner Save still says so, with no Undo offered', async () => {
    installDom();
    const shelf = await load('js/components/settings/settings-shelf.js');
    const { row } = framedPanel(shelf, []);
    row.querySelector('[data-surface-save]').click();
    const t = document.getElementById('settings-undo-toast');
    assert.ok(t, 'no word at all for a panel with nothing to save');
    assert.ok(textOf(t).indexOf('Nothing to save on this panel.') !== -1, textOf(t));
    assert.equal(t.querySelector('.hr-settings-undo-btn'), null,
        'an Undo beside "Nothing to save" would undo some other setting');
});

test('a3: the panel Revert clicks the inner Cancel and shows no toast of its own', async () => {
    installDom();
    const shelf = await load('js/components/settings/settings-shelf.js');
    const { row, clicks } = framedPanel(shelf, ['Cancel']);
    row.querySelector('[data-surface-revert]').click();
    assert.deepEqual(clicks, ['Cancel'], 'the inner Cancel was not clicked');
    assert.equal(toastText(), null, 'the card toasted before the panel reported: ' + toastText());
});
