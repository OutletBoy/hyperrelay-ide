// tests/sprint_epic_e2/test_e2_s2a_r1_notice_reaches_the_user.js
//
// e2-s2a-R1 -- the two CLIENT-side halves of one failure: the user does not
// learn a block happened.
//
//   DEFECT A -- the deep-link landed nowhere. `window.openSettingsTab` was
//   called and defined in no file; the `window.renderSecurityTab` fallback
//   painted rows into a modal that was never opened and a tab that was never
//   switched. Live result (smoke S4b): one click, nothing.
//
//   DEFECT B -- the note expired before the turn it explained. A 12s auto
//   dismiss lost to an ordinary reply on the smoke's FIRST run.
//
// WHY THESE TESTS DRIVE THE REAL COMPONENTS. A test that asserted
// `typeof window.openSettingsTab === 'function'` would have gone GREEN on the
// day the defect shipped, had the symbol existed and done nothing -- and a test
// that asserts against a hand-built fake modal proves only that the fake was
// built to agree. So this file evals the SHIPPING `settings-modal.js`,
// `security-tab.js` and `safety-notice.js` and asserts the OUTCOME a user would
// see: the modal is open, the active tab is Security, and the anchored row is
// on screen with a non-zero height.
//
// THE ONE SEAM THAT IS REPRODUCED RATHER THAN LOADED, stated so a green run is
// not over-read: `renderActiveSettingsTab` lives inside bootstrap.js's page-wide
// IIFE and cannot be eval'd alone. Its `security` branch is reproduced here --
// and section 0 DERIVES that branch from bootstrap.js's own source and fails if
// the shipping branch stops matching, so the reproduction cannot silently drift
// from the seam it stands in for.
//
// VISIBILITY IS MODELLED, NOT ASSUMED. `getBoundingClientRect` walks ancestors
// and returns a zero-height box when any of them is `display: none` -- which is
// exactly what the smoke measured (`target row rect: {top: 0, bottom: 0}` while
// the Advanced group sat collapsed). An implementation that opens the tab but
// never expands the group therefore FAILS section 2, as it should.
//
// Run: node tests/sprint_epic_e2/test_e2_s2a_r1_notice_reaches_the_user.js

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
// DOM shim -- createElement-only, plus a controllable clock and a layout model
// ---------------------------------------------------------------------------

