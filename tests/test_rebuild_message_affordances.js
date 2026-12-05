// tests/test_rebuild_message_affordances.js
//
// Sprint 12.5 Slice 2D-2 -- generalized message-affordances observer
// behavioral coverage. Mirrors the eval-strip + DOM-shim pattern from
// tests/test_message_edit_pencil.js with a MutationObserver shim from
// tests/test_message_action_handlers.js so the helper module is exercised
// in a Node-only harness without JSDOM.
//
// The plan (Task 2D Step 1) supplies five test cases in QUnit syntax;
// they are adapted here to the project's plain-assert() convention to
// match the existing test runner shape (run: node tests/test_*.js).
//
// Tier B static-text tripwires plus Tier A behavioral coverage of the
// per-host attach matrix, chronological index across both message types,
// removed-node detach symmetry, and ext-temp placeholder skip.
//
// Run: node tests/test_rebuild_message_affordances.js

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

const componentPath = path.join(__dirname, '..', 'js', 'components', 'message-affordances.js');
const componentSrc = fs.readFileSync(componentPath, 'utf-8');

assert(/export\s+function\s+registerMessageAffordances/.test(componentSrc),
    '1.1 module exports registerMessageAffordances');
assert(/MessageCopyClipboard/.test(componentSrc) && /MessageRegenerateTrigger/.test(componentSrc),
    '1.2 module references two remaining pill component classes (MessageEditPencil + MessageActionMenu retired in Sprint 12.7 C3b + C4b)');
assert(/data-ext-temp/.test(componentSrc),
    '1.3 module preserves the data-ext-temp="1" placeholder skip guard');
assert(/\.chat-message/.test(componentSrc),
    '1.4 computeMessageIndex queries .chat-message (chronological index across both types)');
assert(/MutationObserver/.test(componentSrc),
    '1.5 module wires a MutationObserver');
assert(/\{\s*childList:\s*true,\s*subtree:\s*true\s*\}/.test(componentSrc),
    '1.6 observer uses childList:true + subtree:true');
assert(/'\.user-msg,\s*\.ai-msg'/.test(componentSrc),
    '1.7 module queries combined .user-msg, .ai-msg selector for inner walks + initial sweep');

// ASCII purity (CLAUDE.md cp1252 invariant + Section 9 hygiene).
const compNonAscii = componentSrc.match(/[^\x00-\x7F]/g);
assert(compNonAscii === null,
    `1.8 source is ASCII-only (found ${compNonAscii ? compNonAscii.length : 0} non-ASCII chars)`);

// ----------------------------------------------------------------------
// Group 2 -- DOM + MutationObserver shim setup
// ----------------------------------------------------------------------

console.log('\nGroup 2: shim setup');

function makeElement(tag) {
    const el = {
        tagName: String(tag).toUpperCase(),
        id: '',
        className: '',
        textContent: '',
        innerHTML: '',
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
        get nodeType() { return 1; },
        setAttribute(k, v) { this._attributes[k] = String(v); },
        getAttribute(k) {
            return Object.prototype.hasOwnProperty.call(this._attributes, k)
                ? this._attributes[k]
                : null;
        },
        removeAttribute(k) { delete this._attributes[k]; },
        querySelectorAll(sel) {
            // Support: '.chat-message', '.user-msg, .ai-msg', '.user-msg', '.ai-msg'
            const tokens = String(sel).split(',').map(s => s.trim().replace(/^\./, ''));
            const out = [];
            const dfs = (node) => {
                if (!node) return;
                if (node._classList) {
                    for (const t of tokens) {
                        if (node._classList.has(t)) { out.push(node); break; }
                    }
                }
                for (const c of node.children || []) dfs(c);
            };
            for (const c of this.children || []) dfs(c);
            return out;
        },
        querySelector(sel) {
            const all = this.querySelectorAll(sel);
            return all.length > 0 ? all[0] : null;
        },
        appendChild(child) {
            child.parentNode = this;
            this.children.push(child);
            // Fire shim observers after each append so attach paths run.
            _fireObservers([{ addedNodes: [child], removedNodes: [] }]);
            return child;
        },
        removeChild(child) {
            const i = this.children.indexOf(child);
            if (i !== -1) this.children.splice(i, 1);
            child.parentNode = null;
            _fireObservers([{ addedNodes: [], removedNodes: [child] }]);
        },
        addEventListener(ev, fn) {
            if (!this._listeners[ev]) this._listeners[ev] = [];
            this._listeners[ev].push(fn);
        },
        removeEventListener(ev, fn) {
            if (!this._listeners[ev]) return;
            this._listeners[ev] = this._listeners[ev].filter(f => f !== fn);
        },
    };
    return el;
}

