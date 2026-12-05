/*
 * stopall-b -- Stop works at once, from any page, and ends everything the page started.
 *
 * Run by tests/test_stopall_ui.py (`node --test tests/test_stopall_ui.js`).
 * Plan: docs/PLANS/ide-chat-experience/2026-10-29-stopall-b-stop-works-from-any-page.md
 *
 * Part A drives js/features/streaming/stop-controller.js through createStopController() with a
 * fake clock, a fake fetch and a small DOM (below; no jsdom on this machine). Part B loads the
 * real page modules that call into it -- rebuild_stream_client.js, chat-pane.js, chat-steer.js,
 * relay-orchestrator.js, auto-pilot.js -- and drives them through the page's one controller.
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const { pathToFileURL } = require('url');

const ROOT = path.join(__dirname, '..');
const read = (...p) => fs.readFileSync(path.join(ROOT, ...p), 'utf-8');
const modUrl = (...p) => pathToFileURL(path.join(ROOT, ...p)).href;

// ============================================================== a small DOM

const SIMPLE = /^([a-zA-Z][\w-]*)|^#([\w-]+)|^\.([\w-]+)|^\[([\w-]+)(?:(\^?)="([^"]*)")?\]|^:not\(([^)]*)\)/;

function matchAttr(el, name, prefix, value) {
    if (value === undefined) return el.hasAttribute(name);
    const v = el.getAttribute(name);
    return v !== null && (prefix ? v.startsWith(value) : v === value);
}

function matchCompound(el, part) {
    let rest = part;
    while (rest) {
        const m = SIMPLE.exec(rest);
        if (!m) throw new Error('the small DOM cannot read the selector ' + part);
        if (m[1] && el.tagName !== m[1].toUpperCase()) return false;
        if (m[2] && el.getAttribute('id') !== m[2]) return false;
        if (m[3] && !el.classList.contains(m[3])) return false;
        if (m[4] && !matchAttr(el, m[4], m[5], m[6])) return false;
        if (m[7] && matchCompound(el, m[7])) return false;
        rest = rest.slice(m[0].length);
    }
    return true;
}

function matchComplex(el, selector) {
    const parts = selector.trim().split(/\s+/);
    if (!matchCompound(el, parts.pop())) return false;
    let node = el.parentNode;
    while (parts.length) {
        while (node && node.tagName && !matchCompound(node, parts[parts.length - 1])) node = node.parentNode;
        if (!node || !node.tagName) return false;
        parts.pop();
        node = node.parentNode;
    }
    return true;
}

class El {
    constructor(tag) {
        this.tagName = tag.toUpperCase();
        this.attrs = new Map();
        this.children = [];
        this.parentNode = null;
        this._text = '';
        this.disabled = false;
        this.title = '';
        this.style = {};
        this.listeners = {};
        const el = this;
        this.classList = {
            _get() { return (el.getAttribute('class') || '').split(/\s+/).filter(Boolean); },
            contains(c) { return this._get().includes(c); },
            add(...cs) { const s = new Set(this._get()); cs.forEach((c) => s.add(c)); el.setAttribute('class', [...s].join(' ')); },
            remove(...cs) { el.setAttribute('class', this._get().filter((c) => !cs.includes(c)).join(' ')); },
            toggle(c, force) {
                const on = force === undefined ? !this.contains(c) : !!force;
                if (on) this.add(c); else this.remove(c);
                return on;
            },
        };
    }
    get id() { return this.getAttribute('id') || ''; }
    set id(v) { this.setAttribute('id', v); }
    get className() { return this.getAttribute('class') || ''; }
    set className(v) { this.setAttribute('class', v); }
    get dataset() { return {}; }
    setAttribute(k, v) { this.attrs.set(k, String(v)); }
    getAttribute(k) { return this.attrs.has(k) ? this.attrs.get(k) : null; }
    hasAttribute(k) { return this.attrs.has(k); }
    removeAttribute(k) { this.attrs.delete(k); }
    appendChild(c) {
        if (c.parentNode) c.parentNode.removeChild(c);
        c.parentNode = this;
        this.children.push(c);
        return c;
    }
    removeChild(c) { this.children = this.children.filter((x) => x !== c); c.parentNode = null; return c; }
    remove() { if (this.parentNode) this.parentNode.removeChild(this); }
    get textContent() { return this._text + this.children.map((c) => c.textContent).join(''); }
    set textContent(v) { this.children = []; this._text = String(v); }
    matches(sel) { return sel.split(',').some((s) => matchComplex(this, s)); }
    closest(sel) {
        for (let e = this; e && e.tagName; e = e.parentNode) if (e.matches(sel)) return e;
        return null;
    }
    querySelectorAll(sel) {
        const out = [];
        const walk = (e) => e.children.forEach((c) => { if (c.matches(sel)) out.push(c); walk(c); });
        walk(this);
        return out;
    }
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
    addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); }
    removeEventListener(type, fn) { this.listeners[type] = (this.listeners[type] || []).filter((f) => f !== fn); }
    insertAdjacentHTML() { /* the hop bubble's markup: not read by these tests */ }
    click() { if (!this.disabled && this.onclick) this.onclick(); }
}

function makeDocument() {
    const html = new El('html');
    const body = html.appendChild(new El('body'));
    return {
        documentElement: html,
        body,
        listeners: {},
        createElement: (t) => new El(t),
        getElementById: (id) => html.querySelector('#' + id),
        querySelector: (s) => html.querySelector(s),
        querySelectorAll: (s) => html.querySelectorAll(s),
        addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); },
        removeEventListener(type, fn) { this.listeners[type] = (this.listeners[type] || []).filter((f) => f !== fn); },
        dispatchEvent(ev) { (this.listeners[ev.type] || []).forEach((f) => f(ev)); return true; },
    };
}

/** Build `<tag id class attrs>children</tag>` from a tiny spec. */
function h(doc, tag, attrs = {}, ...children) {
    const el = doc.createElement(tag);
    Object.entries(attrs).forEach(([k, v]) => el.setAttribute(k, v));
    children.forEach((c) => (typeof c === 'string' ? (el._text += c) : el.appendChild(c)));
    return el;
}

/** The page parts Stop touches: the history with live bubbles, and the composer's buttons. */
function buildPage(doc, opts = {}) {
    const history = doc.body.appendChild(h(doc, 'div', { id: 'chat-history' }));
    doc.body.appendChild(h(doc, 'button', { id: 'send-btn', class: 'send' }));
    doc.body.appendChild(h(doc, 'button', { id: 'stop-btn', class: 'stop' + (opts.stopHidden ? ' hidden' : ''),
        'aria-label': 'Stop generation' }));
    doc.body.appendChild(h(doc, 'div', { id: 'prompt-input' }));
    return history;
}

/** A Rebuild answer bubble as buildTurnShell draws it while it streams. */
function liveTurn(doc, id) {
    return h(doc, 'article', { id, class: 'chat-turn chat-message ai-message', 'data-role': 'assistant' },
        h(doc, 'div', { class: 'chat-rail', 'data-streaming': 'true' }, h(doc, 'span', { class: 'dot' })),
        h(doc, 'div', { class: 'chat-body' }, 'half an answer'));
}

/** A handoff hop bubble (relay-orchestrator.js): a spinner and data-live-stream. */
function hopTurn(doc, id) {
    return h(doc, 'article', { id, class: 'chat-turn ai-message', 'data-live-stream': '1' },
        h(doc, 'div', {}, h(doc, 'i', { class: 'fa-solid fa-arrows-rotate animate-spin' })),
        h(doc, 'div', { class: 'chat-body' }, h(doc, 'div', { class: 'handoff-stream-content' })));
}

/** A legacy relay bubble: a pulsing streaming-indicator, no chat-rail. */
function legacyTurn(doc, id) {
    return h(doc, 'div', { id, class: 'ai-message chat-message' },
        h(doc, 'div', {}, h(doc, 'span', { class: 'streaming-indicator animate-pulse' }, 'streaming...')),
        h(doc, 'div', { class: 'relay-stream-content' }));
}

// ============================================================== fakes for part A

function fakeClock() {
    let now = 0;
    let next = 0;
    const q = new Map();
    return {
        setTimeout(fn, ms) { const id = ++next; q.set(id, { at: now + (ms || 0), fn }); return id; },
        clearTimeout(id) { q.delete(id); },
        async advance(ms) {
            const end = now + ms;
            for (;;) {
                const due = [...q].filter(([, t]) => t.at <= end).sort((a, b) => a[1].at - b[1].at)[0];
                if (!due) break;
                q.delete(due[0]);
                now = due[1].at;
                due[1].fn();
                await flush();
            }
            now = end;
        },
        pending() { return q.size; },
    };
}

async function flush(n = 10) { for (let i = 0; i < n; i++) await new Promise((r) => setImmediate(r)); }
/** Real time for code that waits on a real setTimeout (chat-steer sleeps 0 ms; setImmediate ticks can all run inside 1 ms). */
async function settle(ms = 60) { await new Promise((r) => setTimeout(r, ms)); await flush(); }
/** Wait until pred() holds, in real time, up to ms. */
async function until(pred, ms = 2000) {
    const end = Date.now() + ms;
    while (!pred() && Date.now() < end) await new Promise((r) => setTimeout(r, 10));
    await flush();
}

/** A fetch that records every call; each answer can be held open, refused or failed. */
function fakeFetch() {
    const calls = [];
    const f = (url, init) => {
        const call = { url: String(url), body: init && init.body ? JSON.parse(init.body) : null, open: true };
        calls.push(call);
        const how = (f.answer && f.answer(call)) || { status: 200 };
        const settle = () => { call.open = false; };
        if (how.hold) {
            return new Promise((resolve, reject) => {
                call.resolve = (status = 200) => { settle(); resolve({ ok: status < 400, status, json: async () => ({}) }); };
                call.reject = () => { settle(); reject(new TypeError('Failed to fetch')); };
            });
        }
        if (how.fail) { settle(); return Promise.reject(new TypeError('Failed to fetch')); }
        settle();
        return Promise.resolve({ ok: how.status < 400, status: how.status, json: async () => ({ stopped: true }) });
    };
    f.calls = calls;
    f.to = (url) => calls.filter((c) => c.url === url);
    return f;
}

let SC;   // the module under test
async function controller(opts = {}) {
    SC = SC || await import(modUrl('js', 'features', 'streaming', 'stop-controller.js'));
    const doc = makeDocument();
    const history = buildPage(doc, opts);
    const clock = fakeClock();
    const fetch = fakeFetch();
    const notices = [];
    const win = Object.assign({
        currentChat: 'story.json',
        engineMode: 'rebuild',
        ChatSync: { showNotice: (t) => notices.push(t) },
    }, opts.window || {});
    const c = SC.createStopController({ window: win, document: doc, fetch, setTimeout: clock.setTimeout,
                                        clearTimeout: clock.clearTimeout });
    return { c, doc, history, clock, fetch, notices, win };
}

const STOP = '/api/engine-rebuild/stop';

// ============================================================== part A: the controller

test('Stop mid-text: every fetch of the chat is aborted in the same tick, and the POST goes in that tick', async () => {
    const { c, fetch } = await controller();
    const a = new AbortController();
    const b = new AbortController();
    c.track(a, { chat: 'story.json' });
    c.track(b, { chat: 'story.json' });
    c.stopAll();
    assert.equal(a.signal.aborted, true, 'the Rebuild fetch stops now, not 1.2 s later');
    assert.equal(b.signal.aborted, true, 'every fetch of the chat');
    assert.equal(fetch.to(STOP).length, 1, 'the stop POST went in the same tick');
    assert.equal(c.isIdle('story.json'), true);
});

test('a page that never started the answer (phone, second tab, reloaded page) stops it by chat id', async () => {
    const { c, fetch } = await controller();
    c.stopAll();
    assert.deepEqual(fetch.to(STOP)[0].body, { chat: 'story.json' });
});

test('this page\'s own stream adds its ids to the stop POST', async () => {
    const { c, fetch } = await controller();
    c.track(new AbortController(), { chat: 'story.json',
        ids: { session_id: 'sess-1', chat: 'story.json', agent_id: 'agent-a', junk: 'x' } });
    c.stopAll();
    assert.deepEqual(fetch.to(STOP)[0].body, { chat: 'story.json', session_id: 'sess-1', agent_id: 'agent-a' });
});

test('negative: a stream of another chat is not aborted by this chat\'s Stop', async () => {
    const { c } = await controller();
    const other = new AbortController();
    c.track(other, { chat: 'other.json' });
    c.stopAll();
    assert.equal(other.signal.aborted, false);
    assert.equal(c.isIdle('other.json'), false);
});

test('a handoff frame that arrived just before Stop: the hop never starts', async () => {
    const { c, clock } = await controller();
    let started = 0;
    const result = c.later(() => { started += 1; return 'hop'; }, 120);
    c.stopAll();
    await clock.advance(1000);
    assert.equal(started, 0);
    assert.equal(await result, undefined, 'whoever waits on the hop is let go');
    await flush();                                            // the stop POST has answered
    assert.equal(clock.pending(), 0, 'the timer itself was cleared');
});

test('a hop timer already handed to the event loop when Stop clears it still does not start the hop', async () => {
    // clearTimeout cannot recall a callback the loop has already queued; the generation check must catch it.
    const { win, doc, fetch, clock } = await controller();
    const c = SC.createStopController({ window: win, document: doc, fetch, setTimeout: clock.setTimeout,
                                        clearTimeout: () => {} });
    let hops = 0;
    const result = c.later(() => { hops += 1; return 'hop'; }, 120);
    c.stopAll();
    await clock.advance(1000);
    assert.equal(hops, 0, 'the late callback found its generation stale');
    assert.equal(await result, undefined);
});

test('negative: with no Stop the hop starts on time', async () => {
    const { c, clock } = await controller();
    let started = 0;
    const result = c.later(() => { started += 1; return 'hop'; }, 120);
    await clock.advance(119);
    assert.equal(started, 0);
    await clock.advance(1);
    assert.equal(started, 1);
    assert.equal(await result, 'hop');
});

test('negative: a Stop in another chat does not cancel this chat\'s hop', async () => {
    const { c, clock } = await controller();
    let started = 0;
    c.later(() => { started += 1; }, 120, 'story.json');
    c.stopAll({ chat: 'other.json' });
    await clock.advance(200);
    assert.equal(started, 1);
});

test('a start that fires late finds its generation stale even if its timer was not ours', async () => {
    const { c } = await controller();
    const stamp = c.stamp();
    assert.equal(c.isCurrent(stamp), true);
    c.stopAll();
    assert.equal(c.isCurrent(stamp), false);
    assert.equal(c.isCurrent(c.stamp()), true, 'what starts after the Stop is current');
});

