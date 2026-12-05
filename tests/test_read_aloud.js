/*
 * readaloud: Play reads the assistant reply with the device's own voice.
 *
 * Plan: docs/PLANS/done/ide-phone/2026-09-18-readaloud-a-play-button-reads-the-last-reply-with-the-devices-own-voice.md
 * Polarities (a-g) live here; (g) viewport size is tests/test_read_aloud.py.
 *
 * Run: node --test tests/test_read_aloud.js
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');

const ROOT = path.join(__dirname, '..');
const read = (...parts) => fs.readFileSync(path.join(ROOT, ...parts), 'utf-8');
const MODULE_PATH = path.join(ROOT, 'js', 'components', 'read-aloud.js');

/* readaloud-7: an error raised over a busy engine now waits (up to ~2 s) for
 * real idle and then acts. A test that ends with its read still live would
 * otherwise have that wait land in a LATER test's fresh DOM and engine. */
test.afterEach(() => {
    try {
        const w = global.window;
        if (w && w.ReadAloud && typeof w.ReadAloud.stop === 'function') w.ReadAloud.stop();
    } catch (_err) { /* the next test installs a fresh DOM anyway */ }
});

const UNAVAILABLE_TITLE = 'Read aloud is not available in this browser.';
const INCLUDE_KEY = 'hr.readAloud.includeThinking';

const {
    makeEl,
    makeText,
    matches,
    installDom,
    mockSpeech,
    drainSpeech,
    fireOnstart,
    loadRow,
    loadReadAloud,
    plantAssistant,
    playButton,
    actionBtn,
    isShown,
    assertIdle,
    assertSpeaking,
    assertPaused,
    RA7_REPLY,
    ra7Tick,
    ra7Settle,
    ra7Notice,
    ra7Plant,
    ra7Drive,
    phoneEngine,
} = require('./lib_read_aloud_harness.js');

test('read-aloud.js exists so Play can register into the shared row', () => {
    assert.ok(fs.existsSync(MODULE_PATH),
        'js/components/read-aloud.js is missing; Play cannot register into message-actions');
    const index = read('index.html');
    const rowAt = index.indexOf('js/components/message-actions.js');
    const raAt = index.indexOf('js/components/read-aloud.js');
    const cssAt = index.indexOf('js/components/read-aloud.css');
    assert.ok(raAt !== -1, 'index.html never loads read-aloud.js');
    assert.ok(cssAt !== -1, 'index.html never loads read-aloud.css');
    assert.ok(rowAt !== -1 && rowAt < raAt,
        'read-aloud.js must load after the shared message-actions row');
});

test('(e) no speechSynthesis -> the button is disabled with the unavailable title', () => {
    const { chatHistory } = installDom();
    delete global.window.speechSynthesis;
    delete global.window.SpeechSynthesisUtterance;
    delete global.speechSynthesis;
    delete global.SpeechSynthesisUtterance;
    loadRow();
    loadReadAloud();
    const turn = plantAssistant(chatHistory, { reply: 'hello from the model' });
    window.MessageActions.mountTurn(turn);
    const btn = playButton(turn);
    assert.ok(btn, 'Play did not render on an assistant message');
    assert.equal(btn.disabled, true, 'Play stayed enabled without speechSynthesis');
    assert.equal(btn.getAttribute('title'), UNAVAILABLE_TITLE,
        'disabled Play title is not the unavailable sentence');
});

test('(e-utterance) no SpeechSynthesisUtterance alone also disables Play', () => {
    const { chatHistory } = installDom();
    mockSpeech();
    delete global.window.SpeechSynthesisUtterance;
    delete global.SpeechSynthesisUtterance;
    loadRow();
    loadReadAloud();
    const turn = plantAssistant(chatHistory, { reply: 'hello' });
    window.MessageActions.mountTurn(turn);
    const btn = playButton(turn);
    assert.ok(btn, 'Play did not render');
    assert.equal(btn.disabled, true,
        'Play stayed enabled when SpeechSynthesisUtterance was missing');
    assert.equal(btn.getAttribute('title'), UNAVAILABLE_TITLE);
});

test('(f) no network request is made during playback', () => {
    const { chatHistory } = installDom();
    const { uttered } = mockSpeech();
    const net = [];
    global.fetch = function () { net.push(['fetch', arguments[0]]); return Promise.resolve({ ok: true }); };
    global.window.fetch = global.fetch;
    global.XMLHttpRequest = function () {
        this.open = function (m, u) { net.push(['xhr', m, u]); };
        this.send = function () { net.push(['xhr-send']); };
    };
    Object.defineProperty(global, 'navigator', {
        value: { sendBeacon: function () { net.push(['beacon']); return true; } },
        configurable: true,
        writable: true,
    });
    loadRow();
    loadReadAloud();
    const turn = plantAssistant(chatHistory, { reply: 'zero tokens please' });
    window.MessageActions.mountTurn(turn);
    const btn = playButton(turn);
    assert.ok(btn && !btn.disabled, 'Play was not clickable with speechSynthesis present');
    /* localvoice: at load the page asks its own IDE whether the PC voice is
     * set up (a status GET that carries no reply text). Nothing else may go
     * out, and the device voice's playback itself sends nothing. */
    const atLoad = net.splice(0);
    atLoad.forEach((r) => assert.deepEqual(r, ['fetch', '/api/localvoice'],
        'a load-time request other than the PC voice status: ' + JSON.stringify(atLoad)));
    btn.click();
    assert.ok(uttered.length >= 1, 'Play did not call speechSynthesis.speak');
    assert.equal(net.length, 0, 'playback issued a network request: ' + JSON.stringify(net));
    assert.ok(!JSON.stringify(atLoad).includes('zero tokens'), 'the reply text left the page');
});

test('(c) Stop cancels and the button returns to Play', () => {
    const { chatHistory } = installDom();
    const { uttered, synth } = mockSpeech();
    loadRow();
    loadReadAloud();
    const turn = plantAssistant(chatHistory, { reply: 'read me then stop' });
    window.MessageActions.mountTurn(turn);
    playButton(turn).click();
    fireOnstart(uttered);
    assertSpeaking(turn, '(c)');
    assert.ok(synth.speaking, 'speechSynthesis was not speaking after Play');
    actionBtn(turn, 'stop_readaloud').click();
    assert.equal(synth.speaking, false, 'Stop did not cancel speechSynthesis');
    assertIdle(turn, '(c)');
    assert.ok(uttered.length >= 1);
});

test('(d) Play on a second message cancels the first', () => {
    const { chatHistory } = installDom();
    const { uttered, synth } = mockSpeech();
    loadRow();
    loadReadAloud();
    const first = plantAssistant(chatHistory, { id: 'ai-1', reply: 'first reply' });
    const second = plantAssistant(chatHistory, { id: 'ai-2', reply: 'second reply' });
    window.MessageActions.mountTurn(first);
    window.MessageActions.mountTurn(second);
    const btn1 = playButton(first);
    const btn2 = playButton(second);
    btn1.click();
    fireOnstart(uttered);
    assertSpeaking(first, '(d) first');
    const firstText = uttered[0] && uttered[0].text;
    btn2.click();
    fireOnstart(uttered);
    assertIdle(first, '(d) first after second Play');
    assertSpeaking(second, '(d) second');
    assert.equal(synth.speaking, true);
    assert.ok(uttered.length >= 2, 'second Play did not speak');
    assert.notEqual(uttered[uttered.length - 1].text, firstText,
        'second Play reused the first utterance');
});

test('Play is absent on a user message (assistant-only operand)', () => {
    const { chatHistory } = installDom();
    mockSpeech();
    loadRow();
    loadReadAloud();
    const user = plantAssistant(chatHistory, { role: 'user', id: 'u-1', reply: 'a question' });
    window.MessageActions.mountTurn(user);
    const row = user.querySelector('.hr-msg-actions');
    assert.ok(row, 'user row missing');
    assert.equal(row.querySelector('[data-action="play"]'), null,
        'Play rendered on a user message');
});

test('the phone sheet lists Play for an assistant message once registered', () => {
    const { chatHistory } = installDom();
    mockSpeech();
    loadRow();
    eval(read('js', 'components', 'phone-message-actions.js'));
    loadReadAloud();
    const turn = plantAssistant(chatHistory, { reply: 'sheet play' });
    assert.ok(window.PhoneMessageActions, 'phone sheet module missing');
    const items = window.PhoneMessageActions.sheetItemsFor(turn);
    const play = items.filter((it) => it.action === 'play');
    assert.equal(play.length, 1, 'sheet omitted Play; got ' + JSON.stringify(items));
    assert.equal(play[0].label, 'Play');
});

test('(a) Play speaks the reply and code-block phrase, not the thinking', () => {
    const { chatHistory } = installDom();
    const { uttered, synth } = mockSpeech();
    loadRow();
    loadReadAloud();
    window.ReadAloud.setPauseScheduler((ms, fn) => { fn(); return 1; });
    const turn = plantAssistant(chatHistory, {
        thinking: 'secret chain of thought',
        reply: 'The sky is blue.',
        code: 'line one\nline two\nline three',
        tool: 'do not speak this tool card',
    });
    window.MessageActions.mountTurn(turn);
    playButton(turn).click();
    drainSpeech(uttered, synth);
    assert.ok(uttered.length >= 2, 'expected queued utterances, got ' + uttered.length);
    const spoken = uttered.map((u) => u.text).join(' ');
    assert.match(spoken, /The sky is blue/, 'reply text was not spoken');
    assert.match(spoken, /code block, 3 lines/, 'code block was not replaced by the spoken phrase');
    assert.equal(/secret chain of thought/.test(spoken), false,
        'thinking text was spoken with the toggle off');
    assert.equal(/do not speak this tool card/.test(spoken), false,
        'tool card text was spoken');
    assert.equal(/line one/.test(spoken), false, 'code was read line by line');
});