const _observerRegistrations = [];
function _fireObservers(mutations) {
    for (const reg of _observerRegistrations.slice()) {
        try { reg.cb(mutations); } catch (_) {}
    }
}

class MutationObserverShim {
    constructor(cb) { this.cb = cb; this._reg = null; }
    observe(target /* , opts */) {
        this._reg = { target, cb: this.cb };
        _observerRegistrations.push(this._reg);
    }
    disconnect() {
        const i = _observerRegistrations.indexOf(this._reg);
        if (i !== -1) _observerRegistrations.splice(i, 1);
    }
}

const mockBody = makeElement('body');
const mockDocument = { body: mockBody, createElement: (t) => makeElement(t) };
global.document = mockDocument;
global.window = { MutationObserver: MutationObserverShim };
global.MutationObserver = MutationObserverShim;

// Eval-strip the component source (replicates the project's harness
// pattern from test_message_edit_pencil.js).
let cjsSrc = componentSrc.replace(/^['"]use strict['"];?\s*$/m, '');
cjsSrc = cjsSrc.replace(/^export\s+(function|const|let|var|class)\s+/gm, '$1 ');
cjsSrc += '\nglobal.registerMessageAffordances = registerMessageAffordances;\n';
eval(cjsSrc);

const registerMessageAffordances = global.registerMessageAffordances;
assert(typeof registerMessageAffordances === 'function',
    '2.1 registerMessageAffordances is reachable after eval-strip');

// Stub component classes record per-host attach + return a detach handle.
function makeStubClass(label, classHook) {
    const calls = [];
    const detaches = [];
    const StubClass = {
        attach(host, opts) {
            host._classList.add(classHook);
            calls.push({ host, opts });
            return {
                detach() {
                    host._classList.delete(classHook);
                    detaches.push({ host });
                },
            };
        },
        _calls: calls,
        _detaches: detaches,
        _label: label,
    };
    return StubClass;
}

function buildStubs() {
    // Sprint 12.7 C3b retired MessageEditPencil + C4b retired MessageActionMenu.
    // Only MCC + MRT remain as stubbable component classes. The OG Revert
    // primary pill mounted on last-user hosts is orchestrator-owned (see
    // attachOgRevertPrimaryPill in message-affordances.js:82) and not stubbed.
    return {
        MCC: makeStubClass('mcc', 'mcc-host'),
        MRT: makeStubClass('mrt', 'mrt-host'),
        revertService: { previewFork() {}, previewRewind() {}, previewForkAndRewind() {} },
    };
}

function buildContainer() {
    const c = makeElement('div');
    c.id = 'chat-history';
    return c;
}

function buildMsg(cls, id) {
    const el = makeElement('div');
    el._classList.add('chat-message');
    el._classList.add(cls);
    el.setAttribute('data-msg-id', id);
    const body = makeElement('div');
    body._classList.add('msg-body');
    body.textContent = 'x';
    el.appendChild(body);
    return el;
}

// ----------------------------------------------------------------------
// Group 3 -- Behavioral test 1: user-msg attach matrix
// ----------------------------------------------------------------------

console.log('\nGroup 3: user-msg attach matrix (post-C4b: MCC only is stubbable; OG Revert pill orchestrator-owned adds .mam-host)');

(function test_user_msg_attach() {
    // Reset observer registrations between tests for isolation.
    _observerRegistrations.length = 0;
    const container = buildContainer();
    const userMsg = buildMsg('user-msg', 'u1');
    container.children.push(userMsg);
    userMsg.parentNode = container;

    const stubs = buildStubs();
    const handle = registerMessageAffordances({
        chatContainer: container,
        MessageCopyClipboard: stubs.MCC,
        MessageRegenerateTrigger: stubs.MRT,
        revertService: stubs.revertService,
    });

    // Last-user host gains .mam-host (added by attachOgRevertPrimaryPill at
    // message-affordances.js:124; .mam-host is retained post-C4b for CSS
    // class targeting even though the canonical reveal anchor is now
    // .chat-turn:hover via ogrevert-primary-pill.css).
    assert(userMsg._classList.has('mam-host'),
        '3.1 last-user host gains .mam-host (added by attachOgRevertPrimaryPill)');
    assert(userMsg._classList.has('mcc-host'),
        '3.3 user-msg host gains .mcc-host');
    assert(!userMsg._classList.has('mrt-host'),
        '3.4 user-msg host does NOT gain .mrt-host (MRT is AI-only)');

    handle.disconnect();
})();

// ----------------------------------------------------------------------
// Group 4 -- Behavioral test 2: ai-msg attach matrix
// ----------------------------------------------------------------------

console.log('\nGroup 4: ai-msg attach matrix (post-C4b: MRT + MCC; last-ai only)');

(function test_ai_msg_attach() {
    _observerRegistrations.length = 0;
    const container = buildContainer();
    const aiMsg = buildMsg('ai-msg', 'a1');
    container.children.push(aiMsg);
    aiMsg.parentNode = container;

    const stubs = buildStubs();
    const handle = registerMessageAffordances({
        chatContainer: container,
        MessageCopyClipboard: stubs.MCC,
        MessageRegenerateTrigger: stubs.MRT,
        revertService: stubs.revertService,
    });

    // Sprint 12.7 C4b retired the MAM kebab on ai-msg hosts -- the canonical
    // kebab now lives at js/components/kebab-menu.js and is opened from the
    // hover-tray More icon (not orchestrated here). So last-ai gains MRT +
    // MCC only; no .mam-host class is added (.mam-host is now reserved for
    // last-user hosts where attachOgRevertPrimaryPill adds it).
    assert(!aiMsg._classList.has('mam-host'),
        '4.1 ai-msg host does NOT gain .mam-host post-C4b (MAM kebab retired)');
    assert(aiMsg._classList.has('mrt-host'),
        '4.2 ai-msg host gains .mrt-host');
    assert(aiMsg._classList.has('mcc-host'),
        '4.3 ai-msg host gains .mcc-host');

    handle.disconnect();
})();

// ----------------------------------------------------------------------
// Group 5 -- Behavioral test 3: chronological index across both types
// ----------------------------------------------------------------------

console.log('\nGroup 5: messageIndex chronological across BOTH message types');

(function test_chronological_index() {
    _observerRegistrations.length = 0;
    const container = buildContainer();
    // Build chat: u0, a1, u2, a3 -- pre-mounted before observer wires up
    // so the initial-sweep path runs (not the mutation path).
    const seed = [['user-msg', 'u0'], ['ai-msg', 'a1'], ['user-msg', 'u2'], ['ai-msg', 'a3']];
    for (const [cls, id] of seed) {
        const el = buildMsg(cls, id);
        container.children.push(el);
        el.parentNode = container;
    }

    // Post-C4b, MCC.attach() is the universal capture point (called on every
    // eligible host regardless of role/position). MAM was the universal hook
    // pre-C4b; replace the capture stub with an MCC stub that records the
    // same shape so the rest of the assertion arithmetic survives the
    // retirement intact.
    const indexCaptures = [];
    const stubCapture = {
        attach(host, opts) {
            indexCaptures.push({ id: host.getAttribute('data-msg-id'), idx: opts.messageIndex });
            return { detach() {} };
        },
    };
    const stubs = buildStubs();
    const handle = registerMessageAffordances({
        chatContainer: container,
        MessageCopyClipboard: stubCapture,
        MessageRegenerateTrigger: stubs.MRT,
        revertService: stubs.revertService,
    });

    const expected = [
        { id: 'u0', idx: 0 },
        { id: 'a1', idx: 1 },
        { id: 'u2', idx: 2 },
        { id: 'a3', idx: 3 },
    ];
    assert(indexCaptures.length === 4,
        `5.1 four hosts captured an attach (got ${indexCaptures.length})`);
    let allMatch = true;
    for (let i = 0; i < expected.length; i += 1) {
        const c = indexCaptures[i];
        const e = expected[i];
        if (!c || c.id !== e.id || c.idx !== e.idx) { allMatch = false; break; }
    }
    assert(allMatch,
        `5.2 chronological index across both types: u0=0, a1=1, u2=2, a3=3 (got ${JSON.stringify(indexCaptures)})`);

    handle.disconnect();
})();

// ----------------------------------------------------------------------
// Group 6 -- Behavioral test 4: removed nodes trigger detach symmetry
// ----------------------------------------------------------------------

console.log('\nGroup 6: removed-node detach symmetry');

(function test_removal_detaches() {
    _observerRegistrations.length = 0;
    const container = buildContainer();
    const userMsg = buildMsg('user-msg', 'u1');
    container.children.push(userMsg);
    userMsg.parentNode = container;

    const detachLog = [];
    function makeRecordingStub(label) {
        return {
            attach(host) {
                return {
                    detach() {
                        detachLog.push({ host: host.getAttribute('data-msg-id'), label });
                    },
                };
            },
        };
    }
    const handle = registerMessageAffordances({
        chatContainer: container,
        MessageCopyClipboard: makeRecordingStub('mcc'),
        MessageRegenerateTrigger: makeRecordingStub('mrt'),
        revertService: { },
    });

    // Last-user host attaches MCC + OG-Revert primary pill (orchestrator-owned;
    // not a stubbable component class). Detach arithmetic post-Sprint-12.7
    // (third rewrite -- pre-C3b was 3 detaches; post-C3b reduced to 1 stubbable
    // due to MEP retirement; post-C4b stays at 1 stubbable because MAM retirement
    // does NOT change the MCC-only steady state for last-user host -- MAM was
    // the kebab on HISTORICAL hosts only, not on last-user). MessageEditPencil
    // and MessageActionMenu both fully retired -- no detach expected for them.
    container.removeChild(userMsg);

    const labelsForU1 = detachLog.filter(d => d.host === 'u1').map(d => d.label).sort();
    assert(labelsForU1.length === 1,
        `6.1 last-user removal triggers exactly one stubbable detach (MCC) (got ${labelsForU1.length})`);
    assert(JSON.stringify(labelsForU1) === JSON.stringify(['mcc']),
        `6.2 detached labels are [mcc] (got ${JSON.stringify(labelsForU1)})`);

    handle.disconnect();
})();

// ----------------------------------------------------------------------
// Group 7 -- Behavioral test 5: data-ext-temp="1" placeholders skipped
// ----------------------------------------------------------------------

console.log('\nGroup 7: data-ext-temp="1" placeholder hosts are skipped');

(function test_ext_temp_skip() {
    _observerRegistrations.length = 0;
    const container = buildContainer();
    const placeholder = buildMsg('user-msg', 'temp-1');
    placeholder.setAttribute('data-ext-temp', '1');
    container.children.push(placeholder);
    placeholder.parentNode = container;

    const stubs = buildStubs();
    const handle = registerMessageAffordances({
        chatContainer: container,
        MessageCopyClipboard: stubs.MCC,
        MessageRegenerateTrigger: stubs.MRT,
        revertService: stubs.revertService,
    });

    // 7.1 MAM stub-pass tripwire removed at Sprint 12.7 C4b (MAM retired;
    //     historical hosts now get MCC only -- the 7.3 MCC assertion is the
    //     load-bearing tripwire for the ext-temp skip contract on the placeholder).
    assert(stubs.MCC._calls.length === 0,
        '7.3 MCC.attach was NOT invoked on the ext-temp placeholder');
    assert(!placeholder._classList.has('mam-host'),
        '7.4 placeholder host did NOT gain .mam-host (attachOgRevertPrimaryPill skipped via isEligibleHost ext-temp guard)');

    handle.disconnect();
})();

// ----------------------------------------------------------------------
// Group 8 -- self ASCII purity
// ----------------------------------------------------------------------

console.log('\nGroup 8: self ASCII purity');

const selfBytes = fs.readFileSync(__filename);
let firstNonAscii = -1;
for (let i = 0; i < selfBytes.length; i += 1) {
    if (selfBytes[i] > 0x7F) { firstNonAscii = i; break; }
}
assert(firstNonAscii === -1,
    `8.1 test file is ASCII-only (first non-ASCII byte at offset ${firstNonAscii})`);

console.log(`\n${_passed} passed, ${_failed} failed`);
if (_failed > 0) process.exit(1);
