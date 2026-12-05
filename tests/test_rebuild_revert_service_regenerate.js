// tests/test_rebuild_revert_service_regenerate.js
//
// Sprint 12.5 Slice 2F -- revertService.regenerate(aiMessageIndex) coverage.
//
// Verifies the 5-step orchestration for the regenerate-as-fork-and-rewind
// path per spec section 5.10 (BINDING) and section 5.10.b (Above-Anchor
// Revert Preservation, BINDING per LA 2026-05-10):
//
//   Step 1: anchor resolution (reverse-walk skipping system_event rows)
//   Step 2: previewForkAndRewind dispatch
//   Step 3: confirm() dialog gating with descriptive text
//   Step 4: executeForkAndRewind dispatch (with anchor index, NOT ai index)
//   Step 5: streamController.sendMessageStreaming auto-resend
//
// Run: node tests/test_rebuild_revert_service_regenerate.js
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
// Minimal DOM shim (mirrors test_rebuild_revert_service_ai_anchor.js)
// ---------------------------------------------------------------------------

function makeElement(tag) {
    const el = {
        tagName:     String(tag).toUpperCase(),
        id:          '',
        className:   '',
        textContent: '',
        innerHTML:   '',
        innerText:   '',
        _attributes: {},
        _listeners:  {},
        _classList:  new Set(),
        children:    [],
        parentNode:  null,
        get classList() {
            const s = this._classList;
            return {
                add:      function () { for (let i = 0; i < arguments.length; i += 1) s.add(arguments[i]); },
                remove:   function () { for (let i = 0; i < arguments.length; i += 1) s.delete(arguments[i]); },
                contains: function (x) { return s.has(x); },
                toggle:   function (x) { if (s.has(x)) s.delete(x); else s.add(x); },
            };
        },
        setAttribute: function (k, v)  { this._attributes[k] = String(v); },
        getAttribute: function (k)     { return Object.prototype.hasOwnProperty.call(this._attributes, k) ? this._attributes[k] : null; },
        removeAttribute: function (k)  { delete this._attributes[k]; },
        appendChild: function (child)  { child.parentNode = this; this.children.push(child); return child; },
        removeChild: function (child)  {
            const i = this.children.indexOf(child);
            if (i !== -1) this.children.splice(i, 1);
            child.parentNode = null;
        },
        addEventListener: function (ev, fn) {
            if (!this._listeners[ev]) this._listeners[ev] = [];
            this._listeners[ev].push(fn);
        },
        removeEventListener: function (ev, fn) {
            if (!this._listeners[ev]) return;
            this._listeners[ev] = this._listeners[ev].filter(function (f) { return f !== fn; });
        },
        querySelector: function (selector) {
            // Minimal selector handling: '.leading-relaxed' returns the
            // first child with that class.
            const stripped = selector.replace(/^\./, '');
            for (let i = 0; i < this.children.length; i += 1) {
                if (this.children[i]._classList.has(stripped)) return this.children[i];
            }
            return null;
        },
        querySelectorAll: function () { return []; },
        focus: function () { /* no-op for these tests */ },
    };
    return el;
}

// Mock chat-history container that returns a configurable list of message
// elements when querySelectorAll('.chat-message') is called.
function makeChatContainer(messageEls) {
    const container = makeElement('div');
    container.id = 'chat-history';
    container.querySelectorAll = function (selector) {
        if (selector === '.chat-message') return messageEls.slice();
        return [];
    };
    return container;
}

// Build a message element with a given role class + body text. The body
// element carries class .leading-relaxed (matches the production DOM
// pattern at js/features/time-travel/revert-to-message.js line 56-60).
function makeMessage(role, text, msgId) {
    const el = makeElement('div');
    el._classList.add('chat-message');
    if (role === 'user') {
        el._classList.add('user-msg');
    } else if (role === 'ai') {
        el._classList.add('ai-msg');
    }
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
            if (id === 'chat-history') return chatContainer;
            return null;
        },
        createElement: function (tag) { return makeElement(tag); },
        querySelector:    function () { return null; },
        querySelectorAll: function () { return []; },
        addEventListener: function () {},
        removeEventListener: function () {},
        dispatchEvent:   function () { return true; },
    };
}

