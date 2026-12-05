// tests/test_rebuild_revert_service_ai_anchor.js
//
// Sprint 12.5 Slice 1C -- AI-anchor preview/execute integration tests.
//
// Verifies that revertService accepts an assistant-role message index as the
// anchor without any role-restricting rejection. The service is already
// role-agnostic at the code level; these tests document and lock that
// invariant per spec Section 5.7 + ADR-006.
//
// Coverage:
//   Group A:  previewFork accepts assistant-role messageIndex unchanged
//   Group B:  previewRewind accepts assistant-role messageIndex; response
//             carries collated affected_files (net_action key present)
//   Group C:  previewForkAndRewind accepts assistant-role messageIndex;
//             both affected_messages and affected_files present
//   Group D:  executeFork passes assistant-role messageIndex with no
//             role-validation field in the request body
//
// Run: node tests/test_rebuild_revert_service_ai_anchor.js

'use strict';

const fs   = require('fs');
const path = require('path');

let _passed = 0;
let _failed = 0;

function assert(condition, label) {
    if (condition) {
        _passed += 1;
        process.stdout.write(`  PASS  ${label}\n`);
    } else {
        _failed += 1;
        process.stdout.write(`  FAIL  ${label}\n`);
    }
}

// ---------------------------------------------------------------------------
// Minimal DOM shim
// ---------------------------------------------------------------------------

function makeElement(tag) {
    const el = {
        tagName:     String(tag).toUpperCase(),
        id:          '',
        className:   '',
        textContent: '',
        innerHTML:   '',
        _attributes: {},
        _listeners:  {},
        _classList:  new Set(),
        children:    [],
        parentNode:  null,
        get classList() {
            const s = this._classList;
            return {
                add:      (...a) => a.forEach(x => s.add(x)),
                remove:   (...a) => a.forEach(x => s.delete(x)),
                contains: x => s.has(x),
                toggle:   x => { if (s.has(x)) s.delete(x); else s.add(x); },
            };
        },
        setAttribute(k, v)  { this._attributes[k] = String(v); },
        getAttribute(k)     { return Object.prototype.hasOwnProperty.call(this._attributes, k) ? this._attributes[k] : null; },
        removeAttribute(k)  { delete this._attributes[k]; },
        appendChild(child)  { child.parentNode = this; this.children.push(child); return child; },
        removeChild(child)  {
            const i = this.children.indexOf(child);
            if (i !== -1) this.children.splice(i, 1);
            child.parentNode = null;
        },
        addEventListener(ev, fn) {
            if (!this._listeners[ev]) this._listeners[ev] = [];
            this._listeners[ev].push(fn);
        },
        removeEventListener(ev, fn) {
            if (!this._listeners[ev]) return;
            this._listeners[ev] = this._listeners[ev].filter(f => f !== fn);
        },
        focus() { global._mockDocument.activeElement = this; },
    };
    return el;
}

function makeMockDocument() {
    const body = makeElement('body');
    const doc = {
        body,
        activeElement: body,
        _docListeners:     {},
        _dispatchedEvents: [],
        createElement(tag) { return makeElement(tag); },
        getElementById()   { return null; },
        querySelector()    { return null; },
        querySelectorAll() { return []; },
        addEventListener(ev, fn) {
            if (!this._docListeners[ev]) this._docListeners[ev] = [];
            this._docListeners[ev].push(fn);
        },
        removeEventListener(ev, fn) {
            if (!this._docListeners[ev]) return;
            this._docListeners[ev] = this._docListeners[ev].filter(f => f !== fn);
        },
        dispatchEvent(ev) {
            this._dispatchedEvents.push(ev);
            const handlers = this._docListeners[ev.type] || [];
            handlers.forEach(fn => fn(ev));
            return true;
        },
    };
    return doc;
}

global.window = { requestAnimationFrame: (fn) => fn() };
global.CustomEvent = function CustomEvent(type, opts) {
    this.type    = type;
    this.detail  = (opts && opts.detail) || null;
    this.bubbles = !!(opts && opts.bubbles);
};

// ---------------------------------------------------------------------------
// Mock RevertPreviewModal
// ---------------------------------------------------------------------------

const _modalInstances = [];

