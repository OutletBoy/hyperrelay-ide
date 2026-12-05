/*
 * chatsize-c C2 -- the chat-size meter, the page side.
 *
 * Plan: docs/PLANS/loop-mods/2026-11-20-chatsize-the-seat-sees-its-true-size-and-steers-its-refresh-point.md
 * ("Revision 2026-11-21 03:10", the meter row of the part-c Inputs table).
 *
 * Runs the REAL js/components/token-budget-bar.js against a small DOM written
 * below (no jsdom on this machine): the three .token-budget bars index.html
 * carries (composer, status bar, phone chat head), each with its .tb-fill and
 * .tb-count. Every frame is a recorded context_stats payload.
 *
 * Run: node --test tests/test_context_fill_ui.js   (tests/test_context_fill.py runs each case)
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('path');
const { pathToFileURL } = require('url');

const ROOT = path.join(__dirname, '..');
const BAR = pathToFileURL(path.join(ROOT, 'js', 'components', 'token-budget-bar.js')).href;

// ============================================================== a small DOM

class Node_ {
    constructor(doc, tag) {
        this.ownerDocument = doc; this.tagName = tag; this.children = []; this.attrs = {};
        this.style = {}; this.className = ''; this._text = ''; this.listeners = {}; this.tabIndex = -1;
    }
    setAttribute(k, v) { this.attrs[k] = String(v); }
    getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
    addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); }
    appendChild(c) { this.children.push(c); return c; }
    replaceChildren(...kids) { this.children = kids; this._text = ''; }
    set textContent(v) { this._text = String(v); this.children = []; }
    get textContent() { return this._text + this.children.map((c) => c.textContent).join(''); }
    _all() { return this.children.flatMap((c) => (c instanceof Node_ ? [c, ...c._all()] : [])); }
    querySelectorAll(sel) { const cls = sel.replace(/^\./, ''); return this._all().filter((n) => n.className.split(' ').includes(cls)); }
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
}

class Text_ { constructor(t) { this.textContent = t; } }

function page() {
    const doc = { createElement: (t) => new Node_(doc, t), createTextNode: (t) => new Text_(t) };
    const root = new Node_(doc, 'body');
    for (let n = 0; n < 3; n++) {
        const bar = root.appendChild(new Node_(doc, 'div')); bar.className = 'token-budget';
        const track = bar.appendChild(new Node_(doc, 'div')); track.className = 'tb-track';
        const fill = track.appendChild(new Node_(doc, 'div')); fill.className = 'tb-fill';
        const count = bar.appendChild(new Node_(doc, 'span')); count.className = 'tb-count';
        count.textContent = '0';
        const of = count.appendChild(new Node_(doc, 'span')); of.className = 'of'; of.textContent = ' / --';
    }
    // The page's own document too, for code that reads the global one.
    doc.querySelectorAll = (sel) => root.querySelectorAll(sel);
    globalThis.document = doc;
    return root;
}

let copies = 0;
async function freshBar() {
    // One module copy per "tab": its own state, as in a second browser tab.
    copies += 1;
    return import(BAR + '?tab=' + copies);
}

function frame(fill) {
    return { input_tokens: 999_999, output_tokens: 99_999, hard_limit: 200_000, fill };
}

const shown = (root) => root.querySelectorAll('.token-budget').map((b) => ({
    count: b.querySelector('.tb-count').textContent,
    width: b.querySelector('.tb-fill').style.width,
    state: b.getAttribute('data-state'),
    aria: b.getAttribute('aria-label'),
    tip: b.getAttribute('title'),
}));

const T0 = 1_800_000_000_000;

// ============================================================== the cases

test('test_meter_no_reading_never_zero', async () => {
    const bar = await freshBar();
    const root = page();
    bar.initTokenBudgetBar(root);
    for (const b of shown(root)) {                      // the markup's "0" is gone at load
        assert.equal(b.count, 'not read yet');
        assert.equal(b.aria, 'Chat size: size not read yet');
        assert.equal(b.width, '0.0%');
        assert.doesNotMatch(b.count, /\b0\b/);
    }
    // A frame from an old server (sums only, no fill): still nothing known,
    // never the sums drawn as the size.
    bar.updateTokenBudget({ input_tokens: 50_000, output_tokens: 900, hard_limit: 200_000 }, T0);
    for (const b of shown(root)) {
        assert.equal(b.count, 'not read yet');
        assert.doesNotMatch(b.count + b.aria, /50(\.9)?K|0%/);
    }
});

test('test_meter_torn_event', async () => {
    const bar = await freshBar();
    const root = page();
    bar.initTokenBudgetBar(root);
    const torn = [{ tokens: '166700', window: 1_000_000, window_known: true, age_sec: 0 },
                  { tokens: 166_700, window: 0, window_known: true, age_sec: 0 },
                  { tokens: -1, window: 1_000_000, window_known: true, age_sec: 0 },
                  { tokens: 1.5, window: 1_000_000, window_known: true, age_sec: 0 },
                  { tokens: 10, window: 1_000_000, window_known: true },
                  'big', null];
    for (const fill of torn) {
        bar.updateTokenBudget(frame(fill), T0);
        for (const b of shown(root)) assert.equal(b.count, 'not read yet', JSON.stringify(fill));
    }
});

test('test_meter_over_100', async () => {
    const bar = await freshBar();
    const root = page();
    bar.initTokenBudgetBar(root);
    bar.updateTokenBudget(frame({ tokens: 250_000, window: 200_000, window_known: true, age_sec: 0 }), T0);
    for (const b of shown(root)) {
        assert.equal(b.count, '250K of 200K, 125%');      // as read, never capped
        assert.equal(b.width, '100.0%');                  // the track itself stops at full
        assert.equal(b.state, 'danger');
        assert.equal(b.aria, 'Chat size: 250K of 200K, 125%');
    }
});

test('test_meter_stale_says_its_age', async () => {
    const bar = await freshBar();
    const root = page();
    bar.initTokenBudgetBar(root);
    // Read 10 minutes before the frame went out, then the page sits 6 minutes.
    bar.updateTokenBudget(frame({ tokens: 8_000, window: 200_000, window_known: true, age_sec: 600 }), T0);
    assert.equal(shown(root)[0].count, '8K of 200K, 4%');
    bar.updateTokenBudget(frame({ tokens: 8_000, window: 200_000, window_known: true, age_sec: 16 * 60 }), T0);
    for (const b of shown(root)) {
        assert.equal(b.count, 'not read for 16 min');
        assert.equal(b.aria, 'Chat size: size not read for 16 min');
        assert.equal(b.width, '0.0%');                     // an old reading is never drawn as current
        assert.equal(b.state, 'stale');
    }
    // The page's own clock moves it on too: a fresh frame left 20 minutes.
    const view = bar.describeFill({ tokens: 8_000, window: 200_000, window_known: true, age_sec: 0 }, 20 * 60);
    assert.equal(view.count, 'not read for 20 min');
    assert.equal(bar.describeFill({ tokens: 1, window: 2, window_known: true, age_sec: 0 }, 3 * 3600).words,
                 'size not read for 3 h');
});

test('test_meter_two_tabs_same_reading', async () => {
    const one = await freshBar();
    const two = await freshBar();
    const a = page(); const b = page();
    one.initTokenBudgetBar(a); two.initTokenBudgetBar(b);
    const f = frame({ tokens: 166_700, window: 1_000_000, window_known: true, age_sec: 4 });
    one.updateTokenBudget(f, T0); two.updateTokenBudget(f, T0);
    assert.deepEqual(shown(a), shown(b));
    assert.equal(shown(a)[0].count, '166.7K of 1M, 17%');
});

test('test_meter_last_event_wins', async () => {
    const bar = await freshBar();
    const root = page();
    bar.initTokenBudgetBar(root);
    bar.updateTokenBudget(frame({ tokens: 90_000, window: 1_000_000, window_known: true, age_sec: 0 }), T0);
    bar.updateTokenBudget(frame({ tokens: 91_000, window: 1_000_000, window_known: true, age_sec: 0 }), T0 + 5);
    for (const b of shown(root)) assert.equal(b.count, '91K of 1M, 9%');
    // A chat that has no reading (a frame with fill null) replaces the last.
    bar.updateTokenBudget(frame(null), T0 + 10);
    for (const b of shown(root)) assert.equal(b.count, 'not read yet');
});

test('test_meter_words_and_tip', async () => {
    const bar = await freshBar();
    const root = page();
    bar.initTokenBudgetBar(root);
    bar.updateTokenBudget(frame({ tokens: 166_700, window: 1_000_000, window_known: true, age_sec: 0 }), T0);
    for (const b of shown(root)) {
        assert.equal(b.count, '166.7K of 1M, 17%');
        assert.equal(b.aria, 'Chat size: 166.7K of 1M, 17%');
        assert.match(b.tip, /^Chat size 166\.7K of 1M, 17%, read just now\. /);
        assert.match(b.tip, /The IDE does not refresh a chat by itself yet\.$/);
    }
    bar.updateTokenBudget(frame({ tokens: 64_000, window: 128_000, window_known: false, age_sec: 180 }), T0);
    const one = shown(root)[0];
    assert.equal(one.count, '64K of ~128K, 50%');
    assert.equal(one.aria, 'Chat size: 64K of 128K (window not known), 50%');
    assert.match(one.tip, /read 3 min ago\./);
    // Tap / click / Enter tells the same tip through the page's toast.
    const told = [];
    globalThis.window = { showToast: (msg) => told.push(msg) };
    try {
        const el = root.querySelectorAll('.token-budget')[2];   // the phone chat head's bar
        assert.equal(el.tabIndex, 0);
        el.listeners.click[0]();
        el.listeners.keydown[0]({ key: 'Enter', preventDefault() {} });
    } finally { delete globalThis.window; }
    assert.equal(told.length, 2);
    assert.match(told[0], /64K of 128K \(window not known\), 50%.*does not refresh a chat by itself yet/);
});

test('test_client_passes_the_fill_on', async () => {
    // The REAL stream client's context_stats route hands the meter the frame's
    // fill as sent, and null when the frame has none.
    const { rebuildStreamClient } = await import(
        pathToFileURL(path.join(ROOT, 'js', 'services', 'rebuild_stream_client.js')).href);
    const got = [];
    const quiet = console.log; console.log = () => {};
    try {
        const fill = { tokens: 3, window: 9, window_known: true, basis: 'prompt_figure', age_sec: 0 };
        rebuildStreamClient._routeEvent({ eventType: 'context_stats', data: { input_tokens: 5, fill } },
                                        { onContextStats: (e) => got.push(e) });
        rebuildStreamClient._routeEvent({ eventType: 'context_stats', data: { input_tokens: 5 } },
                                        { onContextStats: (e) => got.push(e) });
    } finally { console.log = quiet; }
    assert.deepEqual(got[0].fill, { tokens: 3, window: 9, window_known: true, basis: 'prompt_figure', age_sec: 0 });
    assert.equal(got[0].input_tokens, 5);
    assert.equal(got[1].fill, null);
});

test('test_meter_parity_cases', async () => {
    // Fed by tests/test_context_fill.py with the server's fill_words for each
    // case; run bare, the cases below are the server's words as its own tests
    // pin them (tests/test_context_fill.py test_the_size_words and friends).
    const raw = process.env.CHATSIZE_CASES;
    const bar = await freshBar();
    const cases = raw ? JSON.parse(raw) : [
        { tokens: 166_700, window: 1_000_000, window_known: true, age_sec: 0, words: '166.7K of 1M, 17%' },
        { tokens: 250_000, window: 200_000, window_known: true, age_sec: 0, words: '250K of 200K, 125%' },
        { tokens: 64_000, window: 128_000, window_known: false, age_sec: 0,
          words: '64K of 128K (window not known), 50%' },
        { tokens: 0, window: 1_000_000, window_known: true, age_sec: 0, words: '0K of 1M, 0%' },
        { tokens: 1_250_000, window: 1_000_000, window_known: true, age_sec: 0, words: '1.3M of 1M, 125%' },
        { tokens: 999, window: 128_000, window_known: true, age_sec: 0, words: '1K of 128K, 1%' },
        { tokens: 8_000, window: 200_000, window_known: true, age_sec: 960, words: 'size not read for 16 min' },
        { tokens: 8_000, window: 200_000, window_known: true, age_sec: 10_800, words: 'size not read for 3 h' },
    ];
    assert.ok(cases.length >= 8);
    for (const c of cases) {
        const fill = bar.readFill({ fill: { tokens: c.tokens, window: c.window,
                                            window_known: c.window_known, age_sec: 0 } });
        assert.equal(bar.describeFill(fill, c.age_sec).words, c.words, JSON.stringify(c));
    }
});

// ============================================================== fix round 1 (F1): the chat on screen
//
// Plan: "Revision 2026-11-21 05:54", F1. The REAL chat manager, stream
// controller and state module, sharing the REAL meter (one module instance,
// as on the page); the server is a fetch that answers in memory.

const modUrl = (...p) => pathToFileURL(path.join(ROOT, ...p)).href;

async function chatPage() {
    const root = page();
    const doc = globalThis.document;
    Object.assign(doc, { getElementById: () => null, addEventListener() {}, removeEventListener() {},
                         querySelector: (sel) => root.querySelector(sel), body: root, readyState: 'complete' });
    globalThis.window = globalThis;
    globalThis.addEventListener = () => {};
    globalThis.removeEventListener = () => {};
    globalThis.localStorage = { getItem: () => null, setItem() {}, removeItem() {} };
    globalThis.confirm = () => true;
    globalThis.fetch = async (url, opts) => {
        const body = opts && opts.body ? JSON.parse(opts.body) : {};
        const answer = /\/chats$/.test(url) && opts && opts.method === 'POST'
            ? { file: body.name + '.json' } : { files: [] };
        return { ok: true, json: async () => answer };
    };
    const quiet = console.log; console.log = () => {};
    try {
        const m = {
            bar: await import(BAR),
            core: await import(modUrl('js', 'core', 'state.js')),
            chats: await import(modUrl('js', 'features', 'chat-manager.js')),
            controller: await import(modUrl('js', 'features', 'streaming', 'stream-controller.js')),
        };
        m.bar.initTokenBudgetBar(root);
        return Object.assign(m, { root });
    } finally { console.log = quiet; }
}

const BIG = { tokens: 900_000, window: 1_000_000, window_known: true, age_sec: 0 };

test('test_switch_clears_the_meter', async () => {
    const p = await chatPage();
    p.core.state.currentChat = 'a.json';
    p.bar.updateTokenBudget(frame(BIG));
    assert.equal(shown(p.root)[0].count, '900K of 1M, 90%');
    // A switch to the chat already on screen is no switch: its reading stays.
    await p.chats.ChatManager.switchChat('a.json');
    assert.equal(shown(p.root)[0].count, '900K of 1M, 90%');
    // Another chat: nothing is known about it until its first reply.
    await p.chats.ChatManager.switchChat('b.json');
    assert.equal(p.core.state.currentChat, 'b.json');
    for (const b of shown(p.root)) {
        assert.equal(b.count, 'not read yet');
        assert.equal(b.aria, 'Chat size: size not read yet');
        assert.equal(b.width, '0.0%');
    }
    // A new chat and a deleted one (back to the default) land on another chat too.
    p.bar.updateTokenBudget(frame(BIG));
    await p.chats.ChatManager.createChat('c');
    assert.equal(p.core.state.currentChat, 'c.json');
    assert.equal(shown(p.root)[0].count, 'not read yet');
    p.bar.updateTokenBudget(frame(BIG));
    await p.chats.ChatManager.deleteCurrentChat();
    assert.equal(p.core.state.currentChat, 'default.json');
    assert.equal(shown(p.root)[0].count, 'not read yet');
});

test('test_a_left_chats_frame_never_draws', async () => {
    const p = await chatPage();
    p.core.state.currentChat = 'a.json';
    const fromA = p.controller.contextStatsForChat('a.json');      // A's send started on A
    p.core.state.currentChat = 'b.json';                            // the person moved to B
    const fromB = p.controller.contextStatsForChat('b.json');      // and B streams too
    fromB(frame({ tokens: 12_000, window: 200_000, window_known: true, age_sec: 0 }));
    fromA(frame(BIG));                                              // A's late frame
    for (const b of shown(p.root)) assert.equal(b.count, '12K of 200K, 6%');
    fromA(frame(null));                                             // nor a torn one from A
    assert.equal(shown(p.root)[0].count, '12K of 200K, 6%');
});

test('test_the_shown_chats_frame_still_draws', async () => {
    const p = await chatPage();
    p.core.state.currentChat = 'a.json';
    const onA = p.controller.contextStatsForChat('a.json');
    onA(frame({ tokens: 166_700, window: 1_000_000, window_known: true, age_sec: 0 }));
    for (const b of shown(p.root)) assert.equal(b.count, '166.7K of 1M, 17%');
    // No chat on screen yet: the send went to the default chat, and still draws.
    p.core.state.currentChat = null;
    const onNone = p.controller.contextStatsForChat(null);
    onNone(frame({ tokens: 8_000, window: 200_000, window_known: true, age_sec: 0 }));
    assert.equal(shown(p.root)[0].count, '8K of 200K, 4%');
    // The send path wires this guard, with the chat taken when the send starts.
    const fs = require('fs');
    const src = fs.readFileSync(path.join(ROOT, 'js', 'features', 'streaming', 'stream-controller.js'), 'utf8');
    assert.match(src, /function streamCallbacks\(streamState, send\) \{\r?\n\s*const chat = state\.currentChat;/);
    assert.match(src, /onContextStats: contextStatsForChat\(chat\),/);
});
