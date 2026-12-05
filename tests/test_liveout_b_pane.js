/*
 * liveout part b2 -- a running command's output, live, inside its card (B6).
 *
 * Run by tests/test_liveout_b_pane.py (`node --test --test-reporter=tap tests/test_liveout_b_pane.js`).
 * Plan: docs/PLANS/ide-product/2026-11-26-liveout-every-command-says-what-it-does-and-shows-output-live.md
 * (Part b, B4 the two event shapes and B6 the pane, and the part b Inputs table row "the live pane":
 * every test here is named after that table, plus the row-1 "last output" words).
 *
 * The REAL page files are loaded: js/components/tool-card-title.js and tool-result-card.js
 * (export-strip + eval, the pattern of tests/test_liveout_a_card.js), then
 * js/components/tool-live-output.js. The events are hand-built tool_output_delta
 * {tool_use_id, stream, text, seq, skipped} and tool_running {tool_use_id, elapsed_ms}
 * frames -- the server side (liveout-b1) is built beside this. A small DOM below stands in
 * for the browser (no jsdom on this machine); a fake clock and fake interval stand in for
 * time. No layout engine exists here, so the 390 px case pins the CSS rules.
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');

const ROOT = path.join(__dirname, '..');
const read = (...p) => fs.readFileSync(path.join(ROOT, ...p), 'utf-8');
const stripExports = (src) => src
    .replace(/^export\s+(async\s+)?(function|const|let|var|class)\s+/gm, '$1$2 ')
    .replace(/^export\s*\{[\s\S]*?\}\s*;?\s*$/gm, '');
const noComments = (src) => src.replace(/\/\*[\s\S]*?\*\//g, '').replace(/(^|[^:'"\\])\/\/[^\n]*/g, '$1');

// ============================================================== a small DOM

let innerHtmlWrites = 0;
const decode = (s) => String(s)
    .replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'").replace(/&amp;/g, '&');

// '.a.b[x][y="v"]' -- the only selector shapes the page code here uses.
function matches(el, sel) {
    const parts = [];
    const rest = sel.replace(/\.([\w-]+)|\[([\w-]+)(?:="([^"]*)")?\]/g, (m, cls, attr, val) => {
        parts.push(cls ? { cls } : { attr, val });
        return '';
    });
    if (rest.trim() !== '' || parts.length === 0) throw new Error('selector not supported by the test DOM: ' + sel);
    return parts.every((p) => (p.cls
        ? String(el.className || '').split(/\s+/).includes(p.cls)
        : el.hasAttribute(p.attr) && (p.val === undefined || el.getAttribute(p.attr) === decode(p.val))));
}

