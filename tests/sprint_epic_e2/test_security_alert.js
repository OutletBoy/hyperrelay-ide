// tests/sprint_epic_e2/test_security_alert.js
//
// e2-s1 Task 4 -- the deny-default SECURITY ALERT (rider 15(e), census E2/E3).
//
// This component exists because of one specific human failure mode: a NEUTRAL
// "confirm disable?" dialog is exactly what a card-fatigued person waves through.
// The alert therefore has to be unmistakably NOT a routine confirm, and its safe
// answer has to be the one the hands find first. So the tests below pin the things
// that make it different, not the things that make it a modal:
//
//   * DENY IS FOCUSED. Not "Deny exists" -- focused, so Enter and Space land on the
//     safe answer. A test that only asserted the button's presence would pass on a
//     dialog whose Allow button was focused.
//
//   * ESCAPE AND THE BACKDROP MEAN DENY, not "dismiss". Every other dialog in this
//     app treats Escape as "changed nothing"; here "changed nothing" IS deny, and
//     the proposal must be answered rather than left pending, or dismissing the
//     alarm would quietly leave the staged write alive.
//
//   * COLOUR IS NEVER THE ONLY SIGNAL. The eyebrow carries a glyph AND words.
//
//   * FIELD NAMES GO THROUGH textContent. A staged write is attacker-adjacent data
//     arriving at a DOM sink (census E1's rule, applied one slice early).
//
// Run: node tests/sprint_epic_e2/test_security_alert.js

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
// DOM shim -- createElement-only (the component builds every node, sec-9), so no
// markup parser is needed. innerHTML is defined but RECORDS structural use, which
// is how test 9.2 proves the component never builds scaffolding with it.
// ----------------------------------------------------------------------

const _byId = Object.create(null);
let _structuralInnerHTML = 0;

function textNode(data) {
    return {
        nodeType: 3, nodeName: '#text', data: String(data), parentNode: null,
        get textContent() { return this.data; },
    };
}

function makeElement(tag) {
    return {
        tagName: String(tag).toUpperCase(),
        nodeType: 1,
        id: '',
        type: '',
        disabled: false,
        parentNode: null,
        childNodes: [],
        children: [],
        style: {},
        _attributes: {},
        _classes: new Set(),
        _listeners: {},
        _focused: false,

        set className(v) {
            this._classes = new Set(String(v).split(/\s+/).filter(Boolean));
            this._attributes.class = String(v);
        },
        get className() { return Array.from(this._classes).join(' '); },
        get classList() {
            const set = this._classes;
            return {
                add: (...a) => a.forEach((x) => set.add(x)),
                remove: (...a) => a.forEach((x) => set.delete(x)),
                contains: (x) => set.has(x),
            };
        },
        setAttribute(k, v) {
            this._attributes[k] = String(v);
            if (k === 'class') this._classes = new Set(String(v).split(/\s+/).filter(Boolean));
            if (k === 'id') { this.id = String(v); _byId[String(v)] = this; }
        },
        getAttribute(k) {
            return Object.prototype.hasOwnProperty.call(this._attributes, k)
                ? this._attributes[k] : null;
        },
        appendChild(child) {
            child.parentNode = this;
            this.childNodes.push(child);
            if (child.nodeType === 1) this.children.push(child);
            return child;
        },
        removeChild(child) {
            let i = this.childNodes.indexOf(child);
            if (i !== -1) this.childNodes.splice(i, 1);
            i = this.children.indexOf(child);
            if (i !== -1) this.children.splice(i, 1);
            child.parentNode = null;
            return child;
        },
        get textContent() {
            let out = '';
            for (const n of this.childNodes) out += (n.nodeType === 3) ? n.data : n.textContent;
            return out;
        },
        set textContent(v) {
            this.childNodes = [];
            this.children = [];
            if (v !== '' && v != null) this.appendChild(textNode(v));
        },
        set innerHTML(v) {
            if (String(v).indexOf('<') !== -1) _structuralInnerHTML += 1;
            this.childNodes = [];
            this.children = [];
        },
        get innerHTML() { return ''; },
        querySelector(sel) { return _select(this, sel, false); },
        querySelectorAll(sel) { return _select(this, sel, true); },
        addEventListener(ev, fn) { (this._listeners[ev] = this._listeners[ev] || []).push(fn); },
        removeEventListener(ev, fn) {
            if (this._listeners[ev]) this._listeners[ev] = this._listeners[ev].filter((f) => f !== fn);
        },
        focus() { _focusedEl = this; this._focused = true; },
        dispatch(ev, data) {
            const handlers = (this._listeners[ev] || []).slice();
            const eventObj = Object.assign(
                { type: ev, target: this, preventDefault() {}, stopPropagation() {} },
                data || {},
            );
            handlers.forEach((fn) => fn(eventObj));
        },
    };
}

