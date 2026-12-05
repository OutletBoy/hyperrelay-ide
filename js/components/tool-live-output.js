/**
 * tool-live-output.js -- a running command's output, live, inside its card (liveout part b, B6).
 *
 * Plan: docs/PLANS/ide-product/2026-11-26-liveout-every-command-says-what-it-does-and-shows-output-live.md
 * Guide: docs/Master-Project-Guide/rebuild/frontend/tool-live-output.md
 *
 * The server sends two live events while a command runs (B4): `tool_output_delta`
 * {tool_use_id, stream, text, seq, skipped} with what it printed since the last send, and
 * `tool_running` {tool_use_id, elapsed_ms} every 10 s. rebuild_stream_client.js hands both
 * here, one line each. This module draws them into the command's running card
 * (tool-result-card.js, data-state="loading"):
 *
 *   - under the title: "last output 4 s ago"; after 60 s with nothing new "no output for
 *     1 min -- still running"; before any output (a tick only) "no output yet";
 *   - the last 5 lines inline; a click, Enter or "Show all output" opens the full pane, which
 *     keeps the last 2,000 lines with "N earlier lines are not shown here" above them, and
 *     sticks to the bottom unless the person scrolled up; closed, each line is one row cut
 *     with an ellipsis, and the pane, open or closed, is at most 40% of a phone's screen;
 *   - terminal colour codes stripped, a carriage return rewrites the current line, stderr
 *     lines in the error colour with a bar beside them;
 *   - a `skipped` delta (or a gap in `seq`) adds "some output was too fast to show live";
 *   - a Stop button that calls the page's one turn Stop, window.stopGeneration -- the
 *     composer Stop's own function and words (stop-controller.js); it ends the whole reply.
 *
 * Neither note promises the result holds everything: a result of 10,000 characters or more
 * is stored and its card shows a short summary (server/engine_rebuild/result_show.py).
 *
 * TEXT ONLY: output reaches the page through textContent and setAttribute, never as markup.
 * A VIEW ONLY: nothing here is saved, and nothing here can end or slow the turn -- every
 * entry point catches its own errors. When the result lands, tool-result-card.js draws the
 * result card in place of the running one, the live pane goes with it, and the call's stored
 * lines are released. A card copied at the turn's end (session-lifecycle.js) keeps its lines
 * as plain text, with no buttons.
 */

import { WORDS as STOP_WORDS, BUTTON_LABEL as STOP_LABEL } from '../features/streaming/stop-controller.js';

const KEEP_LINES = 2000;        // the full pane keeps this many of the newest lines
const INLINE_LINES = 5;         // the closed card shows this many
const LINE_CHARS = 2000;        // one line longer than this is cut (the result has it whole)
const QUIET_MS = 60 * 1000;     // this long with no output, and the words say so
const PAINT_MS = 1000;          // the live words are repainted this often
const MAX_CALLS = 64;           // calls followed at once; the oldest is let go past this
const DONE_MEMORY = 256;        // finished calls remembered, so a late frame never draws again
const BOTTOM_SLACK_PX = 8;      // this close to the bottom counts as at the bottom
const GONE_MS = 60 * 1000;      // no card and no live event this long: the call is over, let go

const WORDS = Object.freeze({
    justNow: 'last output just now',
    noneYet: 'no output yet',
    skipped: 'some output was too fast to show live',
    showAll: 'Show all output',
    showLess: 'Show less',
    stop: 'Stop',                  // the card's visible word (the composer Stop is an icon only)
    stopLabel: STOP_LABEL,         // the composer Stop's own label (stop-controller.js)
    stopping: STOP_WORDS.pressed,  // what a pressed Stop says (stop-controller.js)
    log: 'Live output',
});

const agoWords = (s) => 'last output ' + s + ' s ago';
const grouped = (n) => String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ',');

function quietWords(ms) {
    const min = Math.floor(ms / 60000);
    const span = min < 60 ? min + ' min' : Math.floor(min / 60) + 'h ' + (min % 60) + 'm';
    return 'no output for ' + span + ' -- still running';
}

