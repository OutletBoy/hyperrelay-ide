/*
 * localvoice -- the read-aloud player speaks with the PC voice.
 *
 * Plan: docs/PLANS/ide-phone/2026-09-22-localvoice-a-free-pc-voice-for-desktop-and-phone.md
 * (D1 amended, D3, D8). The real read-aloud modules load in index.html's
 * order (lib_read_aloud_harness.js loadReadAloud); the stand-ins are the
 * server (a fetch that answers like /api/localvoice) and the audio element
 * (an Audio whose "ended" the test fires). Everything the person sees -- the
 * buttons, the row notice, the voice list -- is the real code's.
 *
 * Run: node --test tests/test_localvoice_player.js
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');

const H = require('./lib_read_aloud_harness.js');

const READY = {
    ok: true, device: 'pc', supported: true, unsupported_reason: '',
    engine_found: true, model_downloaded: true, played_here: true, ready_here: true,
    played: { pc: '2026-09-30T08:00:00', phone: '' }, phone_mode_on: false, running: false,
    job: { kind: '', phase: '', done: 0, total: 0, problem: '', running: false, finished: '' },
    sizes: { engine_download: 69900000, engine_disk: 288358400, model_download: 353719767 },
    licences: [], folder: '%LOCALAPPDATA%\\HyperRelay\\voices\\kokoro',
};
const NOT_SET_UP = Object.assign({}, READY, {
    engine_found: false, model_downloaded: false, played_here: false, ready_here: false,
    played: { pc: '', phone: '' },
});
const VOICES = [
    { id: 'af_heart', name: 'Heart', language: 'American English', lang: 'en-US', gender: 'female' },
    { id: 'am_adam', name: 'Adam', language: 'American English', lang: 'en-US', gender: 'male' },
    { id: 'jf_alpha', name: 'Alpha', language: 'Japanese', lang: 'ja-JP', gender: 'female' },
];

/* A fake server and a fake audio element. `speakAnswer(body)` may return
 * { status, error } to refuse a part. */
function installPcWorld(status, opts) {
    opts = opts || {};
    const world = { speaks: [], audios: [], played: [], status: status };
    global.fetch = async function (url, init) {
        const method = (init && init.method) || 'GET';
        if (url === '/api/localvoice' && method === 'GET') {
            return { ok: true, status: 200, json: async () => world.status };
        }
        if (url === '/api/localvoice/voices') {
            return { ok: true, status: 200, json: async () => ({ ok: true, voices: opts.voices || VOICES }) };
        }
        if (url === '/api/localvoice/speak') {
            const body = JSON.parse(init.body);
            world.speaks.push(body);
            const refuse = opts.speakAnswer ? opts.speakAnswer(body) : null;
            if (refuse) {
                return { ok: false, status: refuse.status, json: async () => ({ ok: false, error: refuse.error }) };
            }
            return { ok: true, status: 200, blob: async () => ({ size: 4800, text: body.text }) };
        }
        if (url === '/api/localvoice/played') {
            world.played.push(method);
            if (opts.playedStatus) return { ok: false, status: opts.playedStatus, json: async () => ({ ok: false }) };
            return { ok: true, status: 200, json: async () => world.status };
        }
        throw new Error('unexpected fetch ' + url);
    };
    global.window.fetch = global.fetch;
    global.URL = { createObjectURL: (blob) => 'blob:' + blob.text, revokeObjectURL: () => {} };
    global.window.URL = global.URL;
    global.Audio = function () {
        const a = this;
        a.src = ''; a.paused = true; a.volume = 1; a.plays = 0; a._l = {};
        a.play = function () { a.paused = false; a.plays += 1; return Promise.resolve(); };
        a.pause = function () { a.paused = true; };
        a.removeAttribute = function (k) { if (k === 'src') a.src = ''; };
        a.addEventListener = function (ev, fn) { (a._l[ev] = a._l[ev] || []).push(fn); };
        a.removeEventListener = function (ev, fn) { a._l[ev] = (a._l[ev] || []).filter((f) => f !== fn); };
        a.finish = function () { a.paused = true; (a._l.ended || []).forEach((fn) => fn({})); };
        world.audios.push(a);
    };
    global.window.Audio = global.Audio;
    return world;
}

