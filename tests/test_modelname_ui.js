/*
 * modelname -- every reply names the model that wrote it: the page side.
 *
 * Plan: docs/PLANS/ide-chat-experience/2026-10-29-modelname-every-reply-names-its-model.md
 *
 * Runs the REAL js/ui/chat-render.js (buildTurnShell, turnIdentityHtml,
 * relabelTurn, liveTurnIdentity, modelOf), the REAL incremental history
 * render (js/components/poll-history/render.js insertMessageNode), the REAL
 * history poller's full redraw (js/features/history-poller.js pollHistory, the
 * HTML it writes into #chat-history read back) and the REAL handoff handler,
 * against a small DOM written below (no jsdom on this machine). The CSS rules
 * that keep any name on one line are read from js/components/chat-turn.css.
 *
 * Run: node --test tests/test_modelname_ui.js   (tests/test_modelname.py runs it from pytest)
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');
const { pathToFileURL } = require('url');

const ROOT = path.join(__dirname, '..');
const read = (...p) => fs.readFileSync(path.join(ROOT, ...p), 'utf-8');
const modUrl = (...p) => pathToFileURL(path.join(ROOT, ...p)).href;

// ============================================================== a small DOM

class El {
    constructor(doc, tag) {
        this.ownerDocument = doc; this.tagName = tag.toUpperCase(); this.parentNode = null;
        this.childNodes = []; this.attrs = {}; this._text = ''; this._html = null; this.id = '';
        this.style = {}; this.dataset = {};
        this.classList = {
            add: (c) => { if (!this.className.split(' ').includes(c)) this.className = (this.className + ' ' + c).trim(); },
            remove: (c) => { this.className = this.className.split(' ').filter((x) => x !== c).join(' '); },
            contains: (c) => this.className.split(' ').includes(c),
        };
        this.className = '';
    }
    get firstChild() { return this.childNodes[0] || null; }
    get nextSibling() {
        if (!this.parentNode) return null;
        const s = this.parentNode.childNodes; return s[s.indexOf(this) + 1] || null;
    }
    get children() { return this.childNodes; }
    setAttribute(k, v) { this.attrs[k] = String(v); if (k === 'id') this.id = String(v); }
    getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null; }
    removeAttribute(k) { delete this.attrs[k]; }
    appendChild(n) { if (n.parentNode) n.remove(); n.parentNode = this; this.childNodes.push(n); return n; }
    insertBefore(n, ref) {
        if (!ref) return this.appendChild(n);
        if (n.parentNode) n.remove();
        n.parentNode = this; this.childNodes.splice(this.childNodes.indexOf(ref), 0, n); return n;
    }
    remove() { if (this.parentNode) { const s = this.parentNode.childNodes; s.splice(s.indexOf(this), 1); this.parentNode = null; } }
    get textContent() { return this.childNodes.length ? this.childNodes.map((c) => c.textContent).join('') : this._text; }
    set textContent(v) { this.childNodes = []; this._text = String(v); }
    set innerHTML(v) { this.childNodes = []; this._html = String(v); }
    get innerHTML() { return this._html || ''; }
    insertAdjacentHTML(_, h) { this._html = (this._html || '') + h; }
    matches(sel) {
        return sel.split(',').map((s) => s.trim()).some((s) => {
            if (s.startsWith('#')) return this.id === s.slice(1);
            if (s.startsWith('.')) return s.slice(1).split('.').every((c) => this.classList.contains(c));
            return this.tagName === s.toUpperCase();
        });
    }
    querySelectorAll(sel) {
        const out = [];
        const walk = (n) => n.childNodes.forEach((c) => { if (c.matches && c.matches(sel)) out.push(c); if (c.childNodes) walk(c); });
        walk(this); return out;
    }
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
    addEventListener() {}
    closest() { return null; }
    get outerHTML() {
        const attrs = (this.className ? ' class="' + this.className + '"' : '')
            + Object.keys(this.attrs).map((k) => ' ' + k + '="' + esc(this.attrs[k]) + '"').join('');
        const inner = this.childNodes.length ? this.childNodes.map((c) => c.outerHTML).join('') : esc(this._text);
        return '<' + this.tagName.toLowerCase() + attrs + '>' + inner + '</' + this.tagName.toLowerCase() + '>';
    }
}
function esc(v) {
    return String(v).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;').replace(/'/g, '&#039;');
}
class Doc {
    constructor() { this.root = new El(this, 'html'); this.body = this.root.appendChild(new El(this, 'body')); }
    createElement(t) { return new El(this, t); }
    getElementById(id) { return this.root.querySelector('#' + id); }
    querySelector(s) { return this.root.querySelector(s); }
    querySelectorAll(s) { return this.root.querySelectorAll(s); }
    addEventListener() {}
    removeEventListener() {}
    dispatchEvent() { return true; }
}

const doc = new Doc();
console.log = () => {};
console.info = () => {};
console.debug = () => {};
global.window = global;
global.document = doc;
global.addEventListener = () => {};
global.CustomEvent = class { constructor(type, init) { this.type = type; this.detail = init && init.detail; } };
global.localStorage = { getItem() { return null; }, setItem() {}, removeItem() {} };
global.requestAnimationFrame = () => 0;

function add(tag, id, parent = doc.body) {
    const el = doc.createElement(tag);
    if (id) el.setAttribute('id', id);
    return parent.appendChild(el);
}

let R;   // js/ui/chat-render.js
test.before(async () => { R = await import(modUrl('js', 'ui', 'chat-render.js')); });

const kinds = (rail) => rail.childNodes.map((n) => n.className);
const shell = (agent, model, role = 'assistant') => R.buildTurnShell(role, agent, null, false, 'm1', model);

// ============================================================== the header

test('a reply names its agent and its model, with no role word', () => {
    const { rail } = shell('Google Ai Studio (FREE)', { id: 'gemini-3.7-flash', name: 'Gemini 3.7 Flash' });
    assert.deepEqual(kinds(rail), ['dot', 'agent', 'provider-sep', 'model']);
    assert.equal(rail.querySelector('.agent').textContent, 'Google Ai Studio (FREE)');
    assert.equal(rail.querySelector('.model').textContent, 'Gemini 3.7 Flash');
    assert.equal(rail.querySelector('.provider-sep').textContent, String.fromCharCode(0xb7));
    assert.equal(rail.querySelector('.role'), null);
    assert.doesNotMatch(rail.textContent.toLowerCase(), /assistant/);
});

test('the full model id rides the model tooltip; the agent tooltip is the full name', () => {
    const { rail } = shell('Agent', { id: 'gemini-3.7-flash', name: 'Gemini 3.7 Flash' });
    assert.equal(rail.querySelector('.model').getAttribute('title'), 'Gemini 3.7 Flash (gemini-3.7-flash)');
    assert.equal(rail.querySelector('.model').getAttribute('data-model-id'), 'gemini-3.7-flash');
    assert.equal(rail.querySelector('.agent').getAttribute('title'), 'Agent');
});

test('an old reply with no model shows the agent alone: no separator, no "undefined"', () => {
    for (const model of [null, undefined, {}, { id: '', name: '' }, { id: '  ', name: ' ' }]) {
        const { rail } = shell('Gemini Agent', model);
        assert.deepEqual(kinds(rail), ['dot', 'agent'], JSON.stringify(model));
        assert.doesNotMatch(rail.textContent, /undefined|null/);
    }
});

test('a model with no friendly name is shown by its id', () => {
    const { rail } = shell('Agent', { id: 'acme-zz-9', name: '' });
    assert.equal(rail.querySelector('.model').textContent, 'acme-zz-9');
    assert.equal(rail.querySelector('.model').getAttribute('title'), 'acme-zz-9');
});

test('a model named exactly like its agent is said once', () => {
    const { rail } = shell('Gemini 3 Flash', { id: 'g3', name: 'gemini 3 flash' });
    assert.deepEqual(kinds(rail), ['dot', 'agent']);
});

test('a reply with no agent name still says who it is, never an empty header', () => {
    const { rail } = shell(null, { id: 'm', name: 'Model' });
    assert.equal(rail.querySelector('.agent').textContent, 'assistant');
});

test('line breaks and runs of spaces in a name never reach the header', () => {
    const { rail } = shell('  My\n\nAgent  ', { id: 'x', name: 'Big\tModel ' });
    assert.equal(rail.querySelector('.agent').textContent, 'My Agent');
    assert.equal(rail.querySelector('.model').textContent, 'Big Model');
});

test('a 200-character name and a name with no spaces are kept whole for the tooltip', () => {
    const long = 'A'.repeat(200);
    const id = 'models/' + 'x'.repeat(180);
    const { rail } = shell(long, { id: id, name: '' });
    assert.equal(rail.querySelector('.agent').getAttribute('title'), long);
    assert.equal(rail.querySelector('.model').textContent, id);
});

test('the person\'s own turn is unchanged', () => {
    const { rail } = shell(null, { id: 'm', name: 'Model' }, 'user');
    assert.deepEqual(kinds(rail), ['dot', 'role']);
    assert.equal(rail.textContent, 'user');
});

// ============================================================== any length fits

function cssRule(selector, inList = false) {
    const css = read('js', 'components', 'chat-turn.css');
    const at = inList ? css.indexOf(selector + ',') : css.search(new RegExp('(^|\\r?\\n\\r?\\n)' + selector.replace(/[.*+()[\]]/g, '\\$&') + ' \\{'));
    assert.ok(at >= 0, 'no rule for ' + selector);
    return css.slice(at, css.indexOf('}', at));
}

test('each part truncates with an ellipsis on one line, at any width', () => {
    const both = cssRule('.chat-rail .agent', true);   // the rule .agent and .model share
    assert.match(both, /^\.chat-rail \.agent,\s*\.chat-rail \.model \{/);
    for (const decl of ['min-width: 0', 'overflow: hidden', 'text-overflow: ellipsis', 'white-space: nowrap', 'flex: 0 1 auto']) {
        assert.ok(both.includes(decl), 'missing ' + decl);
    }
    assert.match(cssRule('.chat-rail .agent:has(+ .provider-sep)'), /max-width: 60%/);
    assert.match(cssRule('.chat-rail'), /min-width: 0/);
    assert.match(cssRule('.chat-rail .provider-sep'), /flex-shrink: 0/);
    assert.match(cssRule('.chat-rail .model'), /color: var\(--zinc-600\)/);   // the muted weight
});

// ============================================================== the saved-history HTML

test('the history HTML is the same header the shell draws', () => {
    const cases = [
        ['Agent', { id: 'gemini-3.7-flash', name: 'Gemini 3.7 Flash' }],
        ['Agent', null],
        ['Agent', { id: 'acme', name: '' }],
        ['Same', { id: 's', name: 'Same' }],
    ];
    for (const [agent, model] of cases) {
        const { rail } = shell(agent, model);
        const drawn = rail.childNodes.slice(1).map((n) => n.outerHTML).join('');
        assert.equal(R.turnIdentityHtml(agent, model), drawn, JSON.stringify([agent, model]));
    }
});

test('the history HTML escapes names', () => {
    const html = R.turnIdentityHtml('<img src=x onerror=alert(1)>', { id: '"><b>', name: '' });
    assert.doesNotMatch(html, /<img|<b>/);
    assert.match(html, /&lt;img/);
    assert.match(html, /title="&quot;&gt;&lt;b&gt;"/);
});

test('modelOf reads a saved entry or an event, and nothing else', () => {
    assert.deepEqual(R.modelOf({ model: 'g', model_name: 'G' }), { id: 'g', name: 'G' });
    assert.deepEqual(R.modelOf({ model: 'g' }), { id: 'g', name: '' });
    assert.equal(R.modelOf({ sender: 'A' }), null);
    assert.equal(R.modelOf({ model: 7, model_name: ['x'] }), null);
    assert.equal(R.modelOf({ model: ' ', model_name: '' }), null);
    assert.equal(R.modelOf(null), null);
    assert.equal(R.modelOf('gemini'), null);
});

// ============================================================== the live bubble

function picker(options) {
    const old = doc.getElementById('chat-model-selector');
    if (old) old.remove();
    const sel = add('select', 'chat-model-selector');
    sel.options = options.map(([value, text]) => ({ value, textContent: text }));
    return sel;
}

test('the live bubble names the per-chat pick, not the agent\'s saved model', () => {
    window._cachedAgents = [{ id: 'g', name: 'Google Ai Studio (FREE)', model: 'gemini-2.5-flash' }];
    window.currentChat = 'c1.json';
    window._chatActiveModels = { 'c1.json': { g: 'gemini-3.7-flash' }, 'c2.json': { g: 'other' } };
    picker([['__default__', 'Default: gemini-2.5-flash'], ['gemini-3.7-flash', 'Gemini 3.7 Flash']]);
    assert.deepEqual(R.liveTurnIdentity('g'),
        { agentName: 'Google Ai Studio (FREE)', model: { id: 'gemini-3.7-flash', name: 'Gemini 3.7 Flash' } });
});

test('with no pick for this chat the live bubble names the agent\'s saved model', () => {
    window._cachedAgents = [{ id: 'g', name: 'Agent G', model: 'gemini-2.5-flash' }];
    window.currentChat = 'c3.json';
    window._chatActiveModels = { 'c1.json': { g: 'gemini-3.7-flash' } };
    picker([]);
    assert.deepEqual(R.liveTurnIdentity('g'), { agentName: 'Agent G', model: { id: 'gemini-2.5-flash', name: '' } });
    const { rail } = shell('Agent G', R.liveTurnIdentity('g').model);
    assert.equal(rail.querySelector('.model').textContent, 'gemini-2.5-flash');
});

test('an agent the page does not know: its id, no model, no crash', () => {
    window._cachedAgents = undefined;
    window._chatActiveModels = undefined;
    assert.deepEqual(R.liveTurnIdentity('ghost'), { agentName: 'ghost', model: null });
});

test('the streaming bubble is drawn with the live agent and model', async () => {
    const src = read('js', 'features', 'streaming', 'stream-controller.js');
    assert.match(src, /liveTurnIdentity\(agentLabel\)/);
    assert.match(src, /buildTurnShell\('assistant', who\.agentName, null, true, bubbleId, who\.model\)/);
});

// ============================================================== re-labelling a drawn reply

test('relabelTurn: a named model replaces the shown one, right after the dot', () => {
    const { article, rail } = shell('Agent', { id: 'a', name: 'A' });
    const pin = rail.appendChild(doc.createElement('span')); pin.className = 'pin';
    assert.equal(R.relabelTurn(article, '', { id: 'b', name: 'B' }), true);
    assert.deepEqual(kinds(rail), ['dot', 'agent', 'provider-sep', 'model', 'pin']);
    assert.equal(rail.querySelector('.model').textContent, 'B');
    assert.equal(rail.querySelector('.agent').textContent, 'Agent');
});

test('relabelTurn: the same agent with no model keeps the shown model; another agent drops it', () => {
    const { article, rail } = shell('Agent', { id: 'a', name: 'A' });
    R.relabelTurn(article, 'Agent', null);
    assert.equal(rail.querySelector('.model').textContent, 'A');
    assert.equal(rail.querySelector('.model').getAttribute('data-model-id'), 'a');
    R.relabelTurn(article, 'Other Agent', null);
    assert.deepEqual(kinds(rail), ['dot', 'agent']);
    assert.equal(rail.querySelector('.agent').textContent, 'Other Agent');
});

test('relabelTurn: no bubble or no rail is a no-op', () => {
    assert.equal(R.relabelTurn(null, 'A', null), false);
    assert.equal(R.relabelTurn(doc.createElement('div'), 'A', null), false);
});

test('the dead .text-purple-400 relabel is gone from the stream handlers', () => {
    const src = read('js', 'features', 'streaming', 'handlers', 'session-lifecycle.js');
    assert.doesNotMatch(src, /text-purple-400/);
    assert.equal((src.match(/relabelTurn\(/g) || []).length, 4);   // start, agent done, done, swap
});

// ============================================================== the incremental history render

test('the incremental history render names the saved model, and the agent alone for an old reply', async () => {
    const render = await import(modUrl('js', 'components', 'poll-history', 'render.js'));
    global.chatHistory = add('div', 'chat-history-inc');
    window.TurnIdentity = { modelOf: R.modelOf };
    window.buildTurnShell = R.buildTurnShell;
    const withModel = render.insertMessageNode('m-new', false, 'Agent', 'hi', '', R.modelOf({ model: 'g', model_name: 'G' }));
    const old = render.insertMessageNode('m-old', false, 'Agent', 'hi', '');
    assert.deepEqual(kinds(withModel.querySelector('.chat-rail')), ['dot', 'agent', 'provider-sep', 'model']);
    assert.deepEqual(kinds(old.querySelector('.chat-rail')), ['dot', 'agent']);
    const src = read('js', 'components', 'poll-history', 'render.js');
    assert.match(src, /TurnIdentity\.modelOf\(msg\)/);
});

// ============================================================== the poller's full redraw

test('the history poller draws each saved reply with its own model', async () => {
    const box = add('div', 'chat-history');
    window._cachedAgents = [];
    const history = [
        { id: 'u1', sender: 'User', message: 'hi', turn_id: 1 },
        { id: 'a1', role: 'assistant', sender: 'Agent G', author: 'Agent G', agent_id: 'g', turn_id: 2,
          content: [{ type: 'text', text: 'one' }], completed: true, model: 'gemini-2.5-flash', model_name: 'Gemini 2.5 Flash' },
        { id: 'a2', role: 'assistant', sender: 'Agent G', author: 'Agent G', agent_id: 'g', turn_id: 3,
          content: [{ type: 'text', text: 'two' }], completed: true, model: 'claude-opus-4-5', model_name: 'Claude Opus 4.5' },
        { id: 'a3', role: 'assistant', sender: 'Old Agent', author: 'Old Agent', agent_id: 'o', turn_id: 4,
          content: [{ type: 'text', text: 'three' }], completed: true },
    ];
    global.fetch = async (url) => ({
        ok: true, status: 200,
        text: async () => JSON.stringify(String(url).includes('/history') ? history : {}),
        json: async () => (String(url).includes('/history') ? history : {}),
    });
    const poller = await import(modUrl('js', 'features', 'history-poller.js'));
    await poller.pollHistory(true);
    const html = box.innerHTML;
    const rails = html.match(/<div class="chat-rail">[\s\S]*?<\/div>/g) || [];
    assert.equal(rails.length, 4, html.slice(0, 400));
    assert.match(rails[0], /<span class="role">user<\/span>/);
    assert.ok(rails[1].includes(R.turnIdentityHtml('Agent G', { id: 'gemini-2.5-flash', name: 'Gemini 2.5 Flash' })));
    assert.ok(rails[2].includes(R.turnIdentityHtml('Agent G', { id: 'claude-opus-4-5', name: 'Claude Opus 4.5' })));
    assert.ok(rails[3].includes('<span class="agent" title="Old Agent">Old Agent</span>'));
    assert.doesNotMatch(rails[3], /provider-sep|model|undefined/);
    assert.doesNotMatch(html, /<span class="role">assistant<\/span>/);
});

// ============================================================== handoff and external stream

test('a handoff bubble shows the model when its event names it, the agent alone when not', async () => {
    const { handoffHandler } = await import(modUrl('js', 'features', 'streaming', 'handlers', 'handoff.js'));
    window.TurnIdentity = { modelOf: R.modelOf };
    window.buildTurnShell = R.buildTurnShell;
    const box = doc.getElementById('chat-history') || add('div', 'chat-history');
    const before = box.childNodes.length;
    const st = () => ({ bubbles: [], activeBubbleId: null, currentSessionId: 's', activeAgentName: 'A' });
    handoffHandler(st(), { to_agent: 'Beta', slug: 'beta', model: 'g3', model_name: 'Gemini 3' });
    handoffHandler(st(), { to_agent: 'Gamma', slug: 'gamma' });
    const made = box.childNodes.slice(before).filter((n) => n.classList && n.classList.contains('chat-turn'));
    assert.equal(made.length, 2);
    assert.deepEqual(kinds(made[0].querySelector('.chat-rail')), ['dot', 'agent', 'provider-sep', 'model']);
    assert.equal(made[0].querySelector('.model').textContent, 'Gemini 3');
    assert.deepEqual(kinds(made[1].querySelector('.chat-rail')), ['dot', 'agent']);
});

test('the external-stream bubble passes the event\'s model to the shell', () => {
    const src = read('js', 'components', 'external-stream-handler.js');
    assert.match(src, /buildTurnShell\(\s*'assistant', providerLabel, null, true, extBubbleId, modelOf\(data\)\s*\)/);
});

// ============================================== fix round 1 item 2: the start frame

test('the start frame names the model on the live bubble from its first frame', () => {
    const { article, rail } = shell('Google Ai Studio (FREE)', { id: 'gemini-3.7-flash', name: '' });
    assert.equal(rail.querySelector('.model').textContent, 'gemini-3.7-flash');   // the picker list not read yet
    assert.equal(R.applyReplyModel(article, { model: 'gemini-3.7-flash', model_name: 'Gemini 3.7 Flash' }), true);
    assert.equal(rail.querySelector('.model').textContent, 'Gemini 3.7 Flash');
    assert.equal(rail.querySelector('.model').getAttribute('title'), 'Gemini 3.7 Flash (gemini-3.7-flash)');
    assert.equal(rail.querySelector('.agent').textContent, 'Google Ai Studio (FREE)');
});

test('the start frame of a model with no agent model shown adds it after the agent', () => {
    const { article, rail } = shell('Agent G', null);
    R.applyReplyModel(article, { model: 'acme-zz-9', model_name: 'acme-zz-9' });
    assert.deepEqual(kinds(rail), ['dot', 'agent', 'provider-sep', 'model']);
    assert.equal(rail.querySelector('.model').textContent, 'acme-zz-9');
});

test('a start frame with no model (an older server) changes nothing', () => {
    const { article, rail } = shell('Agent', { id: 'a', name: 'A' });
    for (const frame of [{}, { model: '', model_name: '' }, null, 'x']) {
        assert.equal(R.applyReplyModel(article, frame), false);
        assert.equal(rail.querySelector('.model').textContent, 'A');
    }
});

test('a start frame for a bubble that is gone is a no-op', () => {
    assert.equal(R.applyReplyModel(null, { model: 'm', model_name: 'M' }), false);
});

test('the start frame helper is published for the stream controller', () => {
    // other tests here stand in their own window.TurnIdentity, so the page's publish line is read
    assert.match(read('js', 'ui', 'chat-render.js'), /window\.TurnIdentity = \{[^}]*applyReplyModel[^}]*\};/);
});