function makeEl(tag) {
    const el = {
        tagName: String(tag || 'div').toUpperCase(),
        className: '', children: [], parentNode: null, _attrs: {}, _text: '', _html: '', _on: {},
        scrollTop: 0, clientHeight: 100,
        get scrollHeight() { return this.children.length * 10; },
        get isConnected() {
            let node = this;
            while (node) { if (node === document.body) return true; node = node.parentNode; }
            return false;
        },
        get firstChild() { return this.children[0] || null; },
        get textContent() { return this._text + this.children.map((c) => c.textContent).join(''); },
        set textContent(v) { this.children.forEach((c) => { c.parentNode = null; }); this.children = []; this._text = String(v); },
        get innerHTML() { return this._html; },
        set innerHTML(v) { innerHtmlWrites += 1; this._html = String(v); },
        setAttribute(k, v) { this._attrs[k] = String(v); if (k === 'class') this.className = String(v); },
        getAttribute(k) { return Object.prototype.hasOwnProperty.call(this._attrs, k) ? this._attrs[k] : null; },
        hasAttribute(k) { return Object.prototype.hasOwnProperty.call(this._attrs, k); },
        removeAttribute(k) { delete this._attrs[k]; },
        appendChild(c) { if (c.parentNode) c.parentNode.removeChild(c); c.parentNode = this; this.children.push(c); return c; },
        insertBefore(c, ref) {
            if (c.parentNode) c.parentNode.removeChild(c);
            const at = ref ? this.children.indexOf(ref) : -1;
            c.parentNode = this;
            if (at < 0) this.children.push(c); else this.children.splice(at, 0, c);
            return c;
        },
        removeChild(c) {
            const at = this.children.indexOf(c);
            if (at < 0) throw new Error('removeChild: not a child');
            this.children.splice(at, 1);
            c.parentNode = null;
            return c;
        },
        remove() { if (this.parentNode) this.parentNode.removeChild(this); },
        insertAdjacentElement(pos, node) {
            if (pos === 'afterend') {
                const parent = this.parentNode;
                parent.insertBefore(node, parent.children[parent.children.indexOf(this) + 1] || null);
            } else if (pos === 'beforeend') this.appendChild(node);
            else throw new Error('insertAdjacentElement: ' + pos);
            return node;
        },
        // The browser's deep copy, as session-lifecycle.js:94 uses it: attributes, text and
        // children are copied; listeners and expando properties are not.
        cloneNode(deep) {
            const copy = makeEl(this.tagName);
            copy.className = this.className;
            copy._attrs = Object.assign({}, this._attrs);
            copy._text = this._text;
            if (deep) this.children.forEach((c) => copy.appendChild(c.cloneNode(true)));
            return copy;
        },
        addEventListener(type, fn) { (this._on[type] = this._on[type] || []).push(fn); },
        fire(type, extra) {
            const ev = Object.assign({ type, target: this, defaultPrevented: false,
                preventDefault() { this.defaultPrevented = true; } }, extra || {});
            (this._on[type] || []).forEach((fn) => fn(ev));
            return ev;
        },
        querySelectorAll(sel) {
            const out = [];
            const walk = (node) => node.children.forEach((c) => { if (matches(c, sel)) out.push(c); walk(c); });
            walk(this);
            return out;
        },
        querySelector(sel) { return this.querySelectorAll(sel)[0] || null; },
        // The browser's serializer, as far as part a's title needs it (text and attributes escaped).
        get outerHTML() {
            const esc = (v) => String(v).replace(/&/g, '&amp;').replace(/"/g, '&quot;')
                .replace(/</g, '&lt;').replace(/>/g, '&gt;');
            const tag = this.tagName.toLowerCase();
            let open = '<' + tag + (this.className ? ' class="' + esc(this.className) + '"' : '');
            for (const [k, v] of Object.entries(this._attrs)) if (k !== 'class') open += ' ' + k + '="' + esc(v) + '"';
            return open + '>' + esc(this._text) + this.children.map((c) => c.outerHTML).join('') + '</' + tag + '>';
        },
    };
    // A card built from HTML (tool-result-card.js): the root's attributes come from its
    // first tag; the header (and the title's elapsed span, when the HTML has one) are real
    // elements, so the pane can sit under the title and the clock can be read.
    el.insertAdjacentHTML = function (pos, html) {
        const card = makeEl('div');
        card.html = html;
        const head = (html.match(/<div\b[^>]*>/) || [''])[0];
        for (const m of head.matchAll(/\b([a-z][a-z0-9-]*)="([^"]*)"/g)) card.setAttribute(m[1], decode(m[2]));
        const header = makeEl('div');
        header.className = 'trc-header';
        card.appendChild(header);
        if (/data-trc-elapsed/.test(html)) {
            const elapsed = makeEl('span');
            elapsed.setAttribute('data-trc-elapsed', '');
            elapsed._text = decode((html.match(/data-trc-elapsed[^>]*>([^<]*)</) || ['', ''])[1]);
            header.appendChild(elapsed);
        }
        if (pos === 'beforeend') this.appendChild(card);
        else if (pos === 'afterend') this.insertAdjacentElement('afterend', card);
        else throw new Error('insertAdjacentHTML: ' + pos);
        return card;
    };
    return el;
}

global.window = { matchMedia() { return { matches: false, addEventListener() {}, removeEventListener() {} }; } };
global.document = {
    body: makeEl('body'),
    createElement: (t) => makeEl(t),
    getElementById: () => null,
    addEventListener() {},
    querySelectorAll(sel) { return this.body.querySelectorAll(sel); },
    querySelector(sel) { return this.body.querySelector(sel); },
};

// ============================================================== the real files

eval(stripExports(read('js', 'components', 'tool-card-title.js')));
eval(stripExports(read('js', 'components', 'tool-result-card.js')));
// The Stop's words come from the stop controller (its real file); the pane's one import line
// is replaced by those names, as the browser's module loader would bind them.
const STOP_SRC = read('js', 'features', 'streaming', 'stop-controller.js');
const STOP = new Function(stripExports(STOP_SRC) + '\nreturn { WORDS, BUTTON_LABEL };')();
const LIVE_SRC = read('js', 'components', 'tool-live-output.js');
const LIVE_IMPORT = /^import \{ WORDS as STOP_WORDS, BUTTON_LABEL as STOP_LABEL \} from '\.\.\/features\/streaming\/stop-controller\.js';$/m;
const { createToolLiveOutput } = new Function('STOP_WORDS', 'STOP_LABEL',
    stripExports(LIVE_SRC.replace(LIVE_IMPORT, '')) + '\nreturn { createToolLiveOutput };')(STOP.WORDS, STOP.BUTTON_LABEL);
const TRC = window.ToolResultCardRenderer;
const LIVE_CSS = read('js', 'components', 'tool-live-output.css');
const INDEX = read('index.html');
const CLIENT = read('js', 'services', 'rebuild_stream_client.js');

// ============================================================== a page

function page(opts) {
    document.body = makeEl('body');
    const container = makeEl('div');
    document.body.appendChild(container);
    const clock = { t: 1000000 };
    const timers = new Map();
    let nextTimer = 1;
    const stops = [];
    window.stopGeneration = (opts && opts.noStop) ? undefined : (...args) => {
        stops.push(args);
        return Promise.resolve((opts && opts.stopResult) || { ok: true });
    };
    const live = createToolLiveOutput({
        now: () => clock.t,
        setInterval: (fn) => { const h = nextTimer++; timers.set(h, fn); return h; },
        clearInterval: (h) => { timers.delete(h); },
    });
    const seqs = {};
    return {
        container, live, clock, timers, stops,
        mount(id, input) {
            return TRC.mountToolResultCard(container, {
                toolUseId: id, toolName: 'bash',
                toolInput: input || { command: 'npm test', description: 'Run the tests' },
            });
        },
        send(id, text, extra) {
            seqs[id] = (seqs[id] || 0) + 1;
            live.onDelta(Object.assign({ tool_use_id: id, stream: 'stdout', text, seq: seqs[id], skipped: 0 }, extra || {}));
        },
        advance(ms) { clock.t += ms; for (const fn of Array.from(timers.values())) fn(); },
    };
}

const card = (p, id) => p.container.children.find((c) => c.getAttribute('data-tool-use-id') === id) || null;
const pane = (c) => c.querySelector('[data-testid="tlo-pane"]');
const status = (c) => c.querySelector('[data-testid="tlo-status"]');
const linesBox = (c) => c.querySelector('[data-testid="tlo-lines"]');
const shown = (c) => linesBox(c).children.map((l) => l.textContent);
const isHidden = (el) => !el || el.hasAttribute('hidden');

function rule(css, selector) {
    const esc = selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    const m = new RegExp('(?:^|\\})\\s*' + esc + '\\s*\\{([^}]*)\\}', 'm').exec(css);
    return m ? m[1] : '';
}

// ============================================================== the live pane (B6)

test('test_lo_pane_mounts_on_first_delta: no delta yet is part a\'s running card; the first delta mounts the pane', () => {
    const p = page();
    const c = p.mount('tu1');
    assert.equal(pane(c), null, 'no delta yet: no pane');
    assert.equal(status(c), null, 'no delta yet: no live words');
    p.send('tu1', 'hello\n');
    assert.ok(pane(c), 'the first delta mounts the pane');
    assert.deepEqual(shown(c), ['hello']);
    p.send('tu1', 'world\n');
    assert.equal(c.querySelectorAll('[data-testid="tlo-pane"]').length, 1, 'one pane per card, never two');
    assert.deepEqual(shown(c), ['hello', 'world']);
});

test('test_lo_pane_ansi_and_cr: colour codes are stripped; a carriage return rewrites the current line', () => {
    const p = page();
    const c = p.mount('tu1');
    p.send('tu1', '\x1b[1;32mgreen\x1b[0m plain\n');
    p.send('tu1', 'progress 10%\rprogress 50%\rprogress 100%\n');
    p.send('tu1', 'line a\r');                       // a CRLF cut in two by the read
    p.send('tu1', '\nline b\n');
    p.send('tu1', 'x\x1b[3');                        // a colour code cut in two by the read
    p.send('tu1', '1mred\x1b[0m\n');
    p.send('tu1', '\x1b]0;window title\x07after\n'); // a window-title code
    p.send('tu1', 'bell\x07 and back\bspace\n');      // other control characters
    p.send('tu1', 'win1\r\r\n');                     // CR CR LF (Windows text mode): the text stays
    p.send('tu1', 'win2\r\r');                       // CR CR at a frame's end, the LF in the next
    p.send('tu1', '\n');
    p.send('tu1', 'win3\r');                         // CR, then CR LF in the next frame
    p.send('tu1', '\r\n');
    p.send('tu1', 'old\r\rnew\n');                   // CR CR then text: the text still rewrites
    p.send('tu1', 'abc\r');                          // a lone CR, then the rewrite in the next delta
    p.send('tu1', 'xy');
    linesBox(c).fire('click');                        // the full pane: every line
    assert.deepEqual(shown(c), ['green plain', 'progress 100%', 'line a', 'line b', 'xred', 'after',
        'bell and backspace', 'win1', 'win2', 'win3', 'new', 'xy']);
});

test('test_lo_pane_keeps_last_2000: 50,000 lines keep the last 2,000, the count above them', () => {
    const p = page();
    const c = p.mount('tu1');
    for (let chunk = 0; chunk < 50; chunk += 1) {
        const rows = [];
        for (let k = 0; k < 1000; k += 1) rows.push('line ' + (chunk * 1000 + k));
        p.send('tu1', rows.join('\n') + '\n');
    }
    assert.deepEqual(shown(c), ['line 49995', 'line 49996', 'line 49997', 'line 49998', 'line 49999'],
        'inline: the last 5 lines');
    assert.ok(isHidden(c.querySelector('[data-testid="tlo-earlier"]')), 'the count shows in the full pane');
    c.querySelector('[data-testid="tlo-toggle"]').fire('click');
    const all = shown(c);
    assert.equal(all.length, 2000);
    assert.equal(all[0], 'line 48000');
    assert.equal(all[1999], 'line 49999');
    const earlier = c.querySelector('[data-testid="tlo-earlier"]');
    assert.ok(!isHidden(earlier));
    assert.equal(earlier.textContent, '48,000 earlier lines are not shown here');
    p.send('tu1', 'one\ntwo\n');                     // more while open: still bounded
    assert.equal(linesBox(c).children.length, 2000);
    assert.equal(shown(c)[1999], 'two');
    assert.equal(earlier.textContent, '48,002 earlier lines are not shown here');
    // one line over: the singular
    const c2 = p.mount('tu2');
    p.send('tu2', 'r\n'.repeat(2001));
    c2.querySelector('[data-testid="tlo-toggle"]').fire('click');
    assert.equal(c2.querySelector('[data-testid="tlo-earlier"]').textContent, '1 earlier line is not shown here');
});

test('test_lo_pane_long_line_is_cut: one huge line with no newline is cut; a rewrite starts it fresh', () => {
    const p = page();
    const c = p.mount('tu1');
    p.send('tu1', 'x'.repeat(100000));
    const line = shown(c)[0];
    assert.equal(line.length, 2003);
    assert.ok(line.endsWith('...'));
    p.send('tu1', '\rshort');
    assert.deepEqual(shown(c), ['short']);
});

test('test_lo_last_output_words: "last output 4 s ago" under the title, from the newest delta\'s arrival', () => {
    const p = page();
    const c = p.mount('tu1');
    p.send('tu1', 'hi\n');
    const s = status(c);
    const header = c.querySelector('.trc-header');
    assert.equal(c.children.indexOf(s), c.children.indexOf(header) + 1, 'the words sit right under the title');
    assert.equal(s.textContent, 'last output just now');
    p.advance(4000);
    assert.equal(s.textContent, 'last output 4 s ago');
    p.send('tu1', 'again\n');
    assert.equal(s.textContent, 'last output just now', 'the newest delta resets it');
    p.clock.t -= 30000;                                // a clock moved backwards
    p.advance(0);
    assert.equal(s.textContent, 'last output just now', 'never negative');
});

test('test_lo_quiet_note_boundary: 60 s quiet says so; 59 s does not', () => {
    const p = page();
    const c = p.mount('tu1');
    p.send('tu1', 'started\n');
    p.advance(59000);
    assert.equal(status(c).textContent, 'last output 59 s ago');
    assert.equal(status(c).getAttribute('data-tlo-quiet'), 'false');
    p.advance(1000);
    assert.equal(status(c).textContent, 'no output for 1 min -- still running');
    assert.equal(status(c).getAttribute('data-tlo-quiet'), 'true');
    p.advance(60000);
    assert.equal(status(c).textContent, 'no output for 2 min -- still running');
    p.advance(60 * 60000);
    assert.equal(status(c).textContent, 'no output for 1h 2m -- still running');
    p.send('tu1', 'alive\n');
    assert.equal(status(c).textContent, 'last output just now');
});

test('test_lo_tick_before_output: a silent command shows the quiet words and Stop, never an empty pane', () => {
    const p = page();
    const c = p.mount('tu1');
    p.live.onRunning({ tool_use_id: 'tu1', elapsed_ms: 10000 });
    assert.equal(status(c).textContent, 'no output yet');
    assert.ok(c.querySelector('[data-testid="tlo-stop"]'), 'Stop is there for a silent command too');
    assert.ok(isHidden(linesBox(c)), 'no output: no output box');
    assert.ok(isHidden(c.querySelector('[data-testid="tlo-toggle"]')));
    p.advance(49000);
    assert.equal(status(c).textContent, 'no output yet', '59 s since the call began');
    p.advance(1000);
    assert.equal(status(c).textContent, 'no output for 1 min -- still running', '60 s since the call began');
    p.send('tu1', 'finally\n');
    assert.ok(!isHidden(linesBox(c)));
    assert.deepEqual(shown(c), ['finally']);
    assert.equal(status(c).textContent, 'last output just now');
});

test('test_lo_tick_sets_the_title_clock: the server\'s elapsed time corrects the card\'s timer', (t) => {
    t.mock.timers.enable({ apis: ['setInterval', 'Date'], now: 5000000 });
    const p = page();
    const c = TRC.mountToolResultCard(p.container, { toolUseId: 'tu1', toolName: 'bash',
        toolInput: { command: 'make', description: 'Build it' }, startedAt: Date.now() });
    const elapsed = c.querySelector('[data-trc-elapsed]');
    assert.ok(elapsed, 'part a drew a clock');
    p.live.onRunning({ tool_use_id: 'tu1', elapsed_ms: 134000 });
    assert.equal(elapsed.textContent, ' -- 2m 14s');
    t.mock.timers.tick(1000);
    assert.equal(elapsed.textContent, ' -- 2m 15s', 'the title keeps ticking from the server\'s start');
    window.ToolCardTitle.stopElapsedTicker(c);
    // a card that never had a clock (a reloaded page) gets none from a tick
    const bare = TRC.mountToolResultCard(p.container, { toolUseId: 'tu2', toolName: 'bash',
        toolInput: { command: 'make' } });
    p.live.onRunning({ tool_use_id: 'tu2', elapsed_ms: 5000 });
    assert.equal(bare.querySelector('[data-trc-elapsed]'), null);
});

test('test_lo_pane_sticky_scroll: scrolled up, no jump to the bottom; at the bottom, it follows', () => {
    const p = page();
    const c = p.mount('tu1');
    p.send('tu1', 'a\n'.repeat(50));
    c.querySelector('[data-testid="tlo-toggle"]').fire('click');
    const box = linesBox(c);
    assert.equal(box.scrollTop, box.scrollHeight, 'opening lands at the newest line');
    p.send('tu1', 'b\n'.repeat(10));
    assert.equal(box.scrollTop, box.scrollHeight, 'at the bottom: follows');
    box.scrollTop = 120;                               // the person scrolled up to read
    p.send('tu1', 'c\n'.repeat(10));
    assert.equal(box.scrollTop, 120, 'scrolled up: stays where the person is reading');
    box.scrollTop = box.scrollHeight - box.clientHeight;   // back at the bottom
    p.send('tu1', 'd\n'.repeat(10));
    assert.equal(box.scrollTop, box.scrollHeight, 'back at the bottom: follows again');
});

test('test_lo_pane_open_by_click_or_enter: click or Enter opens the full pane; Show less closes it', () => {
    const p = page();
    const c = p.mount('tu1');
    p.send('tu1', 'one\ntwo\nthree\nfour\nfive\nsix\nseven\n');
    const pn = pane(c);
    const toggle = c.querySelector('[data-testid="tlo-toggle"]');
    assert.equal(pn.getAttribute('data-tlo-open'), 'false');
    assert.equal(toggle.textContent, 'Show all output');
    assert.equal(toggle.getAttribute('aria-expanded'), 'false');
    assert.equal(toggle.getAttribute('aria-controls'), linesBox(c).getAttribute('id'));
    assert.deepEqual(shown(c), ['three', 'four', 'five', 'six', 'seven']);
    linesBox(c).fire('click');
    assert.equal(pn.getAttribute('data-tlo-open'), 'true');
    assert.equal(toggle.textContent, 'Show less');
    assert.equal(toggle.getAttribute('aria-expanded'), 'true');
    assert.equal(shown(c).length, 7);
    linesBox(c).fire('click');                          // a click inside the open pane (selecting text) keeps it open
    assert.equal(pn.getAttribute('data-tlo-open'), 'true');
    toggle.fire('click');
    assert.equal(pn.getAttribute('data-tlo-open'), 'false');
    assert.equal(shown(c).length, 5);
    const tab = linesBox(c).fire('keydown', { key: 'Tab' });
    assert.equal(tab.defaultPrevented, false, 'other keys keep their meaning');
    assert.equal(pn.getAttribute('data-tlo-open'), 'false');
    const enter = linesBox(c).fire('keydown', { key: 'Enter' });
    assert.equal(enter.defaultPrevented, true);
    assert.equal(pn.getAttribute('data-tlo-open'), 'true');
    assert.equal(linesBox(c).getAttribute('tabindex'), '0', 'reachable by keyboard');
});

test('test_lo_parallel_calls_separate: two running cards, two panes, never mixed', () => {
    const p = page();
    const a = p.mount('tuA');
    const b = p.mount('tuB');
    p.send('tuA', 'from a 1\n');
    p.send('tuB', 'from b 1\n', { stream: 'stderr' });
    p.send('tuA', 'from a 2\n');
    assert.deepEqual(shown(a), ['from a 1', 'from a 2']);
    assert.deepEqual(shown(b), ['from b 1']);
    p.advance(3000);
    p.send('tuB', 'from b 2\n');
    assert.equal(status(a).textContent, 'last output 3 s ago');
    assert.equal(status(b).textContent, 'last output just now');
    a.querySelector('[data-testid="tlo-toggle"]').fire('click');
    assert.equal(pane(b).getAttribute('data-tlo-open'), 'false', 'opening one never opens the other');
    assert.notEqual(linesBox(a).getAttribute('id'), linesBox(b).getAttribute('id'));
});

test('test_lo_pane_gives_way_to_result: the result replaces the live pane with today\'s result view', () => {
    const p = page();
    p.mount('tu1');
    p.send('tu1', 'working\n');
    assert.equal(p.timers.size, 1, 'one clock for the live words');
    const done = TRC.resolveToolResultCard(p.container, { toolUseId: 'tu1', content: 'all of the output', isError: false });
    assert.equal(done.getAttribute('data-state'), 'complete');
    assert.equal(pane(done), null);
    assert.equal(status(done), null);
    p.advance(1000);
    assert.equal(p.timers.size, 0, 'the live words stop when their card leaves the page');
    p.send('tu1', 'late\n');                           // never sent after the result; ignored if it were
    assert.equal(pane(done), null, 'a delta after the result never draws on the result card');
    assert.equal(p.timers.size, 0);
});

test('test_lo_card_stop_is_turn_stop: Stop on the card is the composer\'s Stop -- same function, same words', async () => {
    const p = page();
    const c = p.mount('tu1');
    p.send('tu1', 'running\n');
    const stop = c.querySelector('[data-testid="tlo-stop"]');
    const composer = (INDEX.match(/<button id="stop-btn"[^>]*>/) || [''])[0];
    assert.match(composer, /onclick="stopGeneration\(\)"/, 'the composer Stop calls stopGeneration()');
    const composerLabel = (composer.match(/aria-label="([^"]*)"/) || [])[1];
    assert.equal(stop.getAttribute('aria-label'), composerLabel, 'the same words as the composer Stop');
    assert.equal(stop.getAttribute('title'), composerLabel);
    assert.equal(stop.getAttribute('type'), 'button');
    assert.equal(stop.textContent, 'Stop');
    stop.fire('click');
    assert.equal(p.stops.length, 1, 'stopGeneration was called');
    assert.deepEqual(p.stops[0], [], 'with nothing of its own: the whole turn stops, as from the composer');
    assert.ok(stop.hasAttribute('disabled'));
    assert.equal(stop.textContent, 'Stopping');
    stop.fire('click');
    assert.equal(p.stops.length, 1, 'a second press sends nothing more');
    await new Promise((r) => setImmediate(r));
    assert.ok(stop.hasAttribute('disabled'), 'a Stop that got through stays pressed');
});

test('test_lo_card_stop_tries_again_when_unheard: a Stop the server never heard can be pressed again', async () => {
    const p = page({ stopResult: { ok: false } });
    const c = p.mount('tu1');
    p.send('tu1', 'running\n');
    const stop = c.querySelector('[data-testid="tlo-stop"]');
    stop.fire('click');
    await new Promise((r) => setImmediate(r));
    assert.ok(!stop.hasAttribute('disabled'));
    assert.equal(stop.textContent, 'Stop');
    stop.fire('click');
    assert.equal(p.stops.length, 2);
});

test('test_lo_card_stop_absent_without_the_turn_stop: no turn Stop on the page, no dead button', () => {
    const p = page({ noStop: true });
    const c = p.mount('tu1');
    p.send('tu1', 'running\n');
    assert.ok(pane(c));
    assert.equal(c.querySelector('[data-testid="tlo-stop"]'), null);
});

test('test_lo_pane_text_only: output with HTML shows as text, never markup', () => {
    innerHtmlWrites = 0;
    const p = page();
    const c = p.mount('tu1');
    const evil = '<img src=x onerror=alert(1)><b>bold</b> &amp; done';
    p.send('tu1', evil + '\n');
    p.send('tu1', '<script>alert(2)</script>', { stream: 'stderr' });
    linesBox(c).fire('click');
    assert.deepEqual(shown(c), [evil, '<script>alert(2)</script>']);
    assert.equal(innerHtmlWrites, 0, 'nothing was written as HTML');
    assert.equal(/\.innerHTML\s*=|insertAdjacentHTML|outerHTML|document\.write/.test(noComments(LIVE_SRC)), false,
        'the pane has no HTML-writing call at all');
});

test('test_lo_pane_stderr_colour: error output is in the error colour, with a mark that is not colour alone', () => {
    const p = page();
    const c = p.mount('tu1');
    p.send('tu1', 'fine\n');
    p.send('tu1', 'boom\n', { stream: 'stderr' });
    p.send('tu1', 'odd\n', { stream: 'weird' });      // an unknown stream reads as normal output
    const [ok, bad, odd] = linesBox(c).children;
    assert.equal(ok.getAttribute('data-tlo-stream'), null);
    assert.equal(bad.getAttribute('data-tlo-stream'), 'stderr');
    assert.equal(odd.getAttribute('data-tlo-stream'), null);
    const errRule = rule(LIVE_CSS, '.tlo-line[data-tlo-stream="stderr"]');
    assert.match(errRule, /color:\s*var\(--tlo-error\)/);
    assert.match(errRule, /border-left:[^;]*var\(--tlo-error-mark\)/, 'a bar beside the line, not colour alone');
    assert.match(rule(LIVE_CSS, '.tlo'), /--tlo-error:\s*var\(--rose-300/, 'the error colour is the rose token');
});

test('test_lo_pane_skipped_note: a skipped delta adds the note; a gap does too; a repeat is ignored', () => {
    const p = page();
    const c = p.mount('tu1');
    p.send('tu1', 'abc');
    const note = c.querySelector('[data-testid="tlo-skipped"]');
    assert.ok(isHidden(note));
    p.send('tu1', 'tail of a flood\n', { skipped: 50000 });
    assert.ok(!isHidden(note));
    assert.equal(note.textContent, 'some output was too fast to show live');
    assert.deepEqual(shown(c), ['abc', 'tail of a flood'], 'the skipped text starts its own line');
    // a gap in the numbers
    const c2 = p.mount('tu2');
    p.live.onDelta({ tool_use_id: 'tu2', stream: 'stdout', text: 'one\n', seq: 1, skipped: 0 });
    assert.ok(isHidden(c2.querySelector('[data-testid="tlo-skipped"]')));
    p.live.onDelta({ tool_use_id: 'tu2', stream: 'stdout', text: 'three\n', seq: 3, skipped: 0 });
    assert.ok(!isHidden(c2.querySelector('[data-testid="tlo-skipped"]')));
    // a repeat of a number already drawn
    p.live.onDelta({ tool_use_id: 'tu2', stream: 'stdout', text: 'three\n', seq: 3, skipped: 0 });
    assert.deepEqual(shown(c2), ['one', 'three']);
});

test('test_lo_pane_delta_before_mount: a delta for a card not yet mounted is held, never thrown', () => {
    const p = page();
    assert.doesNotThrow(() => p.send('tuX', 'early\n'));
    assert.equal(document.body.querySelectorAll('[data-testid="tlo-pane"]').length, 0);
    const c = p.mount('tuX');
    p.send('tuX', 'late\n');
    assert.deepEqual(shown(c), ['early', 'late'], 'what was held is drawn with the next delta');
    // nothing a frame can carry ever throws or draws
    for (const junk of [null, undefined, 7, 'x', {}, { tool_use_id: 5, text: 'a' }, { tool_use_id: '', text: 'a' },
        { tool_use_id: 'tuX', text: 42 }, { tool_use_id: 'tuX' }]) {
        assert.doesNotThrow(() => p.live.onDelta(junk));
    }
    for (const junk of [null, {}, { tool_use_id: 'tuX', elapsed_ms: 'soon' }, { tool_use_id: 'tuX', elapsed_ms: -5 }]) {
        assert.doesNotThrow(() => p.live.onRunning(junk));
    }
    assert.deepEqual(shown(c), ['early', 'late']);
    // a page whose DOM throws never breaks the stream
    const saved = document.querySelectorAll;
    document.querySelectorAll = () => { throw new Error('boom'); };
    try {
        assert.doesNotThrow(() => p.send('tuY', 'x\n'));
        assert.doesNotThrow(() => p.live.onRunning({ tool_use_id: 'tuY', elapsed_ms: 1 }));
    } finally { document.querySelectorAll = saved; }
});

test('test_lo_pane_follows_a_redrawn_card: a card drawn again while running gets its pane back', () => {
    const p = page();
    const c = p.mount('tu1');
    p.send('tu1', 'one\n');
    c.remove();                                        // the chat was drawn again (another chat and back)
    p.advance(1000);
    assert.equal(p.timers.size, 1, 'a card off the page: one clock, looking for its card');
    const again = p.mount('tu1');
    p.advance(1000);                                   // the clock finds the new card: the pane is back
    assert.deepEqual(shown(again), ['one']);
    p.send('tu1', 'two\n');
    assert.deepEqual(shown(again), ['one', 'two']);
    assert.equal(again.querySelectorAll('[data-testid="tlo-pane"]').length, 1);
    assert.equal(p.timers.size, 1);
});

test('test_lo_pane_390px: at most 40% of the screen high, lines wrap, the page never scrolls sideways, 44 px targets', () => {
    const lines = rule(LIVE_CSS, '.tlo-lines');
    assert.match(lines, /white-space:\s*pre-wrap/);
    assert.match(lines, /overflow-wrap:\s*anywhere/);
    assert.match(lines, /max-width:\s*100%/);
    assert.match(lines, /min-width:\s*0/);
    assert.match(lines, /overflow-x:\s*hidden/);
    assert.match(rule(LIVE_CSS, '.tlo'), /min-width:\s*0/);
    const open = rule(LIVE_CSS, '.tlo[data-tlo-open="true"] .tlo-lines');
    assert.match(open, /max-height:\s*var\(--tlo-max-height\)/);
    assert.match(open, /overflow-y:\s*auto/);
    assert.match(rule(LIVE_CSS, '.tlo'), /--tlo-max-height:\s*min\(40vh,/, 'never more than 40% of the screen');
    const phone = (LIVE_CSS.match(/@media \(pointer: coarse\), \(max-width: 640px\) \{([\s\S]*?)\n\}/) || [])[1] || '';
    assert.match(phone, /\.tlo-stop,\s*\.tlo-toggle\s*\{[^}]*min-height:\s*44px/);
    assert.match(phone, /\.tlo-stop,\s*\.tlo-toggle\s*\{[^}]*min-width:\s*44px/);
    assert.match(phone, /--tlo-max-height:\s*40dvh/);
    assert.match(rule(LIVE_CSS, '.tlo-actions'), /flex-wrap:\s*wrap/);
    assert.match(LIVE_CSS, /\.tlo-stop:focus-visible[^{]*\{[^}]*outline/);
    assert.match(LIVE_CSS, /\.tlo-lines:focus-visible[^{]*\{[^}]*outline/);
    // a 1,900-character word on a 390 px page, the line is one wrapped element inside the box
    const p = page();
    const c = p.mount('tu1');
    p.send('tu1', 'w'.repeat(1900) + '\n');
    assert.equal(linesBox(c).children.length, 1);
});

test('test_lo_pane_note_words_are_true: the notes promise nothing the result may not hold (b2 review F1)', () => {
    // A result of 10,000 characters or more is stored and its card shows a short summary
    // (server/engine_rebuild/result_show.py), so the notes never say the result has it all.
    const p = page();
    const c = p.mount('tu1');
    p.send('tu1', 'r\n'.repeat(2003), { skipped: 10 });
    c.querySelector('[data-testid="tlo-toggle"]').fire('click');
    assert.equal(c.querySelector('[data-testid="tlo-skipped"]').textContent, 'some output was too fast to show live');
    assert.equal(c.querySelector('[data-testid="tlo-earlier"]').textContent, '3 earlier lines are not shown here');
    const code = noComments(LIVE_SRC);
    assert.equal(/arrives|in the result|full output/i.test(code), false, 'no promise about the result in the words');
});

test('test_lo_pane_phone_closed_bound: 5 closed lines of 2,000 characters at 390 px stay under 40% of the screen', () => {
    // No layout engine here: this models the box from the stylesheet's own rules. A phone
    // of 390 x 844 px; the body text 0.6875rem (11 px) at 1.5 leading = 16.5 px a row; a
    // monospace character about 0.6 em wide; the box's padding 0.5rem and a 1 px border.
    const SCREEN_H = 844, CONTENT_W = 390 - 2 * 12 - 2 * 12, ROW = 16.5, CHAR_W = 0.6 * 11;
    const BOUND = 0.4 * SCREEN_H;
    const p = page();
    const c = p.mount('tu1');
    for (let k = 0; k < 5; k += 1) p.send('tu1', String(k).repeat(2000) + '\n');
    const pn = pane(c);
    assert.equal(pn.getAttribute('data-tlo-open'), 'false', 'closed');
    const els = linesBox(c).children;
    assert.equal(els.length, 5);
    assert.ok(els.every((el) => el.textContent.length === 2000), 'each closed line holds its whole text (cut by the CSS, not the data)');
    assert.ok(!isHidden(c.querySelector('[data-testid="tlo-toggle"]')), 'a way to open the full pane is always there');
    // the closed line: one row each, its end cut with an ellipsis
    const closedLine = rule(LIVE_CSS, '.tlo:not([data-tlo-open="true"]) .tlo-line');
    const oneRow = /white-space:\s*(pre|nowrap)\b/.test(closedLine) && /overflow:\s*hidden/.test(closedLine)
        && /text-overflow:\s*ellipsis/.test(closedLine);
    const rowsPerLine = oneRow ? 1 : Math.ceil((2000 * CHAR_W) / CONTENT_W);
    const closedBox = 5 * rowsPerLine * ROW + 16 + 2;
    assert.ok(closedBox <= BOUND, 'the closed box is ' + closedBox + ' px high; the bound is ' + BOUND + ' px');
    // the whole pane, open or closed (notes, lines and buttons together), is bounded too
    const whole = rule(LIVE_CSS, '.tlo');
    assert.match(whole, /display:\s*flex/);
    assert.match(whole, /flex-direction:\s*column/);
    assert.match(whole, /max-height:\s*var\(--tlo-max-height\)/, 'the pane as a whole is at most the bound');
    assert.match(rule(LIVE_CSS, '.tlo-lines'), /min-height:\s*0/, 'the lines give way to the notes and buttons');
    const phone = (LIVE_CSS.match(/@media \(pointer: coarse\), \(max-width: 640px\) \{([\s\S]*?)\n\}/) || [])[1] || '';
    assert.match(phone, /--tlo-max-height:\s*40dvh/, '40% of the screen on a phone');
    // the copy left on the page at a turn's end keeps the same closed bound (no other rule widens it)
    assert.equal(/\.tlo\[data-tlo-inert="true"\][^{]*\.tlo-line\s*\{[^}]*white-space/.test(LIVE_CSS), false);
});

test('test_lo_card_stop_words_from_the_stop_controller: the Stop\'s words are the stop controller\'s, never a copy', () => {
    const p = page();
    const c = p.mount('tu1');
    p.send('tu1', 'running\n');
    const stop = c.querySelector('[data-testid="tlo-stop"]');
    assert.equal(stop.getAttribute('aria-label'), STOP.BUTTON_LABEL);
    stop.fire('click');
    assert.equal(stop.getAttribute('aria-label'), STOP.WORDS.pressed);
    assert.equal(stop.textContent, STOP.WORDS.pressed);
    assert.match(LIVE_SRC, LIVE_IMPORT, 'the pane imports them from stop-controller.js');
    const code = noComments(LIVE_SRC);
    assert.equal(code.includes("'" + STOP.BUTTON_LABEL + "'"), false, 'no copy of the label');
    assert.equal(code.includes("'" + STOP.WORDS.pressed + "'"), false, 'no copy of the pressed words');
});

test('test_lo_pane_releases_lines_on_result: a call\'s stored lines go when its result lands, on or off the page', () => {
    const p = page();
    p.mount('tu1');
    p.send('tu1', 'line\n'.repeat(2000));
    assert.equal(p.live.followed(), 1);
    TRC.resolveToolResultCard(p.container, { toolUseId: 'tu1', content: 'stored, summary shown', isError: false });
    p.advance(1000);                                    // no late frame: the clock sees the result
    assert.equal(p.live.followed(), 0, 'released at the result, not at a late frame');
    assert.equal(p.timers.size, 0);
    // off the page when the result lands (another chat), then the chat is drawn again
    const c2 = p.mount('tu2');
    p.send('tu2', 'a\n');
    c2.remove();
    p.advance(1000);
    TRC.resolveToolResultCard(p.container, { toolUseId: 'tu2', content: 'done', isError: false });
    p.advance(1000);
    assert.equal(p.live.followed(), 0, 'the redrawn chat shows the result: released');
    assert.equal(p.timers.size, 0);
    // off the page with no live event for 60 s (the server ticks every 10 s while a call runs)
    const c3 = p.mount('tu3');
    p.send('tu3', 'a\n');
    c3.remove();
    p.advance(59000);
    assert.equal(p.live.followed(), 1, '59 s: still held');
    p.advance(1000);
    assert.equal(p.live.followed(), 0, '60 s with no event and no card: released');
    assert.equal(p.timers.size, 0);
    // 70 calls in one turn, each with its result: none is held
    for (let k = 0; k < 70; k += 1) {
        p.mount('m' + k);
        p.send('m' + k, 'x\n'.repeat(100));
    }
    assert.ok(p.live.followed() <= 64, 'never more than 64 followed');
    for (let k = 0; k < 70; k += 1) TRC.resolveToolResultCard(p.container, { toolUseId: 'm' + k, content: 'ok', isError: false });
    p.advance(1000);
    assert.equal(p.live.followed(), 0);
    assert.equal(p.timers.size, 0);
});

test('test_lo_pane_copied_card_is_inert: a card copied at the turn\'s end keeps its lines as plain text, no dead buttons', () => {
    // session-lifecycle.js:91-95 copies every card (cloneNode) at the turn's end and puts the
    // copies back; after a Stop the stopped call's result never reached this page, so its
    // running card -- pane and all -- is copied, without the pane's listeners.
    for (const firstSeenBy of ['clock', 'frame']) {
        const p = page();
        const c = p.mount('tu1');
        p.send('tu1', 'one\ntwo\n');
        const copy = c.cloneNode(true);
        p.container.removeChild(c);
        p.container.appendChild(copy);
        if (firstSeenBy === 'clock') p.advance(1000); else p.send('tu1', 'late\n');
        assert.equal(copy.querySelectorAll('[data-testid="tlo-pane"]').length, 1, firstSeenBy + ': never a second pane');
        assert.equal(copy.querySelector('[data-testid="tlo-stop"]'), null, firstSeenBy + ': no dead Stop');
        assert.equal(copy.querySelector('[data-testid="tlo-toggle"]'), null, firstSeenBy + ': no dead toggle');
        assert.equal(copy.querySelector('[data-testid="tlo-status"]'), null, firstSeenBy + ': no frozen "last output" words');
        assert.deepEqual(shown(copy), ['one', 'two'], firstSeenBy + ': the last lines stay, as text');
        assert.equal(linesBox(copy).getAttribute('tabindex'), null, firstSeenBy + ': not a dead keyboard stop');
        assert.equal(pane(copy).getAttribute('data-tlo-inert'), 'true');
        p.send('tu1', 'later\n');
        p.advance(1000);
        assert.equal(copy.querySelectorAll('[data-testid="tlo-pane"]').length, 1, firstSeenBy + ': a later frame builds nothing');
        assert.deepEqual(shown(copy), ['one', 'two']);
        assert.equal(p.live.followed(), 0);
        assert.equal(p.timers.size, 0);
    }
    assert.match(rule(LIVE_CSS, '.tlo[data-tlo-inert="true"] .tlo-lines'), /cursor:\s*auto/);
    // a silent command (ticks only, no output) copied: nothing of the pane is left, not an empty box
    const p = page();
    const c = p.mount('tuS');
    p.live.onRunning({ tool_use_id: 'tuS', elapsed_ms: 10000 });
    const copy = c.cloneNode(true);
    p.container.removeChild(c);
    p.container.appendChild(copy);
    p.advance(1000);
    assert.equal(pane(copy), null);
    assert.equal(status(copy), null);
    assert.equal(p.live.followed(), 0);
});

test('test_lo_pane_wired: the stream client hands both events to the module; its stylesheet is on the page', () => {
    assert.match(CLIENT, /^import \{ ToolLiveOutput \} from '\.\.\/components\/tool-live-output\.js';/m);
    assert.match(CLIENT, /case 'tool_output_delta': ToolLiveOutput\.onDelta\(data\); break;/);
    assert.match(CLIENT, /case 'tool_running': ToolLiveOutput\.onRunning\(data\); break;/);
    assert.match(INDEX, /<link rel="stylesheet" href="js\/components\/tool-live-output\.css">/);
    assert.match(LIVE_SRC, /^export \{ ToolLiveOutput, createToolLiveOutput \};$/m);
});