/* A test that ends mid-read leaves the player's silence watch ticking; stop
 * it, as tests/test_read_aloud_log.js does, so the run can exit. */
test.afterEach(() => {
    try {
        const w = global.window;
        if (w && w.ReadAloud && typeof w.ReadAloud.stop === 'function') w.ReadAloud.stop();
    } catch (_err) { /* the next test installs a fresh DOM anyway */ }
});

async function settle(ms) { await H.ra7Settle(ms == null ? 30 : ms); }

async function setUp(status, opts) {
    const dom = H.installDom();
    const speech = H.mockSpeech();
    const world = installPcWorld(status, opts);
    if (opts && opts.settings) localStorage.setItem('hr.readAloud.settings', JSON.stringify(opts.settings));
    H.loadRow();
    H.loadReadAloud();
    await window.PcVoice.refresh();
    return { dom, speech, world };
}

function audioNow(world) { return world.audios[world.audios.length - 1]; }

test('index.html loads the PC voice modules before the player that uses them', () => {
    const index = H.read('index.html');
    const pc = index.indexOf('js/components/read-aloud-pc-voice.js');
    const eng = index.indexOf('js/components/read-aloud-engine.js');
    const settings = index.indexOf('js/components/read-aloud-settings.js');
    const queue = index.indexOf('js/components/read-aloud-queue.js');
    assert.ok(pc > settings && eng > pc && queue > eng, 'order: settings, pc-voice, engine, queue');
});

test('set up on this device: Play reads every part with audio made on the PC', async () => {
    const { dom, speech, world } = await setUp(READY);
    const turn = H.ra7Plant(dom.chatHistory);
    const parts = window.ReadAloud.chunksForTurn(turn).map((c) => c.text);
    H.playButton(turn).click();
    await settle();
    H.assertSpeaking(turn, 'first part');
    assert.equal(speech.uttered.length, 0, 'the device voice must not speak');
    assert.equal(world.speaks[0].text, parts[0]);
    assert.equal(world.speaks[0].voice, 'af_heart', 'the default PC voice');
    assert.equal(world.speaks[1] && world.speaks[1].text, parts[1], 'the next part is made while this one plays');
    for (let i = 0; i < parts.length; i++) {
        const audio = audioNow(world);
        assert.equal(audio.paused, false, 'part ' + (i + 1) + ' is playing');
        assert.equal(audio.src, 'blob:' + parts[i]);
        audio.finish();
        await settle();
    }
    H.assertIdle(turn, 'after the last part');
    assert.deepEqual(world.speaks.map((s) => s.text), parts, 'each part made exactly once');
});

test('pause keeps the place on the PC voice; Play resumes the same audio', async () => {
    const { dom, world } = await setUp(READY);
    const turn = H.ra7Plant(dom.chatHistory);
    H.playButton(turn).click();
    await settle();
    const audio = audioNow(world);
    window.ReadAloud.pause(turn);
    H.assertPaused(turn, 'paused');
    assert.equal(audio.paused, true);
    const made = world.speaks.length;
    H.playButton(turn).click();
    await settle();
    H.assertSpeaking(turn, 'resumed');
    assert.equal(audio.paused, false, 'the same audio carries on');
    assert.equal(world.speaks.length, made, 'nothing was made again');
});

test('Stop silences the PC voice at once', async () => {
    const { dom, world } = await setUp(READY);
    const turn = H.ra7Plant(dom.chatHistory);
    H.playButton(turn).click();
    await settle();
    const audio = audioNow(world);
    H.actionBtn(turn, 'stop_readaloud').click();
    await settle();
    H.assertIdle(turn, 'stopped');
    assert.equal(audio.paused, true);
    assert.equal(audio.src, '', 'the audio is dropped, not kept');
});

