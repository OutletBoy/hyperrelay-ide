/*
 * sf-2 (PF-3c decisions 3 and 8): the legacy summarizer leaves Chat & history
 * for the Compaction Coming-later shelf; Telegram is retired (telegramretire:
 * no row, no shelf heading, no tab alias; Tailscale replaced it);
 * Integrations > Tailscale is a five-step guide with live checks (six until
 * qrstep folded 'enter the phone key' into 'open the IDE'); the chat's
 * context meter gets a Compaction shortcut.
 *
 * Run: node --test tests/settings_redesign/test_sf2_shed_and_tailscale.js
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const os = require('os');
const path = require('path');
const { pathToFileURL } = require('url');
const { installDom } = require('./dom-shim');

const ROOT = path.join(__dirname, '..', '..');
const TAIL_REL = 'js/components/settings/settings-tailscale.js';
const SHORT_REL = 'js/components/settings/settings-compaction-shortcut.js';

const SUMMARIZER_IDS = ['chat-history.summarizer-enabled', 'chat-history.summarizer'];
const TELEGRAM_IDS = [
    'advanced.telegram-bot-token',
    'advanced.telegram-enabled',
    'advanced.telegram',
    'advanced.telegram-show-thoughts',
    'advanced.telegram-show-tool-calls',
    'advanced.telegram-notification-sound',
    'advanced.telegram-auto-approve',
    'advanced.telegram-chunk-interval',
    'advanced.telegram-chunk-max'
];
const STEP_IDS = ['install', 'same-account', 'launcher', 'name', 'address'];
const COMING_LATER_COPY = 'Not finished yet. Planned for a later update.';

function abs(rel) {
    return path.join(ROOT, ...rel.split('/'));
}

async function load(rel) {
    const file = abs(rel);
    assert.ok(fs.existsSync(file), rel + ' is missing');
    return import(pathToFileURL(file).href + '?t=' + Date.now());
}

function textOf(n) {
    if (!n) return '';
    if (n.nodeType === 3) return n.textContent || n.data || '';
    let s = n.textContent || '';
    (n.children || []).forEach((c) => { s += ' ' + textOf(c); });
    return s;
}

function collectControls(root) {
    const out = [];
    (function walk(n) {
        const tag = n.tagName;
        if (tag === 'BUTTON' || tag === 'INPUT' || tag === 'SELECT' || tag === 'TEXTAREA'
            || (n.getAttribute && n.getAttribute('role') === 'switch')) {
            out.push(n);
        }
        (n.children || []).forEach(walk);
    })(root);
    return out;
}

function isDisabled(c) {
    return c.disabled === true || c.getAttribute('disabled') != null
        || c.getAttribute('aria-disabled') === 'true';
}

function ancestorInert(n) {
    let p = n;
    while (p) {
        if (p.getAttribute && p.getAttribute('inert') != null) return true;
        p = p.parentNode;
    }
    return false;
}

// Operands. Each one is also driven against a planted failure below, so a
// green run proves the check can bite, not only that it passed.
function assertNoneOf(ids, rows, where) {
    rows.forEach((row) => {
        assert.equal(ids.indexOf(row.id), -1, 'summarizer id under ' + where + ': ' + row.id);
    });
}

function assertShelfDisabled(shelf, ids) {
    assert.ok(shelf, 'Coming later shelf is missing');
    assert.ok(textOf(shelf).indexOf(COMING_LATER_COPY) !== -1, 'shelf lacks its one-line label');
    ids.forEach((id) => {
        const row = shelf.querySelector('[data-setting-id="' + id + '"]');
        assert.ok(row, id + ' is not on the shelf');
        const controls = collectControls(row);
        controls.forEach((c) => {
            assert.ok(isDisabled(c) || ancestorInert(c),
                'enabled control on the shelf in ' + id + ': '
                + (c.getAttribute('aria-label') || c.tagName));
        });
    });
}

function walkFiles(dir, out) {
    let names;
    try { names = fs.readdirSync(dir); } catch (_err) { return; }
    for (const name of names) {
        if (name === '.git' || name === 'node_modules' || name === '__pycache__') continue;
        const full = path.join(dir, name);
        let st;
        try { st = fs.lstatSync(full); } catch (_err) { continue; }
        if (st.isSymbolicLink()) continue;
        if (st.isDirectory()) walkFiles(full, out);
        else if (st.size < 64 * 1024 * 1024) out.push(full);
    }
}

function filesContaining(needle, roots) {
    const hits = [];
    let scanned = 0;
    const lower = needle.toLowerCase();
    roots.forEach((root) => {
        const files = [];
        walkFiles(root, files);
        files.forEach((file) => {
            let buf;
            try { buf = fs.readFileSync(file); } catch (_err) { return; }
            scanned += 1;
            // latin1 keeps every byte, so a UTF-16 copy is caught by the second probe.
            const text = buf.toString('latin1').toLowerCase();
            const wide = Buffer.from(lower, 'utf16le').toString('latin1');
            if (text.indexOf(lower) !== -1 || text.indexOf(wide) !== -1) hits.push(file);
        });
    });
    return { hits: hits, scanned: scanned };
}

function runtimeDir() {
    const base = process.env.LOCALAPPDATA || path.join(os.homedir(), '.local', 'state');
    return path.join(base, 'hyperrelay');
}

// tsguide-2 (D2, by ruling): steps 5 and 6 are done only once the PC has SEEN
// a phone arrive and sign in, so "every pill done" now carries phone_seen.
// phonelink (D6): step 5 is green only while the phone is OPEN now, so the
// fixture carries phone_link.open_now and step 5's green pill reads "open".
// Without it those two steps wait -- tests/settings_redesign/
// test_tsguide2_phone_arrival.js measures that half.
function onStatus(name) {
    return {
        on: true,
        locked_by_launcher: false,
        wifi_url: 'http://192.0.2.8:8765/?k=SECRETKEYVALUE',
        anywhere_url: 'http://' + name + ':8765/?k=SECRETKEYVALUE',
        tailscale: { installed: true, ready: true, name: name, address: '100.64.1.2',
            source: 'cli', name_source: 'cli' },
        phone_seen: { reached_at: Date.UTC(2026, 8, 22, 18, 40), signed_in_at: Date.UTC(2026, 8, 22, 18, 41),
            last_seen_at: Date.UTC(2026, 8, 22, 18, 42) },
        phone_link: { open_now: true, key_made_at: Date.UTC(2026, 8, 20, 12, 0),
            address_made_at: Date.UTC(2026, 8, 20, 12, 0), address_changed: false,
            signed_in_until: Date.UTC(2026, 9, 22, 18, 42) }
    };
}

function offStatus() {
    return {
        on: false,
        locked_by_launcher: false,
        wifi_url: '',
        anywhere_url: '',
        tailscale: { installed: false, ready: false, name: null, address: null,
            source: null, name_source: null }
    };
}

function pills(host) {
    const out = {};
    const steps = host.querySelectorAll('[data-tailscale-step]');
    for (let i = 0; i < steps.length; i++) {
        const pill = steps[i].querySelector('[data-tailscale-pill]');
        out[steps[i].getAttribute('data-tailscale-step')] = pill ? pill.getAttribute('data-pill') : null;
    }
    return out;
}

// ---------------------------------------------------------------- test 1

test('1. summarizer rows carry section compaction and the Coming-later group', async () => {
    const reg = await load('js/components/settings/settings-registry.js');
    SUMMARIZER_IDS.forEach((id) => {
        const d = reg.getSetting(id);
        assert.ok(d, id + ' left the registry');
        assert.equal(d.section, 'compaction', id + ' section is ' + d.section);
        assert.equal(d.group && d.group.id, reg.COMING_LATER_GROUP, id + ' is not on the shelf');
        assert.equal(d.comingLater, true, id + ' is not dimmed');
        assert.equal(d.shelfLabel, 'Legacy summarizer', id + ' shelf group is ' + d.shelfLabel);
    });
    assertNoneOf(SUMMARIZER_IDS, reg.getSettingsForSection('chat-history'), 'Chat & history');
    const kept = reg.getGroupsForSection('chat-history').filter((g) =>
        reg.getSettingsForSection('chat-history').some((s) => s.group.id === g.id)).map((g) => g.id);
    // S7 (LA, 2026-09-23): Chats keeps only what people use; memories and
    // learning moved to Agent identity.
    assert.deepEqual(kept, ['your-chats', 'tidy']);
});

test('1-neg. a summarizer id under Chat & history fails the operand', async () => {
    const reg = await load('js/components/settings/settings-registry.js');
    const planted = reg.getSettingsForSection('chat-history').concat([{ id: SUMMARIZER_IDS[0] }]);
    assert.throws(() => assertNoneOf(SUMMARIZER_IDS, planted, 'Chat & history'),
        /summarizer id under Chat & history/);
});

test('1b. desktop and phone paint the summarizer on the Compaction shelf, disabled', async () => {
    installDom();
    const shell = await load('js/components/settings/settings-shell.js');
    const host = document.createElement('div');
    document.body.appendChild(host);
    shell.mount(host, { section: 'compaction' });
    const section = host.querySelector('[data-settings-section="compaction"]');
    const shelf = section.querySelector('[data-coming-later]');
    assertShelfDisabled(shelf, SUMMARIZER_IDS);
    const head = shelf.querySelector('[data-shelf-group="Legacy summarizer"]');
    assert.ok(head, 'no Legacy summarizer heading on the desktop shelf');
    const history = host.querySelector('[data-settings-section="chat-history"]');
    SUMMARIZER_IDS.forEach((id) => {
        assert.equal(history.querySelector('[data-setting-id="' + id + '"]'), null,
            id + ' still painted under Chat & history');
    });

    installDom();
    const sheet = await load('js/components/settings/settings-phone-sheet.js');
    const phone = document.createElement('div');
    document.body.appendChild(phone);
    sheet.mount(phone);
    window.SettingsPhoneSheet.showLevelB('compaction');
    const pshelf = phone.querySelector('[data-coming-later]');
    assertShelfDisabled(pshelf, SUMMARIZER_IDS);
    assert.ok(pshelf.querySelector('[data-shelf-group="Legacy summarizer"]'),
        'no Legacy summarizer heading on the phone shelf');
    sheet.unmount();
});

test('1b-neg. an enabled control on the shelf fails the operand', () => {
    installDom();
    const shelf = document.createElement('div');
    const label = document.createElement('p');
    label.textContent = COMING_LATER_COPY;
    shelf.appendChild(label);
    const row = document.createElement('div');
    row.setAttribute('data-setting-id', SUMMARIZER_IDS[0]);
    const sw = document.createElement('button');
    sw.setAttribute('role', 'switch');
    row.appendChild(sw);
    shelf.appendChild(row);
    assert.throws(() => assertShelfDisabled(shelf, [SUMMARIZER_IDS[0]]), /enabled control on the shelf/);
});

// ---------------------------------------------------------------- test 4

test('4. Telegram is retired: no row, no shelf heading, no tab alias; the shelf keeps Plugins', async () => {
    const reg = await load('js/components/settings/settings-registry.js');
    TELEGRAM_IDS.forEach((id) => {
        assert.ok(!reg.getSetting(id), id + ' is still in the registry');
    });
    const leaked = reg.SETTINGS_REGISTRY.filter((s) => /telegram/i.test(JSON.stringify(s)));
    assert.deepEqual(leaked.map((s) => s.id), [], 'a registry row still names Telegram');
    assert.equal(reg.TAB_ALIASES.telegram, undefined, 'the old Telegram tab alias survived');
    installDom();
    const shell = await load('js/components/settings/settings-shell.js');
    const host = document.createElement('div');
    document.body.appendChild(host);
    shell.mount(host, { section: 'integrations' });
    const section = host.querySelector('[data-settings-section="integrations"]');
    const shelf = section.querySelector('[data-coming-later]');
    // POSITIVE CONTROL: the shelf still paints, with its remaining parked row.
    assertShelfDisabled(shelf, ['integrations.plugins']);
    assert.equal(shelf.querySelector('[data-shelf-group="Telegram"]'), null,
        'a Telegram heading is still on the shelf');
    assert.equal(/telegram/i.test(textOf(section)), false, 'Integrations still says Telegram');
    assert.ok(/Tailscale/.test(textOf(section)), 'Integrations lost the Tailscale guide');
    assert.equal(shelf.querySelector('details').getAttribute('open'), null,
        'the shelf should start collapsed');
});

test('4b. shelved values round-trip through the save pipeline, ids unchanged', async () => {
    installDom();
    const reg = await load('js/components/settings/settings-registry.js');
    const save = await load('js/components/settings/settings-save.js');
    const stores = { config: {} };
    const write = async (desc, value) => { stores[desc.save.store][desc.save.path] = value; };
    save.setAdapter('config', write);
    const planned = {
        'chat-history.summarizer-enabled': true
    };
    for (const id of Object.keys(planned)) {
        const res = await save.applySetting(id, planned[id]);
        assert.ok(!res || res.ok !== false, 'write refused for ' + id);
        const d = reg.getSetting(id);
        assert.equal(stores[d.save.store][d.save.path], planned[id], id + ' did not persist');
    }
    assert.equal(reg.getSetting('chat-history.summarizer-enabled').save.path, 'summarizer.enabled');
    save.setAdapter('config', null);
});

test('4c. Reset section never touches a shelved value', async () => {
    const reg = await load('js/components/settings/settings-registry.js');
    const touched = (sid, ids) => reg.getResettableSettings(sid).map((s) => s.id)
        .filter((id) => ids.indexOf(id) !== -1);
    const all = SUMMARIZER_IDS.concat(['integrations.plugins']);
    assert.deepEqual(touched('integrations', all), [], 'Reset Integrations would reset a parked value');
    assert.deepEqual(touched('compaction', all), [], 'Reset Compaction would reset the parked summarizer');
    assert.deepEqual(touched('chat-history', all), [], 'Reset Chat & history would reset the parked summarizer');
    // settingslift S2 addendum 2 (2): a Coming soon row is never reset either,
    // and every Compaction row is Coming soon until compaction runs.
    ['compaction', 'loop', 'integrations', 'chat-history'].forEach((sid) => {
        const parked = reg.getResettableSettings(sid).filter((s) => s.comingSoon || s.comingLater);
        assert.deepEqual(parked.map((s) => s.id), [], 'Reset ' + sid + ' would write a parked row');
    });
});

// ---------------------------------------------------------------- test 3

test('3. Tailscale is the first Integrations group and a bare five-step surface', async () => {
    const reg = await load('js/components/settings/settings-registry.js');
    const rows = reg.getSettingsForSection('integrations');
    assert.equal(rows[0].id, 'integrations.tailscale', 'first Integrations row is ' + rows[0].id);
    assert.equal(rows[0].group.id, 'tailscale');
    assert.equal(rows[0].kind, 'surface');
    assert.equal(rows[0].bare, true, 'the guide saves nothing and should not carry Save/Revert');
    assert.equal(typeof rows[0].render, 'function');

    installDom();
    await load(TAIL_REL);
    await load('js/components/settings/settings-surfaces.js');
    const shell = await load('js/components/settings/settings-shell.js');
    const host = document.createElement('div');
    document.body.appendChild(host);
    shell.mount(host, { section: 'integrations' });
    const row = host.querySelector('[data-setting-id="integrations.tailscale"]');
    assert.ok(row, 'Tailscale row not painted');
    assert.equal(row.querySelector('[data-surface-save]'), null, 'Tailscale guide grew a Save button');
    assert.equal(row.querySelectorAll('[data-tailscale-step]').length, 5, 'guide did not paint five steps');
});

test('3a. on + detected name: every pill reads done (step 5: open now), the name and address show, the key does not', async () => {
    installDom();
    const tail = await load(TAIL_REL);
    const host = document.createElement('div');
    tail.renderTailscaleGuide(host, onStatus('pc-one.tail1234.ts.net'));
    const p = pills(host);
    assert.deepEqual(Object.keys(p), STEP_IDS);
    STEP_IDS.forEach((id) => assert.equal(p[id], id === 'address' ? 'open' : 'done',
        'on mock pill for ' + id + ' is ' + p[id]));
    const name = host.querySelector('[data-tailscale-value="name"]');
    assert.ok(name, 'detected name not shown');
    assert.equal(name.textContent, 'pc-one.tail1234.ts.net');
    // qrstep D2: the typed address sits behind "Or type the address instead".
    host.querySelector('[data-tailscale-type-toggle]').click();
    const addr = host.querySelector('[data-tailscale-value="address"]');
    assert.equal(addr.textContent, 'http://pc-one.tail1234.ts.net:8765/');
    assert.ok(host.querySelector('[data-tailscale-copy="name"]'), 'no copy button for the name');
    assert.ok(host.querySelector('[data-tailscale-copy="address"]'), 'no copy button for the address');
    const blob = textOf(host);
    assert.equal(blob.indexOf('SECRETKEYVALUE'), -1, 'phone key rendered into Settings');
    assert.equal(blob.indexOf('?k='), -1, 'address carries the key');
    STEP_IDS.forEach((id) => {
        const step = host.querySelector('[data-tailscale-step="' + id + '"]');
        assert.ok(step.querySelector('.hr-tailscale-help'), 'step ' + id + ' has no help line');
    });
});

test('3b. mock off: pills read not yet / cannot detect and no name shows', async () => {
    installDom();
    const tail = await load(TAIL_REL);
    const host = document.createElement('div');
    tail.renderTailscaleGuide(host, offStatus());
    const p = pills(host);
    const values = STEP_IDS.map((id) => p[id]);
    values.forEach((v) => assert.ok(v === 'not-yet' || v === 'cannot-detect', 'off pill is ' + v));
    assert.equal(p.launcher, 'not-yet');
    assert.equal(p.name, 'cannot-detect');
    assert.equal(host.querySelector('[data-tailscale-value="name"]'), null, 'off mock showed a name');
    assert.equal(host.querySelector('[data-tailscale-copy]'), null, 'copy offered with nothing to copy');
});

test('3c. a refused or failed status read says cannot detect everywhere, never done', async () => {
    installDom();
    const tail = await load(TAIL_REL);
    const host = document.createElement('div');
    await tail.loadAndRender(host, async () => ({ ok: false, status: 403, json: async () => ({ ok: false }) }));
    const p = pills(host);
    STEP_IDS.forEach((id) => assert.equal(p[id], 'cannot-detect', id + ' reads ' + p[id]));
    // phoneparity (2026-09-23): the checks are read on the phone too, so the
    // failure no longer sends the person to the PC; it says what happened.
    assert.ok(textOf(host).indexOf('Could not read the checks') !== -1, 'no line saying the read failed');
    const host2 = document.createElement('div');
    await tail.loadAndRender(host2, async () => { throw new Error('offline'); });
    assert.equal(pills(host2).launcher, 'cannot-detect');
});

test('3d. Check again re-reads the live status', async () => {
    installDom();
    const tail = await load(TAIL_REL);
    const host = document.createElement('div');
    let calls = 0;
    const fetchImpl = async () => {
        calls += 1;
        const body = calls === 1 ? offStatus() : onStatus('pc-two.tail1234.ts.net');
        return { ok: true, status: 200, json: async () => body };
    };
    await tail.loadAndRender(host, fetchImpl);
    assert.equal(pills(host).launcher, 'not-yet');
    const again = host.querySelector('[data-tailscale-recheck]');
    assert.ok(again, 'no Check again button');
    await tail.recheck(host);
    assert.equal(calls, 2, 'Check again did not fetch');
    assert.equal(pills(host).launcher, 'done');
});

test('3e. the rendered name never lands in a file under the repo or the runtime dir', async () => {
    installDom();
    const tail = await load(TAIL_REL);
    const unique = 'sf2probe' + Date.now().toString(36) + Math.random().toString(36).slice(2, 8);
    const name = unique + '.tail0000.ts.net';
    const copied = [];
    // Node's navigator is a getter-only global: swap the descriptor, restore it after.
    const navDesc = Object.getOwnPropertyDescriptor(globalThis, 'navigator');
    Object.defineProperty(globalThis, 'navigator', { configurable: true, writable: true,
        value: { clipboard: { writeText: async (t) => { copied.push(t); } } } });
    const host = document.createElement('div');
    await tail.loadAndRender(host, async () => ({ ok: true, status: 200, json: async () => onStatus(name) }));
    assert.equal(host.querySelector('[data-tailscale-value="name"]').textContent, name);
    host.querySelector('[data-tailscale-copy="name"]').click();
    await new Promise((r) => setTimeout(r, 20));
    assert.deepEqual(copied, [name], 'copy did not hand the name to the clipboard');
    if (navDesc) Object.defineProperty(globalThis, 'navigator', navDesc);
    else delete globalThis.navigator;

    const roots = [ROOT, runtimeDir()];
    const found = filesContaining(unique, roots);
    assert.ok(found.scanned > 100, 'probe scanned only ' + found.scanned + ' files');
    assert.deepEqual(found.hits, [], 'rendered name written to: ' + found.hits.join(', '));

    // Positive control, same probe, same run: a planted copy is found.
    const plantDir = fs.mkdtempSync(path.join(os.tmpdir(), 'sf2-plant-'));
    try {
        fs.writeFileSync(path.join(plantDir, 'a.txt'), 'x=' + name.toUpperCase() + '\n');
        fs.writeFileSync(path.join(plantDir, 'b.bin'), Buffer.from('y=' + name, 'utf16le'));
        const control = filesContaining(unique, [plantDir]);
        assert.equal(control.hits.length, 2, 'the probe is blind: planted copies found ' + control.hits.length);
    } finally {
        fs.rmSync(plantDir, { recursive: true, force: true });
    }
});

// ---------------------------------------------------------------- test 2 (unit half)

test('2. the shortcut opens Compaction: desktop modal, phone sheet level B', async () => {
    installDom();
    const mod = await load(SHORT_REL);
    const calls = [];
    window.settingsModal = { open: (opts) => { calls.push(['modal', opts]); } };
    window.PhoneShell = { openSheet: (n) => calls.push(['sheet', n]) };
    window.SettingsPhoneSheet = { showLevelB: (s) => calls.push(['levelB', s]) };
    mod.openCompactionSettings();
    assert.deepEqual(calls, [['modal', { section: 'compaction' }]]);
    calls.length = 0;
    document.body.setAttribute('data-shell', 'phone');
    mod.openCompactionSettings();
    assert.deepEqual(calls, [['sheet', 'settings'], ['levelB', 'compaction']]);
    delete window.settingsModal;
    delete window.PhoneShell;
    delete window.SettingsPhoneSheet;
});

test('2b. index.html puts a shortcut beside both context meters and app.js binds it', () => {
    const html = fs.readFileSync(abs('index.html'), 'utf8');
    const composer = html.indexOf('id="composer-token-budget"');
    const chip = html.indexOf('id="chip-compaction-settings"');
    assert.ok(composer !== -1 && chip > composer && chip - composer < 900,
        'composer shortcut is not beside the composer meter');
    const head = html.indexOf('id="chat-head-context-meter"');
    const headBtn = html.indexOf('id="chat-head-compaction-settings"');
    assert.ok(head !== -1 && headBtn > head && headBtn - head < 900,
        'phone shortcut is not beside the chat-head meter');
    const app = fs.readFileSync(abs('js/app.js'), 'utf8');
    assert.ok(app.indexOf('settings-compaction-shortcut.js') !== -1, 'app.js does not import the shortcut');
    assert.ok(app.indexOf('settings-tailscale.js') !== -1, 'app.js does not import the Tailscale guide');
    assert.ok(/bindCompactionShortcuts\(/.test(app), 'app.js never binds the shortcut');
});

// ---------------------------------------------------------------- test 6

test('6. contact sheet covers Integrations, Chat & history, Compaction in both layouts', () => {
    const dir = abs('docs/superpowers/handbacks/sf-2-evidence');
    const sheet = path.join(dir, 'contact-sheet.html');
    assert.ok(fs.existsSync(sheet), 'contact sheet missing');
    const html = fs.readFileSync(sheet, 'utf8');
    ['integrations', 'chat-history', 'compaction'].forEach((sid) => {
        ['desktop-1280', 'phone-390x844'].forEach((layout) => {
            const png = sid + '--' + layout + '.png';
            assert.ok(html.indexOf(png) !== -1, 'tile missing: ' + png);
            assert.ok(fs.statSync(path.join(dir, png)).size > 1000, 'png empty: ' + png);
        });
    });
});