test('Stop, then send again within 100 ms: nothing from the earlier Stop touches the new stream', async () => {
    const { c, clock } = await controller();
    c.track(new AbortController(), { chat: 'story.json' });
    c.stopAll();
    await clock.advance(50);
    const fresh = new AbortController();
    c.track(fresh, { chat: 'story.json' });
    await clock.advance(10000);
    assert.equal(fresh.signal.aborted, false, 'no late abort hits the new stream');
    assert.equal(c.isIdle('story.json'), false);
});

test('a relay queue of 3 steps: Stop empties it, a step chained from a stopped one never runs', async () => {
    const { c } = await controller();
    const q = c.queue();
    q.push({ name: 'one' });
    q.push({ name: 'two' });
    q.push({ name: 'three' });
    assert.equal(q.length, 3);
    const running = q.shift();
    assert.equal(running.name, 'one');
    c.stopAll();
    assert.equal(q.length, 0, 'the queued steps are gone');
    assert.equal(q.shift(), undefined);
    q.push({ name: 'chained', stopStamp: running.stopStamp });   // the running step's chain, after the Stop
    assert.equal(q.length, 0, 'a chain from a stopped step does not start');
    q.push({ name: 'new' });
    assert.equal(q.length, 1, 'a step queued after the Stop runs');
    assert.equal(q.shift().name, 'new');
});

test('auto-pilot and steer follow-ups are held after Stop until the next answer starts', async () => {
    const { c } = await controller();
    assert.equal(c.endedByStop(), false);
    c.stopAll();
    assert.equal(c.endedByStop('story.json'), true);
    assert.equal(c.endedByStop('other.json'), false, 'only the stopped chat');
    c.clearStopped('story.json');
    assert.equal(c.endedByStop('story.json'), false);
    c.markStopped('other.json');            // another page's Stop, told by ChatSync
    assert.equal(c.endedByStop('other.json'), true);
});

// ---- fix round 1: work a stopped flow caused is refused, even after the next answer cleared the latch

test('a flow\'s cause: work it causes is refused once the chat was stopped since, even after the latch cleared', async () => {
    const { c } = await controller();
    const cause = c.stamp();
    assert.equal(c.refused(cause), false, 'negative: no Stop, the work goes ahead');
    c.stopAll();
    assert.equal(c.refused(cause), true);
    c.clearStopped('story.json');                       // the person sent again: the latch is gone ...
    assert.equal(c.refused(cause), true, '... but the flow from before the Stop stays refused');
    assert.equal(c.refused(c.stamp()), false, 'negative: a flow that began after the Stop goes ahead');
    c.markStopped('story.json');                        // another page's Stop
    assert.equal(c.refused(c.stamp()), true, 'a flow started while the chat is ended by Stop is refused');
    assert.equal(c.refused(c.stamp('other.json')), false, 'negative: another chat is untouched');
});

test('the relay queue refuses a job whose cause was stopped (push returns 0), and takes a live cause\'s job', async () => {
    const { c } = await controller();
    const q = c.queue();
    const cause = c.stamp();
    c.stopAll();
    c.clearStopped('story.json');                       // the stopped flow pushes after the person sent again
    assert.equal(q.push({ name: 'late', stopStamp: cause }), 0, 'refused at the door');
    assert.equal(q.length, 0);
    assert.equal(q.push({ name: 'live', stopStamp: c.stamp() }), 1, 'negative: a live cause is queued');
    assert.equal(q.push({ name: 'no cause' }), 2, 'negative: a job with no cause is stamped now and queued');
});

test('Stop twice fast: one POST in flight at a time, and no error', async () => {
    const { c, fetch } = await controller();
    fetch.answer = (call) => (call.url === STOP ? { hold: true } : null);
    const first = c.stopAll().done;
    const second = c.stopAll().done;
    const third = c.stopAll().done;
    assert.equal(fetch.to(STOP).length, 1, 'the second press waits for the first POST');
    assert.equal(fetch.to(STOP).filter((x) => x.open).length, 1);
    fetch.to(STOP)[0].resolve(200);
    await flush();
    assert.ok(fetch.to(STOP).length <= 2, 'a burst of presses sends at most one more');
    assert.equal(fetch.to(STOP).filter((x) => x.open).length <= 1, true);
    fetch.to(STOP).forEach((x) => x.open && x.resolve(200));
    await flush();
    assert.deepEqual(await first, { ok: true });
    assert.deepEqual(await second, { ok: true });
    assert.deepEqual(await third, { ok: true });
});

test('the stop POST fails: the local stop already happened, a quiet line, one retry, then a final line', async () => {
    const { c, fetch, clock, notices, doc } = await controller();
    fetch.answer = (call) => (call.url === STOP ? { fail: true } : null);
    const live = new AbortController();
    c.track(live, { chat: 'story.json' });
    const { done } = c.stopAll();
    assert.equal(live.signal.aborted, true, 'the page stopped at once, whatever the server does');
    await flush();
    assert.deepEqual(notices, [SC.WORDS.retrying]);
    assert.equal(fetch.to(STOP).length, 1);
    await clock.advance(SC.RETRY_MS);
    assert.equal(fetch.to(STOP).length, 2, 'retried once');
    assert.deepEqual(await done, { ok: false });
    assert.equal(notices[notices.length - 1], SC.WORDS.failed);
    await clock.advance(60000);
    assert.equal(fetch.to(STOP).length, 2, 'only once');
    const btn = doc.getElementById('stop-btn');
    assert.equal(btn.disabled, false, 'Stop can be pressed again');
    assert.equal(btn.hasAttribute('data-stopping'), false);
});

test('negative: a stop POST the server refuses (HTTP 500) counts as not reached', async () => {
    const { c, fetch, clock, notices } = await controller();
    fetch.answer = (call) => (call.url === STOP ? { status: 500 } : null);
    const { done } = c.stopAll();
    await flush();
    await clock.advance(SC.RETRY_MS);
    assert.deepEqual(await done, { ok: false });
    assert.equal(notices[0], SC.WORDS.retrying);
});

test('the retry gets through: the quiet line is cleared and the Stop is ok', async () => {
    const { c, fetch, clock, notices } = await controller();
    let n = 0;
    fetch.answer = (call) => (call.url === STOP && ++n === 1 ? { fail: true } : null);
    const { done } = c.stopAll();
    await flush();
    await clock.advance(SC.RETRY_MS);
    assert.deepEqual(await done, { ok: true });
    assert.deepEqual(notices, [SC.WORDS.retrying, '']);
});

test('the bubble says Stopped the moment Stop is pressed: answer, hop and legacy relay bubble', async () => {
    const { c, doc, history, fetch } = await controller();
    fetch.answer = () => ({ hold: true });                    // the server has not answered yet
    history.appendChild(liveTurn(doc, 't1'));
    history.appendChild(hopTurn(doc, 'hop1'));
    history.appendChild(legacyTurn(doc, 'relay1'));
    const done = h(doc, 'article', { id: 'old', class: 'chat-turn' }, h(doc, 'div', { class: 'chat-rail' }));
    history.appendChild(done);
    c.stopAll();
    for (const id of ['t1', 'hop1', 'relay1']) {
        const turn = doc.getElementById(id);
        const marks = turn.querySelectorAll('.chat-stopped-mark');
        assert.equal(marks.length, 1, id + ' says Stopped');
        assert.equal(marks[0].textContent, SC.WORDS.stopped);
        assert.equal(marks[0].getAttribute('role'), 'status');
        assert.equal(turn.querySelectorAll('.animate-spin').length + turn.querySelectorAll('.animate-pulse').length, 0,
            id + ' stops moving');
    }
    assert.equal(doc.getElementById('t1').querySelector('.chat-rail').getAttribute('data-streaming'), 'false');
    assert.equal(doc.getElementById('t1').querySelector('.chat-body .chat-stopped-mark') !== null, true);
    assert.equal(doc.getElementById('relay1').querySelector('.streaming-indicator').classList.contains('hidden'), true);
    assert.equal(done.querySelectorAll('.chat-stopped-mark').length, 0, 'a finished answer is not marked');
    c.stopAll();
    assert.equal(doc.getElementById('t1').querySelectorAll('.chat-stopped-mark').length, 1, 'once, however often');
});

test('no live stream at all (a stale Stop button): nothing breaks, nothing is marked, the server is still asked', async () => {
    const { c, doc, fetch } = await controller();
    const out = c.stopAll();
    assert.equal(doc.querySelectorAll('.chat-stopped-mark').length, 0);
    assert.deepEqual(await out.done, { ok: true });
    assert.equal(fetch.to(STOP).length, 1);
});

test('the page with no history or Stop button at all (a bare page) does not throw', async () => {
    SC = SC || await import(modUrl('js', 'features', 'streaming', 'stop-controller.js'));
    const fetch = fakeFetch();
    const c = SC.createStopController({ window: { currentChat: 'x.json' }, document: makeDocument(), fetch });
    assert.deepEqual(await c.stopAll().done, { ok: true });
});

test('the Stop button shows it was pressed at once; a new stream gives it back', async () => {
    const { c, doc, fetch } = await controller();
    fetch.answer = () => ({ hold: true });
    const btn = doc.getElementById('stop-btn');
    c.stopAll();
    assert.equal(btn.disabled, true);
    assert.equal(btn.getAttribute('aria-busy'), 'true');
    assert.equal(btn.getAttribute('data-stopping'), 'true');
    assert.equal(btn.getAttribute('aria-label'), SC.WORDS.pressed);
    c.track(new AbortController(), { chat: 'story.json' });
    assert.equal(btn.disabled, false, 'the next answer can be stopped');
    assert.equal(btn.hasAttribute('data-stopping'), false);
    assert.equal(btn.getAttribute('aria-label'), 'Stop generation');
});

test('negative: a hidden Stop button is not left pressed for the next answer', async () => {
    const { c, doc } = await controller({ stopHidden: true });
    c.stopAll();
    assert.equal(doc.getElementById('stop-btn').hasAttribute('data-stopping'), false);
});

function outside(source, active = true) {
    return { isActive: () => active, source: () => source, bubble: () => 'ext1' };
}

test('an outside heartbeat stream: Stop ends its server work too', async () => {
    const { c, fetch } = await controller({ window: { activeAgentId: 'agent-h',
        _externalStreamHandler: outside('heartbeat') } });
    c.stopAll();
    assert.deepEqual(fetch.to('/api/heartbeat/stop')[0].body, { agent_id: 'agent-h', chat_file: 'story.json' });
    assert.equal(fetch.to(STOP).length, 1);
});

test('Heartbeat mode with no outside bubble still stops the heartbeat (what chat-pane.js did)', async () => {
    const { c, fetch } = await controller({ window: { activeAgentId: 'agent-h', interactionMode: 'heartbeat' } });
    c.stopAll();
    assert.equal(fetch.to('/api/heartbeat/stop').length, 1);
});

test('an outside agent stream with a session: Stop posts the agent stop route', async () => {
    const { c, fetch } = await controller({ window: { activeAgenticSessionId: 'sess-x',
        _externalStreamHandler: outside('') } });
    c.stopAll();
    assert.deepEqual(fetch.to('/api/agent/v1/stop')[0].body, { session_id: 'sess-x' });
});

test('an outside stream with no stop route: its bubble says the outside tool may still finish', async () => {
    const { c, doc, history, fetch } = await controller({ window: { _externalStreamHandler: outside('') } });
    history.appendChild(liveTurn(doc, 'ext1'));
    history.appendChild(liveTurn(doc, 't2'));
    c.stopAll();
    assert.equal(doc.getElementById('ext1').querySelector('.chat-stopped-mark').textContent, SC.WORDS.outside);
    assert.equal(doc.getElementById('t2').querySelector('.chat-stopped-mark').textContent, SC.WORDS.stopped);
    assert.equal(fetch.to('/api/agent/v1/stop').length + fetch.to('/api/heartbeat/stop').length, 0);
});

test('negative: on the Rebuild engine with no outside stream, a leftover session id is not sent to the agent stop route', async () => {
    const { c, fetch } = await controller({ window: { activeAgenticSessionId: 'rebuild-sess' } });
    c.stopAll();
    assert.equal(fetch.to('/api/agent/v1/stop').length, 0);
});

test('oneengine-a: a page still stamped stable has no old-engine session to stop -- Stop goes to the new engine only', async () => {
    // Before oneengine-a, engineMode 'stable' made Stop post the old engine's session stop. The page now
    // runs only the new engine, so a stale 'stable' stamp must not reach the old route.
    const { c, fetch } = await controller({ window: { activeAgenticSessionId: 'stable-sess', engineMode: 'stable' } });
    c.stopAll();
    await flush();
    assert.equal(fetch.to('/api/agent/v1/stop').length, 0, 'no old-engine stop');
    assert.equal(fetch.to(STOP).length, 1, 'the new engine\'s Stop is posted');
});

test('every stop step runs even when one of them throws', async () => {
    const { c, fetch } = await controller();
    const ran = [];
    c.onStop(() => { ran.push(1); throw new Error('boom'); });
    c.onStop(({ chat }) => { ran.push(chat); });
    c.stopAll();
    assert.deepEqual(ran, [1, 'story.json']);
    assert.equal(fetch.to(STOP).length, 1);
});

test('a stop POST that never answers is given up on, retried once, and does not block the next Stop', async () => {
    const { c, fetch, clock, notices } = await controller();
    fetch.answer = (call) => (call.url === STOP ? { hold: true } : null);
    const first = c.stopAll().done;
    await clock.advance(SC.STOP_TIMEOUT_MS);
    assert.equal(notices[0], SC.WORDS.retrying, 'a hung server counts as not reached');
    await clock.advance(SC.RETRY_MS);
    assert.equal(fetch.to(STOP).length, 2);
    await clock.advance(SC.STOP_TIMEOUT_MS);
    assert.deepEqual(await first, { ok: false });
    fetch.answer = null;
    assert.deepEqual(await c.stopAll().done, { ok: true }, 'the next Stop goes out');
    assert.equal(fetch.to(STOP).length, 3);
});