test('negative: engine missing -> the device voice reads, exactly as before', async () => {
    const { dom, speech, world } = await setUp(NOT_SET_UP);
    const turn = H.ra7Plant(dom.chatHistory);
    H.playButton(turn).click();
    await settle();
    assert.equal(world.speaks.length, 0, 'nothing asked of the PC voice');
    assert.equal(speech.uttered.length, 1, 'the device voice took the first part');
    assert.equal(H.ra7Notice(turn), '', 'no notice when the PC voice was never chosen');
});

test('picked PC voice but it is not set up -> the device voice reads and the row says why', async () => {
    const { dom, speech } = await setUp(NOT_SET_UP, { settings: { engine: 'pc' } });
    const turn = H.ra7Plant(dom.chatHistory);
    H.playButton(turn).click();
    await settle();
    assert.equal(speech.uttered.length, 1);
    assert.match(H.ra7Notice(turn), /PC voice is not set up yet/);
    assert.match(H.ra7Notice(turn), /Settings > Speech/);
});

test('the PC voice fails mid-read -> that part plays in the device voice and the row says why', async () => {
    const opts = { speakAnswer: (b) => (/Charlie/.test(b.text) ? { status: 503, error: 'The PC voice stopped unexpectedly.' } : null) };
    const { dom, speech, world } = await setUp(READY, opts);
    const turn = H.ra7Plant(dom.chatHistory);
    H.playButton(turn).click();
    await settle();
    audioNow(world).finish();
    await settle();
    audioNow(world).finish();
    await settle();
    assert.equal(speech.uttered.length, 1, 'part 3 went to the device voice');
    assert.match(speech.uttered[0].text, /Charlie/);
    assert.match(H.ra7Notice(turn), /PC voice stopped/);
    H.assertSpeaking(turn, 'the read carries on');
});

test('the person\'s pick of Browser voice wins over a set-up PC voice', async () => {
    const { dom, speech, world } = await setUp(READY, { settings: { engine: 'browser' } });
    const turn = H.ra7Plant(dom.chatHistory);
    H.playButton(turn).click();
    await settle();
    assert.equal(world.speaks.length, 0);
    assert.equal(speech.uttered.length, 1);
});

test('the voice list shows the PC voices under their own heading', async () => {
    await setUp(READY);
    const sel = document.createElement('select');
    window.ReadAloudSettings.fillVoiceSelect(sel, 'en');
    const groups = sel.children.filter((c) => c.tagName === 'OPTGROUP');
    const labels = groups.map((g) => g.getAttribute('label'));
    assert.deepEqual(labels, ['PC voices', 'This device\'s voices']);
    const pc = groups[0].children.map((o) => [o.value, o.textContent]);
    assert.deepEqual(pc, [['pc:af_heart', 'Heart -- American English, female'],
        ['pc:am_adam', 'Adam -- American English, male']], 'page-language PC voices only');
    assert.ok(groups[1].children.length >= 1, 'device voices are still offered');
    assert.equal(groups[0].children[0].selected, true, 'the PC voice in use is the one shown');
});

test('negative: no PC voice set up -> the voice list is exactly the device list', async () => {
    await setUp(NOT_SET_UP);
    const sel = document.createElement('select');
    window.ReadAloudSettings.fillVoiceSelect(sel, 'en');
    assert.equal(sel.children.filter((c) => c.tagName === 'OPTGROUP').length, 0);
    assert.ok(sel.children.every((o) => String(o.value).indexOf('pc:') !== 0));
});

test('picking a PC voice selects the PC voice; picking a device voice switches back', async () => {
    await setUp(READY);
    window.ReadAloudSettings.set({ voiceURI: 'pc:am_adam' });
    let s = window.ReadAloudSettings.get();
    assert.equal(s.pcVoice, 'am_adam');
    assert.equal(s.engine, 'pc');
    assert.equal(s.voiceURI, '', 'the device voice pick is kept apart');
    window.ReadAloudSettings.set({ voiceURI: 'en-GB-x' });
    s = window.ReadAloudSettings.get();
    assert.equal(s.voiceURI, 'en-GB-x');
    assert.equal(s.engine, 'browser', 'a device voice picked while the PC voice reads is a switch');
    assert.equal(window.PcVoice.activeEngine(), 'browser');
});

