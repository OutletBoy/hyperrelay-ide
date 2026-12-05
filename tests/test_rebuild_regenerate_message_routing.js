// tests/test_rebuild_regenerate_message_routing.js
//
// Sprint 12.5 Slice 2F -- regenerate-message.js engine-mode routing coverage.
//
// Verifies that regenerateMessage routes by window.engineMode per spec
// section 5.10:
//
//   window.engineMode === 'rebuild' && revertService.regenerate present
//     -> Rebuild pipeline (revertService.regenerate dispatched)
//
//   window.engineMode === 'stable' OR undefined
//     -> Stable pipeline (legacy /api/chat/regenerate POST)
//
//   window.engineMode === 'rebuild' BUT revertService missing or
//   revertService.regenerate absent
//     -> Defensive fallback to Stable pipeline + console.warn
//
//   state.isStreaming OR state.isSending true
//     -> Early-return guard fires; neither pipeline invoked.
//
// Run: node tests/test_rebuild_regenerate_message_routing.js
//
// Harness pattern mirrors tests/test_rebuild_revert_service_ai_anchor.js.

'use strict';

const fs   = require('fs');
const path = require('path');

let _passed = 0;
let _failed = 0;

function assert(condition, label) {
    if (condition) {
        _passed += 1;
        process.stdout.write('  PASS  ' + label + '\n');
    } else {
        _failed += 1;
        process.stdout.write('  FAIL  ' + label + '\n');
    }
}

// ---------------------------------------------------------------------------
// Minimal DOM shim
// ---------------------------------------------------------------------------

function makeElement(tag) {
    const el = {
        tagName:    String(tag).toUpperCase(),
        id:         '',
        innerHTML:  '',
        innerText:  '',
        textContent: '',
        _attributes: {},
        _classList:  new Set(),
        children:    [],
        parentNode:  null,
        get classList() {
            const s = this._classList;
            return {
                add:      function () { for (let i = 0; i < arguments.length; i += 1) s.add(arguments[i]); },
                remove:   function () { for (let i = 0; i < arguments.length; i += 1) s.delete(arguments[i]); },
                contains: function (x) { return s.has(x); },
            };
        },
        setAttribute:    function (k, v) { this._attributes[k] = String(v); },
        getAttribute:    function (k)    { return Object.prototype.hasOwnProperty.call(this._attributes, k) ? this._attributes[k] : null; },
        removeAttribute: function (k)    { delete this._attributes[k]; },
        appendChild:     function (child){ child.parentNode = this; this.children.push(child); return child; },
        querySelector:   function (selector) {
            const stripped = selector.replace(/^\./, '');
            for (let i = 0; i < this.children.length; i += 1) {
                if (this.children[i]._classList.has(stripped)) return this.children[i];
            }
            return null;
        },
        querySelectorAll: function () { return []; },
        addEventListener: function () {},
        removeEventListener: function () {},
    };
    return el;
}

function makeChatContainer(messageEls) {
    const container = makeElement('div');
    container.id = 'chat-history';
    container.querySelectorAll = function (selector) {
        if (selector === '.chat-message') return messageEls.slice();
        return [];
    };
    return container;
}

function makeMessage(role, text, msgId) {
    const el = makeElement('div');
    el._classList.add('chat-message');
    if (role === 'user') el._classList.add('user-msg');
    if (role === 'ai')   el._classList.add('ai-msg');
    if (msgId) el.setAttribute('data-msg-id', msgId);
    if (text) {
        const body = makeElement('div');
        body._classList.add('leading-relaxed');
        body.textContent = text;
        body.innerText   = text;
        el.appendChild(body);
    }
    return el;
}

function makeMockDocument(chatContainer) {
    return {
        body: makeElement('body'),
        getElementById: function (id) {
            if (id === 'chat-history')    return chatContainer;
            if (id === 'target-selector') return null;
            return null;
        },
        createElement:   function (tag) { return makeElement(tag); },
        querySelector:   function () { return null; },
        querySelectorAll:function () { return []; },
        addEventListener:    function () {},
        removeEventListener: function () {},
        dispatchEvent:   function () { return true; },
    };
}

