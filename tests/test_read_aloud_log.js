/*
 * readaloud-9: the speech device log.
 *
 * Plan: docs/PLANS/done/ide-phone/2026-09-22-readaloud-9-devicelog-the-fix-is-built-from-the-device-not-a-model-of-it.md
 * D1 every kind is recorded with its fields; the ring cap holds; the log
 *    survives a reload. D2 the dump and its header. D4 the read is
 *    byte-identical with the log absent, and with a log that throws.
 * copylog (docs/PLANS/done/ide-phone/2026-09-22-copylog-the-speech-log-button-moves-into-settings.md):
 *    the reply row carries no log tools; Settings > Speech copies the dump.
 *
 * This suite builds an INSTRUMENT. Nothing here asserts when or how a chunk
 * is spoken beyond "the same as without the log".
 *
 * Run: node --test tests/test_read_aloud_log.js
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');

const {
    ROOT,
    read,
    installDom,
    mockSpeech,
    drainSpeech,
    fireOnstart,
    loadRow,
    loadReadAloud,
    plantAssistant,
    playButton,
    actionBtn,
    ra7Tick,
    ra7Settle,
    ra7Notice,
    ra7Plant,
    ra7Drive,
} = require('./lib_read_aloud_harness.js');

const LOG_PATH = path.join(ROOT, 'js', 'components', 'read-aloud-log.js');
const COPY_LOG = 'copy_readaloud_log';

test.afterEach(() => {
    try {
        const w = global.window;
        if (w && w.ReadAloud && typeof w.ReadAloud.stop === 'function') w.ReadAloud.stop();
    } catch (_err) { /* the next test installs a fresh DOM anyway */ }
});

function setNavigator(nav) {
    Object.defineProperty(global, 'navigator', { value: nav, configurable: true, writable: true });
}

function boot(opts) {
    opts = opts || {};
    const dom = installDom();
    const speech = mockSpeech();
    setNavigator(opts.navigator || { userAgent: 'TestAgent/1.0 (Android 14)', platform: 'Linux armv8l' });
    loadRow();
    loadReadAloud({ withoutLog: !!opts.withoutLog });
    window.ReadAloud.setPauseScheduler((ms, fn) => { fn(); return 1; });
    return Object.assign({}, dom, speech);
}

function entries(kind) {
    const all = window.ReadAloudLog.entries();
    return kind ? all.filter((e) => e.kind === kind) : all;
}

function decisions(action) {
    return entries('decision').filter((e) => e.action === action);
}

function fireDoc(ev, payload) {
    (document._listeners[ev] || []).slice().forEach((fn) => fn(payload || {}));
}

function assertEng(entry, label) {
    assert.ok(entry && entry.eng, label + ': no engine snapshot');
    ['speaking', 'pending', 'paused'].forEach((k) => {
        assert.equal(typeof entry.eng[k], 'boolean', label + ': engine snapshot missing ' + k);
    });
}

/* ---- the module and its place in the page -------------------------------- */

test('read-aloud-log.js exists, stays under 200 lines, exposes window.ReadAloudLog', () => {
    assert.ok(fs.existsSync(LOG_PATH), 'js/components/read-aloud-log.js is missing');
    const lines = read('js', 'components', 'read-aloud-log.js').split(/\r?\n/).length;
    assert.ok(lines <= 200, 'read-aloud-log.js is ' + lines + ' lines; the plan caps it at 200');
    boot();
    ['record', 'observe', 'beginRead', 'endRead', 'summary', 'dump', 'clear', 'entries', 'subscribe']
        .forEach((name) => assert.equal(typeof window.ReadAloudLog[name], 'function',
            'ReadAloudLog.' + name + ' is missing'));
});

test('index.html loads the log before the queue module', () => {
    const index = read('index.html');
    const logAt = index.indexOf('js/components/read-aloud-log.js');
    const queueAt = index.indexOf('js/components/read-aloud-queue.js');
    assert.ok(logAt !== -1, 'index.html never loads read-aloud-log.js');
    assert.ok(logAt < queueAt, 'read-aloud-log.js must load before read-aloud-queue.js');
});

/* ---- D1: what is recorded ------------------------------------------------ */