let _focusedEl = null;

function _parseCompound(part) {
    const spec = { tag: null, id: null, classes: [], attrs: [] };
    let rest = part.replace(/\[([^\]=]+)(?:=(?:"([^"]*)"|'([^']*)'|([^\]]*)))?\]/g, (_m, k, d, s, u) => {
        spec.attrs.push({ name: k.trim(), value: d != null ? d : (s != null ? s : (u != null ? u : null)) });
        return '';
    });
    (rest.match(/[#.]?[^#.]+/g) || []).forEach((t) => {
        if (t.startsWith('#')) spec.id = t.slice(1);
        else if (t.startsWith('.')) spec.classes.push(t.slice(1));
        else spec.tag = t.toLowerCase();
    });
    return spec;
}

function _matches(el, spec) {
    if (el.nodeType !== 1) return false;
    if (spec.tag && el.tagName.toLowerCase() !== spec.tag) return false;
    if (spec.id && el.id !== spec.id) return false;
    for (const c of spec.classes) if (!el._classes.has(c)) return false;
    for (const a of spec.attrs) {
        const got = el.getAttribute(a.name);
        if (got === null) return false;
        if (a.value !== null && got !== a.value) return false;
    }
    return true;
}

function _select(root, sel, all) {
    const parts = String(sel).trim().split(/\s+(?![^[]*\])/).filter(Boolean);
    let current = [root];
    for (const part of parts) {
        const spec = _parseCompound(part);
        const next = [];
        const walk = (node) => {
            for (const c of node.children || []) {
                if (_matches(c, spec)) next.push(c);
                walk(c);
            }
        };
        current.forEach(walk);
        current = next;
        if (!current.length) break;
    }
    return all ? current : (current.length ? current[0] : null);
}

const _docListeners = {};
global.document = {
    getElementById: (id) => _byId[id] || null,
    createElement: (tag) => makeElement(tag),
    createTextNode: (t) => textNode(t),
    body: makeElement('body'),
    get activeElement() { return _focusedEl; },
    addEventListener(ev, fn) { (_docListeners[ev] = _docListeners[ev] || []).push(fn); },
    removeEventListener(ev, fn) {
        if (_docListeners[ev]) _docListeners[ev] = _docListeners[ev].filter((f) => f !== fn);
    },
    dispatchKey(key) {
        const e = { key, preventDefault() {}, stopPropagation() {}, shiftKey: false };
        (_docListeners.keydown || []).slice().forEach((fn) => fn(e));
    },
};

global.window = {};
global.setTimeout = (fn) => { _timers.push(fn); return _timers.length; };
global.clearTimeout = () => {};
global.setInterval = (fn) => { _intervals.push(fn); return _intervals.length; };
global.clearInterval = () => {};
const _timers = [];
const _intervals = [];
function runTimers() { const t = _timers.splice(0); t.forEach((fn) => fn()); }
function tickWatcher() { _intervals.slice().forEach((fn) => fn()); }

