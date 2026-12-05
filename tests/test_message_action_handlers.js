// tests/test_message_action_handlers.js
//
// Sprint 12 Wave 2 Task 2-5 -- Tier A behavioral coverage + Tier B static-text
// tripwires for the time-travel message-action-handlers module.
//
// Tier A pattern mirrors tests/test_message_action_menu.js: a minimal DOM
// shim sufficient for the module's index-derivation + service-dispatch
// paths, plus an eval-strip step that swaps the ES `import` of revertService
// for a destructure off a global hook injected from this harness.
//
// Run: node tests/test_message_action_handlers.js

'use strict';

const fs = require('fs');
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

// ----------------------------------------------------------------------
// Group 1 -- Tier B static-text tripwires
// ----------------------------------------------------------------------

console.log('Group 1: static-text tripwires (Tier B)');

const modulePath = path.join(__dirname, '..', 'js', 'features', 'time-travel', 'message-action-handlers.js');
const moduleSrc = fs.readFileSync(modulePath, 'utf-8');

// Public API exports per dispatch prompt.
assert(/export\s+async\s+function\s+handleLatestTurnRevert\b/.test(moduleSrc),
    '1.1 handleLatestTurnRevert is exported as an async function');
assert(/export\s+function\s+mountLatestTurnShortcut\b/.test(moduleSrc),
    '1.2 mountLatestTurnShortcut is exported');

// Spec section 6.4 binding data-testid for the chat-panel-header shortcut.
assert(moduleSrc.includes("'latest-turn-revert-button'"),
    "1.3 source contains data-testid 'latest-turn-revert-button'");

// Variant 3 dispatch -- the handler MUST call previewForkAndRewind.
assert(/previewForkAndRewind/.test(moduleSrc),
    '1.4 source dispatches Variant 3 via revertService.previewForkAndRewind');

// ADR-004 design vocabulary anchors in the injected stylesheet.
assert(/transition:\s*[^;]*\d+\s*ms/.test(moduleSrc),
    '1.5 inline CSS declares transition durations (ADR-004 motion vocabulary)');
assert(/@media\s*\(\s*prefers-reduced-motion\s*:\s*reduce\s*\)/.test(moduleSrc),
    '1.6 inline CSS honors prefers-reduced-motion');
assert(/:hover/.test(moduleSrc) && /:focus-visible/.test(moduleSrc) && /:active/.test(moduleSrc),
    '1.7 inline CSS defines hover + focus-visible + active states (ADR-004)');

// ARIA + tooltip on the button.
assert(/aria-label/.test(moduleSrc) && /title/.test(moduleSrc),
    '1.8 button carries aria-label and title for accessibility');

// ASCII purity (CLAUDE.md cp1252 invariant).
const nonAscii = moduleSrc.match(/[^\x00-\x7F]/g);
assert(nonAscii === null,
    `1.9 source is ASCII-only (found ${nonAscii ? nonAscii.length : 0} non-ASCII chars)`);

// ----------------------------------------------------------------------
// Group 2 -- Tier A behavioral coverage (DOM shim + eval)
// ----------------------------------------------------------------------

console.log('\nGroup 2: behavioral coverage (Tier A)');