test('before the setup is done, a device voice pick leaves the automatic default alone', async () => {
    await setUp(NOT_SET_UP);
    window.ReadAloudSettings.set({ voiceURI: 'en-GB-x' });
    assert.equal(window.ReadAloudSettings.get().engine, '', 'still automatic: PC voice once it is set up');
});

test('a stored engine or voice that is not one of ours is dropped, not trusted', async () => {
    await setUp(READY, { settings: { engine: 'robot', pcVoice: '../../etc' } });
    const s = window.ReadAloudSettings.get();
    assert.equal(s.engine, '');
    assert.equal(s.pcVoice, '');
    assert.equal(window.PcVoice.voiceId(), 'af_heart', 'falls back to the first page-language voice');
});

test('the test sentence plays on this device and is recorded only when it finished', async () => {
    const { world } = await setUp(Object.assign({}, READY, { played_here: false, ready_here: false }));
    const done = window.PcVoice.playTest();
    await settle();
    assert.equal(world.played.length, 0, 'not recorded before the sentence ends');
    audioNow(world).finish();
    const result = await done;
    assert.equal(result.ok, true);
    assert.deepEqual(world.played, ['POST']);
});

test('negative: a test sentence the PC could not make is not recorded as played', async () => {
    const { world } = await setUp(READY, { speakAnswer: () => ({ status: 409, error: 'The PC voice is not set up on this PC yet.' }) });
    const result = await window.PcVoice.playTest();
    assert.equal(result.ok, false);
    assert.match(result.problem, /not set up/);
    assert.equal(world.played.length, 0);
});

test('no built-in speech on this device: Play turns on once the PC voice is found set up', async () => {
    const dom = H.installDom();
    for (const k of ['speechSynthesis', 'SpeechSynthesisUtterance']) { delete global.window[k]; delete global[k]; }
    const world = installPcWorld(READY);
    H.loadRow();
    H.loadReadAloud();
    const before = H.ra7Plant(dom.chatHistory);
    assert.equal(H.playButton(before).disabled, true, 'nothing can speak yet');
    await window.PcVoice.refresh();
    assert.equal(H.playButton(before).disabled, false, 'the row already on screen turns Play on');
    assert.equal(H.playButton(before).getAttribute('title'), 'Play');
    H.playButton(before).click();
    await settle();
    assert.equal(world.speaks.length >= 1, true, 'the PC voice reads it');
    world.status = NOT_SET_UP;
    await window.PcVoice.refresh();
    assert.equal(H.playButton(before).disabled, true, 'removed again: Play turns off');
    assert.equal(H.playButton(before).getAttribute('title'), window.ReadAloud.UNAVAILABLE_TITLE);
});

/* ---- fix round 1 (code review R1, R2) ---------------------------------- */

const PIECE_MAX = 240;   // the PC voice's piece budget; one CJK character counts as 3
function weight(text) {
    let w = 0;
    for (const ch of text) w += /[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af\uff00-\uffef]/.test(ch) ? 3 : 1;
    return w;
}

/* Play a planted reply to its end, finishing each piece of audio as it plays. */
async function readToTheEnd(turn, world) {
    for (let guard = 0; guard < 200 && window.ReadAloud.playbackState(turn) !== 'idle'; guard++) {
        const audio = audioNow(world);
        if (audio && !audio.paused) audio.finish();
        await settle(10);
    }
}

