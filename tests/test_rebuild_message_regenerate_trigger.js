// tests/test_rebuild_message_regenerate_trigger.js
//
// Sprint 12.5 Slice 2B -- MessageRegenerateTrigger component coverage.
//
// Mirrors the eval-strip + DOM-shim pattern from
// tests/test_rebuild_message_copy_clipboard.js with class-prefix substitution
// (mcc- -> mrt-) and write-action success-feedback coverage per spec section
// 5.9 (Write-Action Success Feedback, BINDING per ADR-007).
//
// Run: node tests/test_rebuild_message_regenerate_trigger.js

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

const componentPath = path.join(__dirname, '..', 'js', 'components', 'message-regenerate-trigger.js');
const componentSrc = fs.readFileSync(componentPath, 'utf-8');

// data-testid + aria-label binding (spec section 6.4 + ADR-006 symmetry).
assert(componentSrc.includes("'message-regenerate-trigger'"),
    "1.1 trigger data-testid 'message-regenerate-trigger' present");
assert(/aria-label['"\s,]+Regenerate response/.test(componentSrc),
    "1.2 trigger aria-label 'Regenerate response' present");

// Public API surface.
assert(/export class MessageRegenerateTrigger/.test(componentSrc),
    '1.3 MessageRegenerateTrigger class is exported');
assert(/static\s+attach\s*\(/.test(componentSrc),
    '1.4 attach() static method present');
assert(/\bdetach\s*\(/.test(componentSrc),
    '1.5 detach() method present');

// Class-hook prefix discipline (mrt-).
assert(/'mrt-trigger'/.test(componentSrc),
    "1.6 component uses 'mrt-trigger' as the trigger class hook");
assert(/'mrt-host'/.test(componentSrc),
    "1.7 component uses 'mrt-host' as the host class hook");

// Symmetry guard: component does NOT branch on host class. The affordance
// observer (Slice 2D) routes MRT to .ai-msg hosts only by convention, but
// the component itself trusts the caller and does not validate host class.
assert(!/classList\.contains\(['"]user-msg['"]\)/.test(componentSrc) &&
    !/classList\.contains\(['"]ai-msg['"]\)/.test(componentSrc),
    '1.8 component does NOT branch on host class (.user-msg / .ai-msg) -- symmetry trust');

// Regenerate dispatch semantics.
assert(/window\.regenerateMessage/.test(componentSrc),
    '1.9 component dispatches via window.regenerateMessage');

// Section 5.9 success-feedback contract -- glyph constants + state tracking.
assert(/_isShowingSuccess/.test(componentSrc),
    '1.10 component tracks _isShowingSuccess state (section 5.9 idempotence)');
assert(/PULSE_SVG/.test(componentSrc),
    '1.11 PULSE_SVG glyph constant defined inline (async-start arm of section 5.9.b)');
assert(!/CHECKMARK_SVG/.test(componentSrc),
    '1.11b CHECKMARK_SVG is NOT present (MRT is async-start, not sync-completion)');
assert(/ERROR_SVG/.test(componentSrc),
    '1.12 ERROR_SVG glyph constant defined inline (no external asset)');
assert(/REGEN_SVG/.test(componentSrc),
    '1.13 REGEN_SVG glyph constant defined inline (no external asset)');
assert(/Regenerating response/.test(componentSrc),
    "1.14 success a11y announcement 'Regenerating response' present");
assert(/Regenerate failed/.test(componentSrc),
    "1.15 error a11y announcement 'Regenerate failed' present");
assert(/aria-live/.test(componentSrc),
    '1.16 component creates an aria-live region (section 5.9 a11y contract)');
assert(/SUCCESS_REVERT_MS\s*=\s*1000\b/.test(componentSrc) ||
    /setTimeout\s*\([\s\S]*?,\s*1000\s*\)/.test(componentSrc),
    '1.17 component schedules 1000ms revert (section 5.9 visual contract)');

// ASCII purity (CLAUDE.md cp1252 invariant).
const nonAscii = componentSrc.match(/[^\x00-\x7F]/g);
assert(nonAscii === null,
    `1.18 source is ASCII-only (found ${nonAscii ? nonAscii.length : 0} non-ASCII chars)`);

// CSS sibling -- prefers-reduced-motion + transitions + class hooks +
// AI-side absolute right offset.
const cssPath = path.join(__dirname, '..', 'js', 'components', 'message-regenerate-trigger.css');
const cssSrc = fs.readFileSync(cssPath, 'utf-8');
assert(/@media\s*\(\s*prefers-reduced-motion\s*:\s*reduce\s*\)/.test(cssSrc),
    '1.19 CSS honors prefers-reduced-motion');
assert(/transition[-:].+\d+\s*ms/i.test(cssSrc),
    '1.20 CSS declares transition durations');
assert(/\.mrt-trigger\b/.test(cssSrc) && /\.mrt-host\b/.test(cssSrc),
    '1.21 CSS defines the two core class hooks (.mrt-trigger, .mrt-host)');
assert(/right:\s*2\.25rem\b/.test(cssSrc),
    "1.22 CSS positions trigger at right: 2.25rem (spec section 5.8 -- AI-side equivalent of MEP slot)");
assert(/:hover/.test(cssSrc) && /:focus-visible/.test(cssSrc),
    '1.23 CSS defines hover + focus-visible states (ADR-004 vocabulary)');

const cssNonAscii = cssSrc.match(/[^\x00-\x7F]/g);
assert(cssNonAscii === null,
    `1.24 CSS is ASCII-only (found ${cssNonAscii ? cssNonAscii.length : 0} non-ASCII chars)`);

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
        style: { cssText: '' },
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

// Eval-strip pattern. Strip the 'use strict' directive + ES export keywords;
// append a global hook so the test harness can reach the class.
let cjsSrc = componentSrc;
cjsSrc = cjsSrc.replace(/^export\s+(function|const|let|var|class)\s+/gm, '$1 ');
cjsSrc = cjsSrc.replace(/^export\s*\{[\s\S]*?\}\s*;?\s*$/gm, '');
cjsSrc = cjsSrc.replace(/^['"]use strict['"];?\s*$/m, '');
cjsSrc += '\nglobal.MessageRegenerateTrigger = MessageRegenerateTrigger;\n';
eval(cjsSrc);

const MessageRegenerateTrigger = global.MessageRegenerateTrigger;

assert(typeof MessageRegenerateTrigger === 'function',
    '2.1 MessageRegenerateTrigger class is reachable after eval-strip');

// Helper -- build a host with a .msg-body child and a data-msg-id.
function buildHost(msgId) {
    const host = makeElement('div');
    host._classList.add('ai-msg');
    if (msgId) host.setAttribute('data-msg-id', msgId);
    const body = makeElement('div');
    body._classList.add('msg-body');
    body.textContent = 'response payload';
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
// Test 1 (plan Test 1) -- attach() mounts a button.mrt-trigger to the host
// and adds .mrt-host class; data-testid + aria-label are set on the trigger.
// ----------------------------------------------------------------------

const host1 = buildHost('msg-007');
mockBody.appendChild(host1);
const inst1 = MessageRegenerateTrigger.attach(host1, { messageIndex: 1 });

assert(host1._classList.has('mrt-host'),
    '2.2 attach() adds .mrt-host class to the host');

const trigger1 = findByTestid(host1, 'message-regenerate-trigger');
assert(trigger1 !== null,
    "2.3 attach() appends a trigger element with data-testid='message-regenerate-trigger'");
assert(trigger1 && trigger1.tagName === 'BUTTON',
    '2.4 trigger element is a <button>');
assert(trigger1 && trigger1.className === 'mrt-trigger',
    "2.5 trigger element carries className='mrt-trigger'");
assert(trigger1 && trigger1.getAttribute('aria-label') === 'Regenerate response',
    "2.6 trigger carries aria-label='Regenerate response'");
assert(trigger1 && trigger1.getAttribute('type') === 'button',
    "2.7 trigger carries type='button'");

// ----------------------------------------------------------------------
// Test 2 (plan Test 2) -- click invokes window.regenerateMessage(msgId).
// ----------------------------------------------------------------------

const calls = [];
global.window.regenerateMessage = (id) => calls.push(id);

trigger1.dispatch('click');

assert(calls.length === 1 && calls[0] === 'msg-007',
    "2.8 trigger click invokes window.regenerateMessage('msg-007') exactly once");

// Capture the regen glyph snapshot AFTER the success-state swap reverts.
// For now, mark the original glyph for later comparison (we already swapped).
// We tear this instance down before the next test.
inst1.detach();

// ----------------------------------------------------------------------
// Test 3 (plan Test 3) -- detach() removes the trigger element + the
// .mrt-host class. Idempotent on a second call.
// ----------------------------------------------------------------------

assert(findByTestid(host1, 'message-regenerate-trigger') === null,
    '2.9 detach() removes the trigger element from the host');
assert(host1._classList.has('mrt-host') === false,
    '2.10 detach() removes the .mrt-host class from the host');

inst1.detach();
assert(host1._classList.has('mrt-host') === false,
    '2.11 detach() called twice is a no-op (idempotent)');

// ----------------------------------------------------------------------
// Test 4 (plan Test 4) -- missing window.regenerateMessage surfaces error
// feedback via the aria-live region (#mrt-aria-live -> 'Regenerate failed').
// ----------------------------------------------------------------------

const realFn = global.window.regenerateMessage;
delete global.window.regenerateMessage;

const host4 = buildHost('msg-err');
mockBody.appendChild(host4);
const inst4 = MessageRegenerateTrigger.attach(host4, { messageIndex: 1 });
const trigger4 = findByTestid(host4, 'message-regenerate-trigger');

let trigger4Threw = false;
try {
    trigger4.dispatch('click');
} catch (_) {
    trigger4Threw = true;
}
assert(trigger4Threw === false,
    '2.12 click with missing window.regenerateMessage does NOT throw');

const live4 = mockDocument.getElementById('mrt-aria-live');
assert(live4 !== null,
    '2.13 aria-live region (#mrt-aria-live) was created on error path');
assert(live4 && live4.textContent === 'Regenerate failed',
    "2.14 aria-live announces 'Regenerate failed' on error path (section 5.9 a11y)");

inst4.detach();
global.window.regenerateMessage = realFn;

// ----------------------------------------------------------------------
// Test 5 (plan Test 5) -- successful click swaps glyph to checkmark +
// announces 'Regenerating response'; second click during success window is
// a no-op (idempotence per section 5.9); glyph reverts after 1000ms.
// ----------------------------------------------------------------------

const host5 = buildHost('msg-ok');
mockBody.appendChild(host5);
const callCount5 = [];
global.window.regenerateMessage = () => callCount5.push(1);

const inst5 = MessageRegenerateTrigger.attach(host5, { messageIndex: 1 });
const trigger5 = findByTestid(host5, 'message-regenerate-trigger');
const originalGlyph = trigger5.innerHTML;

trigger5.dispatch('click');

assert(callCount5.length === 1,
    '2.15 first click on success path dispatches once');
assert(trigger5.innerHTML !== originalGlyph,
    '2.16 glyph swapped from REGEN_SVG to PULSE_SVG immediately on success (async-start)');

const live5 = mockDocument.getElementById('mrt-aria-live');
assert(live5 && live5.textContent === 'Regenerating response',
    "2.17 aria-live announces 'Regenerating response' on success path (section 5.9 a11y)");

// Idempotence: a second click during the 1000ms success window is a no-op.
trigger5.dispatch('click');
assert(callCount5.length === 1,
    '2.18 idempotence: second click during success window does NOT re-dispatch (section 5.9)');

// Wait > 1000ms and verify the glyph reverts to the regen icon.
setTimeout(() => {
    assert(trigger5.innerHTML === originalGlyph,
        '2.19 glyph reverts to REGEN_SVG after 1000ms (section 5.9 visual contract)');

    // Post-revert, a click should dispatch again (no-longer-showing-success).
    const callCountAfterRevert = callCount5.length;
    trigger5.dispatch('click');
    assert(callCount5.length === callCountAfterRevert + 1,
        '2.20 after revert, click dispatches again (success state cleared)');

    inst5.detach();

    // ------------------------------------------------------------------
    // Test 6 -- attach() throws when hostElement is missing.
    // ------------------------------------------------------------------

    let threw = false;
    try {
        MessageRegenerateTrigger.attach(null, { messageIndex: 0 });
    } catch (err) {
        threw = err && /hostElement/.test(String(err.message));
    }
    assert(threw,
        '2.21 attach(null) throws an Error mentioning hostElement');

    // ------------------------------------------------------------------
    // Group 5 -- self ASCII purity.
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
}, 1100);