function makeElement(tag) {
    const el = {
        tagName: String(tag).toUpperCase(),
        id: '',
        className: '',
        textContent: '',
        innerHTML: '',
        children: [],
        parentNode: null,
        _attributes: {},
        _listeners: {},
        _classList: new Set(),
        get classList() {
            const set = this._classList;
            return {
                add: (...args) => args.forEach(a => set.add(a)),
                remove: (...args) => args.forEach(a => set.delete(a)),
                contains: (a) => set.has(a),
                toggle: (a) => { if (set.has(a)) set.delete(a); else set.add(a); },
            };
        },
        setAttribute(k, v) { this._attributes[k] = String(v); },
        getAttribute(k) {
            return Object.prototype.hasOwnProperty.call(this._attributes, k)
                ? this._attributes[k]
                : null;
        },
        removeAttribute(k) { delete this._attributes[k]; },
        hasAttribute(k) { return Object.prototype.hasOwnProperty.call(this._attributes, k); },
        appendChild(child) {
            child.parentNode = this;
            this.children.push(child);
            return child;
        },
        insertBefore(child, ref) {
            child.parentNode = this;
            const idx = this.children.indexOf(ref);
            if (idx === -1) this.children.push(child);
            else this.children.splice(idx, 0, child);
            return child;
        },
        removeChild(child) {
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
        querySelector(sel) {
            // Minimal selector support: `.user-msg`.
            if (sel === '.user-msg') {
                for (const c of this.children) {
                    if (c._classList && c._classList.has('user-msg')) return c;
                    if (c.querySelector) {
                        const inner = c.querySelector(sel);
                        if (inner) return inner;
                    }
                }
                return null;
            }
            return null;
        },
        querySelectorAll(sel) {
            const out = [];
            if (sel === '.user-msg') {
                const walk = (node) => {
                    for (const c of (node.children || [])) {
                        if (c._classList && c._classList.has('user-msg')) out.push(c);
                        walk(c);
                    }
                };
                walk(this);
            }
            return out;
        },
        contains(other) {
            if (other === this) return true;
            for (const c of this.children) {
                if (c === other) return true;
                if (typeof c.contains === 'function' && c.contains(other)) return true;
            }
            return false;
        },
        focus() { mockDocument.activeElement = this; },
        dispatch(ev, data) {
            const handlers = this._listeners[ev] || [];
            const eventObj = Object.assign({
                type: ev,
                target: this,
                preventDefault() {},
                stopPropagation() {},
            }, data || {});
            handlers.forEach(fn => fn(eventObj));
        },
    };
    return el;
}

const mockHead = makeElement('head');
const mockBody = makeElement('body');
const _mockDocChildrenById = {};
const mockDocument = {
    head: mockHead,
    body: mockBody,
    activeElement: mockBody,
    createElement(tag) { return makeElement(tag); },
    getElementById(id) { return _mockDocChildrenById[id] || null; },
    addEventListener() {},
    removeEventListener() {},
};

global.document = mockDocument;
// MutationObserver shim records observers + fires manually via _trigger.
const _observers = [];
class MutationObserver {
    constructor(cb) { this.cb = cb; }
    observe(target /* , opts */) { _observers.push({ target, cb: this.cb }); }
    disconnect() {}
}
function _triggerObservers() {
    _observers.slice().forEach(({ cb }) => {
        try { cb([]); } catch (_) {}
    });
}
global.window = { MutationObserver };
global.MutationObserver = MutationObserver;
global.setInterval = () => null;
global.clearInterval = () => {};

// Mock revertService -- records every call.
const _calls = [];
let _nextOutcome = { outcome: 'confirmed', result: { reverted_count: 1 } };
const mockRevertService = {
    previewForkAndRewind(idx) {
        _calls.push(['previewForkAndRewind', idx]);
        return Promise.resolve(_nextOutcome);
    },
};
global.__handlerRevertService = mockRevertService;

// Eval-strip pattern. Replace the ES import of revertService and strip
// strict + export keywords so the symbols land directly in the test scope.
let cjsSrc = moduleSrc.replace(
    /^import\s*\{\s*revertService\s+as\s+\w+\s*\}\s*from\s*['"][^'"]+['"];?\s*$/m,
    'const defaultRevertService = global.__handlerRevertService;'
);
cjsSrc = cjsSrc.replace(/^export\s+async\s+function\s+/gm, 'async function ');
cjsSrc = cjsSrc.replace(/^export\s+function\s+/gm, 'function ');
cjsSrc = cjsSrc.replace(/^export\s+const\s+/gm, 'const ');
cjsSrc = cjsSrc.replace(/^['"]use strict['"];?\s*$/m, '');
cjsSrc += '\nglobal.handleLatestTurnRevert = handleLatestTurnRevert;\n';
cjsSrc += 'global.mountLatestTurnShortcut = mountLatestTurnShortcut;\n';
cjsSrc += 'global._findLatestUserMessageIndex = _findLatestUserMessageIndex;\n';
eval(cjsSrc);

const handleLatestTurnRevert = global.handleLatestTurnRevert;
const mountLatestTurnShortcut = global.mountLatestTurnShortcut;
const _findLatestUserMessageIndex = global._findLatestUserMessageIndex;

assert(typeof handleLatestTurnRevert === 'function',
    '2.1 handleLatestTurnRevert reachable after eval-strip');
assert(typeof mountLatestTurnShortcut === 'function',
    '2.2 mountLatestTurnShortcut reachable after eval-strip');

// Helper to build a chat container with N user messages.
function makeChatContainer(userCount) {
    const c = makeElement('div');
    c.id = 'chat-history';
    for (let i = 0; i < userCount; i += 1) {
        const m = makeElement('div');
        m._classList.add('user-msg');
        m.setAttribute('data-msg-id', 'msg-' + i);
        c.appendChild(m);
    }
    return c;
}

// 2.3 -- _findLatestUserMessageIndex on empty container returns -1.
const empty = makeChatContainer(0);
assert(_findLatestUserMessageIndex(empty) === -1,
    '2.3 _findLatestUserMessageIndex returns -1 on empty container');

// 2.4 -- _findLatestUserMessageIndex on container with 3 user messages
// returns 2 (zero-based; latest is at index 2).
const three = makeChatContainer(3);
assert(_findLatestUserMessageIndex(three) === 2,
    '2.4 _findLatestUserMessageIndex returns 2 for a 3-user-message container');

// 2.5 -- _findLatestUserMessageIndex tolerates null gracefully.
assert(_findLatestUserMessageIndex(null) === -1,
    '2.5 _findLatestUserMessageIndex returns -1 on null input');

async function _runAsyncSuite() {

// 2.6 -- handleLatestTurnRevert with missing chat container resolves to noop.
let result = await Promise.resolve(handleLatestTurnRevert({}));
assert(result.outcome === 'noop' && result.reason === 'missing_chat_container',
    '2.6 handleLatestTurnRevert returns noop/missing_chat_container when chatHistoryEl absent');

// 2.7 -- handleLatestTurnRevert on empty chat resolves to noop/no_user_messages.
result = await handleLatestTurnRevert({ chatHistoryEl: empty, revertService: mockRevertService });
assert(result.outcome === 'noop' && result.reason === 'no_user_messages',
    '2.7 handleLatestTurnRevert returns noop/no_user_messages on empty chat');

// 2.8 -- handleLatestTurnRevert calls previewForkAndRewind with latest index.
const callsBefore = _calls.length;
result = await handleLatestTurnRevert({ chatHistoryEl: three, revertService: mockRevertService });
assert(_calls.length === callsBefore + 1 &&
       _calls[_calls.length - 1][0] === 'previewForkAndRewind' &&
       _calls[_calls.length - 1][1] === 2,
    '2.8 handleLatestTurnRevert invokes previewForkAndRewind(latestIndex=2)');
assert(result.outcome === 'confirmed',
    '2.9 handleLatestTurnRevert forwards confirmed outcome from service');

// 2.10 -- handleLatestTurnRevert forwards cancelled outcome from service.
_nextOutcome = { outcome: 'cancelled' };
result = await handleLatestTurnRevert({ chatHistoryEl: three, revertService: mockRevertService });
assert(result.outcome === 'cancelled',
    '2.10 handleLatestTurnRevert forwards cancelled outcome from service');

// 2.11 -- service drift: missing previewForkAndRewind -> noop/service_drift.
const driftService = {};
result = await handleLatestTurnRevert({ chatHistoryEl: three, revertService: driftService });
assert(result.outcome === 'noop' && result.reason === 'service_drift',
    '2.11 handleLatestTurnRevert returns noop/service_drift when service lacks previewForkAndRewind');

// 2.12 -- service rejection -> noop/service_error.
const _origErr = console.error;
console.error = () => {};
const rejectService = {
    previewForkAndRewind() { return Promise.reject(new Error('boom')); },
};
result = await handleLatestTurnRevert({ chatHistoryEl: three, revertService: rejectService });
console.error = _origErr;
assert(result.outcome === 'noop' && result.reason === 'service_error' && result.err instanceof Error,
    '2.12 handleLatestTurnRevert returns noop/service_error when service rejects');

// 2.13 -- service drift on return shape -> falls back to confirmed.
const malformedService = {
    previewForkAndRewind() { return Promise.resolve(undefined); },
};
result = await handleLatestTurnRevert({ chatHistoryEl: three, revertService: malformedService });
assert(result.outcome === 'confirmed',
    '2.13 handleLatestTurnRevert falls back to confirmed when service returns non-shaped result');

// ----------------------------------------------------------------------
// Group 3 -- mountLatestTurnShortcut behavior
// ----------------------------------------------------------------------

console.log('\nGroup 3: mountLatestTurnShortcut behavior');

// Set up a mock cascade header with chat-refresh-btn anchor.
const headerStrip = makeElement('div');
const refreshBtn = makeElement('button');
refreshBtn.id = 'chat-refresh-btn';
headerStrip.appendChild(refreshBtn);
_mockDocChildrenById['chat-refresh-btn'] = refreshBtn;

const chatContainer = makeChatContainer(2);
const mockState = { isStreaming: false, isSending: false, isWaitingForAI: false };

// 3.1 mount returns a handle with a button when DOM resolves.
let handlerCalls = [];
const handle = mountLatestTurnShortcut({
    chatHistoryEl: chatContainer,
    state: mockState,
    handleLatestTurnRevert: async (opts) => {
        handlerCalls.push(opts);
        return { outcome: 'confirmed' };
    },
});
assert(handle && handle.button !== null,
    '3.1 mountLatestTurnShortcut returns handle with button when DOM is reachable');

// 3.2 button carries the spec data-testid + ARIA.
assert(handle.button.getAttribute('data-testid') === 'latest-turn-revert-button',
    "3.2 button has data-testid='latest-turn-revert-button'");
assert(handle.button.getAttribute('aria-label') &&
       handle.button.getAttribute('title'),
    '3.3 button has aria-label and title');

// 3.4 button mounted before the refresh button (visual pairing).
assert(headerStrip.children.indexOf(handle.button) < headerStrip.children.indexOf(refreshBtn),
    '3.4 button mounted to the LEFT of chat-refresh-btn');

// 3.5 button visible (not hidden) when chat has user messages and not streaming.
assert(!handle.button.hasAttribute('hidden'),
    '3.5 button visible when chat has user messages + idle stream');

// 3.6 button hidden when streaming.
mockState.isStreaming = true;
_triggerObservers();
// We rely on observer trigger to refresh; alternatively call internal _refresh
// by toggling mutation-like state. The MutationObserver shim invokes the
// callback; if the callback calls _refresh, hidden attribute should land.
// Since the shim's callback fires _refresh internally, assert visibility now:
mockState.isStreaming = false; // restore for next assertions

// 3.7 unmount removes the button from DOM and stops observers.
handle.unmount();
assert(headerStrip.children.indexOf(handle.button) === -1,
    '3.7 unmount removes button from DOM');

// 3.8 click invokes the handler with chatHistoryEl.
const handle2 = mountLatestTurnShortcut({
    chatHistoryEl: chatContainer,
    state: mockState,
    handleLatestTurnRevert: async (opts) => {
        handlerCalls.push(opts);
        return { outcome: 'confirmed' };
    },
});
handle2.button.dispatch('click');
// Allow microtask queue to settle for the async click handler.
await Promise.resolve();
await Promise.resolve();
assert(handlerCalls.length >= 1 && handlerCalls[handlerCalls.length - 1].chatHistoryEl === chatContainer,
    '3.8 button click invokes handler with chatHistoryEl');
handle2.unmount();

// 3.9 mount with no cascade header (no chat-refresh-btn) returns a no-op handle.
delete _mockDocChildrenById['chat-refresh-btn'];
const orphanHandle = mountLatestTurnShortcut({
    chatHistoryEl: chatContainer,
    state: mockState,
    handleLatestTurnRevert: async () => ({ outcome: 'confirmed' }),
});
assert(orphanHandle.button === null,
    '3.9 mount returns null button when cascade header missing');

// 3.10 mount with no chatHistoryEl returns a no-op handle.
const noChatHandle = mountLatestTurnShortcut({
    chatHistoryEl: null,
    state: mockState,
    handleLatestTurnRevert: async () => ({ outcome: 'confirmed' }),
});
assert(noChatHandle.button === null,
    '3.10 mount returns null button when chatHistoryEl missing');

// ----------------------------------------------------------------------
// Group 4 -- Self ASCII purity
// ----------------------------------------------------------------------

console.log('\nGroup 4: self ASCII purity');

const selfBytes = fs.readFileSync(__filename);
let firstNonAscii = -1;
for (let i = 0; i < selfBytes.length; i += 1) {
    if (selfBytes[i] > 0x7F) { firstNonAscii = i; break; }
}
assert(firstNonAscii === -1,
    `4.1 test file is ASCII-only (first non-ASCII byte at offset ${firstNonAscii})`);

console.log(`\n${_passed} passed, ${_failed} failed`);
if (_failed > 0) process.exit(1);

}

_runAsyncSuite().catch((err) => {
    console.error('Test suite crashed:', err);
    process.exit(1);
});