test('list items are read as sentences and markdown marks are stripped', () => {
    const { chatHistory } = installDom();
    loadRow();
    loadReadAloud();
    const turn = plantAssistant(chatHistory, {
        reply: '**Hello** #world',
        list: ['apples', 'oranges'],
    });
    const spoken = window.ReadAloud.spokenTextFor(turn);
    assert.equal(/\*/.test(spoken), false, 'asterisks were spoken');
    assert.equal(/#/.test(spoken), false, 'pound signs were spoken');
    assert.match(spoken, /Hello/, 'stripped markdown lost the words');
    assert.match(spoken, /apples\./, 'list item was not read as a sentence');
    assert.match(spoken, /oranges\./, 'second list item was not a sentence');
});

test('(b) with the toggle ON, spoken text starts with Thinking: then the thinking text', () => {
    const { chatHistory } = installDom();
    const { uttered, synth } = mockSpeech();
    loadRow();
    loadReadAloud();
    window.ReadAloud.setPauseScheduler((ms, fn) => { fn(); return 1; });
    assert.equal(window.ReadAloud.includeThinking(), false,
        'includeThinking defaulted on');
    window.ReadAloud.setIncludeThinking(true);
    assert.equal(localStorage.getItem(INCLUDE_KEY), 'true',
        'toggle did not write ' + INCLUDE_KEY);
    const turn = plantAssistant(chatHistory, {
        thinking: 'secret chain of thought',
        reply: 'The sky is blue.',
        code: 'a\nb\nc',
    });
    window.MessageActions.mountTurn(turn);
    playButton(turn).click();
    drainSpeech(uttered, synth);
    const spoken = uttered.map((u) => u.text).join(' ');
    assert.equal(spoken.slice(0, 9), 'Thinking:',
        'spoken text did not start with Thinking:; got ' + JSON.stringify(spoken));
    assert.match(spoken, /secret chain of thought/, 'thinking text was omitted with the toggle on');
    assert.match(spoken, /The sky is blue/, 'reply was dropped when thinking was included');
});

test('Speech settings host Read thinking aloud, default off', () => {
    installDom();
    mockSpeech();
    loadRow();
    loadReadAloud();
    assert.equal(typeof window.ReadAloudSettings.fillControls, 'function',
        'fillControls is missing; Speech rows have nothing to paint');
    const host = document.createElement('section');
    document.body.appendChild(host);
    window.ReadAloudSettings.fillControls(host);
    const toggle = document.getElementById('hr-readaloud-include-thinking');
    assert.ok(toggle, 'Read thinking aloud control missing');
    assert.equal(toggle.checked, false, 'thinking toggle was on by default');
    assert.match(host.textContent, /Read thinking aloud/);
    assert.equal(/Read thinking aloud too/.test(host.textContent), false,
        'old "Read thinking aloud too" label was left in place');
    const tools = document.getElementById('hr-readaloud-include-tools');
    assert.ok(tools, 'Read tool cards aloud control missing');
    assert.equal(tools.checked, false, 'tools toggle was on by default');
    assert.match(host.textContent, /Read tool cards aloud/);
    toggle.checked = true;
    (toggle._listeners.change || []).forEach((fn) => fn({ target: toggle }));
    assert.equal(window.ReadAloud.includeThinking(), true);
});

test('playback uses persisted speech settings, not a hardcoded rate-1 voice', () => {
    const { chatHistory } = installDom();
    const { uttered } = mockSpeech();
    document.documentElement.lang = 'en-US';
    loadRow();
    loadReadAloud();
    window.ReadAloudSettings.set({ rate: 1.25, pitch: 1.1, volume: 0.8, voiceURI: 'en-GB-x' });
    const turn = plantAssistant(chatHistory, { reply: 'hello' });
    window.MessageActions.mountTurn(turn);
    playButton(turn).click();
    assert.equal(uttered[0].rate, 1.25);
    assert.equal(uttered[0].pitch, 1.1);
    assert.equal(uttered[0].volume, 0.8);
    assert.equal(uttered[0].voice && uttered[0].voice.voiceURI, 'en-GB-x');
    assert.equal(uttered[0].lang, 'en-GB',
        'utterance.lang must follow the resolved voice, not the document lang');
});

test('playback pauses when the page is hidden and resumes only if it was speaking', () => {
    const { chatHistory } = installDom();
    const { uttered, synth } = mockSpeech();
    loadRow();
    loadReadAloud();
    const turn = plantAssistant(chatHistory, { reply: 'keep going' });
    window.MessageActions.mountTurn(turn);
    playButton(turn).click();
    fireOnstart(uttered);
    assert.equal(synth.speaking, true);
    document.hidden = true;
    document.visibilityState = 'hidden';
    (document._listeners.visibilitychange || []).forEach((fn) => fn());
    assert.equal(synth.paused, true, 'speaking playback did not pause on hide');
    document.hidden = false;
    document.visibilityState = 'visible';
    (document._listeners.visibilitychange || []).forEach((fn) => fn());
    assert.equal(synth.paused, false, 'paused playback did not resume on return');

    actionBtn(turn, 'stop_readaloud').click();
    assert.equal(synth.speaking, false, 'setup: stopped before the not-speaking hide');
    document.hidden = true;
    document.visibilityState = 'hidden';
    (document._listeners.visibilitychange || []).forEach((fn) => fn());
    document.hidden = false;
    document.visibilityState = 'visible';
    synth.paused = true;
    (document._listeners.visibilitychange || []).forEach((fn) => fn());
    assert.equal(synth.paused, true,
        'resume ran on return even though playback was not speaking when hidden');
});

test('Play queue speaks N utterances in order and schedules the pause values', () => {
    const { chatHistory } = installDom();
    const { uttered, synth } = mockSpeech();
    loadRow();
    loadReadAloud();
    const scheduled = [];
    window.ReadAloud.setPauseScheduler((ms, fn) => { scheduled.push(ms); fn(); return 1; });
    const turn = plantAssistant(chatHistory, {
        reply: 'First paragraph sentence.',
        heading: 'A heading',
        list: ['apples', 'oranges'],
        inline: { before: 'Here is ', code: 'inline', after: ' code.' },
        code: 'a\nb\nc',
    });
    window.MessageActions.mountTurn(turn);
    const planned = window.ReadAloud.chunksForTurn(turn);
    assert.ok(planned.length >= 6, 'splitter did not queue the sample; got ' + planned.length);
    playButton(turn).click();
    drainSpeech(uttered, synth);
    const spoken = uttered.map((u) => u.text);
    assert.deepEqual(spoken, planned.map((c) => c.text),
        'spoken queue was not the planned chunks in order');
    const expectedPauses = planned.slice(0, -1).map((c) => c.pauseAfterMs).filter((ms) => ms > 0);
    assert.deepEqual(scheduled, expectedPauses,
        'pause scheduler did not see the chunk pause values; got ' + JSON.stringify(scheduled));
    assert.ok(scheduled.indexOf(350) !== -1, 'queue never scheduled the 350ms paragraph/list pause');
    assert.ok(scheduled.indexOf(500) !== -1, 'queue never scheduled the 500ms heading pause');
});

function twoChunkTurn(hist) {
    return plantAssistant(hist, { reply: 'Chunk one. Chunk two.' });
}

function runPauseResumeStop(strategy) {
    const { chatHistory } = installDom();
    const { uttered, synth } = mockSpeech();
    loadRow();
    loadReadAloud();
    window.ReadAloud.setPauseStrategy(strategy);
    const turn = twoChunkTurn(chatHistory);
    window.MessageActions.mountTurn(turn);
    const planned = window.ReadAloud.chunksForTurn(turn);
    assert.ok(planned.length >= 2, strategy + ': need two chunks; got ' + planned.length);
    assertIdle(turn, strategy + ' before play');

    playButton(turn).click();
    fireOnstart(uttered);
    assertSpeaking(turn, strategy + ' after play');
    assert.equal(window.ReadAloud.queueIndex(), 0, strategy + ': Play did not start at chunk one');
    const firstUtterance = uttered[0];
    assert.ok(firstUtterance, strategy + ': Play did not speak');
    assert.equal(firstUtterance.text, planned[0].text);

    actionBtn(turn, 'pause').click();
    assertPaused(turn, strategy + ' after pause');
    assert.equal(window.ReadAloud.queueIndex(), 0, strategy + ': Pause lost the chunk index');

    if (strategy === 'native') {
        assert.equal(synth.paused, true, 'native Pause did not call speechSynthesis.pause()');
        playButton(turn).click();
        assertSpeaking(turn, strategy + ' after resume');
        assert.equal(synth.paused, false, 'native Play from Paused did not call resume()');
        assert.equal(uttered.length, 1, 'native resume re-spoke the chunk instead of continuing it');
        assert.equal(uttered[0], firstUtterance, 'native resume did not keep the same utterance');
        assert.equal(window.ReadAloud.queueIndex(), 0, 'native resume moved off the paused chunk');
    } else {
        assert.equal(synth.paused, false, 'fallback Pause should cancel, not leave a paused utterance');
        playButton(turn).click();
        assertSpeaking(turn, strategy + ' after resume');
        assert.ok(uttered.length >= 2, 'fallback Play from Paused did not re-speak the chunk');
        assert.equal(uttered[uttered.length - 1].text, planned[0].text,
            'fallback resume did not restart the paused chunk');
        assert.equal(window.ReadAloud.queueIndex(), 0, 'fallback resume moved off the remembered chunk');
        assert.notEqual(uttered[uttered.length - 1], firstUtterance,
            'fallback resume reused the cancelled utterance object');
    }

    actionBtn(turn, 'stop_readaloud').click();
    assertIdle(turn, strategy + ' after stop');
    assert.equal(synth.speaking, false, strategy + ': Stop did not cancel');
    const afterStop = uttered.length;
    playButton(turn).click();
    fireOnstart(uttered);
    assertSpeaking(turn, strategy + ' after restart');
    assert.equal(window.ReadAloud.queueIndex(), 0, strategy + ': Play after Stop did not restart at chunk one');
    assert.ok(uttered.length > afterStop, strategy + ': Play after Stop did not speak');
    assert.equal(uttered[uttered.length - 1].text, planned[0].text,
        strategy + ': Play after Stop did not restart the first utterance');
}

test('native pause path: Pause/Play resumes the same chunk; Stop restarts at chunk one', () => {
    runPauseResumeStop('native');
});

test('fallback pause path: Pause/Play resumes the remembered chunk; Stop restarts at chunk one', () => {
    runPauseResumeStop('fallback');
});

const LONG_REPLY = 'The quick brown fox jumps over the lazy dog and then keeps going for a while more.';

function fireBoundary(utterance, charIndex) {
    assert.equal(typeof utterance.onboundary, 'function',
        'utterance has no onboundary; resume cannot track charIndex');
    utterance.onboundary({ name: 'word', charIndex: charIndex });
}

test('paused-then-resumed utterance continues from recorded {chunkIndex, charIndex}, not chunk start', async () => {
    const { chatHistory } = installDom();
    const { uttered } = mockSpeech();
    loadRow();
    loadReadAloud();
    window.ReadAloud.setPauseStrategy('fallback');
    const turn = plantAssistant(chatHistory, {
        reply: LONG_REPLY + ' Second sentence stays in chunk two.',
    });
    window.MessageActions.mountTurn(turn);
    const planned = window.ReadAloud.chunksForTurn(turn);
    assert.ok(planned.length >= 2, 'need two chunks so chunkIndex is a real operand');
    playButton(turn).click();
    fireOnstart(uttered);
    uttered[0].onend();
    await new Promise((resolve) => setTimeout(resolve, 0));
    fireOnstart(uttered);
    assert.equal(window.ReadAloud.queueIndex(), 1, 'setup: not on the second chunk');
    const chunkText = planned[1].text;
    assert.ok(chunkText.length > 12, 'second chunk too short to split');
    fireBoundary(uttered[uttered.length - 1], 7);
    const point = window.ReadAloud.resumePoint();
    assert.equal(point.chunkIndex, 1, 'resume point lost chunkIndex');
    assert.equal(point.charIndex, 7, 'resume point lost charIndex');
    actionBtn(turn, 'pause').click();
    assertPaused(turn, 'after pause at charIndex');
    const before = uttered.length;
    playButton(turn).click();
    assertSpeaking(turn, 'after resume from charIndex');
    const resumed = uttered[uttered.length - 1];
    assert.ok(uttered.length > before, 'fallback resume did not speak the remainder');
    assert.equal(resumed.text, chunkText.slice(7),
        'resume spoke from chunk start, not the recorded charIndex; got ' + JSON.stringify(resumed.text));
    assert.notEqual(resumed.text, chunkText,
        'resume re-spoke the whole chunk instead of the remainder');
});

test('native Play after a dropped pause re-speaks from charIndex, not chunk start', () => {
    const { chatHistory } = installDom();
    const { uttered, synth } = mockSpeech();
    loadRow();
    loadReadAloud();
    window.ReadAloud.setPauseStrategy('native');
    const turn = plantAssistant(chatHistory, { reply: LONG_REPLY });
    window.MessageActions.mountTurn(turn);
    playButton(turn).click();
    fireOnstart(uttered);
    fireBoundary(uttered[0], 18);
    actionBtn(turn, 'pause').click();
    assertPaused(turn, 'native after pause');
    synth.speaking = false;
    synth.paused = false;
    const before = uttered.length;
    playButton(turn).click();
    const resumed = uttered[uttered.length - 1];
    assert.ok(uttered.length > before, 'dropped native pause did not re-speak');
    assert.equal(resumed.text, LONG_REPLY.slice(18),
        'dropped native pause resumed at chunk start; got ' + JSON.stringify(resumed.text));
});

test('resume charIndex uses elapsed-time estimate when onboundary does not fire', () => {
    const { chatHistory } = installDom();
    const { uttered } = mockSpeech();
    loadRow();
    loadReadAloud();
    assert.equal(typeof window.ReadAloud.setNow, 'function',
        'setNow missing; elapsed-time estimate is untestable');
    window.ReadAloud.setPauseStrategy('fallback');
    let now = 1e9;
    window.ReadAloud.setNow(() => now);
    const turn = plantAssistant(chatHistory, { reply: LONG_REPLY });
    window.MessageActions.mountTurn(turn);
    playButton(turn).click();
    fireOnstart(uttered);
    now += 2000;
    actionBtn(turn, 'pause').click();
    const point = window.ReadAloud.resumePoint();
    assert.equal(point.chunkIndex, 0, 'estimate path lost chunkIndex');
    assert.equal(point.charIndex, 30,
        '2s at rate 1 did not estimate 30 chars; got ' + point.charIndex);
    playButton(turn).click();
    assert.equal(uttered[uttered.length - 1].text, LONG_REPLY.slice(30),
        'estimate resume did not speak from the estimated charIndex');
});

test('elapsed-time estimate scales with utterance rate', () => {
    const { chatHistory } = installDom();
    const { uttered } = mockSpeech();
    loadRow();
    loadReadAloud();
    assert.equal(typeof window.ReadAloud.setNow, 'function',
        'setNow missing; elapsed-time estimate is untestable');
    window.ReadAloud.setPauseStrategy('fallback');
    window.ReadAloudSettings.set({ rate: 2 });
    let now = 1e9;
    window.ReadAloud.setNow(() => now);
    const turn = plantAssistant(chatHistory, { reply: LONG_REPLY });
    window.MessageActions.mountTurn(turn);
    playButton(turn).click();
    fireOnstart(uttered);
    now += 2000;
    actionBtn(turn, 'pause').click();
    assert.equal(window.ReadAloud.resumePoint().charIndex, 60,
        '2s at rate 2 did not estimate 60 chars; rate operand is missing');
});

test('onerror interrupted does not reset playback to Idle', () => {
    const { chatHistory } = installDom();
    const { uttered } = mockSpeech();
    loadRow();
    loadReadAloud();
    const turn = plantAssistant(chatHistory, { reply: 'keep going' });
    window.MessageActions.mountTurn(turn);
    playButton(turn).click();
    fireOnstart(uttered);
    assertSpeaking(turn, 'before interrupted');
    uttered[0].onerror({ error: 'interrupted' });
    assert.notEqual(window.ReadAloud.playbackState(turn), 'idle',
        'interrupted onerror reset to Idle; Pause-driven stop cannot keep its place');
    assertSpeaking(turn, 'after interrupted');
});

test('onerror canceled does not reset playback to Idle', () => {
    const { chatHistory } = installDom();
    const { uttered } = mockSpeech();
    loadRow();
    loadReadAloud();
    const turn = plantAssistant(chatHistory, { reply: 'keep going' });
    window.MessageActions.mountTurn(turn);
    playButton(turn).click();
    fireOnstart(uttered);
    assertSpeaking(turn, 'before canceled');
    uttered[0].onerror({ error: 'canceled' });
    assert.notEqual(window.ReadAloud.playbackState(turn), 'idle',
        'canceled onerror reset to Idle; Stop/Pause-driven cancel cannot keep its place');
    assertSpeaking(turn, 'after canceled');
});

test('onerror with no error field does not reset playback to Idle', () => {
    const { chatHistory } = installDom();
    const { uttered } = mockSpeech();
    loadRow();
    loadReadAloud();
    const turn = plantAssistant(chatHistory, { reply: 'keep going' });
    window.MessageActions.mountTurn(turn);
    playButton(turn).click();
    fireOnstart(uttered);
    uttered[0].onerror({});
    assert.notEqual(window.ReadAloud.playbackState(turn), 'idle',
        'onerror with no error field reset to Idle');
    uttered[0].onerror();
    assert.notEqual(window.ReadAloud.playbackState(turn), 'idle',
        'onerror with no event reset to Idle');
    assertSpeaking(turn, 'after empty onerror');
});

test('onerror synthesis-failed returns to Idle once the chunk has used up its retries', async () => {
    /* readaloud-7 rewrote this guard's policy, not its point: a genuine
       synthesis failure must never leave the read hanging. It now costs the
       chunk its retries first, and the row says the read stopped early. */
    const { chatHistory } = installDom();
    const { uttered, synth } = mockSpeech();
    loadRow();
    loadReadAloud();
    const turn = plantAssistant(chatHistory, { reply: 'keep going' });
    window.MessageActions.mountTurn(turn);
    assert.equal(window.ReadAloud.chunksForTurn(turn).length, 1,
        'this guard needs a single-chunk read');
    playButton(turn).click();
    fireOnstart(uttered);
    assertSpeaking(turn, 'before genuine error');
    /* Decision 3: the error event alone decides nothing while the engine
       still reports that it is speaking. */
    uttered[0].onerror({ error: 'synthesis-failed' });
    assertSpeaking(turn, 'an error event alone tore the read down over a busy engine');
    /* Engine genuinely idle: two retries, then the read gives up. */
    await ra7Drive(uttered, synth,
        { 0: 'synthesis-failed', 1: 'synthesis-failed', 2: 'synthesis-failed' });
    assert.equal(uttered.length, 3,
        'the chunk should have been tried three times in all; it was tried ' + uttered.length);
    assertIdle(turn, 'after a genuine error exhausted its retries');
    assert.ok(/stopped early/i.test(ra7Notice(turn)),
        'the row never told the user the read stopped early; notice was: ' + ra7Notice(turn));
});

test('stale utterance onerror does not reset current playback', async () => {
    const { chatHistory } = installDom();
    const { uttered, synth } = mockSpeech();
    loadRow();
    loadReadAloud();
    window.ReadAloud.setPauseScheduler((ms, fn) => { fn(); return 1; });
    const turn = twoChunkTurn(chatHistory);
    window.MessageActions.mountTurn(turn);
    playButton(turn).click();
    fireOnstart(uttered);
    const first = uttered[0];
    first.onend();
    await new Promise((resolve) => setTimeout(resolve, 0));
    if (synth._current && synth._current !== first) fireOnstart(uttered);
    assert.equal(window.ReadAloud.queueIndex(), 1, 'setup: did not reach chunk two');
    assertSpeaking(turn, 'on chunk two');
    first.onerror({ error: 'synthesis-failed' });
    assert.equal(window.ReadAloud.playbackState(turn), 'speaking',
        'stale utterance onerror reset the live playback');
    assert.equal(window.ReadAloud.queueIndex(), 1,
        'stale utterance onerror moved off the live chunk');
});

test('phone sheet lists Pause and Stop while speaking, Play and Stop while paused', () => {
    const { chatHistory } = installDom();
    const { uttered } = mockSpeech();
    loadRow();
    eval(read('js', 'components', 'phone-message-actions.js'));
    loadReadAloud();
    const turn = plantAssistant(chatHistory, { reply: 'sheet states' });
    window.MessageActions.mountTurn(turn);
    playButton(turn).click();
    fireOnstart(uttered);
    let items = window.PhoneMessageActions.sheetItemsFor(turn);
    const speaking = items.map((it) => it.action + ':' + it.label);
    assert.ok(items.some((it) => it.action === 'pause' && it.label === 'Pause'),
        'speaking sheet omitted Pause; got ' + JSON.stringify(speaking));
    assert.ok(items.some((it) => it.action === 'stop_readaloud' && it.label === 'Stop'),
        'speaking sheet omitted read-aloud Stop; got ' + JSON.stringify(speaking));
    assert.equal(items.filter((it) => it.action === 'stop').length, 0,
        'completed speaking sheet listed Stop generation; got ' + JSON.stringify(speaking));
    assert.equal(items.filter((it) => it.action === 'play').length, 0,
        'speaking sheet still listed Play; got ' + JSON.stringify(speaking));
    actionBtn(turn, 'pause').click();
    items = window.PhoneMessageActions.sheetItemsFor(turn);
    const paused = items.map((it) => it.action + ':' + it.label);
    assert.ok(items.some((it) => it.action === 'play' && it.label === 'Play'),
        'paused sheet omitted Play; got ' + JSON.stringify(paused));
    assert.ok(items.some((it) => it.action === 'stop_readaloud' && it.label === 'Stop'),
        'paused sheet omitted read-aloud Stop; got ' + JSON.stringify(paused));
    assert.equal(items.filter((it) => it.action === 'stop').length, 0,
        'completed paused sheet listed Stop generation; got ' + JSON.stringify(paused));
    assert.equal(items.filter((it) => it.action === 'pause').length, 0,
        'paused sheet still listed Pause; got ' + JSON.stringify(paused));
});

test('read-aloud-settings.js loads between the splitter and the player', () => {
    const index = read('index.html');
    const splitAt = index.indexOf('js/components/read-aloud-split.js');
    const setAt = index.indexOf('js/components/read-aloud-settings.js');
    const raAt = index.indexOf('js/components/read-aloud.js');
    assert.ok(setAt !== -1, 'index.html never loads read-aloud-settings.js');
    assert.ok(splitAt !== -1 && splitAt < setAt && setAt < raAt,
        'settings module must load after the splitter and before the player');
    /* readaloud-9: the device log loads before the queue and the player, so
     * both find window.ReadAloudLog on their first decision and first speak. */
    const ctlAt = index.indexOf('js/components/read-aloud-controls.js');
    const logAt = index.indexOf('js/components/read-aloud-log.js');
    const queueAt = index.indexOf('js/components/read-aloud-queue.js');
    assert.ok(logAt !== -1, 'index.html never loads read-aloud-log.js');
    assert.ok(setAt < ctlAt && ctlAt < logAt && logAt < queueAt && queueAt < raAt,
        'load order must be settings, controls, log, queue, player');
});

test('changed rate reaches the next utterance and survives a reload', () => {
    const { chatHistory } = installDom();
    const { uttered, synth } = mockSpeech();
    loadRow();
    loadReadAloud();
    window.ReadAloud.setPauseScheduler((ms, fn) => { fn(); return 1; });
    const turn = plantAssistant(chatHistory, { reply: 'Chunk one. Chunk two.' });
    window.MessageActions.mountTurn(turn);
    playButton(turn).click();
    assert.equal(uttered[0].rate, 1, 'first utterance did not start at default rate 1');
    window.ReadAloudSettings.set({ rate: 1.5 });
    drainSpeech(uttered, synth);
    assert.ok(uttered.length >= 2, 'second utterance never spoke');
    assert.equal(uttered[1].rate, 1.5,
        'changed rate did not reach the next utterance; still ' + uttered[1].rate);
    const stored = JSON.parse(localStorage.getItem(window.ReadAloudSettings.KEY));
    assert.equal(stored.rate, 1.5, 'rate was not written to the settings store');
    loadReadAloud();
    assert.equal(window.ReadAloudSettings.get().rate, 1.5,
        'rate did not survive reload');
});

test('rate clamp min and max are separate operands', () => {
    installDom();
    mockSpeech();
    loadRow();
    loadReadAloud();
    window.ReadAloudSettings.set({ rate: 0 });
    assert.equal(window.ReadAloudSettings.get().rate, 0.5, 'rate 0 was not clamped to 0.5');
    window.ReadAloudSettings.set({ rate: 9 });
    assert.equal(window.ReadAloudSettings.get().rate, 2, 'rate 9 was not clamped to 2.0');
    window.ReadAloudSettings.set({ pitch: 0, volume: 2 });
    assert.equal(window.ReadAloudSettings.get().pitch, 0.5, 'pitch min clamp missing');
    assert.equal(window.ReadAloudSettings.get().volume, 1, 'volume max clamp missing');
});

test('voices are grouped by language with the page-language default', () => {
    installDom();
    mockSpeech({
        voices: [
            { name: 'English US A', lang: 'en-US', voiceURI: 'en-US-a', default: true },
            { name: 'English US B', lang: 'en-US', voiceURI: 'en-US-b', default: false },
            { name: 'English UK A', lang: 'en-GB', voiceURI: 'en-GB-a', default: false },
            { name: 'English UK B', lang: 'en-GB', voiceURI: 'en-GB-b', default: false },
            { name: 'French A', lang: 'fr-FR', voiceURI: 'fr-FR-a', default: false },
            { name: 'French B', lang: 'fr-FR', voiceURI: 'fr-FR-b', default: false },
        ],
    });
    document.documentElement.lang = 'en-US';
    loadRow();
    loadReadAloud();
    const grouped = window.ReadAloudSettings.voicesGrouped();
    assert.ok(grouped['en-US'] && grouped['en-US'].length, 'en-US voices were not grouped');
    assert.ok(grouped['fr-FR'] && grouped['fr-FR'].length, 'fr-FR voices were not grouped');
    assert.equal(window.ReadAloudSettings.isLanguageLevelDevice(), false,
        'multi-voice-per-lang fixture should not be language-level');
    const def = window.ReadAloudSettings.defaultVoice();
    assert.ok(def, 'no default voice for the page language');
    assert.equal(def.lang, 'en-US');
    assert.equal(def.default, true);
    const host = document.createElement('section');
    document.body.appendChild(host);
    window.ReadAloudSettings.fillControls(host);
    // readaloud-6: Language + Voice instead of optgroups
    const langSelect = document.getElementById('hr-readaloud-language');
    const voiceSelect = document.getElementById('hr-readaloud-voice');
    assert.ok(langSelect, 'Language control missing');
    assert.ok(voiceSelect, 'Voice control missing');
    const voiceTexts = (voiceSelect.querySelectorAll('option') || [])
        .map((o) => String(o.textContent || o._text || '')).join('|');
    assert.ok(voiceTexts.indexOf('English US A') !== -1, 'page-lang voices missing: ' + voiceTexts);
    assert.equal(voiceSelect.querySelectorAll('optgroup').length, 0);
});

// b1-fix (docs/PLANS/done/ide-phone/2026-09-22-b1-fix-the-diagnostics-line-lands-in-the-page-grid.md):
// body.ide is a CSS grid, so a line appended to <body> takes a grid row and
// collapses the IDE. A voice select with no parent must never host on body.
test('populateVoiceSelect on a parentless select never paints onto document.body', () => {
    installDom();
    mockSpeech({
        voices: [
            { name: 'English US A', lang: 'en-US', voiceURI: 'en-US-a', default: true },
            { name: 'English UK A', lang: 'en-GB', voiceURI: 'en-GB-a', default: false },
        ],
    });
    document.documentElement.lang = 'en-US';
    loadRow();
    loadReadAloud();
    // Match the real page at Settings open: no speech line exists anywhere under
    // <body> yet, so a body host has nothing to update and would append.
    ['.hr-speech-diagnostics', '.hr-speech-honesty', '.hr-speech-lang-absent'].forEach((q) => {
        document.body.querySelectorAll(q).forEach((n) => n.remove());
    });
    assert.equal(document.body.querySelector('.hr-speech-diagnostics'), null);
    const before = document.body.children.length;
    const sel = document.createElement('select');
    window.ReadAloudSettings.populateVoiceSelect(sel, null);
    const speechOnBody = document.body.children
        .filter((c) => String(c.className || '').indexOf('hr-speech-') !== -1);
    assert.deepEqual(speechOnBody.map((c) => String(c.className)), [],
        'a speech line was appended straight to document.body');
    assert.equal(document.body.children.length, before, 'document.body gained a child');
    assert.ok(sel.querySelectorAll('option').length > 0, 'the parentless select was not filled');
});

test('Model sheet hosts a Speech group with Preview until PF-3 lands', () => {
    installDom();
    const { uttered } = mockSpeech();
    loadRow();
    loadReadAloud();
    window.ReadAloud.mountModelSheet();
    const group = document.getElementById('hr-readaloud-speech');
    assert.ok(group, 'Speech group was not mounted on the Model sheet');
    assert.match(group.textContent, /Speech/, 'group is not labeled Speech');
    assert.ok(document.getElementById('hr-readaloud-rate'), 'speed control missing');
    assert.ok(document.getElementById('hr-readaloud-pitch'), 'pitch control missing');
    assert.ok(document.getElementById('hr-readaloud-volume'), 'volume control missing');
    const preview = document.getElementById('hr-readaloud-preview');
    assert.ok(preview, 'Preview button missing');
    window.ReadAloudSettings.set({ rate: 1.4 });
    preview.click();
    assert.ok(uttered.length >= 1, 'Preview did not speak');
    assert.equal(uttered[0].text, window.ReadAloudSettings.PREVIEW_SENTENCE,
        'Preview did not speak the fixed sentence');
    assert.equal(uttered[0].rate, 1.4, 'Preview ignored the current rate');
});

test('Read tool cards aloud, default off, reads the card when on', () => {
    const { chatHistory } = installDom();
    const { uttered, synth } = mockSpeech();
    loadRow();
    loadReadAloud();
    window.ReadAloud.setPauseScheduler((ms, fn) => { fn(); return 1; });
    assert.equal(window.ReadAloud.includeTools(), false, 'includeTools defaulted on');
    const turn = plantAssistant(chatHistory, {
        reply: 'The sky is blue.',
        toolCard: {
            name: 'search',
            input: 'query about cats',
            result: 'found three pages\nsecond line ignored',
        },
    });
    window.MessageActions.mountTurn(turn);
    playButton(turn).click();
    drainSpeech(uttered, synth);
    let spoken = uttered.map((u) => u.text).join(' ');
    assert.equal(/query about cats/.test(spoken), false, 'tool card was read with the toggle off');
    uttered.length = 0;
    window.ReadAloudSettings.set({ includeTools: true });
    assert.equal(window.ReadAloud.includeTools(), true);
    playButton(turn).click();
    drainSpeech(uttered, synth);
    spoken = uttered.map((u) => u.text).join(' ');
    assert.match(spoken, /search/i);
    assert.match(spoken, /input:/);
    assert.match(spoken, /query about cats/);
    assert.match(spoken, /result:/);
    assert.match(spoken, /found three pages/);
    assert.equal(/second line ignored/.test(spoken), false);
});

test('Play stays Play on click until utterance onstart (not the click alone)', () => {
    const { chatHistory } = installDom();
    const { uttered, synth } = mockSpeech();
    loadRow();
    loadReadAloud();
    const turn = plantAssistant(chatHistory, { reply: 'wait for start' });
    window.MessageActions.mountTurn(turn);
    playButton(turn).click();
    /* readaloud-10 D4: the engine holds the utterance as pending until its start event. */
    assert.equal(uttered.length, 1, 'speak was not called');
    assert.equal(synth.pending, true, 'the engine was not holding the utterance');
    assert.equal(typeof uttered[0].onstart, 'function',
        'utterance has no onstart; Stop cannot follow the speech event');
    assertIdle(turn, 'before onstart');
});

test('Play becomes Stop on utterance onstart, Play again on onend', () => {
    const { chatHistory } = installDom();
    const { uttered, synth } = mockSpeech();
    loadRow();
    loadReadAloud();
    const turn = plantAssistant(chatHistory, { reply: 'flip both ways' });
    window.MessageActions.mountTurn(turn);
    playButton(turn).click();
    assert.equal(typeof uttered[0].onstart, 'function',
        'utterance has no onstart; Stop cannot follow the speech event');
    fireOnstart(uttered);
    assert.equal(synth.speaking, true);
    assertSpeaking(turn, 'onstart');
    synth.speaking = false;
    uttered[0].onend();
    assertIdle(turn, 'onend');
});

test('Stop becomes Play on cancel too', () => {
    const { chatHistory } = installDom();
    const { uttered, synth } = mockSpeech();
    loadRow();
    loadReadAloud();
    const turn = plantAssistant(chatHistory, { reply: 'cancel me' });
    window.MessageActions.mountTurn(turn);
    playButton(turn).click();
    assert.equal(typeof uttered[0].onstart, 'function',
        'utterance has no onstart; cancel cannot follow the speech event');
    uttered[0].onstart();
    assertSpeaking(turn, 'before cancel');
    synth.cancel();
    assert.equal(synth.speaking, false, 'cancel left speechSynthesis speaking');
    assertIdle(turn, 'cancel');
});

function loadSheetAndKebab() {
    eval(read('js', 'components', 'kebab-menu.js'));
    eval(read('js', 'components', 'phone-message-actions.js'));
}

function sheetSummary(turn) {
    return window.PhoneMessageActions.sheetItemsFor(turn).map((it) => it.action + ':' + it.label);
}

test('adjustSheetItems splice operands are play, pause, and stop_readaloud -- not stop', () => {
    /* readaloud-7 (sec-9): the cluster moved to read-aloud-controls.js. */
    const src = read('js', 'components', 'read-aloud-controls.js');
    const start = src.indexOf('function adjustSheetItems');
    const end = src.indexOf('function wrapSurfaces');
    assert.ok(start !== -1 && end > start, 'adjustSheetItems is missing');
    const fn = src.slice(start, end);
    assert.match(fn, /action === 'play'/,
        'play operand missing; idle Play would not splice into the playback cluster');
    assert.match(fn, /action === 'pause'/,
        'pause operand missing; a Pause item would sit beside the spliced cluster');
    assert.ok(/action === STOP_READALOUD/.test(fn) || /action === 'stop_readaloud'/.test(fn),
        'stop_readaloud operand missing; read-aloud Stop would not join the cluster');
    assert.match(src, /STOP_READALOUD = 'stop_readaloud'|action === 'stop_readaloud'/,
        'read-aloud Stop id is not stop_readaloud');
    assert.equal(/action === 'stop'/.test(fn.replace(/STOP_READALOUD/g, 'X').replace(/stop_readaloud/g, 'X')), false,
        'adjustSheetItems still treats MENU_DEFS stop as read-aloud Stop');
});

test('registerAction does not overwrite Stop generation (register id operand)', () => {
    installDom();
    mockSpeech();
    loadRow();
    loadReadAloud();
    assert.equal(window.MessageActions.ROW_DEFS.stop.label, 'Stop generation',
        'read-aloud registerAction stole ROW_DEFS.stop');
    assert.equal(window.MessageActions.ROW_DEFS.stop.action, 'stop');
    assert.equal(typeof window.MessageActions.ROW_DEFS.stop.handler, 'undefined',
        'Stop generation gained a read-aloud handler');
    assert.equal(window.MessageActions.ROW_DEFS.stop_readaloud.action, 'stop_readaloud',
        'read-aloud Stop did not register under stop_readaloud');
    assert.equal(typeof window.MessageActions.ROW_DEFS.stop_readaloud.handler, 'function',
        'read-aloud Stop has no handler under the new id');
});

test('a live streaming-cursor sheet keeps Stop generation and does not inject Play', () => {
    const { chatHistory } = installDom();
    mockSpeech();
    loadRow();
    loadSheetAndKebab();
    loadReadAloud();
    const turn = plantAssistant(chatHistory, { id: 'ai-stream', reply: 'partial', streaming: true });
    const items = window.PhoneMessageActions.sheetItemsFor(turn);
    const got = sheetSummary(turn);
    assert.ok(items.some((it) => it.action === 'stop' && it.label === 'Stop generation'),
        'streaming sheet lost Stop generation; got ' + JSON.stringify(got));
    assert.equal(items.filter((it) => it.action === 'play').length, 0,
        'wrap replaced Stop generation with Play; got ' + JSON.stringify(got));
    assert.equal(items.filter((it) => it.action === 'stop_readaloud').length, 0,
        'streaming sheet listed read-aloud Stop; got ' + JSON.stringify(got));
});

test('a tool-approval-card sheet keeps Stop generation beside Play (approval operand)', () => {
    const { chatHistory } = installDom();
    mockSpeech();
    loadRow();
    loadSheetAndKebab();
    loadReadAloud();
    const turn = plantAssistant(chatHistory, { id: 'ai-appr', reply: 'waiting on tool', approval: true });
    const items = window.PhoneMessageActions.sheetItemsFor(turn);
    const got = sheetSummary(turn);
    assert.ok(items.some((it) => it.action === 'play' && it.label === 'Play'),
        'approval sheet omitted Play; got ' + JSON.stringify(got));
    assert.ok(items.some((it) => it.action === 'stop' && it.label === 'Stop generation'),
        'approval sheet lost Stop generation; got ' + JSON.stringify(got));
});

test('a data-pending-approval sheet keeps Stop generation beside Play (pending operand)', () => {
    const { chatHistory } = installDom();
    mockSpeech();
    loadRow();
    loadSheetAndKebab();
    loadReadAloud();
    const turn = plantAssistant(chatHistory, {
        id: 'ai-pend',
        reply: 'waiting on approval',
        pendingApproval: true,
    });
    const items = window.PhoneMessageActions.sheetItemsFor(turn);
    const got = sheetSummary(turn);
    assert.ok(items.some((it) => it.action === 'play' && it.label === 'Play'),
        'pending-approval sheet omitted Play; got ' + JSON.stringify(got));
    assert.ok(items.some((it) => it.action === 'stop' && it.label === 'Stop generation'),
        'pending-approval sheet lost Stop generation; got ' + JSON.stringify(got));
});

test('read-aloud Stop and Stop generation act independently when both present', () => {
    const { chatHistory } = installDom();
    const { uttered, synth } = mockSpeech();
    loadRow();
    loadSheetAndKebab();
    loadReadAloud();
    let genStops = 0;
    window.stopGeneration = function () { genStops += 1; };
    const turn = plantAssistant(chatHistory, { id: 'ai-both', reply: 'waiting on tool', approval: true });
    window.ReadAloud.play(turn);
    fireOnstart(uttered);
    assert.equal(window.ReadAloud.playbackState(turn), 'speaking', 'setup: not speaking');
    const items = window.PhoneMessageActions.sheetItemsFor(turn);
    const got = sheetSummary(turn);
    assert.ok(items.some((it) => it.action === 'pause' && it.label === 'Pause'),
        'speaking approval sheet omitted Pause; got ' + JSON.stringify(got));
    assert.ok(items.some((it) => it.action === 'stop_readaloud' && it.label === 'Stop'),
        'speaking approval sheet omitted read-aloud Stop; got ' + JSON.stringify(got));
    assert.ok(items.some((it) => it.action === 'stop' && it.label === 'Stop generation'),
        'speaking approval sheet omitted Stop generation; got ' + JSON.stringify(got));

    window.PhoneMessageActions.openSheet(turn);
    const genBtn = document.getElementById('hr-msg-sheet-body')
        .querySelector('[data-action="stop"]');
    assert.ok(genBtn, 'sheet did not render Stop generation; got ' + JSON.stringify(got));
    genBtn.click();
    assert.equal(genStops, 1, 'Stop generation tap did not call stopGeneration');
    assert.equal(window.ReadAloud.playbackState(turn), 'speaking',
        'Stop generation tap cancelled read-aloud');
    assert.equal(synth.speaking, true, 'Stop generation tap cancelled speechSynthesis');

    window.PhoneMessageActions.openSheet(turn);
    const raBtn = document.getElementById('hr-msg-sheet-body')
        .querySelector('[data-action="stop_readaloud"]');
    assert.ok(raBtn, 'sheet did not render read-aloud Stop after reopen');
    raBtn.click();
    assert.equal(genStops, 1, 'read-aloud Stop tap also called stopGeneration');
    assert.equal(window.ReadAloud.playbackState(turn), 'idle',
        'read-aloud Stop did not return to Idle');
});

test('read-aloud Stop under stop_readaloud still cancels and returns to Idle', () => {
    const { chatHistory } = installDom();
    const { uttered, synth } = mockSpeech();
    loadRow();
    loadReadAloud();
    let genStops = 0;
    window.stopGeneration = function () { genStops += 1; };
    const turn = plantAssistant(chatHistory, { reply: 'cancel under new id' });
    window.MessageActions.mountTurn(turn);
    playButton(turn).click();
    fireOnstart(uttered);
    assertSpeaking(turn, 'before Stop');
    actionBtn(turn, 'stop_readaloud').click();
    assert.equal(synth.speaking, false, 'read-aloud Stop left speechSynthesis speaking');
    assertIdle(turn, 'after Stop');
    assert.equal(genStops, 0, 'read-aloud Stop called stopGeneration');
});


/* ---- readaloud-5: speech settings must take effect ---- */

test('readaloud-5: resolveVoice exact URI returns source saved', () => {
    installDom();
    mockSpeech();
    document.documentElement.lang = 'en-US';
    loadRow();
    loadReadAloud();
    const r = window.ReadAloudSettings.resolveVoice('en-GB-x');
    assert.equal(r.source, 'saved');
    assert.equal(r.voice.voiceURI, 'en-GB-x');
});

test('readaloud-5: resolveVoice name+lang returns saved-by-name when URI changed', () => {
    installDom();
    mockSpeech();
    document.documentElement.lang = 'en-US';
    loadRow();
    loadReadAloud();
    const r = window.ReadAloudSettings.resolveVoice('English US');
    assert.equal(r.source, 'saved-by-name');
    assert.equal(r.voice.name, 'English US');
    assert.equal(r.voice.lang, 'en-US');
});

test('readaloud-5: resolveVoice name-only returns saved-by-name', () => {
    installDom();
    mockSpeech();
    document.documentElement.lang = 'fr-FR';
    loadRow();
    loadReadAloud();
    const r = window.ReadAloudSettings.resolveVoice('English UK');
    assert.equal(r.source, 'saved-by-name');
    assert.equal(r.voice.name, 'English UK');
});

test('readaloud-5: resolveVoice nothing found returns none or default-for-lang', () => {
    installDom();
    mockSpeech();
    document.documentElement.lang = 'en-US';
    loadRow();
    loadReadAloud();
    const miss = window.ReadAloudSettings.resolveVoice('no-such-voice-xyz');
    assert.equal(miss.source, 'default-for-lang');
    assert.ok(miss.voice, 'expected language default');

    installDom();
    mockSpeech({ voices: [] });
    loadRow();
    loadReadAloud();
    const none = window.ReadAloudSettings.resolveVoice('anything');
    assert.equal(none.source, 'none');
    assert.equal(none.voice, null);
});

test('readaloud-5: utterance.lang follows resolved voice not document lang', () => {
    const { chatHistory } = installDom();
    const { uttered } = mockSpeech();
    document.documentElement.lang = 'fr-FR';
    loadRow();
    loadReadAloud();
    window.ReadAloudSettings.set({ voiceURI: 'en-GB-x' });
    const turn = plantAssistant(chatHistory, { reply: 'Hello voice lang.' });
    window.MessageActions.mountTurn(turn);
    playButton(turn).click();
    assert.ok(uttered[0], 'no utterance');
    assert.equal(uttered[0].voice && uttered[0].voice.voiceURI, 'en-GB-x');
    assert.equal(uttered[0].lang, 'en-GB',
        'document fr-FR must not override voice lang; got ' + uttered[0].lang);
});

test('readaloud-5: empty then voiceschanged fills the picker', () => {
    installDom();
    const { synth } = mockSpeech({ voices: [] });
    loadRow();
    loadReadAloud();
    const host = document.createElement('section');
    document.body.appendChild(host);
    window.ReadAloudSettings.fillControls(host);
    const select = document.getElementById('hr-readaloud-voice')
        || host.querySelector('select.hr-speech-select');
    assert.ok(select, 'picker missing');
    const loadingOpt = (select.children || [])[0];
    assert.ok(loadingOpt, 'loading option missing');
    assert.match(String(loadingOpt.textContent || loadingOpt._text || ''), /Loading voices/,
        'expected Loading voices...; got ' + String(loadingOpt.textContent || loadingOpt._text || ''));
    assert.equal(select.disabled, true);
    synth.setVoices([
        { name: 'English US', lang: 'en-US', voiceURI: 'en-US-x', default: true },
    ]);
    synth.dispatchVoicesChanged();
    assert.equal(select.disabled, false, 'picker stayed disabled after voiceschanged');
    {
        const texts = (select.children || []).map((o) => String(o.textContent || o._text || '')).join('|');
        assert.equal(/Loading voices/.test(texts), false, 'still loading: ' + texts);
        assert.ok(texts.indexOf('English US') !== -1, 'voice not listed: ' + texts);
    }
});

test('readaloud-5: never-firing voiceschanged poll fills the picker', async () => {
    installDom();
    const { synth } = mockSpeech({ voices: [] });
    loadRow();
    loadReadAloud();
    const host = document.createElement('section');
    document.body.appendChild(host);
    window.ReadAloudSettings.fillControls(host);
    const select = document.getElementById('hr-readaloud-voice')
        || host.querySelector('select.hr-speech-select');
    {
        const loadingOpt = (select.children || [])[0];
        assert.ok(loadingOpt, 'loading option missing');
        assert.match(String(loadingOpt.textContent || loadingOpt._text || ''), /Loading voices/);
    }
    synth.setVoices([
        { name: 'Polled', lang: 'en-US', voiceURI: 'polled-x', default: true },
    ]);
    await new Promise((r) => setTimeout(r, 350));
    {
        const texts = (select.children || []).map((o) => String(o.textContent || o._text || '')).join('|');
        assert.ok(texts.indexOf('Polled') !== -1, 'poll path did not fill; got ' + texts);
    }
});

test('readaloud-5: permanently empty list shows No voices available', async () => {
    installDom();
    mockSpeech({ voices: [] });
    loadRow();
    loadReadAloud();
    const host = document.createElement('section');
    document.body.appendChild(host);
    window.ReadAloudSettings.fillControls(host);
    const select = document.getElementById('hr-readaloud-voice')
        || host.querySelector('select.hr-speech-select');
    /* readaloud-7: this waited a fixed 3200 ms for a 3000 ms budget spent as
       twelve 250 ms timer ticks. Measured on this machine the give-up lands at
       3099-3160 ms, so timer drift alone failed it 2 runs in 6. Wait for the
       outcome (bounded) instead; the assertion is unchanged. */
    const optionTexts = () => (select.children || [])
        .map((o) => String(o.textContent || o._text || '')).join('|');
    const deadline = Date.now() + 4500;
    while (!/No voices available/.test(optionTexts()) && Date.now() < deadline) {
        await new Promise((r) => setTimeout(r, 50));
    }
    {
        const texts = optionTexts();
        assert.match(texts, /No voices available/, 'expected No voices available; got ' + texts);
    }
    assert.equal(select.disabled, true);
});

test('readaloud-5: one voiceschanged listener across three remounts', () => {
    installDom();
    const { synth } = mockSpeech({ voices: [] });
    loadRow();
    loadReadAloud();
    for (let i = 0; i < 3; i++) {
        window.ReadAloudSettings.unmountModelSheet();
        window.ReadAloud.mountModelSheet();
    }
    assert.ok(synth.listenerCount('voiceschanged') <= 1,
        'listener leak: ' + synth.listenerCount('voiceschanged') + ' voiceschanged handlers');
});

test('readaloud-5: unresolvable saved voice shows not-available and Using instead', () => {
    installDom();
    mockSpeech();
    loadRow();
    loadReadAloud();
    window.ReadAloudSettings.set({ voiceURI: 'gone-uri-from-last-session' });
    const host = document.createElement('section');
    document.body.appendChild(host);
    window.ReadAloudSettings.fillControls(host);
    const select = document.getElementById('hr-readaloud-voice')
        || host.querySelector('select.hr-speech-select');
    {
        const texts = (select.children || []).map((o) => String(o.textContent || o._text || '')).join('|');
        assert.match(texts, /not available on this device/, 'missing not-available option; got ' + texts);
    }
    let fb = document.getElementById('hr-readaloud-voice-fallback')
        || host.querySelector('.hr-speech-voice-fallback');
    if (!fb) {
        fb = (host.children || []).find((n) => (n.className || '').indexOf('hr-speech-voice-fallback') !== -1) || null;
    }
    assert.ok(fb, 'fallback line missing; classes=' + (host.children || []).map((n) => n.className).join(','));
    assert.match(String(fb.textContent || fb._text || ''), /Using .+ instead/);
});

test('readaloud-5: preview cancels pending before speak and queues exactly one', () => {
    const { chatHistory } = installDom();
    const { uttered, synth, cancelCalls } = mockSpeech();
    loadRow();
    loadReadAloud();
    const turn = plantAssistant(chatHistory, { reply: 'Reply text one. Reply text two.' });
    window.MessageActions.mountTurn(turn);
    playButton(turn).click();
    assert.ok(uttered.length >= 1, 'reply did not start');
    const beforePreview = uttered.length;
    const cancelsBefore = cancelCalls.length;
    window.ReadAloud.preview();
    assert.ok(cancelCalls.length > cancelsBefore, 'preview did not cancel pending first');
    const previewOnes = uttered.slice(beforePreview);
    assert.equal(previewOnes.length, 1, 'preview queued ' + previewOnes.length + ' utterances');
    assert.equal(previewOnes[0].text, window.ReadAloudSettings.PREVIEW_SENTENCE);
    assert.equal(window.ReadAloud.isPreviewing(), true);
    assert.equal(window.ReadAloud.playbackState(turn), 'idle',
        'preview must not leave reply mode speaking');
    assert.ok(synth);
});

test('readaloud-5: starting reply cancels running preview and vice versa', () => {
    const { chatHistory } = installDom();
    const { uttered, cancelCalls } = mockSpeech();
    loadRow();
    loadReadAloud();
    const turn = plantAssistant(chatHistory, { reply: 'The real reply body.' });
    window.MessageActions.mountTurn(turn);
    window.ReadAloud.preview();
    assert.equal(window.ReadAloud.isPreviewing(), true);
    const afterPreview = uttered.length;
    const cancels = cancelCalls.length;
    playButton(turn).click();
    assert.ok(cancelCalls.length > cancels, 'Play did not cancel preview');
    assert.equal(window.ReadAloud.isPreviewing(), false);
    assert.ok(uttered.length > afterPreview, 'Play did not speak reply');
    assert.equal(uttered[uttered.length - 1].text.indexOf('This is how the current voice'), -1,
        'Play spoke the preview sentence');
    assert.match(uttered[uttered.length - 1].text, /real reply/i);

    window.ReadAloud.preview();
    assert.equal(window.ReadAloud.isPreviewing(), true);
    assert.equal(window.ReadAloud.playbackState(turn), 'idle');
});

test('readaloud-5: wedge detector cancels then speaks when engine stuck without utterance', () => {
    const { chatHistory } = installDom();
    const { uttered, synth, cancelCalls } = mockSpeech();
    loadRow();
    loadReadAloud();
    const turn = plantAssistant(chatHistory, { reply: 'Unwedge me please.' });
    window.MessageActions.mountTurn(turn);
    synth.speaking = true;
    synth._current = null;
    const cancels = cancelCalls.length;
    playButton(turn).click();
    assert.ok(cancelCalls.length > cancels, 'wedge did not cancel');
    assert.ok(uttered.length >= 1, 'Play stayed a no-op after wedge');
    assert.match(uttered[uttered.length - 1].text, /Unwedge/);
});

test('readaloud-5: changed pitch volume and voice reach the next utterance', () => {
    const { chatHistory } = installDom();
    const { uttered, synth } = mockSpeech();
    loadRow();
    loadReadAloud();
    window.ReadAloud.setPauseScheduler((ms, fn) => { fn(); return 1; });
    const turn = plantAssistant(chatHistory, { reply: 'Chunk one. Chunk two.' });
    window.MessageActions.mountTurn(turn);
    playButton(turn).click();
    assert.equal(uttered[0].pitch, 1);
    assert.equal(uttered[0].volume, 1);
    window.ReadAloudSettings.set({ pitch: 1.6, volume: 0.4, voiceURI: 'en-GB-x' });
    drainSpeech(uttered, synth);
    assert.ok(uttered.length >= 2, 'second utterance missing');
    assert.equal(uttered[1].pitch, 1.6, 'pitch did not reach next utterance');
    assert.equal(uttered[1].volume, 0.4, 'volume did not reach next utterance');
    assert.equal(uttered[1].voice && uttered[1].voice.voiceURI, 'en-GB-x',
        'voice did not reach next utterance');
});

test('readaloud-5: diagnostics line shows resolved voice language and count', () => {
    installDom();
    mockSpeech();
    loadRow();
    loadReadAloud();
    window.ReadAloud.mountModelSheet();
    const diag = document.getElementById('hr-readaloud-diagnostics')
        || document.querySelector('.hr-speech-diagnostics');
    assert.ok(diag, 'diagnostics line missing');
    // speechdiag D4 reworded the line for a person: "Voice: <name> | <lang> | N voices on this computer".
    assert.match(diag.textContent, /^Voice: /);
    assert.match(diag.textContent, / \| [a-z]{2}[-_][A-Za-z]{2} \| /);
    assert.match(diag.textContent, /\d+ voices? on this (computer|phone)/);
});

test('readaloud-5: language-level device uses flat Language and voice list', () => {
    installDom();
    // readaloud-6: language-level means exactly one voice for the PAGE language
    mockSpeech({
        voices: [
            { name: 'English US', lang: 'en-US', voiceURI: 'en-US-x', default: true },
            { name: 'French', lang: 'fr-FR', voiceURI: 'fr-FR-x', default: false },
            { name: 'Spanish', lang: 'es-ES', voiceURI: 'es-ES-x', default: false },
        ],
    });
    document.documentElement.lang = 'en';
    loadRow();
    loadReadAloud();
    assert.equal(window.ReadAloudSettings.isLanguageLevelDevice(), true);
    const host = document.createElement('section');
    document.body.appendChild(host);
    window.ReadAloudSettings.fillControls(host);
    const select = host.querySelector('#hr-readaloud-voice')
        || host.querySelector('select.hr-speech-select')
        || document.getElementById('hr-readaloud-voice');
    assert.ok(select, 'voice select missing');
    assert.equal(select.querySelectorAll('optgroup').length, 0,
        'single page-lang voice must not use optgroups');
    let note = document.getElementById('hr-readaloud-honesty')
        || host.querySelector('.hr-speech-honesty');
    if (!note) {
        note = (host.children || []).find((n) => (n.className || '').indexOf('hr-speech-honesty') !== -1) || null;
    }
    assert.ok(note, 'pitch/speed note missing; host classes=' +
        (host.children || []).map((n) => n.className).join(','));
    assert.match(String(note.textContent || note._text || ''), /pitch and speed/i);
});

test('readaloud-5: voiceDisplayName appends vendor when provided', () => {
    installDom();
    mockSpeech({
        voices: [
            { name: 'English (United States)', lang: 'en-US', voiceURI: 'com.google.en_US', default: true },
        ],
    });
    loadRow();
    loadReadAloud();
    const v = window.ReadAloudSettings.voices()[0];
    const label = window.ReadAloudSettings.voiceDisplayName(v);
    assert.match(label, /Google/);
});

/* ---- readaloud-6: voice picker is not a country picker ---- */

function android92VoicesFixture() {
    const voices = [];
    voices.push({ name: 'English United States', lang: 'en_US', voiceURI: 'en_US', default: false });
    voices.push({ name: 'English United Kingdom', lang: 'en_GB', voiceURI: 'en_GB', default: false });
    voices.push({ name: 'English Australia', lang: 'en_AU', voiceURI: 'en_AU', default: false });
    voices.push({ name: 'Spanish United States', lang: 'es_US', voiceURI: 'es_US', default: true });
    voices.push({ name: 'Spanish Mexico', lang: 'es_MX', voiceURI: 'es_MX', default: false });
    voices.push({ name: 'French France', lang: 'fr_FR', voiceURI: 'fr_FR', default: false });
    voices.push({ name: 'German Germany', lang: 'de_DE', voiceURI: 'de_DE', default: false });
    voices.push({ name: 'Italian Italy', lang: 'it_IT', voiceURI: 'it_IT', default: false });
    voices.push({ name: 'Portuguese Brazil', lang: 'pt_BR', voiceURI: 'pt_BR', default: false });
    voices.push({ name: 'Japanese Japan', lang: 'ja_JP', voiceURI: 'ja_JP', default: false });
    const pad = [
        'af_ZA','am_ET','ar_EG','ar_SA','bg_BG','bn_BD','ca_ES','cs_CZ','da_DK',
        'el_GR','es_AR','es_CO','es_ES','et_EE','fi_FI','fil_PH','fr_CA','gu_IN',
        'he_IL','hi_IN','hr_HR','hu_HU','id_ID','is_IS','jv_ID','km_KH','kn_IN',
        'ko_KR','lt_LT','lv_LV','ml_IN','mr_IN','ms_MY','my_MM','nb_NO','ne_NP',
        'nl_BE','nl_NL','pl_PL','pt_PT','ro_RO','ru_RU','si_LK','sk_SK','sl_SI',
        'sq_AL','sr_RS','sv_SE','sw_KE','ta_IN','te_IN','th_TH','tr_TR','uk_UA',
        'ur_PK','vi_VN','yue_HK','zh_CN','zh_HK','zh_TW','zu_ZA',
        'bs_BA','cy_GB','eu_ES','gl_ES','ka_GE','kk_KZ','lo_LA','mk_MK','mn_MN',
        'az_AZ','hy_AM','uz_UZ','pa_IN','as_IN','or_IN','sw_TZ','bn_IN','ta_LK'
    ];
    for (let i = 0; i < pad.length; i++) {
        const code = pad[i];
        voices.push({ name: 'Voice ' + code, lang: code, voiceURI: code, default: false });
    }
    return voices;
}

function fireChange(select) {
    const listeners = (select && select._listeners && select._listeners.change) || [];
    listeners.forEach((fn) => fn({ stopPropagation() {} }));
}

function langPrefixOf(lang) {
    return String(lang || '').split(/[-_]/)[0];
}

test('readaloud-6: 92-voice fixture classifies multi-voice and suppresses advice', () => {
    installDom();
    const voices = android92VoicesFixture();
    assert.ok(voices.length >= 85, 'fixture should be ~90 locales shape, got ' + voices.length);
    mockSpeech({ voices });
    document.documentElement.lang = 'en';
    loadRow();
    loadReadAloud();
    assert.equal(window.ReadAloudSettings.isLanguageLevelDevice(), false,
        'page en has several en_* voices; must NOT be single-voice advice mode');
    const host = document.createElement('section');
    document.body.appendChild(host);
    window.ReadAloudSettings.fillControls(host);
    const note = host.querySelector('.hr-speech-honesty')
        || document.getElementById('hr-readaloud-honesty');
    assert.equal(note, null, 'LANG_LEVEL_NOTE must not render on multi-en device');
    const langSelect = document.getElementById('hr-readaloud-language');
    assert.ok(langSelect, 'Language control missing for locale-organised multi-voice device');
});

test('readaloud-6: one-English-voice fixture still shows advice', () => {
    installDom();
    mockSpeech({
        voices: [
            { name: 'English US', lang: 'en_US', voiceURI: 'en_US', default: true },
            { name: 'Spanish US', lang: 'es_US', voiceURI: 'es_US', default: false },
            { name: 'French FR', lang: 'fr_FR', voiceURI: 'fr_FR', default: false },
        ],
    });
    document.documentElement.lang = 'en';
    loadRow();
    loadReadAloud();
    assert.equal(window.ReadAloudSettings.isLanguageLevelDevice(), true);
    const host = document.createElement('section');
    document.body.appendChild(host);
    window.ReadAloudSettings.fillControls(host);
    const note = host.querySelector('.hr-speech-honesty')
        || document.getElementById('hr-readaloud-honesty');
    assert.ok(note, 'advice line missing for genuine one-English-voice device');
    assert.match(String(note.textContent || note._text || ''), /pitch and speed/i);
});

test('readaloud-6: defaultVoice returns English when English exist but none default', () => {
    installDom();
    mockSpeech({ voices: android92VoicesFixture() });
    document.documentElement.lang = 'en';
    loadRow();
    loadReadAloud();
    const def = window.ReadAloudSettings.defaultVoice();
    assert.ok(def, 'defaultVoice returned null but English voices exist');
    assert.equal(langPrefixOf(def.lang), 'en',
        'defaultVoice crossed languages; got ' + (def && def.lang) + ' name=' + (def && def.name));
});

test('readaloud-6: defaultVoice returns null not foreign when page lang has none', () => {
    installDom();
    mockSpeech({
        voices: [
            { name: 'Spanish US', lang: 'es_US', voiceURI: 'es_US', default: true },
            { name: 'French FR', lang: 'fr_FR', voiceURI: 'fr_FR', default: false },
        ],
    });
    document.documentElement.lang = 'en';
    loadRow();
    loadReadAloud();
    const def = window.ReadAloudSettings.defaultVoice();
    assert.equal(def, null, 'defaultVoice must not return a foreign voice; got ' +
        (def && def.lang));
});

test('readaloud-6: foreign fallback labelled', () => {
    installDom();
    mockSpeech({
        voices: [
            { name: 'Spanish United States', lang: 'es_US', voiceURI: 'es_US', default: true },
            { name: 'French France', lang: 'fr_FR', voiceURI: 'fr_FR', default: false },
        ],
    });
    document.documentElement.lang = 'en';
    loadRow();
    loadReadAloud();
    const r = window.ReadAloudSettings.resolveVoice('', '');
    assert.equal(r.source, 'foreign-fallback', 'expected foreign-fallback, got ' + r.source);
    assert.ok(r.voice, 'foreign-fallback must still resolve a voice');
    assert.equal(langPrefixOf(r.voice.lang), 'es');
    const host = document.createElement('section');
    document.body.appendChild(host);
    window.ReadAloudSettings.fillControls(host);
    const diag = document.getElementById('hr-readaloud-diagnostics')
        || host.querySelector('.hr-speech-diagnostics');
    assert.ok(diag, 'diagnostics missing');
    const text = String(diag.textContent || diag._text || '');
    assert.match(text, /foreign|fell back|fallback|Spanish/i,
        'UI must name the foreign fallback language; got: ' + text);
});

test('readaloud-6: language control repopulates voice control', () => {
    installDom();
    mockSpeech({ voices: android92VoicesFixture() });
    document.documentElement.lang = 'en';
    loadRow();
    loadReadAloud();
    const host = document.createElement('section');
    document.body.appendChild(host);
    window.ReadAloudSettings.fillControls(host);
    const langSelect = document.getElementById('hr-readaloud-language');
    const voiceSelect = document.getElementById('hr-readaloud-voice');
    assert.ok(langSelect, 'Language control missing');
    assert.ok(voiceSelect, 'Voice control missing');
    const enValues = (voiceSelect.querySelectorAll('option') || []).map((o) => o.value).filter(Boolean);
    assert.ok(enValues.some((v) => langPrefixOf(v) === 'en' || String(v).indexOf('en') === 0),
        'English voices missing initially: ' + enValues.join(','));
    langSelect.value = 'es';
    fireChange(langSelect);
    const esValues = (voiceSelect.querySelectorAll('option') || []).map((o) => o.value).filter(Boolean);
    assert.ok(esValues.length >= 1, 'Spanish voices missing after language change');
    assert.ok(esValues.every((v) => langPrefixOf(v) === 'es' || String(v).indexOf('es') === 0),
        'after picking Spanish, voice control must only list es voices; got ' + esValues.join(','));
});

test('readaloud-6: selection round trip non-default voice reaches Play', () => {
    const { chatHistory } = installDom();
    // Spanish default + English Google voices (display name gets vendor suffix).
    // Pre-fix: after URI churn, name match fails on "Name -- Google" and
    // defaultVoice falls through to Spanish -- selection does not take effect.
    const voices = [
        { name: 'Spanish United States', lang: 'es_US', voiceURI: 'com.google.es_US', default: true },
        { name: 'English United States', lang: 'en_US', voiceURI: 'com.google.en_US', default: false },
        { name: 'English United Kingdom', lang: 'en_GB', voiceURI: 'com.google.en_GB', default: false },
        { name: 'French France', lang: 'fr_FR', voiceURI: 'com.google.fr_FR', default: false },
    ];
    const { uttered } = mockSpeech({ voices });
    document.documentElement.lang = 'en';
    loadRow();
    loadReadAloud();
    window.ReadAloud.setPauseScheduler((ms, fn) => { fn(); return 1; });

    const host = document.createElement('section');
    document.body.appendChild(host);
    window.ReadAloudSettings.fillControls(host);
    const voiceSelect = document.getElementById('hr-readaloud-voice');
    assert.ok(voiceSelect, 'voice select missing');

    const want = 'com.google.en_GB';
    const opts = voiceSelect.querySelectorAll('option') || [];
    let found = false;
    for (let oi = 0; oi < opts.length; oi++) {
        const match = opts[oi].value === want;
        opts[oi].selected = match;
        if (match) found = true;
    }
    assert.ok(found, 'en_GB option missing from voice picker');
    voiceSelect.value = want;
    fireChange(voiceSelect);
    assert.equal(window.ReadAloudSettings.get().voiceURI, want,
        'change handler did not persist voiceURI');

    const savedName = window.ReadAloudSettings.get().voiceName;
    assert.match(String(savedName), /English United Kingdom/,
        'expected English UK label from picker; got ' + savedName);
    assert.match(String(savedName), /Google/,
        'expected vendor-suffixed display name from picker; got ' + savedName);
    // URI churn with the exact label the picker saved.
    window.ReadAloudSettings.set({ voiceURI: 'stale-en-GB-uri', voiceName: savedName });

    const turn = plantAssistant(chatHistory, { reply: 'Hello from readaloud six.' });
    window.MessageActions.mountTurn(turn);
    playButton(turn).click();
    assert.ok(uttered.length >= 1, 'Play did not speak');
    const u = uttered[0];
    assert.ok(u.voice, 'utterance has no voice');
    assert.equal(u.voice.voiceURI, 'com.google.en_GB',
        'selection did not reach utterance; got URI=' +
        (u.voice && u.voice.voiceURI) + ' lang=' + u.lang + ' savedName=' + savedName);
    assert.equal(langPrefixOf(u.lang), 'en', 'utterance.lang must follow picked English voice');
});

test('readaloud-6: diagnostics CSS declares wrap containment', () => {
    const css = read('js', 'components', 'read-aloud.css');
    assert.match(css, /\.hr-speech-diagnostics[\s\S]*?overflow-wrap/,
        'diagnostics rule must set overflow-wrap');
    assert.match(css, /\.hr-speech-diagnostics[\s\S]*?max-width\s*:\s*100%/,
        'diagnostics rule must set max-width 100%');
});


test('readaloud-6: cross-language saved voice shows warning and reset clears it', () => {
    installDom();
    mockSpeech({
        voices: [
            { name: 'Spanish United States', lang: 'es_US', voiceURI: 'es_US', default: true },
            { name: 'English United States', lang: 'en_US', voiceURI: 'en_US', default: false },
            { name: 'English United Kingdom', lang: 'en_GB', voiceURI: 'en_GB', default: false },
        ],
    });
    document.documentElement.lang = 'en';
    loadRow();
    loadReadAloud();
    window.ReadAloudSettings.set({ voiceURI: 'es_US', voiceName: 'Spanish United States' });
    const host = document.createElement('section');
    document.body.appendChild(host);
    window.ReadAloudSettings.fillControls(host);
    const warn = document.getElementById('hr-readaloud-lang-warning')
        || host.querySelector('.hr-speech-lang-warning');
    assert.ok(warn, 'cross-language warning missing');
    assert.match(String(warn.textContent || warn._text || ''), /Spanish/i);
    assert.match(String(warn.textContent || warn._text || ''), /English/i);
    const reset = document.getElementById('hr-readaloud-reset-voice');
    assert.ok(reset, 'Reset voice control missing');
    assert.equal(!!reset.disabled, false, 'Reset should be enabled for foreign voice');
    reset.click();
    assert.equal(window.ReadAloudSettings.get().voiceURI, '', 'reset did not clear voiceURI');
    const after = window.ReadAloudSettings.resolveVoice(
        window.ReadAloudSettings.get().voiceURI,
        window.ReadAloudSettings.get().voiceName
    );
    assert.ok(after.voice, 're-resolve after reset returned no voice');
    assert.equal(langPrefixOf(after.voice.lang), 'en',
        'reset must re-resolve to English; got ' + after.voice.lang);
});

test('readaloud-6: same-language saved voice shows no warning', () => {
    installDom();
    mockSpeech({
        voices: [
            { name: 'English United States', lang: 'en_US', voiceURI: 'en_US', default: false },
            { name: 'English United Kingdom', lang: 'en_GB', voiceURI: 'en_GB', default: false },
            { name: 'Spanish United States', lang: 'es_US', voiceURI: 'es_US', default: true },
        ],
    });
    document.documentElement.lang = 'en';
    loadRow();
    loadReadAloud();
    window.ReadAloudSettings.set({ voiceURI: 'en_GB', voiceName: 'English United Kingdom' });
    const host = document.createElement('section');
    document.body.appendChild(host);
    window.ReadAloudSettings.fillControls(host);
    const warn = document.getElementById('hr-readaloud-lang-warning')
        || host.querySelector('.hr-speech-lang-warning');
    assert.equal(warn, null, 'same-language voice must not warn');
});

test('readaloud-6: one-time migration clears cross-language stranded pick', () => {
    installDom();
    mockSpeech({
        voices: [
            { name: 'Spanish United States', lang: 'es_US', voiceURI: 'es_US', default: true },
            { name: 'English United States', lang: 'en_US', voiceURI: 'en_US', default: false },
        ],
    });
    document.documentElement.lang = 'en';
    // Strand the LA: saved Spanish before modules load migration.
    localStorage.setItem(window.ReadAloudSettings ? 'hr.readAloud.settings' : 'hr.readAloud.settings',
        JSON.stringify({ voiceURI: 'es_US', voiceName: 'Spanish United States', rate: 1, pitch: 1.7, volume: 1 }));
    // Force reload of settings module state via set after load
    loadRow();
    loadReadAloud();
    // Seed stranded state then run migration explicitly
    window.ReadAloudSettings.set({ voiceURI: 'es_US', voiceName: 'Spanish United States', pitch: 1.7 });
    localStorage.removeItem('hr.readAloud.voiceMigrated');
    const result = window.ReadAloudSettings.migrateStrandedVoice();
    assert.ok(result && result.cleared, 'migration should clear stranded pick; got ' + JSON.stringify(result));
    assert.equal(window.ReadAloudSettings.get().voiceURI, '', 'voiceURI not cleared');
    const r = window.ReadAloudSettings.resolveVoice('', '');
    assert.equal(langPrefixOf(r.voice && r.voice.lang), 'en');
    const second = window.ReadAloudSettings.migrateStrandedVoice();
    assert.equal(!!(second && second.cleared), false, 'migration must not fire twice');
});

test('readaloud-6: pitch and speed reach utterance under foreign voice', () => {
    const { chatHistory } = installDom();
    const { uttered } = mockSpeech({
        voices: [
            { name: 'Spanish United States', lang: 'es_US', voiceURI: 'es_US', default: true },
            { name: 'English United States', lang: 'en_US', voiceURI: 'en_US', default: false },
        ],
    });
    document.documentElement.lang = 'en';
    loadRow();
    loadReadAloud();
    window.ReadAloud.setPauseScheduler((ms, fn) => { fn(); return 1; });
    window.ReadAloudSettings.set({
        voiceURI: 'es_US', voiceName: 'Spanish United States',
        rate: 1.5, pitch: 1.7,
    });
    const turn = plantAssistant(chatHistory, { reply: 'Squeaky check.' });
    window.MessageActions.mountTurn(turn);
    playButton(turn).click();
    assert.ok(uttered.length >= 1);
    assert.equal(uttered[0].voice && uttered[0].voice.voiceURI, 'es_US');
    assert.equal(uttered[0].rate, 1.5, 'rate did not reach foreign-voice utterance');
    assert.equal(uttered[0].pitch, 1.7, 'pitch did not reach foreign-voice utterance');
});

test('readaloud-6: diagnostics report last utterance pitch and rate', () => {
    installDom();
    mockSpeech({
        voices: [
            { name: 'English United States', lang: 'en_US', voiceURI: 'en_US', default: false },
            { name: 'Spanish United States', lang: 'es_US', voiceURI: 'es_US', default: true },
        ],
    });
    document.documentElement.lang = 'en';
    loadRow();
    loadReadAloud();
    localStorage.setItem('hr.readAloud.voiceMigrated', '1');
    window.ReadAloudSettings.set({ voiceURI: 'en_US', rate: 1.2, pitch: 0.8 });
    window.ReadAloud.mountModelSheet();
    window.ReadAloudSettings.recordLastUtterance({ rate: 1.2, pitch: 0.8, voiceURI: 'en_US', lang: 'en_US' });
    const diag = document.getElementById('hr-readaloud-diagnostics')
        || document.querySelector('.hr-speech-diagnostics');
    assert.ok(diag, 'diagnostics missing');
    const text = String(diag.textContent || diag._text || '');
    assert.match(text, /pitch 0\.8(?![\d])/i, 'diagnostics missing pitch; got ' + text);
    assert.match(text, /speed 1\.2(?![\d])/i, 'diagnostics missing speed; got ' + text);
});

test('B1: changing voice does not rebuild the open select (no grey panel tear-down)', () => {
    installDom();
    const voices = android92VoicesFixture();
    mockSpeech({ voices });
    document.documentElement.lang = 'en';
    loadRow();
    loadReadAloud();
    const host = document.createElement('section');
    document.body.appendChild(host);
    window.ReadAloudSettings.fillControls(host);
    const voiceSelect = document.getElementById('hr-readaloud-voice');
    assert.ok(voiceSelect, 'voice select missing');
    const beforeOpts = Array.from(voiceSelect.querySelectorAll('option'));
    assert.ok(beforeOpts.length >= 2, 'need multiple voice options; got ' + beforeOpts.length);
    let next = null;
    for (let i = 0; i < beforeOpts.length; i++) {
        const o = beforeOpts[i];
        if (!o.disabled && o.value && o.value !== voiceSelect.value) {
            next = o;
            break;
        }
    }
    assert.ok(next, 'no alternate voice option to pick');
    voiceSelect.value = next.value;
    for (let oi = 0; oi < beforeOpts.length; oi++) {
        beforeOpts[oi].selected = (beforeOpts[oi] === next);
    }
    fireChange(voiceSelect);
    const afterOpts = Array.from(voiceSelect.querySelectorAll('option'));
    assert.equal(afterOpts.length, beforeOpts.length,
        'voice change rebuilt the select option list (B1 grey-panel tear-down)');
    assert.strictEqual(afterOpts[0], beforeOpts[0],
        'first option node was replaced on voice change');
    assert.equal(window.ReadAloudSettings.get().voiceURI, next.value,
        'picked voiceURI was not saved');
});

test('B5: dropped same-turn speak at chunk boundary still completes the queue', async () => {
    const { chatHistory } = installDom();
    const { uttered, synth } = mockSpeech();
    const realSpeak = synth.speak.bind(synth);
    let speakCalls = 0;
    synth.speak = function (u) {
        speakCalls += 1;
        // First speak after an onend in the same turn is dropped (Chromium).
        // With defer, this sync path should not run during onend; deferred speak works.
        return realSpeak(u);
    };
    loadRow();
    loadReadAloud();
    window.ReadAloud.setPauseScheduler((ms, fn) => { fn(); return 1; });
    const turn = plantAssistant(chatHistory, {
        reply: 'Alpha one. Bravo two. Charlie three.',
    });
    window.MessageActions.mountTurn(turn);
    const planned = window.ReadAloud.chunksForTurn(turn);
    assert.ok(planned.length >= 3, 'need 3 chunks; got ' + planned.length);
    playButton(turn).click();
    fireOnstart(uttered);
    // End chunk 1; next speak must be deferred off this turn.
    const dropSpeak = synth.speak;
    let dropped = 0;
    synth.speak = function (u) {
        dropped += 1;
        // Simulate Chromium drop if called synchronously from onend stack:
        // (our defer means this should only run after await flush)
        return dropSpeak(u);
    };
    uttered[0].onend();
    assert.equal(window.ReadAloud.queueIndex(), 0,
        'pre-defer: index should still be 0 until deferred speakFrom runs');
    await new Promise((resolve) => setTimeout(resolve, 0));
    assert.ok(uttered.length >= 2, 'B5: second chunk never spoke after boundary; got ' + uttered.length);
    fireOnstart(uttered);
    assert.equal(window.ReadAloud.queueIndex(), 1, 'B5: not on chunk 2 after defer');
    uttered[uttered.length - 1].onend();
    await new Promise((resolve) => setTimeout(resolve, 0));
    fireOnstart(uttered);
    synth.speaking = false;
    synth.pending = false;
    synth._current = null;
    uttered[uttered.length - 1].onend();
    await new Promise((resolve) => setTimeout(resolve, 0));
    await new Promise((resolve) => setTimeout(resolve, 60));
    assertIdle(turn, 'B5: queue did not finish');
});

test('B6: spurious end while engine still speaking keeps Pause (Speaking)', async () => {
    const { chatHistory } = installDom();
    const { uttered, synth } = mockSpeech();
    loadRow();
    loadReadAloud();
    const turn = plantAssistant(chatHistory, { reply: 'Only one chunk here.' });
    window.MessageActions.mountTurn(turn);
    playButton(turn).click();
    fireOnstart(uttered);
    assertSpeaking(turn, 'before spurious end');
    // Spurious end: engine still speaking.
    synth.speaking = true;
    synth.pending = false;
    uttered[0].onend();
    await new Promise((resolve) => setTimeout(resolve, 0));
    assertSpeaking(turn, 'B6: spurious end flipped to Play while audio still playing');
    // Genuine end: engine idle.
    synth.speaking = false;
    synth.pending = false;
    // confirmEngineIdleThen polls every 50ms — wait a beat
    await new Promise((resolve) => setTimeout(resolve, 60));
    assertIdle(turn, 'B6: genuine idle end did not return to Play');
});


/* ---------------------------------------------------------------------------
 * readaloud-7: one engine error must not end the read.
 * Plan: docs/PLANS/done/ide-phone/2026-09-19-readaloud-7-the-read-cannot-survive-a-single-engine-error.md
 * Measured pre-fix behaviour (plan, Finding 1): every one of network,
 * synthesis-failed, audio-busy, interrupted and canceled stops a six-chunk
 * read at chunk 2 -- the first three tear the queue down, the last two stall
 * with the UI still claiming "speaking" over a silent engine.
 * ------------------------------------------------------------------------- */


/* NEGATIVE ARM -- written first. Decision 1 weakens the teardown path; this
 * is what stops it weakening too far. A read the user stopped stays stopped. */
test('readaloud-7: user Stop mid-read tears the queue down and is never resurrected', async () => {
    const { chatHistory } = installDom();
    const { uttered, synth } = mockSpeech();
    loadRow();
    loadReadAloud();
    window.ReadAloud.setPauseScheduler((ms, fn) => { fn(); return 1; });
    const turn = ra7Plant(chatHistory);
    playButton(turn).click();
    await ra7Tick();
    fireOnstart(uttered);
    synth.speaking = false;
    synth.pending = false;
    synth._current = null;
    uttered[0].onend();
    await ra7Tick();
    assert.ok(uttered.length >= 2, 'fixture never reached chunk 2; got ' + uttered.length);
    fireOnstart(uttered);
    synth.speaking = true;
    synth._current = uttered[uttered.length - 1];
    const before = uttered.length;
    const stop = actionBtn(turn, 'stop_readaloud');
    assert.ok(stop, 'Stop control missing while speaking');
    stop.click();
    await ra7Tick();
    await ra7Settle(80);
    assert.equal(uttered.length, before,
        'user Stop was resurrected: ' + (uttered.length - before) + ' extra utterance(s)');
    assertIdle(turn, 'readaloud-7: user Stop did not land Idle');
    assert.equal(window.ReadAloud.queueIndex(), 0, 'stopped read kept a queue position');
});

['network', 'synthesis-failed', 'audio-busy'].forEach((name) => {
    test('readaloud-7: one ' + name + ' error on chunk 2 of 6 still finishes all six', async () => {
        const { chatHistory } = installDom();
        const { uttered, synth } = mockSpeech();
        loadRow();
        loadReadAloud();
        window.ReadAloud.setPauseScheduler((ms, fn) => { fn(); return 1; });
        const turn = ra7Plant(chatHistory);
        playButton(turn).click();
        const ended = await ra7Drive(uttered, synth, { 1: name });
        assert.equal(ended.length, 6,
            name + ': read did not finish all six chunks; finished ' + ended.length
            + ' (' + JSON.stringify(ended) + ')');
        assert.ok(ended[5].indexOf('Foxtrot six') !== -1,
            name + ': last chunk spoken was ' + ended[5]);
        assertIdle(turn, 'readaloud-7 ' + name + ': read did not land Idle');
    });
});

['interrupted', 'canceled'].forEach((name) => {
    test('readaloud-7: ' + name + ' keeps its place, continues, and never leaves the UI speaking over a silent engine', async () => {
        const { chatHistory } = installDom();
        const { uttered, synth } = mockSpeech();
        loadRow();
        loadReadAloud();
        window.ReadAloud.setPauseScheduler((ms, fn) => { fn(); return 1; });
        const turn = ra7Plant(chatHistory);
        playButton(turn).click();
        const ended = await ra7Drive(uttered, synth, { 1: name });
        assert.equal(ended.length, 6,
            name + ': read stalled; finished ' + ended.length + ' chunks');
        assert.equal(synth.speaking, false, name + ': engine left speaking in the fixture');
        assert.notEqual(window.ReadAloud.playbackState(turn), 'speaking',
            name + ': UI still claims speaking while the engine is idle');
        assertIdle(turn, 'readaloud-7 ' + name + ': read did not land Idle');
    });
});

/* PRE-FIX ARM, kept in the suite as a sensitivity control: with the old
 * two-way error switch put back (teardown for most names, a silent return for
 * interrupted / canceled), this harness must reproduce the plan's Finding 1
 * table exactly -- 2 utterances spoken, then Idle or a stall. If it ever stops
 * reproducing it, the survival tests above no longer measure anything. */
[
    ['network', 'teardown'], ['synthesis-failed', 'teardown'], ['audio-busy', 'teardown'],
    ['interrupted', 'stall'], ['canceled', 'stall'],
].forEach(([name, exit]) => {
    test('readaloud-7 pre-fix arm: the old switch stops a ' + name + ' read at chunk 2 (' + exit + ')', async () => {
        const { chatHistory } = installDom();
        const { uttered, synth } = mockSpeech();
        loadRow();
        loadReadAloud();
        window.ReadAloud.setPauseScheduler((ms, fn) => { fn(); return 1; });
        window.ReadAloudQueue.onChunkError = function (state, ctx) {
            if (window.ReadAloudQueue.keepsPlace(ctx.error)) return 'stall';
            window.ReadAloud.stop();
            return 'teardown';
        };
        const turn = ra7Plant(chatHistory);
        playButton(turn).click();
        await ra7Drive(uttered, synth, { 1: name });
        assert.equal(uttered.length, 2,
            name + ': the harness no longer reproduces Finding 1; spoke ' + uttered.length);
        assert.equal(synth.speaking, false, name + ': engine should be idle');
        if (exit === 'teardown') {
            assertIdle(turn, 'pre-fix ' + name + ' should land Idle');
        } else {
            assert.equal(window.ReadAloud.playbackState(turn), 'speaking',
                name + ': the old switch should stall with the UI claiming speaking');
        }
    });
});

test('readaloud-7: an error raised while the engine is still settling waits for real idle, then continues', async () => {
    /* Decision 1 + 3: the error decides nothing while the engine still says
     * it is busy -- but a busy engine that goes quiet a few ticks later must
     * not leave the read stalled with the button claiming "speaking". */
    const { chatHistory } = installDom();
    const { uttered, synth } = mockSpeech();
    loadRow();
    loadReadAloud();
    window.ReadAloud.setPauseScheduler((ms, fn) => { fn(); return 1; });
    const turn = ra7Plant(chatHistory);
    playButton(turn).click();
    const ended = await ra7Drive(uttered, synth, { 1: 'network' }, 60, { busyAfterErrorMs: 120 });
    assert.equal(ended.length, 6,
        'a read whose engine settled late stalled after ' + ended.length + ' chunks');
    assertIdle(turn, 'readaloud-7 settling engine: read did not land Idle');
});

test('readaloud-7: a chunk that exhausts its retries is skipped, the read continues, and the row says so', async () => {
    const { chatHistory } = installDom();
    const { uttered, synth } = mockSpeech();
    loadRow();
    loadReadAloud();
    window.ReadAloud.setPauseScheduler((ms, fn) => { fn(); return 1; });
    const turn = ra7Plant(chatHistory);
    playButton(turn).click();
    const ended = await ra7Drive(uttered, synth, { 1: 'network', 2: 'network', 3: 'network' });
    assert.equal(ended.length, 5,
        'a dead chunk 2 should cost exactly one chunk; finished ' + ended.length
        + ' (' + JSON.stringify(ended) + ')');
    assert.ok(ended[0].indexOf('Alpha one') !== -1, 'chunk 1 missing from the read');
    assert.ok(ended[1].indexOf('Charlie three') !== -1,
        'read did not resume at chunk 3; got ' + ended[1]);
    assert.ok(ended[4].indexOf('Foxtrot six') !== -1, 'read did not reach the last chunk');
    const notice = ra7Notice(turn);
    assert.ok(/part 2 of 6/i.test(notice),
        'the row never told the user which part was skipped; row notice was: ' + notice);
    assertIdle(turn, 'readaloud-7 skip: read did not land Idle');
});

test('readaloud-7: a user Stop after a skipped part leaves no "Still reading" notice behind', async () => {
    const { chatHistory } = installDom();
    const { uttered, synth } = mockSpeech();
    loadRow();
    loadReadAloud();
    window.ReadAloud.setPauseScheduler((ms, fn) => { fn(); return 1; });
    const turn = ra7Plant(chatHistory);
    playButton(turn).click();
    /* Four steps: chunk 1 ends, chunk 2 fails three times and is skipped. */
    await ra7Drive(uttered, synth, { 1: 'network', 2: 'network', 3: 'network' }, 4);
    assert.ok(/Still reading/.test(ra7Notice(turn)),
        'fixture never produced the skip notice; row notice was: ' + ra7Notice(turn));
    assertSpeaking(turn, 'the read should still be going after the skip');
    actionBtn(turn, 'stop_readaloud').click();
    await ra7Settle(20);
    assertIdle(turn, 'Stop after a skip did not land Idle');
    assert.equal(ra7Notice(turn), '',
        'a stopped read still tells the user it is reading: ' + ra7Notice(turn));
    assert.ok(!turn.querySelector('.hr-msg-actions').classList.contains('hr-readaloud-has-notice'),
        'the row kept its notice class after Stop');
});

test('readaloud-7: a read that dies on its last chunk tells the user it stopped early', async () => {
    const { chatHistory } = installDom();
    const { uttered, synth } = mockSpeech();
    loadRow();
    loadReadAloud();
    window.ReadAloud.setPauseScheduler((ms, fn) => { fn(); return 1; });
    const turn = ra7Plant(chatHistory);
    playButton(turn).click();
    const ended = await ra7Drive(uttered, synth,
        { 5: 'network', 6: 'network', 7: 'network' });
    assert.equal(ended.length, 5,
        'the first five chunks should still have been read; finished ' + ended.length);
    const notice = ra7Notice(turn);
    assert.ok(/stopped early/i.test(notice),
        'ending mid-reply looked exactly like ending normally; row notice was: ' + notice);
    assert.ok(/part 6 of 6/i.test(notice),
        'the row never named where the read died; row notice was: ' + notice);
    assertIdle(turn, 'readaloud-7 give-up: read did not land Idle');
});

test('readaloud-7: an engine error raised while paused never resurrects the read', async () => {
    const { chatHistory } = installDom();
    const { uttered, synth } = mockSpeech();
    loadRow();
    loadReadAloud();
    window.ReadAloud.setPauseScheduler((ms, fn) => { fn(); return 1; });
    window.ReadAloud.setPauseStrategy('native');
    const turn = ra7Plant(chatHistory);
    playButton(turn).click();
    await ra7Tick();
    fireOnstart(uttered);
    assertSpeaking(turn, 'readaloud-7 pause: not speaking before Pause');
    const before = uttered.length;
    actionBtn(turn, 'pause').click();   /* the mock pause() raises interrupted */
    await ra7Tick();
    await ra7Settle(80);
    assertPaused(turn, 'readaloud-7: pause was eaten by the error handler');
    assert.equal(uttered.length, before,
        'the paused read spoke ' + (uttered.length - before) + ' extra utterance(s)');
});

test('readaloud-7: the retry state machine lives in its own module, loaded before the player', () => {
    const index = read('index.html');
    const queueAt = index.indexOf('js/components/read-aloud-queue.js');
    const raAt = index.indexOf('js/components/read-aloud.js');
    assert.ok(queueAt !== -1, 'index.html never loads read-aloud-queue.js (orphan module)');
    assert.ok(queueAt < raAt, 'the queue module must load before the player');
    installDom();
    mockSpeech();
    loadRow();
    loadReadAloud();
    assert.ok(window.ReadAloudQueue, 'ReadAloudQueue is not reachable after boot');
    assert.equal(window.ReadAloudQueue.MAX_RETRIES, 2,
        'decision 2: a failing chunk gets two retries before the read moves past it');
    assert.equal(window.ReadAloudQueue.CONFIRM_IDLE_BETWEEN_CHUNKS, false,
        'decision 5 is NOT in scope for readaloud-7 and must stay off');
    const lines = read('js', 'components', 'read-aloud.js').split('\n').length;
    assert.ok(lines <= 700,
        'sec-9: read-aloud.js must end this task at or under 700 lines; it is ' + lines);
});

test('readaloud-7: preview and every chat chunk still carry identical rate, pitch and voice', () => {
    const { chatHistory } = installDom();
    const { uttered, synth } = mockSpeech();
    loadRow();
    loadReadAloud();
    window.ReadAloud.setPauseScheduler((ms, fn) => { fn(); return 1; });
    window.ReadAloudSettings.set({ rate: 0.7, pitch: 0.6, voiceURI: 'en-US-x', voiceName: 'English US' });
    window.ReadAloud.preview();
    const preview = uttered[uttered.length - 1];
    assert.ok(preview, 'preview never spoke');
    const shape = (u) => [u.rate, u.pitch, u.volume, u.voice && u.voice.name, u.lang].join('|');
    const want = shape(preview);
    assert.equal(want, '0.7|0.6|1|English US|en-US',
        'preview utterance did not carry the saved settings; got ' + want);
    const before = uttered.length;
    const turn = ra7Plant(chatHistory);
    playButton(turn).click();
    drainSpeech(uttered, synth);
    const chunks = uttered.slice(before);
    assert.ok(chunks.length >= 6, 'chat read produced ' + chunks.length + ' utterances, wanted 6');
    const differing = chunks.filter((u) => shape(u) !== want).map(shape);
    assert.equal(differing.length, 0,
        'chat chunks diverged from the preview: ' + JSON.stringify(differing));
});

// speechdiag (docs/PLANS/done/ide-phone/2026-09-22-speechdiag-the-diagnostics-line-reads-like-a-bug.md):
// the line under the voice picker is read by a person, so it must read like a
// sentence, not a debug dump, and it must follow every voice/speed/pitch change.
function speechdiagText() {
    const diag = document.getElementById('hr-readaloud-diagnostics')
        || document.querySelector('.hr-speech-diagnostics');
    assert.ok(diag, 'diagnostics line missing');
    return String(diag.textContent || diag._text || '');
}

// The Settings screen path since b1-fix: the settings row owns the <select>,
// puts it in its control box, and saves through ReadAloudSettings.set().
function speechdiagSettingsRow(value) {
    const control = document.createElement('div');
    control.className = 'hr-setting-control';
    document.body.appendChild(control);
    const sel = document.createElement('select');
    control.appendChild(sel);
    window.ReadAloudSettings.populateVoiceSelect(sel, value);
    return { control, sel };
}

function speechdiagLoad(voices) {
    installDom();
    mockSpeech({ voices: voices || android92VoicesFixture() });
    document.documentElement.lang = 'en';
    loadRow();
    loadReadAloud();
    localStorage.setItem('hr.readAloud.voiceMigrated', '1');
}

test('speechdiag D1: parts are joined by " | " and no stray ? appears', () => {
    speechdiagLoad();
    window.ReadAloudSettings.set({ voiceURI: 'en_US', voiceName: 'English United States', rate: 1.7, pitch: 1.5 });
    speechdiagSettingsRow('en_US');
    const text = speechdiagText();
    assert.ok(text.indexOf(' | ') !== -1, 'parts must be separated by " | "; got: ' + text);
    const withoutName = text.split('English United States').join('');
    assert.equal(withoutName.indexOf('?'), -1, 'a ? outside the voice name; got: ' + text);
    for (let i = 0; i < text.length; i++) {
        assert.ok(text.charCodeAt(i) < 128, 'non-ASCII character at ' + i + ' in: ' + text);
    }
});

test('speechdiag D2: speed and pitch print at two decimals at most, trailing zeros dropped', () => {
    speechdiagLoad();
    window.ReadAloudSettings.set({ voiceURI: 'en_US', voiceName: 'English United States', rate: 1, pitch: 1 });
    speechdiagSettingsRow('en_US');
    // The engine hands the utterance back as float32: 1.7 reads 1.7000000476837158.
    window.ReadAloudSettings.recordLastUtterance({ rate: 1.7000000476837158, pitch: 1.5, voiceURI: 'en_US', lang: 'en_US' });
    let text = speechdiagText();
    assert.match(text, /speed 1\.7(?![\d])/, 'speed must read 1.7; got: ' + text);
    assert.match(text, /pitch 1\.5(?![\d])/, 'pitch must read 1.5; got: ' + text);
    assert.doesNotMatch(text, /\d\.\d{3,}/, 'no number may print more than two decimals; got: ' + text);
    window.ReadAloudSettings.recordLastUtterance({ rate: 1, pitch: 0.95, voiceURI: 'en_US', lang: 'en_US' });
    text = speechdiagText();
    assert.match(text, /speed 1(?![.\d])/, 'speed 1.0 must read "1"; got: ' + text);
    assert.match(text, /pitch 0\.95(?![\d])/, 'pitch must keep two decimals; got: ' + text);
});

test('speechdiag D3: the Settings line follows voice, speed and pitch changes', () => {
    speechdiagLoad();
    window.ReadAloudSettings.set({ voiceURI: 'en_US', voiceName: 'English United States', rate: 1, pitch: 1 });
    speechdiagSettingsRow('en_US');
    assert.match(speechdiagText(), /English United States/);
    // What settings-save.js writeReadaloud() does for each Settings row.
    window.ReadAloudSettings.set({ voiceURI: 'en_GB' });
    assert.match(speechdiagText(), /English United Kingdom/, 'line stale after a voice change: ' + speechdiagText());
    window.ReadAloudSettings.set({ rate: 1.3 });
    assert.match(speechdiagText(), /speed 1\.3(?![\d])/, 'line stale after a speed change: ' + speechdiagText());
    window.ReadAloudSettings.set({ pitch: 0.6 });
    assert.match(speechdiagText(), /pitch 0\.6(?![\d])/, 'line stale after a pitch change: ' + speechdiagText());
});

test('speechdiag D3: a speed/pitch change after a read is not masked by the last read', () => {
    speechdiagLoad();
    window.ReadAloudSettings.set({ voiceURI: 'en_US', voiceName: 'English United States', rate: 1.7, pitch: 1.5 });
    const host = document.createElement('section');
    document.body.appendChild(host);
    window.ReadAloudSettings.fillControls(host);
    window.ReadAloudSettings.recordLastUtterance({ rate: 1.7000000476837158, pitch: 1.5, voiceURI: 'en_US', lang: 'en_US' });
    const rate = document.getElementById('hr-readaloud-rate');
    rate.value = '1.2';
    (rate._listeners.input || []).forEach((fn) => fn({}));
    assert.match(speechdiagText(), /speed 1\.2(?![\d])/, 'speed slider moved to 1.2; got: ' + speechdiagText());
    const pitch = document.getElementById('hr-readaloud-pitch');
    pitch.value = '0.9';
    (pitch._listeners.input || []).forEach((fn) => fn({}));
    assert.match(speechdiagText(), /pitch 0\.9(?![\d])/, 'pitch slider moved to 0.9; got: ' + speechdiagText());
});

test('speechdiag D3: a language change repaints the line in plain wording', () => {
    speechdiagLoad();
    const host = document.createElement('section');
    document.body.appendChild(host);
    window.ReadAloudSettings.fillControls(host);
    const langSelect = document.getElementById('hr-readaloud-language');
    assert.ok(langSelect, 'Language control missing');
    langSelect.value = 'es';
    fireChange(langSelect);
    assert.match(speechdiagText(), /^Voice: Spanish [^|]* \| es_/, 'line must name the new Spanish voice; got: ' + speechdiagText());
});

test('speechdiag D4: plain wording names the device the person is holding', () => {
    speechdiagLoad();
    window.ReadAloudSettings.set({ voiceURI: 'en_US', voiceName: 'English United States', rate: 1.7, pitch: 1.5 });
    const total = window.speechSynthesis.getVoices().length;
    speechdiagSettingsRow('en_US');
    assert.equal(speechdiagText(),
        'Voice: English United States | en_US | ' + total + ' voices on this computer | speed 1.7 | pitch 1.5');
    window.PhoneShell = { isPhone: () => true };
    window.ReadAloudSettings.set({ pitch: 1.5 });
    assert.equal(speechdiagText(),
        'Voice: English United States | en_US | ' + total + ' voices on this phone | speed 1.7 | pitch 1.5');
    delete window.PhoneShell;
    assert.doesNotMatch(speechdiagText(), /Resolved voice|Language:|rate:/, 'developer wording left in: ' + speechdiagText());
});

test('speechdiag D4: a foreign fallback is named in plain words', () => {
    speechdiagLoad([
        { name: 'Spanish United States', lang: 'es_US', voiceURI: 'es_US', default: true },
        { name: 'Spanish Mexico', lang: 'es_MX', voiceURI: 'es_MX', default: false },
    ]);
    const host = document.createElement('section');
    document.body.appendChild(host);
    window.ReadAloudSettings.fillControls(host);
    const text = speechdiagText();
    assert.match(text, / \| no English voice, so using Spanish \| /, 'fallback part missing; got: ' + text);
    assert.doesNotMatch(text, /\((en|es)\)/, 'language codes in brackets left in: ' + text);
});

/* ---- readaloud-10: the LA's phone log, replayed ---------------------------
 * Plan: docs/PLANS/done/ide-phone/2026-09-22-readaloud-10-the-wedge-guard-kills-every-read-at-part-three.md
 * Source: docs/superpowers/handbacks/2026-09-22-la-phone-readaloud-log/phone-log-1.txt
 * The phone read "Read 2 of 9 parts" and ended in wedge-reset 10 ms after
 * part 2 ended normally. These cases run on phoneEngine's virtual clock, so a
 * part lasts seconds of player time the way it does on the device. */

const RA10_REPLY = [
    'I am processing the request to provide a clear and direct answer for you today.',
    'The first thing to check is whether the server started cleanly after the change.',
    'Acknowledging your prompt, my processing moves on to the second part of the plan.',
    'Each part of this reply is long enough to take a few seconds to speak aloud.',
    'That matters because the old guard measured time since a hand-off, not silence.',
    'A part that lasted more than half a second armed the reset for the next hand-off.',
    'So the read stopped after one or two paragraphs on every device we tried it on.',
    'This version clears the clock whenever the engine starts or ends a part.',
    'The read should now continue all the way to the ninth and final part here.',
].join(' ');

function ra10Boot(opts) {
    opts = opts || {};
    const dom = installDom();
    const speech = mockSpeech(opts.speech);
    document.documentElement.lang = 'en';
    loadRow();
    loadReadAloud();
    if (opts.settings) window.ReadAloudSettings.set(opts.settings);
    const turn = plantAssistant(dom.chatHistory, { reply: RA10_REPLY });
    window.MessageActions.mountTurn(turn);
    const planned = window.ReadAloud.chunksForTurn(turn).map((c) => c.text);
    assert.equal(planned.length, 9, 'the phone log read had 9 parts; the fixture splits into ' + planned.length);
    const engine = phoneEngine(speech.synth, speech.uttered, opts.engine);
    return Object.assign({ turn, engine, planned }, speech);
}

function ra10Entries(kind) {
    return window.ReadAloudLog.entries().filter((e) => e.kind === kind);
}

function ra10Resets() {
    return ra10Entries('decision').filter((e) => e.action === 'wedge-reset');
}

['start', 'speak'].forEach((shape) => {
    test('readaloud-10 D2: the phone log replayed reads all 9 parts with no wedge-reset (engine speaking from ' + shape + ')', () => {
        const { turn, engine, uttered, planned } = ra10Boot({ engine: { speakingFrom: shape } });
        try {
            playButton(turn).click();
            engine.run(60000);
            const summary = window.ReadAloudLog.summary();
            const resets = ra10Resets();
            assert.equal(resets.length, 0, 'last read: ' + summary + ' | wedge-reset: '
                + JSON.stringify(resets.map((r) => r.reason)));
            assert.match(summary, /^Read 9 of 9 parts; finished after/, 'last read: ' + summary);
            assert.deepEqual(uttered.map((u) => u.text), planned, 'the engine did not hear the 9 parts once each, in order');
            assert.ok(engine.now() > 20000, 'the fixture must take real player time; the read took '
                + engine.now() + ' ms');
            assertIdle(turn, 'after the ninth part');
        } finally {
            engine.restore();
        }
    });
});

test('readaloud-10 D2: an engine that goes silent mid-part with no end event is still reset', () => {
    const { turn, engine } = ra10Boot({ engine: { silentAt: { index: 2, afterMs: 1000 } } });
    try {
        playButton(turn).click();
        engine.run(60000);
        const resets = ra10Resets();
        const summary = window.ReadAloudLog.summary();
        assert.equal(resets.length, 1, 'a silent engine with the player still speaking was not reset; last read: '
            + summary);
        assert.match(resets[0].reason, /silent engine/, 'wrong wedge arm: ' + resets[0].reason);
        const started = ra10Entries('start').filter((e) => e.index === 2);
        assert.equal(started.length, 1, 'part 3 never started');
        const silentFrom = started[0].t + 1000;
        const lag = resets[0].t - silentFrom;
        assert.ok(lag > 500 && lag <= 1500, 'the reset must follow the silence by more than the grace and '
            + 'within a second more; it came ' + lag + ' ms after the engine went silent');
        assert.match(summary, /^Read 2 of 9 parts; stopped at part 3/, 'last read: ' + summary);
        assertIdle(turn, 'after the wedge reset');
    } finally {
        engine.restore();
    }
});

const RA10_VOICES = [
    { name: 'Spanish United States', lang: 'es_US', voiceURI: 'Spanish United States', default: true },
    { name: 'English United States', lang: 'en_US', voiceURI: 'English United States', default: false },
];

test('readaloud-10 D3: the first read after load waits for the voice list and carries the saved voice', () => {
    const { turn, engine, uttered, synth } = ra10Boot({
        speech: { voices: [] },
        settings: { voiceURI: 'English United States', voiceName: '' },
    });
    try {
        playButton(turn).click();
        engine.run(200);
        assert.equal(uttered.length, 0, 'the first part went out before the voice list arrived, in the default voice');
        synth.setVoices(RA10_VOICES);
        synth.dispatchVoicesChanged();
        engine.run(100);
        assert.ok(uttered.length >= 1, 'the voice list arrived and the read still did not start');
        assert.equal(uttered[0].voice && uttered[0].voice.voiceURI, 'English United States',
            'the first part did not carry the saved voice');
        assert.equal(uttered[0].lang, 'en_US', 'the first part language did not follow the saved voice');
        assert.equal(ra10Entries('voice-unresolved').length, 0, 'voice-unresolved logged although the list arrived');
    } finally {
        engine.restore();
    }
});

test('readaloud-10 D3: a voice list that fills without its event is still picked up before the first part', () => {
    const { turn, engine, uttered, synth } = ra10Boot({
        speech: { voices: [] },
        settings: { voiceURI: 'English United States', voiceName: '' },
    });
    try {
        playButton(turn).click();
        engine.run(150);
        assert.equal(uttered.length, 0, 'the first part went out before the voice list arrived');
        synth.setVoices(RA10_VOICES);
        engine.run(800);
        assert.ok(uttered.length >= 1, 'the read never started');
        assert.equal(uttered[0].voice && uttered[0].voice.voiceURI, 'English United States',
            'the first part did not carry the saved voice when the list filled silently');
    } finally {
        engine.restore();
    }
});

test('readaloud-10 D3: a voice list that never arrives speaks after the bound with the language set and says so', () => {
    const { turn, engine, uttered } = ra10Boot({
        speech: { voices: [] },
        settings: { voiceURI: 'English United States', voiceName: '' },
    });
    try {
        playButton(turn).click();
        engine.run(1500);
        assert.ok(uttered.length >= 1, 'the read never started when the voice list never came');
        assert.equal(uttered[0].voice, null, 'no voice list, yet a voice was applied');
        assert.equal(uttered[0].lang, 'en', 'the first part carried no language');
        const unresolved = ra10Entries('voice-unresolved');
        assert.equal(unresolved.length, 1, 'the bounded wait ran out without a voice-unresolved log entry');
        const speaks = ra10Entries('speak');
        assert.ok(speaks.length >= 1 && speaks[0].t >= 900 && speaks[0].t <= 1500,
            'the wait was not bounded near one second; first speak at ' + (speaks[0] && speaks[0].t));
        window.ReadAloud.stop();
        const before = uttered.length;
        playButton(turn).click();
        assert.equal(uttered.length, before + 1, 'the second read in the same page load waited again');
    } finally {
        engine.restore();
    }
});
