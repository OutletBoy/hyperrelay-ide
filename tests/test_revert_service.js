// tests/test_revert_service.js
//
// Sprint 12 Wave 2 Task 2 -- Tier A behavioral coverage for
// js/services/revert_service.js via the eval-strip harness pattern
// established in Wave 1B (test_revert_preview_modal.js).
//
// Coverage:
//   Group 1:  Public API surface (8 methods present, correct arity)
//   Group 2:  previewCardRevert -> POST /preview with scope="card"
//   Group 3:  previewFork/previewRewind/previewForkAndRewind -> correct scope
//   Group 4:  executeCardRevert -> POST /execute + completion event
//   Group 5:  executeFork/executeRewind/executeForkAndRewind -> POST /execute
//   Group 6:  409 stale_confirm_token -> re-fetches preview, modal to ready
//   Group 7:  Preview failure (5xx) -> modal.setError called
//   Group 8:  Modal lifecycle: preview-then-cancel -> modal.hide, no execute
//   Group 9:  editedContent-on-fork propagated through executeFork body
//   Group 10: completion event dispatched with correct detail shape
//   Group 13: post-confirm focus invariant (spec s4.5 -- Variants 1+3 focus
//             #prompt-input on success; Variants 2+4 do not move focus)
//
// Run: node tests/test_revert_service.js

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
        title:       '',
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
        contains(other) {
            if (other === this) return true;
            for (const c of this.children) {
                if (c === other) return true;
                if (typeof c.contains === 'function' && c.contains(other)) return true;
            }
            return false;
        },
        dispatch(ev, data) {
            const handlers = this._listeners[ev] || [];
            const evObj = Object.assign(
                { type: ev, target: this, preventDefault() {}, stopPropagation() {} },
                data || {}
            );
            handlers.forEach(fn => fn(evObj));
        },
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

