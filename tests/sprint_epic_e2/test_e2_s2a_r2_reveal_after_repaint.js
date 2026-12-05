// tests/sprint_epic_e2/test_e2_s2a_r2_reveal_after_repaint.js
//
// e2-s2a-R2 -- the deep-link works once per page-load and lands the user nowhere
// on every click after that.
//
// WHAT THE RE-SMOKE MEASURED (4/4 reproductions, no self-heal short of a page
// reload). Closing Settings does NOT unmount the Security tab, so on the next
// click the reveal's bounded poll gets an IMMEDIATE hit on the STALE rows at
// ~330ms -- it expands, scrolls and marks them -- and then the modal's own
// re-render lands at ~990ms, wipes `#settings-tab-content`, and rebuilds the tab
// with the Advanced group back at its collapsed default. End state: Security tab
// open, scrolled to the top, the anchored row at ZERO height, no mark. The cold
// path works only because the rows are ABSENT: the poll is forced to wait, so the
// reveal lands after the paint BY ACCIDENT.
//
// SO THE PROPERTY UNDER TEST IS AN ORDERING, NOT AN OUTCOME. An end-state
// assertion alone would go green the day someone made the reveal poll longer --
// which trades one race for a slower one and reports success. This file asserts
// the ORDER of the two DOM events directly (the repaint of the tab container
// must precede the mark on the row) AND the end state, so a fix that gets the
// right picture by out-waiting the repaint still fails 1.5.
//
// THE INSTRUMENT, and how it corresponds to the live diagnostic. The corpus
// (docs/LLM_HYPERRELAY_USE_GUIDE/selectors/safety-notice.md) prescribes two
// MutationObservers armed before the click: `#settings-tab-content` childList
// for the repaint, the row's `class` for the mark. Node has no MutationObserver,
// so the shim RECORDS every childList and class mutation at the site where it
// happens, with a monotonic sequence number, and "arming" is taking the current
// sequence as a floor. That is the same comparison the browser diagnostic makes,
// on a strictly finer-grained clock: the browser batches records into a
// microtask, this records synchronously, and neither can reorder the two events.
//
// THE FETCH SHIM MODELS LATENCY, AND THAT IS LOAD-BEARING. The Security tab's
// paint begins with a real round trip to `/api/engine-rebuild/a3-config` -- ~990ms
// live. A shim that resolved it in a microtask would let the repaint land inside
// the same microtask queue as the reveal, and the ordering this file exists to
// pin would come out whichever way the hop counts happened to fall. So the
// a3-config GET resolves on the controllable clock, after A3_LATENCY_MS, and the
// defect reproduces here for the same reason it reproduces in a browser.
//
// THE SEAM IS LOADED, NOT REPRODUCED. `renderActiveSettingsTab` lives in
// bootstrap.js among a page's worth of unrelated globals; the R1 file stood in a
// hand-written copy for it and said so. This file EXTRACTS the shipping function
// from bootstrap.js's source and evaluates it, so the chain under test -- open ->
// switchTab -> renderActiveSettingsTab -> renderSecurityTab -> the paint -- is
// shipping code at every link. Section 0 fails loudly if the extraction stops
// matching.
//
// Run: node tests/sprint_epic_e2/test_e2_s2a_r2_reveal_after_repaint.js

'use strict';

const fs = require('fs');
const path = require('path');

let _passed = 0;
let _failed = 0;
function assert(condition, label) {
    if (condition) { _passed += 1; console.log(`  PASS  ${label}`); }
    else { _failed += 1; console.log(`  FAIL  ${label}`); }
}

// ---------------------------------------------------------------------------
// DOM shim -- createElement-only, a controllable clock, a layout model, and a
// mutation log
// ---------------------------------------------------------------------------

const _byId = Object.create(null);