async function longReplyIsReadByThePcVoice(reply) {
    const { dom, speech, world } = await setUp(READY);
    const turn = H.plantAssistant(dom.chatHistory, { reply: reply });
    window.MessageActions.mountTurn(turn);
    const parts = window.ReadAloud.chunksForTurn(turn).map((c) => c.text);
    H.playButton(turn).click();
    await settle();
    await readToTheEnd(turn, world);
    H.assertIdle(turn, 'the long reply was read to its end');
    assert.equal(speech.uttered.length, 0, 'the device voice never stood in');
    assert.ok(world.speaks.length > parts.length, 'a long part is asked for in pieces');
    for (const s of world.speaks) {
        assert.ok(weight(s.text) <= PIECE_MAX, 'piece too long for one ask: ' + s.text.length + ' chars');
    }
    const squash = (t) => t.replace(/\s+/g, '');
    assert.equal(squash(world.speaks.map((s) => s.text).join('')), squash(parts.join('')), 'every word is read, once, in order');
    assert.equal(H.ra7Notice(turn), '', 'no fallback notice');
}

test('R1: a 5000-character part with no punctuation is read by the PC voice in pieces', async () => {
    const words = [];
    while (words.join(' ').length < 5000) words.push('word' + (words.length % 97));
    await longReplyIsReadByThePcVoice(words.join(' '));
});

test('R1: a long Japanese paragraph (and a run with no marks at all) is read by the PC voice in pieces', async () => {
    const para = '今日はとても良い天気ですね。'.repeat(40) + 'あ'.repeat(300);
    await longReplyIsReadByThePcVoice(para);
});