test('D1 speak is recorded at the moment speechSynthesis.speak() is called, with every field', () => {
    const { chatHistory, synth } = boot();
    const origSpeak = synth.speak;
    const seenAtSpeak = [];
    synth.speak = function (u) {
        seenAtSpeak.push(entries('speak').length);
        return origSpeak.call(synth, u);
    };
    const turn = ra7Plant(chatHistory);
    playButton(turn).click();
    assert.equal(seenAtSpeak[0], 1, 'the speak entry was not in the log when speak() ran');
    const sp = entries('speak')[0];
    assert.equal(sp.index, 0, 'chunk index');
    assert.equal(sp.total, 6, 'chunk count');
    assert.equal(sp.len, 'Alpha one.'.length, 'text length');
    assert.equal(sp.text, 'Alpha one.', 'first 40 chars');
    assert.equal(sp.rate, 1, 'rate');
    assert.equal(sp.pitch, 1, 'pitch');
    assert.equal(sp.volume, 1, 'volume');
    assert.equal(sp.voice, 'English US', 'voice.name');
    assert.equal(sp.uri, 'en-US-x', 'voice.voiceURI');
    assert.equal(sp.lang, 'en-US', 'lang');
    assertEng(sp, 'speak');
    assert.equal(sp.eng.speaking, false, 'snapshot must be taken BEFORE speak(), engine was idle');
    assert.equal(entries('play').length, 1, 'the play action was not recorded');
    assert.equal(entries('play')[0].parts, 6, 'play did not record the part count');
});

test('D1 every engine event is recorded; boundary is a count plus the last charIndex', () => {
    const { chatHistory, uttered } = boot();
    const turn = ra7Plant(chatHistory);
    playButton(turn).click();
    const u = uttered[0];
    u.onstart();
    u.onboundary({ charIndex: 0 });
    u.onboundary({ charIndex: 6 });
    u.onboundary({ charIndex: 9 });
    u.onpause({ elapsedTime: 410 });
    u.onresume({ elapsedTime: 900 });
    u.onerror({ error: 'synthesis-failed', elapsedTime: 1234 });
    ['start', 'pause', 'resume', 'error'].forEach((k) => {
        assert.equal(entries(k).length, 1, k + ' was not recorded exactly once');
        assertEng(entries(k)[0], k);
        assert.equal(entries(k)[0].index, 0, k + ' lost its chunk index');
    });
    const b = entries('boundary');
    assert.equal(b.length, 1, 'boundary events must fold into one count entry, got ' + b.length);
    assert.equal(b[0].count, 3, 'boundary count');
    assert.equal(b[0].lastChar, 9, 'boundary last charIndex');
    const err = entries('error')[0];
    assert.equal(err.error, 'synthesis-failed', 'ev.error must be verbatim');
    assert.equal(err.elapsed, 1234, 'ev.elapsedTime');
    assert.equal(entries('pause')[0].elapsed, 410, 'pause elapsedTime');
});

test('D1 end is recorded on the chunk that ended', async () => {
    const { chatHistory, uttered, synth } = boot();
    const turn = ra7Plant(chatHistory);
    playButton(turn).click();
    await ra7Drive(uttered, synth, {});
    const ends = entries('end');
    assert.equal(ends.length, 6, 'expected six end entries, got ' + ends.length);
    assert.deepEqual(ends.map((e) => e.index), [0, 1, 2, 3, 4, 5], 'end entries lost their chunk index');
    const last = entries('read-end').pop();
    assert.equal(last && last.reason, 'finished', 'a clean read must end with reason finished');
});

test('D1 queue decisions: retry and advance recorded with a reason', async () => {
    const { chatHistory, uttered, synth } = boot();
    const turn = ra7Plant(chatHistory);
    playButton(turn).click();
    /* chunk 2 fails three times: two retries, then it is skipped */
    await ra7Drive(uttered, synth, { 1: 'network', 2: 'network', 3: 'network' });
    assert.equal(decisions('retry').length, 2, 'retry recorded ' + decisions('retry').length + ' times');
    assert.ok(decisions('retry')[0].reason, 'retry has no reason');
    assert.equal(decisions('retry')[0].error, 'network', 'retry did not carry the error');
});

