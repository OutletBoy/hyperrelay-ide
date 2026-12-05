/*
 * liveout part a -- the command card says what the command does, with a running timer,
 * the whole command one click away, PowerShell's row, and the approval card's label.
 *
 * Run by tests/test_liveout_a.py (`node --test tests/test_liveout_a_card.js`).
 * Plan: docs/PLANS/ide-product/2026-11-26-liveout-every-command-says-what-it-does-and-shows-output-live.md
 * (Part a, A3-A5, and its Inputs table: every row here is named after that table).
 *
 * The REAL page files are loaded (export-strip + eval, the pattern of
 * tests/test_tool_result_card.js): js/components/tool-card-title.js, then
 * js/components/tool-result-card.js and js/components/rebuild-approval-card.js. A small
 * DOM below stands in for the browser (no jsdom on this machine); node:test's mock timers
 * stand in for the clock. No layout engine exists here, so the 390 px case pins the CSS
 * rules that keep a title on one line and every row inside the card.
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

// ============================================================== a small DOM

const decode = (s) => String(s)
    .replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'").replace(/&amp;/g, '&');

const byId = Object.create(null);
const created = [];   // every element the page code built, so a test can see how text went in

function makeEl(tag) {
    const el = {
        tagName: String(tag || 'div').toUpperCase(),
        className: '', title: '', children: [], parentNode: null, isConnected: true,
        _attrs: {}, _text: '', _html: '', innerHTMLWrites: 0, adjacent: [],
        get textContent() { return this._text; },
        set textContent(v) { this._text = String(v); },
        get innerHTML() { return this._html; },
        set innerHTML(v) { this.innerHTMLWrites += 1; this._html = String(v); },
        setAttribute(k, v) { this._attrs[k] = String(v); if (k === 'id') byId[v] = this; },
        getAttribute(k) { return Object.prototype.hasOwnProperty.call(this._attrs, k) ? this._attrs[k] : null; },
        hasAttribute(k) { return Object.prototype.hasOwnProperty.call(this._attrs, k); },
        appendChild(c) { c.parentNode = this; this.children.push(c); return c; },
        removeChild(c) { const i = this.children.indexOf(c); if (i >= 0) this.children.splice(i, 1); c.parentNode = null; c.isConnected = false; },
        remove() { if (this.parentNode) this.parentNode.removeChild(this); else this.isConnected = false; },
        addEventListener() {},
        insertAdjacentElement(pos, node) { this.adjacent.push([pos, node]); return node; },
        querySelectorAll() { return []; },
        classList: { add() {}, remove() {}, contains() { return false; } },
        // The browser's serializer, as far as the title needs it: text escaped (& < >),
        // attribute values escaped (& " < >), an innerHTML write copied raw.
        get outerHTML() {
            const tag = this.tagName.toLowerCase();
            const attr = (v) => String(v).replace(/&/g, '&amp;').replace(/"/g, '&quot;')
                .replace(/</g, '&lt;').replace(/>/g, '&gt;');
            const text = (v) => String(v).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
            let open = '<' + tag + (this.className ? ' class="' + attr(this.className) + '"' : '');
            for (const [k, v] of Object.entries(this._attrs)) open += ' ' + k + '="' + attr(v) + '"';
            const inner = this.innerHTMLWrites ? this._html : text(this._text) + this.children.map((c) => c.outerHTML).join('');
            return open + '>' + inner + '</' + tag + '>';
        },
    };
    created.push(el);
    // A card built from HTML: its attributes come from its first tag, and the one live
    // child the timer writes to (data-trc-elapsed) is a real element with textContent.
    el.insertAdjacentHTML = function (pos, html) {
        const card = makeEl('div');
        card.html = html;
        const head = (html.match(/<div\b[^>]*>/) || [''])[0];
        for (const m of head.matchAll(/\b([a-z][a-z0-9-]*)="([^"]*)"/g)) card.setAttribute(m[1], decode(m[2]));
        if (/data-trc-elapsed/.test(html)) {
            card._elapsed = makeEl('span');
            card._elapsed._text = decode((html.match(/data-trc-elapsed[^>]*>([^<]*)</) || ['', ''])[1]);
        }
        const target = (pos === 'afterend' || pos === 'beforebegin') ? this.parentNode : this;
        card.parentNode = target;
        const at = pos === 'afterend' ? target.children.indexOf(this) + 1
            : pos === 'beforebegin' ? target.children.indexOf(this) : target.children.length;
        target.children.splice(at, 0, card);
        return card;
    };
    el.querySelector = function (sel) {
        if (sel === '[data-trc-elapsed]') return this._elapsed || null;
        if (sel === '.rac-payload') return this._payload || null;
        const m = /^\[data-tool-use-id="(.*)"\]$/.exec(sel);
        if (m) return this.children.find((c) => c.getAttribute('data-tool-use-id') === m[1].replace(/\\(.)/g, '$1')) || null;
        return null;
    };
    return el;
}

global.window = { matchMedia() { return { matches: false, addEventListener() {}, removeEventListener() {} }; } };
global.document = {
    createElement: (t) => makeEl(t),
    getElementById: (id) => byId[id] || null,
    addEventListener() {},
};

// The approval card's root, found by id after insertAdjacentHTML, carries its payload div.
function approvalContainer() {
    const c = makeEl('div');
    const inner = c.insertAdjacentHTML.bind(c);
    c.insertAdjacentHTML = (pos, html) => {
        const card = inner(pos, html);
        const id = (html.match(/<div id="([^"]+)"/) || [])[1];
        if (id) byId[id] = card;
        card._payload = makeEl('div');
        return card;
    };
    return c;
}

// ============================================================== the real files

eval(stripExports(read('js', 'components', 'tool-card-title.js')));
eval(stripExports(read('js', 'components', 'tool-result-card.js')));
eval(stripExports(read('js', 'components', 'approval-card-shell.js')));   // S5 fix-1: the shell lines
eval(stripExports(read('js', 'components', 'rebuild-approval-card.js')));
const TCT = window.ToolCardTitle;
const TRC = window.ToolResultCardRenderer;
const RAC = window.RebuildApprovalCard;
const CARD_CSS = read('js', 'components', 'tool-result-card.css');
const RAC_CSS = read('js', 'components', 'rebuild-approval-card.css');

// ============================================================== helpers

function titleOf(html) {
    const m = html.match(/<span class="trc-cmd-title [^"]*"[^>]*>([^<]*)<\/span>(?:<span class="trc-elapsed[^"]*"[^>]*>([^<]*)<\/span>)?/);
    if (!m) return null;
    const words = decode(m[1].replace(/<[^>]+>/g, ''));
    return m[2] ? words + decode(m[2]) : words;
}
const titleAttrOf = (html) => decode((html.match(/class="[^"]*trc-cmd-title-wrap[^"]*"[^>]*\btitle="([^"]*)"/) || ['', ''])[1]);
const render = (over) => TRC.renderToolResultCardHtml(Object.assign({ toolUseId: 't1', toolName: 'bash', state: 'complete', content: 'ok' }, over));
const input = (description, command) => {
    const o = { command: command === undefined ? 'npm test' : command };
    if (description !== undefined) o.description = description;
    return o;
};

function mount(t, spec, startedAt) {
    const box = makeEl('div');
    const card = TRC.mountToolResultCard(box, Object.assign({ toolUseId: 'c1', toolName: 'bash', toolInput: input('Run the parser tests') },
        spec, startedAt === undefined ? {} : { startedAt }));
    return { box, card };
}

function renderApproval(eventData) {
    const box = approvalContainer();
    RAC.renderApprovalCard(Object.assign({ session_id: 's', tool_use_id: 'u1', tool_name: 'bash' }, eventData), box);
    const card = box.children[box.children.length - 1];
    const says = card._payload.adjacent.map(([pos, node]) => ({ pos, node }))
        .filter(({ node }) => node.className === 'rac-model-says');
    const payloadHtml = (card.html.match(/<div class="rac-payload">([\s\S]*?)<\/div>\s*<div class="rac-steer"/) || ['', ''])[1];
    return { card, says, payloadHtml };
}

// ============================================================== the module surface

test('the title module is reachable on window and the cards still load', () => {
    assert.equal(typeof TCT.cleanLabel, 'function');
    assert.equal(typeof TCT.renderTitleHtml, 'function');
    assert.equal(typeof TRC.mountToolResultCard, 'function');
    assert.equal(typeof RAC.renderApprovalCard, 'function');
});

// ============================================================== the label (A3)

test('test_lo_no_label_falls_back_to_command', () => {
    const long = 'x'.repeat(100);
    assert.equal(titleOf(render({ toolInput: input(undefined, 'npm test\nnpm run lint') })), 'Ran: npm test');
    const cut = titleOf(render({ toolInput: input(undefined, long) }));
    assert.equal(cut, 'Ran: ' + 'x'.repeat(77) + '...');
    // a leading blank line never makes an empty title
    assert.equal(titleOf(render({ toolInput: input(undefined, '\n\n  ls -la\n') })), 'Ran: ls -la');
    // the neighbour: a label wins over the command
    assert.equal(titleOf(render({ toolInput: input('List the files', 'ls -la') })), 'Ran: List the files');
});

test('test_lo_label_not_a_string_is_missing', () => {
    for (const bad of [42, { a: 1 }, null, ['x'], true]) {
        assert.equal(titleOf(render({ toolInput: input(bad, 'ls -la') })), 'Ran: ls -la', JSON.stringify(bad));
    }
    assert.equal(TCT.cleanLabel(42), null);
    assert.deepEqual(TCT.cleanLabel('List the files'), { text: 'List the files', full: 'List the files' });
});

test('test_lo_label_long_or_multiline_is_one_line', () => {
    for (const blank of ['', '   ', '\n\t\n']) {
        assert.equal(TCT.cleanLabel(blank), null);
        assert.equal(titleOf(render({ toolInput: input(blank, 'ls') })), 'Ran: ls');
    }
    const huge = 'word '.repeat(1000).trim();          // 4,999 characters
    const html = render({ toolInput: input(huge) });
    const words = titleOf(html).slice('Ran: '.length);
    assert.equal(Array.from(words).length, 120);
    assert.ok(words.endsWith('...'));
    assert.equal(titleAttrOf(html), huge, 'the whole label is in the title attribute');
    assert.equal(titleOf(render({ toolInput: input('Find the config\nthen read it\r\nnow') })), 'Ran: Find the config then read it now');
    // exactly 120 is not cut; 121 is
    assert.equal(TCT.cleanLabel('a'.repeat(120)).text, 'a'.repeat(120));
    assert.equal(Array.from(TCT.cleanLabel('a'.repeat(121)).text).length, 120);
});

test('a cut never splits a character in two, and direction-override marks are dropped', () => {
    const emoji = 'a'.repeat(116) + '\u{1F600}\u{1F600}\u{1F600}\u{1F600}\u{1F600}';
    const text = TCT.cleanLabel(emoji).text;
    assert.ok(!/[\uD800-\uDBFF](?![\uDC00-\uDFFF])/.test(text), 'no lone high surrogate');
    // a label cannot reverse how the rest of the line reads
    const RLO = String.fromCharCode(0x202E), PDF = String.fromCharCode(0x202C), LRI = String.fromCharCode(0x2066);
    assert.equal(TCT.cleanLabel('List ' + RLO + 'selif' + PDF + ' the files').text, 'List selif the files');
    assert.equal(TCT.cleanLabel(RLO + LRI), null);
});

test('test_lo_label_html_is_text', () => {
    const evil = '<img src=x onerror="alert(1)">';
    const before = created.length;
    const html = render({ toolInput: input(evil) });
    assert.ok(!html.includes('<img'), 'the label reached the page as markup');
    assert.equal(titleOf(html), 'Ran: ' + evil);
    assert.equal(titleAttrOf(html), evil);
    // fix 1 NIT-1: the title is built as elements -- the words through textContent, the
    // whole label through setAttribute -- never an innerHTML write, never a markup string
    const mine = created.slice(before);
    const words = mine.find((el) => /^trc-cmd-title /.test(el.className));
    const wrap = mine.find((el) => /^trc-cmd-title-wrap/.test(el.className));
    assert.ok(words && wrap, 'the title was not built as elements (a markup string is back)');
    assert.equal(words.textContent, 'Ran: ' + evil);
    assert.equal(wrap.getAttribute('title'), evil);
    for (const el of mine) assert.equal(el.innerHTMLWrites, 0, 'an element of the title was set as HTML');
    // no page document: today's title (the tool name), never a hand-escaped label
    assert.equal(TCT.renderTitleHtml({ toolName: 'bash', toolInput: input(evil), state: 'complete' }, (s) => s, null), null);
    // the neighbour: the timer writes text, never markup
    const box = makeEl('div');
    const card = TRC.mountToolResultCard(box, { toolUseId: 'h', toolName: 'bash', toolInput: input(evil), startedAt: Date.now() });
    TCT.stopElapsedTicker(card);
    assert.equal(card._elapsed.innerHTMLWrites, 0);
});

test('test_lo_old_call_renders_as_today', () => {
    const old = { command: 'ls -la' };                // a call saved before labels existed
    const html = render({ toolInput: old, content: 'a\nb' });
    assert.equal(titleOf(html), 'Ran: ls -la');
    assert.ok(html.includes('trc-param-row'), 'the CMD row is still there');
    assert.ok(html.includes('trc-output'), 'the result body is still there');
    assert.ok(!/undefined|null/.test(html.replace(/data-[a-z-]+="[^"]*"/g, '')), 'no stray undefined / null');
    // no input at all (a pollHistory remount that lost it): still a card, never a throw
    const bare = render({ toolInput: null });
    assert.ok(bare.includes('data-tool-use-id="t1"'));
    assert.equal(titleOf(bare), 'Ran: bash');
});

test('test_lo_title_words_per_state', (t) => {
    t.mock.timers.enable({ apis: ['setInterval', 'Date'], now: 1000000 });
    const label = 'Run the parser tests';
    assert.equal(titleOf(render({ toolInput: input(label), state: 'complete' })), 'Ran: ' + label);
    assert.equal(titleOf(render({ toolInput: input(label), state: 'failed', isError: true, content: 'boom' })), 'Failed: ' + label);
    assert.equal(titleOf(render({ toolInput: input(label), state: 'failed', isError: true,
        content: 'Stopped by the person: this bash command was ended before it finished.' })), 'Stopped: ' + label);
    assert.equal(titleOf(render({ toolInput: input(label), state: 'failed', isError: true,
        content: 'Stopped by the person before this bash command started, so it did not run.' })), 'Stopped: ' + label);
    // a time limit is a failure, not a person's stop
    assert.equal(titleOf(render({ toolInput: input(label), state: 'failed', isError: true,
        content: 'Time limit reached: this bash command ran past its limit of 180s and was ended.' })), 'Failed: ' + label);

    const { box, card } = mount(t, {}, Date.now());
    assert.equal(titleOf(card.html), 'Running: ' + label + ' -- 0s');
    t.mock.timers.tick(134000);
    assert.equal(card._elapsed.textContent, ' -- 2m 14s');
    const done = TRC.resolveToolResultCard(box, { toolUseId: 'c1', content: 'ok', isError: false });
    assert.equal(titleOf(done.html), 'Ran: ' + label + ' -- 2m 14s');
    // the timer stopped at the result: the old card's clock no longer moves
    t.mock.timers.tick(10000);
    assert.equal(card._elapsed.textContent, ' -- 2m 14s');
    // a second resolve of the same card (a history remount) keeps the duration
    const again = TRC.resolveToolResultCard(box, { toolUseId: 'c1', content: 'ok', isError: false });
    assert.equal(titleOf(again.html), 'Ran: ' + label + ' -- 2m 14s');
});

test('test_lo_cards_keep_own_labels', (t) => {
    t.mock.timers.enable({ apis: ['setInterval', 'Date'], now: 5000000 });
    const box = makeEl('div');
    const a = TRC.mountToolResultCard(box, { toolUseId: 'a', toolName: 'bash', toolInput: input('Build the app'), startedAt: Date.now() });
    t.mock.timers.tick(5000);
    const b = TRC.mountToolResultCard(box, { toolUseId: 'b', toolName: 'powershell', toolInput: input('Build the app'), startedAt: Date.now() });
    t.mock.timers.tick(3000);
    assert.equal(a._elapsed.textContent, ' -- 8s');
    assert.equal(b._elapsed.textContent, ' -- 3s');
    const ra = TRC.resolveToolResultCard(box, { toolUseId: 'a', content: 'x', isError: true });
    t.mock.timers.tick(2000);
    assert.equal(titleOf(ra.html), 'Failed: Build the app -- 8s');
    assert.equal(b._elapsed.textContent, ' -- 5s', 'resolving one card never stops the other');
    TCT.stopElapsedTicker(b);
});

// ============================================================== the timer (A3)

test('test_lo_timer_absent_without_start', (t) => {
    t.mock.timers.enable({ apis: ['setInterval', 'Date'], now: 0 });
    const { card } = mount(t, {});                        // a reloaded page's running card
    assert.equal(titleOf(card.html), 'Running: Run the parser tests');
    assert.equal(card._elapsed, undefined);
    assert.equal(card.__trcTicker, undefined, 'no timer was started');
    for (const bad of [NaN, null, 'soon', Infinity]) {
        const m = mount(t, {}, bad);
        assert.equal(m.card._elapsed, undefined, String(bad));
    }
    // the neighbour: a start time makes a timer
    const live = mount(t, {}, Date.now());
    assert.ok(live.card._elapsed);
    TCT.stopElapsedTicker(live.card);
    // and its result carries no duration when the mount had no start
    const box = makeEl('div');
    TRC.mountToolResultCard(box, { toolUseId: 'r', toolName: 'bash', toolInput: input('Run it') });
    const done = TRC.resolveToolResultCard(box, { toolUseId: 'r', content: 'ok', isError: false });
    assert.equal(titleOf(done.html), 'Ran: Run it');
});

test('test_lo_timer_formats', () => {
    const s = 1000;
    assert.equal(TCT.elapsedWords(0), '0s');
    assert.equal(TCT.elapsedWords(14 * s), '14s');
    assert.equal(TCT.elapsedWords(59 * s + 999), '59s');
    assert.equal(TCT.elapsedWords(60 * s), '1m 0s');
    assert.equal(TCT.elapsedWords(134 * s), '2m 14s');
    assert.equal(TCT.elapsedWords((40 * 60 + 3) * s), '40m 3s');
    assert.equal(TCT.elapsedWords(3599 * s), '59m 59s');
    assert.equal(TCT.elapsedWords(3600 * s), '1h 0m');
    assert.equal(TCT.elapsedWords((3600 + 120 + 30) * s), '1h 2m');
    assert.equal(TCT.elapsedWords(30 * 3600 * s), '30h 0m');
});

test('test_lo_timer_never_negative', (t) => {
    for (const bad of [-5000, NaN, undefined, null, -Infinity, Infinity, 'x']) {
        assert.equal(TCT.elapsedWords(bad), '0s', String(bad));
    }
    t.mock.timers.enable({ apis: ['setInterval', 'Date'], now: 100000 });
    // a start time ahead of the clock (the clock moved backwards): 0s, never "-3s"
    const { card } = mount(t, {}, Date.now() + 3000);
    assert.equal(titleOf(card.html), 'Running: Run the parser tests -- 0s');
    t.mock.timers.tick(1000);
    assert.equal(card._elapsed.textContent, ' -- 0s');
    TCT.stopElapsedTicker(card);
});

test('the timer stops by itself when its card leaves the page', (t) => {
    t.mock.timers.enable({ apis: ['setInterval', 'Date'], now: 0 });
    const { card } = mount(t, {}, Date.now());
    t.mock.timers.tick(2000);
    assert.equal(card._elapsed.textContent, ' -- 2s');
    card.isConnected = false;                               // the chat was switched away
    t.mock.timers.tick(1000);
    assert.equal(card.__trcTicker, undefined, 'the timer let go of its card');
    assert.equal(card._elapsed.textContent, ' -- 2s');
});

// ============================================================== the command row (A4)

test('test_lo_empty_command_row', () => {
    for (const empty of ['', '   ', undefined]) {
        const html = render({ toolInput: empty === undefined ? { description: 'Do it' } : input('Do it', empty) });
        assert.ok(html.includes('(empty command)'), JSON.stringify(empty));
    }
    assert.ok(!render({ toolInput: input('Do it', 'ls') }).includes('(empty command)'));
});

test('test_lo_command_expander_boundary', () => {
    const at = (n) => render({ toolInput: input('Run it', 'a'.repeat(n)) });
    assert.ok(!at(120).includes('trc-cmd-more'), '120 characters: no expander');
    assert.ok(at(120).includes('a'.repeat(120)));
    const h121 = at(121);
    assert.ok(h121.includes('trc-cmd-more'), '121 characters: an expander');
    assert.ok(h121.includes('>show all<'));
    assert.ok(h121.includes('a'.repeat(121)), 'the whole command is in the card');
    const big = 'echo "<b>" && ' + 'z'.repeat(50000);
    const hb = render({ toolInput: input('Run it', big) });
    const full = (hb.match(/<span class="trc-cmd-full[^"]*">([\s\S]*?)<\/span>/) || ['', ''])[1];
    assert.equal(decode(full), big, '50,000 characters: shown whole once expanded, and as text');
    assert.ok(!hb.includes('<b>'));
    // the expander is a native disclosure: keyboard and screen readers get it for free
    assert.ok(/<details class="trc-cmd-more[^"]*"[^>]*>\s*<summary/.test(hb));
});

test('test_lo_powershell_row_and_glyph', () => {
    const ps = render({ toolName: 'powershell', toolInput: input('List the files', 'Get-ChildItem') });
    assert.ok(ps.includes('fa-terminal'), 'the terminal glyph bash uses');
    assert.ok(!ps.includes('fa-gear'));
    assert.ok(/>CMD</.test(ps) && ps.includes('Get-ChildItem'), 'a CMD row with the command');
    assert.equal(titleOf(ps), 'Ran: List the files');
    // the neighbour: an unknown tool keeps the gear
    assert.ok(render({ toolName: 'mystery_tool', toolInput: {} }).includes('fa-gear'));
});

test('the card without the title module is today\'s card (PowerShell still gets its row)', () => {
    const saved = window.ToolCardTitle;
    try {
        window.ToolCardTitle = undefined;
        const ps = render({ toolName: 'powershell', toolInput: input('List the files', 'Get-ChildItem') });
        assert.ok(ps.includes('fa-terminal') && /CMD/.test(ps) && ps.includes('Get-ChildItem'));
        assert.ok(ps.includes('>powershell<'), 'the tool name is the title, as today');
        assert.ok(!ps.includes('trc-cmd-title'));
    } finally {
        window.ToolCardTitle = saved;
    }
});

test('tools other than bash and powershell keep today\'s titles', () => {
    const rf = render({ toolName: 'read_file', toolInput: { path: 'a/b.txt', description: 'Read it' } });
    assert.ok(rf.includes('>read_file<'));
    assert.ok(!rf.includes('trc-cmd-title'));
    assert.ok(!rf.includes('Read it'), 'a description on another tool is not a label');
    assert.equal(TCT.isLabelledTool('read_file'), false);
    assert.equal(TCT.isLabelledTool('BASH'), true);
});

// ============================================================== the approval card (A5)

test('test_lo_approval_no_label_is_today', () => {
    const withModule = renderApproval({ input: { command: 'ls -la' } });
    assert.equal(withModule.says.length, 0);
    const saved = window.ToolCardTitle;
    try {
        window.ToolCardTitle = undefined;
        const without = renderApproval({ input: { command: 'ls -la' } });
        assert.equal(without.card.html.replace(/rac-\d+/g, 'rac-N'), withModule.card.html.replace(/rac-\d+/g, 'rac-N'));
        // a labelled call with the module absent is also today's card
        assert.equal(renderApproval({ input: input('List the files', 'ls') }).says.length, 0);
    } finally {
        window.ToolCardTitle = saved;
    }
});

test('test_lo_approval_label_not_a_string', () => {
    for (const bad of [42, null, { a: 1 }, '', '   ']) {
        assert.equal(renderApproval({ input: input(bad, 'ls') }).says.length, 0, JSON.stringify(bad));
    }
});

test('test_lo_approval_label_words', () => {
    const r = renderApproval({ input: input('Run the parser tests after the fix', 'pytest tests/') });
    assert.equal(r.says.length, 1);
    const el = r.says[0].node;
    assert.equal(r.says[0].pos, 'beforebegin', 'above the command');
    assert.equal(el.textContent, 'The model says: Run the parser tests after the fix');
    assert.equal(el.innerHTMLWrites, 0);
    assert.equal(el.getAttribute('data-testid'), 'rac-model-says');
    // it sits directly above the payload: inserted after the effects strip
    const order = r.card._payload.adjacent.filter(([p]) => p === 'beforebegin').map(([, n]) => n.className);
    assert.deepEqual(order, ['rac-effects', 'rac-model-says']);
    // a long label is cut on the card, whole in its title
    const long = 'step '.repeat(60).trim();
    const lr = renderApproval({ input: input(long, 'ls') });
    assert.equal(Array.from(lr.says[0].node.textContent.slice('The model says: '.length)).length, 120);
    assert.equal(lr.says[0].node.getAttribute('title'), long);
});

test('test_lo_approval_label_html_is_text', () => {
    const evil = '<img src=x onerror=alert(1)>';
    const r = renderApproval({ input: input(evil, 'ls') });
    assert.equal(r.says[0].node.textContent, 'The model says: ' + evil);
    assert.equal(r.says[0].node.innerHTMLWrites, 0);
    assert.ok(!r.card.html.includes('<img'));
});

test('test_lo_approval_command_always_whole', () => {
    // a label that contradicts its command: both shown, the command whole
    const cmd = 'rm -rf ./build && ' + 'q'.repeat(50000) + '\nshutdown now';
    const r = renderApproval({ input: input('list files', cmd) });
    assert.equal(r.says[0].node.textContent, 'The model says: list files');
    const pre = (r.payloadHtml.match(/<pre class="rac-json">([\s\S]*?)<\/pre>/) || ['', ''])[1];
    assert.equal(JSON.parse(decode(pre)).command, cmd, 'the command is shown whole');
    assert.ok(!/<details|show all/.test(r.payloadHtml), 'never behind an expander');
    // 121 characters: still whole on the approval card (the card list cuts; this one never does)
    const c121 = 'b'.repeat(121);
    const p121 = renderApproval({ input: input('Run it', c121) }).payloadHtml;
    assert.ok(p121.includes(c121));
});

test('the approval label is only for shell commands', () => {
    for (const name of ['task_create', 'write_file', 'repl', 'web_fetch']) {
        assert.equal(renderApproval({ tool_name: name, input: { description: 'Looks safe', command: 'x' } }).says.length, 0, name);
    }
    assert.equal(renderApproval({ tool_name: 'powershell', input: input('List the files', 'dir') }).says.length, 1);
});

// ============================================================== the clock waits with the person

async function askFirst(t, answer, resolved) {
    t.mock.timers.enable({ apis: ['setInterval', 'Date'], now: 0 });
    const box = makeEl('div');
    const card = TRC.mountToolResultCard(box, { toolUseId: 'q1', toolName: 'bash',
        toolInput: input('Run the release build'), startedAt: Date.now() });
    document.querySelectorAll = (sel) => (sel === '.trc-card' ? box.children.slice() : []);
    global.fetch = async () => ({ ok: true, json: async () => ({ resolved }) });
    try {
        t.mock.timers.tick(5000);
        assert.equal(card._elapsed.textContent, ' -- 5s');
        const rac = renderApproval({ tool_use_id: 'q1', input: input('Run the release build', 'make release') });
        assert.equal(card._elapsed.textContent, '', 'the wait for the person is not run time');
        assert.equal(card.__trcTicker, undefined);
        t.mock.timers.tick(60000);
        assert.equal(card._elapsed.textContent, '');
        const id = rac.card.getAttribute('id');
        if (answer === 'yes') window._racAccept(id, 's');
        else window._racDeny(id, 's');
        for (let i = 0; i < 5; i += 1) await Promise.resolve();
        return { box, card };
    } finally {
        delete document.querySelectorAll;
        delete global.fetch;
    }
}

test('an approval holds the clock and a Yes restarts it at 0', async (t) => {
    const { box, card } = await askFirst(t, 'yes', true);
    assert.equal(card._elapsed.textContent, ' -- 0s');
    t.mock.timers.tick(3000);
    assert.equal(card._elapsed.textContent, ' -- 3s');
    const done = TRC.resolveToolResultCard(box, { toolUseId: 'q1', content: 'built', isError: false });
    assert.equal(titleOf(done.html), 'Ran: Run the release build -- 3s');
});

test('a No (or a Yes the server did not take) leaves the clock held and the time unclaimed', async (t) => {
    const denied = await askFirst(t, 'no', true);
    assert.equal(denied.card._elapsed.textContent, '');
    const done = TRC.resolveToolResultCard(denied.box, { toolUseId: 'q1', content: 'The person said no.', isError: true });
    assert.equal(titleOf(done.html), 'Failed: Run the release build');
    t.mock.timers.reset();
    const stale = await askFirst(t, 'yes', false);
    assert.equal(stale.card._elapsed.textContent, '', 'resolved:false -- nothing runs, no clock');
    assert.equal(stale.card.__trcTicker, undefined);
});

// ============================================================== 390 px wide (phone)

function rule(css, selector) {
    const esc = selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    const m = new RegExp('(?:^|\\})\\s*' + esc + '\\s*\\{([^}]*)\\}', 'm').exec(css);
    return m ? m[1] : '';
}

test('390 px: the title stays one line and the timer is never pushed off', () => {
    const words = rule(CARD_CSS, '.trc-cmd-title');
    assert.match(words, /white-space:\s*nowrap/);
    assert.match(words, /overflow:\s*hidden/);
    assert.match(words, /text-overflow:\s*ellipsis/);
    assert.match(words, /min-width:\s*0/);
    const wrap = rule(CARD_CSS, '.trc-cmd-title-wrap');
    assert.match(wrap, /display:\s*flex/);
    assert.match(wrap, /min-width:\s*0/);
    assert.match(rule(CARD_CSS, '.trc-elapsed'), /flex-shrink:\s*0/);
    const html = render({ toolInput: input('word '.repeat(40)) });
    assert.ok(/class="[^"]*trc-cmd-title-wrap[^"]*"/.test(html));
});

test('390 px: the expanded command wraps inside the card and never widens the page', () => {
    const full = rule(CARD_CSS, '.trc-cmd-full');
    assert.match(full, /overflow-wrap:\s*anywhere/);
    assert.match(full, /white-space:\s*pre-wrap/);
    assert.match(full, /max-width:\s*100%/);
    const more = rule(CARD_CSS, '.trc-cmd-more');
    assert.match(more, /min-width:\s*0/);
    assert.match(more, /max-width:\s*100%/);
    assert.match(rule(RAC_CSS, '.rac-model-says'), /overflow-wrap:\s*anywhere/);
    // the toggle is reachable by keyboard and shows where focus is
    assert.match(CARD_CSS, /\.trc-cmd-summary:focus-visible\s*\{[^}]*outline/);
});