let _posts = [];
let _proposalsQueue = [];
let _resolveOk = true;
// The server records human presence and REFUSES a resolve without it. The stub
// models that, because the first version of this file did not: it returned ok
// unconditionally, so it passed on a component that could not answer its own
// alarm. Live smoke found the 403; this stub is the reason it cannot come back.
let _presenceRecorded = false;
global.fetch = async (url, opts) => {
    const u = String(url);
    if (u.indexOf('/security-proposals') !== -1 && !(opts && opts.method === 'POST')) {
        const next = _proposalsQueue.shift() || [];
        return { ok: true, status: 200, json: async () => ({ proposals: next }) };
    }
    _posts.push({ url: u, body: JSON.parse((opts && opts.body) || '{}') });
    if (u.indexOf('/security-interaction') !== -1) {
        _presenceRecorded = true;
        return { ok: true, status: 200, json: async () => ({ acknowledged: true }) };
    }
    if (!_presenceRecorded) {
        return {
            ok: false, status: 403,
            json: async () => ({ error: 'human_interaction_required' }),
        };
    }
    return {
        ok: _resolveOk,
        status: _resolveOk ? 200 : 403,
        json: async () => (_resolveOk ? { resolved: true } : { error: 'human_interaction_required' }),
    };
};

// ----------------------------------------------------------------------
// Load the REAL component
// ----------------------------------------------------------------------

const PROJECT_ROOT = path.join(__dirname, '..', '..');
const componentPath = path.join(
    PROJECT_ROOT, 'js', 'components', 'settings-tabs', 'security-alert.js',
);
const rawSrc = fs.readFileSync(componentPath, 'utf-8');
let src = rawSrc.replace(/^export\s+(function|const|let|var|class)\s+/gm, '$1 ');
src = src.replace(/^export\s*\{[\s\S]*?\}\s*;?\s*$/gm, '');
eval(src);

const SA = global.window.SecurityAlert;
assert(SA && typeof SA.open === 'function', '0.1 SecurityAlert.open is reachable');
assert(typeof SA.startWatch === 'function', '0.2 SecurityAlert.startWatch is reachable');

function reset() {
    _posts = [];
    _proposalsQueue = [];
    _resolveOk = true;
    _presenceRecorded = false;
    _focusedEl = null;
    _structuralInnerHTML = 0;
    global.document.body.childNodes = [];
    global.document.body.children = [];
    SA.closeForTests && SA.closeForTests();
}

function openAlert(fields) {
    reset();
    SA.open({ proposal_id: 'p-1', fields: fields || ['disabled_classes'] });
    return global.document.body.querySelector('[role=dialog]');
}

// ----------------------------------------------------------------------
// 1 -- it is a dialog, and it is announced as one
// ----------------------------------------------------------------------

const dlg = openAlert();
assert(!!dlg, '1.1 the alert mounts a dialog');
assert(dlg.getAttribute('aria-modal') === 'true', '1.2 aria-modal is set');
assert(!!dlg.getAttribute('aria-labelledby'), '1.3 aria-labelledby points at the title');
assert(!!dlg.getAttribute('aria-describedby'), '1.4 aria-describedby points at the body');

// ----------------------------------------------------------------------
// 2 -- DENY IS THE FOCUSED DEFAULT (the whole point of the component)
// ----------------------------------------------------------------------

{
    const d = openAlert();
    const deny = d.querySelector('[data-sec-alert-action=deny]');
    const allow = d.querySelector('[data-sec-alert-action=allow]');
    assert(!!deny && !!allow, '2.1 both answers are present');
    assert(deny.tagName === 'BUTTON' && allow.tagName === 'BUTTON',
        '2.2 both answers are real buttons (keyboard reachable, not divs)');
    assert(global.document.activeElement === deny,
        '2.3 DENY holds focus -- Enter/Space land on the safe answer');
}