test('R2: a failed part falls back for that read only; the next read tries the PC voice again', async () => {
    let failing = true;
    const opts = { speakAnswer: (b) => (failing && /Charlie/.test(b.text) ? { status: 503, error: 'Could not reach HyperRelay for the PC voice.' } : null) };
    const { dom, speech, world } = await setUp(READY, opts);
    const turn = H.ra7Plant(dom.chatHistory);
    H.playButton(turn).click();
    await settle();
    audioNow(world).finish();
    await settle();
    audioNow(world).finish();
    await settle();
    assert.equal(speech.uttered.length, 1, 'read 1: part 3 went to the device voice');
    assert.match(H.ra7Notice(turn), /This device's voice is reading instead/);
    H.actionBtn(turn, 'stop_readaloud').click();
    await settle();
    failing = false;
    const asked = world.speaks.length;
    H.playButton(turn).click();
    await settle();
    assert.ok(world.speaks.length > asked, 'read 2 asks the PC voice again');
    assert.match(world.speaks[asked].text, /Alpha/);
    assert.equal(speech.uttered.length, 1, 'read 2 is not handed to the device voice');
    assert.equal(H.ra7Notice(turn), '', 'read 2 carries no stale notice');
});

test('R2: every read that falls back says so, not only the first of the page load', async () => {
    const opts = { speakAnswer: () => ({ status: 503, error: 'Could not reach HyperRelay for the PC voice.' }) };
    const { dom, world } = await setUp(READY, opts);
    const turn = H.ra7Plant(dom.chatHistory);
    for (let read = 1; read <= 3; read++) {
        H.playButton(turn).click();
        await settle();
        assert.match(H.ra7Notice(turn), /Could not reach HyperRelay/, 'read ' + read + ' says why');
        H.assertSpeaking(turn, 'read ' + read + ' carries on in the device voice');
        H.actionBtn(turn, 'stop_readaloud').click();
        await settle();
    }
    assert.equal(world.speaks.filter((s) => /Alpha/.test(s.text)).length, 3, 'each read tried the PC voice first');
});

test('R2: no built-in speech -- one failed part does not turn Play off for the page load', async () => {
    const dom = H.installDom();
    for (const k of ['speechSynthesis', 'SpeechSynthesisUtterance']) { delete global.window[k]; delete global[k]; }
    let failing = true;
    installPcWorld(READY, { speakAnswer: () => (failing ? { status: 503, error: 'The PC voice stopped unexpectedly.' } : null) });
    H.loadRow();
    H.loadReadAloud();
    await window.PcVoice.refresh();
    const turn = H.ra7Plant(dom.chatHistory);
    H.playButton(turn).click();
    await settle();
    assert.equal(H.playButton(turn).disabled, false, 'Play stays on after a failed read');
    failing = false;
    if (window.ReadAloud.playbackState(turn) !== 'idle') H.actionBtn(turn, 'stop_readaloud').click();
    await settle();
    H.playButton(turn).click();
    await settle();
    H.assertSpeaking(turn, 'the next read is spoken by the PC voice');
});

test('R1: a piece that fails mid-part -> the device voice reads from that piece on, not the whole part again', async () => {
    let asks = 0;
    const opts = { speakAnswer: () => (++asks === 2 ? { status: 503, error: 'The PC voice stopped unexpectedly.' } : null) };
    const words = [];
    while (words.join(' ').length < 1200) words.push('word' + words.length);
    const { dom, speech, world } = await setUp(READY, opts);
    const turn = H.plantAssistant(dom.chatHistory, { reply: words.join(' ') });
    window.MessageActions.mountTurn(turn);
    H.playButton(turn).click();
    await settle();
    audioNow(world).finish();
    await settle();
    assert.equal(speech.uttered.length, 1, 'the device voice took over');
    const rest = speech.uttered[0].text;
    assert.ok(rest.startsWith(world.speaks[1].text), 'it starts at the piece that failed');
    assert.equal(rest.indexOf(world.speaks[0].text), -1, 'the piece already heard is not read again');
    assert.match(H.ra7Notice(turn), /This device's voice is reading instead/);
    H.assertSpeaking(turn, 'the read carries on');
});

test('R1: pause and Play inside a long part carry on with its next piece', async () => {
    const words = [];
    while (words.join(' ').length < 1200) words.push('word' + words.length);
    const { dom, world } = await setUp(READY);
    const turn = H.plantAssistant(dom.chatHistory, { reply: words.join(' ') });
    window.MessageActions.mountTurn(turn);
    H.playButton(turn).click();
    await settle();
    const audio = audioNow(world);
    assert.equal(audio.src, 'blob:' + world.speaks[0].text);
    window.ReadAloud.pause(turn);
    H.assertPaused(turn, 'paused on piece 1');
    H.playButton(turn).click();
    await settle();
    audio.finish();
    await settle();
    assert.equal(audio.src, 'blob:' + world.speaks[1].text, 'piece 2 plays after piece 1');
    assert.equal(audio.paused, false);
    H.assertSpeaking(turn, 'still one read');
});

/* ---- fix round 1 (code review N2, N3) ---------------------------------- */

test('N2: a test sentence HyperRelay refused to note is not called a success', async () => {
    const { world } = await setUp(Object.assign({}, READY, { played_here: false, ready_here: false }), { playedStatus: 401 });
    const done = window.PcVoice.playTest();
    await settle();
    audioNow(world).finish();
    const result = await done;
    assert.equal(result.ok, false, 'the step must not look done');
    assert.match(result.problem, /could not note it/);
    assert.deepEqual(world.played, ['POST']);
});

test('N3: playing the test sentence again and again leaves no listeners behind', async () => {
    const { world } = await setUp(READY);
    for (let i = 0; i < 3; i++) {
        const done = window.PcVoice.playTest();
        await settle();
        audioNow(world).finish();
        assert.equal((await done).ok, true);
    }
    const a = audioNow(world);
    assert.equal(a._l.error.length, 1, "only the player's own error listener stays");
    assert.equal(a._l.ended.length, 1, "only the player's own ended listener stays");
});

test('R1: a long run of emoji is cut between characters, never inside one', async () => {
    const { dom, world } = await setUp(READY);
    const turn = H.plantAssistant(dom.chatHistory, { reply: 'a' + '\u{1F600}'.repeat(400) });
    window.MessageActions.mountTurn(turn);
    H.playButton(turn).click();
    await settle();
    await readToTheEnd(turn, world);
    assert.ok(world.speaks.length > 1, 'asked in pieces');
    for (const s of world.speaks) {
        assert.equal(/[\uD800-\uDBFF]$/.test(s.text) || /^[\uDC00-\uDFFF]/.test(s.text), false, 'no half character');
    }
});
