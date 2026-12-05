// tests/test_stream_controller_msg_id.js
//
// Sprint 12.6 Phase C BUG-3-double-prime
// Verifies that after API.sendMessage resolves, the user-msg bubble's
// data-msg-id attribute is reconciled from the client ephemeral id
// (format: msg- + timestamp) to the server-assigned persistent id
// (format: msg_ + 12 hex chars, e.g. msg_d647510a4b1e).
//
// Four scenarios:
//   1. Happy path: server returns message_id -> bubble attribute updated.
//   2. Missing message_id in response -> client ephemeral id preserved.
//   3. API throws -> bubble removed, no crash.
//   4. Null API response -> client ephemeral id preserved, no crash.
//
// Harness: eval-strip pattern matching other stream-controller-adjacent
// tests in this suite. Strips ES module imports and replaces with stubs
// so the file runs in Node.js without a bundler.
//
// Run: node tests/test_stream_controller_msg_id.js

'use strict';

const fs   = require('fs');
const path = require('path');

let _passed = 0;
let _failed = 0;

function assert(condition, label) {
    if (condition) {
        _passed += 1;
        console.log(`  PASS  ${label}`);
    } else {
        _failed += 1;
        console.log(`  FAIL  ${label}`);
    }
}

// -----------------------------------------------------------------------
// Minimal DOM shim
// -----------------------------------------------------------------------

function makeElement(tag) {
    const el = {
        tagName:    String(tag).toUpperCase(),
        id:         '',
        className:  '',
        textContent: '',
        innerHTML:  '',
        children:   [],
        parentNode: null,
        _attributes: {},
        _listeners:  {},
        scrollTop:   0,
        scrollHeight: 0,
        _value:     '',
        style:      {},
        get value() { return this._value; },
        set value(v) { this._value = String(v); },

        setAttribute(k, v) { this._attributes[k] = String(v); },
        getAttribute(k) {
            return Object.prototype.hasOwnProperty.call(this._attributes, k)
                ? this._attributes[k] : null;
        },
        removeAttribute(k) { delete this._attributes[k]; },
        dataset: {},

        appendChild(child) {
            child.parentNode = this;
            this.children.push(child);
            return child;
        },
        removeChild(child) {
            const i = this.children.indexOf(child);
            if (i !== -1) this.children.splice(i, 1);
            child.parentNode = null;
        },
        remove() {
            if (this.parentNode) this.parentNode.removeChild(this);
        },

        addEventListener(ev, fn) {
            if (!this._listeners[ev]) this._listeners[ev] = [];
            this._listeners[ev].push(fn);
        },
        removeEventListener() {},
        focus() {},
        contains(other) { return other === this; },

        // Extracts the first data-msg-id from the raw HTML string and
        // registers a child element so querySelector can find it.
        insertAdjacentHTML(position, html) {
            const match = html.match(/data-msg-id="([^"]+)"/);
            if (match) {
                const child = makeElement('div');
                child._attributes['data-msg-id'] = match[1];
                child.parentNode = this;
                this.children.push(child);
            }
        },

        // Supports [data-msg-id="..."] selector only -- sufficient for
        // the paths exercised in these tests.
        querySelector(selector) {
            const m = selector.match(/\[data-msg-id="([^"]+)"\]/);
            if (m) return this._findByDataMsgId(m[1]);
            return null;
        },

        _findByDataMsgId(targetId) {
            if (this._attributes['data-msg-id'] === targetId) return this;
            for (const c of this.children) {
                const hit = c._findByDataMsgId ? c._findByDataMsgId(targetId) : null;
                if (hit) return hit;
            }
            return null;
        },
    };
    return el;
}

// -----------------------------------------------------------------------
// Global stubs
// -----------------------------------------------------------------------

const mockChatHistory = makeElement('div');
mockChatHistory.id = 'chat-history';

const mockInput = makeElement('input');
mockInput.id = 'prompt-input';
mockInput._value = 'hello world';

const mockDocument = {
    body:          makeElement('body'),
    activeElement: null,
    _byId: { 'chat-history': mockChatHistory, 'prompt-input': mockInput },
    createElement(tag)  { return makeElement(tag); },
    getElementById(id)  { return this._byId[id] || null; },
    querySelector(sel)  {
        // Delegate data-msg-id lookups to the chat history tree.
        const m = sel.match(/\[data-msg-id="([^"]+)"\]/);
        if (m) return mockChatHistory._findByDataMsgId(m[1]);
        return null;
    },
    addEventListener()    {},
    removeEventListener() {},
};