test('D1 advance recorded when a part is skipped', async () => {
    const { chatHistory, uttered, synth } = boot();
    const turn = ra7Plant(chatHistory);
    playButton(turn).click();
    await ra7Drive(uttered, synth, { 1: 'network', 2: 'network', 3: 'network' });
    const adv = decisions('advance');
    assert.equal(adv.length, 1, 'advance recorded ' + adv.length + ' times; the queue skipped part 2');
    assert.equal(adv[0].index, 1, 'advance names the skipped part');
    assert.ok(adv[0].reason, 'advance has no reason');
});

test('D1 giveup recorded when the last part will not play', async () => {
    const { chatHistory, uttered, synth } = boot();
    const turn = plantAssistant(chatHistory, { reply: 'Only one part here.' });
    window.MessageActions.mountTurn(turn);
    playButton(turn).click();
    await ra7Drive(uttered, synth, { 0: 'audio-busy', 1: 'audio-busy', 2: 'audio-busy' });
    assert.equal(decisions('giveup').length, 1, 'giveup was not recorded');
    assert.equal(entries('read-end').pop().reason, 'gave-up', 'read-end reason');
});

test('D1 ignore, wait and wedge-reset decisions are recorded', async () => {
    boot();
    const Q = window.ReadAloudQueue;
    const actions = { live: () => false, retry() {}, advance() {}, skipped() {}, giveUp() {} };
    Q.onChunkError(Q.createState(), { error: 'interrupted', mode: 'paused', index: 0, total: 3 }, actions);
    assert.equal(decisions('ignore').length, 1, 'ignore was not recorded');
    assert.match(decisions('ignore')[0].reason, /paused/, 'ignore reason should name the mode');
    window.speechSynthesis.speaking = true;
    Q.onChunkError(Q.createState(), { error: 'interrupted', mode: 'speaking', index: 0, total: 3 }, actions);
    assert.equal(decisions('wait').length, 1, 'wait was not recorded');
    window.speechSynthesis.speaking = true;
    Q.ensureUnwedged(Q.createState(), {
        engineSpeaking: () => true, hasUtterance: () => false,
        moduleSpeaking: () => false, now: () => 0,
    }, () => {});
    assert.equal(decisions('wedge-reset').length, 1, 'wedge-reset was not recorded');
    assert.ok(decisions('wedge-reset')[0].reason, 'wedge-reset has no reason');
    window.speechSynthesis.speaking = false;
});

test('D1 user actions: play, pause, resume, stop, switch-reply', () => {
    const { chatHistory, uttered, synth } = boot();
    const a = ra7Plant(chatHistory);
    playButton(a).click();
    fireOnstart(uttered);
    actionBtn(a, 'pause').click();
    playButton(a).click();
    const b = plantAssistant(chatHistory, { reply: 'Second reply. Two parts.', id: 'ai-2' });
    window.MessageActions.mountTurn(b);
    playButton(b).click();
    synth._current = uttered[uttered.length - 1];
    fireOnstart(uttered);
    actionBtn(b, 'stop_readaloud').click();
    ['play', 'pause', 'resume', 'switch-reply', 'stop'].forEach((k) => {
        assert.ok(entries(k).length >= 1, 'user action ' + k + ' was not recorded');
    });
    assert.equal(entries('play').length, 2, 'each Play that starts a read records play');
    assert.equal(entries('read-end').pop().reason, 'user-stop', 'Stop must end the read as user-stop');
});

test('D1 a settings change that reaches the read is recorded with both values', () => {
    const { chatHistory, uttered, synth } = boot();
    const turn = plantAssistant(chatHistory, { reply: 'Chunk one. Chunk two.' });
    window.MessageActions.mountTurn(turn);
    playButton(turn).click();
    window.ReadAloudSettings.set({ rate: 1.5 });
    drainSpeech(uttered, synth);
    const s = entries('settings');
    assert.equal(s.length, 1, 'settings change reaching the read recorded ' + s.length + ' times');
    assert.match(s[0].changed, /rate 1 -> 1\.5/, 'settings entry must carry old and new: ' + s[0].changed);
});