test('a new send waits for the stop POST to settle, so the server hears the Stop first', async () => {
    const { c, fetch, clock } = await controller();
    assert.equal(c.stopSettled(), null, 'no Stop in flight: nothing to wait for');
    fetch.answer = (call) => (call.url === STOP ? { hold: true } : null);
    c.stopAll();
    let through = false;
    c.stopSettled().then(() => { through = true; });
    await flush();
    assert.equal(through, false);
    fetch.to(STOP)[0].resolve(200);
    await flush();
    assert.equal(through, true);
    c.stopAll();                                              // a server that never answers
    let late = false;
    c.stopSettled().then(() => { late = true; });
    await clock.advance(SC.SEND_WAIT_MAX_MS);
    assert.equal(late, true, 'a send is never held longer than the cap');
});

// ============================================================== part B: the real page modules

const page = { doc: null, fetch: null };

function realFetch() {
    const calls = [];
    const f = async (url, init = {}) => {
        const u = String(url);
        const call = { url: u, body: init.body ? JSON.parse(init.body) : null, signal: init.signal };
        calls.push(call);
        if (f.answer) {
            const a = f.answer(call);
            if (a) return a;
        }
        return new Response('{}', { status: 200 });
    };
    f.calls = calls;
    f.to = (u) => calls.filter((c) => c.url.startsWith(u));
    return f;
}

/** A stream response that stays open until its fetch is aborted (as the browser's does). */
function openStream(signal) {
    let ctl;
    const body = new ReadableStream({ start(c) { ctl = c; } });
    if (signal) signal.addEventListener('abort', () => {
        try { ctl.error(new DOMException('The operation was aborted.', 'AbortError')); } catch (_) { /* closed */ }
    });
    return new Response(body, { status: 200 });
}

async function setupPage() {
    if (page.doc) return page;
    const doc = makeDocument();
    buildPage(doc);
    globalThis.window = globalThis;
    globalThis.document = doc;
    globalThis.localStorage = { getItem: () => null, setItem() {}, removeItem() {} };
    globalThis.CustomEvent = globalThis.CustomEvent || class CustomEvent extends Event {
        constructor(t, o) { super(t); this.detail = o && o.detail; }
    };
    window.addEventListener = window.addEventListener || (() => {});
    window.currentChat = 'story.json';
    window.engineMode = 'rebuild';
    window.showToast = () => {};
    window.pollHistory = () => {};
    window.playNotificationSound = () => {};
    page.fetch = realFetch();
    globalThis.fetch = page.fetch;
    page.doc = doc;
    page.sc = await import(modUrl('js', 'features', 'streaming', 'stop-controller.js'));
    page.client = (await import(modUrl('js', 'services', 'rebuild_stream_client.js'))).rebuildStreamClient;
    page.pane = await import(modUrl('js', 'components', 'chat-pane.js'));
    return page;
}

function resetPage(p) {
    p.fetch.calls.length = 0;
    p.fetch.answer = null;
    p.sc.stopController.clearStopped('story.json');
    p.sc.stopController.releaseButton();
    window.interactionMode = '';
    window.activeAgentId = '';
    window.activeAgenticSessionId = null;
}

test('page: Stop mid-answer ends the real Rebuild fetch at once, with one stop POST carrying its ids', async () => {
    const p = await setupPage();
    resetPage(p);
    p.fetch.answer = (call) => (call.url === '/api/engine-rebuild/chat' ? openStream(call.signal) : null);
    let done = 0;
    const run = p.client.sendMessage('hi', [], { chat: 'story.json', agent_id: 'agent-a' }, { onDone: () => { done += 1; } });
    await flush();
    assert.equal(p.client.isStreamActive, true);
    const ack = window.stopGeneration();
    assert.equal(p.fetch.to('/api/engine-rebuild/chat')[0].signal.aborted, true, 'aborted in the press');
    await run;
    assert.equal(done, 1, 'the answer ended through its own end path');
    const stops = p.fetch.to('/api/engine-rebuild/stop');
    assert.equal(stops.length, 1, 'one stop POST, not one from the page and one from the client');
    assert.deepEqual(stops[0].body, { chat: 'story.json', agent_id: 'agent-a' });
    assert.deepEqual(await ack, { ok: true }, 'stopGeneration answers how the Stop went (the keys card reads it)');
    assert.equal(p.sc.stopController.isIdle('story.json'), true);
});

test('page: a Continue in progress is stopped like any stream', async () => {
    const p = await setupPage();
    resetPage(p);
    p.fetch.answer = (call) => (call.url === '/api/engine-rebuild/chat' ? openStream(call.signal) : null);
    const run = p.client.sendMessage('', [], { chat: 'story.json', agent_id: 'agent-a', continue_of: 7 }, {});
    await flush();
    window.stopGeneration();
    await run;
    assert.equal(p.fetch.to('/api/engine-rebuild/chat')[0].signal.aborted, true);
    assert.equal(p.client.isStreamActive, false);
});

test('page: send again right after Stop -- the server hears the Stop before the new message, and the new answer runs', async () => {
    const p = await setupPage();
    resetPage(p);
    let releaseStop;
    p.fetch.answer = (call) => {
        if (call.url === '/api/engine-rebuild/stop') return new Promise((r) => { releaseStop = () => r(new Response('{}')); });
        if (call.url === '/api/engine-rebuild/chat') return openStream(call.signal);
        return null;
    };
    window.stopGeneration();
    p.sc.stopController.clearStopped('story.json');   // the person's send (engineDispatcher) lifts the latch
    const run = p.client.sendMessage('again', [], { chat: 'story.json', agent_id: 'agent-a' }, {});
    await flush();
    assert.equal(p.fetch.to('/api/engine-rebuild/chat').length, 0, 'the new message waits for the Stop to land');
    releaseStop();
    await flush();
    const chats = p.fetch.to('/api/engine-rebuild/chat');
    assert.equal(chats.length, 1);
    assert.equal(chats[0].signal.aborted, false, 'the new answer is not touched by the earlier Stop');
    await new Promise((r) => setTimeout(r, 150));
    assert.equal(chats[0].signal.aborted, false, 'nor by anything late');
    p.fetch.answer = (call) => (call.url === '/api/engine-rebuild/chat' ? openStream(call.signal) : null);
    await Promise.all([window.stopGeneration(), run]);
});

test('page: Heartbeat mode -- stopGeneration still stops the heartbeat runtime', async () => {
    const p = await setupPage();
    resetPage(p);
    window.interactionMode = 'heartbeat';
    window.activeAgentId = 'agent-h';
    await window.stopGeneration();
    assert.deepEqual(p.fetch.to('/api/heartbeat/stop')[0].body, { agent_id: 'agent-h', chat_file: 'story.json' });
});

test('page: on the phone or a second tab Stop shows while the other page answers, and posts by chat id', async () => {
    const p = await setupPage();
    resetPage(p);
    window.ChatSync = { isTurnInFlight: () => true, showNotice() {} };
    try {
        window.setStreamingState(false);                       // nothing streams on this page
        const btn = p.doc.getElementById('stop-btn');
        assert.equal(btn.classList.contains('hidden'), false, 'ChatSync shows Stop here');
        const ack = window.stopGeneration();
        assert.equal(btn.getAttribute('data-stopping'), 'true', 'pressed at once');
        assert.deepEqual(p.fetch.to('/api/engine-rebuild/stop')[0].body, { chat: 'story.json' });
        await ack;
        window.ChatSync.isTurnInFlight = () => false;          // turn_ended reached this page
        window.setStreamingState(false);
        assert.equal(btn.classList.contains('hidden'), true);
        assert.equal(btn.hasAttribute('data-stopping'), false, 'the next answer gets a fresh Stop');
    } finally {
        delete window.ChatSync;
    }
});

// ---- chat-steer.js: waiting words after Stop stay; they are not sent on their own

function loadSteer() {
    const code = read('js', 'features', 'chatsync', 'chat-steer.js');
    const shown = {};
    const root = {
        currentChat: 'story.json',
        HRStop: page.sc.stopController,
        ChatSteerBubble: {
            MARKS: { steer: 'steer' },
            find: (id) => shown[id] || null, notCancelled: () => true, saved: () => false,
            paint: (id, item) => { shown[id] = item.text; }, show: (id, item) => { shown[id] = item.text; },
            remove: (id) => { delete shown[id]; },
        },
        ChatSteerWords: { giveBack() {}, saveHeld() {}, waitingFor() {} },
        ChatSync: { isTurnInFlight: () => false, newActionId: () => 'w1', deviceName: () => 'phone',
                    showNotice() {}, listen() {} },
        _hyperRelayActiveStreamState: null,
        addEventListener() {},
    };
    const ctx = vm.createContext({
        window: root, document: page.doc, fetch: (...a) => globalThis.fetch(...a),
        setTimeout, clearTimeout, Promise, Object, Math, Date, JSON, String, Array, encodeURIComponent, console,
    });
    vm.runInContext(code.replace(/\}\(typeof window[^)]*\)\);\s*$/, '}(window));'), ctx);
    return { steer: root.ChatSteer, shown, root };
}

function steerServer(p) {
    p.fetch.answer = (call) => {
        if (call.url === '/api/chatsync/steer') return new Response(JSON.stringify({ mode: 'wait', held: true }));
        if (call.url.startsWith('/api/chatsync/turn')) return new Response(JSON.stringify({ held: false }));
        if (call.url.startsWith('/api/chatsync/steer?')) {
            return new Response(JSON.stringify({ pending: [{ id: 'w1', text: 'also this' }], held: false }));
        }
        if (call.url === '/api/chatsync/steer/claim') return new Response(JSON.stringify({ claim: 'c1', items: [] }));
        return null;
    };
}

test('page: steer words waiting when Stop is pressed are not sent on their own, and still shown', async () => {
    const p = await setupPage();
    resetPage(p);
    const { steer, shown } = loadSteer();
    steerServer(p);
    await steer.send('story.json', 'also this', { keepBox: true });
    p.sc.stopController.stopAll();
    steer.ownAnswerEnded('story.json');                       // the stopped answer's own end
    await settle();                                            // the follow-up would have reached its claim by now
    assert.equal(p.fetch.to('/api/chatsync/steer/claim').length, 0, 'no follow-up after Stop');
    assert.equal(shown.w1, 'also this', 'the words stay where the person can see them');
});

test('negative: with no Stop, the same answer end starts the follow-up', async () => {
    const p = await setupPage();
    resetPage(p);
    const { steer } = loadSteer();
    steerServer(p);
    await steer.send('story.json', 'also this', { keepBox: true });
    steer.ownAnswerEnded('story.json');
    await until(() => p.fetch.to('/api/chatsync/steer/claim').length > 0);
    assert.equal(p.fetch.to('/api/chatsync/steer/claim').length, 1);
});

test('page: another page\'s Stop (turn_ended, reason stopped) holds the follow-up here; the next turn_started frees it', async () => {
    const p = await setupPage();
    resetPage(p);
    const { steer } = loadSteer();
    steerServer(p);
    await steer.send('story.json', 'also this', { keepBox: true });
    steer.onEvent({ type: 'turn_ended', chat_id: 'story.json', payload: { reason: 'stopped' } });
    await settle();
    assert.equal(p.fetch.to('/api/chatsync/steer/claim').length, 0);
    assert.equal(p.sc.stopController.endedByStop('story.json'), true);
    steer.onEvent({ type: 'turn_started', chat_id: 'story.json', payload: {} });
    assert.equal(p.sc.stopController.endedByStop('story.json'), false, 'a new answer started: words wait for its end');
});

// ---- relay-orchestrator.js: a hop whose frame came before Stop never starts

test('page: a handoff frame that arrived just before Stop -- the real hop never starts', async () => {
    const p = await setupPage();
    resetPage(p);
    await import(modUrl('js', 'components', 'relay-orchestrator.js'));
    const real = window.setStreamingState;
    let hops = 0;
    window.setStreamingState = (on) => { if (on) hops += 1; return real(on); };
    try {
        window.handleRebuildHandoff(null, { target_slug: 'bee', target_agent_id: 'agent-b', source_slug: 'a' });
        window.stopGeneration();
        await new Promise((r) => setTimeout(r, 200));
        assert.equal(hops, 0, 'the hop did not start');
        assert.equal(p.fetch.to('/api/engine-rebuild/chat').length, 0);
    } finally {
        window.setStreamingState = real;
    }
});

test('negative: with no Stop the real hop starts', async () => {
    const p = await setupPage();
    resetPage(p);
    await import(modUrl('js', 'components', 'relay-orchestrator.js'));
    const real = window.setStreamingState;
    let hops = 0;
    window.setStreamingState = (on) => { if (on) hops += 1; return real(on); };
    const history = p.doc.getElementById('chat-history');
    history.remove();                                          // the hop stops at its bubble; it did start
    try {
        window.handleRebuildHandoff(null, { target_slug: 'bee', target_agent_id: 'agent-b', source_slug: 'a' });
        await new Promise((r) => setTimeout(r, 200));
        assert.equal(hops, 1);
    } finally {
        window.setStreamingState = real;
        p.doc.body.appendChild(history);
    }
});

test('page: Stop during a relay hop ends its new-engine fetch at once and shows no error (oneengine-a)', async () => {
    // Before oneengine-a the relay step ran the old engine (executeRelayHandoff -> /api/relay/trigger/stream).
    // The only relay hop now is the new engine's own: handleRebuildHandoff -> /api/engine-rebuild/chat.
    const p = await setupPage();
    resetPage(p);
    await import(modUrl('js', 'components', 'relay-orchestrator.js'));
    assert.equal(typeof window.executeRelayHandoff, 'undefined', 'the old engine relay step is gone');
    const history = p.doc.getElementById('chat-history');
    history.insertAdjacentHTML = (where, html) => {
        const id = /id="([^"]+)"/.exec(html)[1];
        const content = h(p.doc, 'div', { class: 'handoff-stream-content' });
        if (!content.childNodes) content.childNodes = [];      // the key-pool checkpoint reads it
        history.appendChild(h(p.doc, 'div', { id, class: 'ai-message chat-message' }, content));
    };
    const toasts = [];
    window.showToast = (message, kind) => toasts.push(kind);
    window.scrollToBottom = () => {};
    p.fetch.answer = (call) => (call.url === '/api/engine-rebuild/chat' ? openStream(call.signal) : null);
    try {
        window.handleRebuildHandoff(null, { target_slug: 'bee', target_agent_id: 'agent-b', source_slug: 'a' });
        await until(() => p.fetch.to('/api/engine-rebuild/chat').length > 0);
        const hopFetch = p.fetch.to('/api/engine-rebuild/chat')[0];
        assert.equal(p.fetch.to('/api/relay/trigger/stream').length, 0, 'no old engine relay route');
        window.stopGeneration();
        assert.equal(hopFetch.signal.aborted, true, 'the relay hop is in reach of Stop');
        await settle(100);
        assert.deepEqual(toasts.filter((k) => k === 'error'), [], 'a Stop is not an error card');
    } finally {
        p.fetch.answer = null;
        delete history.insertAdjacentHTML;
        history.children.slice().forEach((c) => c.remove());
        window.showToast = () => {};
    }
});