global.document = mockDocument;

global.window = {
    requestAnimationFrame: (fn) => fn(),
    interactionMode:               'code',
    _orchestraV2Enabled:           false,
    ScrollManager:                 null,
    StagingManager:                null,
    statusIndicator:               null,
    StreamingMarkdownRenderer:     null,
    sendMessageStreaming:          null,   // patched after load
    ErrorHandler:                  null,
    _hyperRelayActiveStreamState:  null,
    refreshContextWheel:           null,
    setStreamingState:             null,
    getActiveFileContext:          null,
    getRelayEnabledSnapshot:       null,
    showToast:                     null,
    pendingAttachments:            [],
};

// State stubs
const mockState = { isSending: false, pendingAttachments: [], currentChat: 'test.json' };
const mockActions = {
    setSending(v)       { mockState.isSending = v; },
    setStreaming()       {},
    clearAttachments()  {},
    isSendingStuck()    { return false; },
};

// API stub -- controlled per-test via module-scope variables
let _apiResponse  = { status: 'sent', id: 'cmd-1', message_id: 'msg_abc123def456' };
let _apiThrows    = false;
const mockAPI = {
    sendMessage: async function () {
        if (_apiThrows) throw new Error('Network error');
        return _apiResponse;
    },
};

// Engine dispatcher stub -- resolves immediately; not the focus of these tests
const mockEngineDispatcher = {
    abort() {},
    dispatchChatStream: async function () {},
};

// StreamState stub
function MockStreamState(opts) { Object.assign(this, opts); }

// All event handlers are no-ops in this harness
const _noop = () => {};

global.__sc = {
    state:          mockState,
    actions:        mockActions,
    API:            mockAPI,
    dispatcher:     mockEngineDispatcher,
    StreamState:    MockStreamState,
};

// -----------------------------------------------------------------------
// Load stream-controller.js via eval-strip
// -----------------------------------------------------------------------

function loadStreamController() {
    const src = fs.readFileSync(
        path.join(__dirname, '..', 'js', 'features', 'streaming', 'stream-controller.js'),
        'utf-8'
    );

    // Strip all ES module import statements (single-line and multi-line
    // destructured forms) and replace with global stubs.
    let cjs = src.replace(
        /import\s*\{[\s\S]*?\}\s*from\s*['"][^'"]+['"];?\n?/g,
        ''
    );
    // ...and bare side-effect imports (phonesend-3 loads chat-steer.js so).
    cjs = cjs.replace(/^import\s*['"][^'"]+['"];?\r?\n?/gm, '');

    // Remove export keyword from the exported function declaration
    cjs = cjs.replace(
        /^export\s+(async\s+function|function)\s+/gm,
        '$1 '
    );
    cjs = cjs.replace(/^export\s*\{[\s\S]*?\}\s*;?\s*\n?/gm, '');

    // Prepend stub declarations that fill the stripped import names
    const stubs = `
const state         = global.__sc.state;
const actions       = global.__sc.actions;
const API           = global.__sc.API;
const engineDispatcher = global.__sc.dispatcher;
const StreamState   = global.__sc.StreamState;
// stopall-e-fix: the send takes the click's Stop stamp (not under test here).
const stopController = { stampClick: () => null, isStop: (e) => !!e && (e.name === 'AbortError' || e.stopped === true) };
const escapeHtml    = (s) => String(s)
    .replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
// Handler stubs (no-op for all events -- not under test here)
const heartbeatHandler   = () => {};
const errorHandler       = () => {};
const handoffHandler     = () => {};
const checkpointHandlers = { start:()=>{}, stage:()=>{}, complete:()=>{} };
const textHandler        = () => {};
const thoughtHandlers    = { start:()=>{}, update:()=>{}, end:()=>{} };
const webSearchHandlers  = { start:()=>{}, end:()=>{}, citations:()=>{} };
const stagingFlushHandler = () => {};
const approvalHandler    = () => {};
const sessionStartHandler = () => {};
const agentDoneHandler   = () => {};
const doneHandler        = () => {};
const agentSwapHandler   = () => {};
const toolStartHandler   = () => {};
const toolDeltaHandler   = () => {};
const toolEndHandler     = () => {};
const toolResultHandler  = () => {};
// keypool-c2b: Continue on the keys-paused card (continue-reply.js) -- not under test here
const installContinueReply = () => {};
const refreshContinueCards = () => {};
`;
    cjs = stubs + cjs;

    // Expose the orchestrator function as a global
    cjs += '\nglobal.__sendMessageStreaming = sendMessageStreaming;\n';

    eval(cjs); // eslint-disable-line no-eval
}