// ----------------------------------------------------------------------
// 3 -- the alarm reads as an alarm, and never by colour alone
// ----------------------------------------------------------------------

{
    const d = openAlert();
    const eyebrow = d.querySelector('[data-sec-alert-eyebrow]');
    assert(!!eyebrow, '3.1 an eyebrow marks this as an intervention');
    assert(eyebrow.textContent.trim().length > 0,
        '3.2 the eyebrow carries WORDS, not just a colour');
    assert(!!eyebrow.querySelector('i'),
        '3.3 the eyebrow carries a glyph beside the words (colour is never the only signal)');
    const body = d.getAttribute('aria-describedby');
    assert(!!body, '3.4 the alert explains itself rather than only alarming');
}

// ----------------------------------------------------------------------
// 4 -- the staged fields render through textContent
// ----------------------------------------------------------------------

{
    const d = openAlert(['<img src=x onerror=alert(1)>', 'disabled_classes']);
    assert(_structuralInnerHTML === 0,
        '4.1 no structural innerHTML anywhere in the render (sec-9)');
    const list = d.querySelector('[data-sec-alert-fields]');
    assert(!!list && list.textContent.indexOf('onerror') !== -1,
        '4.2 the field text is present as TEXT (escaped by construction, not stripped)');
}

// ----------------------------------------------------------------------
// 5-7 run ASYNC. The component answers a proposal over fetch, so every assertion
// about the OUTCOME has to let the promise settle first -- asserting synchronously
// would only ever see the in-flight "Denying..." text and would pass whether or not
// the answer ever landed.
// ----------------------------------------------------------------------

async function flush() {
    for (var i = 0; i < 6; i += 1) await Promise.resolve();
    runTimers();
    for (var j = 0; j < 6; j += 1) await Promise.resolve();
}

async function answerTests() {
    // 5 -- the POST shape, both ways
    {
        const d = openAlert();
        d.querySelector('[data-sec-alert-action=deny]').dispatch('click');
        await flush();
        const resolves = _posts.filter((p) => p.url.indexOf('/resolve') !== -1);
        assert(resolves.length === 1, '5.1 Deny fires exactly one resolve request');
        assert(resolves[0].url.indexOf('/api/engine-rebuild/security-proposals/resolve') !== -1,
            '5.2 Deny posts to the resolve route');
        assert(resolves[0].body.action === 'deny' && resolves[0].body.proposal_id === 'p-1',
            '5.3 Deny carries the action and the proposal id');
        // THE REGRESSION THIS FILE NOW OWNS. The alarm fires precisely when no
        // presence has been recorded -- that IS its trigger condition -- so a
        // component that does not report the click as an interaction cannot answer
        // its own dialog. Live smoke caught the 403; this pins the order.
        assert(_posts[0].url.indexOf('/security-interaction') !== -1,
            '5.3b the click is reported as human presence BEFORE the resolve');
    }

    {
        const d = openAlert();
        d.querySelector('[data-sec-alert-action=allow]').dispatch('click');
        await flush();
        const allows = _posts.filter((p) => p.url.indexOf('/resolve') !== -1);
        assert(allows.length === 1 && allows[0].body.action === 'allow',
            '5.4 Allow posts action=allow');
    }

    // 6 -- dismissal is an ANSWER, and the answer is deny
    {
        openAlert();
        global.document.dispatchKey('Escape');
        await flush();
        const esc = _posts.filter((p) => p.url.indexOf('/resolve') !== -1);
        assert(esc.length === 1 && esc[0].body.action === 'deny',
            '6.1 Escape resolves the proposal as DENY, never as a silent dismiss');
    }

    {
        reset();
        SA.open({ proposal_id: 'p-2', fields: ['enabled'] });
        const overlay = global.document.body.querySelector('[data-sec-alert-overlay]');
        overlay.dispatch('mousedown', { target: overlay });
        await flush();
        const back = _posts.filter((p) => p.url.indexOf('/resolve') !== -1);
        assert(back.length === 1 && back[0].body.action === 'deny',
            '6.2 a backdrop click also answers DENY');
    }

    // 7 -- success feedback and failure surfacing (write-side affordance contract)
    {
        const d = openAlert();
        const status = d.querySelector('[data-sec-alert-status]');
        d.querySelector('[data-sec-alert-action=deny]').dispatch('click');
        assert(status.textContent.trim().length > 0,
            '7.0 the click is acknowledged immediately, before the round trip returns');
        await flush();
        assert(status.textContent.toLowerCase().indexOf('denied') !== -1,
            '7.1 the COMPLETED answer is confirmed back to the user, not left mid-flight');
        assert(status.getAttribute('role') === 'status'
            || status.getAttribute('aria-live') === 'polite',
            '7.2 the confirmation is announced to assistive tech');
    }

    {
        reset();
        _resolveOk = false;
        SA.open({ proposal_id: 'p-3', fields: ['enabled'] });
        const d = global.document.body.querySelector('[role=dialog]');
        d.querySelector('[data-sec-alert-action=deny]').dispatch('click');
        await flush();
        const status = global.document.body.querySelector('[data-sec-alert-status]');
        assert(!!status && status.textContent.toLowerCase().indexOf('did not go through') !== -1,
            '7.3 a failed answer SURFACES -- the alert must not close as if it worked');
        assert(!!global.document.body.querySelector('[role=dialog]'),
            '7.4 the alert stays open when the answer did not land');
        const deny = d.querySelector('[data-sec-alert-action=deny]');
        assert(deny.disabled === false,
            '7.5 the answer is re-attemptable after a failure (buttons re-enabled)');
    }
}

