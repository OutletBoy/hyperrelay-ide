/*
 * keypool-c2a -- the page draws the key pool: the waiting line, the key-change
 * note, the seam, the dropped attempt and the keys-paused card.
 *
 * Plan: docs/PLANS/ide-seats-in-the-loop/2026-10-28-keypool-c2-the-page-draws-the-pool.md
 *
 * A fake event stream goes through the REAL client switch
 * (rebuild_stream_client.js _routeEvent -> rebuild_stream_keypool.js), the REAL
 * stream handlers (text, thought, tool start/result, key-pool), the REAL
 * streaming markdown renderer, the REAL card component and the REAL history
 * renderer (renderer.js), against a small DOM written below (no jsdom on this
 * machine). Faked, and named: the tool-result card component (a div with the
 * tool's id), the streaming wave (a div.streaming-meta) and requestAnimationFrame
 * (frames run only when a test asks, so unrendered text is the default -- the
 * worst case for a rollback).
 *
 * Run: node --test tests/test_keypool_chat_ui.js   (tests/test_keypool_chat_ui.py runs it from pytest)
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const crypto = require('crypto');
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const { pathToFileURL } = require('url');

const ROOT = path.join(__dirname, '..');
const read = (...p) => fs.readFileSync(path.join(ROOT, ...p), 'utf-8');
const modUrl = (...p) => pathToFileURL(path.join(ROOT, ...p)).href;

// ============================================================== a small DOM

const VOID = new Set(['area', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'source', 'wbr']);

// keypool-c2b: a MutationObserver for childList on one node (what
// continue-reply.js watches on #chat-history), called after the change, once
// per batch, like the browser's.
const OBSERVERS = [];
function mutated(node) {
    OBSERVERS.forEach((o) => {
        if (o.target !== node || o.queued) return;
        o.queued = true;
        queueMicrotask(() => { o.queued = false; if (o.target) o.cb([], o); });
    });
}
class FakeMutationObserver {
    constructor(cb) { this.cb = cb; this.target = null; this.queued = false; }
    observe(target, opts) {
        if (!opts || !opts.childList || opts.subtree) throw new Error('test DOM: childList on one node only');
        this.target = target;
        OBSERVERS.push(this);
    }
    disconnect() { this.target = null; }
}

function esc(v) {
    return String(v).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

function decode(s) {
    return s.replace(/&(amp|lt|gt|quot|#39|#(\d+));/g, (m, name, num) => {
        if (num) return String.fromCharCode(Number(num));
        return { amp: '&', lt: '<', gt: '>', quot: '"', '#39': "'" }[name];
    });
}

class FakeNode {
    constructor(doc) { this.ownerDocument = doc; this.parentNode = null; this.childNodes = []; }
    get firstChild() { return this.childNodes[0] || null; }
    get lastChild() { return this.childNodes[this.childNodes.length - 1] || null; }
    get nextSibling() {
        if (!this.parentNode) return null;
        const s = this.parentNode.childNodes;
        return s[s.indexOf(this) + 1] || null;
    }
    get previousSibling() {
        if (!this.parentNode) return null;
        const s = this.parentNode.childNodes;
        return s[s.indexOf(this) - 1] || null;
    }
    get isConnected() {
        let n = this;
        while (n.parentNode) n = n.parentNode;
        return n === this.ownerDocument;
    }
    appendChild(c) {
        if (c.parentNode) c.parentNode.removeChild(c);
        c.parentNode = this;
        this.childNodes.push(c);
        mutated(this);
        return c;
    }
    insertBefore(c, ref) {
        if (!ref) return this.appendChild(c);
        if (c.parentNode) c.parentNode.removeChild(c);
        c.parentNode = this;
        this.childNodes.splice(this.childNodes.indexOf(ref), 0, c);
        mutated(this);
        return c;
    }
    removeChild(c) {
        const i = this.childNodes.indexOf(c);
        if (i < 0) throw new Error('removeChild: not a child');
        this.childNodes.splice(i, 1);
        c.parentNode = null;
        mutated(this);
        return c;
    }
    remove() { if (this.parentNode) this.parentNode.removeChild(this); }
    contains(n) {
        while (n) { if (n === this) return true; n = n.parentNode; }
        return false;
    }
    get textContent() { return this.childNodes.map((c) => c.textContent).join(''); }
    set textContent(v) {
        this.childNodes.forEach((c) => { c.parentNode = null; });
        if (this.childNodes.length) mutated(this);
        this.childNodes = [];
        if (v !== '' && v != null) this.appendChild(new FakeText(this.ownerDocument, String(v)));
    }
}

class FakeText extends FakeNode {
    constructor(doc, data) { super(doc); this.nodeType = 3; this.data = data; }
    get textContent() { return this.data; }
    set textContent(v) { this.data = String(v); }
}

function parseSelector(sel) {
    return sel.split(',').map((one) => one.trim().split(/\s+/).map((compound) => {
        const c = { tag: null, id: null, classes: [], attrs: [] };
        const re = /([a-zA-Z][\w-]*)|#([\w-]+)|\.([\w-]+)|\[([\w-]+)(?:="([^"]*)")?\]/g;
        let m;
        let consumed = '';
        while ((m = re.exec(compound)) !== null) {
            consumed += m[0];
            if (m[1]) c.tag = m[1].toLowerCase();
            else if (m[2]) c.id = m[2];
            else if (m[3]) c.classes.push(m[3]);
            else c.attrs.push([m[4], m[5]]);
        }
        if (consumed !== compound) throw new Error('selector not supported by the test DOM: ' + sel);
        return c;
    }));
}

function matchesCompound(el, c) {
    if (el.nodeType !== 1) return false;
    if (c.tag && el.localName !== c.tag) return false;
    if (c.id && el.getAttribute('id') !== c.id) return false;
    const cls = el.className.split(/\s+/);
    if (!c.classes.every((x) => cls.includes(x))) return false;
    return c.attrs.every(([k, v]) => el.hasAttribute(k) && (v === undefined || el.getAttribute(k) === v));
}

function matchesComplex(el, chain) {
    if (!matchesCompound(el, chain[chain.length - 1])) return false;
    let i = chain.length - 2;
    let n = el.parentNode;
    while (i >= 0 && n) {
        if (n.nodeType === 1 && matchesCompound(n, chain[i])) i -= 1;
        n = n.parentNode;
    }
    return i < 0;
}

function walk(node, fn) {
    node.childNodes.forEach((c) => { if (c.nodeType === 1) { fn(c); walk(c, fn); } });
}

/** keypool-c2b: serialize with sorted attributes (turn_saved adds the entry id after the build). */
function canon(n) {
    if (n.nodeType === 3) return esc(n.data);
    const attrs = [...n.attrs.keys()].sort().map((k) => ' ' + k + '="' + esc(n.attrs.get(k)) + '"').join('');
    return '<' + n.localName + attrs + '>' + n.childNodes.map(canon).join('') + '</' + n.localName + '>';
}

function serialize(n) {
    if (n.nodeType === 3) return esc(n.data);
    let attrs = '';
    n.attrs.forEach((v, k) => { attrs += ' ' + k + '="' + esc(v) + '"'; });
    if (VOID.has(n.localName)) return '<' + n.localName + attrs + '>';
    return '<' + n.localName + attrs + '>' + n.childNodes.map(serialize).join('') + '</' + n.localName + '>';
}

function parseInto(parent, html) {
    const doc = parent.ownerDocument;
    const re = /<!--[\s\S]*?-->|<\/([a-zA-Z][\w-]*)\s*>|<([a-zA-Z][\w-]*)((?:\s+[^\s=>/]+(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+))?)*)\s*(\/?)>|([^<]+)/g;
    const stack = [parent];
    let m;
    while ((m = re.exec(html)) !== null) {
        const top = stack[stack.length - 1];
        if (m[5] !== undefined) {
            top.appendChild(new FakeText(doc, decode(m[5])));
        } else if (m[2]) {
            const el = doc.createElement(m[2]);
            const are = /([^\s=>/]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?/g;
            let a;
            while ((a = are.exec(m[3] || '')) !== null) {
                el.setAttribute(a[1], decode(a[2] ?? a[3] ?? a[4] ?? ''));
            }
            top.appendChild(el);
            if (!VOID.has(el.localName) && !m[4]) stack.push(el);
        } else if (m[1]) {
            const name = m[1].toLowerCase();
            for (let i = stack.length - 1; i > 0; i--) {
                if (stack[i].localName === name) { stack.length = i; break; }
            }
        }
    }
}

class FakeElement extends FakeNode {
    constructor(doc, tag) {
        super(doc);
        this.nodeType = 1;
        this.localName = tag.toLowerCase();
        this.tagName = tag.toUpperCase();
        this.attrs = new Map();
        this.listeners = {};
        this.style = {};
    }
    get children() { return this.childNodes.filter((c) => c.nodeType === 1); }
    get lastElementChild() { const c = this.children; return c[c.length - 1] || null; }
    setAttribute(k, v) { this.attrs.set(k, String(v)); }
    getAttribute(k) { return this.attrs.has(k) ? this.attrs.get(k) : null; }
    hasAttribute(k) { return this.attrs.has(k); }
    removeAttribute(k) { this.attrs.delete(k); }
    get className() { return this.getAttribute('class') || ''; }
    set className(v) { this.setAttribute('class', v); }
    get id() { return this.getAttribute('id') || ''; }
    set id(v) { this.setAttribute('id', v); }
    get title() { return this.getAttribute('title') || ''; }
    set title(v) { this.setAttribute('title', v); }
    get type() { return this.getAttribute('type') || ''; }
    set type(v) { this.setAttribute('type', v); }
    get disabled() { return this.hasAttribute('disabled'); }
    set disabled(v) { if (v) this.setAttribute('disabled', ''); else this.removeAttribute('disabled'); }
    get hidden() { return this.hasAttribute('hidden'); }
    set hidden(v) { if (v) this.setAttribute('hidden', ''); else this.removeAttribute('hidden'); }
    // keypool-c2b: an option's value, and a select's (the chosen option, else the first)
    get value() {
        if (this.localName === 'option') return this.hasAttribute('value') ? this.getAttribute('value') : this.textContent;
        if (this.localName === 'select') {
            const opts = this.querySelectorAll('option');
            const chosen = opts.find((o) => o.selected) || opts[0];
            return chosen ? chosen.value : '';
        }
        return this.getAttribute('value') || '';
    }
    set value(v) {
        if (this.localName !== 'select') { this.setAttribute('value', v); return; }
        this.querySelectorAll('option').forEach((o) => { o.selected = o.value === String(v); });
    }
    get open() { return this.hasAttribute('open'); }
    set open(v) { if (v) this.setAttribute('open', ''); else this.removeAttribute('open'); }
    get classList() {
        const el = this;
        const list = () => el.className.split(/\s+/).filter(Boolean);
        return {
            add: (...c) => { const s = new Set(list()); c.forEach((x) => s.add(x)); el.className = [...s].join(' '); },
            remove: (...c) => { el.className = list().filter((x) => !c.includes(x)).join(' '); },
            contains: (c) => list().includes(c),
            toggle: (c, f) => {
                const on = f === undefined ? !list().includes(c) : !!f;
                if (on) el.classList.add(c); else el.classList.remove(c);
                return on;
            },
        };
    }
    get dataset() {
        const el = this;
        const attr = (k) => 'data-' + k.replace(/[A-Z]/g, (x) => '-' + x.toLowerCase());
        return new Proxy({}, {
            get: (_t, k) => (typeof k === 'string' && el.hasAttribute(attr(k)) ? el.getAttribute(attr(k)) : undefined),
            set: (_t, k, v) => { el.setAttribute(attr(k), v); return true; },
            deleteProperty: (_t, k) => { el.removeAttribute(attr(k)); return true; },
        });
    }
    get innerHTML() { return this.childNodes.map(serialize).join(''); }
    set innerHTML(h) { this.textContent = ''; parseInto(this, String(h)); }
    get outerHTML() { return serialize(this); }
    insertAdjacentHTML(pos, h) {
        if (pos === 'beforeend') { parseInto(this, h); return; }
        // keypool-c2b: the history poller puts its empty-chat note first
        if (pos !== 'afterbegin') throw new Error('test DOM: only beforeend and afterbegin');
        const tmp = this.ownerDocument.createElement('div');
        parseInto(tmp, h);
        const first = this.firstChild;
        tmp.childNodes.slice().forEach((c) => this.insertBefore(c, first));
    }
    addEventListener(t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); }
    dispatchEvent(ev) {
        ev.target = ev.target || this;
        let n = this;
        while (n) {
            (n.listeners && n.listeners[ev.type] || []).forEach((f) => f.call(n, ev));
            n = n.parentNode;
        }
        return true;
    }
    click() { if (!this.disabled) this.dispatchEvent({ type: 'click', preventDefault() {} }); }
    focus() { this.ownerDocument.activeElement = this; }
    matches(sel) { return parseSelector(sel).some((chain) => matchesComplex(this, chain)); }
    closest(sel) {
        let n = this;
        while (n && n.nodeType === 1) { if (n.matches(sel)) return n; n = n.parentNode; }
        return null;
    }
    querySelectorAll(sel) {
        const chains = parseSelector(sel);
        const out = [];
        walk(this, (e) => { if (chains.some((ch) => matchesComplex(e, ch))) out.push(e); });
        return out;
    }
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
}

class FakeDocument extends FakeNode {
    constructor() {
        super(null);
        this.ownerDocument = this;
        this.nodeType = 9;
        this.listeners = {};
        this.documentElement = this.appendChild(new FakeElement(this, 'html'));
        this.head = this.documentElement.appendChild(new FakeElement(this, 'head'));
        this.body = this.documentElement.appendChild(new FakeElement(this, 'body'));
        this.activeElement = this.body;
    }
    createElement(tag) { return new FakeElement(this, tag); }
    createTextNode(t) { return new FakeText(this, String(t)); }
    getElementById(id) { return this.documentElement.querySelector('#' + id); }
    querySelector(s) { return this.documentElement.querySelector(s); }
    querySelectorAll(s) { return this.documentElement.querySelectorAll(s); }
    addEventListener(t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); }
    // keypool-c2b: listeners run (hr:turnSaved reaches continue-reply.js)
    dispatchEvent(ev) {
        ev.target = ev.target || this;
        (this.listeners[ev.type] || []).forEach((f) => f.call(this, ev));
        return true;
    }
}

// ============================================================== the page

const doc = new FakeDocument();
// keypool-c2b: the page's own progress logs (box lines, emoji) are not under
// test, and under `node --test` their bytes can break the runner's channel to
// this process ("Unable to deserialize cloned data"). Warnings and errors stay.
console.log = () => {};
console.info = () => {};
console.debug = () => {};
global.window = global;
global.document = doc;
global.addEventListener = () => {};
global.CustomEvent = class { constructor(type, init) { this.type = type; this.detail = init && init.detail; } };
global.localStorage = { getItem() { return null; }, setItem() {}, removeItem() {} };
let rafQueue = [];
global.requestAnimationFrame = (fn) => { rafQueue.push(fn); return rafQueue.length; };
global.cancelAnimationFrame = () => {};
function runFrames() { const q = rafQueue; rafQueue = []; q.forEach((fn) => fn()); }
global.MutationObserver = FakeMutationObserver;

// keypool-c2b: the server, as the page's fetch sees it. /api/history answers
// server.history (or fails); the stream request is recorded and answered by
// server.reply(body) (an SSE body, or a refusal).
const server = { history: [], historyReads: 0, historyFails: false, posts: [], reply: null };
function sseText(events) {
    return events.map(([t, d]) => 'event: ' + t + '\ndata: ' + JSON.stringify(d || {}) + '\n\n').join('');
}
function sseResponse(events) { return new Response(sseText(events), { status: 200 }); }
function refusalResponse(status, body) { return new Response(JSON.stringify(body), { status }); }
/** A stream the test feeds by hand (push, then end), to look at the page mid-Continue. */
function gatedStream() {
    let ctl = null;
    const enc = new TextEncoder();
    const body = new ReadableStream({ start(c) { ctl = c; } });
    return {
        response: new Response(body, { status: 200 }),
        push(events) { ctl.enqueue(enc.encode(sseText(events))); },
        end() { ctl.close(); },
        fail() { ctl.error(new TypeError('network error')); },
        // keypool-c2c: what a browser's body read does when the request's controller aborts (a Stop)
        aborted() { ctl.error(new DOMException('The operation was aborted.', 'AbortError')); },
    };
}
global.fetch = async (url, init) => {
    const u = String(url);
    if (u.startsWith('/api/history')) {
        server.historyReads += 1;
        if (server.historyFails) return new Response('down', { status: 500 });
        return new Response(JSON.stringify({ chat_uuid: 'u1', messages: server.history }), { status: 200 });
    }
    if (u.startsWith('/api/engine-rebuild/chat')) {
        const body = JSON.parse(init.body);
        server.posts.push(body);
        if (!server.reply) throw new Error('no reply set for the stream request');
        return server.reply(body);
    }
    return new Response('{}', { status: 200 });
};
/** Let fetches, streams and microtasks run out. */
async function settle(n = 20) { for (let i = 0; i < n; i++) await new Promise((r) => setImmediate(r)); }

window.StreamingWave = {
    build() { const w = doc.createElement('div'); w.className = 'streaming-meta'; return w; },
    destroy(w) { if (w && w.parentNode) w.parentNode.removeChild(w); },
};
window.engineMode = 'rebuild';
window.ToolResultCardRenderer = {
    mountToolResultCard(container, o) {
        const card = doc.createElement('div');
        card.className = 'trc-card';
        card.setAttribute('data-tool-use-id', o.toolUseId);
        card.textContent = 'tool ' + o.toolName;
        container.appendChild(card);
        return card;
    },
    resolveToolResultCard(container, o) {
        const card = container.querySelector('[data-tool-use-id="' + o.toolUseId + '"]');
        if (card) card.setAttribute('data-done', '1');
        return card;
    },
};
window.formatAIResponseSafe = (c, id) => `<p data-id="${id}">${c}</p>`;

