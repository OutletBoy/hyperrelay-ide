/*
 * localvoice -- Settings > Speech > PC voice: the setup guide (plan D4, D5,
 * D7, D10) and the "Read aloud with" switch (D1 amended).
 *
 * The guide is the real module (js/components/settings/settings-pcvoice.js),
 * painted into the settings DOM shim. The stand-ins are the server (a fetch
 * that answers like /api/localvoice and its POST routes) and, for the test
 * sentence, window.PcVoice.playTest (the player's own proof lives in
 * tests/test_localvoice_player.js).
 *
 * Plan: docs/PLANS/ide-phone/2026-09-22-localvoice-a-free-pc-voice-for-desktop-and-phone.md
 * Run: node --test tests/settings_redesign/test_localvoice_guide.js
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');
const { pathToFileURL } = require('url');
const { installDom } = require('./dom-shim');

const ROOT = path.join(__dirname, '..', '..');
const GUIDE_REL = 'js/components/settings/settings-pcvoice.js';
const STEP_IDS = ['engine', 'model', 'test-pc'];

async function load(rel) {
    const file = path.join(ROOT, ...rel.split('/'));
    assert.ok(fs.existsSync(file), rel + ' is missing');
    return import(pathToFileURL(file).href + '?t=' + Date.now() + Math.random());
}

function textOf(n) {
    if (!n) return '';
    if (n.nodeType === 3) return n.textContent || n.data || '';
    let s = n.textContent || '';
    (n.children || []).forEach((c) => { s += ' ' + textOf(c); });
    return s;
}

const JOB_IDLE = { kind: '', phase: '', done: 0, total: 0, problem: '', running: false, finished: '' };

function status(over) {
    return Object.assign({
        ok: true, device: 'pc', supported: true, unsupported_reason: '',
        engine_found: false, model_downloaded: false,
        played: { pc: '', phone: '' }, played_here: false, ready_here: false,
        phone_mode_on: false, running: false, job: JOB_IDLE,
        sizes: { engine_download: 69876543, engine_disk: 288358400, model_download: 353719767 },
        licences: [
            { what: 'The Kokoro voice model', licence: 'Apache-2.0' },
            { what: 'phonemizer (turns words into sounds)', licence: 'GPL-3.0' },
            { what: 'espeak-ng (loaded by espeakng-loader)', licence: 'GPL-3.0' },
        ],
        folder: '%LOCALAPPDATA%\\HyperRelay\\voices\\kokoro',
    }, over || {});
}

const READY = status({ engine_found: true, model_downloaded: true,
    played: { pc: '2026-09-30T08:00:00', phone: '' }, played_here: true, ready_here: true });

/* A fake server: GET answers `world.status`; POSTs are recorded and answer
 * `world.after[verb]` (a status) or the current one. */
function server(start) {
    const world = { status: start, posts: [], gets: 0, after: {} };
    world.fetch = async function (url, init) {
        const method = (init && init.method) || 'GET';
        if (method === 'GET' && url === '/api/localvoice') {
            world.gets += 1;
            return { ok: true, status: 200, json: async () => world.status };
        }
        if (method === 'POST' && url.indexOf('/api/localvoice/') === 0) {
            const verb = url.slice('/api/localvoice/'.length);
            world.posts.push(verb);
            const answer = world.after[verb];
            if (answer && answer.refuse) {
                return { ok: false, status: 409, json: async () => Object.assign({}, world.status, { ok: false, problem: answer.refuse }) };
            }
            if (answer) world.status = answer;
            return { ok: true, status: 200, json: async () => Object.assign({ ok: true, problem: '' }, world.status) };
        }
        throw new Error('unexpected ' + method + ' ' + url);
    };
    return world;
}

