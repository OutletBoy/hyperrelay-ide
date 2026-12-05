/*
 * Shared harness for the read-aloud node suites: a fake DOM, a fake
 * speechSynthesis, the loaders, and the readaloud-7 drive helpers.
 *
 * Extracted from tests/test_read_aloud.js in readaloud-9 so the device-log
 * suite (tests/test_read_aloud_log.js) drives the SAME fake engine instead
 * of a second copy that could drift. Not a test file: node --test does not
 * pick up the lib_ prefix.
 *
 * Plan: docs/PLANS/done/ide-phone/2026-09-22-readaloud-9-devicelog-the-fix-is-built-from-the-device-not-a-model-of-it.md
 */
'use strict';

const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');

const ROOT = path.join(__dirname, '..');
const read = (...parts) => fs.readFileSync(path.join(ROOT, ...parts), 'utf-8');

function makeEl(tag, className, attrs) {
    const listeners = {};
    const attributes = Object.assign({}, attrs || {});
    const children = [];
    const el = {
        nodeType: 1,
        nodeName: String(tag).toUpperCase(),
        tagName: String(tag).toUpperCase(),
        children,
        childNodes: children,
        parentNode: null,
        style: {},
        dataset: {},
        className: className || '',
        disabled: false,
        checked: false,
        innerHTML: '',
        _listeners: listeners,
        classList: {
            contains(cls) { return (' ' + el.className + ' ').indexOf(' ' + cls + ' ') !== -1; },
            add(cls) {
                if (!this.contains(cls)) el.className = (el.className + ' ' + cls).trim();
            },
            remove(cls) {
                el.className = el.className.split(/\s+/).filter((c) => c && c !== cls).join(' ');
            },
        },
        setAttribute(k, v) {
            attributes[k] = String(v);
            if (k === 'class') el.className = String(v);
            if (k === 'disabled') el.disabled = true;
        },
        getAttribute(k) {
            if (k === 'class') return el.className || null;
            return Object.prototype.hasOwnProperty.call(attributes, k) ? attributes[k] : null;
        },
        hasAttribute(k) {
            if (k === 'disabled') return !!el.disabled;
            return Object.prototype.hasOwnProperty.call(attributes, k);
        },
        removeAttribute(k) {
            delete attributes[k];
            if (k === 'disabled') el.disabled = false;
        },
        appendChild(child) {
            child.parentNode = el;
            children.push(child);
            return child;
        },
        insertBefore(child, ref) {
            child.parentNode = el;
            const idx = children.indexOf(ref);
            if (idx === -1) children.push(child);
            else children.splice(idx, 0, child);
            return child;
        },
        remove() {
            if (!el.parentNode) return;
            const sibs = el.parentNode.children;
            const idx = sibs.indexOf(el);
            if (idx !== -1) sibs.splice(idx, 1);
            el.parentNode = null;
        },
        querySelector(sel) {
            const all = el.querySelectorAll(sel);
            return all.length ? all[0] : null;
        },
        get id() {
            return Object.prototype.hasOwnProperty.call(attributes, 'id') ? attributes.id : '';
        },
        set id(v) { el.setAttribute('id', v); },
        querySelectorAll(sel) {
            const out = [];
            function walk(node) {
                (node.children || []).forEach((c) => {
                    if (c.nodeType === 1 && matches(c, sel)) out.push(c);
                    if (c.nodeType === 1) walk(c);
                });
            }
            walk(el);
            return out;
        },
        addEventListener(ev, fn) { (listeners[ev] = listeners[ev] || []).push(fn); },
        closest(sel) {
            let n = el;
            while (n) {
                if (n.nodeType === 1 && matches(n, sel)) return n;
                n = n.parentNode;
            }
            return null;
        },
        focus() {},
        click() {
            (listeners.click || []).forEach((fn) => fn({ stopPropagation() {} }));
        },
        get textContent() {
            if (Object.prototype.hasOwnProperty.call(el, '_text')) return el._text;
            return children.map((c) => c.textContent || '').join('');
        },
        set textContent(v) {
            el._text = String(v == null ? '' : v);
            children.length = 0;
        },
        get previousElementSibling() {
            if (!el.parentNode) return null;
            const sibs = el.parentNode.children.filter((c) => c.nodeType === 1);
            const idx = sibs.indexOf(el);
            return idx > 0 ? sibs[idx - 1] : null;
        },
        get nextSibling() {
            if (!el.parentNode) return null;
            const sibs = el.parentNode.children;
            const idx = sibs.indexOf(el);
            return idx >= 0 && idx < sibs.length - 1 ? sibs[idx + 1] : null;
        },
    };
    if (className) attributes['class'] = className;
    return el;
}