test('page: Stop pressed twice fast -- one stop POST in flight, both presses answered, no error', async () => {
    const p = await setupPage();
    resetPage(p);
    let release;
    p.fetch.answer = (call) => (call.url === '/api/engine-rebuild/stop'
        ? new Promise((r) => { release = () => r(new Response('{}')); }) : null);
    const one = window.stopGeneration();
    const two = window.stopGeneration();
    assert.equal(p.fetch.to('/api/engine-rebuild/stop').length, 1);
    p.fetch.answer = null;
    release();
    assert.deepEqual(await one, { ok: true });
    assert.deepEqual(await two, { ok: true });
});

// ---- auto-pilot.js: nothing runs on its own after Stop

test('page: auto-pilot is held after Stop and runs again once the next answer starts', async () => {
    const p = await setupPage();
    resetPage(p);
    window.interactionMode = 'auto';
    await import(modUrl('js', 'components', 'auto-pilot.js'));
    window.loadAutoPilotSettings();
    let looked = 0;
    const realQuery = p.doc.querySelector;
    p.doc.querySelector = (s) => { if (String(s).startsWith('[data-msg-id=')) looked += 1; return realQuery(s); };
    try {
        p.sc.stopController.stopAll();
        await window.runAutoPilot('m-stopped');
        assert.equal(looked, 0, 'held: auto-pilot did not look at the stopped answer');
        p.sc.stopController.clearStopped('story.json');
        await window.runAutoPilot('m-next');
        assert.equal(looked, 1, 'after the next answer starts it runs');
    } finally {
        p.doc.querySelector = realQuery;
        window.interactionMode = '';
        window.loadAutoPilotSettings();
    }
});

test('page: a Stop pressed while auto-pilot waits for the page halts it before it acts', async () => {
    const p = await setupPage();
    resetPage(p);
    window.interactionMode = 'auto';
    window.loadAutoPilotSettings();
    let looked = 0;
    const realQuery = p.doc.querySelector;
    p.doc.querySelector = (s) => { if (String(s).startsWith('[data-msg-id=')) looked += 1; return realQuery(s); };
    try {
        const run = window.runAutoPilot('m-live');
        p.sc.stopController.stopAll();
        await run;
        assert.equal(looked, 0);
    } finally {
        p.doc.querySelector = realQuery;
        window.interactionMode = '';
        window.loadAutoPilotSettings();
    }
});

// ---- fix round 1: a Stop pressed while auto-pilot is mid-run starts nothing afterwards

/**
 * A finished answer with one patch card and a hand-off tag, auto-pilot on, and the page around it:
 * applyPatch is held until the test lets it answer; sends, toasts and the relay fetch are recorded.
 */
async function autoPilotRun(p, msgId) {
    await import(modUrl('js', 'components', 'relay-orchestrator.js'));
    await import(modUrl('js', 'components', 'auto-pilot.js'));
    window.interactionMode = 'auto';
    window.loadAutoPilotSettings();
    window.isWaitingForAI = false;
    window.activeAgentId = 'agent-a';
    const history = p.doc.getElementById('chat-history');
    const msg = h(p.doc, 'div', { class: 'ai-message', 'data-msg-id': msgId, 'data-full-response': 'Done. [!bee]' },
        h(p.doc, 'div', { class: 'patch-card', 'data-filepath': 'a.py' },
            h(p.doc, 'span', { class: 'patch-search-data' }, 'old'),
            h(p.doc, 'span', { class: 'patch-replace-data' }, 'new'),
            h(p.doc, 'button', { class: 'apply-patch-btn' })));
    history.appendChild(msg);
    const box = p.doc.body.appendChild(h(p.doc, 'textarea', { id: 'user-input' }));
    history.insertAdjacentHTML = (where, html) => {
        const id = /id="([^"]+)"/.exec(html)[1];
        history.appendChild(h(p.doc, 'div', { id, class: 'ai-message chat-message' },
            h(p.doc, 'div', { class: 'relay-stream-content' })));
    };
    const run = { sends: 0, toasts: [], applying: false, answer: null };
    window.sendMessage = async () => { run.sends += 1; };
    window.showToast = (text) => run.toasts.push(String(text));
    window.scrollToBottom = () => {};
    window.applyPatch = () => new Promise((resolve) => { run.applying = true; run.answer = resolve; });
    p.fetch.answer = (call) => {
        if (call.url === '/api/agents') {
            return new Response(JSON.stringify({ agents: [{ id: 'agent-b', slug: 'bee', name: 'Bee' }] }));
        }
        if (call.url.startsWith('/api/files/read')) return new Response(JSON.stringify({ content: 'old' }));
        if (call.url === '/api/relay/trigger/stream') return openStream(call.signal);
        return null;
    };
    run.relayed = () => p.fetch.to('/api/relay/trigger/stream').length;
    run.fixing = () => run.toasts.filter((t) => t.includes('Auto-Fixing')).length;
    run.done = () => {
        if (run.answer) run.answer({ success: true });   // a red run must not leave auto-pilot hanging
        p.sc.stopController.stopAll();                 // ends a relay step a negative test started
        p.sc.stopController.clearStopped('story.json');
        msg.remove();
        box.remove();
        delete history.insertAdjacentHTML;
        history.children.slice().forEach((c) => c.remove());
        window.showToast = () => {};
        window.interactionMode = '';
        window.loadAutoPilotSettings();
    };
    return run;
}

test('page: Stop mid patch-apply with [!bee] in the message -- no relay step and no send afterwards', async () => {
    const p = await setupPage();
    resetPage(p);
    const run = await autoPilotRun(p, 'm-fix-1');
    try {
        const going = window.runAutoPilot('m-fix-1');
        await until(() => run.applying);
        window.stopGeneration();
        p.sc.stopController.clearStopped('story.json');    // the person sends again while the patch is applied
        run.answer({ success: true });
        await going;
        await settle(100);
        assert.equal(run.relayed(), 0, 'no /api/relay/trigger/stream after Stop');
        assert.equal(run.sends, 0, 'no sendMessage after Stop');
    } finally { run.done(); }
});

test('negative: with no Stop the same patch-apply ends, and the page posts no old relay route (oneengine-a)', async () => {
    // Before oneengine-a the page scanned the answer for [!bee] and posted the old engine's relay route.
    // The new engine hands off itself (a handoff frame -> handleRebuildHandoff), so the page posts nothing.
    const p = await setupPage();
    resetPage(p);
    const run = await autoPilotRun(p, 'm-fix-2');
    try {
        const going = window.runAutoPilot('m-fix-2');
        await until(() => run.applying);
        run.answer({ success: true });
        await going;
        await settle(200);
        assert.equal(run.relayed(), 0, 'no /api/relay/trigger/stream');
        assert.equal(p.fetch.to('/api/agent/v1/chat').length + p.fetch.to('/api/external_ai').length, 0);
        assert.equal(run.sends, 0, 'a patch that applied sends nothing on its own');
    } finally { run.done(); }
});

test('page: Stop mid patch-apply of a patch that fails -- no Auto-Fixing retry, latch stays set', async () => {
    const p = await setupPage();
    resetPage(p);
    const run = await autoPilotRun(p, 'm-fix-3');
    try {
        const going = window.runAutoPilot('m-fix-3');
        await until(() => run.applying);
        window.stopGeneration();
        run.answer({ success: false, message: 'search block not found' });
        await going;
        await settle(100);
        assert.equal(run.fixing(), 0, 'no "Auto-Fixing" toast after Stop');
        assert.equal(run.sends, 0);
        assert.equal(run.relayed(), 0);
        assert.equal(p.sc.stopController.endedByStop('story.json'), true, 'a refused retry does not clear the latch');
    } finally { run.done(); }
});

test('page: Stop during the 1 s Auto-Fixing wait -- no send, and the latch stays set', async () => {
    const p = await setupPage();
    resetPage(p);
    const run = await autoPilotRun(p, 'm-fix-4');
    try {
        const going = window.runAutoPilot('m-fix-4');
        await until(() => run.applying);
        run.answer({ success: false, message: 'search block not found' });
        await until(() => run.fixing() > 0);
        window.stopGeneration();
        await going;
        await settle(100);
        assert.equal(run.sends, 0, 'the retry is not sent');
        assert.equal(run.relayed(), 0);
        assert.equal(p.sc.stopController.endedByStop('story.json'), true, 'the latch stays set');
    } finally { run.done(); }
});

test('negative: with no Stop a failed patch is retried (one send)', async () => {
    const p = await setupPage();
    resetPage(p);
    const run = await autoPilotRun(p, 'm-fix-5');
    try {
        const going = window.runAutoPilot('m-fix-5');
        await until(() => run.applying);
        run.answer({ success: false, message: 'search block not found' });
        await going;
        assert.equal(run.sends, 1, 'the Auto-Fixing retry is sent');
    } finally { run.done(); }
});

test('page: the old tag pre-scan is a no-op -- no agent lookup, no old relay route, Stop or no Stop (oneengine-a)', async () => {
    // Before oneengine-a processMessageForRelay looked up the tagged agent and queued an old engine relay
    // step. It stays as a no-op for its callers; the new engine's handoff frame is the only hop.
    const p = await setupPage();
    resetPage(p);
    const run = await autoPilotRun(p, 'm-fix-6');
    try {
        const msg = p.doc.querySelector('[data-msg-id="m-fix-6"]');
        assert.equal(await window.processMessageForRelay(msg, 'm-fix-6'), undefined);
        await settle(100);
        assert.equal(p.fetch.to('/api/agents').length, 0, 'no agent lookup');
        assert.equal(run.relayed(), 0, 'no old relay route with no Stop');
        window.stopGeneration();
        p.sc.stopController.clearStopped('story.json');
        await window.processMessageForRelay(msg, 'm-fix-6');
        await settle(100);
        assert.equal(run.relayed(), 0, 'nor after a Stop');
        assert.equal(run.toasts.filter((t) => t.includes('Handing off')).length, 0, 'no hand-off toast');
    } finally { run.done(); }
});

test('page: auto-pilot caused by a flow from before a Stop does not run, even after the latch cleared', async () => {
    const p = await setupPage();
    resetPage(p);
    const run = await autoPilotRun(p, 'm-fix-7');
    try {
        const cause = p.sc.stopController.stamp();       // e.g. the relay step that answered
        window.stopGeneration();
        p.sc.stopController.clearStopped('story.json');
        const stale = window.runAutoPilot('m-fix-7', cause);
        await settle(700);                               // past auto-pilot's 500 ms wait for the page
        assert.equal(run.applying, false, 'the stopped flow\'s auto-pilot does not apply the patch');
        await stale;
        const live = window.runAutoPilot('m-fix-7', p.sc.stopController.stamp());
        await until(() => run.applying);
        assert.equal(run.applying, true, 'negative: a live cause runs it');
        run.answer({ success: true });
        await live;
    } finally { run.done(); }
});

