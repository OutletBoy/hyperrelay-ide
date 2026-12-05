// tests/test_rebuild_message_copy_clipboard.js
//
// Sprint 12.5 Slice 2A -- MessageCopyClipboard component coverage.
//
// Mirrors the eval-strip + DOM-shim pattern from tests/test_message_edit_pencil.js
// with class-prefix substitution (mep- -> mcc-) and the revertService import
// path removed (MCC has no service dependency).
//
// Run: node tests/test_rebuild_message_copy_clipboard.js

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

const componentPath = path.join(__dirname, '..', 'js', 'components', 'message-copy-clipboard.js');
const componentSrc = fs.readFileSync(componentPath, 'utf-8');

// data-testid + aria-label binding (spec section 6.4 + ADR-006 symmetry).
assert(componentSrc.includes("'message-copy-trigger'"),
    "1.1 trigger data-testid 'message-copy-trigger' present");
assert(/aria-label['"\s,]+Copy message/.test(componentSrc),
    "1.2 trigger aria-label 'Copy message' present");

// Public API surface.
assert(/export class MessageCopyClipboard/.test(componentSrc),
    '1.3 MessageCopyClipboard class is exported');
assert(/static\s+attach\s*\(/.test(componentSrc),
    '1.4 attach() static method present');
assert(/\bdetach\s*\(/.test(componentSrc),
    '1.5 detach() method present');

// Class-hook prefix discipline (mcc-).
assert(/'mcc-trigger'/.test(componentSrc),
    "1.6 component uses 'mcc-trigger' as the trigger class hook");
assert(/'mcc-host'/.test(componentSrc),
    "1.7 component uses 'mcc-host' as the host class hook");

// Symmetry guard: component is host-class-agnostic. No .user-msg / .ai-msg guards.
assert(!/classList\.contains\(['"]user-msg['"]\)/.test(componentSrc) &&
    !/classList\.contains\(['"]ai-msg['"]\)/.test(componentSrc),
    '1.8 component does NOT branch on host class (.user-msg / .ai-msg) -- symmetry trust');

// Copy semantics: textContent of .msg-body, navigator.clipboard.writeText.
assert(/\.msg-body/.test(componentSrc),
    "1.9 component reads from '.msg-body' selector");
assert(/navigator\.clipboard\.writeText/.test(componentSrc),
    '1.10 component dispatches navigator.clipboard.writeText');

// Section 5.9 + 5.9.b sync-completion contract (Slice 2D-1 retroactive).
assert(/_isShowingSuccess/.test(componentSrc),
    '1.10a component tracks _isShowingSuccess state (section 5.9 idempotence)');
assert(/CHECKMARK_SVG/.test(componentSrc),
    '1.10b CHECKMARK_SVG glyph constant defined inline (sync-completion arm of section 5.9.b)');
assert(/ERROR_SVG/.test(componentSrc),
    '1.10c ERROR_SVG glyph constant defined inline (failure-state)');
assert(/CLIPBOARD_SVG/.test(componentSrc),
    '1.10d CLIPBOARD_SVG steady-state glyph constant defined inline');
assert(!/PULSE_SVG/.test(componentSrc),
    '1.10e PULSE_SVG is NOT present (MCC is sync-completion, not async-start)');
assert(/Message copied/.test(componentSrc),
    "1.10f past-tense success a11y announcement 'Message copied' present (section 5.9.b sync arm)");
assert(/Copy failed/.test(componentSrc),
    "1.10g error a11y announcement 'Copy failed' present");
assert(/aria-live/.test(componentSrc),
    '1.10h component creates an aria-live region (section 5.9 a11y contract)');
assert(/SUCCESS_REVERT_MS\s*=\s*1000\b/.test(componentSrc) ||
    /setTimeout\s*\([\s\S]*?,\s*1000\s*\)/.test(componentSrc),
    '1.10i component schedules 1000ms revert (section 5.9 visual contract)');
assert(/'mcc-aria-live'/.test(componentSrc),
    "1.10j ARIA_LIVE_ID = 'mcc-aria-live' (component-scoped region id)");

// Section 5.9.b structural invariant: native button activation only --
// no _onTriggerKeydown handler (Slice 2D-1 redundant-handler removal).
assert(!/_onTriggerKeydown/.test(componentSrc),
    '1.10k _onTriggerKeydown is NOT present (native <button> Enter/Space activation suffices)');

// ASCII purity (CLAUDE.md cp1252 invariant).
const nonAscii = componentSrc.match(/[^\x00-\x7F]/g);
assert(nonAscii === null,
    `1.11 source is ASCII-only (found ${nonAscii ? nonAscii.length : 0} non-ASCII chars)`);

// CSS sibling -- prefers-reduced-motion + transitions + class hooks.
const cssPath = path.join(__dirname, '..', 'js', 'components', 'message-copy-clipboard.css');
const cssSrc = fs.readFileSync(cssPath, 'utf-8');
assert(/@media\s*\(\s*prefers-reduced-motion\s*:\s*reduce\s*\)/.test(cssSrc),
    '1.12 CSS honors prefers-reduced-motion');
assert(/transition[-:].+\d+\s*ms/i.test(cssSrc),
    '1.13 CSS declares transition durations');
assert(/\.mcc-trigger\b/.test(cssSrc) && /\.mcc-host\b/.test(cssSrc),
    '1.14 CSS defines the two core class hooks (.mcc-trigger, .mcc-host)');
assert(/right:\s*4\.25rem\b/.test(cssSrc),
    "1.15 CSS positions trigger at right: 4.25rem (spec section 5.8 -- left of kebab+pencil/regen)");
assert(/:hover/.test(cssSrc) && /:focus-visible/.test(cssSrc),
    '1.16 CSS defines hover + focus-visible states (ADR-004 vocabulary)');

const cssNonAscii = cssSrc.match(/[^\x00-\x7F]/g);
assert(cssNonAscii === null,
    `1.17 CSS is ASCII-only (found ${cssNonAscii ? cssNonAscii.length : 0} non-ASCII chars)`);

// ----------------------------------------------------------------------
// Group 2 -- Tier A behavioral coverage (DOM shim + eval-strip)
// ----------------------------------------------------------------------

console.log('\nGroup 2: behavioral coverage (Tier A)');

function makeElement(tag) {
    const el = {
        tagName: String(tag).toUpperCase(),
        id: '',
        className: '',
        textContent: '',
        innerHTML: '',
        innerText: '',
        value: '',
        children: [],
        parentNode: null,
        style: {},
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
        querySelector(sel) {
            if (typeof sel === 'string' && sel.startsWith('.')) {
                const cls = sel.slice(1);
                const dfs = (node) => {
                    if (!node) return null;
                    if (node._classList && node._classList.has(cls)) return node;
                    for (const c of node.children || []) {
                        const hit = dfs(c);
                        if (hit) return hit;
                    }
                    return null;
                };
                return dfs(this);
            }
            return null;
        },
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
        addEventListener(ev, fn) {
            if (!this._listeners[ev]) this._listeners[ev] = [];
            this._listeners[ev].push(fn);
        },
        removeEventListener(ev, fn) {
            if (!this._listeners[ev]) return;
            this._listeners[ev] = this._listeners[ev].filter(f => f !== fn);
        },
        focus() { mockDocument.activeElement = this; },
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
            const eventObj = Object.assign({
                type: ev,
                target: this,
                preventDefault() {},
                stopPropagation() {},
            }, data || {});
            handlers.slice().forEach(fn => fn(eventObj));
        },
    };
    return el;
}

const mockBody = makeElement('body');
const mockDocument = {
    body: mockBody,
    activeElement: mockBody,
    createElement(tag) { return makeElement(tag); },
    getElementById(id) {
        const dfs = (node) => {
            if (!node) return null;
            if (node.id === id) return node;
            if (node._attributes && node._attributes.id === id) return node;
            for (const c of node.children || []) {
                const hit = dfs(c);
                if (hit) return hit;
            }
            return null;
        };
        return dfs(mockBody);
    },
};

global.document = mockDocument;
global.window = {};

// Stub navigator.clipboard. The component reads from global navigator;
// records every writeText payload so tests can verify what was copied.
// Modern Node exposes `navigator` as a read-only getter on the global, so
// we define our own property to override it for the harness.
const _writes = [];
const _navigatorStub = {
    clipboard: {
        writeText(text) {
            _writes.push(text);
            return Promise.resolve();
        },
    },
};
Object.defineProperty(global, 'navigator', {
    value: _navigatorStub,
    writable: true,
    configurable: true,
});

// Eval-strip pattern. Strip the 'use strict' directive + ES export keywords;
// append a global hook so the test harness can reach the class.
let cjsSrc = componentSrc;
cjsSrc = cjsSrc.replace(/^export\s+(function|const|let|var|class)\s+/gm, '$1 ');
cjsSrc = cjsSrc.replace(/^export\s*\{[\s\S]*?\}\s*;?\s*$/gm, '');
cjsSrc = cjsSrc.replace(/^['"]use strict['"];?\s*$/m, '');
cjsSrc += '\nglobal.MessageCopyClipboard = MessageCopyClipboard;\n';
eval(cjsSrc);

const MessageCopyClipboard = global.MessageCopyClipboard;

assert(typeof MessageCopyClipboard === 'function',
    '2.1 MessageCopyClipboard class is reachable after eval-strip');

// Helper -- build a host with a .msg-body child carrying seed text.
function buildHost(seedText) {
    const host = makeElement('div');
    const body = makeElement('div');
    body._classList.add('msg-body');
    body.textContent = seedText || '';
    host.appendChild(body);
    return host;
}

function findByTestid(node, value) {
    if (!node) return null;
    if (node.getAttribute && node.getAttribute('data-testid') === value) return node;
    for (const c of node.children || []) {
        const hit = findByTestid(c, value);
        if (hit) return hit;
    }
    return null;
}

// ----------------------------------------------------------------------
// Test 1 -- attach() mounts a button.mcc-trigger to the host and adds
// .mcc-host class; data-testid + aria-label are set on the trigger.
// ----------------------------------------------------------------------

const host1 = buildHost('payload text');
mockBody.appendChild(host1);
const inst1 = MessageCopyClipboard.attach(host1, { messageIndex: 0 });

assert(host1._classList.has('mcc-host'),
    '2.2 attach() adds .mcc-host class to the host');

const trigger1 = findByTestid(host1, 'message-copy-trigger');
assert(trigger1 !== null,
    "2.3 attach() appends a trigger element with data-testid='message-copy-trigger'");
assert(trigger1 && trigger1.tagName === 'BUTTON',
    '2.4 trigger element is a <button>');
assert(trigger1 && trigger1.className === 'mcc-trigger',
    "2.5 trigger element carries className='mcc-trigger'");
assert(trigger1 && trigger1.getAttribute('aria-label') === 'Copy message',
    "2.6 trigger carries aria-label='Copy message'");
assert(trigger1 && trigger1.getAttribute('type') === 'button',
    "2.7 trigger carries type='button'");

// ----------------------------------------------------------------------
// Test 2 -- click writes the .msg-body textContent verbatim to clipboard.
// ----------------------------------------------------------------------

const writesBefore = _writes.length;
trigger1.dispatch('click');

(async () => {
    // One microtask for the writeText promise resolution.
    await Promise.resolve();

    assert(_writes.length === writesBefore + 1,
        '2.8 trigger click invokes navigator.clipboard.writeText once');
    assert(_writes[_writes.length - 1] === 'payload text',
        '2.9 clipboard payload equals the .msg-body textContent verbatim');

    // ------------------------------------------------------------------
    // Test 3 -- detach() removes the trigger element + the .mcc-host class.
    // ------------------------------------------------------------------

    inst1.detach();
    assert(findByTestid(host1, 'message-copy-trigger') === null,
        '2.10 detach() removes the trigger element from the host');
    assert(host1._classList.has('mcc-host') === false,
        '2.11 detach() removes the .mcc-host class from the host');

    // detach() is idempotent.
    inst1.detach();
    assert(host1._classList.has('mcc-host') === false,
        '2.12 detach() called twice is a no-op (idempotent)');

    // ------------------------------------------------------------------
    // Test 4 -- attach() throws when hostElement is missing.
    // ------------------------------------------------------------------

    let threw = false;
    try {
        MessageCopyClipboard.attach(null, { messageIndex: 0 });
    } catch (err) {
        threw = err && /hostElement/.test(String(err.message));
    }
    assert(threw,
        '2.13 attach(null) throws an Error mentioning hostElement');

    let threwUndef = false;
    try {
        MessageCopyClipboard.attach(undefined, { messageIndex: 0 });
    } catch (err) {
        threwUndef = err && /hostElement/.test(String(err.message));
    }
    assert(threwUndef,
        '2.14 attach(undefined) also throws');

    // ------------------------------------------------------------------
    // Group 3 -- Symmetry: same component works for AI-msg hosts.
    // ------------------------------------------------------------------
    console.log('\nGroup 3: symmetry (host-class agnostic)');

    const aiHost = buildHost('assistant payload');
    aiHost._classList.add('ai-msg');
    mockBody.appendChild(aiHost);
    const aiInst = MessageCopyClipboard.attach(aiHost, { messageIndex: 7 });
    const aiTrigger = findByTestid(aiHost, 'message-copy-trigger');
    assert(aiTrigger !== null,
        '3.1 component attaches identically to .ai-msg hosts (no class guards)');

    const writesBeforeAi = _writes.length;
    aiTrigger.dispatch('click');
    await Promise.resolve();
    assert(_writes[_writes.length - 1] === 'assistant payload',
        '3.2 AI-side click writes its own .msg-body textContent to clipboard');
    aiInst.detach();

    // ------------------------------------------------------------------
    // Group 4 -- Failure-mode: missing clipboard API surfaces error
    // feedback (does not throw, announces 'Copy failed' per section 5.9).
    // ------------------------------------------------------------------
    console.log('\nGroup 4: failure-mode error feedback');

    const realClipboard = global.navigator.clipboard;
    _navigatorStub.clipboard = undefined;

    const softHost = buildHost('soft text');
    mockBody.appendChild(softHost);
    const softInst = MessageCopyClipboard.attach(softHost, { messageIndex: 0 });
    const softTrigger = findByTestid(softHost, 'message-copy-trigger');
    let softThrew = false;
    try {
        softTrigger.dispatch('click');
    } catch (_) {
        softThrew = true;
    }
    assert(softThrew === false,
        '4.1 click with missing navigator.clipboard does NOT throw');

    const live4 = mockDocument.getElementById('mcc-aria-live');
    assert(live4 !== null,
        "4.2 aria-live region (#mcc-aria-live) was created on error path");
    assert(live4 && live4.textContent === 'Copy failed',
        "4.3 aria-live announces 'Copy failed' on missing-clipboard path (section 5.9)");

    _navigatorStub.clipboard = realClipboard;
    softInst.detach();

    // ------------------------------------------------------------------
    // Group 6 -- Section 5.9 + 5.9.b sync-completion success feedback.
    // CHECKMARK_SVG glyph swap + 'Message copied' aria-live + 1000ms
    // revert + idempotence during the success window.
    // ------------------------------------------------------------------
    console.log('\nGroup 6: sync-completion success feedback (section 5.9.b)');

    const okHost = buildHost('ok payload');
    mockBody.appendChild(okHost);
    const okInst = MessageCopyClipboard.attach(okHost, { messageIndex: 3 });
    const okTrigger = findByTestid(okHost, 'message-copy-trigger');
    const okOriginalGlyph = okTrigger.innerHTML;
    const writesBeforeOk = _writes.length;

    okTrigger.dispatch('click');

    // The promise resolution surfaces success after one microtask.
    await Promise.resolve();
    await Promise.resolve();

    assert(_writes.length === writesBeforeOk + 1,
        '6.1 success path invokes navigator.clipboard.writeText once');
    assert(okTrigger.innerHTML !== okOriginalGlyph,
        '6.2 glyph swapped from CLIPBOARD_SVG to CHECKMARK_SVG immediately on success');

    const live6 = mockDocument.getElementById('mcc-aria-live');
    assert(live6 && live6.textContent === 'Message copied',
        "6.3 aria-live announces 'Message copied' (past-tense, sync-completion arm of section 5.9.b)");
    assert(live6 && live6.getAttribute('aria-live') === 'polite',
        "6.4 aria-live region carries aria-live='polite'");
    assert(live6 && live6.getAttribute('aria-atomic') === 'true',
        "6.5 aria-live region carries aria-atomic='true'");

    // Idempotence: a second click during the success window is a no-op.
    const writesAfterOk = _writes.length;
    okTrigger.dispatch('click');
    await Promise.resolve();
    assert(_writes.length === writesAfterOk,
        '6.6 idempotence: second click during success window does NOT re-dispatch (section 5.9)');

    // Wait > 1000ms and verify the glyph reverts to the clipboard icon and
    // a fresh click then succeeds again.
    await new Promise((resolve) => setTimeout(resolve, 1100));
    assert(okTrigger.innerHTML === okOriginalGlyph,
        '6.7 glyph reverts to CLIPBOARD_SVG after 1000ms (section 5.9 visual contract)');

    const writesAfterRevert = _writes.length;
    okTrigger.dispatch('click');
    await Promise.resolve();
    await Promise.resolve();
    assert(_writes.length === writesAfterRevert + 1,
        '6.8 after revert, click writes again (success state cleared)');

    okInst.detach();

    // ------------------------------------------------------------------
    // Group 5 -- ASCII purity self-check
    // ------------------------------------------------------------------
    console.log('\nGroup 5: self ASCII purity');

    const selfPath = __filename;
    const selfBytes = fs.readFileSync(selfPath);
    let firstNonAscii = -1;
    for (let i = 0; i < selfBytes.length; i += 1) {
        if (selfBytes[i] > 0x7F) { firstNonAscii = i; break; }
    }
    assert(firstNonAscii === -1,
        `5.1 test file is ASCII-only (first non-ASCII byte at offset ${firstNonAscii})`);

    console.log(`\n${_passed} passed, ${_failed} failed`);
    if (_failed > 0) process.exit(1);
})();