global.window = { requestAnimationFrame: function (fn) { fn(); } };
global.CustomEvent = function CustomEvent(type, opts) {
    this.type    = type;
    this.detail  = (opts && opts.detail) || null;
    this.bubbles = !!(opts && opts.bubbles);
};

// ---------------------------------------------------------------------------
// Mock RevertPreviewModal (regenerate orchestration does NOT use the modal,
// but the service module imports it at top of file so the mock satisfies the
// module-load contract).
// ---------------------------------------------------------------------------

class MockRevertPreviewModal {
    constructor(opts) { this.opts = opts || {}; }
    mount() {}
    show() {}
    hide() {}
    destroy() {}
    setLoading() {}
    setReady() {}
    setError() {}
    setConfirming() {}
}
global.MockRevertPreviewModal = MockRevertPreviewModal;

// ---------------------------------------------------------------------------
// Eval-strip loader for revert_service.js
// ---------------------------------------------------------------------------

const servicePath = path.join(__dirname, '..', 'js', 'services', 'revert_service.js');
let   serviceSrc  = fs.readFileSync(servicePath, 'utf-8');

serviceSrc = serviceSrc.replace(
    /^import\s*\{[\s\S]*?\}\s*from\s*['"]\.\.\/components\/revert-preview-modal\.js['"];?\s*$/m,
    '/* modal import replaced by test harness */'
);
// Slice 2F-1 corrective: history-poller imports replaced by test harness
// stubs so the eval-strip loader can resolve `pollHistory` +
// `resetLastHistoryFingerprint` without pulling the real ES module graph.
serviceSrc = serviceSrc.replace(
    /^import\s*\{[\s\S]*?\}\s*from\s*['"]\.\.\/features\/history-poller\.js['"];?\s*$/m,
    '/* history-poller import replaced by test harness */'
);
serviceSrc = serviceSrc.replace(/^export\s+(const|let|var|function|class)\s+/gm, '$1 ');
serviceSrc = serviceSrc.replace(/^export\s*\{[\s\S]*?\}\s*;?\s*$/gm, '');
serviceSrc = serviceSrc.replace(/^['"]use strict['"];?\s*$/m, '');
serviceSrc = 'const RevertPreviewModal = global.MockRevertPreviewModal;\n'
    + 'const pollHistory = function () { return (global.__pollHistoryStub || function () { return Promise.resolve(); }).apply(null, arguments); };\n'
    + 'const resetLastHistoryFingerprint = function () { return (global.__resetFingerprintStub || function () {}).apply(null, arguments); };\n'
    + serviceSrc;
serviceSrc += '\nglobal.__revertService = revertService;\n';

eval(serviceSrc);

const revertService = global.__revertService;

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function freshDocument(messageEls) {
    const container = makeChatContainer(messageEls || []);
    global._mockDocument = makeMockDocument(container);
    global.document      = global._mockDocument;
    return container;
}

function makeFetch(handlers) {
    return async function fetchMock(url, opts) {
        const body = (opts && opts.body) ? JSON.parse(opts.body) : {};
        for (let i = 0; i < handlers.length; i += 1) {
            const h = handlers[i];
            if (h.match(url, body)) {
                const resp = h.response(url, body);
                const jsonData = resp.json;
                return {
                    ok:     resp.ok !== false,
                    status: resp.status || 200,
                    json:   async function () { return jsonData; },
                };
            }
        }
        return {
            ok:     false,
            status: 500,
            json:   async function () { return { ok: false, code: 'unhandled', error: 'No mock for ' + url }; },
        };
    };
}

function ticks(n) {
    let p = Promise.resolve();
    for (let i = 0; i < n; i += 1) p = p.then(function () { return Promise.resolve(); });
    return p;
}

const PREVIEW_RESPONSE = {
    ok: true,
    affected_messages: { user_count: 1, ai_count: 1, discard_from_index: 0, discarded_previews: [] },
    affected_files:    [
        { path: '/workspace/foo.txt', net_action: 'delete', diff_stats: { added: 0, removed: 0 } },
        { path: '/workspace/bar.txt', net_action: 'restore', diff_stats: { added: 5, removed: 0 } },
    ],
    non_revertable: [],
    estimated_atomicity: 'atomic',
    confirm_token: 'tok-regenerate-001',
};

const EXECUTE_RESPONSE = {
    ok: true,
    status: 'ok',
    reverted_count: 2,
    ide_event_id: 'evt-regen-001',
    new_history_length: 1,
};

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
    // Group A: anchor resolution -- simple [user, ai]
    // Spec section 5.10 Step 1: reverse-walk from aiMessageIndex - 1.
    // -----------------------------------------------------------------------
    process.stdout.write('\nGroup A: anchor resolution -- simple [user, ai]\n');
    {
        const u = makeMessage('user', 'first prompt', 'msg-u-1');
        const a = makeMessage('ai',   'first reply',  'msg-a-1');
        freshDocument([u, a]);

        const previewCalls = [];
        const executeCalls = [];
        global.fetch = makeFetch([
            { match: function (url) { return url === '/api/engine-rebuild/revert/preview'; },
              response: function (url, body) { previewCalls.push(body); return { ok: true, status: 200, json: PREVIEW_RESPONSE }; } },
            { match: function (url) { return url === '/api/engine-rebuild/revert/execute'; },
              response: function (url, body) { executeCalls.push(body); return { ok: true, status: 200, json: EXECUTE_RESPONSE }; } },
        ]);

        const sendCalls = [];
        global.window.streamController = {
            sendMessageStreaming: async function (text, sid, skip) { sendCalls.push({ text: text, sid: sid, skip: skip }); },
        };
        global.confirm = function () { return true; };

        await revertService.regenerate(1);
        await ticks(4);

        assert(previewCalls.length === 1,                              'A.1 POST /preview called once');
        assert(previewCalls[0].at_message_index === 0,                 'A.2 preview at_message_index=0 (anchor user msg)');
        assert(previewCalls[0].scope === 'fork_and_rewind',            'A.3 preview scope=fork_and_rewind');
        assert(executeCalls.length === 1,                              'A.4 POST /execute called once');
        assert(executeCalls[0].at_message_index === 0,                 'A.5 execute at_message_index=0 (anchor user msg, NOT ai index)');
        assert(executeCalls[0].confirm_token === 'tok-regenerate-001', 'A.6 execute carries confirm_token from preview');
        assert(sendCalls.length === 1,                                 'A.7 sendMessageStreaming called once');
        assert(sendCalls[0].text === 'first prompt',                   'A.8 originalUserText captured from anchor body');
        assert(sendCalls[0].skip === true,                             'A.9 skipUserPersist=true (anchor remains in post-rewind chat)');
    }

    // -----------------------------------------------------------------------
    // Group B: anchor resolution -- multi-AI [user, ai, ai]
    // -----------------------------------------------------------------------
    process.stdout.write('\nGroup B: anchor resolution -- multi-AI [user, ai, ai]\n');
    {
        const u  = makeMessage('user', 'prompt-b', 'msg-u-b');
        const a1 = makeMessage('ai',   'reply-1',  'msg-a-b1');
        const a2 = makeMessage('ai',   'reply-2',  'msg-a-b2');
        freshDocument([u, a1, a2]);

        const previewCalls = [];
        const executeCalls = [];
        global.fetch = makeFetch([
            { match: function (url) { return url === '/api/engine-rebuild/revert/preview'; },
              response: function (url, body) { previewCalls.push(body); return { ok: true, status: 200, json: PREVIEW_RESPONSE }; } },
            { match: function (url) { return url === '/api/engine-rebuild/revert/execute'; },
              response: function (url, body) { executeCalls.push(body); return { ok: true, status: 200, json: EXECUTE_RESPONSE }; } },
        ]);
        const sendCalls = [];
        global.window.streamController = {
            sendMessageStreaming: async function (text, sid, skip) { sendCalls.push({ text: text, sid: sid, skip: skip }); },
        };
        global.confirm = function () { return true; };

        // Regenerate index 2 (second AI). Should walk back through a1 (skipped:
        // not user-msg) and resolve to u at index 0.
        await revertService.regenerate(2);
        await ticks(4);

        assert(previewCalls[0].at_message_index === 0, 'B.1 anchor resolved to user at index 0 (skipped intermediate AI)');
        assert(executeCalls[0].at_message_index === 0, 'B.2 execute carries anchor index 0');
        assert(sendCalls[0].text === 'prompt-b',       'B.3 originalUserText is the prompt at index 0');
    }

    // -----------------------------------------------------------------------
    // Group C: anchor resolution -- system_event row absent from .chat-message
    // The DOM-side .chat-message sibling list already excludes system_event
    // rows by construction (they render as inline pill divs without the
    // .chat-message class per js/features/history-poller.js line 224). The
    // anchor walker thus never observes them; this test confirms the
    // contract holds when the chat shape is [user, ai, ai] (the system_event
    // row is invisible to the walker because it is not in .chat-message).
    // -----------------------------------------------------------------------
    process.stdout.write('\nGroup C: anchor resolution -- system_event excluded by .chat-message filter\n');
    {
        // Production DOM does not put system_event=relay rows in .chat-message;
        // the chat-message list passed here mirrors that production reality.
        const u  = makeMessage('user', 'prompt-c', 'msg-u-c');
        const a1 = makeMessage('ai',   'reply-c1', 'msg-a-c1');
        const a2 = makeMessage('ai',   'reply-c2', 'msg-a-c2');
        freshDocument([u, a1, a2]);

        const previewCalls = [];
        global.fetch = makeFetch([
            { match: function (url) { return url === '/api/engine-rebuild/revert/preview'; },
              response: function (url, body) { previewCalls.push(body); return { ok: true, status: 200, json: PREVIEW_RESPONSE }; } },
            { match: function (url) { return url === '/api/engine-rebuild/revert/execute'; },
              response: function () { return { ok: true, status: 200, json: EXECUTE_RESPONSE }; } },
        ]);
        global.window.streamController = {
            sendMessageStreaming: async function () {},
        };
        global.confirm = function () { return true; };

        await revertService.regenerate(2);
        await ticks(4);

        assert(previewCalls[0].at_message_index === 0,
            'C.1 anchor resolution walks .chat-message list only (system_event rows excluded by DOM convention)');
    }

    // -----------------------------------------------------------------------
    // Group D: no preceding user message -> throws
    // -----------------------------------------------------------------------
    process.stdout.write('\nGroup D: no preceding user message throws\n');
    {
        const a = makeMessage('ai', 'orphan', 'msg-orphan');
        freshDocument([a]);

        global.fetch = makeFetch([]);
        global.window.streamController = { sendMessageStreaming: async function () {} };
        global.confirm = function () { return true; };

        let threw = false;
        let errMsg = '';
        try {
            await revertService.regenerate(0);
        } catch (e) {
            threw = true;
            errMsg = (e && e.message) || '';
        }
        assert(threw,                                       'D.1 regenerate throws when no preceding user message');
        assert(/no preceding user message/i.test(errMsg),   'D.2 error message references missing user message');
    }

    // -----------------------------------------------------------------------
    // Group E: cancel path -- confirm() returns false; zero side-effects
    // -----------------------------------------------------------------------
    process.stdout.write('\nGroup E: cancel path -- no side effects\n');
    {
        const u = makeMessage('user', 'cancel-test', 'msg-u-e');
        const a = makeMessage('ai',   'reply-e',     'msg-a-e');
        freshDocument([u, a]);

        const previewCalls = [];
        const executeCalls = [];
        global.fetch = makeFetch([
            { match: function (url) { return url === '/api/engine-rebuild/revert/preview'; },
              response: function (url, body) { previewCalls.push(body); return { ok: true, status: 200, json: PREVIEW_RESPONSE }; } },
            { match: function (url) { return url === '/api/engine-rebuild/revert/execute'; },
              response: function (url, body) { executeCalls.push(body); return { ok: true, status: 200, json: EXECUTE_RESPONSE }; } },
        ]);
        const sendCalls = [];
        global.window.streamController = {
            sendMessageStreaming: async function (text, sid, skip) { sendCalls.push({ text: text, sid: sid, skip: skip }); },
        };
        global.confirm = function () { return false; };

        await revertService.regenerate(1);
        await ticks(4);

        assert(previewCalls.length === 1, 'E.1 preview still fires (needed to render dialog text)');
        assert(executeCalls.length === 0, 'E.2 execute NOT called when user cancels');
        assert(sendCalls.length === 0,    'E.3 sendMessageStreaming NOT called when user cancels');
    }

    // -----------------------------------------------------------------------
    // Group F: confirm dialog text references BOTH messages-removed AND
    // files-rolled-back counts (spec section 5.10 Step 4).
    // -----------------------------------------------------------------------
    process.stdout.write('\nGroup F: confirm dialog text contains both counts\n');
    {
        const u = makeMessage('user', 'dialog-test', 'msg-u-f');
        const a = makeMessage('ai',   'reply-f',     'msg-a-f');
        freshDocument([u, a]);

        global.fetch = makeFetch([
            { match: function (url) { return url === '/api/engine-rebuild/revert/preview'; },
              response: function () { return { ok: true, status: 200, json: PREVIEW_RESPONSE }; } },
        ]);
        let capturedDialog = '';
        global.confirm = function (text) { capturedDialog = text; return false; };
        global.window.streamController = { sendMessageStreaming: async function () {} };

        await revertService.regenerate(1);
        await ticks(4);

        // PREVIEW_RESPONSE has user_count=1 + ai_count=1 -> 2 messages,
        // and 2 affected_files -> 2 file changes.
        assert(/2 messages/.test(capturedDialog),       'F.1 dialog text mentions messages-removed count (2 messages)');
        assert(/2 file changes/.test(capturedDialog),   'F.2 dialog text mentions files-rolled-back count (2 file changes)');
        assert(/Continue\?/.test(capturedDialog),       'F.3 dialog text ends with Continue? prompt');
    }

    // -----------------------------------------------------------------------
    // Group G: execute_failure -- error surfaced; sendMessageStreaming not called
    // -----------------------------------------------------------------------
    process.stdout.write('\nGroup G: execute failure surfaces error\n');
    {
        const u = makeMessage('user', 'fail-test', 'msg-u-g');
        const a = makeMessage('ai',   'reply-g',   'msg-a-g');
        freshDocument([u, a]);

        global.fetch = makeFetch([
            { match: function (url) { return url === '/api/engine-rebuild/revert/preview'; },
              response: function () { return { ok: true, status: 200, json: PREVIEW_RESPONSE }; } },
            { match: function (url) { return url === '/api/engine-rebuild/revert/execute'; },
              response: function () { return { ok: false, status: 500, json: { ok: false, code: 'server_error', error: 'simulated execute failure' } }; } },
        ]);
        const toastCalls = [];
        global.window.showToast = function (msg, kind) { toastCalls.push({ msg: msg, kind: kind }); };
        const sendCalls = [];
        global.window.streamController = {
            sendMessageStreaming: async function (text, sid, skip) { sendCalls.push({ text: text, sid: sid, skip: skip }); },
        };
        global.confirm = function () { return true; };

        let threw = false;
        try {
            await revertService.regenerate(1);
        } catch (_) { threw = true; }

        assert(threw,                                  'G.1 execute failure rethrows');
        assert(sendCalls.length === 0,                 'G.2 sendMessageStreaming NOT called on execute failure');
        const errToasts = toastCalls.filter(function (t) { return t.kind === 'error'; });
        assert(errToasts.length >= 1,                  'G.3 error toast surfaced on execute failure');
    }

    // -----------------------------------------------------------------------
    // Group H: section 5.10.b Above-Anchor Revert Preservation invariant
    // The argument-shape verification: executeForkAndRewind MUST be called
    // with the precedingUserMsgIndex (anchor user index), NOT the aiMessageIndex
    // and NOT a global-wipe sentinel. Backend's timestamp-anchored window
    // preserves above-anchor records by construction; verifying the argument
    // shape locks the construction-correctness invariant.
    // -----------------------------------------------------------------------
    process.stdout.write('\nGroup H: section 5.10.b above-anchor preservation -- correct anchor passed\n');
    {
        // Chat shape: [user-A, ai-A, user-B, ai-B]. Regenerate ai-B (index 3).
        // Anchor MUST resolve to user-B at index 2, NOT user-A at index 0.
        // Above-anchor records (timestamps before user-B) remain in EditLog.
        const uA = makeMessage('user', 'first prompt',  'msg-u-A');
        const aA = makeMessage('ai',   'first reply',   'msg-a-A');
        const uB = makeMessage('user', 'second prompt', 'msg-u-B');
        const aB = makeMessage('ai',   'second reply',  'msg-a-B');
        freshDocument([uA, aA, uB, aB]);

        const executeCalls = [];
        global.fetch = makeFetch([
            { match: function (url) { return url === '/api/engine-rebuild/revert/preview'; },
              response: function () { return { ok: true, status: 200, json: PREVIEW_RESPONSE }; } },
            { match: function (url) { return url === '/api/engine-rebuild/revert/execute'; },
              response: function (url, body) { executeCalls.push(body); return { ok: true, status: 200, json: EXECUTE_RESPONSE }; } },
        ]);
        global.window.streamController = { sendMessageStreaming: async function () {} };
        global.confirm = function () { return true; };

        await revertService.regenerate(3);
        await ticks(4);

        assert(executeCalls.length === 1,             'H.1 execute called once');
        assert(executeCalls[0].at_message_index === 2,
            'H.2 anchor is the IMMEDIATELY-preceding user message (index 2), preserving above-anchor records by timestamp window');
        assert(executeCalls[0].at_message_index !== 3,
            'H.3 anchor is NOT the aiMessageIndex (would over-fork)');
        assert(executeCalls[0].at_message_index !== 0,
            'H.4 anchor is NOT the earliest user message (would discard above-anchor records)');
        assert(executeCalls[0].scope === 'fork_and_rewind',
            'H.5 scope is fork_and_rewind (not a global wipe sentinel)');
    }

    // -----------------------------------------------------------------------
    // Group I: Slice 2F-1 corrective -- UI cleanup parity with Stable path.
    //
    // Mirrors the 6-action sequence at js/features/time-travel/
    // regenerate-message.js lines 132-145. Verifies (a) all 6 cleanup
    // actions fire, and (b) every cleanup action precedes sendMessageStreaming
    // in invocation order. Without this block the user sees the discarded AI
    // bubble alongside the new streaming bubble until the next polling tick.
    // -----------------------------------------------------------------------
    process.stdout.write('\nGroup I: Slice 2F-1 UI cleanup parity (cleanup precedes auto-resend)\n');
    {
        const u = makeMessage('user', 'cleanup-test', 'msg-u-i');
        const a = makeMessage('ai',   'reply-i',      'msg-a-i');
        const container = freshDocument([u, a]);
        // Capture innerHTML writes so the chat-clear action is observable.
        let chatHtmlWrites = 0;
        Object.defineProperty(container, 'innerHTML', {
            configurable: true,
            get: function () { return ''; },
            set: function (_v) {
                chatHtmlWrites += 1;
                callOrder.push('chatContainer.innerHTML=');
            },
        });

        const callOrder = [];

        global.fetch = makeFetch([
            { match: function (url) { return url === '/api/engine-rebuild/revert/preview'; },
              response: function () { return { ok: true, status: 200, json: PREVIEW_RESPONSE }; } },
            { match: function (url) { return url === '/api/engine-rebuild/revert/execute'; },
              response: function () { return { ok: true, status: 200, json: EXECUTE_RESPONSE }; } },
        ]);

        // Stub all 6 cleanup surfaces + sendMessageStreaming to record order.
        global.window.StagingManager = {
            reset: function () { callOrder.push('StagingManager.reset'); },
        };
        global.window.ScrollManager = {
            showSkeleton: function () { callOrder.push('ScrollManager.showSkeleton'); },
        };
        global.window.loadFileTree = function () { callOrder.push('loadFileTree'); };
        global.__resetFingerprintStub = function () { callOrder.push('resetLastHistoryFingerprint'); };
        global.__pollHistoryStub = function () {
            callOrder.push('pollHistory');
            return Promise.resolve();
        };
        global.window.streamController = {
            sendMessageStreaming: async function () { callOrder.push('sendMessageStreaming'); },
        };
        global.confirm = function () { return true; };

        await revertService.regenerate(1);
        await ticks(4);

        const sendIdx = callOrder.indexOf('sendMessageStreaming');
        assert(sendIdx !== -1,                                                'I.1 sendMessageStreaming was invoked');
        assert(callOrder.indexOf('StagingManager.reset') !== -1 && callOrder.indexOf('StagingManager.reset') < sendIdx,
            'I.2 StagingManager.reset fires BEFORE sendMessageStreaming');
        assert(chatHtmlWrites >= 1 && callOrder.indexOf('chatContainer.innerHTML=') < sendIdx,
            'I.3 chatContainer.innerHTML cleared BEFORE sendMessageStreaming');
        assert(callOrder.indexOf('ScrollManager.showSkeleton') !== -1 && callOrder.indexOf('ScrollManager.showSkeleton') < sendIdx,
            'I.4 ScrollManager.showSkeleton fires BEFORE sendMessageStreaming');
        assert(callOrder.indexOf('loadFileTree') !== -1 && callOrder.indexOf('loadFileTree') < sendIdx,
            'I.5 loadFileTree fires BEFORE sendMessageStreaming');
        assert(callOrder.indexOf('resetLastHistoryFingerprint') !== -1 && callOrder.indexOf('resetLastHistoryFingerprint') < sendIdx,
            'I.6 resetLastHistoryFingerprint fires BEFORE sendMessageStreaming');
        assert(callOrder.indexOf('pollHistory') !== -1 && callOrder.indexOf('pollHistory') < sendIdx,
            'I.7 pollHistory fires BEFORE sendMessageStreaming');

        // Cleanup test-only stubs to avoid leaking into later groups.
        delete global.__resetFingerprintStub;
        delete global.__pollHistoryStub;
        delete global.window.StagingManager;
        delete global.window.ScrollManager;
        delete global.window.loadFileTree;
    }
}

// ---------------------------------------------------------------------------
// Run async groups + summary
// ---------------------------------------------------------------------------

runAsyncGroups().then(function () {
    process.stdout.write('\n--- Results: ' + _passed + ' passed, ' + _failed + ' failed ---\n');
    if (_failed > 0) process.exit(1);
}).catch(function (err) {
    process.stderr.write('HARNESS ERROR: ' + err.message + '\n' + err.stack + '\n');
    process.exit(2);
});