// The mutation log. One entry per childList or class mutation, in the order the
// mutations actually happened. `seq` is the ordering axis; `at` is the simulated
// wall clock, kept because a handback wants the gap and not only the order.
const _mutLog = [];
let _mutSeq = 0;
function _record(kind, target, classes) {
    _mutSeq += 1;
    _mutLog.push({ kind, target, classes: classes || null, at: _now, seq: _mutSeq });
}
// "Arm the observers": everything already recorded is history.
function armMutationLog() { return _mutSeq; }
function firstAfter(floor, pred) {
    for (const r of _mutLog) if (r.seq > floor && pred(r)) return r;
    return null;
}
function firstRepaintOf(el, floor) {
    return firstAfter(floor, (r) => r.kind === 'childList' && r.target === el);
}
function firstMark(floor, className) {
    return firstAfter(floor, (r) => r.kind === 'class' && r.classes && r.classes.indexOf(className) !== -1);
}

function textNode(data) {
    return {
        nodeType: 3, data: String(data), parentNode: null,
        get textContent() { return this.data; },
    };
}

function makeElement(tag) {
    const el = {
        tagName: String(tag).toUpperCase(),
        nodeType: 1,
        id: '',
        type: '',
        checked: false,
        disabled: false,
        parentNode: null,
        childNodes: [],
        children: [],
        style: {},
        scrolledIntoView: 0,
        _attributes: {},
        _classes: new Set(),
        _listeners: {},
        set className(v) {
            this._classes = new Set(String(v).split(/\s+/).filter(Boolean));
            this._attributes.class = String(v);
            _record('class', this, Array.from(this._classes));
        },
        get className() { return Array.from(this._classes).join(' '); },
        classList: {
            add(...cs) { cs.forEach((c) => el._classes.add(c)); _record('class', el, Array.from(el._classes)); },
            remove(...cs) { cs.forEach((c) => el._classes.delete(c)); _record('class', el, Array.from(el._classes)); },
            contains(c) { return el._classes.has(c); },
        },
        setAttribute(k, v) {
            this._attributes[k] = String(v);
            if (k === 'class') {
                this._classes = new Set(String(v).split(/\s+/).filter(Boolean));
                _record('class', this, Array.from(this._classes));
            }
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
            _record('childList', this);
            return child;
        },
        removeChild(child) {
            let i = this.childNodes.indexOf(child);
            if (i !== -1) this.childNodes.splice(i, 1);
            i = this.children.indexOf(child);
            if (i !== -1) this.children.splice(i, 1);
            child.parentNode = null;
            _record('childList', this);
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
            _record('childList', this);
            if (v !== '' && v != null) this.appendChild(textNode(v));
        },
        set innerHTML(v) { this.childNodes = []; this.children = []; _record('childList', this); },
        get innerHTML() { return ''; },
        querySelector(sel) { return _select(this, sel, false); },
        querySelectorAll(sel) { return _select(this, sel, true); },
        addEventListener(ev, fn) { (this._listeners[ev] = this._listeners[ev] || []).push(fn); },
        removeEventListener(ev, fn) {
            if (this._listeners[ev]) this._listeners[ev] = this._listeners[ev].filter((f) => f !== fn);
        },
        focus() {},
        scrollIntoView() { this.scrolledIntoView += 1; },
        click() { this.dispatch('click'); },
        dispatch(ev, data) {
            (this._listeners[ev] || []).slice().forEach((fn) => fn(Object.assign(
                { type: ev, target: this, preventDefault() {}, stopPropagation() {} },
                data || {},
            )));
        },
        // A box is zero-height when the element is detached or when ANY ancestor
        // is display:none -- the browser rule the smoke's measurement exposed,
        // and the whole reason "the row is present" and "the user can see it"
        // are different claims.
        getBoundingClientRect() {
            let node = this;
            let attached = false;
            while (node) {
                if (node.style && node.style.display === 'none') return { top: 0, bottom: 0, height: 0 };
                if (node === global.document.body) { attached = true; break; }
                node = node.parentNode;
            }
            if (!attached) return { top: 0, bottom: 0, height: 0 };
            return { top: 100, bottom: 140, height: 40 };
        },
    };
    return el;
}