const _byId = Object.create(null);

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
        },
        get className() { return Array.from(this._classes).join(' '); },
        classList: {
            add(...cs) { cs.forEach((c) => el._classes.add(c)); },
            remove(...cs) { cs.forEach((c) => el._classes.delete(c)); },
            contains(c) { return el._classes.has(c); },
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
        set innerHTML(v) { this.childNodes = []; this.children = []; },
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
        // is display:none -- the browser rule the smoke's measurement exposed.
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
// Real timers, because the notice's lifetime IS the thing under test: a shim
// that fires every setTimeout immediately (the idiom in the sibling files)
// would dismiss every card at mount and make section 3 unable to fail.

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

// Advance the clock, firing every timer whose deadline has passed, in order.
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

// Drain microtasks AND let short timers fire -- the shape `await open()` plus a
// bounded poll actually runs in. The step is deliberately larger than zero: the
// row-reveal poll is a real timer, and a settle that only drained microtasks
// would freeze it forever and report "the row was never revealed" about a
// component that was still waiting to look.
const SETTLE_STEP_MS = 50;
async function settle(rounds = 40) {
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
    dispatchUser(ev) {
        (_docListeners[ev] || []).slice().forEach((fn) => fn({ type: ev }));
    },
    get _userEventNames() { return Object.keys(_docListeners); },
};
global.window = { addEventListener() {}, removeEventListener() {} };

// ---------------------------------------------------------------------------
// The server the Security tab talks to
// ---------------------------------------------------------------------------

const ANCHOR = 'commands_or_code';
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

global.fetch = async (url, opts) => {
    if (String(url).indexOf('a3-config') !== -1 && (!opts || !opts.method || opts.method === 'GET')) {
        return { ok: true, status: 200, json: async () => A3_STATE };
    }
    return { ok: true, status: 200, json: async () => ({}) };
};

// ---------------------------------------------------------------------------
// Section 0 -- load the shipping components; derive the one seam we reproduce
// ---------------------------------------------------------------------------

console.log('\n-- 0. the shipping components load, and the reproduced seam matches --');

const PROJECT_ROOT = path.join(__dirname, '..', '..');
const P = (...bits) => path.join(PROJECT_ROOT, ...bits);

const modalSrc = fs.readFileSync(P('js', 'components', 'settings-modal.js'), 'utf-8');
const tabSrc = fs.readFileSync(P('js', 'components', 'settings-tabs', 'security-tab.js'), 'utf-8');
const warnSrc = fs.readFileSync(P('js', 'components', 'settings-tabs', 'security-warning-modal.js'), 'utf-8');
const noticeSrc = fs.readFileSync(P('js', 'components', 'safety-notice.js'), 'utf-8');
const bootstrapSrc = fs.readFileSync(P('js', 'bootstrap.js'), 'utf-8');

// bootstrap.js's `security` branch, read rather than remembered. If the shipping
// seam stops calling `window.renderSecurityTab()`, the reproduction below is
// standing in for something that no longer exists and this test says so.
const SEAM = bootstrapSrc.match(
    /activeSettingsTab === 'security'\)\s*\{([\s\S]*?)\n {12}\}/,
);
// STRENGTHENED at e2-s2a-R2: the branch must RETURN the render promise, not
// merely call it. Discarding it there is what made the deep-link work once per
// page-load and land nowhere afterwards -- the reveal ran before the paint it
// was waiting on. The reproduction below mirrors the return for the same reason.
assert(!!SEAM && /return\s+window\.renderSecurityTab\(\)/.test(SEAM[1]),
    "0.1 bootstrap.js's security branch RETURNS window.renderSecurityTab()");

// `export class X` -> `global.X = class X`: the file is an ES module, node's eval
// is not, and a bare `class` declaration inside eval does not escape its own scope.
eval(modalSrc.replace(/^\s*export\s+class\s+(\w+)\s/m, 'global.$1 = class $1 '));
eval(warnSrc);
eval(tabSrc);

// The reproduced seam + the globals settings-modal.js closes over. bootstrap.js
// declares all four in its page-wide IIFE; `loadCustomizations` assigns to three
// of them bare, so they have to exist before the modal is driven.
let activeSettingsTab = 'models';
global.customizations = null;
global.customizationsVersion = 1;
global.customizationsStoragePath = '';
async function renderActiveSettingsTab() {
    if (activeSettingsTab === 'security') {
        if (global.window.renderSecurityTab) return global.window.renderSecurityTab();
    }
}
global.window.renderSettingsUI = function () {};

assert(typeof SettingsModal === 'function', '0.2 the shipping SettingsModal class is loaded');
assert(typeof global.window.renderSecurityTab === 'function',
    '0.3 the shipping renderSecurityTab is loaded');

// The dead symbol the component used to call. Asserted ABSENT, because that is
// the real page's state and the whole point: the fix must work without it.
assert(typeof global.window.openSettingsTab === 'undefined',
    '0.4 window.openSettingsTab is still defined nowhere -- the fix may not depend on it');

eval(noticeSrc);
assert(!!global.window.SafetyNotice, '0.5 SafetyNotice is loaded');

// ---------------------------------------------------------------------------
// The page skeleton index.html supplies
// ---------------------------------------------------------------------------