loadStreamController();
const sendMessageStreaming = global.__sendMessageStreaming;
global.window.sendMessageStreaming = sendMessageStreaming;

// -----------------------------------------------------------------------
// Per-test reset
// -----------------------------------------------------------------------

function resetAll() {
    mockState.isSending        = false;
    mockState.pendingAttachments = [];
    mockState.currentChat      = 'test.json';
    mockChatHistory.children   = [];
    mockInput._value           = 'hello world';
    _apiResponse               = { status: 'sent', id: 'cmd-1', message_id: 'msg_abc123def456' };
    _apiThrows                 = false;
}

// -----------------------------------------------------------------------
// Tests
// -----------------------------------------------------------------------

(async () => {

    // ------------------------------------------------------------------
    // Test 1 -- Happy path: server message_id reconciles the bubble id
    // ------------------------------------------------------------------
    console.log('\nTest 1: data-msg-id updated to server id after successful send');
    resetAll();
    _apiResponse = { status: 'sent', id: 'cmd-1', message_id: 'msg_abc123def456' };

    await sendMessageStreaming('hello world');

    const bubble1 = mockChatHistory.children[0];
    assert(!!bubble1, 'user-msg bubble inserted into chat history');
    const msgId1 = bubble1 ? bubble1.getAttribute('data-msg-id') : null;
    assert(msgId1 === 'msg_abc123def456',
        `data-msg-id reconciled to server id 'msg_abc123def456' (got: '${msgId1}')`);

    // ------------------------------------------------------------------
    // Test 2 -- Missing message_id: client ephemeral id preserved
    // ------------------------------------------------------------------
    console.log('\nTest 2: missing message_id in response -- client ephemeral id preserved');
    resetAll();
    _apiResponse = { status: 'sent', id: 'cmd-1' }; // no message_id field

    await sendMessageStreaming('hello world');

    const bubble2 = mockChatHistory.children[0];
    const msgId2  = bubble2 ? bubble2.getAttribute('data-msg-id') : null;
    assert(!!bubble2, 'user-msg bubble inserted when message_id absent');
    assert(msgId2 !== null && msgId2.startsWith('msg-'),
        `client ephemeral id preserved (got: '${msgId2}')`);
    assert(msgId2 !== 'msg_abc123def456',
        'bubble NOT updated with undefined server id');

    // ------------------------------------------------------------------
    // Test 3 -- API throws: bubble removed, function does not crash
    // ------------------------------------------------------------------
    console.log('\nTest 3: API failure -- bubble removed, no crash');
    resetAll();
    _apiThrows = true;

    await sendMessageStreaming('hello world');

    // Error handler removes the bubble element from the DOM
    const count3 = mockChatHistory.children.length;
    assert(count3 === 0,
        `bubble removed after API failure (${count3} elements remain)`);

    // ------------------------------------------------------------------
    // Test 4 -- Null API response: client ephemeral id preserved
    // ------------------------------------------------------------------
    console.log('\nTest 4: null API response -- client ephemeral id preserved, no crash');
    resetAll();
    _apiResponse = null;
    _apiThrows   = false;

    await sendMessageStreaming('hello world');

    const bubble4 = mockChatHistory.children[0];
    const msgId4  = bubble4 ? bubble4.getAttribute('data-msg-id') : null;
    assert(!!bubble4, 'user-msg bubble inserted even when response is null');
    assert(msgId4 !== null && msgId4.startsWith('msg-'),
        `client ephemeral id preserved on null response (got: '${msgId4}')`);

    // ------------------------------------------------------------------
    // Summary
    // ------------------------------------------------------------------
    console.log(`\n--------------------------------------------------`);
    console.log(`Results: ${_passed} passed, ${_failed} failed`);
    if (_failed > 0) process.exit(1);

})().catch(err => {
    console.error('Test suite threw an unhandled error:', err);
    process.exit(1);
});