function earlierWords(n) {
    return grouped(n) + (n === 1 ? ' earlier line is' : ' earlier lines are') + ' not shown here';
}

// ---------------------------------------------------------------- the text

// Terminal escapes: CSI (colours, cursor moves), OSC (window titles, links) and the
// two-character forms ('[' and ']' open the longer ones, so they are not among them).
const ESCAPES = /\x1b\[[0-?]*[ -\/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-Z\\^_]/g;
// The start of an escape that the read cut in two; it waits for the next delta.
const OPEN_ESCAPE = /^\x1b(?:\[[0-?]*[ -\/]*|\][^\x07\x1b]*\x1b?)?$/;
const CARRY_LIMIT = 512;

function splitOpenEscape(text) {
    const at = text.lastIndexOf('\x1b');
    if (at < 0) return [text, ''];
    let from = at;
    if (at === text.length - 1) {
        // a window-title code whose closing ESC \ was cut after the ESC: wait from its start
        const osc = text.lastIndexOf('\x1b]', at - 1);
        if (osc >= 0 && text.slice(osc, at).indexOf('\x07') < 0) from = osc;
    }
    const tail = text.slice(from);
    return tail.length <= CARRY_LIMIT && OPEN_ESCAPE.test(tail) ? [text.slice(0, from), tail] : [text, ''];
}

// Control characters other than tab, and the marks that reorder what follows them, are
// dropped, so output can never draw something other than what it says.
function isHiddenChar(ch) {
    const cp = ch.codePointAt(0);
    return (cp < 0x20 && cp !== 0x09) || cp === 0x7F || (cp >= 0x80 && cp < 0xA0) || cp === 0x061C
        || cp === 0x200E || cp === 0x200F || (cp >= 0x202A && cp <= 0x202E) || (cp >= 0x2066 && cp <= 0x2069);
}

function newStream() {
    return { open: null, pendingCR: false, carry: '' };
}

function newCall(id) {
    return {
        id, lines: [], serial: 0, dropped: 0, dirty: new Set(), shown: [],
        streams: { stdout: newStream(), stderr: newStream() },
        lastSeq: 0, skipped: false, hasOutput: false, lastOutputAt: null, startAt: null,
        lastEventAt: null, open: false, card: null, view: null, timer: null,
    };
}

function addLine(call, stream) {
    const line = { n: call.serial, stream, text: '', cut: false, el: null };
    call.serial += 1;
    call.lines.push(line);
    while (call.lines.length > KEEP_LINES) {
        const gone = call.lines.shift();
        call.dropped += 1;
        call.dirty.delete(gone);
        for (const s of Object.values(call.streams)) if (s.open === gone) s.open = null;
    }
    return line;
}

function appendText(call, s, stream, str) {
    if (!s.open) s.open = addLine(call, stream);
    const line = s.open;
    const room = LINE_CHARS - line.text.length;
    if (str.length > room) {
        line.text += str.slice(0, Math.max(0, room));
        line.cut = true;
    } else {
        line.text += str;
    }
    call.dirty.add(line);
}

function rewriteLine(call, s) {
    if (!s.open) return;
    s.open.text = '';
    s.open.cut = false;
    call.dirty.add(s.open);
}

function endLine(call, s, stream) {
    if (!s.open) addLine(call, stream);
    s.open = null;
}

function feed(call, stream, raw) {
    const s = call.streams[stream];
    const [head, tail] = splitOpenEscape(s.carry + raw);
    s.carry = tail;
    let run = '';
    const flush = () => { if (run) { appendText(call, s, stream, run); run = ''; } };
    for (const ch of head.replace(ESCAPES, '')) {
        // A CR waits for what follows: LF ends the line, more CRs keep waiting (CR CR LF is a
        // Windows text-mode line end), anything else rewrites the line (a progress bar).
        if (s.pendingCR && ch !== '\r') {
            s.pendingCR = false;
            if (ch !== '\n') rewriteLine(call, s);
        }
        if (ch === '\r') { flush(); s.pendingCR = true; continue; }
        if (ch === '\n') { flush(); endLine(call, s, stream); continue; }
        if (!isHiddenChar(ch)) run += ch;
    }
    flush();
}

// A skipped delta carries only the newest text, which may start mid-line: it starts its own.
function breakLine(call, stream) {
    const s = call.streams[stream];
    s.open = null;
    s.pendingCR = false;
    s.carry = '';
}

// ---------------------------------------------------------------- the module
//
// Each function below takes `ctx`, one instance's state: its page hooks (doc, win, now,
// every, cancel), the calls it follows, and the ids whose result has landed.

function guarded(fn) {
    return (data) => {
        try { fn(data); } catch (err) {
            if (typeof console !== 'undefined' && console.warn) console.warn('[ToolLiveOutput] live output skipped:', err);
        }
    };
}

function callFor(ctx, id) {
    let call = ctx.calls.get(id);
    if (call) {
        ctx.calls.delete(id);              // the newest-used call goes last; the oldest is let go first
    } else {
        call = newCall(id);
        if (ctx.calls.size >= MAX_CALLS) letGo(ctx, ctx.calls.keys().next().value, false);
    }
    ctx.calls.set(id, call);
    return call;
}

// The card left the page: its view goes, the lines stay for the card that comes next.
function detachView(call) {
    call.card = null;
    call.view = null;
    call.shown = [];
    for (const line of call.lines) line.el = null;
}

function detach(ctx, call) {
    if (call.timer !== null) ctx.cancel(call.timer);
    call.timer = null;
    detachView(call);
}

// finished: the result has landed -- the pane leaves and a late frame never draws again
function letGo(ctx, id, finished) {
    const call = ctx.calls.get(id);
    if (call) {
        if (finished && call.view) { call.view.status.remove(); call.view.pane.remove(); }
        detach(ctx, call);
        ctx.calls.delete(id);
    }
    if (finished) {
        ctx.done.add(id);
        if (ctx.done.size > DONE_MEMORY) ctx.done.delete(ctx.done.values().next().value);
    }
}

function findCard(ctx, call) {
    if (call.card && call.card.isConnected !== false) return call.card;
    const d = ctx.doc();
    if (!d || typeof d.querySelectorAll !== 'function') return null;
    const cards = Array.from(d.querySelectorAll('.trc-card')).filter((c) => c.getAttribute('data-tool-use-id') === call.id);
    return cards.find((c) => c.getAttribute('data-state') === 'loading') || cards[0] || null;
}

// A pane this instance did not build is a COPY: session-lifecycle.js copies every card at the
// turn's end (cloneNode, so no listeners and no marker), and a running card is copied only when
// its result never reached this page -- the turn was stopped. Nothing will drive it again.
const isCopy = (ctx, card) => card.__tloBuiltBy !== ctx && card.querySelector('.tlo') !== null;

// The copy keeps its lines as plain text; its words and buttons go, so nothing on it is dead.
function makeInert(card) {
    for (const el of card.querySelectorAll('.tlo-status')) el.remove();
    for (const pane of card.querySelectorAll('.tlo')) {
        const box = pane.querySelector('.tlo-lines');
        if (!box || box.hasAttribute('hidden')) { pane.remove(); continue; }   // no output: no empty box
        pane.setAttribute('data-tlo-inert', 'true');
        for (const el of pane.querySelectorAll('.tlo-actions')) el.remove();
        box.removeAttribute('tabindex');
    }
}

// True when the call's running card is on the page with its pane in it. This is the one
// give-way point: a resolved card (the result landed) or a copy releases the call's lines.
function ensureMounted(ctx, call) {
    const card = findCard(ctx, call);
    if (!card) { detachView(call); ensureClock(ctx, call); return false; }
    if (card.getAttribute('data-state') !== 'loading') { letGo(ctx, call.id, true); return false; }
    if (call.card !== card && isCopy(ctx, card)) { makeInert(card); letGo(ctx, call.id, true); return false; }
    if (call.card !== card || !call.view) build(ctx, call, card);
    return true;
}

// Each followed call has one clock. On the page it repaints the live words; off it, it looks
// for where the call went each second: its result (released), a card drawn again (the pane
// follows), or nothing and no live event for a minute -- the server ticks every 10 s while a
// call runs, so the call is over or its stream is gone (released).
function ensureClock(ctx, call) {
    if (call.timer === null) call.timer = ctx.every(guarded(() => tick(ctx, call)), PAINT_MS);
}

function tick(ctx, call) {
    if (ctx.calls.get(call.id) !== call) { detach(ctx, call); return; }
    if (ensureMounted(ctx, call)) { paintStatus(ctx, call); return; }
    if (ctx.calls.get(call.id) === call && ctx.now() - call.lastEventAt >= GONE_MS) letGo(ctx, call.id, false);
}

function make(d, tag, cls, attrs) {
    const el = d.createElement(tag);
    el.className = cls;
    for (const [k, v] of Object.entries(attrs || {})) el.setAttribute(k, v);
    return el;
}

function show(el, on) {
    if (on) el.removeAttribute('hidden'); else el.setAttribute('hidden', '');
}

// The live words go right under the title; the pane goes at the end of the card.
function build(ctx, call, card) {
    detachView(call);
    for (const old of card.querySelectorAll('.tlo-status')) old.remove();   // one pane per card, ever
    for (const old of card.querySelectorAll('.tlo')) old.remove();
    const d = ctx.doc();
    const linesId = 'tlo-lines-' + call.id.replace(/[^A-Za-z0-9_-]/g, '_');
    const status = make(d, 'div', 'tlo-status', { 'data-testid': 'tlo-status', 'data-tlo-quiet': 'false' });
    const pane = make(d, 'div', 'tlo', { 'data-testid': 'tlo-pane' });
    const skipped = make(d, 'div', 'tlo-note tlo-skipped', { 'data-testid': 'tlo-skipped', role: 'note' });
    skipped.textContent = WORDS.skipped;
    const earlier = make(d, 'div', 'tlo-note tlo-earlier', { 'data-testid': 'tlo-earlier' });
    const lines = make(d, 'div', 'tlo-lines', { 'data-testid': 'tlo-lines', id: linesId,
        role: 'log', 'aria-label': WORDS.log, 'aria-live': 'off', tabindex: '0' });
    const actions = make(d, 'div', 'tlo-actions');
    const toggle = make(d, 'button', 'tlo-toggle', { type: 'button', 'data-testid': 'tlo-toggle', 'aria-controls': linesId });
    actions.appendChild(toggle);
    const stop = makeStop(ctx, d);
    if (stop) actions.appendChild(stop);
    [skipped, earlier, lines, actions].forEach((el) => pane.appendChild(el));

    const header = card.querySelector('.trc-header');
    if (header && typeof header.insertAdjacentElement === 'function') header.insertAdjacentElement('afterend', status);
    else card.appendChild(status);
    card.appendChild(pane);

    toggle.addEventListener('click', guarded(() => setOpen(call, !call.open)));
    lines.addEventListener('click', guarded(() => { if (!call.open) setOpen(call, true); }));
    lines.addEventListener('keydown', guarded((ev) => {
        if (call.open || (ev.key !== 'Enter' && ev.key !== ' ')) return;
        ev.preventDefault();
        setOpen(call, true);
    }));

    card.__tloBuiltBy = ctx;
    call.card = card;
    call.view = { doc: d, status, pane, skipped, earlier, lines, toggle };
    render(call);
    paintStatus(ctx, call);
    ensureClock(ctx, call);
    const sm = ctx.win() && ctx.win().ScrollManager;
    if (sm && typeof sm.onContentAdded === 'function') sm.onContentAdded();
}

// The card's Stop is the page's one turn Stop (window.stopGeneration), never a new one.
function makeStop(ctx, d) {
    const w = ctx.win();
    if (!w || typeof w.stopGeneration !== 'function') return null;   // never a dead button
    const button = make(d, 'button', 'tlo-stop', { type: 'button', 'data-testid': 'tlo-stop',
        'aria-label': WORDS.stopLabel, title: WORDS.stopLabel });
    button.appendChild(make(d, 'i', 'fa-solid fa-stop-circle', { 'aria-hidden': 'true' }));
    const words = make(d, 'span', 'tlo-stop-words');
    words.textContent = WORDS.stop;
    button.appendChild(words);
    const mark = (pressed) => {
        if (pressed) { button.setAttribute('disabled', ''); button.setAttribute('aria-busy', 'true'); }
        else { button.removeAttribute('disabled'); button.removeAttribute('aria-busy'); }
        const said = pressed ? WORDS.stopping : WORDS.stopLabel;
        button.setAttribute('aria-label', said);
        button.setAttribute('title', said);
        words.textContent = pressed ? WORDS.stopping : WORDS.stop;
    };
    button.addEventListener('click', guarded(() => {
        if (button.hasAttribute('disabled')) return;
        const stopTurn = ctx.win() && ctx.win().stopGeneration;
        if (typeof stopTurn !== 'function') return;
        mark(true);
        let heard;
        try { heard = stopTurn(); } catch (err) { mark(false); throw err; }
        // The page's Stop says { ok: false } when the server never heard it: press again.
        if (heard && typeof heard.then === 'function') {
            heard.then((r) => { if (r && r.ok === false) mark(false); }, () => mark(false));
        }
    }));
    return button;
}

function setOpen(call, open) {
    call.open = open;
    if (!call.view) return;
    const box = call.view.lines;
    for (const line of call.shown) box.removeChild(line.el);
    call.shown = [];
    render(call);
    if (open) box.scrollTop = box.scrollHeight;    // opening lands on the newest line
}

function paintLine(line) {
    line.el.textContent = line.cut ? line.text + '...' : line.text;
}

function paintChrome(call) {
    const v = call.view;
    show(v.lines, call.hasOutput);
    show(v.toggle, call.hasOutput);    // closed lines are cut to one row each: always a way to see them whole
    v.toggle.textContent = call.open ? WORDS.showLess : WORDS.showAll;
    v.toggle.setAttribute('aria-expanded', call.open ? 'true' : 'false');
    v.pane.setAttribute('data-tlo-open', call.open ? 'true' : 'false');
    show(v.skipped, call.skipped);
    show(v.earlier, call.open && call.dropped > 0);
    if (call.open && call.dropped > 0) v.earlier.textContent = earlierWords(call.dropped);
}

// The box holds a contiguous run of line elements: the last 5 closed, every kept line open.
function render(call) {
    if (!call.view) return;
    paintChrome(call);
    const box = call.view.lines;
    const follow = call.open && box.scrollHeight - box.scrollTop - box.clientHeight <= BOTTOM_SLACK_PX;
    const total = call.lines.length;
    const start = call.open ? 0 : Math.max(0, total - INLINE_LINES);
    const firstN = total ? call.lines[start].n : call.serial;
    while (call.shown.length && call.shown[0].n < firstN) box.removeChild(call.shown.shift().el);
    for (const line of call.dirty) if (line.el) paintLine(line);
    call.dirty.clear();
    const shownTo = call.shown.length ? call.shown[call.shown.length - 1].n + 1 : firstN;
    const base = total ? call.lines[0].n : call.serial;
    for (let at = Math.max(start, shownTo - base); at < total; at += 1) {
        const line = call.lines[at];
        if (!line.el) {
            line.el = make(call.view.doc, 'div', 'tlo-line', line.stream === 'stderr' ? { 'data-tlo-stream': 'stderr' } : {});
            paintLine(line);
        }
        box.appendChild(line.el);
        call.shown.push(line);
    }
    if (follow) box.scrollTop = box.scrollHeight;
}

function paintStatus(ctx, call) {
    const el = call.view && call.view.status;
    if (!el) return;
    const since = call.lastOutputAt !== null ? call.lastOutputAt : call.startAt;
    const quiet = since === null ? 0 : Math.max(0, ctx.now() - since);
    let words;
    if (quiet >= QUIET_MS) words = quietWords(quiet);
    else if (call.lastOutputAt === null) words = WORDS.noneYet;
    else words = quiet < 1000 ? WORDS.justNow : agoWords(Math.floor(quiet / 1000));
    if (el.textContent !== words) el.textContent = words;
    el.setAttribute('data-tlo-quiet', quiet >= QUIET_MS ? 'true' : 'false');
}

// The server's elapsed time sets the title's clock (tool-card-title.js), so a call that
// waited (for an approval, or behind another call) shows its own run time. A card that
// never had a clock (a reloaded page) gets none: the title module's rule.
function setTitleClock(ctx, card, ms) {
    const tct = ctx.win() && ctx.win().ToolCardTitle;
    const el = card.querySelector('[data-trc-elapsed]');
    if (!tct || !el) return;
    el.textContent = ' -- ' + tct.elapsedWords(ms);
    tct.startElapsedTicker(card, Date.now() - ms);   // the title's own clock
}

function takeDelta(ctx, data) {
    if (!data || typeof data !== 'object') return;
    const id = data.tool_use_id;
    if (typeof id !== 'string' || id === '' || ctx.done.has(id) || typeof data.text !== 'string') return;
    const call = callFor(ctx, id);
    const seq = data.seq;
    if (Number.isInteger(seq)) {
        if (seq <= call.lastSeq) return;           // already drawn
        if (seq > call.lastSeq + 1) call.skipped = true;
        call.lastSeq = seq;
    }
    const stream = data.stream === 'stderr' ? 'stderr' : 'stdout';
    if (Number(data.skipped) > 0) { call.skipped = true; breakLine(call, stream); }
    call.hasOutput = true;
    call.lastOutputAt = ctx.now();
    call.lastEventAt = call.lastOutputAt;
    feed(call, stream, data.text);
    if (ensureMounted(ctx, call)) { render(call); paintStatus(ctx, call); }
}

function takeTick(ctx, data) {
    if (!data || typeof data !== 'object') return;
    const id = data.tool_use_id;
    const ms = data.elapsed_ms;
    if (typeof id !== 'string' || id === '' || ctx.done.has(id)) return;
    if (typeof ms !== 'number' || !Number.isFinite(ms) || ms < 0) return;
    const call = callFor(ctx, id);
    call.startAt = ctx.now() - ms;
    call.lastEventAt = ctx.now();
    if (!ensureMounted(ctx, call)) return;
    render(call);
    paintStatus(ctx, call);
    setTitleClock(ctx, call.card, ms);
}

function createToolLiveOutput(env = {}) {
    const ctx = {
        doc: env.doc || (() => (typeof document !== 'undefined' ? document : null)),
        win: env.win || (() => (typeof window !== 'undefined' ? window : null)),
        now: env.now || (() => Date.now()),
        every: env.setInterval || ((fn, ms) => setInterval(fn, ms)),
        cancel: env.clearInterval || ((h) => clearInterval(h)),
        calls: new Map(),
        done: new Set(),
    };
    return {
        onDelta: guarded((data) => takeDelta(ctx, data)),
        onRunning: guarded((data) => takeTick(ctx, data)),
        followed: () => ctx.calls.size,    // calls holding lines now (tests; a person debugging)
    };
}

const ToolLiveOutput = createToolLiveOutput();

export { ToolLiveOutput, createToolLiveOutput };

if (typeof window !== 'undefined') window.ToolLiveOutput = ToolLiveOutput;