async function watcherTests() {
    await answerTests();

    reset();
    _proposalsQueue = [[]];
    SA.startWatch();
    await SA.checkNow();
    assert(!global.document.body.querySelector('[role=dialog]'),
        '8.1 nothing staged -> no alarm (over-alerting trains the user to click through)');

    _proposalsQueue = [[{ proposal_id: 'p-9', fields: ['disabled_classes'] }]];
    await SA.checkNow();
    const opened = global.document.body.querySelector('[role=dialog]');
    assert(!!opened, '8.2 a staged write raises the alarm even with Settings closed');
    assert(opened.querySelector('[data-sec-alert-fields]').textContent
        .indexOf('which kinds of action get reviewed') !== -1,
        "8.3 the alarm names what was aimed at in the user's terms, not the wire key");

    // An UNMAPPED field must still be shown -- raw key rather than hidden. A field a
    // later slice adds must never vanish from the alarm just because this component
    // has not caught up with its name.
    SA.closeForTests();
    SA.open({ proposal_id: 'p-x', fields: ['some_future_field'] });
    assert(global.document.body.querySelector('[data-sec-alert-fields]').textContent
        .indexOf('some_future_field') !== -1,
        '8.5 an unmapped field falls back to its raw key rather than disappearing');
    SA.closeForTests();

    // The same proposal must not stack a second dialog on top of the first.
    _proposalsQueue = [[{ proposal_id: 'p-9', fields: ['disabled_classes'] }]];
    await SA.checkNow();
    assert(global.document.body.querySelectorAll('[role=dialog]').length === 1,
        '8.4 a still-pending proposal does not stack a second alarm');

    // 9 -- source discipline
    assert(!/innerHTML\s*=\s*[`'"]\s*</.test(rawSrc),
        '9.1 no structural innerHTML in the source (sec-9)');
    assert(rawSrc.indexOf('security-proposals/resolve') !== -1,
        '9.2 the component owns the resolve route it posts to');

    console.log(`\n  ${_passed} passed, ${_failed} failed`);
    process.exit(_failed === 0 ? 0 : 1);
}

watcherTests();