function _parseCompound(part) {
    const spec = { tag: null, id: null, classes: [], attrs: [] };
    const rest = part.replace(/\[([^\]=]+)(?:=(?:"([^"]*)"|'([^']*)'|([^\]]*)))?\]/g, (_m, k, d, s, u) => {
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

// ---- the clock ------------------------------------------------------------

let _now = 0;
let _seq = 0;
const _timers = new Map();

global.setTimeout = (fn, ms) => {
    const id = ++_seq;
    _timers.set(id, { at: _now + (Number(ms) || 0), fn });
    return id;
};
global.clearTimeout = (id) => { _timers.delete(id); };
global.setInterval = () => 0;
global.clearInterval = () => {};
global.requestAnimationFrame = (fn) => global.setTimeout(fn, 0);

function advance(ms) {
    const target = _now + ms;
    for (;;) {
        let nextId = null;
        let nextAt = Infinity;
        for (const [id, t] of _timers) {
            if (t.at <= target && t.at < nextAt) { nextAt = t.at; nextId = id; }
        }
        if (nextId === null) break;
        const t = _timers.get(nextId);
        _timers.delete(nextId);
        _now = t.at;
        t.fn();
    }
    _now = target;
}

// Drain microtasks AND let short timers fire. The step is deliberately larger
// than zero: the reveal poll and the modelled fetch latency are real timers, and
// a settle that only drained microtasks would freeze both.
const SETTLE_STEP_MS = 10;
async function settle(rounds = 200) {
    for (let i = 0; i < rounds; i += 1) {
        await Promise.resolve();
        advance(SETTLE_STEP_MS);
    }
}

const _docListeners = {};
global.document = {
    getElementById: (id) => _byId[id] || null,
    createElement: (tag) => makeElement(tag),
    createTextNode: (t) => textNode(t),
    body: makeElement('body'),
    addEventListener(ev, fn) { (_docListeners[ev] = _docListeners[ev] || []).push(fn); },
    removeEventListener(ev, fn) {
        if (_docListeners[ev]) _docListeners[ev] = _docListeners[ev].filter((f) => f !== fn);
    },
    querySelector(sel) { return _select(global.document.body, sel, false); },
    querySelectorAll(sel) { return _select(global.document.body, sel, true); },
    dispatchUser(ev) { (_docListeners[ev] || []).slice().forEach((fn) => fn({ type: ev })); },
};
global.window = { addEventListener() {}, removeEventListener() {} };

// ---------------------------------------------------------------------------
// The server the Security tab talks to -- WITH the latency that makes the race
// real (see the header).
// ---------------------------------------------------------------------------

const ANCHOR = 'commands_or_code';
const A3_LATENCY_MS = 300;          // the a3-config round trip; ~990ms live
const A3_STATE = {
    enabled: true,
    sensitivity: 'standard',
    disabled_classes: [],
    advanced_group_intro: 'INTRO-FROM-SERVER',
    review_classes: [
        {
            group_id: ANCHOR,
            label: 'Runs commands or code',
            description: 'Reviewed when the assistant runs a program or a command.',
            markers: ['spawn_argv'],
            toggleable: true,
            enabled: true,
        },
        {
            group_id: 'delete_effect',
            label: 'Deletes files',
            description: 'Reviewed when the assistant deletes something.',
            markers: ['delete_effect'],
            toggleable: true,
            enabled: true,
        },
    ],
};

function _delay(ms) { return new Promise((res) => setTimeout(res, ms)); }

let _a3Fetches = 0;
global.fetch = async (url, opts) => {
    if (String(url).indexOf('a3-config') !== -1 && (!opts || !opts.method || opts.method === 'GET')) {
        _a3Fetches += 1;
        await _delay(A3_LATENCY_MS);
        return { ok: true, status: 200, json: async () => A3_STATE };
    }
    return { ok: true, status: 200, json: async () => ({}) };
};

// ---------------------------------------------------------------------------
// Section 0 -- load the shipping components AND the shipping seam
// ---------------------------------------------------------------------------

console.log('\n-- 0. the shipping chain loads, seam included --');

const PROJECT_ROOT = path.join(__dirname, '..', '..');
const P = (...bits) => path.join(PROJECT_ROOT, ...bits);

const modalSrc = fs.readFileSync(P('js', 'components', 'settings-modal.js'), 'utf-8');
const tabSrc = fs.readFileSync(P('js', 'components', 'settings-tabs', 'security-tab.js'), 'utf-8');
const warnSrc = fs.readFileSync(P('js', 'components', 'settings-tabs', 'security-warning-modal.js'), 'utf-8');
const noticeSrc = fs.readFileSync(P('js', 'components', 'safety-notice.js'), 'utf-8');
const bootstrapSrc = fs.readFileSync(P('js', 'bootstrap.js'), 'utf-8');

// The seam, EXTRACTED from bootstrap.js rather than hand-copied. bootstrap.js is
// a classic script whose top-level declarations are indented eight spaces from
// the index.html extraction that produced it, so the function's own closing
// brace is the first line at that indent.
const SEAM_SRC = bootstrapSrc.match(
    /^ {8}async function renderActiveSettingsTab\(\)\s*\{[\s\S]*?^ {8}\}/m,
);
assert(!!SEAM_SRC, '0.1 renderActiveSettingsTab was extracted from bootstrap.js');

// `export class X` -> `global.X = class X`: the file is an ES module, node's eval
// is not, and a bare `class` declaration inside eval does not escape its scope.
eval(modalSrc.replace(/^\s*export\s+class\s+(\w+)\s/m, 'global.$1 = class $1 '));
eval(warnSrc);
eval(tabSrc);

// The globals settings-modal.js and the seam close over. Declared in THIS scope
// so the eval'd shipping code binds to the same `activeSettingsTab` the seam
// reads -- that shared binding is what makes this a chain and not two halves.
let activeSettingsTab = 'models';
global.customizations = null;
global.customizationsVersion = 1;
global.customizationsStoragePath = '';
global.window.renderSettingsUI = function () {};

// Evaluate the extracted seam as an EXPRESSION assigned to the global scope, so
// `switchTab`'s bare call finds it and its own free references resolve here.
eval('global.renderActiveSettingsTab = ' + SEAM_SRC[0].trim() + ';');

assert(typeof global.renderActiveSettingsTab === 'function',
    '0.2 the extracted seam evaluates and is callable');
assert(typeof SettingsModal === 'function', '0.3 the shipping SettingsModal class is loaded');
assert(typeof global.window.renderSecurityTab === 'function',
    '0.4 the shipping renderSecurityTab is loaded');

eval(noticeSrc);
assert(!!global.window.SafetyNotice, '0.5 SafetyNotice is loaded');

// The three links of the chain the fix creates, read at SOURCE. The behavioural
// sections below prove the chain end to end; these say WHICH link broke when one
// of them does, which a timing assertion alone cannot.
assert(/return\s+window\.renderSecurityTab\(\)/.test(SEAM_SRC[0]),
    "0.6 bootstrap.js's security branch RETURNS the render promise "
    + '-- discarding it is the R2 defect');
assert(/return\s+renderActiveSettingsTab\(\)/.test(modalSrc),
    '0.7 switchTab RETURNS renderActiveSettingsTab()');
assert(/await\s+this\.switchTab\(opts\.tab\)/.test(modalSrc),
    '0.8 open() AWAITS switchTab inside the {tab} branch');
// 0.9 closes CQ finding 1 (e2-s2a final review): the chain has FOUR links, not
// three, and the DEEPEST one had no named check. Dropping the `return` here
// still reddens the behavioural sections -- open() resolves early again -- but
// they report a timing symptom, not which link broke. That is the whole reason
// 0.6-0.8 exist, and the pattern stopped one link short of the source it points
// at. `renderSecurityTab` is what 0.6 asserts bootstrap RETURNS; if it hands
// back undefined, every `return` above it carries nothing.
assert(/return\s+new\s+SecurityTab\(\)\.render\(/.test(tabSrc),
    '0.9 window.renderSecurityTab RETURNS the render promise '
    + '-- the deepest link; without it 0.6-0.8 all return undefined');

// ---------------------------------------------------------------------------
// The page skeleton index.html supplies
// ---------------------------------------------------------------------------

function buildPage() {
    if (global.window.SafetyNotice) global.window.SafetyNotice.clear();
    for (const k of Object.keys(_byId)) delete _byId[k];
    global.document.body = makeElement('body');
    _now = 0;
    _timers.clear();

    const modal = makeElement('div');
    modal.setAttribute('id', 'settings-modal');
    modal.className = 'hidden';
    global.document.body.appendChild(modal);

    const content = makeElement('div');
    content.setAttribute('id', 'settings-tab-content');
    modal.appendChild(content);

    const footer = makeElement('div');
    footer.setAttribute('id', 'settings-modal-footer');
    modal.appendChild(footer);

    for (const id of ['models', 'security']) {
        const btn = makeElement('button');
        btn.setAttribute('data-settings-tab', id);
        btn.dataset = { settingsTab: id };
        modal.appendChild(btn);
    }

    activeSettingsTab = 'models';
    global.window.settingsModal = new SettingsModal();
}

const TOGGLEABLE_NOTICE = {
    feature_id: ANCHOR,
    feature_name: 'Runs commands or code',
    toggleable: true,
    settings_anchor: ANCHOR,
    summary: 'A security reviewer held this action back.',
    floor_text: '',
    session_id: 's1',
};

function clickTheLink() {
    const link = global.document.querySelector('.safety-notice-link');
    if (!link) throw new Error('the deep-link is not on the page');
    link.click();
}

function endState() {
    const row = global.document.querySelector(`[data-security-class-row="${ANCHOR}"]`);
    const group = global.document.querySelector('[data-security-advanced-group]');
    const opener = global.document.querySelector('[data-security-advanced-toggle]');
    return {
        row,
        height: row ? row.getBoundingClientRect().height : -1,
        marked: !!row && row._classes.has('safety-notice-target'),
        scrolled: row ? row.scrolledIntoView : 0,
        groupShown: !!group && group.style.display !== 'none',
        ariaExpanded: opener ? opener.getAttribute('aria-expanded') : null,
    };
}

// ===========================================================================
// 1 -- THE RE-ENTRY CASE. The second click is the common case: a multi-reason
//      refusal emits one card per reason.
// ===========================================================================

async function sectionReEntry() {
    console.log('\n-- 1. the SECOND click lands on the row, exactly like the first --');

    buildPage();
    global.window.SafetyNotice.show(TOGGLEABLE_NOTICE);

    // Click one, so the page reaches the state the smoke reached: Settings has
    // been open on Security once this page-load.
    clickTheLink();
    await settle();
    const first = endState();
    assert(first.height > 0 && first.marked,
        `1.0 precondition -- the FIRST click still works (height ${first.height}, marked ${first.marked})`);

    // Closed the way a user closes it: the modal's own close, no page reload.
    global.window.settingsModal.close();
    const stale = global.document.querySelectorAll('[data-security-class-row]');
    assert(stale.length > 0,
        `1.1 precondition -- closing Settings leaves the rows MOUNTED (${stale.length} still in the DOM). `
        + 'This is the discriminator: rows present at click time is what breaks the reveal');

    // Arm the ordering instrument BEFORE the click, as the corpus diagnostic
    // prescribes, and remember which node the repaint has to land on.
    const content = global.document.getElementById('settings-tab-content');
    const floor = armMutationLog();
    const clickAt = _now;

    clickTheLink();
    await settle();

    const repaint = firstRepaintOf(content, floor);
    const mark = firstMark(floor, 'safety-notice-target');

    assert(!!repaint, '1.2 the tab repainted after the second click');
    assert(!!mark, '1.3 the anchored row was marked after the second click');
    if (repaint) console.log(`        repaint at +${repaint.at - clickAt}ms (seq ${repaint.seq})`);
    if (mark) console.log(`        mark    at +${mark.at - clickAt}ms (seq ${mark.seq})`);

    assert(!!repaint && !!mark && repaint.seq < mark.seq,
        '1.4 the REPAINT precedes the MARK -- mark-then-repaint is the defect, '
        + 'because the repaint discards the expansion, the scroll and the mark');

    const after = endState();
    assert(after.height > 0,
        `1.5 the anchored row is VISIBLE after the second click -- non-zero height (got ${after.height})`);
    assert(after.marked, '1.6 the anchored row carries the mark after the second click');
    assert(after.scrolled > 0, '1.7 the anchored row was scrolled into view on the second click');
    assert(after.groupShown, '1.8 the Advanced group is expanded after the second click');
    assert(after.ariaExpanded === 'true',
        '1.9 the expansion went through the tab\'s own toggle -- aria-expanded is true');

    // WHICH NODE got marked, not merely that a mark happened somewhere. This is
    // the defect stated as an identity: the reveal marks the STALE row, the
    // repaint then throws that node away, and the row the user is looking at
    // never carried anything. Asserted against the live row and against the
    // first click's node, so neither "a mark exists" nor "the row exists"
    // can stand in for "the row on screen is the one that was marked".
    assert(!!mark && !!after.row && mark.target === after.row,
        '1.10 the node that received the mark IS the live row from the fresh paint '
        + '-- in the defect it is the stale node the repaint discards');
    assert(!!after.row && after.row !== first.row && after.row.parentNode !== null,
        '1.11 that live row is a NEW node, still attached -- the tab really repainted');

    console.log('\n-- 1b. and it does not decay: a third and fourth click behave the same --');

    let n = 11;
    for (const click of [3, 4]) {
        n += 1;
        global.window.settingsModal.close();
        const f2 = armMutationLog();
        clickTheLink();
        await settle();
        const r2 = firstRepaintOf(global.document.getElementById('settings-tab-content'), f2);
        const m2 = firstMark(f2, 'safety-notice-target');
        const e2 = endState();
        assert(!!r2 && !!m2 && r2.seq < m2.seq && !!e2.row && m2.target === e2.row
            && e2.height > 0 && e2.marked && e2.groupShown,
            `1.${n} click ${click} -- repaint before mark, the live row marked, group expanded`);
    }
}

// ===========================================================================
// 2 -- THE COLD PATH STAYS GREEN, and does not get slower
// ===========================================================================

async function sectionColdPath() {
    console.log('\n-- 2. the cold path (rows absent) is unchanged --');

    buildPage();
    global.window.SafetyNotice.show(TOGGLEABLE_NOTICE);

    assert(global.document.querySelectorAll('[data-security-class-row]').length === 0,
        '2.0 precondition -- no security rows in the DOM (cold page-load)');
    assert(global.document.getElementById('settings-modal')._classes.has('hidden'),
        '2.1 precondition -- the Settings modal starts closed');

    const content = global.document.getElementById('settings-tab-content');
    const floor = armMutationLog();
    const clickAt = _now;
    const a3Before = _a3Fetches;

    clickTheLink();
    await settle();

    assert(!global.document.getElementById('settings-modal')._classes.has('hidden'),
        '2.2 after ONE click the Settings modal is OPEN');
    assert(activeSettingsTab === 'security',
        `2.3 after ONE click the active tab is Security (got ${activeSettingsTab})`);

    const cold = endState();
    assert(cold.height > 0, `2.4 the anchored row is VISIBLE -- non-zero height (got ${cold.height})`);
    assert(cold.marked, '2.5 the anchored row carries the transient mark');
    assert(cold.groupShown && cold.ariaExpanded === 'true',
        '2.6 the Advanced group was expanded through its own toggle');

    const repaint = firstRepaintOf(content, floor);
    const mark = firstMark(floor, 'safety-notice-target');
    assert(!!repaint && !!mark && repaint.seq < mark.seq,
        '2.7 repaint precedes mark on the cold path too -- it is now ordered by '
        + 'construction, not by the rows happening to be absent');

    // The cost of the fix, measured rather than assumed. The reveal must not
    // wait for a SECOND round trip: one a3-config fetch, and the mark inside the
    // one latency it was always going to pay plus the poll's own granularity.
    const cost = mark ? mark.at - clickAt : -1;
    console.log(`        mark at +${cost}ms (one modelled a3-config round trip = ${A3_LATENCY_MS}ms)`);
    assert(_a3Fetches - a3Before === 1,
        `2.8 the cold path still costs exactly ONE a3-config round trip (got ${_a3Fetches - a3Before})`);
    assert(cost >= 0 && cost <= A3_LATENCY_MS + 250,
        `2.9 the mark lands within one round trip + poll granularity (got ${cost}ms, `
        + `budget ${A3_LATENCY_MS + 250}ms) -- a fix that out-waits the repaint instead of `
        + 'ordering against it would blow this');

    // Still transient.
    advance(4000);
    assert(!!cold.row && !cold.row._classes.has('safety-notice-target'),
        '2.10 the mark still clears itself after its window');
}

// ===========================================================================
// 3 -- THE CONTRACT THE FIX CREATES, pinned by name: open({tab}) resolves only
//      after the tab's render promise does.
// ===========================================================================

async function sectionResolutionOrder() {
    console.log('\n-- 3. open({tab}) does not resolve before the tab has painted --');

    buildPage();

    const realRender = global.window.renderSecurityTab;
    let renderCalls = 0;
    let releaseRender = null;
    let order = 0;
    let renderResolvedAt = null;
    let openResolvedAt = null;

    global.window.renderSecurityTab = function () {
        renderCalls += 1;
        return new Promise((res) => {
            releaseRender = () => { order += 1; renderResolvedAt = order; res(); };
        });
    };

    try {
        const opened = global.window.settingsModal.open({ tab: 'security' });
        opened.then(() => { order += 1; openResolvedAt = order; });

        await settle(30);
        assert(renderCalls === 1, `3.0 the {tab} branch reached the tab render (calls ${renderCalls})`);
        assert(openResolvedAt === null,
            '3.1 open({tab}) has NOT resolved while the tab render is still pending '
            + '-- this is the contract; dropping the promise anywhere in the chain reddens here');

        releaseRender();
        await settle(30);

        assert(openResolvedAt !== null, '3.2 open({tab}) does resolve once the render does -- no hang');
        assert(renderResolvedAt !== null && openResolvedAt !== null && renderResolvedAt < openResolvedAt,
            '3.3 the render promise resolved BEFORE open({tab})');

        // The scope of the await, pinned in the other direction. A plain open()
        // never enters the {tab} branch, so every existing non-tab caller keeps
        // its exact timing -- and nothing renders behind its back.
        console.log('\n-- 3b. a plain open() is untouched by the new await --');
        buildPage();
        renderCalls = 0;
        let plainResolved = false;
        const plain = global.window.settingsModal.open();
        plain.then(() => { plainResolved = true; });
        await settle(30);
        assert(plainResolved, '3.4 a plain open() still resolves');
        assert(renderCalls === 0,
            `3.5 a plain open() triggers no tab render at all (calls ${renderCalls}) `
            + '-- the await is scoped to the {tab} branch');
    } finally {
        global.window.renderSecurityTab = realRender;
    }
}

// ===========================================================================

(async function main() {
    await sectionReEntry();
    await sectionColdPath();
    await sectionResolutionOrder();

    console.log(`\n${_passed} passed, ${_failed} failed`);
    process.exit(_failed === 0 ? 0 : 1);
}());