function makeText(text) {
    return {
        nodeType: 3,
        nodeName: '#text',
        textContent: String(text),
        children: [],
        childNodes: [],
        parentNode: null,
    };
}

function matches(node, sel) {
    if (!node || node.nodeType !== 1) return false;
    if (sel.startsWith('.')) {
        const m = /^\.([\w-]+)(?:\[([\w-]+)="([^"]*)"\])?$/.exec(sel);
        if (!m) return false;
        const okClass = node.classList && node.classList.contains(m[1]);
        if (!okClass) return false;
        if (!m[2]) return true;
        return node.getAttribute(m[2]) === m[3];
    }
    if (sel[0] === '#') return node.getAttribute('id') === sel.slice(1);
    if (sel.indexOf('[data-action=') !== -1) {
        const want = /data-action="([^"]+)"/.exec(sel);
        return want && node.getAttribute('data-action') === want[1];
    }
    if (sel.indexOf('[data-action]') !== -1) return node.getAttribute('data-action') != null;
    const tag = sel.split(/[.#[\s]/)[0];
    if (tag && node.tagName === tag.toUpperCase()) return true;
    return false;
}

function installDom() {
    const byId = {};
    const body = makeEl('body');
    const html = makeEl('html');
    html.lang = 'en';
    const chatHistory = makeEl('div');
    chatHistory.setAttribute('id', 'chat-history');
    byId['chat-history'] = chatHistory;
    const settings = makeEl('div');
    settings.setAttribute('id', 'settings-content');
    byId['settings-content'] = settings;
    const tabContent = makeEl('div');
    tabContent.setAttribute('id', 'settings-tab-content');
    byId['settings-tab-content'] = tabContent;
    settings.appendChild(tabContent);
    const sheetBody = makeEl('div');
    sheetBody.setAttribute('id', 'hr-sheet-body');
    byId['hr-sheet-body'] = sheetBody;
    const sheetLlm = makeEl('div');
    sheetLlm.setAttribute('id', 'hr-sheet-llm');
    byId['hr-sheet-llm'] = sheetLlm;
    sheetBody.appendChild(sheetLlm);
    body.appendChild(sheetBody);

    const ls = {};
    global.localStorage = {
        getItem(k) { return Object.prototype.hasOwnProperty.call(ls, k) ? ls[k] : null; },
        setItem(k, v) { ls[k] = String(v); },
        removeItem(k) { delete ls[k]; },
        _store: ls,
    };

    global.Node = { TEXT_NODE: 3, ELEMENT_NODE: 1 };
    global.window = global;
    global.requestAnimationFrame = (fn) => { fn(); return 1; };
    global.MutationObserver = function () { this.observe = () => {}; };
    global.document = {
        body,
        documentElement: html,
        readyState: 'complete',
        visibilityState: 'visible',
        hidden: false,
        getElementById: (id) => byId[id] || null,
        createElement: (tag) => {
            const el = makeEl(tag);
            const origSet = el.setAttribute;
            el.setAttribute = function (k, v) {
                origSet.call(el, k, v);
                if (k === 'id') byId[v] = el;
            };
            return el;
        },
        createTextNode: (t) => makeText(t),
        querySelector: (sel) => {
            if (sel[0] === '#') return byId[sel.slice(1)] || null;
            return body.querySelector(sel) || chatHistory.querySelector(sel) || settings.querySelector(sel);
        },
        querySelectorAll: (sel) => body.querySelectorAll(sel).concat(chatHistory.querySelectorAll(sel)),
        addEventListener: (ev, fn) => {
            (document._listeners[ev] = document._listeners[ev] || []).push(fn);
        },
        _listeners: {},
        _byId: byId,
    };
    body.appendChild = function (child) {
        child.parentNode = body;
        body.children.push(child);
        if (child.getAttribute && child.getAttribute('id')) byId[child.getAttribute('id')] = child;
        return child;
    };
    return { byId, body, chatHistory, settings, tabContent, html };
}

function mockSpeech(opts) {
    opts = opts || {};
    const uttered = [];
    const cancelCalls = [];
    let voiceList = Object.prototype.hasOwnProperty.call(opts, 'voices')
        ? opts.voices.slice()
        : [
            { name: 'English US', lang: 'en-US', voiceURI: 'en-US-x', default: true },
            { name: 'English UK', lang: 'en-GB', voiceURI: 'en-GB-x', default: false },
            { name: 'French', lang: 'fr-FR', voiceURI: 'fr-FR-x', default: false },
        ];
    const listeners = {};
    const synth = {
        speaking: false,
        paused: false,
        pending: false,
        _current: null,
        _listeners: listeners,
        speak(u) {
            /* readaloud-10 D4: queued, not yet speaking. speaking goes true at
             * the start event (fireOnstart / drainSpeech / ra7Drive), the way
             * every eng= field in the phone log reports it. */
            synth.pending = true;
            synth.paused = false;
            synth._current = u;
            uttered.push(u);
        },
        cancel() {
            cancelCalls.push(Date.now());
            const cur = synth._current;
            synth.speaking = false;
            synth.pending = false;
            synth.paused = false;
            synth._current = null;
            if (cur && typeof cur.onerror === 'function') {
                cur.onerror({ error: 'canceled' });
            }
            if (cur && typeof cur.onend === 'function') cur.onend();
        },
        pause() {
            synth.paused = true;
            const cur = synth._current;
            if (cur && typeof cur.onerror === 'function') {
                cur.onerror({ error: 'interrupted' });
            }
        },
        resume() { synth.paused = false; },
        getVoices() { return voiceList.slice(); },
        setVoices(list) { voiceList = list.slice(); },
        addEventListener(ev, fn) {
            (listeners[ev] = listeners[ev] || []).push(fn);
        },
        removeEventListener(ev, fn) {
            const arr = listeners[ev] || [];
            const idx = arr.indexOf(fn);
            if (idx !== -1) arr.splice(idx, 1);
        },
        dispatchVoicesChanged() {
            (listeners.voiceschanged || []).slice().forEach((fn) => fn());
        },
        listenerCount(ev) { return (listeners[ev] || []).length; },
    };
    function Utterance(text) {
        this.text = text == null ? '' : String(text);
        this.rate = 1;
        this.pitch = 1;
        this.volume = 1;
        this.lang = '';
        this.voice = null;
        this.onend = null;
        this.onerror = null;
        this.onstart = null;
        this.onboundary = null;
    }
    global.window.speechSynthesis = synth;
    global.window.SpeechSynthesisUtterance = Utterance;
    global.speechSynthesis = synth;
    global.SpeechSynthesisUtterance = Utterance;
    return { uttered, synth, cancelCalls };
}

function drainSpeech(uttered, synth) {
    /* Zero-delay timers (the hand-offs) run to completion inside a flush. A
     * timer with a delay (readaloud-10: the part's 250 ms watch) runs once per
     * engine event instead: time passes between engine events, not inside a
     * flush -- run in the same flush, a self-re-arming watch spins forever. */
    let guard = 0;
    let seq = 0;
    const queued = [];
    const later = [];
    const realSetTimeout = global.setTimeout;
    global.setTimeout = function (fn, ms) {
        seq += 1;
        if (Number(ms) > 0) later.push(fn);
        else queued.push(fn);
        return seq;
    };
    function flushQueued() {
        while (queued.length) {
            const fn = queued.shift();
            try { fn(); } catch (_err) { /* test harness */ }
        }
    }
    try {
        while (guard < 80) {
            guard += 1;
            queued.push(...later.splice(0));
            flushQueued();
            if (!synth._current) {
                if (later.length) continue;
                break;
            }
            const cur = synth._current;
            if (typeof cur.onstart === 'function' && !cur._started) {
                cur._started = true;
                synth.speaking = true;
                synth.pending = false;
                cur.onstart();
                continue;
            }
            if (typeof cur.onend !== 'function') break;
            synth.speaking = false;
            synth.pending = false;
            synth._current = null;
            cur.onend();
            flushQueued();
        }
    } finally {
        global.setTimeout = realSetTimeout;
    }
}


function fireOnstart(uttered) {
    const u = uttered[uttered.length - 1];
    assert.equal(typeof u.onstart, 'function',
        'utterance has no onstart; Stop cannot follow the speech event');
    if (global.speechSynthesis) {
        global.speechSynthesis.speaking = true;
        global.speechSynthesis.pending = false;
    }
    u.onstart();
}

function loadRow() {
    eval(read('js', 'components', 'turn-revert-scope.js'));
    eval(read('js', 'components', 'message-actions-registry.js'));
    eval(read('js', 'components', 'message-actions.js'));
}

/* The same order as index.html. opts.withoutLog loads everything except the
 * readaloud-9 device log, so a suite can prove the read does not depend on it. */
function loadReadAloud(opts) {
    opts = opts || {};
    eval(read('js', 'components', 'read-aloud-split.js'));
    eval(read('js', 'components', 'read-aloud-settings-core.js'));
    eval(read('js', 'components', 'read-aloud-settings-voices.js'));
    eval(read('js', 'components', 'read-aloud-settings-voice-wait.js'));
    eval(read('js', 'components', 'read-aloud-settings-picker.js'));
    eval(read('js', 'components', 'read-aloud-settings-diagnostics.js'));
    eval(read('js', 'components', 'read-aloud-settings.js'));
    eval(read('js', 'components', 'read-aloud-pc-voice.js'));
    eval(read('js', 'components', 'read-aloud-engine.js'));
    eval(read('js', 'components', 'read-aloud-controls.js'));
    if (opts.withoutLog) delete global.ReadAloudLog;
    else eval(read('js', 'components', 'read-aloud-log.js'));
    eval(read('js', 'components', 'read-aloud-queue.js'));
    eval(read('js', 'components', 'read-aloud.js'));
}

function plantAssistant(hist, extras) {
    extras = extras || {};
    const turn = makeEl('article', 'chat-turn chat-message');
    turn.setAttribute('data-role', extras.role || 'assistant');
    turn.setAttribute('data-msg-id', extras.id || 'ai-1');
    const body = makeEl('div', 'chat-body');
    if (extras.thinking) {
        const acc = makeEl('details', 'thought-accordion');
        const summary = makeEl('summary');
        summary.appendChild(makeText('Thinking Process'));
        acc.appendChild(summary);
        const thought = makeEl('div', 'thought-content');
        thought.appendChild(makeText(extras.thinking));
        acc.appendChild(thought);
        body.appendChild(acc);
    }
    if (extras.reply) {
        const p = makeEl('p');
        p.appendChild(makeText(extras.reply));
        body.appendChild(p);
    }
    if (extras.heading) {
        const h = makeEl('h2');
        h.appendChild(makeText(extras.heading));
        body.appendChild(h);
    }
    if (extras.inline) {
        const p = makeEl('p');
        p.appendChild(makeText(extras.inline.before || 'Here is '));
        const code = makeEl('code');
        code.appendChild(makeText(extras.inline.code || 'inline'));
        p.appendChild(code);
        p.appendChild(makeText(extras.inline.after || ' code.'));
        body.appendChild(p);
    }
    if (extras.code) {
        const pre = makeEl('pre');
        const code = makeEl('code');
        code.appendChild(makeText(extras.code));
        pre.appendChild(code);
        body.appendChild(pre);
    }
    if (extras.tool) {
        const card = makeEl('div', 'tool-card');
        card.appendChild(makeText(extras.tool));
        body.appendChild(card);
    }
    if (extras.toolCard) {
        const card = makeEl('div', 'tool-card');
        card.setAttribute('data-tool-name', extras.toolCard.name);
        const name = makeEl('span', 'tool-name');
        name.appendChild(makeText(extras.toolCard.name));
        card.appendChild(name);
        const input = makeEl('div', 'args-container');
        input.appendChild(makeText(extras.toolCard.input));
        card.appendChild(input);
        const result = makeEl('div', 'tool-result');
        result.appendChild(makeText(extras.toolCard.result));
        card.appendChild(result);
        body.appendChild(card);
    }
    if (extras.list) {
        const ul = makeEl('ul');
        extras.list.forEach((item) => {
            const li = makeEl('li');
            li.appendChild(makeText(item));
            ul.appendChild(li);
        });
        body.appendChild(ul);
    }
    turn.appendChild(body);
    if (extras.streaming) turn.appendChild(makeEl('div', 'streaming-cursor'));
    if (extras.approval) turn.appendChild(makeEl('div', 'tool-approval-card'));
    if (extras.pendingApproval) turn.setAttribute('data-pending-approval', 'true');
    hist.appendChild(turn);
    return turn;
}

function playButton(turn) {
    const row = turn.querySelector('.hr-msg-actions');
    assert.ok(row, 'mounted row missing');
    return row.querySelector('[data-action="play"]');
}

function actionBtn(turn, action) {
    const row = turn.querySelector('.hr-msg-actions');
    return row ? row.querySelector('[data-action="' + action + '"]') : null;
}

function isShown(el) {
    if (!el) return false;
    if (el.style && el.style.display === 'none') return false;
    return true;
}

function assertIdle(turn, label) {
    assert.equal(window.ReadAloud.playbackState(turn), 'idle', (label || '') + ' state not idle');
    assert.ok(isShown(actionBtn(turn, 'play')), (label || '') + ' Idle missing Play');
    assert.equal(isShown(actionBtn(turn, 'pause')), false, (label || '') + ' Idle showed Pause');
    assert.equal(isShown(actionBtn(turn, 'stop_readaloud')), false, (label || '') + ' Idle showed read-aloud Stop');
    assert.equal(isShown(actionBtn(turn, 'stop')), false, (label || '') + ' Idle showed Stop-generation id');
}

function assertSpeaking(turn, label) {
    assert.equal(window.ReadAloud.playbackState(turn), 'speaking', (label || '') + ' state not speaking');
    assert.equal(isShown(actionBtn(turn, 'play')), false, (label || '') + ' Speaking still showed Play');
    assert.ok(isShown(actionBtn(turn, 'pause')), (label || '') + ' Speaking missing Pause');
    assert.ok(isShown(actionBtn(turn, 'stop_readaloud')), (label || '') + ' Speaking missing read-aloud Stop');
    assert.equal(isShown(actionBtn(turn, 'stop')), false,
        (label || '') + ' read-aloud Stop reused the Stop-generation action id');
}

function assertPaused(turn, label) {
    assert.equal(window.ReadAloud.playbackState(turn), 'paused', (label || '') + ' state not paused');
    assert.ok(isShown(actionBtn(turn, 'play')), (label || '') + ' Paused missing Play (resume)');
    assert.equal(isShown(actionBtn(turn, 'pause')), false, (label || '') + ' Paused still showed Pause');
    assert.ok(isShown(actionBtn(turn, 'stop_readaloud')), (label || '') + ' Paused missing read-aloud Stop');
    assert.equal(isShown(actionBtn(turn, 'stop')), false,
        (label || '') + ' read-aloud Stop reused the Stop-generation action id');
}

const RA7_REPLY = 'Alpha one. Bravo two. Charlie three. Delta four. Echo five. Foxtrot six.';

function ra7Tick() {
    return new Promise((resolve) => setTimeout(resolve, 0));
}

function ra7Settle(ms) {
    return new Promise((resolve) => setTimeout(resolve, ms == null ? 80 : ms));
}

function ra7Notice(turn) {
    const row = turn.querySelector('.hr-msg-actions');
    const el = row && row.querySelector('.hr-readaloud-notice');
    return el ? String(el.textContent || '') : '';
}

function ra7Plant(chatHistory) {
    const turn = plantAssistant(chatHistory, { reply: RA7_REPLY });
    window.MessageActions.mountTurn(turn);
    const planned = window.ReadAloud.chunksForTurn(turn);
    assert.equal(planned.length, 6,
        'readaloud-7 fixture must be six chunks; splitter gave ' + planned.length);
    return turn;
}

/* Drive a read the way a real engine does: the utterance is spoken, the
 * speak-retry guard gets its tick while the engine is busy, onstart fires,
 * then the engine goes idle and raises either end or the planted error.
 * errors maps an index in uttered (retries included) to an error name. */
async function ra7Drive(uttered, synth, errors, steps, opts) {
    /* opts.busyAfterErrorMs: the engine keeps reporting speaking for this long
     * after the planted error, the way a settling engine does. */
    opts = opts || {};
    const ended = [];
    let i = 0;
    let guard = 0;
    while (guard < (steps || 60)) {
        guard += 1;
        if (i >= uttered.length) {
            await ra7Tick();
            /* A retry may be waiting on engine idle; give it the time. */
            const waitUntil = Date.now() + (opts.busyAfterErrorMs ? opts.busyAfterErrorMs + 400 : 0);
            while (i >= uttered.length && Date.now() < waitUntil) await ra7Settle(10);
            if (i >= uttered.length) break;
        }
        const u = uttered[i];
        await ra7Tick();
        if (typeof u.onstart === 'function' && !u._ra7Started) {
            u._ra7Started = true;
            synth.speaking = true;
            synth.pending = false;
            u.onstart();
        }
        synth.speaking = false;
        synth.pending = false;
        synth._current = null;
        const planted = errors && Object.prototype.hasOwnProperty.call(errors, i)
            ? errors[i]
            : null;
        if (planted) {
            if (opts.busyAfterErrorMs) {
                synth.speaking = true;
                setTimeout(() => { synth.speaking = false; synth.pending = false; },
                    opts.busyAfterErrorMs);
            }
            if (typeof u.onerror === 'function') u.onerror({ error: planted });
        } else {
            ended.push(u.text);
            if (typeof u.onend === 'function') u.onend();
        }
        i += 1;
        await ra7Tick();
    }
    await ra7Tick();
    await ra7Settle(80);
    return ended;
}

/* readaloud-10 D4: an engine shaped like the LA's phone
 * (docs/superpowers/handbacks/2026-09-22-la-phone-readaloud-log/phone-log-1.txt).
 * Everything runs on ONE virtual clock that the player (ReadAloud.setNow), the
 * device log (ReadAloudLog.setClock) and every setTimeout share, so a part
 * takes seconds of player time, not zero. The engine starts an utterance
 * latency ms after speak() (the log: 361 then 185), speaks for a time that
 * grows with the text (the log: 115 chars 4.56 s, 71 chars 2.38 s), reports
 * speaking:1 from its start event to its end event, and speaking:0 at the
 * end event, exactly as every eng= field in the log does.
 *
 * opts.speakingFrom: 'start' (default; the plan's shape) or 'speak' (the
 *   engine claims speaking from the speak() call, as Chromium's own source
 *   does). The log cannot tell these apart, so the D2 case runs under both.
 * opts.silentAt: { index, afterMs } -- the part at that queue index goes
 *   silent afterMs into playback and never raises its end event (a real
 *   wedge).
 * Call restore() in a finally: it puts the real setTimeout back. */
function phoneEngine(synth, uttered, opts) {
    opts = opts || {};
    const latencies = opts.latencies || [361, 185];
    const speakingFrom = opts.speakingFrom || 'start';
    const silentAt = opts.silentAt || null;
    const realSetTimeout = global.setTimeout;
    const realClearTimeout = global.clearTimeout;
    let now = 0;
    let seq = 0;
    let begun = 0;
    let timers = [];
    let current = null;
    const waiting = [];

    function at(ms, fn) {
        seq += 1;
        timers.push({ at: now + Math.max(0, Number(ms) || 0), seq, fn });
        return seq;
    }
    function drop(id) { timers = timers.filter((t) => t.seq !== id); }
    function durationOf(u) { return Math.min(4900, Math.max(2500, String(u.text || '').length * 40)); }

    function begin() {
        const u = waiting.shift();
        if (!u) return;
        const latency = latencies[begun % latencies.length];
        begun += 1;
        const job = { u, events: [] };
        current = job;
        if (speakingFrom === 'speak') synth.speaking = true;
        else synth.pending = true;
        job.events.push(at(latency, function () {
            if (current !== job) return;
            synth.speaking = true;
            synth.pending = waiting.length > 0;
            if (typeof u.onstart === 'function') u.onstart({ elapsedTime: latency });
            const index = uttered.indexOf(u);
            if (silentAt && silentAt.index === index) {
                job.events.push(at(silentAt.afterMs, function () {
                    if (current === job) synth.speaking = false;
                }));
                return;
            }
            const dur = durationOf(u);
            job.events.push(at(dur, function () {
                if (current !== job) return;
                current = null;
                synth.speaking = false;
                synth.pending = waiting.length > 0;
                if (typeof u.onend === 'function') u.onend({ elapsedTime: dur });
                if (!current) begin();
            }));
        }));
    }

    synth.speak = function (u) {
        uttered.push(u);
        synth.paused = false;
        waiting.push(u);
        if (!current) begin();
        else synth.pending = true;
    };
    synth.cancel = function () {
        const job = current;
        current = null;
        waiting.length = 0;
        synth.speaking = false;
        synth.pending = false;
        synth.paused = false;
        if (!job) return;
        job.events.forEach(drop);
        /* The log: the cancelled utterance raised "interrupted" 38 ms later. */
        at(38, function () {
            if (typeof job.u.onerror === 'function') job.u.onerror({ error: 'interrupted' });
        });
    };

    global.setTimeout = function (fn, ms) { return at(ms, fn); };
    global.clearTimeout = function (id) { drop(id); };
    if (global.ReadAloud && typeof global.ReadAloud.setNow === 'function') {
        global.ReadAloud.setNow(() => now);
    }
    if (global.ReadAloudLog && typeof global.ReadAloudLog.setClock === 'function') {
        global.ReadAloudLog.setClock(() => now);
    }

    return {
        now: () => now,
        /* Run every timer and engine event due up to now + ms, in time order. */
        run(ms) {
            const limit = now + ms;
            let guard = 0;
            while (guard < 100000) {
                guard += 1;
                let next = null;
                timers.forEach((t) => {
                    if (t.at <= limit && (!next || t.at < next.at || (t.at === next.at && t.seq < next.seq))) next = t;
                });
                if (!next) break;
                timers = timers.filter((t) => t !== next);
                now = next.at;
                next.fn();
            }
            now = limit;
        },
        restore() {
            global.setTimeout = realSetTimeout;
            global.clearTimeout = realClearTimeout;
        },
    };
}

module.exports = {
    ROOT,
    read,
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
};