test('D1 visibility and lifecycle events are recorded', () => {
    boot();
    const winListeners = {};
    global.addEventListener = (ev, fn) => { (winListeners[ev] = winListeners[ev] || []).push(fn); };
    loadReadAloud();
    document.visibilityState = 'hidden';
    document.hidden = true;
    fireDoc('visibilitychange');
    fireDoc('freeze');
    fireDoc('resume');
    (winListeners.pagehide || []).forEach((fn) => fn({ persisted: true }));
    delete global.addEventListener;
    const vis = entries('visibilitychange');
    assert.equal(vis.length, 1, 'visibilitychange not recorded');
    assert.equal(vis[0].state, 'hidden', 'visibilitychange must record the state');
    assert.equal(entries('freeze').length, 1, 'freeze not recorded');
    assert.equal(entries('resume').length, 1, 'document resume not recorded');
    assert.equal(entries('pagehide').length, 1, 'pagehide not recorded');
    assert.equal(entries('pagehide')[0].persisted, true, 'pagehide persisted flag');
});

/* ---- the ring and the store ---------------------------------------------- */

test('ring cap holds at 400, newest kept', () => {
    boot();
    const L = window.ReadAloudLog;
    L.clear();
    for (let i = 0; i < 450; i++) L.record('probe', { n: i });
    const all = L.entries();
    assert.equal(all.length, 400, 'ring holds ' + all.length);
    assert.equal(all[0].n, 50, 'oldest entries must be dropped first');
    assert.equal(all[399].n, 449, 'newest entry lost');
});

test('the log survives a simulated reload and stays under 32 KB', async () => {
    boot();
    const L = window.ReadAloudLog;
    L.clear();
    const big = 'x'.repeat(200);
    for (let i = 0; i < 400; i++) L.record('probe', { n: i, pad: big });
    await ra7Tick();
    const raw = localStorage.getItem(L.KEY);
    assert.ok(raw, 'nothing persisted under ' + L.KEY);
    assert.ok(raw.length <= 32768, 'persisted log is ' + raw.length + ' bytes; cap 32768');
    const newest = JSON.parse(raw).pop();
    assert.equal(newest.n, 399, 'the store must keep the NEWEST entries');
    /* reload: same storage, fresh module */
    eval(read('js', 'components', 'read-aloud-log.js'));
    const after = window.ReadAloudLog.entries();
    assert.ok(after.some((e) => e.kind === 'probe' && e.n === 399), 'entries did not survive the reload');
    assert.equal(after[after.length - 1].kind, 'page-load', 'the reload must be marked in the log');
});

/* ---- D2: the dump ----------------------------------------------------------- */

test('D2 dump is ASCII with a header: user agent, platform, voices, settings', () => {
    const { chatHistory } = boot();
    const turn = plantAssistant(chatHistory, { reply: 'Caf\u00e9 menu \u2014 two parts. Second one.' });
    window.MessageActions.mountTurn(turn);
    playButton(turn).click();
    const text = window.ReadAloudLog.dump();
    assert.ok(/^[\x09\x0a\x0d\x20-\x7e]*$/.test(text), 'dump contains non-ASCII characters');
    assert.match(text, /user agent: TestAgent\/1\.0 \(Android 14\)/, 'header lacks the user agent');
    assert.match(text, /platform: Linux armv8l/, 'header lacks the platform');
    assert.match(text, /voices: 3/, 'header lacks the voices count');
    assert.match(text, /settings: .*rate=1/, 'header lacks the settings snapshot');
    assert.match(text, /Caf\\u00e9/, 'non-ASCII text must be escaped, not dropped');
    const body = text.split('\n--\n')[1] || '';
    assert.equal(body.split('\n').length, window.ReadAloudLog.entries().length,
        'dump must print one line per entry');
});

/* ---- copylog: the log tools left the reply row for Settings > Speech ------ */
/* Plan: docs/PLANS/done/ide-phone/2026-09-22-copylog-the-speech-log-button-moves-into-settings.md */

function assertNoLogTools(turn, when) {
    const row = turn.querySelector('.hr-msg-actions');
    assert.ok(row, when + ': no actions row');
    assert.equal(actionBtn(turn, COPY_LOG), null, when + ': Copy log is back in the reply row');
    ['.hr-readaloud-copylog', '.hr-readaloud-lastread', '.hr-readaloud-logbox'].forEach((sel) => {
        assert.equal(row.querySelector(sel), null, when + ': ' + sel + ' is in the reply row');
    });
    assert.equal(row.classList.contains('hr-readaloud-has-log'), false, when + ': the row still wraps for the log');
}

function settingsHost(label) {
    const host = document.createElement('div');
    const btn = document.createElement('button');
    btn.textContent = label || 'Copy speech log';
    host.appendChild(btn);
    document.body.appendChild(host);
    return { host, btn };
}