// Replace modal import with reference to the mock class.
serviceSrc = serviceSrc.replace(
    /^import\s*\{[\s\S]*?\}\s*from\s*['"]\.\.\/components\/revert-preview-modal\.js['"];?\s*$/m,
    '/* modal import replaced by test harness */'
);
// Slice 2F-1 corrective: history-poller imports replaced by harness stubs.
serviceSrc = serviceSrc.replace(
    /^import\s*\{[\s\S]*?\}\s*from\s*['"]\.\.\/features\/history-poller\.js['"];?\s*$/m,
    '/* history-poller import replaced by test harness */'
);
// Strip ES module export keywords.
serviceSrc = serviceSrc.replace(/^export\s+(const|let|var|function|class)\s+/gm, '$1 ');
serviceSrc = serviceSrc.replace(/^export\s*\{[\s\S]*?\}\s*;?\s*$/gm, '');
// Strip strict directive so eval does not shadow surrounding scope.
serviceSrc = serviceSrc.replace(/^['"]use strict['"];?\s*$/m, '');
// Inject mock modal + history-poller stubs and expose singleton globally.
serviceSrc = 'const RevertPreviewModal = global.MockRevertPreviewModal;\n'
    + 'const pollHistory = function () { return (global.__pollHistoryStub || function () { return Promise.resolve(); }).apply(null, arguments); };\n'
    + 'const resetLastHistoryFingerprint = function () { return (global.__resetFingerprintStub || function () {}).apply(null, arguments); };\n'
    + serviceSrc;
serviceSrc += '\nglobal.__revertService = revertService;\n';

// Initialise a fresh document before the module eval.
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

// Returns a fresh document that also provides a stub #prompt-input element.
// The element's focus() call records itself on doc._promptInputFocused so
// tests can assert whether focus was moved without a real DOM.
function freshDocumentWithPromptInput() {
    const doc = freshDocument();
    const promptInput = makeElement('textarea');
    promptInput.id = 'prompt-input';
    doc._promptInputFocused = false;
    // Override focus() to record the call on the document rather than
    // relying on activeElement (which the base shim sets to the element,
    // but that alone does not prove getElementById was followed by .focus()).
    promptInput.focus = function () {
        doc._promptInputFocused = true;
        doc.activeElement = promptInput;
    };
    doc.getElementById = function (id) {
        return id === 'prompt-input' ? promptInput : null;
    };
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

// Wait for N microtask ticks so async flows inside the service complete.
function ticks(n) {
    let p = Promise.resolve();
    for (let i = 0; i < n; i++) p = p.then(() => Promise.resolve());
    return p;
}

const CANNED_PREVIEW = {
    ok:                  true,
    affected_files:      null,
    affected_messages:   null,
    non_revertable:      [],
    estimated_atomicity: 'atomic',
    confirm_token:       'tok-test-001',
};

const CANNED_EXECUTE = {
    ok:                 true,
    status:             'ok',
    reverted_count:     1,
    ide_event_id:       'evt-001',
    new_history_length: 5,
};

// ---------------------------------------------------------------------------
// Group 1: Public API surface (synchronous)
// ---------------------------------------------------------------------------

process.stdout.write('\nGroup 1: public API surface\n');

assert(typeof revertService === 'object' && revertService !== null,
    '1.1 revertService singleton is an object');
assert(typeof revertService.previewCardRevert  === 'function', '1.2 previewCardRevert present');
assert(typeof revertService.executeCardRevert  === 'function', '1.3 executeCardRevert present');
assert(typeof revertService.previewFork        === 'function', '1.4 previewFork present');
assert(typeof revertService.executeFork        === 'function', '1.5 executeFork present');
assert(typeof revertService.previewRewind      === 'function', '1.6 previewRewind present');
assert(typeof revertService.executeRewind      === 'function', '1.7 executeRewind present');
assert(typeof revertService.previewForkAndRewind  === 'function', '1.8 previewForkAndRewind present');
assert(typeof revertService.executeForkAndRewind  === 'function', '1.9 executeForkAndRewind present');
assert(revertService.previewCardRevert.length  <= 1, '1.10 previewCardRevert arity <= 1');
assert(revertService.executeCardRevert.length  <= 2, '1.11 executeCardRevert arity <= 2');
assert(revertService.executeFork.length        <= 3, '1.12 executeFork arity <= 3');

// ---------------------------------------------------------------------------
// Static source checks (Tier B)
// ---------------------------------------------------------------------------

process.stdout.write('\nGroup 1b: static source tripwires\n');

const srcText = fs.readFileSync(servicePath, 'utf-8');
assert(srcText.includes('revert-completed'),
    '1b.1 REVERT_COMPLETED_EVENT name present in source');
assert(/export const revertService/.test(srcText),
    '1b.2 singleton exported as "revertService"');
assert(/window\.revertService\s*=\s*revertService/.test(srcText),
    '1b.3 window.revertService shim present for non-module contexts');
assert(/TODO\(rebuild-engine module migration\)/.test(srcText),
    '1b.4 window shim carries module-migration TODO comment');
assert(srcText.includes('/api/engine-rebuild/revert/preview'),
    '1b.5 preview endpoint path literal present');
assert(srcText.includes('/api/engine-rebuild/revert/execute'),
    '1b.6 execute endpoint path literal present');
assert(srcText.includes('stale_confirm_token'),
    '1b.7 stale_confirm_token 409 handling present in source');
assert(srcText.includes('_previewAndExecute'),
    '1b.8 _previewAndExecute private orchestrator present');
// ASCII purity.
const nonAsciiService = srcText.match(/[^\x00-\x7F]/g);
assert(nonAsciiService === null,
    `1b.9 source is ASCII-only (found ${nonAsciiService ? nonAsciiService.length : 0} non-ASCII bytes)`);

// ---------------------------------------------------------------------------
// Async groups -- run sequentially via promise chain
// ---------------------------------------------------------------------------

async function runAsyncGroups() {

    // -----------------------------------------------------------------------
    // Group 2: previewCardRevert -> POST /preview with scope="card"
    // -----------------------------------------------------------------------
    process.stdout.write('\nGroup 2: previewCardRevert -- POST /preview with scope card\n');
    {
        const doc = freshDocument();
        _modalInstances.length = 0;

        const previewCalls = [];
        global.fetch = makeFetch([
            {
                match: (url) => url === '/api/engine-rebuild/revert/preview',
                response: (url, body) => { previewCalls.push(body); return { ok: true, status: 200, json: CANNED_PREVIEW }; },
            },
        ]);

        const flowP = revertService.previewCardRevert('op-abc-123');
        await ticks(6);

        assert(previewCalls.length >= 1,       '2.1 POST /preview called');
        const b = previewCalls[0] || {};
        assert(b.scope === 'card',             '2.2 scope="card"');
        assert(b.card_op_id === 'op-abc-123', '2.3 card_op_id present');
        assert(typeof b.chat_file  === 'string', '2.4 chat_file present');
        assert(typeof b.session_id === 'string', '2.5 session_id present');

        const modal = _modalInstances[0];
        assert(modal !== undefined,                 '2.6 modal was constructed');
        assert(modal.variant === 'card',            '2.7 modal variant="card"');
        assert(modal._calls.includes('mount'),      '2.8 modal.mount() called');
        assert(modal._calls.includes('show'),       '2.9 modal.show() called');
        const readyCalls = modal._calls.filter(c => c && typeof c === 'object' && 'setReady' in c);
        assert(readyCalls.length >= 1,             '2.10 modal.setReady(payload) called');

        modal.triggerCancel();
        await ticks(2);
    }

    // -----------------------------------------------------------------------
    // Group 3: scope routing for fork / rewind / fork_and_rewind
    // -----------------------------------------------------------------------
    process.stdout.write('\nGroup 3: scope routing -- fork / rewind / fork_and_rewind\n');
    {
        const scopeTests = [
            { method: 'previewFork',          arg: 3, scope: 'fork',             variant: 'fork',             n: 1 },
            { method: 'previewRewind',         arg: 5, scope: 'rewind',           variant: 'rewind',           n: 2 },
            { method: 'previewForkAndRewind',  arg: 7, scope: 'fork_and_rewind',  variant: 'fork_and_rewind',  n: 3 },
        ];
        for (const { method, arg, scope, variant, n } of scopeTests) {
            freshDocument();
            _modalInstances.length = 0;
            const previewBodies = [];
            global.fetch = makeFetch([
                {
                    match: (url) => url === '/api/engine-rebuild/revert/preview',
                    response: (url, body) => { previewBodies.push(body); return { ok: true, status: 200, json: CANNED_PREVIEW }; },
                },
            ]);

            revertService[method](arg);
            await ticks(6);

            assert(previewBodies.length >= 1, `3.${n * 3 - 2} ${method}: POST /preview called`);
            assert(previewBodies[0] && previewBodies[0].scope === scope,
                `3.${n * 3 - 1} ${method}: scope="${scope}" in body`);
            assert(previewBodies[0] && previewBodies[0].at_message_index === arg,
                `3.${n * 3} ${method}: at_message_index=${arg}`);

            const modal = _modalInstances[0];
            if (modal) modal.triggerCancel();
            await ticks(2);
        }
    }

    // -----------------------------------------------------------------------
    // Group 4: executeCardRevert -> POST /execute + completion event
    // -----------------------------------------------------------------------
    process.stdout.write('\nGroup 4: executeCardRevert -- POST /execute\n');
    {
        freshDocument();
        _modalInstances.length = 0;
        const execCalls = [];
        global.fetch = makeFetch([
            {
                match: (url) => url === '/api/engine-rebuild/revert/execute',
                response: (url, body) => { execCalls.push(body); return { ok: true, status: 200, json: CANNED_EXECUTE }; },
            },
        ]);

        const result = await revertService.executeCardRevert('op-xyz', 'tok-manual');
        assert(execCalls.length === 1,                '4.1 POST /execute called once');
        assert(execCalls[0].scope === 'card',         '4.2 scope="card"');
        assert(execCalls[0].card_op_id === 'op-xyz', '4.3 card_op_id present');
        assert(execCalls[0].confirm_token === 'tok-manual', '4.4 confirm_token present');
        assert(result && result.reverted_count === 1, '4.5 resolves with server response');
    }

    // -----------------------------------------------------------------------
    // Group 5: message-targeted execute methods
    // -----------------------------------------------------------------------
    process.stdout.write('\nGroup 5: message-targeted execute methods\n');
    {
        // executeRewind
        freshDocument(); _modalInstances.length = 0;
        const rwCalls = [];
        global.fetch = makeFetch([
            { match: (url) => url.includes('execute'), response: (u,b) => { rwCalls.push(b); return { ok:true,status:200,json:CANNED_EXECUTE}; } }
        ]);
        await revertService.executeRewind(4, 'tok-r');
        assert(rwCalls.length === 1,              '5.1 executeRewind: POST /execute called');
        assert(rwCalls[0].scope === 'rewind',     '5.2 executeRewind: scope="rewind"');
        assert(rwCalls[0].at_message_index === 4, '5.3 executeRewind: at_message_index=4');

        // executeForkAndRewind
        freshDocument(); _modalInstances.length = 0;
        const farCalls = [];
        global.fetch = makeFetch([
            { match: (url) => url.includes('execute'), response: (u,b) => { farCalls.push(b); return { ok:true,status:200,json:CANNED_EXECUTE}; } }
        ]);
        await revertService.executeForkAndRewind(2, 'tok-f');
        assert(farCalls.length === 1,                     '5.4 executeForkAndRewind: POST /execute called');
        assert(farCalls[0].scope === 'fork_and_rewind',   '5.5 executeForkAndRewind: scope="fork_and_rewind"');
        assert(farCalls[0].at_message_index === 2,        '5.6 executeForkAndRewind: at_message_index=2');

        // executeFork
        freshDocument(); _modalInstances.length = 0;
        const fkCalls = [];
        global.fetch = makeFetch([
            { match: (url) => url.includes('execute'), response: (u,b) => { fkCalls.push(b); return { ok:true,status:200,json:CANNED_EXECUTE}; } }
        ]);
        await revertService.executeFork(6, 'tok-fork');
        assert(fkCalls.length === 1,              '5.7 executeFork: POST /execute called');
        assert(fkCalls[0].scope === 'fork',       '5.8 executeFork: scope="fork"');
        assert(fkCalls[0].at_message_index === 6, '5.9 executeFork: at_message_index=6');
    }

    // -----------------------------------------------------------------------
    // Group 6: 409 stale_confirm_token -> re-fetches preview; modal to ready
    // -----------------------------------------------------------------------
    process.stdout.write('\nGroup 6: 409 stale_confirm_token -> re-preview\n');
    {
        freshDocument(); _modalInstances.length = 0;

        let previewCount  = 0;
        let executeCount  = 0;
        global.fetch = makeFetch([
            {
                match: (url) => url.includes('preview'),
                response: () => {
                    previewCount++;
                    return { ok: true, status: 200, json: Object.assign({}, CANNED_PREVIEW, { confirm_token: `tok-fresh-${previewCount}` }) };
                },
            },
            {
                match: (url) => url.includes('execute'),
                response: () => {
                    executeCount++;
                    return { ok: false, status: 409, json: { ok: false, code: 'stale_confirm_token', error: 'Token expired.' } };
                },
            },
        ]);

        revertService.previewCardRevert('op-stale');
        // Wait for initial preview to load.
        await ticks(6);

        const modal = _modalInstances[0];
        assert(modal !== undefined, '6.0 modal constructed after previewCardRevert');

        // Trigger confirm -- will hit 409 then re-preview.
        modal.triggerConfirm();
        await ticks(10);

        assert(executeCount >= 1,  '6.1 POST /execute attempted after Confirm');
        assert(previewCount >= 2,  '6.2 POST /preview called again after 409');
        const calls = modal._calls;
        const setLoadingAfterFirst = calls.slice(3).some(c => c === 'setLoading');
        assert(setLoadingAfterFirst,  '6.3 modal.setLoading() called during re-preview');
        const readyCalls = calls.filter(c => c && typeof c === 'object' && 'setReady' in c);
        assert(readyCalls.length >= 2, '6.4 modal.setReady() called >= 2 times (initial + re-preview)');

        modal.triggerCancel();
        await ticks(2);
    }

    // -----------------------------------------------------------------------
    // Group 7: Preview failure (5xx) -> modal.setError called
    // -----------------------------------------------------------------------
    process.stdout.write('\nGroup 7: 5xx preview failure -> modal.setError\n');
    {
        freshDocument(); _modalInstances.length = 0;

        global.fetch = makeFetch([
            {
                match: (url) => url.includes('preview'),
                response: () => ({ ok: false, status: 500, json: { ok: false, code: 'internal', error: 'Server failed.' } }),
            },
        ]);

        revertService.previewFork(2);
        await ticks(6);

        const modal = _modalInstances[0];
        assert(modal !== undefined, '7.1 modal constructed even on preview failure');
        const errCalls = (modal._calls || []).filter(c => c && typeof c === 'object' && 'setError' in c);
        assert(errCalls.length >= 1, '7.2 modal.setError() called when preview returns 5xx');
        assert(typeof errCalls[0].setError === 'string' && errCalls[0].setError.length > 0,
            '7.3 setError called with non-empty message');

        modal.triggerCancel();
        await ticks(2);
    }

    // -----------------------------------------------------------------------
    // Group 8: Preview-then-cancel -> modal.hide, no execute
    // -----------------------------------------------------------------------
    process.stdout.write('\nGroup 8: preview-then-cancel -- modal.hide, no execute\n');
    {
        freshDocument(); _modalInstances.length = 0;
        const execCalls = [];
        global.fetch = makeFetch([
            { match: (url) => url.includes('preview'), response: () => ({ ok: true, status: 200, json: CANNED_PREVIEW }) },
            { match: (url) => url.includes('execute'), response: (u, b) => { execCalls.push(b); return { ok: true, status: 200, json: CANNED_EXECUTE }; } },
        ]);

        const flowP = revertService.previewRewind(1);
        await ticks(6);

        const modal = _modalInstances[0];
        assert(modal !== undefined, '8.1 modal constructed for previewRewind');

        modal.triggerCancel();
        await ticks(4);

        assert(execCalls.length === 0,      '8.2 POST /execute NOT called after Cancel');
        assert(modal._hidden === true,      '8.3 modal.hide() called on Cancel');
        assert(modal._destroyed === true,   '8.4 modal.destroy() called on Cancel');

        const resolved = await flowP;
        assert(resolved.outcome === 'cancelled', '8.5 flow resolves with outcome="cancelled"');
    }

    // -----------------------------------------------------------------------
    // Group 9: editedContent propagated in executeFork body
    // -----------------------------------------------------------------------
    process.stdout.write('\nGroup 9: editedContent propagated in executeFork body\n');
    {
        freshDocument(); _modalInstances.length = 0;
        const withEditCalls = [];
        global.fetch = makeFetch([
            { match: (url) => url.includes('execute'), response: (u, b) => { withEditCalls.push(b); return { ok:true,status:200,json:CANNED_EXECUTE}; } }
        ]);

        const edited = 'Revised prompt body.';
        await revertService.executeFork(3, 'tok-edit', edited);

        assert(withEditCalls.length === 1,                '9.1 executeFork with editedContent calls POST /execute');
        assert(withEditCalls[0].edited_content === edited, '9.2 edited_content field present in execute body');
        assert(withEditCalls[0].scope === 'fork',         '9.3 scope="fork" preserved');
        assert(withEditCalls[0].at_message_index === 3,   '9.4 at_message_index preserved');

        // Without editedContent, field must be absent.
        freshDocument(); _modalInstances.length = 0;
        const noEditCalls = [];
        global.fetch = makeFetch([
            { match: (url) => url.includes('execute'), response: (u, b) => { noEditCalls.push(b); return { ok:true,status:200,json:CANNED_EXECUTE}; } }
        ]);
        await revertService.executeFork(3, 'tok-no-edit');
        assert(!Object.prototype.hasOwnProperty.call(noEditCalls[0] || {}, 'edited_content'),
            '9.5 edited_content absent when not supplied');
    }

    // -----------------------------------------------------------------------
    // Group 10: completion event dispatched on successful execute
    // -----------------------------------------------------------------------
    process.stdout.write('\nGroup 10: completion event dispatched with correct detail shape\n');
    {
        const doc = freshDocument(); _modalInstances.length = 0;

        global.fetch = makeFetch([
            { match: (url) => url.includes('preview'), response: () => ({ ok: true, status: 200, json: CANNED_PREVIEW }) },
            { match: (url) => url.includes('execute'), response: () => ({ ok: true, status: 200, json: CANNED_EXECUTE }) },
        ]);

        revertService.previewForkAndRewind(4);
        await ticks(6);

        const modal = _modalInstances[0];
        assert(modal !== undefined, '10.1 modal constructed for previewForkAndRewind');

        modal.triggerConfirm();
        await ticks(8);

        const evts = doc._dispatchedEvents.filter(e => e.type === 'revert-completed');
        assert(evts.length >= 1, '10.2 revert-completed CustomEvent dispatched');
        const detail = (evts[0] || {}).detail || {};
        assert(detail.scope === 'fork_and_rewind', '10.3 event detail scope="fork_and_rewind"');
        assert(detail.ide_event_id === 'evt-001',  '10.4 event detail ide_event_id present');
        assert(detail.reverted_count === 1,        '10.5 event detail reverted_count=1');
        assert(detail.new_history_length === 5,    '10.6 event detail new_history_length=5');

        assert(modal._hidden === true,   '10.7 modal.hide() called after successful execute');
        assert(modal._destroyed === true,'10.8 modal.destroy() called after successful execute');
    }

    // -----------------------------------------------------------------------
    // Group 13: post-confirm focus invariant (spec s4.5)
    //   Variant 1 (fork) confirm:          #prompt-input gains focus.
    //   Variant 3 (fork_and_rewind) confirm: #prompt-input gains focus.
    //   Variant 2 (rewind) confirm:         #prompt-input does NOT gain focus.
    //   Variant 4 (card) confirm:           #prompt-input does NOT gain focus.
    //   Edit-pencil opt-out note: the edit-pencil calls previewFork() with no
    //   distinguishing flag (message-edit-pencil.js is Territory-Guard frozen).
    //   The transient focus fired here is benign because the pencil's auto-send
    //   immediately follows, taking control of focus via the streaming UI.
    //   Full caller-side opt-out requires a future unfrozen pencil migration to
    //   a dedicated previewForkForPencil() entry point; tracked in handback.
    // -----------------------------------------------------------------------
    process.stdout.write('\nGroup 13: post-confirm focus invariant\n');
    {
        // 13.1 -- Variant 1 (fork / previewFork): #prompt-input gains focus on confirm.
        {
            const doc = freshDocumentWithPromptInput();
            _modalInstances.length = 0;

            global.fetch = makeFetch([
                { match: (url) => url.includes('preview'), response: () => ({ ok: true, status: 200, json: CANNED_PREVIEW }) },
                { match: (url) => url.includes('execute'), response: () => ({ ok: true, status: 200, json: CANNED_EXECUTE }) },
            ]);

            const flowP = revertService.previewFork(2);
            await ticks(6);

            const modal13a = _modalInstances[0];
            assert(modal13a !== undefined, '13.1 previewFork: modal constructed');

            modal13a.triggerConfirm();
            await ticks(8);

            assert(doc._promptInputFocused === true,
                '13.2 previewFork (Variant 1): #prompt-input gains focus after confirm success');

            const resolved13a = await flowP;
            assert(resolved13a.outcome === 'confirmed', '13.3 previewFork: flow resolves confirmed');
        }

        // 13.4 -- Variant 3 (fork_and_rewind / previewForkAndRewind): #prompt-input gains focus on confirm.
        {
            const doc = freshDocumentWithPromptInput();
            _modalInstances.length = 0;

            global.fetch = makeFetch([
                { match: (url) => url.includes('preview'), response: () => ({ ok: true, status: 200, json: CANNED_PREVIEW }) },
                { match: (url) => url.includes('execute'), response: () => ({ ok: true, status: 200, json: CANNED_EXECUTE }) },
            ]);

            const flowP = revertService.previewForkAndRewind(3);
            await ticks(6);

            const modal13b = _modalInstances[0];
            assert(modal13b !== undefined, '13.4 previewForkAndRewind: modal constructed');

            modal13b.triggerConfirm();
            await ticks(8);

            assert(doc._promptInputFocused === true,
                '13.5 previewForkAndRewind (Variant 3): #prompt-input gains focus after confirm success');

            const resolved13b = await flowP;
            assert(resolved13b.outcome === 'confirmed', '13.6 previewForkAndRewind: flow resolves confirmed');
        }

        // 13.7 -- Variant 2 (rewind / previewRewind): #prompt-input does NOT gain focus.
        {
            const doc = freshDocumentWithPromptInput();
            _modalInstances.length = 0;

            global.fetch = makeFetch([
                { match: (url) => url.includes('preview'), response: () => ({ ok: true, status: 200, json: CANNED_PREVIEW }) },
                { match: (url) => url.includes('execute'), response: () => ({ ok: true, status: 200, json: CANNED_EXECUTE }) },
            ]);

            const flowP = revertService.previewRewind(1);
            await ticks(6);

            const modal13c = _modalInstances[0];
            assert(modal13c !== undefined, '13.7 previewRewind: modal constructed');

            modal13c.triggerConfirm();
            await ticks(8);

            assert(doc._promptInputFocused === false,
                '13.8 previewRewind (Variant 2): #prompt-input does NOT gain focus (chat preserved; no fork)');

            const resolved13c = await flowP;
            assert(resolved13c.outcome === 'confirmed', '13.9 previewRewind: flow resolves confirmed');
        }

        // 13.10 -- Variant 4 (card / previewCardRevert): #prompt-input does NOT gain focus.
        {
            const doc = freshDocumentWithPromptInput();
            _modalInstances.length = 0;

            global.fetch = makeFetch([
                { match: (url) => url.includes('preview'), response: () => ({ ok: true, status: 200, json: CANNED_PREVIEW }) },
                { match: (url) => url.includes('execute'), response: () => ({ ok: true, status: 200, json: CANNED_EXECUTE }) },
            ]);

            const flowP = revertService.previewCardRevert('op-focus-test');
            await ticks(6);

            const modal13d = _modalInstances[0];
            assert(modal13d !== undefined, '13.10 previewCardRevert: modal constructed');

            modal13d.triggerConfirm();
            await ticks(8);

            assert(doc._promptInputFocused === false,
                '13.11 previewCardRevert (Variant 4): #prompt-input does NOT gain focus (per-card; no fork)');

            const resolved13d = await flowP;
            assert(resolved13d.outcome === 'confirmed', '13.12 previewCardRevert: flow resolves confirmed');
        }

        // 13.13 -- Focus is benign when #prompt-input element is absent from DOM.
        // The optional-chain (?.) in the implementation must not throw when the
        // element cannot be found (e.g., detached document or SSR context).
        {
            const doc = freshDocument(); // default getElementById returns null
            _modalInstances.length = 0;

            global.fetch = makeFetch([
                { match: (url) => url.includes('preview'), response: () => ({ ok: true, status: 200, json: CANNED_PREVIEW }) },
                { match: (url) => url.includes('execute'), response: () => ({ ok: true, status: 200, json: CANNED_EXECUTE }) },
            ]);

            const flowP = revertService.previewFork(0);
            await ticks(6);

            const modal13e = _modalInstances[0];
            assert(modal13e !== undefined, '13.13 focus-absent-element: modal constructed');

            // Confirming with no #prompt-input in DOM must not throw.
            let threw13e = false;
            try {
                modal13e.triggerConfirm();
                await ticks(8);
            } catch (_) {
                threw13e = true;
            }
            assert(threw13e === false,
                '13.14 focus-absent-element: no throw when #prompt-input absent from DOM (optional-chain guard)');

            const resolved13e = await flowP;
            assert(resolved13e.outcome === 'confirmed',
                '13.15 focus-absent-element: flow still resolves confirmed when element absent');
        }
    }

    // -----------------------------------------------------------------------
    // Group 12: _resolveSessionContext -- window globals used for chat_file + session_id
    // -----------------------------------------------------------------------
    process.stdout.write('\nGroup 12: session context resolver -- window globals\n');
    {
        // 12a: Both globals set -- values pass through to POST body.
        freshDocument();
        _modalInstances.length = 0;
        global.window.currentChat = 'mychat.json';
        global.window.activeAgenticSessionId = 'sess-abc';

        const previewBodies12a = [];
        global.fetch = makeFetch([
            {
                match: (url) => url === '/api/engine-rebuild/revert/preview',
                response: (url, body) => { previewBodies12a.push(body); return { ok: true, status: 200, json: CANNED_PREVIEW }; },
            },
        ]);
        revertService.previewFork(2);
        await ticks(6);

        assert(previewBodies12a.length >= 1,                    '12.1 resolver: POST /preview called');
        assert(previewBodies12a[0].chat_file === 'mychat.json', '12.2 resolver: chat_file from window.currentChat');
        assert(previewBodies12a[0].session_id === 'sess-abc',   '12.3 resolver: session_id from window.activeAgenticSessionId');

        const modal12a = _modalInstances[0];
        if (modal12a) modal12a.triggerCancel();
        await ticks(2);

        // 12b: Both globals absent, no FDC cards -- chat_file defaults to 'default.json',
        // session_id falls through all three stages to the per-chat sentinel.
        freshDocument();
        _modalInstances.length = 0;
        delete global.window.currentChat;
        delete global.window.activeAgenticSessionId;

        const previewBodies12b = [];
        global.fetch = makeFetch([
            {
                match: (url) => url === '/api/engine-rebuild/revert/preview',
                response: (url, body) => { previewBodies12b.push(body); return { ok: true, status: 200, json: CANNED_PREVIEW }; },
            },
        ]);
        revertService.previewFork(2);
        await ticks(6);

        assert(previewBodies12b.length >= 1,                                   '12.4 resolver fallback: POST /preview called');
        assert(previewBodies12b[0].chat_file === 'default.json',               '12.5 resolver fallback: chat_file defaults to "default.json"');
        assert(previewBodies12b[0].session_id === 'chat:default.json',         '12.6 resolver fallback: no activeAgenticSessionId + no FDC -> sentinel chat:default.json');

        const modal12b = _modalInstances[0];
        if (modal12b) modal12b.triggerCancel();
        await ticks(2);

        // 12c: Whitespace-only currentChat -- treated as absent, falls back to default.json.
        freshDocument();
        _modalInstances.length = 0;
        global.window.currentChat = '   ';
        global.window.activeAgenticSessionId = '';

        const previewBodies12c = [];
        global.fetch = makeFetch([
            {
                match: (url) => url === '/api/engine-rebuild/revert/preview',
                response: (url, body) => { previewBodies12c.push(body); return { ok: true, status: 200, json: CANNED_PREVIEW }; },
            },
        ]);
        revertService.previewFork(2);
        await ticks(6);

        assert(previewBodies12c.length >= 1,                     '12.7 resolver whitespace: POST /preview called');
        assert(previewBodies12c[0].chat_file === 'default.json', '12.8 resolver whitespace: whitespace-only currentChat falls back to "default.json"');

        const modal12c = _modalInstances[0];
        if (modal12c) modal12c.triggerCancel();
        await ticks(2);

        // 12d: window.activeAgenticSessionId absent; one FDC card in DOM carries
        // data-fdc-session-id -- resolver should use it (Stage 2 fallback).
        freshDocument();
        _modalInstances.length = 0;
        delete global.window.currentChat;
        delete global.window.activeAgenticSessionId;
        global.document.querySelectorAll = function(selector) {
            if (selector === '[data-fdc-session-id]') {
                const node = { getAttribute: (k) => k === 'data-fdc-session-id' ? 'sess-from-fdc' : null };
                const arr = [node];
                arr.length = 1;
                return arr;
            }
            return [];
        };

        const previewBodies12d = [];
        global.fetch = makeFetch([
            {
                match: (url) => url === '/api/engine-rebuild/revert/preview',
                response: (url, body) => { previewBodies12d.push(body); return { ok: true, status: 200, json: CANNED_PREVIEW }; },
            },
        ]);
        revertService.previewFork(2);
        await ticks(6);

        assert(previewBodies12d.length >= 1,                          '12.9 FDC fallback: POST /preview called');
        assert(previewBodies12d[0].session_id === 'sess-from-fdc',    '12.10 FDC fallback: session_id from data-fdc-session-id when activeAgenticSessionId absent');

        const modal12d = _modalInstances[0];
        if (modal12d) modal12d.triggerCancel();
        await ticks(2);
        global.document.querySelectorAll = function() { return []; };

        // 12e: Multiple FDC cards in DOM -- resolver must use the LAST one's session_id.
        freshDocument();
        _modalInstances.length = 0;
        delete global.window.currentChat;
        delete global.window.activeAgenticSessionId;
        global.document.querySelectorAll = function(selector) {
            if (selector === '[data-fdc-session-id]') {
                const node1 = { getAttribute: (k) => k === 'data-fdc-session-id' ? 'sess-first' : null };
                const node2 = { getAttribute: (k) => k === 'data-fdc-session-id' ? 'sess-last' : null };
                const arr = [node1, node2];
                arr.length = 2;
                return arr;
            }
            return [];
        };

        const previewBodies12e = [];
        global.fetch = makeFetch([
            {
                match: (url) => url === '/api/engine-rebuild/revert/preview',
                response: (url, body) => { previewBodies12e.push(body); return { ok: true, status: 200, json: CANNED_PREVIEW }; },
            },
        ]);
        revertService.previewFork(2);
        await ticks(6);

        assert(previewBodies12e.length >= 1,                        '12.11 multi-FDC: POST /preview called');
        assert(previewBodies12e[0].session_id === 'sess-last',      '12.12 multi-FDC: session_id uses last FDC card, not first');

        const modal12e = _modalInstances[0];
        if (modal12e) modal12e.triggerCancel();
        await ticks(2);
        global.document.querySelectorAll = function() { return []; };

        // 12f: currentChat set, no activeAgenticSessionId, no FDC cards ->
        // sentinel is 'chat:' + chatFile (Stage 3 ensures non-empty session_id).
        freshDocument();
        _modalInstances.length = 0;
        global.window.currentChat = 'project.json';
        delete global.window.activeAgenticSessionId;

        const previewBodies12f = [];
        global.fetch = makeFetch([
            {
                match: (url) => url === '/api/engine-rebuild/revert/preview',
                response: (url, body) => { previewBodies12f.push(body); return { ok: true, status: 200, json: CANNED_PREVIEW }; },
            },
        ]);
        revertService.previewFork(2);
        await ticks(6);

        assert(previewBodies12f.length >= 1,                             '12.13 sentinel: POST /preview called');
        assert(previewBodies12f[0].chat_file === 'project.json',         '12.14 sentinel: chat_file from window.currentChat');
        assert(previewBodies12f[0].session_id === 'chat:project.json',   '12.15 sentinel: no activeAgenticSessionId + no FDC -> sentinel chat:project.json');

        const modal12f = _modalInstances[0];
        if (modal12f) modal12f.triggerCancel();
        await ticks(2);

        // Restore window globals to neutral state for subsequent groups.
        delete global.window.currentChat;
        delete global.window.activeAgenticSessionId;
    }
}

// ---------------------------------------------------------------------------
// ASCII purity of this test file itself
// ---------------------------------------------------------------------------

process.stdout.write('\nGroup 11: ASCII purity\n');
{
    const testSrc = fs.readFileSync(__filename, 'utf-8');
    const nonAscii = testSrc.match(/[^\x00-\x7F]/g);
    assert(nonAscii === null,
        `11.1 test file is ASCII-only (found ${nonAscii ? nonAscii.length : 0} non-ASCII bytes)`);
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