function loadClassic(...p) {
    vm.runInThisContext(read(...p), { filename: path.join(ROOT, ...p) });
}
loadClassic('js', 'ui', 'streaming-renderer.js');
// keypool-b2b item 5: the card is an ES module (it reads the page's word map)
const CARD_READY = import(modUrl('js', 'components', 'key-pool-card.js'));
test.before(() => CARD_READY);

let M = null;
async function mods() {
    if (M) return M;
    M = {
        client: await import(modUrl('js', 'services', 'rebuild_stream_client.js')),
        keypool: await import(modUrl('js', 'services', 'rebuild_stream_keypool.js')),
        state: await import(modUrl('js', 'features', 'streaming', 'stream-state.js')),
        handlers: await import(modUrl('js', 'features', 'streaming', 'handlers', 'key-pool.js')),
        text: await import(modUrl('js', 'features', 'streaming', 'handlers', 'text-stream.js')),
        thought: await import(modUrl('js', 'features', 'streaming', 'handlers', 'thought-stream.js')),
        toolStart: await import(modUrl('js', 'features', 'streaming', 'handlers', 'tool-execution.js')),
        toolResult: await import(modUrl('js', 'features', 'streaming', 'handlers', 'tool-execution', 'result.js')),
        renderer: await import(modUrl('js', 'renderer.js')),
    };
    return M;
}

/**
 * One live reply, wired the way stream-controller.js wires it: the bubble, the
 * real renderer, the first checkpoint, the waiting-line wrapper around every
 * callback, and the tool-result checkpoint.
 */
async function liveReply() {
    const m = await mods();
    doc.body.textContent = '';
    const bubble = doc.createElement('div');
    bubble.id = 'bubble-1';
    const content = doc.createElement('div');
    content.className = 'stream-content';
    bubble.appendChild(content);
    doc.body.appendChild(bubble);
    const st = new m.state.StreamState({
        activeBubbleId: 'bubble-1', contentDiv: content, currentSessionId: null,
        activeAgentName: 'a', activeAgentId: 'a', bubbles: [], fullText: '', rawFullText: '',
        currentThoughtDiv: null, activeTools: {}, typingIndicatorDismissed: false,
        streamRenderer: window.StreamingMarkdownRenderer.create(content),
        agenticStopRequested: false, statusIndicator: null,
    });
    const kp = m.handlers.keyPoolHandlers;
    kp.checkpoint(st);
    const seen = { done: 0, errors: 0 };
    const callbacks = kp.clearWaitingOnEvents(st, {
        onText: (c) => m.text.textHandler(st, c),
        onThoughtStart: (e) => m.thought.thoughtHandlers.start(st, e),
        onThoughtUpdate: (e) => m.thought.thoughtHandlers.update(st, e),
        onThoughtEnd: (e) => m.thought.thoughtHandlers.end(st, e),
        onToolStart: (e) => m.toolStart.toolStartHandler(st, e),
        onToolResult: (e) => { m.toolResult.toolResultHandler(st, e); kp.checkpoint(st); },
        onDone: () => { seen.done += 1; },
        onError: () => { seen.errors += 1; },
        ...kp.callbacks(st),
    });
    const client = new m.client.rebuildStreamClient.constructor();
    const send = (type, data) => client._routeEvent({ eventType: type, data: data || {} }, callbacks);
    return { st, content, send, client, callbacks, seen, kp };
}

/** What a person reads in the reply now (frames run first, like a browser). */
function shown(r) { runFrames(); return r.content.textContent; }
function keypoolLines(r, kind) { return r.content.querySelectorAll('[data-keypool-line="' + kind + '"]'); }

const NOW = Date.UTC(2026, 9, 28, 18, 0, 0);
const PAUSED = {
    pool_id: 'p1', pool_name: 'Work',
    message: 'Both keys in Work are paused: 1 out of credit, 1 rate-limited. The first one is tried again at 20:14.',
    reasons: [
        { key: 'Key 1', kind: 'credit', back_at: NOW / 1000 + 3600 },
        { key: 'Key 2', kind: 'rate', back_at: NOW / 1000 + 600 },
    ],
    first_back_at: NOW / 1000 + 600,
};

// ============================================================== item 1: the client's module