function pills(host) {
    const out = {};
    const steps = host.querySelectorAll('[data-pcvoice-step]');
    for (let i = 0; i < steps.length; i++) {
        const pill = steps[i].querySelector('[data-pcvoice-pill]');
        out[steps[i].getAttribute('data-pcvoice-step')] = pill ? pill.getAttribute('data-pill') : null;
    }
    return out;
}

function step(host, id) { return host.querySelector('[data-pcvoice-step="' + id + '"]'); }
function action(host, name) { return host.querySelector('[data-pcvoice-action="' + name + '"]'); }
function never() { /* the tests drive refreshes by hand */ }

async function guide(start, opts) {
    installDom();
    window.PcVoice = Object.assign({ refresh: async () => null, playTest: async () => ({ ok: true }) },
        (opts && opts.pcVoice) || {});
    const mod = await load(GUIDE_REL);
    const world = server(start);
    const host = document.createElement('div');
    document.body.appendChild(host);
    await mod.loadAndRender(host, world.fetch, { schedule: never });
    return { mod, world, host };
}

async function settle() { for (let i = 0; i < 6; i++) await new Promise((r) => setImmediate(r)); }

// ------------------------------------------------------------ registry

test('Speech opens with the PC voice group: the switch, then the guide', async () => {
    const reg = await load('js/components/settings/settings-registry.js');
    const rows = reg.getSettingsForSection('speech');
    assert.equal(rows[0].id, 'speech.engine');
    assert.equal(rows[1].id, 'speech.pc-voice');
    assert.equal(rows[0].group.id, 'pc-voice');
    assert.equal(rows[1].group.id, 'pc-voice');
    assert.equal(rows[0].control.type, 'segmented');
    assert.deepEqual(rows[0].control.options.map((o) => [o.value, o.label]),
        [['pc', 'PC voice'], ['browser', 'Browser voice']]);
    assert.deepEqual([rows[0].save.store, rows[0].save.path], ['readaloud', 'engine']);
    assert.equal(rows[0].defaultValue, '', 'no pick saved = automatic');
    assert.equal(rows[1].kind, 'surface');
    assert.equal(rows[1].bare, true, 'the guide saves nothing: no Save/Revert card');
    assert.equal(rows[2].id, 'speech.voice', 'the voice list follows');
});

// ------------------------------------------------------------ steps