class MockRevertPreviewModal {
    constructor(opts) {
        this.opts       = opts || {};
        this.variant    = opts.variant;
        this._state     = opts.state || (opts.payload ? 'ready' : 'loading');
        this._calls     = [];
        this._destroyed = false;
        this._hidden    = false;
        this._mounted   = false;
        _modalInstances.push(this);
    }
    mount()         { this._mounted = true;  this._calls.push('mount'); }
    show()          { this._calls.push('show'); }
    hide()          { this._hidden = true;   this._calls.push('hide'); }
    destroy()       { this._destroyed = true; this._calls.push('destroy'); }
    setLoading()    { this._state = 'loading';    this._calls.push('setLoading'); }
    setReady(p)     { this._state = 'ready';      this._calls.push({ setReady: p }); }
    setError(m)     { this._state = 'error';      this._calls.push({ setError: m }); }
    setConfirming() { this._state = 'confirming'; this._calls.push('setConfirming'); }
    getState()      { return this._state; }
    triggerConfirm(){ if (typeof this.opts.onConfirm === 'function') this.opts.onConfirm(); }
    triggerCancel() { if (typeof this.opts.onCancel  === 'function') this.opts.onCancel();  }
    triggerRetry()  { if (typeof this.opts.onRetry   === 'function') this.opts.onRetry();   }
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
// Slice 2F-1 corrective: history-poller imports replaced by harness stubs.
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

global._mockDocument = makeMockDocument();
global.document = global._mockDocument;

eval(serviceSrc);

const revertService = global.__revertService;

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function freshDocument() {
    const doc = makeMockDocument();
    global._mockDocument = doc;
    global.document = doc;
    return doc;
}

function makeFetch(handlers) {
    return async function fetchMock(url, opts) {
        const body = (opts && opts.body) ? JSON.parse(opts.body) : {};
        for (const h of handlers) {
            if (h.match(url, body)) {
                const resp = h.response(url, body);
                const jsonData = resp.json;
                return {
                    ok:     resp.ok !== false,
                    status: resp.status || 200,
                    json:   async () => jsonData,
                };
            }
        }
        return {
            ok:     false,
            status: 500,
            json:   async () => ({ ok: false, code: 'unhandled', error: `No mock for ${url}` }),
        };
    };
}

function ticks(n) {
    let p = Promise.resolve();
    for (let i = 0; i < n; i++) p = p.then(() => Promise.resolve());
    return p;
}

// Canned preview response shape for an AI-anchored fork (spec Section 5.7):
// at_message_index=4 points at an assistant message; only ai_count increments.
const PREVIEW_AI_FORK = {
    ok: true,
    affected_files: null,
    affected_messages: {
        user_count: 0,
        ai_count: 1,
        discard_from_index: 5,
        discarded_previews: [],
    },
    non_revertable: [],
    estimated_atomicity: 'atomic',
    confirm_token: 'tok-ai-anchor-fork',
};

// Canned preview for rewind scope -- collated affected_files (spec Section 5.6).
const PREVIEW_AI_REWIND = {
    ok: true,
    affected_files: [
        {
            path: '/workspace/src/agent_runner.py',
            net_action: 'restore',
            diff_stats: { added: 12, removed: 5 },
        },
    ],
    affected_messages: null,
    non_revertable: [],
    estimated_atomicity: 'atomic',
    confirm_token: 'tok-ai-anchor-rewind',
};

// Canned preview for fork_and_rewind scope -- both axes populated.
const PREVIEW_AI_FORK_AND_REWIND = {
    ok: true,
    affected_files: [
        {
            path: '/workspace/src/dispatcher.py',
            net_action: 'delete',
            diff_stats: { added: 0, removed: 0 },
        },
    ],
    affected_messages: {
        user_count: 0,
        ai_count: 2,
        discard_from_index: 7,
        discarded_previews: [],
    },
    non_revertable: [],
    estimated_atomicity: 'atomic',
    confirm_token: 'tok-ai-fork-and-rewind',
};

const CANNED_EXECUTE = {
    ok: true,
    status: 'ok',
    reverted_count: 1,
    ide_event_id: 'evt-ai-001',
    new_history_length: 5,
};

// ---------------------------------------------------------------------------
// ASCII purity of this test file
// ---------------------------------------------------------------------------

process.stdout.write('\nGroup 0: ASCII purity\n');
{
    const selfSrc = fs.readFileSync(__filename, 'utf-8');
    const nonAscii = selfSrc.match(/[^\x00-\x7F]/g);
    assert(nonAscii === null,
        `0.1 test file is ASCII-only (found ${nonAscii ? nonAscii.length : 0} non-ASCII bytes)`);
}

// ---------------------------------------------------------------------------
// Async groups
// ---------------------------------------------------------------------------

async function runAsyncGroups() {

    // -----------------------------------------------------------------------
    // Group A: previewFork accepts assistant-role messageIndex unchanged
    // Spec Section 5.7: at_message_index=4 is an assistant message in a
    // 3-user / 4-AI handoff chain; the service must pass it through as-is.
    // -----------------------------------------------------------------------
    process.stdout.write('\nGroup A: previewFork accepts assistant-role messageIndex unchanged\n');
    {
        freshDocument();
        _modalInstances.length = 0;

        const previewCalls = [];
        global.fetch = makeFetch([
            {
                match: (url) => url === '/api/engine-rebuild/revert/preview',
                response: (url, body) => {
                    previewCalls.push(body);
                    return { ok: true, status: 200, json: PREVIEW_AI_FORK };
                },
            },
        ]);

        // Index 4 is an AI message in a handoff chain (user=0,ai=1,ai=2,user=3,ai=4).
        revertService.previewFork(4);
        await ticks(6);

        assert(previewCalls.length >= 1,            'A.1 POST /preview called for AI-anchor fork');
        assert(previewCalls[0].at_message_index === 4, 'A.2 at_message_index=4 (AI message) passed through unchanged');
        assert(previewCalls[0].scope === 'fork',    'A.3 scope="fork" present');
        assert(!Object.prototype.hasOwnProperty.call(previewCalls[0], 'message_role'),
            'A.4 no role-restriction field in request body');

        const modal = _modalInstances[0];
        assert(modal !== undefined,       'A.5 modal constructed');
        assert(modal.variant === 'fork',  'A.6 modal variant="fork"');

        const readyCalls = (modal._calls || []).filter(c => c && typeof c === 'object' && 'setReady' in c);
        assert(readyCalls.length >= 1,   'A.7 modal.setReady() called -- preview response accepted');

        const payload = (readyCalls[0] || {}).setReady || {};
        assert(payload.confirm_token === 'tok-ai-anchor-fork', 'A.8 confirm_token present in ready payload');
        assert(payload.affected_messages && payload.affected_messages.ai_count === 1,
            'A.9 affected_messages reflects AI discard count');

        modal.triggerCancel();
        await ticks(2);
    }

    // -----------------------------------------------------------------------
    // Group B: previewRewind accepts assistant-role messageIndex;
    // response carries collated affected_files shape (net_action key present)
    // per spec Section 5.6 + 5.7 combined.
    // -----------------------------------------------------------------------
    process.stdout.write('\nGroup B: previewRewind -- AI anchor + collated affected_files\n');
    {
        freshDocument();
        _modalInstances.length = 0;

        const previewCalls = [];
        global.fetch = makeFetch([
            {
                match: (url) => url === '/api/engine-rebuild/revert/preview',
                response: (url, body) => {
                    previewCalls.push(body);
                    return { ok: true, status: 200, json: PREVIEW_AI_REWIND };
                },
            },
        ]);

        // Index 5 is an assistant message mid-chain.
        revertService.previewRewind(5);
        await ticks(6);

        assert(previewCalls.length >= 1,               'B.1 POST /preview called for AI-anchor rewind');
        assert(previewCalls[0].at_message_index === 5, 'B.2 at_message_index=5 (AI message) passed through');
        assert(previewCalls[0].scope === 'rewind',     'B.3 scope="rewind" present');

        const modal = _modalInstances[0];
        assert(modal !== undefined, 'B.4 modal constructed');

        const readyCalls = (modal._calls || []).filter(c => c && typeof c === 'object' && 'setReady' in c);
        assert(readyCalls.length >= 1, 'B.5 modal.setReady() called');

        const payload = (readyCalls[0] || {}).setReady || {};
        assert(Array.isArray(payload.affected_files) && payload.affected_files.length === 1,
            'B.6 affected_files is a one-entry collated array (per spec Section 5.6)');
        assert(payload.affected_files[0].net_action === 'restore',
            'B.7 affected_files[0].net_action="restore" (collated shape, not legacy action key)');
        assert(payload.affected_files[0].diff_stats &&
               typeof payload.affected_files[0].diff_stats.added === 'number',
            'B.8 diff_stats present with numeric added count');

        modal.triggerCancel();
        await ticks(2);
    }

    // -----------------------------------------------------------------------
    // Group C: previewForkAndRewind accepts assistant-role messageIndex;
    // both affected_messages and affected_files populate for the combined scope.
    // -----------------------------------------------------------------------
    process.stdout.write('\nGroup C: previewForkAndRewind -- AI anchor, both axes populated\n');
    {
        freshDocument();
        _modalInstances.length = 0;

        const previewCalls = [];
        global.fetch = makeFetch([
            {
                match: (url) => url === '/api/engine-rebuild/revert/preview',
                response: (url, body) => {
                    previewCalls.push(body);
                    return { ok: true, status: 200, json: PREVIEW_AI_FORK_AND_REWIND };
                },
            },
        ]);

        // Index 6 is an AI message in a 10-turn handoff chain.
        revertService.previewForkAndRewind(6);
        await ticks(6);

        assert(previewCalls.length >= 1,               'C.1 POST /preview called for AI fork_and_rewind');
        assert(previewCalls[0].at_message_index === 6, 'C.2 at_message_index=6 (AI message) passed through');
        assert(previewCalls[0].scope === 'fork_and_rewind', 'C.3 scope="fork_and_rewind" present');

        const modal = _modalInstances[0];
        assert(modal !== undefined, 'C.4 modal constructed');

        const readyCalls = (modal._calls || []).filter(c => c && typeof c === 'object' && 'setReady' in c);
        assert(readyCalls.length >= 1, 'C.5 modal.setReady() called');

        const payload = (readyCalls[0] || {}).setReady || {};
        // Verify both axes of the combined scope are present.
        assert(Array.isArray(payload.affected_files) && payload.affected_files.length >= 1,
            'C.6 affected_files present (file-axis populated for fork_and_rewind)');
        assert(payload.affected_messages && typeof payload.affected_messages.ai_count === 'number',
            'C.7 affected_messages present (chat-axis populated for fork_and_rewind)');
        assert(payload.affected_messages.ai_count === 2,
            'C.8 ai_count=2 reflects two AI messages discarded after the anchor');
        assert(payload.affected_messages.user_count === 0,
            'C.9 user_count=0 -- anchor is an AI message; no user messages before it in the discard window');

        modal.triggerCancel();
        await ticks(2);
    }

    // -----------------------------------------------------------------------
    // Group D: executeFork passes assistant-role messageIndex without any
    // role-validation field in the request body.
    // -----------------------------------------------------------------------
    process.stdout.write('\nGroup D: executeFork -- AI messageIndex, no role-restriction field\n');
    {
        freshDocument();
        _modalInstances.length = 0;

        const execCalls = [];
        global.fetch = makeFetch([
            {
                match: (url) => url === '/api/engine-rebuild/revert/execute',
                response: (url, body) => {
                    execCalls.push(body);
                    return { ok: true, status: 200, json: CANNED_EXECUTE };
                },
            },
        ]);

        // Index 7 is an AI message; confirm token from a prior preview step.
        const result = await revertService.executeFork(7, 'tok-ai-exec-fork');

        assert(execCalls.length === 1,                  'D.1 POST /execute called once');
        assert(execCalls[0].at_message_index === 7,     'D.2 at_message_index=7 (AI message) present in execute body');
        assert(execCalls[0].scope === 'fork',            'D.3 scope="fork" present');
        assert(execCalls[0].confirm_token === 'tok-ai-exec-fork', 'D.4 confirm_token present');
        // The request body must carry no role-restriction field -- the backend
        // accepts any non-negative index regardless of the message role at that index.
        assert(!Object.prototype.hasOwnProperty.call(execCalls[0], 'message_role'),
            'D.5 no message_role field -- backend is index-only, not role-gated');
        assert(!Object.prototype.hasOwnProperty.call(execCalls[0], 'required_role'),
            'D.6 no required_role field in execute body');
        assert(result && result.reverted_count === 1, 'D.7 execute resolves with server response');
    }
}

// ---------------------------------------------------------------------------
// Run async groups then print summary
// ---------------------------------------------------------------------------

runAsyncGroups().then(() => {
    process.stdout.write(`\n--- Results: ${_passed} passed, ${_failed} failed ---\n`);
    if (_failed > 0) process.exit(1);
}).catch(err => {
    process.stderr.write(`HARNESS ERROR: ${err.message}\n${err.stack}\n`);
    process.exit(2);
});