test('copylog D1 the reply row shows only Play / Pause / Stop through a read', () => {
    const { chatHistory, uttered } = boot();
    const turn = ra7Plant(chatHistory);
    assertNoLogTools(turn, 'before the read');
    playButton(turn).click();
    fireOnstart(uttered);
    assert.ok(actionBtn(turn, 'pause'), 'Pause missing while speaking');
    assert.ok(actionBtn(turn, 'stop_readaloud'), 'Stop missing while speaking');
    assertNoLogTools(turn, 'while speaking');
    window.ReadAloud.stop();
    assertNoLogTools(turn, 'after the read');
    window.MessageActions.mountTurn(turn);
    assertNoLogTools(turn, 'after the row is redrawn');
    assert.ok(entries('play').length >= 1, 'D2: the log must keep recording the read');
});

test('copylog D1 a read that fails leaves no log line in the row; the notice and the summary stay', async () => {
    const { chatHistory, uttered, synth } = boot();
    const turn = ra7Plant(chatHistory);
    playButton(turn).click();
    /* the last part fails every attempt, so the read gives up at part 6 */
    await ra7Drive(uttered, synth, { 5: 'interrupted', 6: 'interrupted', 7: 'interrupted' });
    assertNoLogTools(turn, 'after a failed read');
    assert.ok(ra7Notice(turn), 'the readaloud-7 notice must still show');
    assert.match(window.ReadAloudLog.summary(),
        /^Read 5 of 6 parts; stopped at part 6 after \d+\.\ds: error "interrupted"$/,
        'the log still keeps the one-line summary for the copied text');
});

test('copylog D2 Settings > Speech copies the same text the row used to', async () => {
    let copied = null;
    const { chatHistory, uttered } = boot({ navigator: {
        userAgent: 'TestAgent/1.0', platform: 'Win32',
        clipboard: { writeText(t) { copied = t; return Promise.resolve(); } },
    } });
    const turn = ra7Plant(chatHistory);
    playButton(turn).click();
    fireOnstart(uttered);
    window.ReadAloud.stop();
    const { host, btn } = settingsHost();
    assert.equal(typeof window.ReadAloudSettings.copySpeechLog, 'function',
        'Settings has no speech log copier');
    window.ReadAloudSettings.copySpeechLog(btn, host);
    await ra7Tick();
    await ra7Tick();
    assert.ok(copied && copied.indexOf('user agent: TestAgent/1.0') !== -1, 'clipboard did not get the dump');
    assert.equal(copied.split('\n--\n')[1], window.ReadAloudLog.dump().split('\n--\n')[1],
        'the copied text must be the log dump, entry for entry');
    assert.equal(btn.textContent, 'Log copied', 'no feedback after copying');
    assert.equal(turn.querySelector('.hr-readaloud-logbox'), null, 'the copy must not touch the reply row');
});

test('copylog D2 without a clipboard Settings selects the log in a box, and a second press hides it', () => {
    const { chatHistory, uttered } = boot();
    const turn = ra7Plant(chatHistory);
    playButton(turn).click();
    fireOnstart(uttered);
    const { host, btn } = settingsHost();
    let selected = false;
    const origCreate = document.createElement;
    document.createElement = (tag) => {
        const el = origCreate(tag);
        if (tag === 'textarea') el.select = () => { selected = true; };
        return el;
    };
    window.ReadAloudSettings.copySpeechLog(btn, host);
    document.createElement = origCreate;
    const box = host.querySelector('.hr-readaloud-logbox');
    assert.ok(box, 'no textarea fallback in Settings');
    assert.match(box.value, /user agent: /, 'textarea lacks the dump header');
    assert.equal(box.value.split('\n--\n')[1].split('\n').length, window.ReadAloudLog.entries().length,
        'textarea must hold the whole dump, one line per entry');
    assert.ok(selected, 'textarea text was not selected');
    assert.equal(box.getAttribute('readonly'), 'true', 'the box must be read-only');
    window.ReadAloudSettings.copySpeechLog(btn, host);
    assert.equal(host.querySelector('.hr-readaloud-logbox'), null, 'a second press must hide the box');
    assert.equal(btn.textContent, 'Copy speech log', 'the label must come back when the box closes');
});