test('nothing set up: every step reads Not yet, and the browser voice reads meanwhile', async () => {
    const { host } = await guide(status());
    assert.deepEqual(pills(host), { engine: 'not-yet', model: 'not-yet', 'test-pc': 'not-yet' });
    assert.match(textOf(host.querySelector('[data-pcvoice-intro]')), /this device's own voice reads/i);
    assert.equal(step(host, 'test-phone'), null, 'the phone step shows only while phone mode is on');
});

test('each download button states what and how big before acting; licences are named first', async () => {
    const { host } = await guide(status());
    const install = action(host, 'install');
    assert.match(install.textContent, /about 70 MB/);
    assert.match(textOf(step(host, 'engine')), /about 288 MB on this PC/);
    const model = action(host, 'download');
    assert.match(model.textContent, /354 MB/);
    const engineText = textOf(step(host, 'engine'));
    assert.match(engineText, /phonemizer[^]*GPL-3\.0/);
    assert.match(engineText, /espeak-ng[^]*GPL-3\.0/);
    assert.match(textOf(step(host, 'model')), /Apache-2\.0/);
    const lic = step(host, 'engine').querySelector('[data-pcvoice-licence]');
    assert.ok(lic, 'the licence line is in the step, not only behind the button');
});

test('Install asks first: Cancel sends nothing; Install starts the job', async () => {
    const { host, world } = await guide(status());
    action(host, 'install').click();
    await settle();
    assert.deepEqual(world.posts, [], 'nothing starts before the person confirms');
    const ask = host.querySelector('[data-pcvoice-confirm="install"]');
    assert.ok(ask, 'no confirm');
    assert.match(textOf(ask), /70 MB/);
    assert.match(textOf(ask), /GPL-3\.0/);
    action(host, 'cancel-confirm').click();
    await settle();
    assert.equal(host.querySelector('[data-pcvoice-confirm]'), null);
    assert.deepEqual(world.posts, []);
    action(host, 'install').click();
    world.after.install = status({ job: { kind: 'install', phase: 'Downloading Python 3.12 for the voice engine',
        done: 1000000, total: 69876543, problem: '', running: true, finished: '' }, running: false });
    action(host, 'confirm').click();
    await settle();
    assert.deepEqual(world.posts, ['install']);
    assert.equal(pills(host).engine, 'working');
});

test('a running job shows its progress and a Stop that stops it; nothing else can start meanwhile', async () => {
    const job = { kind: 'download', phase: 'Downloading kokoro-v1.0.onnx', done: 176859883,
        total: 353719767, problem: '', running: true, finished: '' };
    const { host, world } = await guide(status({ engine_found: true, job }));
    const bar = host.querySelector('[data-pcvoice-progress]');
    assert.ok(bar, 'no progress bar');
    assert.equal(bar.getAttribute('role'), 'progressbar');
    assert.equal(bar.getAttribute('aria-valuenow'), '50');
    assert.match(textOf(step(host, 'model')), /Downloading kokoro-v1\.0\.onnx/);
    assert.equal(pills(host).model, 'working');
    world.after.cancel = status({ engine_found: true,
        job: Object.assign({}, job, { running: false, phase: 'Stopped', problem: 'Stopped. Nothing was left half-done.' }) });
    action(host, 'stop').click();
    await settle();
    assert.deepEqual(world.posts, ['cancel']);
    assert.match(textOf(host), /Stopped\. Nothing was left half-done\./);
    assert.equal(pills(host).model, 'not-yet', 'a stopped download is not done');
});

test('negative: a failed job says why in plain words and offers the step again', async () => {
    const { host } = await guide(status({ job: { kind: 'install', phase: 'Failed', done: 0, total: 0,
        problem: 'Could not reach the download server. Check the internet connection and try again.',
        running: false, finished: '' } }));
    const problem = step(host, 'engine').querySelector('[data-pcvoice-problem]');
    assert.ok(problem);
    assert.match(textOf(problem), /Could not reach the download server/);
    assert.ok(action(host, 'install'), 'the step can be tried again');
    assert.equal(pills(host).engine, 'not-yet');
});

test('a refused start (another job running) is said, not swallowed', async () => {
    const { host, world } = await guide(status());
    world.after.install = { refuse: 'Something is already being set up. Wait for it to finish.' };
    action(host, 'install').click();
    action(host, 'confirm').click();
    await settle();
    assert.match(textOf(host), /already being set up/);
});

test('each step is green only when it is truly done', async () => {
    let r = await guide(status({ model_downloaded: true }));
    assert.deepEqual(pills(r.host), { engine: 'not-yet', model: 'done', 'test-pc': 'not-yet' });
    /* A test that played before the engine was removed does not count. */
    r = await guide(status({ model_downloaded: true, played: { pc: '2026-09-30T08:00:00', phone: '' } }));
    assert.equal(pills(r.host)['test-pc'], 'not-yet');
    r = await guide(status({ engine_found: true, model_downloaded: true }));
    assert.deepEqual(pills(r.host), { engine: 'done', model: 'done', 'test-pc': 'not-yet' });
    r = await guide(READY);
    assert.deepEqual(pills(r.host), { engine: 'done', model: 'done', 'test-pc': 'done' });
    assert.match(textOf(r.host.querySelector('[data-pcvoice-intro]')), /ready on this device/i);
});

test('the test sentence plays through the player; the step turns green only when it finished', async () => {
    let resolve;
    const start = status({ engine_found: true, model_downloaded: true });
    const { host, world } = await guide(start, { pcVoice: { playTest: () => new Promise((r) => { resolve = r; }) } });
    assert.equal(action(host, 'play-pc').disabled, false);
    action(host, 'play-pc').click();
    await settle();
    assert.equal(action(host, 'play-pc').disabled, true, 'playing: one at a time');
    assert.match(action(host, 'play-pc').textContent, /Playing/);
    assert.equal(pills(host)['test-pc'], 'not-yet');
    world.status = READY;
    resolve({ ok: true });
    await settle();
    assert.equal(pills(host)['test-pc'], 'done');
});

test('negative: a test sentence that could not play says why and stays Not yet', async () => {
    const start = status({ engine_found: true, model_downloaded: true });
    const { host } = await guide(start, { pcVoice: { playTest: async () => ({ ok: false, problem: 'The PC voice took too long to answer.' }) } });
    action(host, 'play-pc').click();
    await settle();
    assert.equal(pills(host)['test-pc'], 'not-yet');
    assert.match(textOf(step(host, 'test-pc')), /took too long/);
});

test('the test sentence cannot be played before the engine and the voice are in', async () => {
    const { host } = await guide(status({ engine_found: true }));
    assert.equal(action(host, 'play-pc').disabled, true);
});

test('phone mode on: the phone step appears; on the PC it says where to press, on the phone it plays', async () => {
    let r = await guide(Object.assign({}, READY, { phone_mode_on: true }));
    assert.ok(step(r.host, 'test-phone'));
    assert.equal(pills(r.host)['test-phone'], 'not-yet');
    assert.equal(action(r.host, 'play-phone'), null, 'the PC cannot press it for the phone');
    assert.match(textOf(step(r.host, 'test-phone')), /on your phone/i);
    const onPhone = Object.assign({}, READY, { device: 'phone', phone_mode_on: true, played_here: false, ready_here: false });
    r = await guide(onPhone);
    assert.ok(action(r.host, 'play-phone'), 'the phone plays its own test');
    assert.equal(action(r.host, 'play-pc'), null, 'the PC test is pressed on the PC');
    assert.equal(action(r.host, 'install'), null, 'setup runs from the PC only');
    assert.match(textOf(step(r.host, 'test-pc')), /played to the end on the PC/, 'N4: the PC step names the PC on the phone');
    assert.doesNotMatch(textOf(step(r.host, 'test-pc')), /to the end here/);
    r = await guide(Object.assign({}, READY, { phone_mode_on: true, played: { pc: 'x', phone: '2026-09-30T08:05:00' } }));
    assert.equal(pills(r.host)['test-phone'], 'done');
});

test('negative: an unsupported PC says why in place of the install button', async () => {
    const { host } = await guide(status({ supported: false,
        unsupported_reason: 'The PC voice needs 64-bit Windows on an Intel or AMD processor.' }));
    assert.equal(action(host, 'install'), null);
    assert.equal(action(host, 'download'), null);
    assert.match(textOf(host.querySelector('[data-pcvoice-unsupported]')), /64-bit Windows/);
    assert.equal(pills(host).engine, 'cannot');
});

test('Remove asks first, names what goes, then removes', async () => {
    const { host, world } = await guide(READY);
    action(host, 'remove').click();
    await settle();
    assert.deepEqual(world.posts, []);
    const ask = host.querySelector('[data-pcvoice-confirm="remove"]');
    assert.match(textOf(ask), /deletes the voice engine and the voice from this PC/);
    world.after.remove = status();
    action(host, 'confirm').click();
    await settle();
    assert.deepEqual(world.posts, ['remove']);
    assert.equal(pills(host).engine, 'not-yet');
    assert.equal(action(host, 'remove'), null, 'nothing left to remove');
});

test('a failed status read says it could not check, never Done', async () => {
    installDom();
    window.PcVoice = { refresh: async () => null };
    const mod = await load(GUIDE_REL);
    const host = document.createElement('div');
    await mod.loadAndRender(host, async () => { throw new Error('offline'); }, { schedule: never });
    const p = pills(host);
    STEP_IDS.forEach((id) => assert.equal(p[id], 'cannot-detect', id + ' reads ' + p[id]));
    assert.match(textOf(host), /Could not read the PC voice's setup/);
});

test('the guide refreshes fast while a job runs, slower otherwise, and stops once closed', async () => {
    installDom();
    window.PcVoice = { refresh: async () => null };
    const mod = await load(GUIDE_REL);
    const world = server(status({ job: { kind: 'install', phase: 'x', done: 1, total: 2, problem: '', running: true, finished: '' } }));
    const waits = [];
    let next = null;
    const host = document.createElement('div');
    document.body.appendChild(host);
    await mod.loadAndRender(host, world.fetch, { schedule: (fn, ms) => { waits.push(ms); next = fn; } });
    assert.equal(waits[0], mod.FAST_MS);
    world.status = status({ engine_found: true });
    await next();
    assert.equal(waits[1], mod.SLOW_MS);
    assert.equal(pills(host).engine, 'done', 'the finished job shows without a click');
    document.body.removeChild(host);
    const before = world.gets;
    await next();
    assert.equal(world.gets, before, 'a closed guide stops reading');
});

test('every refresh tells the player, so the default voice follows the guide', async () => {
    let told = 0;
    await guide(READY, { pcVoice: { refresh: async () => { told += 1; return null; } } });
    assert.ok(told >= 1);
});

test('the folder is shown without the person\'s user name', async () => {
    const { host } = await guide(READY);
    assert.match(textOf(host), /%LOCALAPPDATA%\\HyperRelay\\voices\\kokoro/);
});

// ------------------------------------------------------------ the switch

async function speechSection(active) {
    installDom();
    const listeners = [];
    const pc = { engine: active };
    window.PcVoice = {
        refresh: async () => null,
        activeEngine: () => pc.engine,
        onChange: (fn) => { listeners.push(fn); return () => listeners.splice(listeners.indexOf(fn), 1); },
    };
    const written = [];
    window.ReadAloudSettings = {
        get: () => ({ engine: '' }),
        set: (patch) => { written.push(patch); },
    };
    const world = server(status());
    window.fetch = world.fetch;
    global.fetch = world.fetch;
    await load(GUIDE_REL);
    await load('js/components/settings/settings-surfaces.js');
    const shell = await load('js/components/settings/settings-shell.js');
    const host = document.createElement('div');
    document.body.appendChild(host);
    shell.mount(host, { section: 'speech' });
    const row = host.querySelector('[data-setting-id="speech.engine"]');
    const checked = () => {
        const on = row.querySelectorAll('[role="radio"]').filter((b) => b.getAttribute('aria-checked') === 'true');
        return on.map((b) => b.getAttribute('data-value'));
    };
    return { pc, listeners, written, row, checked, host };
}

test('no pick saved: "Read aloud with" shows what reads now, and follows the setup', async () => {
    const r = await speechSection('browser');
    assert.ok(r.row, 'the switch row is painted');
    assert.deepEqual(r.checked(), ['browser']);
    r.pc.engine = 'pc';
    r.listeners.forEach((fn) => fn());
    assert.deepEqual(r.checked(), ['pc'], 'the PC voice became the default once set up');
    assert.ok(r.host.querySelector('[data-setting-id="speech.pc-voice"] [data-pcvoice-guide]')
        || r.host.querySelector('[data-setting-id="speech.pc-voice"]'), 'the guide row is painted');
});

test('the person\'s pick is saved, even when it matches what reads now', async () => {
    const r = await speechSection('browser');
    const browser = r.row.querySelectorAll('[role="radio"]').find((b) => b.getAttribute('data-value') === 'browser');
    browser.click();
    await settle();
    await new Promise((res) => setTimeout(res, 50));
    assert.deepEqual(r.written.map((w) => w.engine), ['browser'], 'the pick was not saved');
});