global.window = { requestAnimationFrame: function (fn) { fn(); } };
global.CustomEvent = function CustomEvent(type, opts) {
    this.type = type; this.detail = (opts && opts.detail) || null;
};

// ---------------------------------------------------------------------------
// Module loader -- regenerate-message.js depends on:
//   - state (from ../../core/state.js)
//   - history-poller (pollHistory + resetLastHistoryFingerprint)
//   - streamController namespace (from ../streaming/stream-controller.js)
//   - revertService (singleton)
//
// We strip the imports + replace with global stubs so eval() can mount the
// module without resolving the real ES module graph.
// ---------------------------------------------------------------------------

const modulePath = path.join(__dirname, '..', 'js', 'features', 'time-travel', 'regenerate-message.js');
let moduleSrc = fs.readFileSync(modulePath, 'utf-8');

// Strip all import statements (they are replaced by harness-provided globals).
moduleSrc = moduleSrc.replace(/^import\s+[\s\S]*?;\s*$/gm, '/* import stripped by harness */');
// Strip export keyword to expose the function in eval scope.
moduleSrc = moduleSrc.replace(/^export\s+(async\s+)?function\s+/gm, '$1function ');
// Strip 'use strict' that may interfere.
moduleSrc = moduleSrc.replace(/^['"]use strict['"];?\s*$/m, '');

// Provide harness-side stubs for the imports that the module references at
// top-level by name (state, pollHistory, resetLastHistoryFingerprint,
// streamController, revertService).
const harnessShim =
    'let state = global.__state || { isStreaming: false, isSending: false, currentChat: "default.json" };\n' +
    'let pollHistory = global.__pollHistory || (async function () {});\n' +
    'let resetLastHistoryFingerprint = global.__resetLastHistoryFingerprint || function () {};\n' +
    'let streamController = global.__streamController || { sendMessageStreaming: async function () {} };\n' +
    'let revertService = global.__revertService;\n';

moduleSrc = harnessShim + moduleSrc + '\nglobal.__regenerateMessage = regenerateMessage;\n';

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function freshDocument(messageEls) {
    const container = makeChatContainer(messageEls || []);
    global._mockDocument = makeMockDocument(container);
    global.document      = global._mockDocument;
    return container;
}

function ticks(n) {
    let p = Promise.resolve();
    for (let i = 0; i < n; i += 1) p = p.then(function () { return Promise.resolve(); });
    return p;
}

function resetTestState() {
    global.__state = { isStreaming: false, isSending: false, currentChat: 'default.json' };
    global.__streamController = { sendMessageStreaming: async function () {} };
    global.__revertService = null;
    global.__pollHistory = async function () {};
    global.__resetLastHistoryFingerprint = function () {};
    delete global.window.engineMode;
    global.window.showToast = undefined;
    global.window.StagingManager = undefined;
    global.window.ScrollManager  = undefined;
    global.window.loadFileTree   = undefined;
    delete global.window.streamController;
}

// ---------------------------------------------------------------------------
// ASCII purity self-check
// ---------------------------------------------------------------------------

process.stdout.write('\nGroup 0: ASCII purity\n');
{
    const selfSrc = fs.readFileSync(__filename, 'utf-8');
    const nonAscii = selfSrc.match(/[^\x00-\x7F]/g);
    assert(nonAscii === null,
        '0.1 test file is ASCII-only (found ' + (nonAscii ? nonAscii.length : 0) + ' non-ASCII bytes)');
}

// ---------------------------------------------------------------------------
// Async groups
// ---------------------------------------------------------------------------

async function runAsyncGroups() {

    // -----------------------------------------------------------------------
    // Group A: window.engineMode === 'rebuild' + revertService.regenerate present
    // -> Rebuild pipeline. revertService.regenerate gets called with the
    // resolved aiMessageIndex.
    // -----------------------------------------------------------------------
    process.stdout.write('\nGroup A: rebuild engine + revertService present -> Rebuild pipeline\n');
    {
        resetTestState();
        const u = makeMessage('user', 'q', 'msg-u-1');
        const a = makeMessage('ai',   'r', 'msg-a-1');
        freshDocument([u, a]);

        const regenCalls = [];
        global.__revertService = {
            regenerate: async function (aiIdx) { regenCalls.push(aiIdx); },
        };
        global.window.engineMode = 'rebuild';

        // Eval the module in this state; call regenerateMessage('msg-a-1').
        eval(moduleSrc);
        const regenerateMessage = global.__regenerateMessage;

        const fetchCalls = [];
        global.fetch = async function (url) { fetchCalls.push(url); return { ok: true, json: async function () { return {}; } }; };

        await regenerateMessage('msg-a-1');
        await ticks(4);

        assert(regenCalls.length === 1,         'A.1 revertService.regenerate called once');
        assert(regenCalls[0] === 1,             'A.2 aiMessageIndex resolved to DOM-chronological index 1');
        const stableHits = fetchCalls.filter(function (u) { return u === '/api/chat/regenerate'; });
        assert(stableHits.length === 0,         'A.3 Stable /api/chat/regenerate NOT hit');
    }

    // -----------------------------------------------------------------------
    // Group B: window.engineMode === 'stable' -> Stable pipeline
    // -----------------------------------------------------------------------
    process.stdout.write('\nGroup B: stable engine -> Stable pipeline\n');
    {
        resetTestState();
        const u = makeMessage('user', 'q', 'msg-u-2');
        const a = makeMessage('ai',   'r', 'msg-a-2');
        freshDocument([u, a]);

        global.__revertService = {
            regenerate: async function () { throw new Error('should not be called in stable mode'); },
        };
        global.window.engineMode = 'stable';
        global.confirm = function () { return true; };

        eval(moduleSrc);
        const regenerateMessage = global.__regenerateMessage;

        const fetchCalls = [];
        global.fetch = async function (url, opts) {
            fetchCalls.push({ url: url, opts: opts });
            return { ok: true, json: async function () { return { status: 'success', messages_removed: 1, files_restored: 0, user_message: 'q', target: 'windsurf' }; } };
        };

        await regenerateMessage('msg-a-2');
        await ticks(8);

        const stableHits = fetchCalls.filter(function (c) { return c.url === '/api/chat/regenerate'; });
        assert(stableHits.length === 1,                         'B.1 Stable /api/chat/regenerate hit once');
        assert(stableHits[0].opts && stableHits[0].opts.method === 'POST', 'B.2 POST method on legacy endpoint');
    }

    // -----------------------------------------------------------------------
    // Group C: window.engineMode undefined -> Stable pipeline (default)
    // -----------------------------------------------------------------------
    process.stdout.write('\nGroup C: engineMode undefined -> Stable pipeline (default)\n');
    {
        resetTestState();
        const u = makeMessage('user', 'q', 'msg-u-3');
        const a = makeMessage('ai',   'r', 'msg-a-3');
        freshDocument([u, a]);

        global.__revertService = {
            regenerate: async function () { throw new Error('should not be called'); },
        };
        // engineMode left undefined.
        global.confirm = function () { return true; };

        eval(moduleSrc);
        const regenerateMessage = global.__regenerateMessage;

        const fetchCalls = [];
        global.fetch = async function (url, opts) {
            fetchCalls.push({ url: url, opts: opts });
            return { ok: true, json: async function () { return { status: 'success', messages_removed: 1, files_restored: 0, user_message: 'q', target: 'windsurf' }; } };
        };

        await regenerateMessage('msg-a-3');
        await ticks(8);

        const stableHits = fetchCalls.filter(function (c) { return c.url === '/api/chat/regenerate'; });
        assert(stableHits.length === 1, 'C.1 Stable /api/chat/regenerate hit (default when engineMode undefined)');
    }

    // -----------------------------------------------------------------------
    // Group D: defensive fallback -- engineMode='rebuild' but revertService
    // missing -> Stable + console.warn
    // -----------------------------------------------------------------------
    process.stdout.write('\nGroup D: defensive fallback when revertService unavailable\n');
    {
        resetTestState();
        const u = makeMessage('user', 'q', 'msg-u-4');
        const a = makeMessage('ai',   'r', 'msg-a-4');
        freshDocument([u, a]);

        // revertService is null (no .regenerate available).
        global.__revertService = null;
        global.window.engineMode = 'rebuild';
        global.confirm = function () { return true; };

        eval(moduleSrc);
        const regenerateMessage = global.__regenerateMessage;

        const warnCalls = [];
        const origWarn = console.warn;
        console.warn = function (msg) { warnCalls.push(msg); };

        const fetchCalls = [];
        global.fetch = async function (url, opts) {
            fetchCalls.push({ url: url, opts: opts });
            return { ok: true, json: async function () { return { status: 'success', messages_removed: 1, files_restored: 0, user_message: 'q', target: 'windsurf' }; } };
        };

        await regenerateMessage('msg-a-4');
        await ticks(8);

        console.warn = origWarn;

        const stableHits = fetchCalls.filter(function (c) { return c.url === '/api/chat/regenerate'; });
        assert(stableHits.length === 1, 'D.1 Stable /api/chat/regenerate hit (defensive fallback)');
        assert(warnCalls.length >= 1,   'D.2 console.warn fired to flag the fallback');
        const warnedAboutRevert = warnCalls.some(function (m) { return /revertService/.test(m); });
        assert(warnedAboutRevert,        'D.3 warning text references revertService availability');
    }

    // -----------------------------------------------------------------------
    // Group E: streaming guard -- state.isStreaming=true blocks both pipelines.
    // -----------------------------------------------------------------------
    process.stdout.write('\nGroup E: streaming guard blocks dispatch\n');
    {
        resetTestState();
        const u = makeMessage('user', 'q', 'msg-u-5');
        const a = makeMessage('ai',   'r', 'msg-a-5');
        freshDocument([u, a]);

        global.__state = { isStreaming: true, isSending: false, currentChat: 'default.json' };
        const regenCalls = [];
        global.__revertService = {
            regenerate: async function (aiIdx) { regenCalls.push(aiIdx); },
        };
        global.window.engineMode = 'rebuild';
        const toastCalls = [];
        global.window.showToast = function (msg, kind) { toastCalls.push({ msg: msg, kind: kind }); };

        eval(moduleSrc);
        const regenerateMessage = global.__regenerateMessage;

        const fetchCalls = [];
        global.fetch = async function (url) { fetchCalls.push(url); return { ok: true, json: async function () { return {}; } }; };

        await regenerateMessage('msg-a-5');
        await ticks(4);

        assert(regenCalls.length === 0,           'E.1 revertService.regenerate NOT called when isStreaming');
        assert(fetchCalls.length === 0,           'E.2 no Stable POST when isStreaming');
        assert(toastCalls.length >= 1,            'E.3 warning toast fired');
        assert(toastCalls[0].kind === 'warning',  'E.4 toast kind is "warning"');
    }
}

// ---------------------------------------------------------------------------
// Run + summary
// ---------------------------------------------------------------------------

runAsyncGroups().then(function () {
    process.stdout.write('\n--- Results: ' + _passed + ' passed, ' + _failed + ' failed ---\n');
    if (_failed > 0) process.exit(1);
}).catch(function (err) {
    process.stderr.write('HARNESS ERROR: ' + err.message + '\n' + err.stack + '\n');
    process.exit(2);
});