test('copylog D2 with no log on the page Settings says so instead of copying nothing', () => {
    boot({ withoutLog: true });
    const { host, btn } = settingsHost();
    window.ReadAloudSettings.copySpeechLog(btn, host);
    assert.equal(host.querySelector('.hr-readaloud-logbox'), null, 'no box when there is no log');
    assert.equal(btn.textContent, 'No speech log on this page', 'no plain-English answer');
});

test('copylog the row-only log styles are gone and the Settings box is styled', () => {
    const css = fs.readFileSync(path.join(ROOT, 'js', 'components', 'read-aloud.css'), 'utf8');
    ['.hr-msg-actions.hr-readaloud-has-log', '.hr-readaloud-copylog', '.hr-readaloud-lastread'].forEach((sel) => {
        assert.equal(css.indexOf(sel), -1, 'dead CSS left behind for ' + sel);
    });
    assert.ok(css.indexOf('.hr-readaloud-logbox {') !== -1, 'no CSS rule for the log box');
});

/* ---- D4: the log never changes the read ---------------------------------- */

async function scenarioTrace(opts) {
    const { chatHistory, uttered, synth } = boot(opts);
    if (opts && opts.sabotage) opts.sabotage();
    const calls = [];
    ['speak', 'cancel', 'pause', 'resume'].forEach((name) => {
        const orig = synth[name];
        synth[name] = function (u) {
            calls.push(name + (u && u.text ? ':' + u.text : ''));
            return orig.apply(synth, arguments);
        };
    });
    window.ReadAloud.setNow(() => 1000);
    const turn = ra7Plant(chatHistory);
    const states = [];
    const snap = (label) => states.push(label + '=' + window.ReadAloud.playbackState(turn)
        + '|' + JSON.stringify(window.ReadAloud.resumePoint()));
    playButton(turn).click();
    snap('play');
    await ra7Drive(uttered, synth, { 1: 'network', 3: 'synthesis-failed', 4: 'interrupted' });
    snap('drained');
    const notice = ra7Notice(turn);
    /* second read: pause, resume, stop */
    playButton(turn).click();
    await ra7Tick();
    fireOnstart(uttered);
    snap('second');
    actionBtn(turn, 'pause').click();
    snap('paused');
    playButton(turn).click();
    snap('resumed');
    actionBtn(turn, 'stop_readaloud').click();
    await ra7Settle(60);
    snap('stopped');
    const row = turn.querySelector('.hr-msg-actions');
    const announce = row && row.querySelector('.hr-msg-actions-announce');
    return JSON.stringify({
        spoken: uttered.map((u) => [u.text, u.rate, u.pitch, u.volume, u.lang, u.voice && u.voice.name]),
        calls,
        states,
        notice,
        announce: announce ? announce.textContent : '',
    });
}

test('D4 the read is byte-identical with the log module absent', async () => {
    const without = await scenarioTrace({ withoutLog: true });
    assert.equal(window.ReadAloudLog, undefined, 'withoutLog run still had a ReadAloudLog');
    const withLog = await scenarioTrace({});
    assert.ok(window.ReadAloudLog.entries().length > 20, 'the with-log run recorded almost nothing');
    assert.equal(withLog, without, 'the read behaves differently when the log is loaded');
});

test('D4 a logger that throws is caught and disabled; the read is unchanged', async () => {
    const without = await scenarioTrace({ withoutLog: true });
    const broken = await scenarioTrace({
        sabotage() {
            window.ReadAloudLog.setClock(() => { throw new Error('logger sabotage'); });
        },
    });
    assert.equal(window.ReadAloudLog.isDisabled(), true, 'a throwing logger must disable itself');
    assert.equal(broken, without, 'a throwing logger changed the read');
});

test('D4 a replaced ReadAloudLog whose every method throws cannot reach the read', async () => {
    const without = await scenarioTrace({ withoutLog: true });
    const thrower = () => { throw new Error('hostile log'); };
    const hostile = await scenarioTrace({
        sabotage() {
            window.ReadAloudLog = {
                record: thrower, observe: thrower, beginRead: thrower, endRead: thrower,
                summary: thrower, dump: thrower, clear: thrower, entries: thrower, subscribe: thrower,
            };
        },
    });
    assert.equal(hostile, without, 'a hostile log object changed the read');
});