test('item 1: the five cases stay in the client and call the key-pool module once each', () => {
    const src = read('js', 'services', 'rebuild_stream_client.js');
    for (const name of ['key_rotated', 'key_waiting', 'pool_paused', 'attempt_dropped', 'stream_continued']) {
        assert.ok(src.includes(`case '${name}':`), name + ' case label left the client');
    }
    assert.equal((src.match(/routeKeyPoolEvent\(/g) || []).length, 1, 'one dispatcher call from the switch');
    assert.match(src, /import \{ routeKeyPoolEvent \} from '\.\/rebuild_stream_keypool\.js';/);
    assert.equal(/onKeyPool|onAttemptDropped\(|onStreamContinued\(/.test(src.replace(/\/\*[\s\S]*?\*\//g, '')), false,
        'no key-pool logic left in the client switch');
    const lines = src.split('\n').length;
    assert.ok(lines <= 837, 'the client grew: ' + lines + ' lines (it was 837)');
});

test('item 1: each event reaches its callback shaped, and junk fields never throw', async () => {
    const m = await mods();
    const got = [];
    const cbs = {
        onKeyPool: (t, d) => got.push([t, d]),
        onAttemptDropped: (d) => got.push(['dropped', d]),
        onStreamContinued: (d) => got.push(['continued', d]),
    };
    const client = new m.client.rebuildStreamClient.constructor();
    const route = (t, d) => client._routeEvent({ eventType: t, data: d }, cbs);
    route('key_waiting', { pool_name: 'Work', next_try_s: 12.4, message: 'wait' });
    route('key_waiting', { next_try_s: 'soon', message: 7 });
    route('key_waiting', { next_try_s: -3 });
    route('pool_paused', { reasons: [{ key: 'K', kind: 'rate', back_at: 5, api_key: 'sk-secret' }, null, 'x'],
                           first_back_at: 'later', stopped_by_you: 'yes' });
    route('attempt_dropped', { attempt: 2, shown: 'true', message: 'again' });
    route('stream_continued', { attempt: 3, kept_chars: -1, dropped_thinking: 1 });
    route('key_rotated', null);
    assert.deepEqual(got[0], ['key_waiting', { pool_id: '', pool_name: 'Work', next_try_s: 12.4, message: 'wait' }]);
    assert.equal(got[1][1].next_try_s, null, 'a wait that is not a number reads "soon"');
    assert.equal(got[1][1].message, '');
    assert.equal(got[2][1].next_try_s, 0, 'a negative wait is now');
    // keypool-c2b moved this pin on purpose: a row carries its member id (the key choice)
    assert.deepEqual(got[3][1].reasons, [{ id: '', key: 'K', kind: 'rate', back_at: 5 }], 'rows keep id, name, kind, time only');
    assert.equal(got[3][1].first_back_at, null);
    assert.equal(got[3][1].stopped_by_you, false, 'only a real true marks the card stopped');
    assert.deepEqual(got[4], ['dropped', { attempt: 2, shown: false, message: 'again' }]);
    assert.deepEqual(got[5], ['continued', { attempt: 3, kept_chars: 0, dropped_thinking: false, message: '' }]);
    assert.equal(got[6][0], 'key_rotated');
    assert.equal(JSON.stringify(got).includes('sk-secret'), false, 'no key value passes the client');
});

test('item 1: an open thought or progress note is sealed before a key-pool event, and only then', async () => {
    const m = await mods();
    const calls = [];
    const cbs = {
        onThoughtStart: () => calls.push('tstart'), onThoughtUpdate: () => {}, onThoughtEnd: () => calls.push('tend'),
        onProgressStart: () => {}, onProgress: () => {}, onProgressEnd: () => calls.push('pend'),
        onAttemptDropped: () => calls.push('dropped'), onKeyPool: (t) => calls.push(t),
    };
    const client = new m.client.rebuildStreamClient.constructor();
    const route = (t, d) => client._routeEvent({ eventType: t, data: d || {} }, cbs);
    route('thinking_delta', { thinking: 'hm' });
    route('attempt_dropped', { attempt: 2, shown: true });
    route('thinking_delta', { thinking: 'again' });
    assert.deepEqual(calls, ['tstart', 'tend', 'dropped', 'tstart'], 'the next key opens a bubble of its own');
    calls.length = 0;
    route('key_waiting', { next_try_s: 3 });   // the thought is open again -> sealed
    route('key_waiting', { next_try_s: 2 });   // nothing open -> nothing sealed
    assert.deepEqual(calls, ['tend', 'key_waiting', 'key_waiting']);
    calls.length = 0;
    route('progress_delta', { text: 'note' });
    route('key_rotated', { message: 'x' });
    assert.deepEqual(calls, ['pend', 'key_rotated']);
});

// ============================================================== item 2: the waiting line

test('item 2: the waiting line counts down, updates in place, and the Stop is the existing Stop', async (t) => {
    t.mock.timers.enable({ apis: ['setInterval', 'Date'], now: NOW });
    const r = await liveReply();
    r.send('key_waiting', { pool_name: 'Work', next_try_s: 3, message: 'Every key in Work is resting. The reply goes on when the first one is back, in about 3 seconds.' });
    let lines = keypoolLines(r, 'waiting');
    assert.equal(lines.length, 1);
    // keypool-c2b item 10: the event's sentence is also in the line, visually hidden, for the live region
    const said = lines[0].querySelector('.kpc-sr-only').textContent;
    assert.equal(lines[0].textContent.replace(said, '').replace('Stop', ''), 'Waiting for a key — next try in 3 s');
    assert.match(lines[0].title, /in about 3 seconds/, 'the event sentence is the title');
    const status = lines[0].querySelector('[role="status"]');
    assert.equal(status.getAttribute('aria-live'), 'polite', 'a polite live region');
    assert.equal(lines[0].querySelector('.kpc-wait-count').getAttribute('aria-hidden'), 'true',
        'the per-second count is not read out every second');
    t.mock.timers.tick(1000);
    assert.match(lines[0].textContent, /next try in 2 s/);
    t.mock.timers.tick(2000);
    assert.match(lines[0].textContent, /trying now/);
    const firstLine = lines[0];
    r.send('key_waiting', { next_try_s: 125, message: 'longer' });
    lines = keypoolLines(r, 'waiting');
    assert.equal(lines.length, 1, 'two key_waiting update one line, never stack');
    assert.equal(lines[0], firstLine, 'the same line is updated (a new one would be read out again every second)');
    assert.match(lines[0].textContent, /next try in 3 min/, 'a long wait reads in minutes');
    r.send('key_waiting', { next_try_s: 'x' });
    assert.match(keypoolLines(r, 'waiting')[0].textContent, /next try soon/);
    let stopped = 0;
    window.stopGeneration = () => { stopped += 1; };
    const btn = keypoolLines(r, 'waiting')[0].querySelector('button[data-keypool-stop]');
    assert.equal(btn.type, 'button', 'a real button: reachable by Tab, works with Enter');
    btn.click();
    btn.click();
    assert.equal(stopped, 1, 'Stop runs the existing Stop once; the button disables');
    assert.equal(btn.textContent, 'Stopping…');
    delete window.stopGeneration;
    r.kp.teardown(r.st);
});

test('item 2: with no stopGeneration the waiting line presses the page Stop button', async (t) => {
    t.mock.timers.enable({ apis: ['setInterval', 'Date'], now: NOW });
    const r = await liveReply();
    const pageStop = doc.createElement('button');
    pageStop.id = 'stop-btn';
    let pressed = 0;
    pageStop.addEventListener('click', () => { pressed += 1; });
    doc.body.appendChild(pageStop);
    r.send('key_waiting', { next_try_s: 5 });
    keypoolLines(r, 'waiting')[0].querySelector('[data-keypool-stop]').click();
    assert.equal(pressed, 1);
    r.kp.teardown(r.st);
});

for (const [label, event, data] of [
    ['text', 'text_delta', { text: 'Hello' }],
    ['a rotation', 'key_rotated', { message: 'Key 1 hit its rate limit, so this reply goes on with Key 2.' }],
    ['a pause', 'pool_paused', PAUSED],
    ['a continue', 'stream_continued', { attempt: 2, message: 'm' }],
    ['a dropped attempt', 'attempt_dropped', { attempt: 2, shown: false, message: 'm' }],
    ['the end', 'turn_error', { message: 'boom' }],
    ['a reasoning start', 'thinking_delta', { thinking: 'x' }],
]) {
    test('item 2: ' + label + ' removes the waiting line and its timer', async (t) => {
        t.mock.timers.enable({ apis: ['setInterval', 'Date'], now: NOW });
        const r = await liveReply();
        r.send('key_waiting', { next_try_s: 9 });
        assert.equal(keypoolLines(r, 'waiting').length, 1);
        r.send(event, data);
        assert.equal(keypoolLines(r, 'waiting').length, 0);
        assert.equal(r.st.keyPoolWaiting, null);
        r.kp.teardown(r.st);
    });
}

test('item 2 (fold 5): abort during a wait -- teardown removes the line and stops the timer', async (t) => {
    t.mock.timers.enable({ apis: ['setInterval', 'Date'], now: NOW });
    const r = await liveReply();
    r.send('key_waiting', { next_try_s: 9 });
    const w = r.st.keyPoolWaiting;
    r.kp.teardown(r.st);   // stream-controller's finally: end, abort and error alike
    assert.equal(keypoolLines(r, 'waiting').length, 0);
    assert.equal(w.timer, null, 'the countdown timer is cleared');
    assert.equal(r.st.keyPoolWaiting, null);
});

test('item 2 (minor 16): the timer stops itself when the line leaves the page (a chat switch)', async (t) => {
    t.mock.timers.enable({ apis: ['setInterval', 'Date'], now: NOW });
    const r = await liveReply();
    r.send('key_waiting', { next_try_s: 9 });
    const w = r.st.keyPoolWaiting;
    doc.body.textContent = '';                 // the chat switched: the bubble is gone
    t.mock.timers.tick(1000);
    assert.equal(w.timer, null);
    assert.equal(r.st.keyPoolWaiting, null);
    // negative: a line still on the page keeps counting
    const r2 = await liveReply();
    r2.send('key_waiting', { next_try_s: 9 });
    t.mock.timers.tick(1000);
    assert.notEqual(r2.st.keyPoolWaiting.timer, null);
    r2.kp.teardown(r2.st);
});

test('item 2: the waiting line is never saved -- a reload of the saved entry has none', async () => {
    const m = await mods();
    const html = window.SequentialRenderer.render(
        [{ type: 'text', text: 'kept' }, Object.assign({ type: 'key_pool_paused', stopped_by_you: true }, PAUSED)], 'm1');
    assert.equal(/kpc-wait|Waiting for a key|data-keypool-line/.test(html), false);
});

// ============================================================== slowwait: the provider has not started yet
// Plan: docs/PLANS/ide-chat-experience/2026-10-29-slowwait-a-slow-start-is-shown-and-stop-works.md

const PW_SAID = 'Google has not started answering yet. Stop ends the wait.';

function seenWords(line) {
    const said = line.querySelector('.kpc-sr-only').textContent;
    return line.textContent.replace(said, '').replace('Stopping…', '').replace('Stop', '');
}

test('slowwait: provider_waiting reaches onProviderWaiting shaped, seals nothing, junk never throws', async () => {
    const m = await mods();
    const got = [];
    const calls = [];
    const cbs = {
        onProviderWaiting: (d) => got.push(d), onKeyPool: (t) => calls.push(t),
        onThoughtStart: () => calls.push('tstart'), onThoughtUpdate: () => {}, onThoughtEnd: () => calls.push('tend'),
    };
    const client = new m.client.rebuildStreamClient.constructor();
    const route = (t, d) => client._routeEvent({ eventType: t, data: d }, cbs);
    route('thinking_delta', { thinking: 'hm' });
    route('provider_waiting', { provider_label: 'Google', waited_s: 40, message: PW_SAID });
    route('provider_waiting', { provider_label: 7, waited_s: 'x', message: 3 });
    route('provider_waiting', { provider_label: '   ', waited_s: -5 });
    route('provider_waiting', null);
    assert.deepEqual(got[0], { provider_label: 'Google', waited_s: 40, message: PW_SAID });
    assert.deepEqual(got[1], { provider_label: 'the model', waited_s: 0, message: '' });
    assert.deepEqual(got[2], { provider_label: 'the model', waited_s: 0, message: '' });
    assert.equal(got.length, 4);
    assert.deepEqual(calls, ['tstart'], 'nothing was cut: an open thought stays open, no key event');
    const src = read('js', 'services', 'rebuild_stream_client.js');
    assert.ok(src.includes("case 'provider_waiting':"));
});

test('slowwait: the line reads "Waiting for Google to start", counts up, and updates in place', async (t) => {
    t.mock.timers.enable({ apis: ['setInterval', 'Date'], now: NOW });
    const r = await liveReply();
    r.send('provider_waiting', { provider_label: 'Google', waited_s: 40, message: PW_SAID });
    let lines = keypoolLines(r, 'waiting');
    assert.equal(lines.length, 1);
    const line = lines[0];
    assert.equal(line.getAttribute('data-wait-kind'), 'provider');
    assert.equal(seenWords(line), 'Waiting for Google to start — 40 s');
    assert.equal(line.title, PW_SAID, 'the sentence is the title');
    assert.equal(line.querySelector('.kpc-sr-only').textContent, PW_SAID);
    assert.equal(line.querySelector('.kpc-wait-count').getAttribute('aria-hidden'), 'true',
        'the per-second count is never read out');
    assert.ok(line.classList.contains('kpc-wait'), 'the key-pool waiting line look, no new card');
    t.mock.timers.tick(1000);
    assert.equal(seenWords(line), 'Waiting for Google to start — 41 s');
    const saidNode = line.querySelector('.kpc-sr-only').firstChild;
    r.send('provider_waiting', { provider_label: 'Google', waited_s: 42, message: PW_SAID });
    lines = keypoolLines(r, 'waiting');
    assert.equal(lines.length, 1, 'never stacks');
    assert.equal(lines[0], line, 'the same line is updated');
    assert.equal(line.querySelector('.kpc-sr-only').firstChild, saidNode,
        'the same sentence is not set again (a screen reader would hear it every tick)');
    assert.equal(seenWords(line), 'Waiting for Google to start — 42 s');
    r.send('provider_waiting', { provider_label: 'Google', waited_s: 125, message: PW_SAID });
    assert.equal(seenWords(line), 'Waiting for Google to start — 2 min 05 s');
    r.kp.teardown(r.st);
    assert.equal(keypoolLines(r, 'waiting').length, 0, 'teardown (end, abort, error) removes it');
});

test('slowwait: an unknown provider reads "the model"', async (t) => {
    t.mock.timers.enable({ apis: ['setInterval', 'Date'], now: NOW });
    const r = await liveReply();
    r.send('provider_waiting', { waited_s: 12 });
    assert.equal(seenWords(keypoolLines(r, 'waiting')[0]), 'Waiting for the model to start — 12 s');
    r.kp.teardown(r.st);
});

test('slowwait: a page opened mid-wait draws the line from the next notice alone', async (t) => {
    t.mock.timers.enable({ apis: ['setInterval', 'Date'], now: NOW });
    const r = await liveReply();   // a fresh bubble: nothing to restore
    r.send('provider_waiting', { provider_label: 'Anthropic', waited_s: 95.6,
                                 message: 'Anthropic has not started answering yet. Stop ends the wait.' });
    assert.equal(seenWords(keypoolLines(r, 'waiting')[0]), 'Waiting for Anthropic to start — 1 min 35 s');
    r.kp.teardown(r.st);
});

test('slowwait: a clock set back never counts down', async (t) => {
    t.mock.timers.enable({ apis: ['setInterval', 'Date'], now: NOW });
    const r = await liveReply();
    r.send('provider_waiting', { provider_label: 'Google', waited_s: 40, message: PW_SAID });
    t.mock.timers.setTime(NOW - 60000);
    t.mock.timers.tick(1000);
    assert.equal(seenWords(keypoolLines(r, 'waiting')[0]), 'Waiting for Google to start — 40 s');
    r.kp.teardown(r.st);
});

test('slowwait: a key wait then a slow start is one line that changes its words', async (t) => {
    t.mock.timers.enable({ apis: ['setInterval', 'Date'], now: NOW });
    const r = await liveReply();
    r.send('key_waiting', { pool_name: 'Work', next_try_s: 3, message: 'Every key in Work is resting.' });
    const line = keypoolLines(r, 'waiting')[0];
    assert.equal(line.getAttribute('data-wait-kind'), 'key');
    r.send('provider_waiting', { provider_label: 'Google', waited_s: 10, message: PW_SAID });
    assert.equal(keypoolLines(r, 'waiting').length, 1);
    assert.equal(keypoolLines(r, 'waiting')[0], line);
    assert.equal(line.getAttribute('data-wait-kind'), 'provider');
    assert.equal(seenWords(line), 'Waiting for Google to start — 10 s');
    r.send('key_waiting', { next_try_s: 5, message: 'again' });
    assert.equal(line.getAttribute('data-wait-kind'), 'key');
    assert.equal(seenWords(line), 'Waiting for a key — next try in 5 s');
    r.kp.teardown(r.st);
});

test('slowwait: the line\'s Stop is the existing Stop and stays "Stopping…" through the last notice', async (t) => {
    t.mock.timers.enable({ apis: ['setInterval', 'Date'], now: NOW });
    const r = await liveReply();
    r.send('provider_waiting', { provider_label: 'Google', waited_s: 20, message: PW_SAID });
    let stopped = 0;
    window.stopGeneration = () => { stopped += 1; };
    const btn = keypoolLines(r, 'waiting')[0].querySelector('button[data-keypool-stop]');
    btn.click();
    assert.equal(stopped, 1);
    // the server sends one more notice after a Stop (it wakes the pump): not a failed Stop
    r.send('provider_waiting', { provider_label: 'Google', waited_s: 22, message: PW_SAID });
    assert.equal(btn.disabled, true);
    assert.equal(btn.textContent, 'Stopping…');
    delete window.stopGeneration;
    r.kp.teardown(r.st);
});

for (const [label, event, data] of [
    ['the first word', 'text_delta', { text: 'Hello' }],
    ['a reasoning start', 'thinking_delta', { thinking: 'x' }],
    ['an error', 'turn_error', { message: 'Google did not start answering in 10 minutes.' }],
    ['a dropped attempt', 'attempt_dropped', { attempt: 2, shown: false, message: 'm' }],
]) {
    test('slowwait: ' + label + ' clears the provider waiting line and its timer', async (t) => {
        t.mock.timers.enable({ apis: ['setInterval', 'Date'], now: NOW });
        const r = await liveReply();
        r.send('provider_waiting', { provider_label: 'Google', waited_s: 30, message: PW_SAID });
        const w = r.st.keyPoolWaiting;
        assert.equal(keypoolLines(r, 'waiting').length, 1);
        r.send(event, data);
        assert.equal(keypoolLines(r, 'waiting').length, 0);
        assert.equal(r.st.keyPoolWaiting, null);
        assert.equal(w.timer, null);
        r.kp.teardown(r.st);
    });
}

// ============================================================== item 3 + 4: the note and the seam

test('item 3: key_rotated draws one quiet line with the event sentence (live only)', async () => {
    const r = await liveReply();
    r.send('text_delta', { text: 'Part one. ' });
    r.send('key_rotated', { from_key: 'Key 1', to_key: 'Key 2', message: 'Key 1 hit its rate limit, so this reply goes on with Key 2.' });
    const notes = keypoolLines(r, 'rotated');
    assert.equal(notes.length, 1);
    assert.equal(notes[0].textContent, 'Key 1 hit its rate limit, so this reply goes on with Key 2.');
    r.send('key_rotated', { to_key: 'Key 3' });
    assert.equal(keypoolLines(r, 'rotated')[1].textContent, 'This reply goes on with Key 3.', 'no sentence: built from the names');
    r.send('text_delta', { text: 'Part two.' });
    assert.match(shown(r), /Part one\. .*Key 2\..*Key 3\.Part two\./s, 'text after the note lands after it');
});

test('item 4: one seam marker per stream_continued, only on a continued reply', async () => {
    const r = await liveReply();
    r.send('text_delta', { text: 'An ordinary reply.' });
    assert.equal(r.content.querySelectorAll('.kpc-seam').length, 0, 'no marker without a continue');
    r.send('stream_continued', { attempt: 2, kept_chars: 18, message: 'Another key carries the reply on from where it was cut.' });
    let seams = r.content.querySelectorAll('.kpc-seam');
    assert.equal(seams.length, 1);
    assert.equal(seams[0].textContent, 'continued');
    assert.equal(seams[0].getAttribute('role'), 'separator');
    assert.equal(seams[0].title, 'Another key carries the reply on from where it was cut.');
    r.send('text_delta', { text: ' More.' });
    r.send('key_rotated', { message: 'Key 2 hit its rate limit, so this reply goes on with Key 3.' });
    r.send('stream_continued', { attempt: 3, message: 'again' });
    seams = r.content.querySelectorAll('.kpc-seam');
    assert.equal(seams.length, 2, 'a second continue after more text: a second marker');
    r.send('stream_continued', { attempt: 4, message: 'third key, nothing between' });
    seams = r.content.querySelectorAll('.kpc-seam');
    assert.equal(seams.length, 2, 'two seams with nothing between mark one point');
    assert.equal(seams[1].title, 'third key, nothing between');
});

test('item 4 (minor 12): dropped_thinking clears the reasoning shown after the last kept text', async () => {
    const r = await liveReply();
    r.send('thinking_delta', { thinking: 'early thought' });
    r.send('text_delta', { text: 'Kept text.' });
    r.send('thinking_delta', { thinking: 'cut thought' });
    r.send('stream_continued', { attempt: 2, dropped_thinking: true });
    const thoughts = r.content.querySelectorAll('details.thought-accordion');
    assert.equal(thoughts.length, 1, 'only the reasoning before the kept text stays');
    assert.match(thoughts[0].textContent, /early thought|Thought for/);
    runFrames();
    assert.equal(r.content.textContent.includes('cut thought'), false);
    // negative: dropped_thinking false keeps it
    const r2 = await liveReply();
    r2.send('text_delta', { text: 'Kept.' });
    r2.send('thinking_delta', { thinking: 'finished thought' });
    r2.send('stream_continued', { attempt: 2, dropped_thinking: false });
    assert.equal(r2.content.querySelectorAll('details.thought-accordion').length, 1);
});

// ============================================================== item 5: the dropped attempt

test('item 5: attempt_dropped with shown=false changes nothing visible', async () => {
    const r = await liveReply();
    r.send('text_delta', { text: 'Some text.' });
    runFrames();
    const before = r.content.innerHTML;
    r.send('attempt_dropped', { attempt: 2, shown: false, message: 'The reply is starting again.' });
    runFrames();
    assert.equal(r.content.innerHTML, before);
    assert.equal(r.st.fullText, 'Some text.');
});

test('item 5: shown=true takes only that attempt away, shows the line once, and streaming goes on', async () => {
    const r = await liveReply();
    r.send('thinking_delta', { thinking: 'dropped reasoning' });
    r.send('text_delta', { text: 'Dropped words.' });
    r.send('tool_use', { tool_use_id: 't1', name: 'read_file', input: {} });
    r.send('attempt_dropped', { attempt: 2, shown: true, message: 'The reply is starting again.' });
    assert.equal(shown(r).includes('Dropped words'), false);
    assert.equal(r.content.querySelectorAll('details.thought-accordion').length, 0, 'its reasoning leaves');
    assert.equal(r.content.querySelectorAll('.trc-card').length, 0, 'its tool card leaves');
    assert.deepEqual(Object.keys(r.st.activeTools), [], 'and its tool registration');
    assert.equal(r.st.fullText, '');
    assert.equal(keypoolLines(r, 'dropped').length, 1);
    assert.equal(keypoolLines(r, 'dropped')[0].textContent, 'The reply is starting again.');
    r.send('attempt_dropped', { attempt: 3, shown: true, message: 'The reply is starting again.' });
    assert.equal(keypoolLines(r, 'dropped').length, 1, 'two drops in a row: one line');
    r.send('text_delta', { text: 'Fresh answer.' });
    assert.match(shown(r), /The reply is starting again\.Fresh answer\.$/);
    assert.equal(r.st.fullText, 'Fresh answer.');
    assert.ok(r.st.streamRenderer, 'the renderer was never destroyed');
});

test('item 5 (fold 6): a drop after a tool result keeps the tool card and the text before it', async () => {
    const r = await liveReply();
    r.send('text_delta', { text: 'Before the tool. ' });
    r.send('tool_use', { tool_use_id: 't1', name: 'read_file', input: {} });
    r.send('tool_result', { tool_use_id: 't1', content: 'ok', is_error: false });
    r.send('text_delta', { text: 'Dropped after.' });
    r.send('attempt_dropped', { attempt: 2, shown: true, message: 'The reply is starting again.' });
    assert.equal(r.content.querySelectorAll('.trc-card').length, 1);
    assert.ok(r.st.activeTools.t1, 'the kept tool stays registered');
    const text = shown(r);
    assert.match(text, /^Before the tool\. tool read_file/);
    assert.equal(text.includes('Dropped after'), false);
    assert.equal(r.st.fullText, 'Before the tool. ');
});

test('item 5 (fold 6): a drop after a continue keeps the earlier key\'s text and the note', async () => {
    const r = await liveReply();
    r.send('text_delta', { text: 'Key one wrote this.' });
    r.send('key_rotated', { message: 'Key 1 hit its rate limit, so this reply goes on with Key 2.' });
    r.send('stream_continued', { attempt: 2, kept_chars: 19, message: 'Another key carries the reply on.' });
    r.send('text_delta', { text: ' Key two was cut.' });
    r.send('attempt_dropped', { attempt: 3, shown: true, message: 'The reply goes back to where the last key took over.' });
    const text = shown(r);
    assert.match(text, /^Key one wrote this\./);
    assert.equal(text.includes('Key two was cut'), false);
    assert.equal(keypoolLines(r, 'rotated').length, 1, 'the key-change note stays');
    assert.equal(r.content.querySelectorAll('.kpc-seam').length, 1, 'the seam stays');
    assert.equal(r.st.fullText, 'Key one wrote this.');
    r.send('text_delta', { text: ' Key two again.' });
    assert.match(shown(r), /Key two again\.$/);
});

test('item 5: a restart after a rotation keeps the key-change note (nothing kept, so the reply starts again)', async () => {
    const r = await liveReply();
    r.send('thinking_delta', { thinking: 'key one reasoning' });
    r.send('key_rotated', { message: 'Key 1 hit its rate limit, so this reply goes on with Key 2.' });
    r.send('attempt_dropped', { attempt: 2, shown: true, message: 'The reply is starting again.' });
    assert.equal(r.content.querySelectorAll('details.thought-accordion').length, 0);
    assert.equal(keypoolLines(r, 'rotated').length, 1, 'the note drawn after the checkpoint stays');
    assert.equal(shown(r), 'Key 1 hit its rate limit, so this reply goes on with Key 2.The reply is starting again.');
});

test('item 5: a drop after a handoff to a new bubble starts from that bubble', async () => {
    const r = await liveReply();
    r.send('text_delta', { text: 'First bubble.' });
    const other = doc.createElement('div');
    doc.body.appendChild(other);
    r.st.streamRenderer.finalize();
    r.st.contentDiv = other;
    r.st.fullText = '';
    r.st.streamRenderer = window.StreamingMarkdownRenderer.create(other);
    r.send('text_delta', { text: 'Second bubble dropped.' });
    r.send('attempt_dropped', { attempt: 2, shown: true, message: 'again' });
    runFrames();
    assert.equal(other.textContent.includes('dropped'), false);
    assert.match(r.content.textContent, /First bubble\./, 'the first bubble is untouched');
});

// ============================================================== item 6: the keys-paused card

test('item 6: the live card and the reloaded card are the same card', async () => {
    const live = window.KeyPoolCard.build(PAUSED, { now: NOW });
    const holder = doc.createElement('div');
    holder.innerHTML = window.KeyPoolCard.html(PAUSED, { now: NOW });
    assert.equal(serialize(live), serialize(holder.firstChild));
    // keypool-c2b: with the identity, live (agent, model, entry id) and history (entry) agree but on the model
    const ids = Object.assign({}, PAUSED, { reasons: [{ id: 'm1', key: 'Key 1', kind: 'credit', back_at: null }] });
    const liveId = window.KeyPoolCard.build(ids, { now: NOW, agentId: 'ag', model: 'mo', entryId: 'e1' });
    holder.innerHTML = window.KeyPoolCard.html(ids, { now: NOW, entry: { id: 'e1', agent_id: 'ag', model: 'mo' } });
    assert.equal(liveId.getAttribute('data-model'), 'mo');
    assert.equal(holder.firstChild.hasAttribute('data-model'), false, 'history never names a model (nothing saved it)');
    liveId.removeAttribute('data-model');
    assert.equal(canon(liveId), canon(holder.firstChild));
    assert.equal(live.querySelector('h3.kpc-title').textContent, 'This reply is paused', 'the card has a heading');
    const rows = live.querySelectorAll('li.kpc-key');
    assert.equal(rows.length, 2);
    assert.equal(rows[0].querySelector('.kpc-key-name').textContent, 'Key 1');
    assert.equal(rows[0].querySelector('.kpc-key-reason').textContent, 'out of credit');
    assert.match(rows[0].querySelector('.kpc-key-back').textContent, /^back at \d{2}:\d{2}/);
    assert.equal(rows[1].querySelector('.kpc-key-reason').textContent, 'rate-limited');
    assert.equal(live.querySelector('.kpc-body').textContent, PAUSED.message);
    assert.match(live.querySelector('.kpc-first').textContent, /^First key back at \d{2}:\d{2}/);
    // keypool-c2b moved this pin on purpose: the card draws Continue, hidden and
    // disabled; continue-reply.js decides when it shows and works.
    assert.equal(live.querySelectorAll('button').length, 1, 'one button: Continue');
    assert.equal(live.querySelector('[data-kpc-continue]').disabled, true);
    assert.equal(live.querySelector('[data-kpc-actions]').hidden, true);
    assert.match(live.querySelector('.kpc-hint').textContent, /send your message again/, 'until it can be continued');
});

test('item 6: stopped_by_you shows the stopped sentence; a plain pause does not', () => {
    const stopped = window.KeyPoolCard.build(Object.assign({}, PAUSED, {
        stopped_by_you: true,
        message: 'You stopped this reply while every key in Work was resting. The first one is back at 20:14.',
    }), { now: NOW });
    assert.equal(stopped.querySelector('.kpc-title').textContent, 'You stopped this reply');
    assert.match(stopped.querySelector('.kpc-body').textContent, /^You stopped this reply while every key/);
    assert.ok(stopped.classList.contains('key-pool-card--stopped'));
    const plain = window.KeyPoolCard.build(PAUSED, { now: NOW });
    assert.equal(plain.classList.contains('key-pool-card--stopped'), false);
    const bare = window.KeyPoolCard.build({ stopped_by_you: true }, { now: NOW });
    assert.equal(bare.querySelector('.kpc-body').textContent, 'You stopped this reply while it waited for a key.');
});

test('keypool-b2b item 5: the card says the words of the page, read from the one word map at drawing time', async () => {
    const words = await import(modUrl('js', 'components', 'settings', 'api-key-pool-words.js'));
    const kinds = ['rate', 'quota', 'credit', 'refused', 'cannot_reach_model'];
    const draw = () => window.KeyPoolCard.build({ reasons: kinds.concat(['no_answer', 'unknown']).map((k) => (
        { key: k, kind: k, back_at: null })) }, { now: NOW }).querySelectorAll('li.kpc-key')
        .map((li) => li.querySelector('.kpc-key-reason').textContent);
    assert.deepEqual(draw(), kinds.map((k) => words.kindWords(k)).concat(['resting', 'resting']),
        'the page-only kinds (a check that did not answer, not checked yet) never rest a key in a reply');
    const was = words.KIND_WORDS.credit;
    words.KIND_WORDS.credit = 'words changed in the map';
    try {
        assert.equal(draw()[2], 'words changed in the map', 'one map: a change there is a change on the card');
    } finally {
        words.KIND_WORDS.credit = was;
    }
});

test('item 6 (minor 15): reason words -- known kinds, unknown "resting", empty "ready"', () => {
    const now = NOW;
    const card = window.KeyPoolCard.build({ reasons: [
        { key: 'A', kind: 'quota', back_at: now / 1000 + 60 },
        { key: 'B', kind: 'refused', back_at: now / 1000 + 60 },
        { key: 'C', kind: 'cannot_reach_model', back_at: null },
        { key: 'D', kind: 'brand_new_kind', back_at: now / 1000 + 60 },
        { key: 'E', kind: '', back_at: null },
        { key: 'F', kind: '', back_at: now / 1000 + 60 },
        { key: 'G', kind: 'not_key_specific' },
        { key: '', kind: 'rate', back_at: now / 1000 - 5 },
    ] }, { now });
    const rows = card.querySelectorAll('li.kpc-key').map((li) => [
        li.querySelector('.kpc-key-name').textContent,
        li.querySelector('.kpc-key-reason').textContent,
        li.querySelector('.kpc-key-back') ? li.querySelector('.kpc-key-back').textContent : null,
    ]);
    assert.deepEqual(rows.map((r) => r.slice(0, 2)), [
        ['A', 'over its usage limit'], ['B', 'turned down by the provider'], ['C', 'cannot use this model'],
        ['D', 'resting'], ['E', 'ready'], ['F', 'resting'], ['G', 'resting'], ['Unnamed key', 'rate-limited'],
    ]);
    assert.equal(rows[2][2], null, 'no back_at: nothing after the reason');
    assert.equal(rows[4][2], null);
    assert.equal(rows[7][2], 'back now', 'a back_at in the past reads "back now"');
});

test('item 6: times -- tomorrow, later days, and the zone named only when the clocks differ', () => {
    const local = new Date(NOW);
    const pad = (n) => (n < 10 ? '0' : '') + n;
    const first = NOW / 1000 + 600;
    const firstLocal = new Date(first * 1000);
    const hh = pad(firstLocal.getHours()) + ':' + pad(firstLocal.getMinutes());
    const same = window.KeyPoolCard.model({ message: 'tried again at ' + hh + '.', first_back_at: first,
        reasons: [{ key: 'K', kind: 'rate', back_at: first }] }, { now: NOW });
    assert.equal(same.rows[0].back, 'back at ' + hh, 'same clock: no zone named');
    const otherHour = pad((firstLocal.getHours() + 5) % 24) + ':' + pad(firstLocal.getMinutes());
    const differs = window.KeyPoolCard.model({ message: 'tried again at ' + otherHour + '.', first_back_at: first,
        reasons: [{ key: 'K', kind: 'rate', back_at: first }] }, { now: NOW });
    assert.ok(differs.rows[0].back.startsWith('back at ' + hh + ' '), 'another clock: this browser\'s zone is named');
    assert.ok(differs.rows[0].back.length > ('back at ' + hh).length);
    const noTime = window.KeyPoolCard.model({ message: 'no time here', first_back_at: first,
        reasons: [{ key: 'K', kind: 'rate', back_at: first }] }, { now: NOW });
    assert.equal(noTime.rows[0].back, 'back at ' + hh, 'no server time to compare: no zone');
    const startOfTomorrow = new Date(local.getFullYear(), local.getMonth(), local.getDate() + 1, 9, 0).getTime() / 1000;
    const m2 = window.KeyPoolCard.model({ reasons: [
        { key: 'T', kind: 'quota', back_at: startOfTomorrow },
        { key: 'L', kind: 'quota', back_at: new Date(local.getFullYear(), local.getMonth(), local.getDate() + 4, 9, 0).getTime() / 1000 },
    ] }, { now: NOW });
    assert.equal(m2.rows[0].back, 'back tomorrow at 09:00');
    assert.match(m2.rows[1].back, /^back on .+ at 09:00$/);
});

test('item 6: an empty reasons list still shows the message; many keys are capped', () => {
    const empty = window.KeyPoolCard.build({ message: 'Work has no keys to use. Add a key to Work in Settings.', reasons: [] }, { now: NOW });
    assert.equal(empty.querySelector('.kpc-body').textContent, 'Work has no keys to use. Add a key to Work in Settings.');
    assert.equal(empty.querySelector('ul'), null, 'no empty list');
    const many = [];
    for (let i = 1; i <= 15; i++) many.push({ key: 'Key ' + i, kind: 'rate', back_at: NOW / 1000 + i * 60 });
    const big = window.KeyPoolCard.build({ message: 'm', reasons: many }, { now: NOW });
    const rows = big.querySelectorAll('li.kpc-key');
    assert.equal(rows.length, 13, '12 rows and one "more" row');
    assert.equal(rows[12].textContent, 'and 3 more keys');
    const one = [];
    for (let i = 1; i <= 13; i++) one.push({ key: 'K' + i, kind: 'rate' });
    assert.equal(window.KeyPoolCard.build({ reasons: one }).querySelectorAll('li.kpc-key')[12].textContent, 'and 1 more key');
    const garbage = window.KeyPoolCard.build({ reasons: 'nope', message: 42, first_back_at: 'x' });
    assert.equal(garbage.querySelector('.kpc-body').textContent, 'Every key in this pool is resting.');
    assert.equal(garbage.querySelector('.kpc-first'), null);
});

test('item 6 (fold 7): a key named like markup is text on the live path and the history path', async () => {
    const m = await mods();
    const evil = '<img src=x onerror=alert(1)>';
    const part = { type: 'key_pool_paused', message: evil, pool_name: evil,
                   reasons: [{ key: evil, kind: evil, back_at: null }] };
    const live = window.KeyPoolCard.build(part, { now: NOW });
    assert.equal(live.querySelectorAll('img').length, 0);
    assert.equal(live.querySelector('.kpc-key-name').textContent, evil);
    const html = window.SequentialRenderer.render([part], 'm9');
    assert.equal(html.includes('<img'), false, 'history HTML carries no live tag');
    assert.ok(html.includes('&lt;img src=x onerror=alert(1)&gt;'));
    const holder = doc.createElement('div');
    holder.innerHTML = html;
    assert.equal(holder.querySelectorAll('img').length, 0);
    assert.equal(holder.querySelector('.kpc-key-name').textContent, evil);
    // the live path through the real stream as well
    const r = await liveReply();
    r.send('pool_paused', part);
    assert.equal(r.content.querySelectorAll('img').length, 0);
    assert.equal(r.content.querySelector('.kpc-body').textContent, evil);
});

test('item 6: no key value is ever on the card -- only what the rows name', () => {
    const html = window.KeyPoolCard.html({ message: 'm', reasons: [{ key: 'Key 1', kind: 'rate', back_at: null,
        value: 'sk-live-123', api_key: 'sk-live-456', id: 'member-9' }] });
    assert.equal(/sk-live/.test(html), false);
    // keypool-c2b moved this pin on purpose: the member id (never a key value) is the key choice's value
    assert.equal((html.match(/member-9/g) || []).length, 1);
    assert.match(html, /<option value="member-9">Key 1<\/option>/);
});

test('item 6: a pause in the stream draws the card in the reply, after its kept text', async () => {
    const r = await liveReply();
    r.send('text_delta', { text: 'Kept text.' });
    r.send('pool_paused', PAUSED);
    const cards = r.content.querySelectorAll('[data-key-pool-card]');
    assert.equal(cards.length, 1);
    assert.match(shown(r), /^Kept text\.This reply is paused/);
    r.send('pool_paused', Object.assign({}, PAUSED, { message: 'paused again' }));
    const again = r.content.querySelectorAll('[data-key-pool-card]');
    assert.equal(again.length, 1, 'one card per reply: the new one');
    assert.equal(again[0].querySelector('.kpc-body').textContent, 'paused again');
});

test('item 6: history draws a saved card through renderer.js, only the last card of a reply', async () => {
    const m = await mods();
    const html = window.SequentialRenderer.render([
        { type: 'text', text: 'kept' },
        Object.assign({ type: 'key_pool_paused' }, PAUSED, { message: 'old card' }),
        { type: 'text', text: 'more' },
        Object.assign({ type: 'key_pool_paused' }, PAUSED, { message: 'new card' }),
    ], 'm2');
    assert.equal((html.match(/data-key-pool-card/g) || []).length, 1);
    assert.ok(html.includes('new card'));
    assert.equal(html.includes('old card'), false);
});

test('item 6 (fold 5): the stopped card is drawn from the saved entry after a Stop', async () => {
    const m = await mods();
    const saved = { type: 'key_pool_paused', pool_id: 'p1', pool_name: 'Work', stopped_by_you: true,
        message: 'You stopped this reply while every key in Work was resting. The first one is back at 20:14.',
        reasons: PAUSED.reasons, first_back_at: PAUSED.first_back_at, next_try_s: 4, waiting_message: 'w' };
    const holder = doc.createElement('div');
    holder.innerHTML = window.SequentialRenderer.render([saved], 'm3');
    assert.equal(holder.querySelector('.kpc-title').textContent, 'You stopped this reply');
    // keypool-c2b item 7: the poller's real redraw is driven in "item 7 (c2b)" below
    // (the regex over its source is gone); the Stop's own redraw call stays pinned:
    assert.match(read('js', 'app.js'), /function _stopReconcile\(\)[\s\S]*?pollHistory\(true\)/);
});

// ============================================================== an ordinary reply

test('an ordinary reply (no pool events) renders exactly as before', async () => {
    const m = await mods();
    const parts = [{ type: 'thought', text: 'mulling', duration: 2 }, { type: 'text', text: 'Hello **there**' },
        { type: 'progress', text: 'Reading files' }, { type: 'text', text: 'Done.' }, { type: 'mystery', text: 'x' }];
    const out = window.SequentialRenderer.render(parts, 'm7');
    // sha256 of the same render by renderer.js before keypool-c2a (same formatAIResponseSafe stub)
    assert.equal(crypto.createHash('sha256').update(out).digest('hex'),
        '199d783d5c1db27cc6f1c18fb617718204c4d519ca6319ff5b76903aba3ea192');
    // live: the first checkpoint leaves the bubble untouched, and no line is drawn
    const r = await liveReply();
    assert.equal(r.content.innerHTML, '<div class="sr-segment"></div><div class="streaming-meta"></div>');
    r.send('text_delta', { text: 'Plain answer.' });
    r.send('turn_complete', {});
    assert.equal(r.content.querySelectorAll('[data-keypool-line], [data-key-pool-card]').length, 0);
});

// ============================================================== the done-test drive

test('done-test: wait -> rotate -> continue -> pause draws the line, the note, the marker and the card; a reload draws the same card', async (t) => {
    t.mock.timers.enable({ apis: ['setInterval', 'Date'], now: NOW });
    const m = await mods();
    const r = await liveReply();
    r.send('key_waiting', { pool_name: 'Work', next_try_s: 2, message: 'Every key in Work is resting.' });
    assert.equal(keypoolLines(r, 'waiting').length, 1, 'the waiting line');
    r.send('text_delta', { text: 'The first key wrote this' });
    assert.equal(keypoolLines(r, 'waiting').length, 0);
    r.send('key_rotated', { from_key: 'Key 1', to_key: 'Key 2', reason: 'rate',
        message: 'Key 1 hit its rate limit, so this reply goes on with Key 2.' });
    r.send('stream_continued', { attempt: 2, kept_chars: 24, dropped_thinking: false,
        message: 'Another key carries the reply on from where it was cut.' });
    r.send('text_delta', { text: ' and the second key went on.' });
    r.send('pool_paused', PAUSED);
    r.send('turn_saved', { turn_id: 1, chat: 'c', msg_id: 'm5' });   // keypool-c2b: the entry id
    // BEFORE the end: the note, the marker and the card are in the reply
    assert.equal(keypoolLines(r, 'rotated').length, 1, 'the note');
    assert.equal(r.content.querySelectorAll('.kpc-seam').length, 1, 'the marker');
    const liveCard = r.content.querySelector('[data-key-pool-card]');
    assert.ok(liveCard, 'the card');
    assert.match(shown(r), /The first key wrote this.*continued and the second key went on\.This reply is paused/s);
    r.send('turn_complete', {});
    r.kp.teardown(r.st);
    // AFTER: the saved reply (one message, the card its last part) draws the same card
    const saved = [{ type: 'text', text: 'The first key wrote this and the second key went on.' },
                   Object.assign({ type: 'key_pool_paused' }, PAUSED, { stopped_by_you: false })];
    const holder = doc.createElement('div');
    // keypool-c2b: the history redraw passes the entry (its id and agent), as the poller does
    holder.innerHTML = window.SequentialRenderer.render(saved, 'm5', { id: 'm5', agent_id: 'a' });
    assert.equal(canon(holder.querySelector('[data-key-pool-card]')), canon(liveCard));
    assert.equal(liveCard.getAttribute('data-entry-id'), 'm5');
    assert.equal(holder.querySelectorAll('.kpc-seam, [data-keypool-line]').length, 0,
        'a reload shows one message: no seam, no note (the server saves none)');
});

// ============================================================== wiring, size and stylesheet

test('the stream controller wires checkpoint, the wrapper, the callbacks and teardown', () => {
    const src = read('js', 'features', 'streaming', 'stream-controller.js');
    assert.match(src, /keyPoolHandlers\s*\n?\s*\} from '\.\/handlers\/index\.js';/);
    assert.match(src, /new StreamState\([\s\S]*?\}\);[\s\S]{0,300}keyPoolHandlers\.checkpoint\(streamState\);/,
        'the first checkpoint right after the stream state');
    assert.match(src, /keyPoolHandlers\.clearWaitingOnEvents\(streamState, \{/);
    assert.match(src, /toolResultHandler\(streamState, event\);\s*keyPoolHandlers\.checkpoint\(streamState\);/);
    assert.match(src, /\.\.\.keyPoolHandlers\.callbacks\(streamState\)/);
    assert.match(src, /finally \{[\s\S]{0,200}keyPoolHandlers\.teardown\(streamState\);/);
    assert.match(read('js', 'features', 'streaming', 'handlers', 'index.js'),
        /export \{ keyPoolHandlers \} from '\.\/key-pool\.js';/);
    const lines = src.split('\n').length;
    assert.ok(lines <= 700, 'stream-controller.js over its soft limit: ' + lines);
});

test('the done handler keeps the card through the text swap', () => {
    const src = read('js', 'features', 'streaming', 'handlers', 'session-lifecycle.js');
    assert.match(src, /const poolCards = Array\.from\(state\.contentDiv\.querySelectorAll\('\[data-key-pool-card\]'\)\);\s*\n\s*\/\/[^\n]*\n\s*state\.contentDiv\.innerHTML = ChatRenderer\.formatAIResponseSafe\(state\.fullText, 'stream-final'\);\s*\n\s*poolCards\.forEach\(card => state\.contentDiv\.appendChild\(card\)\);/);
});

test('index.html loads the card and its stylesheet once each', () => {
    const index = read('index.html');
    assert.equal((index.match(/<link rel="stylesheet" href="js\/styles\/key-pool-card\.css">/g) || []).length, 1);
    // keypool-b2b item 5: a module (it imports the word map); modules run in
    // page order, so it is defined before js/app.js starts the chat
    assert.equal((index.match(/<script type="module" src="js\/components\/key-pool-card\.js"><\/script>/g) || []).length, 1);
    assert.equal((index.match(/<script src="js\/components\/key-pool-card\.js">/g) || []).length, 0);
    assert.ok(index.indexOf('key-pool-card.js') > index.indexOf('refusal-card.js'));
    assert.ok(index.indexOf('key-pool-card.js') < index.indexOf('<script type="module" src="js/app.js">'));
});

test('fold 8: the stylesheet -- tokens only, no fixed pixel widths, 44px buttons on the phone', () => {
    const css = read('js', 'styles', 'key-pool-card.css').replace(/\/\*[\s\S]*?\*\//g, '');
    assert.equal(/#[0-9a-fA-F]{3,8}\b|rgba?\(|hsla?\(/.test(css), false, 'a hard-coded colour');
    // keypool-c2b: the visually hidden span is the one 1px box (the standard
    // screen-reader-only rule; it takes no room) -- taken out by name, nothing else
    const srOnly = /\.kpc-sr-only \{[^}]*\}/;
    assert.match(css, srOnly);
    assert.equal(/(^|[\s;{])(min-|max-)?width\s*:\s*[^;]*\d+px/m.test(css.replace(srOnly, '')), false, 'a fixed pixel width');
    assert.match(css, /\[data-shell="phone"\] \.kpc-wait-stop,\s*\[data-shell="phone"\] \.key-pool-card button \{ min-height: 44px; \}/);
    assert.match(css, /@media \(max-width: 480px\) \{\s*\.kpc-wait-stop,\s*\.key-pool-card button \{ min-height: 44px; \}/);
    for (const cls of ['.key-pool-card', '.kpc-key', '.kpc-line', '.kpc-wait', '.kpc-wait-stop', '.kpc-seam']) {
        assert.ok(css.includes(cls + ' {') || css.includes(cls + ',') || css.includes(cls + ':'), cls + ' is styled');
    }
    assert.match(css, /\.kpc-wait-stop:focus-visible/, 'a visible keyboard focus');
});

test('every new module is reachable', () => {
    // keypool-c2b moved these on purpose: the card takes the entry (history) and the identity (live)
    assert.match(read('js', 'renderer.js'), /window\.KeyPoolCard\.html\(part, \{ entry \}\)/);
    assert.match(read('js', 'features', 'history-poller.js'), /SequentialRenderer\.render\(partsForRender, msg\.id, msg\)/);
    assert.match(read('js', 'features', 'streaming', 'handlers', 'key-pool.js'),
        /window\.KeyPoolCard\.build\(ev, \{ agentId: cardAgent\(state\), model: cardModel\(state\) \}\)/);   // fix round 1
    assert.match(read('js', 'features', 'streaming', 'stream-controller.js'),
        /import \{ installContinueReply, refreshContinueCards \} from '\.\/continue-reply\.js';/);
    assert.match(read('js', 'features', 'streaming', 'stream-state.js'), /this\.keyPoolCheckpoint = /);
});

// ============================================================== keypool-c2b: Continue on the card
//
// Plan: docs/PLANS/ide-seats-in-the-loop/2026-10-28-keypool-c2b-continue-on-the-card.md
// The page is the real one: the history poller draws the chat from the
// server's saved entries (fetch answered by `server` above), the card comes
// from renderer.js with the entry, the stream controller is imported (it
// installs Continue with its own callbacks), and a Continue goes through the
// real dispatcher, client, SSE parser and handlers.

// The server's own words, handed in by tests/test_keypool_chat_ui.py (it
// imports server/routes/chat_history_writer.py and engine_rebuild_turn.py).
const SERVER_WORDS = process.env.KEYPOOL_SERVER_WORDS ? JSON.parse(process.env.KEYPOOL_SERVER_WORDS) : null;
const needsServerWords = SERVER_WORDS ? {} : { skip: 'run from tests/test_keypool_chat_ui.py (the server words)' };

let C = null;
async function cmods() {
    if (C) return C;
    await mods();
    loadClassic('js', 'ui', 'error-handler.js');
    loadClassic('js', 'components', 'refusal-card.js');
    C = {
        core: await import(modUrl('js', 'core', 'state.js')),
        controller: await import(modUrl('js', 'features', 'streaming', 'stream-controller.js')),
        cont: await import(modUrl('js', 'features', 'streaming', 'continue-reply.js')),
        poller: await import(modUrl('js', 'features', 'history-poller.js')),
        keypool: await import(modUrl('js', 'services', 'rebuild_stream_keypool.js')),
        dispatcher: await import(modUrl('js', 'services', 'engine_dispatcher.js')),
    };
    return C;
}

const IDS_CARD = Object.assign({ type: 'key_pool_paused' }, PAUSED, {
    reasons: [
        { id: 'm1', key: 'Key 1', kind: 'credit', back_at: NOW / 1000 + 3600 },
        { id: 'm2', key: 'Key 2', kind: 'rate', back_at: NOW / 1000 + 600 },
    ],
});
const ASKED = { id: 'u1', role: 'user', sender: 'User', message: 'Tell me a story' };
function pausedEntry(over, card) {
    return Object.assign({ id: 'e1', role: 'assistant', sender: 'Agent A', agent_id: 'agent-a', target: 'agent-a',
        content: [{ type: 'text', text: 'Once upon a time.' }, card || IDS_CARD], completed: true, interrupted: false,
        stop_reason: 'pool_paused' }, over || {});
}
/** The entry while the server holds it (the claim): the card set aside, not finished. */
function claimedEntry() {
    return pausedEntry({ content: [{ type: 'text', text: 'Once upon a time.' }], completed: false, paused_card: IDS_CARD });
}
function finishedEntry(more, over) {
    return pausedEntry(Object.assign({ content: [{ type: 'text', text: 'Once upon a time.' }].concat(more),
        stop_reason: 'end_turn' }, over || {}));
}
const STORY_END = [{ type: 'text', text: ' The end.' }];

async function openChat(history) {
    const c = await cmods();
    doc.body.textContent = '';
    const chat = doc.createElement('div');
    chat.id = 'chat-history';
    doc.body.appendChild(chat);
    const composer = doc.createElement('select');
    composer.id = 'target-selector';
    composer.innerHTML = '<option value="composer-agent">Composer agent</option>';
    doc.body.appendChild(composer);
    doc.dispatchEvent(new CustomEvent('DOMContentLoaded'));   // the page has loaded: Continue watches this chat
    Object.assign(c.core.state, { currentChat: 'story.json', isSending: false, isStreaming: false,
        isWaitingForAI: false, continueHold: null });
    window._hyperRelayActiveStreamState = null;
    delete window._chatActiveModels;
    window.engineMode = 'rebuild';
    Object.assign(server, { history, historyReads: 0, historyFails: false, posts: [], reply: null });
    c.poller.resetLastHistoryFingerprint();
    await c.poller.pollHistory(true);
    await settle();
    const card = () => chat.querySelector('[data-key-pool-card]');
    const ctl = (sel) => (card() ? card().querySelector(sel) : null);
    return {
        c, chat, card,
        button: () => ctl('[data-kpc-continue]'),
        choice: () => ctl('[data-kpc-key-choice]'),
        status: () => ctl('[data-kpc-status]'),
        actions: () => ctl('[data-kpc-actions]'),
        articles: () => chat.querySelectorAll('.chat-message'),
        errorCards: () => chat.querySelectorAll('.eh-error-card'),
    };
}
/** What the chat reads, frames run (the live renderer paints on a frame). */
function reads(page) { runFrames(); return page.chat.textContent.replace(/\s+/g, ' '); }

// ---------------------------------------------------------------- the done-test

test('c2b done-test: paused reply -> Continue -> new text in the same bubble -> end -> redrawn from the saved entry', async () => {
    const p = await openChat([ASKED, pausedEntry()]);
    const card = p.card();
    assert.equal(card.getAttribute('data-entry-id'), 'e1', 'history passes the entry: the card knows its reply');
    assert.equal(card.getAttribute('data-agent-id'), 'agent-a');
    assert.equal(card.hasAttribute('data-model'), false, 'history knows no model');
    assert.equal(p.actions().hidden, false, 'the last reply shows Continue');
    assert.equal(p.button().disabled, false);
    assert.equal(card.querySelector('.kpc-hint').textContent, window.KeyPoolCard.hints.continuable);
    p.choice().value = 'm2';
    const stream = gatedStream();
    server.reply = () => stream.response;
    p.button().click();                                   // the click path (a native button: Enter does the same)
    await settle();
    assert.equal(server.posts.length, 1);
    const sent = server.posts[0];
    assert.equal(sent.message, '', 'no user message');
    assert.equal(sent.continue_of, 'e1');
    assert.equal(sent.continue_key, 'm2', 'the chosen key sends its id');
    assert.equal(sent.agent_id, 'agent-a');
    assert.equal(sent.chat, 'story.json');
    assert.equal('model' in sent, false, 'a history card sends no model');
    assert.deepEqual(sent.image_attachments, []);
    // before the first event nothing changes but the button
    assert.equal(p.card(), card, 'the card stays until the stream begins');
    assert.equal(p.button().textContent, 'Continuing…');
    assert.equal(p.button().disabled, true, 'disabled after a click');
    stream.push([['text_delta', { text: ' The end.' }]]);
    await settle();
    assert.equal(p.card(), null, 'the card leaves when the stream begins');
    assert.equal(p.articles().length, 2, 'no new message: the same bubble');
    assert.match(reads(p), /Once upon a time\..*The end\./, 'the new text after the existing parts');
    const block = p.chat.querySelector('[data-kpc-continued]');
    assert.ok(block && block.closest('.chat-message').getAttribute('data-msg-id') === 'e1', 'inside the paused reply');
    server.history = [ASKED, finishedEntry(STORY_END)];
    const readsBefore = server.historyReads;
    stream.push([['turn_saved', { turn_id: 2, chat: 'story.json', msg_id: 'e1' }], ['turn_complete', {}],
        ['stream_end', {}]]);
    stream.end();
    await settle(40);
    assert.ok(server.historyReads > readsBefore, 'the end reads the saved entry');
    assert.equal(p.chat.querySelector('[data-kpc-continued]'), null, 'the bubble is redrawn from the saved entry');
    assert.equal(p.card(), null, 'the saved entry ends on no card: none is shown');
    assert.equal(p.articles().length, 2);
    assert.match(reads(p), /Once upon a time\. The end\./);
    assert.equal(p.c.core.state.isSending, false, 'the send state is released');
    assert.equal(p.c.core.state.isStreaming, false);
    assert.equal(window._hyperRelayActiveStreamState, null);
});

// ---------------------------------------------------------------- refusals in words

function refusalCases() {
    const W = SERVER_WORDS;
    const rows = Object.keys(W.refusals).map((reason) => [reason, W.status[reason], {
        error: 'continue_refused', field: 'continue_of', reason, message: W.refusals[reason] }]);
    rows.push(['key_removed', W.status.key_removed, { error: 'continue_refused', field: 'continue_key',
        reason: 'key_removed', message: 'The key you chose is no longer in Work. Choose another key, or press ' +
        'Continue to use the first key that is back.' }]);
    rows.push(['answering', 409, { error: 'turn_in_flight', field: 'continue_of', reason: 'answering',
        message: W.continue_busy }]);
    rows.push(['turn_in_flight (the send gate)', 409, { error: 'turn_in_flight', message: W.busy_message }]);
    return rows;
}

test('c2b refusals: the server sends the fourteen Continue refusals (c1g added model_changed), key_removed and the busy answer', needsServerWords, () => {
    assert.equal(Object.keys(SERVER_WORDS.refusals).length, 14, 'a new refusal: add its row (the card words it from the server)');
    assert.equal(SERVER_WORDS.status.not_found, 404);
    for (const r of Object.keys(SERVER_WORDS.status)) if (r !== 'not_found') assert.equal(SERVER_WORDS.status[r], 409, r);
});

if (SERVER_WORDS) {
    for (const [label, status, body] of refusalCases()) {
        test('c2b refusal "' + label + '": its sentence on the card, no error card, no redraw', async () => {
            const p = await openChat([ASKED, pausedEntry()]);
            p.choice().value = 'm1';
            server.reply = () => refusalResponse(status, body);
            const reads0 = server.historyReads;
            const out = await p.c.cont.startContinue(p.card());
            await settle();
            assert.equal(out, 'refused');
            assert.ok(p.card(), 'the card stays');
            assert.equal(p.errorCards().length, 0, 'no generic error card');
            assert.equal(server.historyReads, reads0, 'no end redraw');
            assert.equal(p.status().textContent, body.message, 'the server\'s sentence, word for word');
            assert.equal(p.status().getAttribute('role'), 'status');
            // The spec's own list (not the module's): a retry can get past the chat
            // answering, another Continue, a removed key (the first one back is
            // offered) and a send-gate answer with no reason; every other is final.
            const retry = ['busy', 'answering', 'key_removed', 'turn_in_flight (the send gate)'].includes(label);
            if (status === 404) {
                assert.equal(p.button(), null, 'a reply gone from the chat has no Continue');
                assert.equal(p.actions(), null);
                assert.equal(p.card().querySelector('.kpc-hint').textContent, window.KeyPoolCard.hints.plain);
            } else if (retry) {
                assert.equal(p.button().disabled, false, label + ': a retry can work, the button is back');
                assert.equal(p.button().textContent, 'Continue');
                assert.equal(p.card().hasAttribute('data-kpc-final'), false);
            } else {
                assert.equal(p.button().disabled, true, label + ': this reply cannot go on');
                assert.ok(p.card().hasAttribute('data-kpc-final'));
                assert.equal(await p.c.cont.startContinue(p.card()), false, 'a final refusal is not sent again');
                assert.equal(server.posts.length, 1);
            }
            if (body.reason === 'key_removed') {
                const left = p.choice().querySelectorAll('option').map((o) => o.value);
                assert.deepEqual(left, ['', 'm2'], 'the removed key leaves the choice');
                assert.equal(p.choice().value, '', '"First key back", as the sentence offers');
            }
        });
    }
}

test('c2b refusal with no words (a server fault) shows the one generic sentence and may be retried', async () => {
    const p = await openChat([ASKED, pausedEntry()]);
    server.reply = () => new Response('<html>Internal error</html>', { status: 500 });
    assert.equal(await p.c.cont.startContinue(p.card()), 'refused');
    assert.equal(p.status().textContent,
        'This reply could not be continued just now. Press Continue to try again, or send your message again.');
    assert.equal(p.status().textContent.includes('Internal'), false, 'no raw server text on the card');
    assert.equal(p.button().disabled, false);
    server.reply = () => refusalResponse(409, { error: 'continue_refused', reason: 'busy', message: '   ' });
    await p.c.cont.startContinue(p.card());
    assert.match(p.status().textContent, /^This reply could not be continued just now/, 'blank words read as none');
});

test('oneengine: a page still saying "stable" Continues on the new engine (one engine, no refusal)', async () => {
    const p = await openChat([ASKED, pausedEntry()]);
    window.engineMode = 'stable';
    try {
        server.reply = () => sseResponse([['text_delta', { text: 'x' }]]);
        await p.c.cont.startContinue(p.card());
        await settle();
        assert.equal(server.posts.length, 1, 'sent once, to /api/engine-rebuild/chat');
        assert.equal(server.posts[0].continue_of, 'e1');
        assert.equal(server.posts[0].engine_mode, 'rebuild');
        assert.equal('CONTINUE_NEEDS_REBUILD' in p.c.dispatcher, false, 'the old refusal is gone');
    } finally {
        window.engineMode = 'rebuild';
    }
});

// ---------------------------------------------------------------- when Continue shows and works

test('c2b a card saved before the ids offers "first one back" only and sends no key', async () => {
    const old = Object.assign({ type: 'key_pool_paused' }, PAUSED);   // c2a's rows: no id
    const p = await openChat([ASKED, pausedEntry({}, old)]);
    assert.equal(p.choice(), null, 'no key choice');
    assert.equal(p.button().disabled, false);
    server.reply = () => sseResponse([['text_delta', { text: 'x' }]]);
    server.history = [ASKED, finishedEntry([{ type: 'text', text: 'x' }])];
    await p.c.cont.startContinue(p.card());
    assert.equal('continue_key' in server.posts[0], false);
    // and a card naming ids offers each by name, never by key value
    const html = window.KeyPoolCard.html(IDS_CARD, { now: NOW });
    const holder = doc.createElement('div');
    holder.innerHTML = html;
    assert.deepEqual(holder.querySelectorAll('option').map((o) => [o.value, o.textContent]),
        [['', 'First key back'], ['m1', 'Key 1'], ['m2', 'Key 2']]);
    assert.equal(holder.querySelector('label.kpc-choice select'), holder.querySelector('select'), 'the select is labelled');
});

test('c2b Continue shows on the last reply only; a newer message (this device or chat sync) hides an older card', async () => {
    const p = await openChat([ASKED, pausedEntry(), { id: 'u2', role: 'user', sender: 'User', message: 'later' }]);
    assert.equal(p.actions().hidden, true, 'not the last message: no Continue');
    assert.equal(p.button().disabled, true);
    assert.equal(p.card().querySelector('.kpc-hint').textContent, window.KeyPoolCard.hints.plain);
    assert.equal(await p.c.cont.startContinue(p.card()), false);
    assert.equal(server.posts.length, 0);
    for (const cls of ['chat-message user-msg', 'chat-message ai-msg chatsync-stream']) {
        const q = await openChat([ASKED, pausedEntry()]);
        assert.equal(q.button().disabled, false);
        const newer = doc.createElement('div');
        newer.className = cls;
        q.chat.appendChild(newer);
        await settle();
        assert.equal(q.actions().hidden, true, cls + ': the older card hides Continue');
        assert.equal(q.button().disabled, true);
        newer.remove();                                    // the newer message left (a revert): it is the last again
        await settle();
        assert.equal(q.button().disabled, false);
    }
});

test('c2b Continue is disabled while anything sends, and only one Continue runs', async () => {
    const p = await openChat([ASKED, pausedEntry()]);
    p.c.core.state.isSending = true;
    p.c.cont.refreshContinueCards();
    assert.equal(p.button().disabled, true, 'a send in this page');
    assert.equal(await p.c.cont.startContinue(p.card()), false);
    p.c.core.state.isSending = false;
    window._hyperRelayActiveStreamState = {};
    p.c.cont.refreshContinueCards();
    assert.equal(p.button().disabled, true, 'a stream in this page');
    window._hyperRelayActiveStreamState = null;
    p.c.cont.refreshContinueCards();
    assert.equal(p.button().disabled, false);
    const stream = gatedStream();
    server.reply = () => stream.response;
    const first = p.c.cont.startContinue(p.card());
    await settle();
    assert.equal(await p.c.cont.startContinue(p.card()), false, 'a second press while one runs does nothing');
    assert.equal(server.posts.length, 1);
    server.history = [ASKED, finishedEntry(STORY_END)];
    stream.push([['text_delta', { text: ' The end.' }]]);
    stream.end();
    assert.equal(await first, 'ended');
});

test('c2b a live card is not continuable until turn_saved names its entry; then it is', async () => {
    const r = await liveReply();
    r.kp.recordModel(r.st, 'a', 'model-live');
    r.send('pool_paused', IDS_CARD);
    const card = r.content.querySelector('[data-key-pool-card]');
    assert.equal(card.getAttribute('data-agent-id'), 'a', 'the agent the paused send went to');
    assert.equal(card.getAttribute('data-model'), 'model-live', 'the model the paused send used');
    assert.equal(card.hasAttribute('data-entry-id'), false);
    r.send('turn_saved', { turn_id: 1, chat: 'story.json', msg_id: 'e7' });
    assert.equal(card.getAttribute('data-entry-id'), 'e7', 'turn_saved msg_id is the saved entry\'s id');
    r.send('turn_saved', { turn_id: 1, msg_id: 42 });
    assert.equal(card.getAttribute('data-entry-id'), 'e7', 'a junk id changes nothing');
    r.kp.teardown(r.st);
});

/** A live card in the chat as the send path leaves it: the stream's bubble, the card last. */
async function liveCardChat(model, agent) {
    const p = await openChat([ASKED]);
    const article = doc.createElement('article');
    article.className = 'chat-turn chat-message ai-msg';
    const body = doc.createElement('div');
    body.className = 'msg-body';
    article.appendChild(body);
    p.chat.appendChild(article);
    const st = new M.state.StreamState({ activeBubbleId: 'b1', contentDiv: body, activeAgentId: agent,
        activeAgentName: agent, bubbles: [], fullText: '', rawFullText: '', activeTools: {}, streamRenderer: null });
    M.handlers.keyPoolHandlers.recordModel(st, agent, model);
    M.handlers.keyPoolHandlers.onKeyPool(st, 'pool_paused', IDS_CARD);
    await settle();
    return { p, st, body };
}

test('c2b minor 7: a live card whose turn_saved never came gets its id from the next history redraw', async () => {
    const { p } = await liveCardChat('model-live', 'agent-a');
    assert.equal(p.button().disabled, true, 'no entry id yet: Continue waits');
    server.history = [ASKED, pausedEntry()];
    await p.c.poller.pollHistory(true);
    await settle();
    assert.equal(p.card().getAttribute('data-entry-id'), 'e1');
    assert.equal(p.button().disabled, false);
});

test('c2b the model: a live card sends the model it paused on; a history card sends none, override or not', async () => {
    const { p } = await liveCardChat('model-live', 'agent-a');
    p.card().setAttribute('data-entry-id', 'e1');
    window._chatActiveModels = { 'story.json': { 'agent-a': 'override-model' } };
    server.reply = () => sseResponse([['text_delta', { text: 'x' }]]);
    server.history = [ASKED, finishedEntry([{ type: 'text', text: 'x' }])];
    await p.c.cont.startContinue(p.card());
    assert.equal(server.posts[0].model, 'model-live', 'not the later per-chat override');
    const h = await openChat([ASKED, pausedEntry()]);
    window._chatActiveModels = { 'story.json': { 'agent-a': 'override-model' } };
    server.reply = () => sseResponse([['text_delta', { text: 'x' }]]);
    server.history = [ASKED, finishedEntry([{ type: 'text', text: 'x' }])];
    await h.c.cont.startContinue(h.card());
    assert.equal('model' in server.posts[0], false, 'history: the server uses the agent\'s own model');
    // the one helper both read: an ordinary send still takes the override
    assert.equal(h.c.keypool.chatModelOverride({ chat: 'story.json', agent_id: 'agent-a' }), 'override-model');
    assert.equal(h.c.keypool.chatModelOverride({ chat: 'story.json', agent_id: 'agent-a', continue_of: 'e1' }), undefined);
    assert.equal(h.c.keypool.chatModelOverride({ chat: 'other.json', agent_id: 'agent-a' }), undefined);
    delete window._chatActiveModels;
    assert.equal(h.c.keypool.chatModelOverride({ chat: 'story.json', agent_id: 'agent-a' }), undefined);
    assert.match(read('js', 'features', 'streaming', 'stream-controller.js'),
        /keyPoolHandlers\.recordModel\(streamState, target, chatModelOverride\(\{ chat: state\.currentChat, agent_id: target \}\)\);/,
        'the send path records the model it sent on its stream state');
});

test('c2b the agent: the card\'s agent is sent, never the composer\'s; an entry with none falls back to the composer', async () => {
    const p = await openChat([ASKED, pausedEntry()]);
    assert.equal(doc.getElementById('target-selector').value, 'composer-agent', 'the composer is on another agent');
    server.reply = () => sseResponse([['text_delta', { text: 'x' }]]);
    server.history = [ASKED, finishedEntry([{ type: 'text', text: 'x' }])];
    await p.c.cont.startContinue(p.card());
    assert.equal(server.posts[0].agent_id, 'agent-a');
    const legacy = await openChat([ASKED, pausedEntry({ agent_id: undefined, target: undefined })]);
    assert.equal(legacy.card().hasAttribute('data-agent-id'), false);
    server.reply = () => sseResponse([['text_delta', { text: 'x' }]]);
    await legacy.c.cont.startContinue(legacy.card());
    assert.equal(server.posts[0].agent_id, 'composer-agent');
});

// ---------------------------------------------------------------- the card's life

test('c2b a Continue that pauses again shows only the new card, which can be continued again', async () => {
    const p = await openChat([ASKED, pausedEntry()]);
    const again = Object.assign({}, IDS_CARD, { message: 'Paused again: every key in Work is resting.' });
    server.reply = () => sseResponse([['text_delta', { text: ' More.' }], ['pool_paused', again],
        ['turn_saved', { turn_id: 2, chat: 'story.json', msg_id: 'e1' }], ['turn_complete', {}]]);
    let midway = null;
    const orig = server.reply;
    server.reply = (b) => { midway = () => p.chat.querySelectorAll('[data-key-pool-card]').length; return orig(b); };
    server.history = [ASKED, pausedEntry({ content: [{ type: 'text', text: 'Once upon a time.' },
        { type: 'text', text: ' More.' }, Object.assign({ type: 'key_pool_paused' }, again)] })];
    assert.equal(await p.c.cont.startContinue(p.card()), 'ended');
    assert.ok(midway);
    const cards = p.chat.querySelectorAll('[data-key-pool-card]');
    assert.equal(cards.length, 1, 'one card: the new one');
    assert.equal(cards[0].querySelector('.kpc-body').textContent, again.message);
    assert.equal(cards[0].getAttribute('data-entry-id'), 'e1');
    assert.equal(p.button().disabled, false, 'and it can be continued again');
});

test('c2b a live re-pause inside a Continue keeps the agent and the model on the new card', async () => {
    const { p } = await liveCardChat('model-live', 'agent-a');
    p.card().setAttribute('data-entry-id', 'e1');
    const stream = gatedStream();
    server.reply = () => stream.response;
    const run = p.c.cont.startContinue(p.card());
    await settle();
    stream.push([['text_delta', { text: ' More.' }], ['pool_paused', IDS_CARD]]);
    await settle();
    const live = p.chat.querySelectorAll('[data-key-pool-card]');
    assert.equal(live.length, 1);
    assert.equal(live[0].getAttribute('data-agent-id'), 'agent-a');
    assert.equal(live[0].getAttribute('data-model'), 'model-live');
    server.history = [ASKED, pausedEntry()];
    stream.end();
    await run;
});

test('c2b a network failure mid-Continue: the error card without Retry, then the card back from the saved entry', async () => {
    const p = await openChat([ASKED, pausedEntry()]);
    const stream = gatedStream();
    server.reply = () => stream.response;
    const run = p.c.cont.startContinue(p.card());
    await settle();
    stream.push([['text_delta', { text: ' half' }]]);
    await settle();
    server.history = [ASKED, pausedEntry()];          // the server put the card back
    let mid = null;
    const realFetch = global.fetch;
    global.fetch = async (u, i) => {
        if (String(u).startsWith('/api/history') && !mid) mid = { errors: p.errorCards().length, retry: p.chat.querySelectorAll('.eh-retry-btn').length };
        return realFetch(u, i);
    };
    stream.fail();
    assert.equal(await run, 'failed');
    global.fetch = realFetch;
    assert.equal(mid.errors, 1, 'the error card showed');
    assert.equal(mid.retry, 0, 'no Retry: a retry would not be a Continue');
    assert.ok(p.card(), 'the saved entry ends on the card: it is back');
    assert.equal(p.button().disabled, false);
});

test('c2b a request that never reached the server: the error card, then the card from the saved entry', async () => {
    const p = await openChat([ASKED, pausedEntry()]);
    server.reply = () => { throw new TypeError('Failed to fetch'); };
    assert.equal(await p.c.cont.startContinue(p.card()), 'failed');
    assert.ok(p.card());
    assert.equal(p.status().textContent, '', 'not a refusal: no sentence on the card');
    assert.equal(p.button().disabled, false);
});

test('c2b Stop after new text: the text stays, no card (the server saved no card)', async () => {
    const p = await openChat([ASKED, pausedEntry()]);
    server.reply = () => sseResponse([['text_delta', { text: ' Half a sto' }]]);
    server.history = [ASKED, finishedEntry([{ type: 'text', text: ' Half a sto' }],
        { completed: false, interrupted: true, stop_reason: undefined })];
    assert.equal(await p.c.cont.startContinue(p.card()), 'ended');
    assert.equal(p.card(), null, 'the page never puts a card back on its own');
    assert.match(reads(p), /Once upon a time\. Half a sto/);
});

test('c2b a provider error mid-Continue: the error card, and the card the server restored after it', async () => {
    const p = await openChat([ASKED, pausedEntry()]);
    const stream = gatedStream();
    server.reply = () => stream.response;
    const run = p.c.cont.startContinue(p.card());
    await settle();
    stream.push([['text_delta', { text: ' half' }], ['turn_error', { message: 'The provider failed.' }]]);
    await settle();
    assert.equal(p.errorCards().length, 1, 'the error card');
    const block = p.chat.querySelector('[data-kpc-continued]');
    assert.ok(block.contains(p.errorCards()[0]), 'after the new part, inside the reply');
    assert.match(reads(p), /Once upon a time\./, 'the reply\'s earlier parts stay');
    server.history = [ASKED, pausedEntry({ content: [{ type: 'text', text: 'Once upon a time.' },
        { type: 'text', text: ' half' }, IDS_CARD] })];
    stream.end();
    assert.equal(await run, 'failed');
    assert.ok(p.card(), 'the restored card');
    assert.match(reads(p), /Once upon a time\. half/);
});

test('c2b the provider declines mid-Continue: its card without "Try another model"; the earlier parts stay', async () => {
    const p = await openChat([ASKED, pausedEntry()]);
    const stream = gatedStream();
    server.reply = () => stream.response;
    const run = p.c.cont.startContinue(p.card());
    await settle();
    stream.push([['text_delta', { text: ' half' }], ['model_refusal', { message: 'The model declined.' }]]);
    await settle();
    assert.ok(p.chat.querySelector('.refusal-card'), 'the decline card');
    assert.equal(p.chat.querySelectorAll('[data-refusal-try], [data-refusal-picker]').length, 0,
        'no "Try another model": it would not be a Continue');
    assert.match(reads(p), /Once upon a time\./);
    assert.equal(reads(p).includes(' half'), false, 'the half answer of the declined step leaves');
    server.history = [ASKED, finishedEntry([])];
    stream.end();
    await run;
});

test('c2b stopped during the key wait: the stopped card, its title and hint, from the saved entry', async (t) => {
    t.mock.timers.enable({ apis: ['setInterval'] });
    const p = await openChat([ASKED, pausedEntry()]);
    const stopped = Object.assign({}, IDS_CARD, { stopped_by_you: true,
        message: 'You stopped this reply while every key in Work was resting. The first one is back at 20:14.' });
    server.reply = () => sseResponse([['key_waiting', { next_try_s: 30, message: 'resting' }],
        ['pool_paused', stopped]]);
    server.history = [ASKED, pausedEntry({}, Object.assign({ type: 'key_pool_paused' }, stopped))];
    await p.c.cont.startContinue(p.card());
    assert.equal(p.card().querySelector('.kpc-title').textContent, 'You stopped this reply');
    assert.equal(p.card().querySelector('.kpc-hint').textContent, window.KeyPoolCard.hints.continuable);
    assert.equal(p.button().disabled, false, 'a stopped card can be continued');
    assert.equal(p.chat.querySelectorAll('[data-keypool-line]').length, 0, 'the waiting line left');
});

test('c2b the redraw waits for the server: an unsettled entry holds the poller, then the settled one is drawn', async (t) => {
    t.mock.timers.enable({ apis: ['setTimeout'] });
    const p = await openChat([ASKED, pausedEntry()]);
    const cont = p.c.cont;
    server.history = [ASKED, claimedEntry()];
    assert.equal(await cont.redrawFromSaved('story.json', 'e1'), 'held');
    assert.equal(p.c.core.state.continueHold, 'story.json');
    const before = server.historyReads;
    await p.c.poller.pollHistory();                    // the poller's own tick: held
    assert.equal(server.historyReads, before, 'no redraw of an unsettled reply');
    assert.ok(p.card(), 'the bubble keeps what it shows');
    assert.equal(p.button().disabled, true, 'no Continue while the server holds the reply');
    server.history = [ASKED, finishedEntry(STORY_END)];
    t.mock.timers.tick(cont.SETTLE_MS);
    await settle(40);
    assert.equal(p.c.core.state.continueHold, null, 'released');
    assert.equal(p.card(), null, 'the settled entry, drawn');
    assert.match(reads(p), /The end\./);
    // bounded: after SETTLE_TRIES the chat is drawn as saved
    server.history = [ASKED, claimedEntry()];
    assert.equal(await cont.redrawFromSaved('story.json', 'e1', cont.SETTLE_TRIES), 'drawn');
    assert.equal(p.c.core.state.continueHold, null);
    // a chat switch, or no answer: the hold is released, nothing is drawn here
    p.c.core.state.continueHold = 'story.json';
    p.c.core.state.currentChat = 'other.json';
    assert.equal(await cont.redrawFromSaved('story.json', 'e1'), 'left');
    assert.equal(p.c.core.state.continueHold, null);
    p.c.core.state.currentChat = 'story.json';
    server.historyFails = true;
    p.c.core.state.continueHold = 'story.json';
    assert.equal(await cont.redrawFromSaved('story.json', 'e1'), 'left');
    assert.equal(p.c.core.state.continueHold, null);
});

/** A new answer streaming into the chat, as an ordinary send leaves it mid-stream. */
function liveAnswer(chat) {
    const a = doc.createElement('article');
    a.className = 'chat-turn chat-message ai-msg';
    a.setAttribute('data-live-answer', '');
    a.textContent = 'A new answer, streaming.';
    chat.appendChild(a);
    return a;
}

test('c2b fix 1: the settle-wait never forces a redraw over a live answer (each send flag)', async (t) => {
    t.mock.timers.enable({ apis: ['setTimeout'] });
    for (const flag of ['isSending', 'isStreaming', 'isWaitingForAI', 'window.isWaitingForAI']) {
        const p = await openChat([ASKED, pausedEntry()]);
        const holder = flag.startsWith('window.') ? window : p.c.core.state;
        const name = flag.replace('window.', '');
        const cont = p.c.cont;
        server.history = [ASKED, claimedEntry()];
        assert.equal(await cont.redrawFromSaved('story.json', 'e1'), 'held', flag);
        // the entry settles while the person sends a new message from the composer
        server.history = [ASKED, finishedEntry(STORY_END), { id: 'u2', role: 'user', sender: 'User', message: 'Next' }];
        const answer = liveAnswer(p.chat);
        holder[name] = true;
        const before = server.historyReads;
        t.mock.timers.tick(cont.SETTLE_MS);
        await settle(40);
        assert.equal(server.historyReads, before, flag + ': no forced poll (no read at all)');
        assert.equal(answer.isConnected, true, flag + ': the answer being watched stays');
        assert.equal(p.c.core.state.continueHold, null, flag + ': the hold is dropped for the ordinary poller');
        if (holder !== window) {                           // the ordinary poller: still guarded while it streams
            await p.c.poller.pollHistory();
            assert.equal(answer.isConnected, true, flag + ': the poller\'s own guard holds');
        }
        holder[name] = false;
        await p.c.poller.pollHistory();                    // the send ended: the ordinary poller draws as saved
        await settle();
        assert.equal(answer.isConnected, false, flag + ': drawn as saved after the send');
        assert.match(reads(p), /Once upon a time\. The end\./, flag);
    }
});

test('c2b fix 1: a send that starts while the settle-wait reads the entry is not torn down', async (t) => {
    t.mock.timers.enable({ apis: ['setTimeout'] });
    const p = await openChat([ASKED, pausedEntry()]);
    server.history = [ASKED, claimedEntry()];
    assert.equal(await p.c.cont.redrawFromSaved('story.json', 'e1'), 'held');
    server.history = [ASKED, finishedEntry(STORY_END)];
    const answer = liveAnswer(p.chat);
    const realFetch = global.fetch;
    global.fetch = async (url, init) => {             // the composer sends during the read
        if (String(url).startsWith('/api/history')) p.c.core.state.isSending = true;
        return realFetch(url, init);
    };
    try {
        t.mock.timers.tick(p.c.cont.SETTLE_MS);
        await settle(40);
    } finally { global.fetch = realFetch; }
    assert.equal(answer.isConnected, true, 'the answer being watched stays');
    assert.equal(p.c.core.state.continueHold, null);
    p.c.core.state.isSending = false;
    assert.equal(await p.c.cont.redrawFromSaved('story.json', 'e1'), 'drawn', 'nothing in flight: drawn as before');
    assert.equal(answer.isConnected, false);
});

test('c2b fix 2: after a handoff the card names the agent that paused (its saved agent_id) and no foreign model', async () => {
    const p = await openChat([ASKED]);
    const first = doc.createElement('article');
    first.id = 'b1';
    first.className = 'chat-turn chat-message ai-msg';
    const body = doc.createElement('div');
    first.appendChild(body);
    p.chat.appendChild(first);
    // the send path's stream state: agent A, its per-chat model recorded for A
    const st = new M.state.StreamState({ activeBubbleId: 'b1', contentDiv: body, activeAgentId: 'agent-a',
        activeAgentName: 'Agent A', bubbles: [{ bubbleId: 'b1', agentId: 'agent-a', agentName: 'agent-a' }],
        fullText: '', rawFullText: '', activeTools: {}, streamRenderer: null });
    M.handlers.keyPoolHandlers.recordModel(st, 'agent-a', 'model-of-a');
    const { handoffHandler } = await import(modUrl('js', 'features', 'streaming', 'handlers', 'handoff.js'));
    handoffHandler(st, { to_agent: 'Agent B', slug: 'agent-b-slug', agent_id: 'agent-b' });
    assert.equal(st.activeAgentId, 'agent-b-slug', 'the handoff names the slug');
    M.handlers.keyPoolHandlers.onKeyPool(st, 'pool_paused', IDS_CARD);
    await settle();
    const card = p.card();
    assert.ok(card && st.contentDiv.contains(card), 'B\'s reply pauses in B\'s bubble');
    assert.equal(card.getAttribute('data-agent-id'), 'agent-b', 'the configured id, as the saved entry has it');
    assert.equal(card.hasAttribute('data-model'), false, 'A\'s model is never put on B\'s card');
    card.setAttribute('data-entry-id', 'e2');
    server.reply = () => sseResponse([['text_delta', { text: 'x' }]]);
    server.history = [ASKED, pausedEntry({ id: 'e2', agent_id: 'agent-b', target: 'agent-b' })];
    await p.c.cont.startContinue(card);
    assert.equal(server.posts.length, 1);
    assert.equal(server.posts[0].agent_id, 'agent-b', 'equals the saved entry\'s agent_id');
    assert.equal('model' in server.posts[0], false, 'no foreign model: the server uses B\'s own');
    // A -> B -> A: the handoff cleared the model; the bubble back on A sends none either (the safe floor)
    const st2 = new M.state.StreamState({ activeBubbleId: 'b1', contentDiv: body, activeAgentId: 'agent-a',
        activeAgentName: 'Agent A', bubbles: [{ bubbleId: 'b1', agentId: 'agent-a', agentName: 'agent-a' }],
        fullText: '', rawFullText: '', activeTools: {}, streamRenderer: null });
    M.handlers.keyPoolHandlers.recordModel(st2, 'agent-a', 'model-of-a');
    handoffHandler(st2, { to_agent: 'Agent B', slug: 'agent-b', agent_id: 'agent-b' });
    handoffHandler(st2, { to_agent: 'Agent A', slug: 'agent-a', agent_id: 'agent-a' });
    M.handlers.keyPoolHandlers.onKeyPool(st2, 'pool_paused', IDS_CARD);
    const back = st2.contentDiv.querySelector('[data-key-pool-card]');
    assert.equal(back.getAttribute('data-agent-id'), 'agent-a');
    assert.equal(back.hasAttribute('data-model'), false, 'a handoff clears the recorded model');
});

test('c2b fix 2: the model goes on the card only while the paused agent is the one it was recorded for', async () => {
    const kp = M.handlers.keyPoolHandlers;
    for (const [agent, recordedFor, expect] of [['agent-a', 'agent-a', 'model-a'], ['agent-b', 'agent-a', null],
        ['agent-a', undefined, null]]) {
        const p = await openChat([ASKED]);
        const body = doc.createElement('div');
        p.chat.appendChild(body);
        const st = new M.state.StreamState({ activeBubbleId: 'x', contentDiv: body, activeAgentId: agent,
            activeAgentName: agent, bubbles: [], fullText: '', rawFullText: '', activeTools: {}, streamRenderer: null });
        if (recordedFor) kp.recordModel(st, recordedFor, 'model-a');
        else st.keyPoolModel = 'model-a';                // a model with no agent named is never trusted
        kp.onKeyPool(st, 'pool_paused', IDS_CARD);
        const card = body.querySelector('[data-key-pool-card]');
        assert.equal(card.getAttribute('data-agent-id'), agent, 'no bubble record: the active agent');
        assert.equal(card.getAttribute('data-model'), expect, agent + ' / ' + recordedFor);
    }
});

test('c2b a forced repaint mid-Continue (chat sync, the relay hop): the bubble ends as the saved entry says', async () => {
    for (const ending of ['kept', 'removed']) {
        const p = await openChat([ASKED, pausedEntry()]);
        const stream = gatedStream();
        server.reply = () => stream.response;
        const run = p.c.cont.startContinue(p.card());
        await settle();
        stream.push([['text_delta', { text: ' half' }]]);
        await settle();
        server.history = ending === 'kept' ? [ASKED, claimedEntry()] : [ASKED];
        await p.c.poller.pollHistory(true);              // forced: skips the streaming guard
        await settle();
        assert.equal(p.articles().length, ending === 'kept' ? 2 : 1, 'drawn as saved, no duplicate');
        stream.push([['text_delta', { text: ' more' }]]);  // the stream goes on into a bubble no longer shown
        await settle();
        server.history = ending === 'kept' ? [ASKED, finishedEntry([{ type: 'text', text: ' half more' }])] : [ASKED];
        stream.end();
        assert.equal(await run, 'ended');
        assert.equal(p.articles().length, ending === 'kept' ? 2 : 1, ending);
        assert.equal(p.chat.querySelector('[data-kpc-continued]'), null);
        if (ending === 'kept') assert.match(reads(p), /Once upon a time\. half more/);
    }
});

// ---------------------------------------------------------------- item 7: the stopped card through the real redraw

test('item 7 (c2b): the stopped card is drawn by the history poller\'s own redraw after a Stop', async () => {
    const stopped = Object.assign({}, IDS_CARD, { stopped_by_you: true,
        message: 'You stopped this reply while every key in Work was resting. The first one is back at 20:14.' });
    const p = await openChat([ASKED, pausedEntry({ content: [{ type: 'text', text: 'Once upon a time.' }],
        completed: false, interrupted: true, stop_reason: undefined })]);
    assert.equal(p.card(), null);
    // the Stop saved the card: the entry gains a part, the fingerprint changes, the poller redraws
    server.history = [ASKED, pausedEntry({}, stopped)];
    await p.c.poller.pollHistory();
    await settle();
    assert.equal(p.card().querySelector('.kpc-title').textContent, 'You stopped this reply');
    assert.equal(p.card().getAttribute('data-entry-id'), 'e1');
    // negative: nothing changed -> no redraw (the same card element stays)
    const same = p.card();
    await p.c.poller.pollHistory();
    await settle();
    assert.equal(p.card(), same);
});

// ---------------------------------------------------------------- minor 8: no wrong retries on a Continue

test('c2b minor 8: an error card on a Continue has no Retry and a decline has no "Try another model"', async () => {
    const p = await openChat([ASKED, pausedEntry()]);
    const stream = gatedStream();
    server.reply = () => stream.response;
    const run = p.c.cont.startContinue(p.card());
    await settle();
    stream.push([['turn_error', { message: 'boom', code: 'provider_error', retriable: true }]]);
    await settle();
    assert.equal(p.errorCards().length, 1);
    assert.equal(p.chat.querySelectorAll('.eh-retry-btn').length, 0);
    server.history = [ASKED, pausedEntry()];
    stream.end();
    await run;
});

// ---------------------------------------------------------------- item 9: the relay hop

test('item 9 (c2b): the relay hop draws the line and the card, and its card continues the relayed agent', async () => {
    const p = await openChat([ASKED]);
    await import(modUrl('js', 'components', 'relay-orchestrator.js'));
    window.currentChat = 'story.json';
    const relayed = Object.assign({}, IDS_CARD, { message: 'Relayed: every key resting.' });
    const stream = gatedStream();
    server.reply = () => stream.response;
    window.handleRebuildHandoff(null, { target_slug: 'bee', target_agent_id: 'agent-b', source_slug: 'a' });
    await new Promise((r) => setTimeout(r, 160));
    await settle();
    assert.equal(server.posts[0].agent_id, 'agent-b');
    stream.push([['key_waiting', { next_try_s: 5, message: 'Every key in Work is resting.' }]]);
    await settle();
    assert.equal(p.chat.querySelectorAll('[data-keypool-line="waiting"]').length, 1, 'the waiting line on the hop');
    stream.push([['pool_paused', relayed], ['turn_saved', { turn_id: 2, chat: 'story.json', msg_id: 'e2' }]]);
    await settle();
    const live = p.chat.querySelector('[data-key-pool-card]');
    assert.ok(live, 'the card on the hop');
    assert.equal(p.chat.querySelectorAll('[data-keypool-line="waiting"]').length, 0);
    assert.equal(live.getAttribute('data-agent-id'), 'agent-b', 'the relayed agent');
    assert.equal(live.getAttribute('data-entry-id'), 'e2');
    server.history = [ASKED, pausedEntry({ id: 'e2', agent_id: 'agent-b', sender: 'Bee' }, Object.assign({ type: 'key_pool_paused' }, relayed))];
    stream.end();
    await settle(40);
    await p.c.poller.pollHistory(true);
    await settle();
    const card = p.card();
    assert.equal(card.getAttribute('data-agent-id'), 'agent-b');
    server.posts = [];
    server.reply = () => sseResponse([['text_delta', { text: 'x' }]]);
    server.history = [ASKED, finishedEntry([{ type: 'text', text: 'x' }], { id: 'e2', agent_id: 'agent-b' })];
    p.c.core.state.isStreaming = false;
    window._hyperRelayActiveStreamState = null;
    await p.c.cont.startContinue(card);
    assert.equal(server.posts[0].agent_id, 'agent-b', 'the Continue sends the relayed agent');
    assert.equal(server.posts[0].continue_of, 'e2');
});

// ---------------------------------------------------------------- keypool-c2c: the relay hop keeps order
// Plan: docs/PLANS/ide-seats-in-the-loop/2026-10-30-keypool-c2c-the-relay-hop-keeps-order.md
// The hop's text goes after a seam, a key-pool line or a thought, in a new segment; a rollback takes only
// the dropped attempt's text away.

const SEAM = ['stream_continued', { attempt: 2, message: 'Another key carries the reply on.' }];
const ROTATE = ['key_rotated', { message: 'Key 1 is resting, so this reply goes on with Key 2.' }];
const DROP = ['attempt_dropped', { attempt: 2, shown: true, message: 'The reply is starting again.' }];
const say = (text) => ['text_delta', { text }];
const think = (thinking) => ['thinking_delta', { thinking }];

/** A relay hop to agent-b with a stream the test feeds; order() reads the bubble top to bottom. */
async function openHop() {
    const p = await openChat([ASKED]);
    const relay = await import(modUrl('js', 'components', 'relay-orchestrator.js'));
    window.currentChat = 'story.json';
    const stream = gatedStream();
    server.reply = () => stream.response;
    window.handleRebuildHandoff(null, { target_slug: 'bee', target_agent_id: 'agent-b', source_slug: 'a' });
    await new Promise((r) => setTimeout(r, 160));
    await settle();
    assert.equal(server.posts.length, 1, 'the hop sent its request');
    const host = () => p.chat.querySelector('.handoff-stream-content');
    const order = () => host().children.map((el) => {
        if (el.classList.contains('handoff-text-content')) return 'text:' + el.textContent;
        if (el.hasAttribute('data-keypool-line')) return el.getAttribute('data-keypool-line');
        if (el.classList.contains('thought-accordion')) return 'thought';
        return el.localName + '.' + el.className;
    });
    const push = async (...events) => { stream.push(events); await settle(); };
    /** The end: onDone's own redraw (100 ms) runs before the next test opens its chat. */
    const finish = async (how) => {
        stream[how || 'end']();
        await settle(40);
        await new Promise((r) => setTimeout(r, 130));
        await settle();
    };
    return { p, relay, stream, host, order, push, finish };
}

test('keypool-c2c: two key changes in one hop -- three text segments, each after its seam', async () => {
    const h = await openHop();
    await h.push(say('One. '), ROTATE, SEAM, say('Two. '), ROTATE, SEAM, say('Three.'));
    assert.deepEqual(h.order(), ['text:One. ', 'rotated', 'seam', 'text:Two. ', 'rotated', 'seam', 'text:Three.']);
    await h.finish();
});

test('keypool-c2c: chunks with nothing between them stay one segment', async () => {
    const h = await openHop();
    await h.push(say('One'), say(' two'), say(' three.'));
    assert.deepEqual(h.order(), ['text:One two three.'], 'negative: not one segment per chunk');
    await h.push(['key_waiting', { next_try_s: 5, message: 'Every key in Work is resting.' }]);
    assert.deepEqual(h.order(), ['text:One two three.', 'waiting']);
    await h.push(say(' Four.'));
    assert.deepEqual(h.order(), ['text:One two three. Four.'], 'a wait that left the page leaves no seam');
    await h.finish();
});

test('keypool-c2c: a seam before any text -- the text goes after it, and a drop keeps the seam', async () => {
    const h = await openHop();
    await h.push(SEAM, say('First words.'));
    assert.deepEqual(h.order(), ['seam', 'text:First words.']);
    await h.push(DROP, say('Again.'));
    assert.deepEqual(h.order(), ['seam', 'dropped', 'text:Again.']);
    await h.finish();
});

test('keypool-c2c: a rollback after a seam takes only the dropped attempt\'s text; the earlier segment stays whole', async () => {
    const h = await openHop();
    await h.push(say('Kept words. '), ROTATE, SEAM, say('Dropped words.'));
    assert.deepEqual(h.order(), ['text:Kept words. ', 'rotated', 'seam', 'text:Dropped words.']);
    await h.push(DROP);
    assert.deepEqual(h.order(), ['text:Kept words. ', 'rotated', 'seam', 'dropped']);
    await h.push(say('New words.'));
    assert.deepEqual(h.order(), ['text:Kept words. ', 'rotated', 'seam', 'dropped', 'text:New words.']);
    await h.push(DROP);
    assert.deepEqual(h.order(), ['text:Kept words. ', 'rotated', 'seam', 'dropped'],
        'a second drop takes the new words and draws no second line with the same words');
    await h.finish();
});

test('keypool-c2c: a rollback right after a seam, before any new text, takes nothing', async () => {
    const h = await openHop();
    await h.push(say('Kept. '), ROTATE, SEAM, DROP);
    assert.deepEqual(h.order(), ['text:Kept. ', 'rotated', 'seam', 'dropped']);
    await h.finish();
});

test('keypool-c2c: a rollback with no seam takes the whole attempt; the next text starts after the line', async () => {
    const h = await openHop();
    await h.push(say('Gone soon.'), DROP);
    assert.deepEqual(h.order(), ['dropped']);
    await h.push(say('Second try.'));
    assert.deepEqual(h.order(), ['dropped', 'text:Second try.']);
    await h.finish();
});

test('keypool-c2c: a model call starts after a tool result -- a drop after it keeps the text shown before it', async () => {
    const h = await openHop();
    await h.push(say('A'), ['tool_result', { tool_use_id: 't1', content: 'ok' }], say('B'), DROP);
    assert.deepEqual(h.order(), ['text:A', 'dropped'], 'the hop checkpoints after a tool result, as the main stream does');
    await h.finish();
});

test('keypool-c2c: a thought between text chunks -- the later text goes after the thought', async () => {
    const h = await openHop();
    await h.push(say('Before. '), think('hm'), say('After.'));
    assert.deepEqual(h.order(), ['text:Before. ', 'thought', 'text:After.']);
    assert.match(h.host().querySelector('.thought-accordion').textContent, /hm/, 'the thought holds its words');
    await h.finish();
});

test('keypool-c2c: a drop takes the dropped attempt\'s thought too; dropped_thinking clears a cut thought', async () => {
    const h = await openHop();
    await h.push(say('Kept. '), ROTATE, SEAM, think('dropped reasoning'), say('Dropped.'), DROP);
    assert.deepEqual(h.order(), ['text:Kept. ', 'rotated', 'seam', 'dropped']);
    await h.push(think('cut reasoning'), ROTATE,
        ['stream_continued', { attempt: 3, dropped_thinking: true, message: 'Carried on.' }], say('Carried.'));
    assert.deepEqual(h.order(), ['text:Kept. ', 'rotated', 'seam', 'dropped', 'rotated', 'seam', 'text:Carried.']);
    await h.finish();
});

test('keypool-c2c: hop text is text -- markup stays words, a newline is a line break', async () => {
    const h = await openHop();
    await h.push(say('<b>bold?</b> & more\nnext line'));
    const seg = h.host().querySelector('.handoff-text-content');
    assert.equal(seg.querySelectorAll('b').length, 0, 'no element made from the words');
    assert.equal(seg.querySelectorAll('br').length, 1);
    assert.equal(seg.textContent, '<b>bold?</b> & morenext line');
    await h.push(say(''));
    assert.deepEqual(h.order(), ['text:<b>bold?</b> & morenext line'], 'an empty chunk draws nothing');
    await h.finish();
});

test('keypool-c2c: the end redraw shows the same words the hop showed, once', async () => {
    const h = await openHop();
    await h.push(say('Kept. '), ROTATE, SEAM, say('Dropped. '), DROP, say('Carried on.'));
    const live = h.host().querySelectorAll('.handoff-text-content').map((s) => s.textContent).join('');
    assert.equal(live, 'Kept. Carried on.', 'the live words are the saved words');
    server.history = [ASKED, finishedEntry([], { id: 'e2', agent_id: 'agent-b', sender: 'Bee',
        content: [{ type: 'text', text: 'Kept. Carried on.' }] })];
    await h.finish();
    await h.p.c.poller.pollHistory(true);
    await settle();
    const page = reads(h.p);
    assert.equal(page.split('Kept. Carried on.').length - 1, 1, 'the words once, no doubled text: ' + page);
    assert.doesNotMatch(page, /Dropped/);
    assert.equal(h.p.chat.querySelector('.handoff-stream-content'), null, 'the live bubble is gone');
});

for (const [label, how] of [['an error', 'fail'], ['a Stop', 'aborted']]) {
    test('keypool-c2c: ' + label + ' during a key wait on the hop tears it down; the shown words stay', async () => {
        const h = await openHop();
        const { stopController } = await import(modUrl('js', 'features', 'streaming', 'stop-controller.js'));
        await h.push(say('Shown. '), ROTATE, SEAM, ['key_waiting', { next_try_s: 9, message: 'Resting.' }]);
        const line = h.p.chat.querySelector('[data-keypool-line="waiting"]');
        assert.ok(line, 'the waiting line on the hop');
        const bubble = h.host().closest('article');
        try {
            // the page's Stop reaches the hop's own request (the one stream client)
            if (how === 'aborted') (await mods()).client.rebuildStreamClient.abort();
            await h.finish(how);
            assert.equal(h.p.chat.querySelectorAll('[data-keypool-line="waiting"]').length, 0, 'the waiting line is gone');
            assert.equal(line.isConnected, false);
            assert.equal(bubble.hasAttribute('data-live-stream'), false, 'the bubble is no longer live');
            assert.equal(bubble.querySelector('.streaming-meta'), null, 'the wave is gone');
            const left = bubble.querySelector('.handoff-stream-content').children
                .map((el) => el.getAttribute('data-keypool-line') || el.textContent);
            assert.deepEqual(left, ['Shown. ', 'rotated', 'seam'], 'the shown words and the seam stay until the redraw');
        } finally {
            stopController.clearStopped('story.json');
            stopController.releaseButton();
        }
    });
}

test('keypool-c2c: textSegments keeps the renderer contract -- a checkpoint alone seals the segment, a rollback cuts back to it', async () => {
    const m = await mods();
    doc.body.textContent = '';
    const host = doc.createElement('div');
    doc.body.appendChild(host);
    const kp = m.handlers.keyPoolHandlers;
    const st = { contentDiv: host, fullText: '', rawFullText: '', activeTools: {}, streamRenderer: null };
    st.streamRenderer = kp.textSegments(st, 'seg');
    const segs = () => host.children.map((c) => c.textContent);
    kp.checkpoint(st);
    st.streamRenderer.write('Kept.');
    kp.checkpoint(st);   // a model call starts with nothing drawn in between (a tool result on the main stream)
    st.streamRenderer.write(' Dropped.');
    assert.deepEqual(segs(), ['Kept.', ' Dropped.'], 'the checkpoint sealed the open segment');
    assert.equal(st.fullText, 'Kept. Dropped.');
    assert.equal(st.rawFullText, 'Kept. Dropped.');
    kp.onAttemptDropped(st, { shown: true, message: 'Again.' });
    assert.deepEqual(segs(), ['Kept.', 'Again.'], 'only the text after the checkpoint left');
    assert.equal(st.fullText, 'Kept.', 'the measured text is cut back with it');
    st.streamRenderer.write(' New.');
    assert.deepEqual(segs(), ['Kept.', 'Again.', ' New.']);
    st.streamRenderer.write(42);
    st.contentDiv = null;
    st.streamRenderer.write('nowhere');
    assert.deepEqual(segs(), ['Kept.', 'Again.', ' New.'], 'junk and a reply with no bubble draw nothing');
    kp.teardown(st);
});

test('keypool-c2c: the relay file keeps no key-pool TODO and stays in budget', () => {
    const relay = read('js', 'components', 'relay-orchestrator.js');
    assert.equal((relay.match(/TODO: EXTRACT[^\n]*keypool-c2b/g) || []).length, 0);
    assert.doesNotMatch(relay, /querySelector\('\.handoff-text-content'\)/, 'the hop never writes into the first segment');
    assert.ok(relay.split('\n').length <= 700, 'relay-orchestrator.js is ' + relay.split('\n').length + ' lines');
});

// ---------------------------------------------------------------- items 10, 11, 12

test('item 10 (c2b): the wait is said once per key_waiting into the polite region, never per tick', async (t) => {
    t.mock.timers.enable({ apis: ['setInterval', 'Date'], now: NOW });
    const r = await liveReply();
    r.send('key_waiting', { next_try_s: 9, message: 'Every key in Work is resting.' });
    const line = keypoolLines(r, 'waiting')[0];
    const region = line.querySelector('[role="status"]');
    const said = region.querySelector('.kpc-sr-only');
    assert.ok(said, 'a visually hidden span in the live region');
    assert.equal(said.textContent, 'Every key in Work is resting.');
    const heard = () => region.childNodes.filter((n) => n.nodeType === 1 && n.getAttribute('aria-hidden') !== 'true')
        .map((n) => n.textContent).join('|');
    const once = heard();
    t.mock.timers.tick(3000);
    assert.equal(heard(), once, 'the ticks change only the aria-hidden count');
    r.send('key_waiting', { next_try_s: 9, message: 'Still resting.' });
    assert.equal(said.textContent, 'Still resting.', 'a new event is said');
    r.send('key_waiting', { next_try_s: 9 });
    assert.equal(said.textContent, '', 'no sentence: nothing is said');
    r.kp.teardown(r.st);
});

for (const [label, ack] of [['throws', 'throw'], ['rejects', 'reject'], ['answers false', false],
    ['answers not ok', { ok: false }]]) {
    test('item 11 (c2b): the Stop comes back when its request ' + label, async (t) => {
        t.mock.timers.enable({ apis: ['setInterval'] });
        const r = await liveReply();
        r.send('key_waiting', { next_try_s: 9 });
        window.stopGeneration = () => {
            if (ack === 'throw') throw new Error('no server');
            if (ack === 'reject') return Promise.reject(new Error('no server'));
            return Promise.resolve(ack);
        };
        const btn = keypoolLines(r, 'waiting')[0].querySelector('[data-keypool-stop]');
        btn.click();
        await settle();
        assert.equal(btn.disabled, false);
        assert.equal(btn.textContent, 'Stop');
        delete window.stopGeneration;
        r.kp.teardown(r.st);
    });
}

test('item 11 (c2b): an ok Stop stays "Stopping…" until the wait goes on, then it is a live Stop again', async (t) => {
    t.mock.timers.enable({ apis: ['setInterval'] });
    const r = await liveReply();
    r.send('key_waiting', { next_try_s: 9 });
    window.stopGeneration = () => Promise.resolve({ ok: true });
    const btn = keypoolLines(r, 'waiting')[0].querySelector('[data-keypool-stop]');
    btn.click();
    await settle();
    assert.equal(btn.disabled, true, 'a Stop that took stays down');
    assert.equal(btn.textContent, 'Stopping…');
    r.send('key_waiting', { next_try_s: 4 });
    assert.equal(btn.disabled, false, 'the wait went on: the Stop did not take');
    assert.equal(btn.textContent, 'Stop');
    delete window.stopGeneration;
    r.kp.teardown(r.st);
});

test('item 12 (c2b): a hidden drop keeps an open thought open; a shown drop seals it', async () => {
    const m = await mods();
    const calls = [];
    const cbs = { onThoughtStart: () => calls.push('tstart'), onThoughtUpdate: () => {},
        onThoughtEnd: () => calls.push('tend'), onAttemptDropped: (d) => calls.push('dropped:' + d.shown) };
    const client = new m.client.rebuildStreamClient.constructor();
    const route = (t, d) => client._routeEvent({ eventType: t, data: d || {} }, cbs);
    route('thinking_delta', { thinking: 'hm' });
    route('attempt_dropped', { attempt: 2, shown: false });
    assert.deepEqual(calls, ['tstart', 'dropped:false'], 'nothing visible changes');
    route('thinking_delta', { thinking: 'more' });
    assert.deepEqual(calls, ['tstart', 'dropped:false'], 'the same thought goes on');
    route('attempt_dropped', { attempt: 3, shown: true });
    assert.deepEqual(calls, ['tstart', 'dropped:false', 'tend', 'dropped:true']);
});

test('item 13 (c2b): the rollback says the renderer buffer is not cut back', () => {
    assert.match(read('js', 'features', 'streaming', 'handlers', 'key-pool.js'),
        /_fullBuffer is NOT cut back: nothing may read\s*\n\s*\/\/ getFullText\(\) for the saved text/);
});

// ---------------------------------------------------------------- wiring, keyboard, phone, size

test('c2b keyboard and phone: native button and select, focus rings, 44px on the phone', async () => {
    const p = await openChat([ASKED, pausedEntry()]);
    assert.equal(p.button().localName, 'button');
    assert.equal(p.button().type, 'button', 'Tab reaches it, Enter and Space press it');
    assert.equal(p.choice().localName, 'select', 'a native select: Tab, arrows, Enter');
    const css = read('js', 'styles', 'key-pool-card.css').replace(/\/\*[\s\S]*?\*\//g, '');
    assert.match(css, /\.kpc-key-choice:focus-visible,\s*\.kpc-continue:focus-visible \{/);
    assert.match(css, /\[data-shell="phone"\] \.key-pool-card select \{ min-height: 44px; \}/);
    assert.match(css, /@media \(max-width: 480px\) \{[\s\S]*?\.key-pool-card select \{ min-height: 44px; \}/);
    assert.match(css, /\.kpc-actions \{[^}]*flex-wrap: wrap;/, 'the row wraps at 390');
});

test('c2b wiring: the controller installs Continue with its own callbacks; the client stays in budget', () => {
    const ctl = read('js', 'features', 'streaming', 'stream-controller.js');
    assert.match(ctl, /installContinueReply\(\(st, send\) => streamCallbacks\(st, \{ text: send\.text, attachmentsSnapshot: send\.attachments \}\)\);/);
    assert.match(ctl, /finally \{[\s\S]{0,400}refreshContinueCards\(\);/);
    const client = read('js', 'services', 'rebuild_stream_client.js');
    assert.match(client, /throw refusalError\(response\.status, errorJson, errorText\);/);
    assert.match(client, /const _modelOverride = chatModelOverride\(options\);/);
    // the relay file's budget and its TODO marks: the keypool-c2c tests above
    for (const f of [['js', 'features', 'streaming', 'continue-reply.js'], ['js', 'components', 'key-pool-card.js'],
        ['js', 'features', 'streaming', 'handlers', 'key-pool.js'], ['js', 'services', 'rebuild_stream_keypool.js'],
        ['js', 'services', 'engine_dispatcher.js'], ['js', 'renderer.js']]) {
        const n = read(...f).split('\n').length;
        assert.ok(n <= 700, f.join('/') + ' is ' + n + ' lines');
    }
});

test('c2b refusalError keeps the message the console and the error card read, and adds the fields', async () => {
    const { refusalError } = await import(modUrl('js', 'services', 'rebuild_stream_keypool.js'));
    const e = refusalError(409, { error: 'continue_refused', reason: 'busy', message: 'Wait.' }, '{"x":1}');
    assert.equal(e.message, 'Rebuild stream failed (409): {"x":1}', 'the old message, unchanged');
    assert.equal(e.status, 409);
    assert.equal(e.reason, 'busy');
    assert.equal(e.error, 'continue_refused');
    assert.deepEqual(e.body.message, 'Wait.');
    const bare = refusalError(500, null, 'oops');
    assert.equal(bare.status, 500);
    assert.equal(bare.reason, '');
    assert.equal(refusalError(400, ['not', 'an', 'object'], 'x').reason, '', 'a body that is not an object');
});

// ---------------------------------------------------------------- stopall-e fix round 1, item 1
// The person's own send (stream-controller.js -> API.sendMessage) goes through the Stop door: a Stop
// during /api/send ends it quietly. Plan: docs/PLANS/ide-chat-experience/2026-10-29-stopall-e-one-door-for-the-pages-ai-calls.md

/** The page's Stop, with the history hidden from its bubble marks (this DOM cannot read their selector). */
function stopHere(stopController) {
    const byId = doc.getElementById;
    doc.getElementById = (id) => (id === 'chat-history' ? null : byId.call(doc, id));
    try { return stopController.stopAll({ chat: 'story.json' }); } finally { doc.getElementById = byId; }
}

/** Run one send with /api/send answered by *answer(init)*; the box is a plain string the page reads and fills. */
async function sendWith(answer, words, act) {
    const p = await openChat([ASKED, finishedEntry([])]);
    const { stopController } = await import(modUrl('js', 'features', 'streaming', 'stop-controller.js'));
    const real = global.fetch;
    const box = { text: '' };
    const seen = { send: null };
    global.fetch = (u, init) => {
        if (String(u) === '/api/send') { seen.send = init; return answer(init); }
        return real(u, init);
    };
    Object.assign(window, { getComposerText: () => box.text, setComposerText: (t) => { box.text = t; } });
    server.reply = () => sseResponse([['text_delta', { text: 'x' }]]);
    try {
        const going = p.c.controller.sendMessageStreaming(words);
        await settle();
        await act({ stopAll: () => stopHere(stopController) }, seen, box);
        await going;
        await settle();
        return { p, box, seen };
    } finally {
        global.fetch = real;
        delete window.getComposerText;
        delete window.setComposerText;
        stopController.clearStopped('story.json');
        stopController.releaseButton();
    }
}

test('stopall-e-fix: Stop during the person\'s send ends it quietly -- no error card, the bubble and words kept, no answer', async () => {
    let release = null;
    const r = await sendWith((init) => new Promise((resolve, reject) => {
        release = () => resolve(new Response('{}', { status: 200 }));
        if (init && init.signal) init.signal.addEventListener('abort',
            () => reject(new DOMException('The operation was aborted.', 'AbortError')));
    }), 'Tell me more', async (sc, seen) => {
        assert.ok(seen.send, 'the send went out');
        sc.stopAll();
        if (!(seen.send.signal && seen.send.signal.aborted)) release();   // a page where Stop never reached the send
        await settle();
    });
    assert.equal(r.seen.send.signal && r.seen.send.signal.aborted, true, 'Stop ended the send');
    assert.equal(r.p.errorCards().length, 0, 'a stopped send is not a failed one: no error card');
    assert.equal(server.posts.length, 0, 'no answer was asked for');
    assert.match(r.p.chat.textContent, /Tell me more/, 'the person\'s bubble stays');
    assert.equal(r.box.text, 'Tell me more', 'words the server may not have are back in the box');
    assert.equal(r.p.c.core.state.isSending, false, 'the page can send again');
});

test('stopall-e-fix: a Stop after the server saved the send keeps the box empty; with no Stop the answer is asked for once', async () => {
    let body = null;
    const saved = await sendWith(() => Promise.resolve({ ok: true, status: 200, json: () => new Promise((r) => { body = r; }) }),
        'Saved words', async (sc) => {
            sc.stopAll();
            body({ message_id: 'u9' });
            await settle();
        });
    assert.equal(saved.p.errorCards().length, 0);
    assert.equal(server.posts.length, 0, 'no answer was asked for');
    assert.equal(saved.box.text, '', 'the server has the words: they are not given back to be sent twice');
    const plain = await sendWith(() => Promise.resolve(new Response('{"message_id":"u10"}', { status: 200 })),
        'Plain words', async () => {});
    assert.equal(plain.p.errorCards().length, 0);
    assert.equal(server.posts.length, 1, 'negative: with no Stop the answer is asked for once');
    assert.equal(server.posts[0].message, 'Plain words');
});

test('stopall-e-fix: words the person typed again before the Stop finished are never overwritten', async () => {
    const r = await sendWith((init) => new Promise((resolve, reject) => {
        if (init && init.signal) init.signal.addEventListener('abort',
            () => reject(new DOMException('The operation was aborted.', 'AbortError')));
    }), 'Old words', async (sc, seen, box) => {
        box.text = 'New words';
        sc.stopAll();
        await settle();
    });
    assert.equal(r.p.errorCards().length, 0);
    assert.equal(r.box.text, 'New words', 'the box keeps what the person typed since');
});

// ---------------------------------------------------------------- stopall-e fix round 2, items 1 and 4
// A stopped send leaves nothing optimistic or locked behind for a send that never happened.

/** ChatSync as the page's stream-controller uses it: one view per chat, its optimistic rows, the lock. */
function fakeChatSync() {
    const views = {};
    let n = 0;
    const cs = {
        _turnInFlight: false, _turnActionId: null,
        newActionId: () => 'act-f2-' + (++n),
        deviceName: () => 'Desk',
        forChat: (chat) => views[chat] || (views[chat] = {
            pending: {}, messages: [],
            optimistic(actionId, message) { const slot = Object.assign({}, message); this.pending[actionId] = slot; this.messages.push(slot); },
        }),
        showNotice() {},
        isTurnInFlight: () => cs._turnInFlight,
        setTurnInFlight(locked) { cs._turnInFlight = !!locked; },
        ownStreamEnded() {},
    };
    return cs;
}

async function withChatSync(fn) {
    const cs = fakeChatSync();
    window.ChatSync = cs;
    try { return await fn(cs); } finally { delete window.ChatSync; }
}

test('stopall-e-fix2: a send stopped before it was saved leaves no optimistic row; a saved one keeps it', async () => {
    await withChatSync(async (cs) => {
        await sendWith((init) => new Promise((resolve, reject) => {
            if (init && init.signal) init.signal.addEventListener('abort',
                () => reject(new DOMException('The operation was aborted.', 'AbortError')));
        }), 'Never saved', async (sc) => { sc.stopAll(); await settle(); });
        const view = cs.forChat('story.json');
        assert.deepEqual(Object.keys(view.pending), [], 'no pending row for a send that never happened');
        assert.equal(view.messages.length, 0, 'and no row in the chat\'s messages');
    });
    await withChatSync(async (cs) => {
        let body = null;
        const r = await sendWith(() => Promise.resolve({ ok: true, status: 200, json: () => new Promise((res) => { body = res; }) }),
            'Saved words', async (sc) => { sc.stopAll(); body({ message_id: 'u9' }); await settle(); });
        const view = cs.forChat('story.json');
        assert.equal(view.messages.length, 1, 'negative: the server saved it -- its row stays for the server to adopt');
        assert.match(r.p.chat.textContent, /Saved words/, 'and the bubble stays');
    });
});

test('stopall-e-fix2: the chat this page locked for its own stopped send is free at once; another send\'s lock stays', async () => {
    await withChatSync(async (cs) => {
        await sendWith((init) => new Promise((resolve, reject) => {
            Object.assign(cs, { _turnInFlight: true, _turnActionId: JSON.parse(init.body).action_id });   // turn_started heard
            if (init && init.signal) init.signal.addEventListener('abort',
                () => reject(new DOMException('The operation was aborted.', 'AbortError')));
        }), 'Mine', async (sc) => { sc.stopAll(); await settle(); });
        assert.equal(cs.isTurnInFlight(), false, 'the person can send again now, not when the broadcast comes');
    });
    await withChatSync(async (cs) => {
        await sendWith((init) => new Promise((resolve, reject) => {
            Object.assign(cs, { _turnInFlight: true, _turnActionId: 'act-phone' });   // another device answers
            if (init && init.signal) init.signal.addEventListener('abort',
                () => reject(new DOMException('The operation was aborted.', 'AbortError')));
        }), 'Mine', async (sc) => { sc.stopAll(); await settle(); });
        assert.equal(cs.isTurnInFlight(), true, 'negative: another send\'s answer still locks the chat');
    });
});