test('the post-answer auto-pilot timers are Stop-cancellable and the relay passes its cause on', () => {
    for (const f of [['js', 'components', 'chat-pane.js'], ['js', 'components', 'chat-send.js'],
                     ['js', 'components', 'poll-history', 'agentic.js'], ['js', 'components', 'relay-orchestrator.js']]) {
        assert.doesNotMatch(read(...f), /setTimeout\(\(\) => (window\.)?runAutoPilot\(/, f.join('/'));
    }
    // oneengine-a: the old engine relay step (which ran auto-pilot on its answer with its cause) is gone;
    // the relay file starts no auto-pilot of its own, so there is no cause to lose.
    assert.doesNotMatch(read('js', 'components', 'relay-orchestrator.js'), /runAutoPilot\(/);
});

test('page: steer follow-up -- a Stop while it waits for the chat to be free claims and sends nothing', async () => {
    const p = await setupPage();
    resetPage(p);
    const { steer, root } = loadSteer();
    steerServer(p);
    let free;
    const answer = p.fetch.answer;
    p.fetch.answer = (call) => (call.url.startsWith('/api/chatsync/turn') && !free
        ? new Promise((r) => { free = () => r(answer(call)); }) : answer(call));
    let sent = 0;
    root.HyperRelaySendFollowUp = () => { sent += 1; };
    await steer.send('story.json', 'also this', { keepBox: true });
    steer.ownAnswerEnded('story.json');                       // the answer ended normally
    await until(() => !!free);
    p.sc.stopController.stopAll();                            // the stale Stop button, pressed now
    free();
    await settle(100);
    assert.equal(p.fetch.to('/api/chatsync/steer/claim').length, 0, 'no claim after Stop');
    assert.equal(sent, 0);
});

test('page: steer follow-up -- a Stop while the claim is answered gives the words back, sends nothing', async () => {
    const p = await setupPage();
    resetPage(p);
    const { steer, root } = loadSteer();
    steerServer(p);
    let claimed;
    const answer = p.fetch.answer;
    p.fetch.answer = (call) => (call.url === '/api/chatsync/steer/claim'
        ? new Promise((r) => { claimed = () => r(new Response(JSON.stringify(
            { claim: 'c1', items: [{ id: 'w1', text: 'also this' }] }))); }) : answer(call));
    let sent = 0;
    root.HyperRelaySendFollowUp = () => { sent += 1; };
    await steer.send('story.json', 'also this', { keepBox: true });
    steer.ownAnswerEnded('story.json');
    await until(() => !!claimed);
    p.sc.stopController.stopAll();
    p.sc.stopController.clearStopped('story.json');           // even if the person sent meanwhile
    claimed();
    await until(() => p.fetch.to('/api/chatsync/steer/release').length > 0);
    assert.equal(sent, 0, 'the follow-up is not sent');
    assert.equal(p.fetch.to('/api/chatsync/steer/release').length, 1, 'the claim is given back');
});

test('negative: with no Stop the claimed follow-up is sent', async () => {
    const p = await setupPage();
    resetPage(p);
    const { steer, root } = loadSteer();
    steerServer(p);
    const answer = p.fetch.answer;
    p.fetch.answer = (call) => (call.url === '/api/chatsync/steer/claim'
        ? new Response(JSON.stringify({ claim: 'c1', items: [{ id: 'w1', text: 'also this' }] })) : answer(call));
    let sent = 0;
    root.HyperRelaySendFollowUp = () => { sent += 1; };
    await steer.send('story.json', 'also this', { keepBox: true });
    steer.ownAnswerEnded('story.json');
    await until(() => sent > 0);
    assert.equal(sent, 1);
});

// ---- the old paths are gone (a tripwire: no 1.2 s late abort, no second stop wrapper)

test('app.js no longer delays the abort or wraps Stop a second time', () => {
    const app = read('js', 'app.js');
    assert.doesNotMatch(app, /engineDispatcher\.abort\(\)/, 'the 1200 ms late abort is gone');
    assert.doesNotMatch(app, /__hyperrelay_wrapped__/, 'one Stop, not a wrapper around it');
    assert.doesNotMatch(app, /let activeAgenticSessionId/, 'the never-set session id is gone');
    assert.match(app, /stopController\.onStop\(/);
    assert.doesNotMatch(read('js', 'components', 'chat-pane.js'), /currentRelayAbortController/,
        'the never-assigned relay controller path is gone');
});

// ---- fix round 2: the tool continuation stops on Stop, and its queue starts nothing after one

// oneengine-a: a continuation is now the chat's next message on the new engine (askNewEngine ->
// window.sendMessageStreaming), no longer the old engine's /api/external_ai/stream. The page's send is
// stood in for by the real rebuild stream client, so the request goes through the real door.
const CONTINUE = '/api/engine-rebuild/chat';
const OLD_CONTINUE = '/api/external_ai/stream';

/** The page around tool-execution.js: the page's one send (the real client), held-open new-engine streams. */
async function toolRun(p) {
    await import(modUrl('js', 'components', 'tool-execution.js'));
    const history = p.doc.getElementById('chat-history');
    ['formatMessageWithCode', 'formatAIResponseSafe', 'escapeHtmlForDiff'].forEach((f) => { window[f] = (t) => t; });
    window.scrollToBottom = () => {};
    const run = { streams: [], polls: 0, sent: [] };
    const realSend = window.sendMessageStreaming;
    window.sendMessageStreaming = async (text) => {
        run.sent.push(text);
        await p.client.sendMessage(text, [], { chat: 'story.json', stream: true }, {});
    };
    window.pollHistory = () => { run.polls += 1; };
    p.fetch.answer = (call) => {
        if (call.url !== CONTINUE) return null;
        let ctl;
        const body = new ReadableStream({ start(c) { ctl = c; } });
        if (call.signal) call.signal.addEventListener('abort', () => {
            try { ctl.error(new DOMException('The operation was aborted.', 'AbortError')); } catch (_) { /* closed */ }
        });
        call.finish = () => { ctl.close(); };   // the answer ends
        run.streams.push(call);
        return new Response(body, { status: 200 });
    };
    run.old = () => p.fetch.to(OLD_CONTINUE).length + p.fetch.to('/api/external_ai').length;
    run.done = () => {
        p.sc.stopController.stopAll();             // ends a continuation a negative test left open
        p.sc.stopController.clearStopped('story.json');
        history.children.slice().forEach((c) => c.remove());
        window.pollHistory = () => {};
        window.sendMessageStreaming = realSend;
    };
    return run;
}

test('page: Stop during tool continuation A (new engine) -- A is aborted and queued B never starts', async () => {
    const p = await setupPage();
    resetPage(p);
    const run = await toolRun(p);
    try {
        window.continueWithToolResults('read_file', 'a.py', 'aaa');
        await until(() => run.streams.length === 1);
        assert.match(run.sent[0], /Results of read_file a\.py:\n\naaa\n\nPlease continue/, 'A goes in as the next message');
        window.continueWithToolResults('read_file', 'b.py', 'bbb');   // waits for A
        window.stopGeneration();
        assert.equal(run.streams[0].signal && run.streams[0].signal.aborted, true, 'A is aborted at once');
        await settle(100);
        assert.equal(run.streams.length, 1, 'B never starts after Stop');
        assert.equal(run.sent.length, 1, 'B is never sent');
        assert.equal(run.old(), 0, 'no old engine route');
        assert.equal(run.polls, 0, 'a Stop is not an error (no error refresh)');
        assert.equal(p.sc.stopController.isIdle('story.json'), true);
    } finally { run.done(); }
});

test('negative: with no Stop the queued continuation B runs once A ends', async () => {
    const p = await setupPage();
    resetPage(p);
    const run = await toolRun(p);
    try {
        window.continueWithToolResults('read_file', 'a.py', 'aaa');
        await until(() => run.streams.length === 1);
        window.continueWithToolResults('read_file', 'b.py', 'bbb');
        run.streams[0].finish();
        await until(() => run.streams.length === 2);
        assert.equal(run.streams.length, 2, 'B starts after A');
        run.streams[1].finish();
        await settle(50);
        assert.equal(run.sent.length, 2, 'each continuation is its own message, in order');
        assert.match(run.sent[1], /b\.py:\n\nbbb/);
        assert.equal(run.old(), 0, 'no old engine route');
    } finally { run.done(); }
});

test('page: a continuation caused by a flow stopped since (auto-pilot) never starts; a live cause runs', async () => {
    const p = await setupPage();
    resetPage(p);
    const run = await toolRun(p);
    try {
        const cause = p.sc.stopController.stamp();
        window.stopGeneration();
        p.sc.stopController.clearStopped('story.json');     // the person sent again meanwhile
        await window.continueWithToolResults('batch', '1 tools', 'r', cause);
        await settle(50);
        assert.equal(run.streams.length, 0, 'the stopped flow\'s continuation is refused');
        window.continueWithToolResults('batch', '1 tools', 'r', p.sc.stopController.stamp());
        await until(() => run.streams.length === 1);
        assert.equal(run.streams.length, 1, 'negative: a live cause runs');
    } finally { run.done(); }
});

test('page: Stop inside the manual Execute wait -- no continuation; with no Stop it starts', async () => {
    const p = await setupPage();
    resetPage(p);
    const run = await toolRun(p);
    const answer = p.fetch.answer;
    p.fetch.answer = (call) => (call.url.startsWith('/api/files/read')
        ? new Response(JSON.stringify({ content: 'x' })) : answer(call));
    const widget = (id) => p.doc.getElementById('chat-history').appendChild(h(p.doc, 'div', { 'data-tool-id': id },
        h(p.doc, 'button', { class: 'tool-execute-btn bg-blue-600' }), h(p.doc, 'div', { class: 'tool-output hidden' })));
    try {
        widget('w1');
        await window.executeToolCall('w1', 'read_file', 'a.py');
        window.stopGeneration();
        await settle(400);                                   // past the 300 ms wait
        assert.equal(run.streams.length, 0, 'a Stop in the wait starts no continuation');
        p.sc.stopController.clearStopped('story.json');
        widget('w2');
        await window.executeToolCall('w2', 'read_file', 'a.py');
        await until(() => run.streams.length === 1);
        assert.equal(run.streams.length, 1, 'negative: with no Stop the continuation starts');
    } finally { run.done(); }
});

test('auto-pilot passes its cause into the tool continuation', () => {
    assert.match(read('js', 'components', 'auto-pilot.js'), /continueWithToolResults\([^\n]*, cause\)/);
});

// ============================================================== stopall-e: one door for every AI call
// Plan: docs/PLANS/ide-chat-experience/2026-10-29-stopall-e-one-door-for-the-pages-ai-calls.md

/** A held answer for the part A fake fetch. */
const held = (f, url) => { f.answer = (call) => (call.url === url ? { hold: true } : null); };

/** A part A controller whose fetch is *fetch* (for answers the fake fetch cannot give: streams, aborts). */
async function controllerWith(fetch) {
    const env = await controller();
    const c = SC.createStopController({ window: env.win, document: env.doc, fetch,
        setTimeout: env.clock.setTimeout, clearTimeout: env.clock.clearTimeout });
    return Object.assign(env, { c });
}

test('door: a cause Stop has moved past is refused -- nothing is sent, and the result is a Stop', async () => {
    const { c, fetch } = await controller();
    const cause = c.stamp('story.json');
    c.stopAll({ chat: 'story.json' });
    c.clearStopped('story.json');                          // even after the next send cleared the latch
    const res = await c.aiFetch('/api/external_ai', { method: 'POST' }, { cause });
    assert.equal(fetch.to('/api/external_ai').length, 0, 'the AI was not asked');
    assert.equal(c.isStop(res), true, 'the caller can tell it was stopped');
    assert.equal(res.ok, false, 'a caller that only reads ok does not take it for an answer');
    assert.equal(c.isIdle('story.json'), true, 'nothing is left tracked');
});

test('door: with no cause the call is stamped now and goes; it is tracked until its answer arrives', async () => {
    const { c, fetch } = await controller();
    held(fetch, '/api/external_ai');
    const going = c.aiFetch('/api/external_ai', { method: 'POST', body: '{"a":1}' }, { chat: 'story.json' });
    await flush();
    assert.equal(fetch.to('/api/external_ai').length, 1);
    assert.equal(c.isIdle('story.json'), false, 'Stop can see it');
    fetch.to('/api/external_ai')[0].resolve(200);
    const res = await going;
    assert.equal(res.ok, true);
    assert.deepEqual(await res.json(), {}, 'the body is still readable after the door let go');
    assert.equal(c.isIdle('story.json'), true);
});

test('door: Stop while a call is in flight aborts it, and the rejection is a Stop', async () => {
    let signal;
    const { c } = await controllerWith((url, init) => {
        if (url !== '/api/external_ai') return Promise.resolve({ ok: true, status: 200, json: async () => ({}) });
        signal = init.signal;
        return new Promise((_, reject) => init.signal.addEventListener('abort',
            () => reject(new DOMException('The operation was aborted.', 'AbortError'))));
    });
    const going = c.aiFetch('/api/external_ai', {}, { chat: 'story.json' });
    await flush();
    c.stopAll({ chat: 'story.json' });
    assert.equal(signal.aborted, true, 'aborted in the press');
    await assert.rejects(going, (err) => c.isStop(err));
    assert.equal(c.isIdle('story.json'), true);
});

test('door: a call that fails (network) lets go of its tracking, so the chat is idle again', async () => {
    const { c, fetch } = await controller();
    fetch.answer = (call) => (call.url === '/api/external_ai' ? { fail: true } : null);
    await assert.rejects(c.aiFetch('/api/external_ai', {}, { chat: 'story.json' }), /Failed to fetch/);
    assert.equal(c.isStop(new TypeError('Failed to fetch')), false, 'a network failure is not a Stop');
    assert.equal(c.isIdle('story.json'), true);
});

test('door: two chats -- a Stop in chat A never refuses or aborts chat B\'s door calls', async () => {
    const { c, fetch } = await controller();
    held(fetch, '/api/external_ai');
    const causeB = c.stamp('b.json');
    const inFlightB = c.aiFetch('/api/external_ai', {}, { cause: causeB });
    await flush();
    c.stopAll({ chat: 'a.json' });
    assert.equal(c.isIdle('b.json'), false, 'B is still running');
    fetch.to('/api/external_ai')[0].resolve(200);
    assert.equal((await inFlightB).ok, true, 'B was not aborted');
    fetch.answer = null;
    const nextB = await c.aiFetch('/api/send', {}, { cause: causeB });
    assert.equal(nextB.ok, true, 'B\'s flow is not refused by A\'s Stop');
    assert.equal(fetch.to('/api/send').length, 1);
});

test('door: a fresh send after a Stop works -- a new cause is never refused by the old Stop', async () => {
    const { c, fetch } = await controller();
    c.stopAll({ chat: 'story.json' });
    c.clearStopped('story.json');                          // the person's send clears the latch
    const res = await c.aiFetch('/api/external_ai', {}, { cause: c.stamp('story.json') });
    assert.equal(res.ok, true);
    assert.equal(fetch.to('/api/external_ai').length, 1);
});

test('door: a click the person makes after a Stop runs; the latch still holds what the page starts on its own', async () => {
    const { c, fetch } = await controller();
    c.stopAll({ chat: 'story.json' });                     // latch set, not cleared
    const own = await c.aiFetch('/api/external_ai', {}, { cause: c.stamp('story.json') });
    assert.equal(c.isStop(own), true, 'negative: work the page starts by itself is held');
    const click = c.stampClick('story.json');
    const res = await c.aiFetch('/api/external_ai', {}, { cause: click });
    assert.equal(res.ok, true, 'the person\'s own click goes');
    c.stopAll({ chat: 'story.json' });
    assert.equal(c.refused(click), true, 'a later Stop ends the click\'s flow too');
    assert.equal(fetch.to('/api/external_ai').length, 1);
});

test('door: a streamed answer stays tracked until its body ends, and a Stop mid-body is a Stop', async () => {
    let ctl;
    const { c } = await controllerWith((url, init) => {
        const body = new ReadableStream({ start(k) { ctl = k; } });
        init.signal.addEventListener('abort', () => {
            try { ctl.error(new DOMException('The operation was aborted.', 'AbortError')); } catch (_) { /* closed */ }
        });
        return Promise.resolve(new Response(body, { status: 200 }));
    });
    const res = await c.aiFetch('/api/external_ai/stream', {}, { chat: 'story.json', stream: true });
    assert.equal(c.isIdle('story.json'), false, 'the answer is still arriving');
    const reader = res.body.getReader();
    ctl.enqueue(new TextEncoder().encode('a'));
    assert.equal((await reader.read()).done, false);
    ctl.close();
    assert.equal((await reader.read()).done, true);
    assert.equal(c.isIdle('story.json'), true, 'let go when the body ended');
    const res2 = await c.aiFetch('/api/external_ai/stream', {}, { chat: 'story.json', stream: true });
    const reader2 = res2.body.getReader();
    c.stopAll({ chat: 'story.json' });
    await assert.rejects(reader2.read(), (err) => c.isStop(err));
    assert.equal(c.isIdle('story.json'), true);
});

test('door: busy listeners hear when work starts and ends, so Stop can show while anything runs', async () => {
    const { c, fetch } = await controller();
    const heard = [];
    c.onBusy((e) => heard.push(e.idle));
    held(fetch, '/api/external_ai');
    const going = c.aiFetch('/api/external_ai', {}, { chat: 'story.json' });
    await flush();
    fetch.to('/api/external_ai')[0].resolve(200);
    await going;
    assert.deepEqual(heard, [false, true]);
});

// ---- item 5: Stop names the stream it stops

test('Stop names the one stream this page runs (its action_id), so a late Stop cannot end the next reply', async () => {
    const { c, fetch } = await controller();
    c.track(new AbortController(), { chat: 'story.json', turn: true, ids: { agent_id: 'agent-a', action_id: 'act-1' } });
    c.stopAll();
    assert.deepEqual(fetch.to(STOP)[0].body, { chat: 'story.json', agent_id: 'agent-a', action_id: 'act-1' });
});

test('negative: Stop names no stream when it cannot be sure which -- two turns, or a turn with no id', async () => {
    const { c, fetch } = await controller();
    c.track(new AbortController(), { chat: 'story.json', turn: true, ids: { action_id: 'act-1' } });
    c.track(new AbortController(), { chat: 'story.json', turn: true, ids: { action_id: 'act-2' } });
    c.stopAll();
    await flush();
    assert.equal('action_id' in fetch.to(STOP)[0].body, false, 'two turns: every turn of the chat');
    c.track(new AbortController(), { chat: 'story.json', turn: true, ids: { action_id: 'act-3' } });
    c.track(new AbortController(), { chat: 'story.json', turn: true });           // a hop or a Continue
    c.stopAll();
    await flush();
    assert.equal('action_id' in fetch.to(STOP)[1].body, false, 'a turn with no id: every turn of the chat');
    c.track(new AbortController(), { chat: 'story.json', ids: { action_id: 'x' } });   // not a turn
    c.stopAll();
    await flush();
    assert.equal('action_id' in fetch.to(STOP)[2].body, false, 'only a Rebuild turn names itself');
});

test('a stream already aborted (abort-then-send) does not stop the new one from naming itself', async () => {
    const { c, fetch } = await controller();
    const old = new AbortController();
    c.track(old, { chat: 'story.json', turn: true, ids: { action_id: 'act-old' } });
    old.abort();                                            // its finally has not run yet
    c.track(new AbortController(), { chat: 'story.json', turn: true, ids: { action_id: 'act-new' } });
    c.stopAll();
    assert.equal(fetch.to(STOP)[0].body.action_id, 'act-new');
});

// ---- item 6: the 2 s auto-pilot sweep never runs a stopped answer's cards

test('sweep: a stopped answer\'s cards are never swept -- not while ended by Stop, nor after the next send', async () => {
    const { c, doc, history } = await controller();
    const old = history.appendChild(h(doc, 'div', { class: 'ai-message', 'data-msg-id': 'm-old' }));
    c.stopAll();
    assert.equal(c.sweepHeld(old), true, 'ended by Stop');
    c.clearStopped();                                       // the person sent again; the new bubble is not there yet
    assert.equal(c.sweepHeld(old), true, 'the answer on screen when Stop was pressed stays held');
    const fresh = history.appendChild(h(doc, 'div', { class: 'ai-message', 'data-msg-id': 'm-new' }));
    assert.equal(c.sweepHeld(fresh), false, 'negative: the next answer\'s cards are swept');
});

test('sweep: an answer repainted with its saved id while ended by Stop is remembered as stopped', async () => {
    const { c, doc } = await controller();
    c.markStopped('story.json');                            // another device pressed Stop
    const saved = h(doc, 'div', { class: 'ai-message', 'data-msg-id': 'saved-7' });
    assert.equal(c.sweepHeld(saved), true);
    c.clearStopped('story.json');
    assert.equal(c.sweepHeld(saved), true, 'still held after the latch cleared');
});

test('sweep: held while new work for the chat is on its way, or the page marked the answer Stopped', async () => {
    const { c, doc, fetch, win } = await controller();
    const msg = h(doc, 'div', { class: 'ai-message', 'data-msg-id': 'm-1' });
    assert.equal(c.sweepHeld(msg), false, 'negative: a quiet chat sweeps');
    held(fetch, '/api/external_ai');
    const going = c.aiFetch('/api/external_ai', {}, { chat: 'story.json' });
    await flush();
    assert.equal(c.sweepHeld(msg), true, 'an AI call of this chat is in flight');
    fetch.to('/api/external_ai')[0].resolve(200);
    await going;
    win.isSending = true;
    assert.equal(c.sweepHeld(msg), true, 'the person\'s send is in flight');
    win.isSending = false;
    win.ChatSync.isTurnInFlight = () => true;
    assert.equal(c.sweepHeld(msg), true, 'an answer is arriving from another device');
    win.ChatSync.isTurnInFlight = () => false;
    msg.setAttribute('data-stopped', 'true');
    assert.equal(c.sweepHeld(msg), true, 'the page marked it Stopped');
});

test('the sweep asks the stop controller before it runs auto-pilot (js/components/auto-pilot-sweep.js)', () => {
    const body = read('js', 'components', 'auto-pilot-sweep.js');
    const ask = body.indexOf('stopController.sweepHeld(last)');
    assert.ok(ask > 0, 'the sweep reads the stop record');
    assert.ok(ask < body.indexOf('w.runAutoPilot(id)'), 'before it runs anything');
});

// ---- item 7: the enforcer -- every AI call in js/ goes through the door

// The census (fix round 1): every written form of an AI route -- a literal, a /api base constant in a
// template or a concatenation (local or imported), a door route constant passed to a raw request.
const { aiCallCensus, requestCensus, jsTree } = require('./lib_ai_call_census.js');

// AI calls outside this job's files, each with how many and why (a follow-up job routes them; the list may
// only shrink). fix2: the count is pinned -- a second raw call in a frozen file is a new call outside the door.
// oneengine-a: the list is empty -- agent_service.js (the old engine's stream) is deleted and the dispatcher
// no longer names a route; every AI call in js/ now goes through the door.
const OUTSIDE_THE_DOOR = new Map([]);

function censusOfTree(routes) {
    return aiCallCensus(jsTree(), routes).map((s) => s.replace(/:\d+ /, ' '));
}

/** What is wrong with the census *found* against the frozen list (empty: nothing). */
function frozenListProblems(found, frozenList = OUTSIDE_THE_DOOR) {
    const counts = new Map();
    found.map((s) => s.replace(/:\d+ /, ' ')).forEach((k) => counts.set(k, (counts.get(k) || 0) + 1));
    const problems = [];
    counts.forEach((n, k) => {
        const frozen = frozenList.get(k);
        if (!frozen) problems.push(k + ' is outside the door (' + n + 'x)');
        else if (n > frozen.count) problems.push(k + ' has ' + n + ' calls outside the door, ' + frozen.count + ' frozen');
    });
    frozenList.forEach((frozen, k) => {
        const n = counts.get(k) || 0;
        if (n === 0) problems.push(k + ' no longer calls outside the door: take it off the list');
        else if (n < frozen.count) problems.push(k + ' has fewer calls (' + n + ') than frozen (' + frozen.count + '): lower its count');
    });
    return problems;
}

function requestCensusOfTree(routes) { return requestCensus(jsTree(), routes); }

test('census: no file in js/ calls an AI route except through the door', async () => {
    await controller();
    assert.deepEqual(frozenListProblems(censusOfTree(SC.AI_ROUTES)), [],
        'an AI call that Stop cannot reach -- route it through stopController.aiFetch');
});

test('census: a raw AI fetch planted in a file turns it red; the door call passes', async () => {
    await controller();
    const planted = [{ file: 'js/planted.js', text: "async function x() {\n    await fetch('/api/engine-rebuild/chat', {});\n}\n" }];
    assert.deepEqual(aiCallCensus(planted, SC.AI_ROUTES), ['js/planted.js:2 /api/engine-rebuild/chat']);
    const templated = [{ file: 'js/t.js', text: 'fetch(`/api/send?x=${y}`);\nconst U = "/api/engine-rebuild/chat";\n' }];
    assert.equal(aiCallCensus(templated, SC.AI_ROUTES).length, 2, 'a template URL and a retyped route constant count too');
    const door = [{ file: 'js/door.js', text: "await stopController.aiFetch('/api/engine-rebuild/chat', {}, { cause });\n// fetch('/api/send')\n" }];
    assert.deepEqual(aiCallCensus(door, SC.AI_ROUTES), [], 'the door itself, and a comment, pass');
    assert.ok(SC.AI_ROUTES.includes(SC.REBUILD_CHAT), 'the door\'s own route list is the census\'s list');
});

test('the dead auto-trigger is gone from relay-orchestrator.js', () => {
    assert.doesNotMatch(read('js', 'components', 'relay-orchestrator.js'), /autoTriggerExternalAI/);
});

// ---- part B: the real flows through the door

test('page: abort-then-send -- the late Stop names the old stream, and the new reply is untouched', async () => {
    const p = await setupPage();
    resetPage(p);
    p.fetch.answer = (call) => (call.url === '/api/engine-rebuild/chat' ? openStream(call.signal) : null);
    const first = p.client.sendMessage('one', [], { chat: 'story.json', agent_id: 'agent-a', action_id: 'act-1' }, {});
    await flush();
    const second = p.client.sendMessage('two', [], { chat: 'story.json', agent_id: 'agent-a', action_id: 'act-2' }, {});
    await until(() => p.fetch.to('/api/engine-rebuild/chat').length === 2);
    const stops = p.fetch.to('/api/engine-rebuild/stop');
    assert.equal(stops[0].body.action_id, 'act-1', 'the Stop names the stream it stops');
    const chats = p.fetch.to('/api/engine-rebuild/chat');
    assert.equal(chats[1].signal.aborted, false, 'the new reply runs');
    await window.stopGeneration();
    assert.equal(p.fetch.to('/api/engine-rebuild/stop')[1].body.action_id, 'act-2', 'Stop now names the new one');
    await Promise.all([first, second]);
});

test('page: Stop shows while door work runs after the answer ended, and hides when it is done', async () => {
    const p = await setupPage();
    resetPage(p);
    let answer;
    p.fetch.answer = (call) => (call.url === '/api/external_ai'
        ? new Promise((r) => { answer = () => r(new Response('{}')); }) : null);
    window.setStreamingState(false);
    const btn = p.doc.getElementById('stop-btn');
    assert.equal(btn.classList.contains('hidden'), true);
    const going = p.sc.stopController.aiFetch('/api/external_ai', {}, { chat: 'story.json' });
    await flush();
    assert.equal(btn.classList.contains('hidden'), false, 'a tool continuation or shell report can be stopped');
    answer();
    await going;
    assert.equal(btn.classList.contains('hidden'), true, 'and Stop goes away when it is done');
});

/** A finished answer with one shell card, and the page globals the shell report reads. */
function shellPage(p) {
    const history = p.doc.getElementById('chat-history');
    const btn = h(p.doc, 'button', { class: 'shell-run-btn' });
    const wrap = h(p.doc, 'div', {}, btn);
    btn.parentElement = wrap;
    const msg = history.appendChild(h(p.doc, 'div', { class: 'ai-message', 'data-msg-id': 'm-sh' },
        h(p.doc, 'div', { 'data-shell-id': 'sh1', 'data-message-id': 'm-sh' },
            h(p.doc, 'div', { class: 'terminal-command' }, '$ ls'), wrap,
            h(p.doc, 'div', { class: 'terminal-output hidden' }))));
    const states = {};
    Object.assign(window, {
        isShellMode: true, HyperRelayApp: { pollHistory: async () => {} }, targetSelector: { value: 'agent-a' },
        getWidgetState: (id) => states[id] || null, setWidgetState: (id, state, output) => { states[id] = { state, output }; },
        loadFileTree: async () => {}, getActiveFileContext: () => null, includeFileTree: false, relayEnabled: false,
        isWaitingForAI: false, lastHistory: [],
    });
    let release;
    p.fetch.answer = (call) => (call.url === '/api/terminal'
        ? new Promise((r) => { release = () => r(new Response(JSON.stringify({ status: 'ok', output: 'a b' }))); }) : null);
    return { release: () => release(), done: () => { msg.remove(); delete window.HyperRelayApp; window.isShellMode = false; } };
}

/**
 * oneengine-a: the page's one send, stood in for by the real rebuild stream client (through the real
 * door); each new-engine answer is held open until its call.finish(), or aborted by Stop.
 */
function newEngineSend(p) {
    const real = window.sendMessageStreaming;
    const s = { sent: [], toasts: [] };
    window.sendMessageStreaming = async (text) => {
        s.sent.push(text);
        await p.client.sendMessage(text, [], { chat: 'story.json', stream: true }, {});
    };
    const realToast = window.showToast;
    window.showToast = (text, kind) => s.toasts.push([String(text), kind]);
    const prior = p.fetch.answer;
    p.fetch.answer = (call) => {
        if (call.url !== '/api/engine-rebuild/chat') return prior ? prior(call) : null;
        let ctl;
        const body = new ReadableStream({ start(c) { ctl = c; } });
        if (call.signal) call.signal.addEventListener('abort', () => {
            try { ctl.error(new DOMException('The operation was aborted.', 'AbortError')); } catch (_) { /* closed */ }
        });
        call.finish = () => ctl.close();
        return new Response(body, { status: 200 });
    };
    s.answers = () => p.fetch.to('/api/engine-rebuild/chat');
    s.old = () => p.fetch.to('/api/send').length + p.fetch.to('/api/external_ai').length
        + p.fetch.to('/api/agent/v1/chat').length;
    s.done = () => { window.sendMessageStreaming = real; window.showToast = realToast; };
    return s;
}

test('page: Stop during a shell command in auto-pilot -- no report; with no Stop exactly one, on the new engine', async () => {
    const p = await setupPage();
    resetPage(p);
    const agentic = await import(modUrl('js', 'components', 'poll-history', 'agentic.js'));
    let run = shellPage(p);
    let s = newEngineSend(p);
    try {
        const going = agentic.runTerminalCommand(encodeURIComponent('ls'), 'sh1', true, p.sc.stopController.stamp());
        await until(() => p.fetch.to('/api/terminal').length === 1);
        window.stopGeneration();
        p.sc.stopController.clearStopped('story.json');    // the person sent again meanwhile
        run.release();
        await going;
        assert.equal(s.sent.length, 0, 'no report');
        assert.equal(s.answers().length, 0, 'no AI call');
        assert.equal(s.old(), 0, 'no old engine route');
    } finally { run.done(); s.done(); }
    resetPage(p);
    run = shellPage(p);
    s = newEngineSend(p);
    try {
        const going = agentic.runTerminalCommand(encodeURIComponent('ls'), 'sh1', true, p.sc.stopController.stamp());
        await until(() => p.fetch.to('/api/terminal').length === 1);
        run.release();
        await until(() => s.answers().length === 1);
        s.answers()[0].finish();
        await going;
        assert.equal(s.sent.length, 1, 'negative: one report, as the chat\'s next message');
        assert.match(s.sent[0], /TERMINAL EXECUTION REPORT/);
        assert.equal(s.answers().length, 1, 'negative: one new-engine AI call');
        assert.equal(s.old(), 0, 'no old engine route');
    } finally { run.done(); s.done(); }
});

test('page: Stop during manual Execute\'s file read -- no continuation; with no Stop one', async () => {
    const p = await setupPage();
    resetPage(p);
    const run = await toolRun(p);
    const answer = p.fetch.answer;
    let release;
    p.fetch.answer = (call) => (call.url.startsWith('/api/files/read')
        ? new Promise((r) => { release = () => r(new Response(JSON.stringify({ content: 'x' }))); }) : answer(call));
    const widget = (id) => p.doc.getElementById('chat-history').appendChild(h(p.doc, 'div', { 'data-tool-id': id },
        h(p.doc, 'button', { class: 'tool-execute-btn bg-blue-600' }), h(p.doc, 'div', { class: 'tool-output hidden' })));
    try {
        widget('w1');
        const going = window.executeToolCall('w1', 'read_file', 'a.py');
        await until(() => p.fetch.to('/api/files/read').length === 1);
        window.stopGeneration();
        p.sc.stopController.clearStopped('story.json');
        release();
        await going;
        await settle(400);
        assert.equal(run.streams.length, 0, 'a Stop during the read starts no continuation');
        widget('w2');
        const next = window.executeToolCall('w2', 'read_file', 'a.py');
        await until(() => p.fetch.to('/api/files/read').length === 2);
        release();
        await next;
        await until(() => run.streams.length === 1);
        assert.equal(run.streams.length, 1, 'negative: with no Stop the continuation starts');
    } finally { run.done(); }
});

test('page: Continue-after-error -- a Stop during its new-engine answer ends it and gives the button back; with no Stop one AI call', async () => {
    // oneengine-a: Continue is now one new-engine send (the feedback is the chat's next message), no longer
    // the old /api/send + /api/external_ai pair, so the Stop lands during that one answer.
    const p = await setupPage();
    resetPage(p);
    const ap = await import(modUrl('js', 'components', 'auto-pilot.js'));
    Object.assign(window, { getActiveFileContext: () => null, includeFileTree: false, relayEnabled: false });
    let s = newEngineSend(p);
    try {
        const button = h(p.doc, 'button', {});
        const going = ap.continueAfterError('fix it', 'agent-a', button);
        await until(() => s.answers().length === 1);
        window.stopGeneration();
        assert.equal(s.answers()[0].signal.aborted, true, 'the answer is stopped at once');
        await going;
        assert.equal(button.disabled, false, 'the person can press Continue again');
        assert.equal(s.toasts.filter(([t]) => /analyzing/.test(t)).length, 0, 'no "AI is analyzing" over a stopped answer');
        assert.equal(s.old(), 0, 'no old engine route');
    } finally { s.done(); }
    resetPage(p);
    s = newEngineSend(p);
    try {
        const button = h(p.doc, 'button', {});
        const going = ap.continueAfterError('fix it', 'agent-a', button);
        await until(() => s.answers().length === 1);
        s.answers()[0].finish();
        await going;
        assert.deepEqual(s.sent, ['fix it'], 'negative: with no Stop the AI is asked once, with the feedback');
        assert.equal(s.toasts.filter(([t]) => /analyzing/.test(t)).length, 1);
        assert.equal(s.old(), 0, 'no old engine route');
    } finally { s.done(); }
});

// ============================================================== fix round 1 (stopall-e-fix)
// Plan: docs/PLANS/ide-chat-experience/2026-10-29-stopall-e-one-door-for-the-pages-ai-calls.md, "Fix round 1".

// ---- item 1: the person's own send goes through the door

/** An answer that waits for release(), or ends with AbortError when its request is aborted (as the browser's). */
function abortable(call) {
    return new Promise((resolve, reject) => {
        call.release = (body = '{}') => resolve(new Response(body, { status: 200 }));
        if (call.signal) call.signal.addEventListener('abort',
            () => reject(new DOMException('The operation was aborted.', 'AbortError')));
    });
}

test('page: the person\'s send goes through the door -- Stop during /api/send ends it, and it ends as a Stop', async () => {
    const p = await setupPage();
    resetPage(p);
    const { API } = await import(modUrl('js', 'services', 'api.js'));
    p.fetch.answer = (call) => (call.url === '/api/send' ? abortable(call) : null);
    const going = API.sendMessage({ chat: 'story.json', message: 'hi' });
    await until(() => p.fetch.to('/api/send').length === 1);
    assert.equal(p.sc.stopController.isIdle('story.json'), false, 'Stop shows while the send is on its way');
    window.stopGeneration();
    assert.equal(p.fetch.to('/api/send')[0].signal.aborted, true, 'the send is ended in the press');
    await assert.rejects(going, (e) => p.sc.stopController.isStop(e) && e.saved !== true);
    assert.equal(p.sc.stopController.isIdle('story.json'), true);
    resetPage(p);
    p.fetch.answer = (call) => (call.url === '/api/send' ? new Response('{"message_id":"m9"}') : null);
    assert.deepEqual(await API.sendMessage({ chat: 'story.json', message: 'hi' }), { message_id: 'm9' },
        'negative: with no Stop the send answers as before');
    assert.equal(p.fetch.to('/api/send').length, 1);
    assert.equal(p.sc.stopController.isIdle('story.json'), true);
});

// js/app.js is not loadable here (30+ imports, see test_app_latest_turn_shortcut.js), so its legacy send's
// catch is pinned by text: a Stop returns before the failure path (bubble removal, error card).
test('app.js: the legacy send treats a Stop as no failure, before its error card, and gives back unsaved words', () => {
    const app = read('js', 'app.js');
    const send = app.slice(app.indexOf('await API.sendMessage({'), app.indexOf('} finally {', app.indexOf('await API.sendMessage({')));
    const catchAt = send.indexOf('} catch (error) {');
    const stopAt = send.indexOf('stopController.isStop(error)');
    assert.ok(catchAt > 0 && stopAt > catchAt, 'the catch asks isStop');
    assert.ok(stopAt < send.indexOf('Send failed:'), 'before the failure log');
    assert.ok(stopAt < send.indexOf('classifyError'), 'before the error card');
    assert.match(send.slice(stopAt, send.indexOf('Send failed:')), /if \(!error\.saved && input && !input\.value\) input\.value = text; return;/);
});

test('page: a send whose click a Stop moved past is never sent; a Stop while its answer is read ends it as saved', async () => {
    const p = await setupPage();
    resetPage(p);
    const { API } = await import(modUrl('js', 'services', 'api.js'));
    const cause = p.sc.stopController.stampClick('story.json');
    window.stopGeneration();
    await assert.rejects(API.sendMessage({ chat: 'story.json', message: 'hi' }, null, cause),
        (e) => p.sc.stopController.isStop(e) && e.saved !== true);
    assert.equal(p.fetch.to('/api/send').length, 0, 'nothing was sent');
    resetPage(p);
    let body = null;
    p.fetch.answer = (call) => (call.url === '/api/send'
        ? { ok: true, status: 200, json: () => new Promise((r) => { body = r; }) } : null);
    const going = API.sendMessage({ chat: 'story.json', message: 'hi' });
    await until(() => typeof body === 'function');
    window.stopGeneration();
    body({ message_id: 'm1' });
    await assert.rejects(going, (e) => p.sc.stopController.isStop(e) && e.saved === true,
        'the server saved the words: the page must not give them back as unsent');
    resetPage(p);
    const fresh = await API.sendMessage({ chat: 'story.json', message: 'again' });
    assert.deepEqual(fresh, {}, 'negative: a new click after the Stop is sent');
});

// ---- item 3: the door keeps a caller's own signal

async function ownSignalCase(label) {
    const signals = [];
    const abortErr = () => new DOMException('The operation was aborted.', 'AbortError');
    const { c } = await controllerWith((url, init) => {
        if (url !== '/api/external_ai') return Promise.resolve({ ok: true, status: 200, json: async () => ({}) });
        signals.push(init.signal);
        return new Promise((_, reject) => {
            if (init.signal.aborted) return reject(abortErr());
            init.signal.addEventListener('abort', () => reject(abortErr()));
        });
    });
    const own = new AbortController();
    const one = c.aiFetch('/api/external_ai', { signal: own.signal }, { chat: 'story.json' });
    await flush();
    own.abort();
    assert.equal(signals[0].aborted, true, label + ': the caller\'s own abort ends the request');
    await assert.rejects(one, (e) => c.isStop(e));
    assert.equal(c.isIdle('story.json'), true, label + ': and lets go of its tracking');
    const mine = new AbortController();
    const two = c.aiFetch('/api/external_ai', { signal: mine.signal }, { chat: 'story.json' });
    await flush();
    c.stopAll({ chat: 'story.json' });
    assert.equal(signals[1].aborted, true, label + ': Stop ends it too');
    assert.equal(mine.signal.aborted, false, label + ': Stop never aborts the caller\'s own controller');
    await assert.rejects(two, (e) => c.isStop(e));
    const gone = new AbortController();
    gone.abort();
    await assert.rejects(c.aiFetch('/api/external_ai', { signal: gone.signal }, { cause: c.stampClick('story.json') }),
        (e) => c.isStop(e), label + ': a signal aborted before the call ends it at once');
    assert.equal(c.isIdle('story.json'), true);
}

test('door: a caller\'s own signal is kept (AbortSignal.any) -- its abort ends the request, and Stop ends it too', async () => {
    assert.equal(typeof AbortSignal.any, 'function', 'this node has AbortSignal.any');
    await ownSignalCase('any');
});

test('door: a caller\'s own signal is kept where AbortSignal.any is missing (its abort is forwarded)', async () => {
    const any = AbortSignal.any;
    AbortSignal.any = undefined;
    try { await ownSignalCase('forward'); } finally { AbortSignal.any = any; }
});

// ---- item 2: the census sees every written form of an AI route

const planted = (file, text) => [{ file, text }];
const routes = () => SC.AI_ROUTES;

test('census form: a base constant in a template (`${API_BASE}/send`) is seen', async () => {
    await controller();
    const t = planted('js/a.js', "const API_BASE = '/api';\nasync function s() {\n    return fetch(`${API_BASE}/send`, {});\n}\n");
    assert.deepEqual(aiCallCensus(t, routes()), ['js/a.js:3 /api/send']);
    const other = planted('js/b.js', "const API_BASE = '/api';\nfetch(`${API_BASE}/history?chat=${c}`);\n");
    assert.deepEqual(aiCallCensus(other, routes()), [], 'negative: a base call to a route that is not AI');
});

test('census form: a base constant concatenated (API_BASE + \'/send\') is seen', async () => {
    await controller();
    const t = planted('js/a.js', "const API_BASE = \"/api\";\nfetch(API_BASE + '/send', { method: 'POST' });\n");
    assert.deepEqual(aiCallCensus(t, routes()), ['js/a.js:2 /api/send']);
    const near = planted('js/b.js', "const API_BASE = '/api';\nfetch(API_BASE + '/sendings');\n");
    assert.deepEqual(aiCallCensus(near, routes()), [], 'negative: a longer route that only starts the same');
});

test('census form: any other /api base constant (a deeper base, an imported base) is seen', async () => {
    await controller();
    const deeper = planted('js/a.js', "var RB = '/api/engine-rebuild';\nfetch(`${RB}/chat`);\nfetch(RB + \"/chat\");\n");
    assert.deepEqual(aiCallCensus(deeper, routes()), ['js/a.js:2 /api/engine-rebuild/chat', 'js/a.js:3 /api/engine-rebuild/chat']);
    const files = [
        { file: 'js/core/base.js', text: "export const BASE = '/api';\n" },
        { file: 'js/x/use.js', text: "import { BASE as B } from '../core/base.js';\nfetch(`${B}/engine-rebuild/chat`);\n" },
    ];
    assert.deepEqual(aiCallCensus(files, routes()), ['js/x/use.js:2 /api/engine-rebuild/chat']);
});

test('census form: a route constant imported from the door, passed to a raw request, is seen', async () => {
    await controller();
    const t = planted('js/a.js', [
        "import { stopController, REBUILD_CHAT } from './features/streaming/stop-controller.js';",
        'fetch(REBUILD_CHAT, {});',
        'const es = new EventSource(REBUILD_CHAT + "?x=1");',
        "xhr.open('POST', REBUILD_CHAT);",
        'stopController.aiFetch(REBUILD_CHAT, {}, { cause });',
        'this.endpoint = REBUILD_CHAT;',
    ].join('\n') + '\n');
    assert.deepEqual(aiCallCensus(t, routes()),
        ['js/a.js:2 REBUILD_CHAT', 'js/a.js:3 REBUILD_CHAT', 'js/a.js:4 REBUILD_CHAT'],
        'fetch, EventSource and XMLHttpRequest.open; the door call and a plain assignment pass');
    const ns = planted('js/b.js', "import * as SC from './features/streaming/stop-controller.js';\nfetch(SC.REBUILD_CHAT);\n");
    assert.deepEqual(aiCallCensus(ns, routes()), ['js/b.js:2 SC.REBUILD_CHAT'], 'a namespace import too');
});

test('census form: the head of an AI route with the rest built at run time is seen', async () => {
    await controller();
    const t = planted('js/a.js', "const API_BASE = '/api';\nfetch('/api/' + kind);\nfetch(`${API_BASE}/${path}`);\nfetch(API_BASE + path);\n");
    assert.deepEqual(aiCallCensus(t, routes()), ['js/a.js:2 /api/...', 'js/a.js:3 /api/...', 'js/a.js:4 /api...']);
    const fine = planted('js/b.js', "const PM = '/api/phonemode';\nfetch('/api/files/read?path=' + p);\n"
        + 'fetch(`/api/heartbeat/status?a=${a}`);\nfetch(PM + path);\n');
    assert.deepEqual(aiCallCensus(fine, routes()), [], 'negative: a head no AI route starts with');
});

test('census: the door call passes in every form, across lines too', async () => {
    await controller();
    const t = planted('js/a.js', [
        "const API_BASE = '/api';",
        'stopController.aiFetch(`${API_BASE}/send`, {}, { cause });',
        'await stopController.aiFetch(',
        "    API_BASE + '/external_ai', {}, { cause });",
    ].join('\n') + '\n');
    assert.deepEqual(aiCallCensus(t, routes()), []);
});

test('census line: every request call in js/ is listed with its route form, and none is an unseen AI call', async () => {
    await controller();
    const list = requestCensusOfTree(SC.AI_ROUTES);
    assert.ok(list.length > 100, 'the scan reads the whole tree');
    const forms = new Set(list.map((r) => r.form));
    ['literal', 'base-template', 'base-concat', 'expression'].forEach((f) => assert.ok(forms.has(f), 'the tree has a ' + f + ' call'));
    const raw = list.filter((r) => r.kind === 'ai-outside-door');
    assert.deepEqual(raw.map((r) => r.where), [], 'an AI call in js/ outside the door');
    const send = list.find((r) => r.where.startsWith('js/services/api.js') && r.route === '/api/send');
    assert.ok(send && send.kind === 'ai-door', 'the person\'s send (api.js) goes through the door');
});

// ---- item 4: the deleted auto-trigger leaves no stale guide rows or comments

test('the deleted auto-trigger is gone from its guide and from bootstrap.js\'s comments', () => {
    const guide = read('docs', 'Master-Project-Guide', 'frontend', 'relay-orchestrator.md');
    assert.doesNotMatch(guide, /autoTriggerExternalAI|AUTO_TRIGGER_COOLDOWN_MS|AUTO_TRIGGER_STATE_KEY/);
    assert.doesNotMatch(read('js', 'bootstrap.js'), /AUTO_TRIGGER_COOLDOWN_MS|AUTO_TRIGGER_STATE_KEY/);
});

// ---- item 5: the 2 s sweep's first-load gate is the flag the poller clears

/** The last answer: auto-pilot scanned it (or not), and a tool card rendered after the scan. */
function sweptAnswer(p, id, { scanned = true } = {}) {
    const history = p.doc.getElementById('chat-history');
    history.querySelectorAll('.ai-message').forEach((m) => m.remove());
    const card = h(p.doc, 'div', { class: 'tool-widget' }, h(p.doc, 'button', { class: 'tool-execute-btn' }));
    const msg = history.appendChild(h(p.doc, 'div', { class: 'ai-message', 'data-msg-id': id }, card));
    if (scanned) window.processedMsgIds.add(id);
    return { msg, card };
}

async function sweepPage() {
    const p = await setupPage();
    resetPage(p);
    const mod = await import(modUrl('js', 'components', 'auto-pilot-sweep.js'));
    const { state } = await import(modUrl('js', 'core', 'state.js'));
    const runs = [];
    let now = 1000000;
    Object.assign(window, { interactionMode: 'auto', runAutoPilot: (id) => runs.push(id), processedMsgIds: new Set() });
    const sweep = mod.createSweep({ now: () => now });
    return { p, mod, state, runs, sweep, wait: (ms) => { now += ms; } };
}

test('sweep: never on the first load; once it is over, a scanned answer\'s late card is swept once', async () => {
    const s = await sweepPage();
    try {
        const { card } = sweptAnswer(s.p, 'm-live');
        s.state.isFirstLoad = true;
        assert.equal(s.sweep.tick(), null, 'not while the history first paints');
        s.state.isFirstLoad = false;                       // the poller's first paint is done (history-poller.js)
        assert.equal(s.sweep.tick(), 'm-live', 'after the first load the sweep runs');
        s.wait(2000);
        assert.equal(s.sweep.tick(), null, 'not again within its 3 s');
        card.setAttribute('data-auto-executed', 'true');    // auto-pilot ran the card
        s.wait(5000);
        assert.equal(s.sweep.tick(), null, 'a run card is not run again');
        assert.deepEqual(s.runs, ['m-live'], 'once');
    } finally { s.state.isFirstLoad = false; window.interactionMode = ''; }
});

test('sweep: an answer the page only painted (a reload, a chat switch, a revert) is never swept', async () => {
    const s = await sweepPage();
    try {
        s.state.isFirstLoad = false;
        sweptAnswer(s.p, 'm-old', { scanned: false });
        assert.equal(s.sweep.tick(), null, 'auto-pilot never scanned it here: its cards do not run on their own');
        sweptAnswer(s.p, 'm-new');
        assert.equal(s.sweep.tick(), 'm-new', 'negative: one auto-pilot scanned is rescued');
    } finally { window.interactionMode = ''; }
});

test('sweep: a stopped answer is never swept; nor outside auto mode', async () => {
    const s = await sweepPage();
    try {
        s.state.isFirstLoad = false;
        sweptAnswer(s.p, 'm-stop');
        window.stopGeneration();
        assert.equal(s.sweep.tick(), null, 'the stop controller holds it');
        s.p.sc.stopController.clearStopped('story.json');
        assert.equal(s.sweep.tick(), null, 'still held after the next send');
        sweptAnswer(s.p, 'm-code');
        window.interactionMode = 'code';
        assert.equal(s.sweep.tick(), null, 'code mode never sweeps');
        window.interactionMode = 'semiauto';
        assert.equal(s.sweep.tick(), 'm-code', 'negative: semi-auto sweeps');
        assert.deepEqual(s.runs, ['m-code']);
    } finally { window.interactionMode = ''; }
});

test('bootstrap runs the sweep module every 2 s, and the old window.isFirstLoad gate is gone', () => {
    const src = read('js', 'bootstrap.js');
    assert.match(src, /setInterval\(\(\) => \{\s*if \(window\.HRAutoPilotSweep\) window\.HRAutoPilotSweep\.tick\(\);\s*\}, 2000\)/);
    assert.doesNotMatch(src, /if \(isFirstLoad\) return/, 'the gate nothing ever cleared');
    assert.doesNotMatch(read('js', 'components', 'auto-pilot.js'), /isFirstLoad/);
    assert.match(read('js', 'components', 'auto-pilot.js'), /import '\.\/auto-pilot-sweep\.js';/, 'the module is loaded');
});

// ---------------------------------------------------------------- stopall-e fix round 2
// Plan: docs/PLANS/ide-chat-experience/2026-10-29-stopall-e-one-door-for-the-pages-ai-calls.md

// ---- item 1: a Stop during the save names that send, and the next send waits for the server to hear it

test('fix2 page: a Stop during the save names that send (action_id) in its stop POST', async () => {
    const p = await setupPage();
    resetPage(p);
    const { API } = await import(modUrl('js', 'services', 'api.js'));
    p.fetch.answer = (call) => (call.url === '/api/send' ? abortable(call) : null);
    const going = API.sendMessage({ chat: 'story.json', message: 'hi', action_id: 'act-s1' });
    await until(() => p.fetch.to('/api/send').length === 1);
    window.stopGeneration();
    await assert.rejects(going, (e) => p.sc.stopController.isStop(e) && e.saved !== true);
    assert.equal(p.fetch.to(STOP)[0].body.action_id, 'act-s1', 'the server can end that send\'s hold');
    resetPage(p);
    p.fetch.answer = (call) => (call.url === '/api/send' ? abortable(call) : null);
    const bare = API.sendMessage({ chat: 'story.json', message: 'hi' });
    await until(() => p.fetch.to('/api/send').length === 1);
    window.stopGeneration();
    await assert.rejects(bare, (e) => p.sc.stopController.isStop(e));
    assert.equal('action_id' in p.fetch.to(STOP)[0].body, false, 'negative: a send with no id names nothing');
});

test('fix2 page: the next send waits for a Stop in flight, so the server has freed the chat first', async () => {
    const p = await setupPage();
    resetPage(p);
    const { API } = await import(modUrl('js', 'services', 'api.js'));
    let heard = null;
    p.fetch.answer = (call) => {
        if (call.url === '/api/send') {
            return call.body.action_id === 'act-a' ? abortable(call) : new Response('{"message_id":"m2"}');
        }
        if (call.url === STOP) return new Promise((r) => { heard = () => r(new Response('{"stopped":true}')); });
        return null;
    };
    const first = API.sendMessage({ chat: 'story.json', message: 'one', action_id: 'act-a' });
    await until(() => p.fetch.to('/api/send').length === 1);
    window.stopGeneration();
    await assert.rejects(first, (e) => p.sc.stopController.isStop(e));
    const next = API.sendMessage({ chat: 'story.json', message: 'two', action_id: 'act-b' });
    await flush();
    assert.equal(p.fetch.to('/api/send').length, 1, 'the next send has not left while the Stop is on its way');
    heard();
    assert.deepEqual(await next, { message_id: 'm2' }, 'and is sent once the server heard the Stop');
    assert.equal(p.fetch.to('/api/send').length, 2);
    resetPage(p);
    p.fetch.answer = (call) => (call.url === '/api/send' ? new Response('{"message_id":"m3"}') : null);
    const plain = API.sendMessage({ chat: 'story.json', message: 'three', action_id: 'act-c' });
    await flush(1);
    assert.equal(p.fetch.to('/api/send').length, 1, 'negative: with no Stop in flight it leaves at once');
    await plain;
});

test('fix2 page: a send the server refused as stopped ends as a Stop, never as "already answering"', async () => {
    const p = await setupPage();
    resetPage(p);
    const { API } = await import(modUrl('js', 'services', 'api.js'));
    p.fetch.answer = (call) => (call.url === '/api/send'
        ? new Response('{"error":"send_stopped","message":"stopped"}', { status: 409 }) : null);
    await assert.rejects(API.sendMessage({ chat: 'story.json', message: 'x', action_id: 'act-r' }),
        (e) => p.sc.stopController.isStop(e) && e.saved === false && !e.turnInFlight);
    p.fetch.answer = (call) => (call.url === '/api/send'
        ? new Response('{"error":"turn_in_flight","message":"busy"}', { status: 409 }) : null);
    await assert.rejects(API.sendMessage({ chat: 'story.json', message: 'x', action_id: 'act-r2' }),
        (e) => e.turnInFlight === true && !p.sc.stopController.isStop(e), 'negative: busy is still busy');
    assert.match(read('server', 'routes', 'send_turn_gate.py'), /_refuse\(handler, "send_stopped"/,
        'the server answers the same error the page reads (one word on both sides)');
    assert.match(read('js', 'services', 'api.js'), /body\.error === 'send_stopped'/);
});

test('fix2 door: a door call marked turn names its action_id in Stop; unmarked, it does not', async () => {
    const { c, fetch } = await controller();
    c.aiFetch('/api/send', {}, { chat: 'story.json', ids: { action_id: 'act-t' }, turn: true });
    c.stopAll({ chat: 'story.json' });
    await flush();
    assert.equal(fetch.to(STOP)[0].body.action_id, 'act-t');
    c.aiFetch('/api/send', {}, { chat: 'story.json', ids: { action_id: 'act-u' } });
    c.stopAll({ chat: 'story.json' });
    await flush();
    assert.equal('action_id' in fetch.to(STOP)[1].body, false, 'negative: not a turn, not named');
});

// ---- item 2: the frozen list counts -- a second raw call in a frozen file is seen

test('fix2 census: the frozen list pins a count per file and route; one more raw call there goes red', async () => {
    await controller();
    const tree = jsTree();
    assert.deepEqual(frozenListProblems(aiCallCensus(tree, SC.AI_ROUTES)), [], 'the tree as it is');
    // oneengine-a: the real list is empty, so the count rules are proven on a planted file and list.
    const leftover = 'js/services/leftover.js';
    const frozen = new Map([[leftover + ' /api/send', { count: 1, why: 'planted' }]]);
    const one = [...tree, { file: leftover, text: "fetch('/api/send', {});\n" }];
    assert.deepEqual(frozenListProblems(aiCallCensus(one, SC.AI_ROUTES), frozen), [], 'one frozen call, one found');
    const more = [...tree, { file: leftover, text: "fetch('/api/send', {});\nfetch('/api/send', {});\n" }];
    const problems = frozenListProblems(aiCallCensus(more, SC.AI_ROUTES), frozen);
    assert.equal(problems.length, 1, 'a second raw AI call in a frozen file');
    assert.match(problems[0], /js\/services\/leftover\.js \/api\/send has 2 calls/);
    assert.ok(frozenListProblems(aiCallCensus(tree, SC.AI_ROUTES), frozen).some((s) => /no longer|fewer/.test(s)),
        'negative: a frozen call that went away is reported, so the list only shrinks');
    const stray = [...tree, { file: 'js/services/agent_service.js', text: "fetch('/api/engine-rebuild/chat', {});\n" }];
    assert.equal(frozenListProblems(aiCallCensus(stray, SC.AI_ROUTES)).length, 1,
        'a raw call anywhere in the real tree is outside the door');
});

// ---- item 3: the census sees the last three forms

test('census form: a template with any prefix expression (`${location.origin}/api/...`) is seen', async () => {
    await controller();
    const t = planted('js/a.js', 'fetch(`${location.origin}/api/engine-rebuild/chat`, {});\nfetch(`${base()}/api/send?x=${y}`);\n'
        + 'fetch(`http://${host}:${port}/api/engine-rebuild/chat`);\n');
    assert.deepEqual(aiCallCensus(t, routes()),
        ['js/a.js:1 /api/engine-rebuild/chat', 'js/a.js:2 /api/send', 'js/a.js:3 /api/engine-rebuild/chat']);
    const fine = planted('js/b.js', 'fetch(`${location.origin}/api/history?chat=${c}`);\n');
    assert.deepEqual(aiCallCensus(fine, routes()), [], 'negative: an origin before a route that is not AI');
});

test('census form: an absolute URL (\'http://host/api/...\') is seen', async () => {
    await controller();
    const t = planted('js/a.js', "fetch('http://localhost:8080/api/engine-rebuild/chat', {});\n"
        + 'fetch("https://example.test/api/send");\nfetch(\'//host/api/engine-rebuild/chat?x=1\');\n');
    assert.deepEqual(aiCallCensus(t, routes()),
        ['js/a.js:1 /api/engine-rebuild/chat', 'js/a.js:2 /api/send', 'js/a.js:3 /api/engine-rebuild/chat']);
    const fine = planted('js/b.js', "fetch('http://localhost:8080/api/files/list');\nconst u = 'http://x/docs/api/send';\n");
    assert.deepEqual(aiCallCensus(fine, routes()), [], 'negative: a non-AI route; /api/send deeper in a path');
});

test('census form: a literal-plus-literal concatenation (\'/api/x\' + \'/chat\') is seen', async () => {
    await controller();
    const t = planted('js/a.js', "fetch('/api/engine-rebuild' + '/chat', {});\nfetch('/api/' +\n    \"send\");\n"
        + "fetch('/api/engine' + '-rebuild' + '/chat');\n");
    assert.deepEqual(aiCallCensus(t, routes()),
        ['js/a.js:1 /api/engine-rebuild/chat', 'js/a.js:2 /api/send', 'js/a.js:4 /api/engine-rebuild/chat']);
    const fine = planted('js/b.js', "fetch('/api/files' + '/list');\nfetch('/api/send' + 'ings');\n");
    assert.deepEqual(aiCallCensus(fine, routes()), [], 'negative: concatenations that make no AI route');
});