function buildPage() {
    // Let the component drop its own bookkeeping before the DOM under it goes.
    if (global.window.SafetyNotice) global.window.SafetyNotice.clear();
    for (const k of Object.keys(_byId)) delete _byId[k];
    global.document.body = makeElement('body');
    _now = 0;
    _timers.clear();
    // `_docListeners` is deliberately NOT cleared. The component binds its
    // activity listeners to `document` ONCE per page load, and this shim's
    // `document` is the page -- wiping them here would silently un-bind a
    // listener the component will never re-attach, and section 5.4 would then
    // be measuring the harness rather than the notice.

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

    // The stream container the finalize pass rebuilds (section 3.2).
    const history = makeElement('div');
    history.setAttribute('id', 'chat-history');
    global.document.body.appendChild(history);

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

const FLOOR_NOTICE = {
    feature_id: 'secret_path',
    feature_name: 'Secrets and credential files',
    toggleable: false,
    settings_anchor: '',
    summary: 'A credential file was the target, so the action was refused.',
    floor_text: 'Credential files are refused outright, in every mode. There is no switch for this one.',
    session_id: 's1',
};

function liveCards() {
    return global.document.querySelectorAll('[data-safety-notice]');
}

// ===========================================================================
// DEFECT A -- one click opens Settings AT the control
// ===========================================================================

async function sectionDeepLink() {
    console.log('\n-- 1. the deep-link opens the Settings modal on the Security tab --');

    buildPage();
    const card = global.window.SafetyNotice.show(TOGGLEABLE_NOTICE);
    assert(!!card, '1.0 a toggleable notice mounts');

    const link = global.document.querySelector('.safety-notice-link');
    assert(!!link, '1.1 the toggleable notice renders its deep-link');

    // The realistic case the smoke measured: Settings CLOSED, notice mid-chat.
    assert(global.document.getElementById('settings-modal')._classes.has('hidden'),
        '1.2 precondition -- the Settings modal starts closed');

    link.click();
    await settle();

    assert(!global.document.getElementById('settings-modal')._classes.has('hidden'),
        '1.3 after ONE click the Settings modal is OPEN');
    assert(activeSettingsTab === 'security',
        `1.4 after ONE click the active tab is Security (got ${activeSettingsTab})`);

    console.log('\n-- 2. the anchored row is reached, revealed and marked --');

    const row = global.document.querySelector(`[data-security-class-row="${ANCHOR}"]`);
    assert(!!row, '2.1 the anchored row is rendered');
    if (row) {
        const rect = row.getBoundingClientRect();
        assert(rect.height > 0,
            `2.2 the anchored row is VISIBLE -- non-zero height (got ${rect.height})`);
        assert(row.scrolledIntoView > 0, '2.3 the anchored row was scrolled into view');
        assert(row._classes.has('safety-notice-target'),
            '2.4 the anchored row carries the transient mark');
    }

    const group = global.document.querySelector('[data-security-advanced-group]');
    assert(!!group && group.style.display !== 'none',
        '2.5 the collapsed Advanced group was expanded');
    const opener = global.document.querySelector('[data-security-advanced-toggle]');
    assert(!!opener && opener.getAttribute('aria-expanded') === 'true',
        '2.6 the expansion went through the tab\'s own toggle -- aria-expanded is true');

    // The mark is transient by design; it must clear itself.
    advance(4000);
    assert(!!row && !row._classes.has('safety-notice-target'),
        '2.7 the mark clears itself after its window');

    console.log('\n-- 2b. the FLOOR case still offers no pointer (census E4) --');

    buildPage();
    global.window.SafetyNotice.show(FLOOR_NOTICE);
    assert(!global.document.querySelector('.safety-notice-link'),
        '2.8 a hard-floor notice renders NO deep-link');
    assert(!!global.document.querySelector('.safety-notice-floor'),
        '2.9 a hard-floor notice renders its no-switch sentence');
}

// ===========================================================================
// DEFECT B -- the note outlives the turn it explains
// ===========================================================================

const RETIRED_AUTO_DISMISS_MS = 12000;   // what shipped, and what the smoke outran

async function sectionLifetime() {
    console.log('\n-- 3. the notice persists until the user acts --');

    buildPage();
    global.window.SafetyNotice.show(FLOOR_NOTICE);
    await settle();
    assert(liveCards().length === 1, '3.0 the notice is mounted');

    // The smoke's own numbers: mount at t=26.6s, stream end at t=39.3s. The card
    // died at 12.5s. A minute is a modest turn and must not touch it.
    advance(RETIRED_AUTO_DISMISS_MS + 1000);
    assert(liveCards().length === 1,
        '3.1 still mounted past the RETIRED 12s auto-dismiss');
    advance(60000);
    assert(liveCards().length === 1,
        '3.2 still mounted a full minute later -- an ordinary turn cannot outlive it');

    // The finalize rebuild: #chat-history is replaced wholesale. The host lives on
    // body precisely so this cannot reach it.
    global.document.getElementById('chat-history').innerHTML = '<div>rebuilt</div>';
    assert(liveCards().length === 1, '3.3 a stream-finalize rebuild of #chat-history leaves it mounted');

    console.log('\n-- 4. the NEXT turn does not dismiss it (the load-bearing rider) --');

    // A new turn is user activity followed by a long stream. Neither is a dismissal.
    global.document.dispatchUser('keydown');     // the user types the next message
    global.document.dispatchUser('pointerdown'); // and clicks send
    advance(45000);                              // the whole next turn streams
    global.document.getElementById('chat-history').innerHTML = '<div>turn 2</div>';
    assert(liveCards().length === 1,
        '4.1 a new turn started AND completed -- the notice is STILL mounted');

    console.log('\n-- 5. dismissal is an explicit act, or a long idle --');

    const closeBtn = global.document.querySelector('.safety-notice-dismiss');
    assert(!!closeBtn, '5.0 the dismiss control exists');
    closeBtn.click();
    advance(1000);                               // the leave transition
    assert(liveCards().length === 0, '5.1 the close control dismisses it');

    // The idle path, measured in minutes.
    buildPage();
    global.window.SafetyNotice.show(FLOOR_NOTICE);
    await settle();
    advance(120000);                             // two minutes, untouched
    assert(liveCards().length === 1, '5.2 two idle minutes are NOT a long idle');
    advance(10 * 60 * 1000);                     // ten more
    assert(liveCards().length === 0, '5.3 a long idle eventually clears it');

    // ...and activity is what makes the idle an IDLE rather than a timer. A user
    // who is still working keeps the explanation.
    buildPage();
    global.window.SafetyNotice.show(FLOOR_NOTICE);
    await settle();
    for (let i = 0; i < 10; i += 1) {
        advance(120000);
        global.document.dispatchUser('pointerdown');
    }
    assert(liveCards().length === 1,
        '5.4 twenty minutes of an ACTIVE user does not dismiss it');
}

// ===========================================================================
// 6 -- the two disproved mechanisms stay retired
// ===========================================================================

function sectionRetired() {
    console.log('\n-- 6. the disproved mechanisms stay retired --');

    // Matched on the CALL, in CODE, not on the mention: both names appear in the
    // file's comments precisely so a later reader learns why they are retired,
    // and a matcher that banned the words would ban the explanation with them.
    const code = noticeSrc.replace(/^\s*\/\/.*$/gm, '');
    assert(!/window\.openSettingsTab\s*\(/.test(code),
        '6.1 safety-notice.js no longer CALLS the undefined window.openSettingsTab');
    assert(!/window\.renderSecurityTab\s*\(/.test(code),
        '6.2 safety-notice.js no longer CALLS renderSecurityTab as its opener '
        + '-- the smoke measured it painting rows into a modal it never opened');
    assert(!/AUTO_DISMISS_MS/.test(code),
        '6.3 the 12s auto-dismiss constant is gone');
}

// ===========================================================================

(async function main() {
    await sectionDeepLink();
    await sectionLifetime();
    sectionRetired();

    console.log(`\n${_passed} passed, ${_failed} failed`);
    process.exit(_failed === 0 ? 0 : 1);
}());
