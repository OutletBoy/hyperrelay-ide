// tests/sprint_epic_e2/test_security_tab.js
//
// e2-s1 Task 5 -- the Security tab + the rider-13 warning gate.
//
// WHAT THIS FILE IS ACTUALLY GUARDING. Three of these tests exist because the
// alternative ships a defect that LOOKS fine in a screenshot:
//
//   * THE ROWS ARE SERVER-GENERATED. A tab that inventories the review classes
//     client-side renders identically today and silently omits tomorrow's class.
//     Group 3 feeds a payload containing a class this file has never heard of and
//     requires it on screen -- the same auto-join proof the Python side pins, taken
//     all the way to the DOM.
//
//   * THE LOCKED ROWS HAVE NO SWITCH AT ALL. Not a disabled checkbox -- a disabled
//     checkbox still reads as "a control that happens to be unavailable", which
//     invites a click and then teaches the user that the page lies. Group 5 asserts
//     the absence of the input, not its disabled state.
//
//   * A CANCELLED WARNING CHANGES NOTHING, INCLUDING THE SWITCH. The failure mode is
//     a checkbox that visually flips off while the server still has the class ON --
//     the user then believes a protection is off when it is not, which is worse than
//     either state honestly shown. Group 4 checks the POST count AND the checkbox.
//
// Plus the census E5 rail (the skip note is user-only) and the sec-9 line ceiling.
//
// Run: node tests/sprint_epic_e2/test_security_tab.js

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
// DOM shim (createElement-only; both components build every node)
// ---------------------------------------------------------------------------

const _byId = Object.create(null);
let _structuralInnerHTML = 0;
let _focusedEl = null;

function textNode(data) {
    return {
        nodeType: 3, data: String(data), parentNode: null,
        get textContent() { return this.data; },
    };
}

function makeElement(tag) {
    return {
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
        _attributes: {},
        _classes: new Set(),
        _listeners: {},
        set className(v) {
            this._classes = new Set(String(v).split(/\s+/).filter(Boolean));
            this._attributes.class = String(v);
        },
        get className() { return Array.from(this._classes).join(' '); },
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
            this.childNodes = []; this.children = [];
        },
        get innerHTML() { return ''; },
        querySelector(sel) { return _select(this, sel, false); },
        querySelectorAll(sel) { return _select(this, sel, true); },
        addEventListener(ev, fn) { (this._listeners[ev] = this._listeners[ev] || []).push(fn); },
        removeEventListener(ev, fn) {
            if (this._listeners[ev]) this._listeners[ev] = this._listeners[ev].filter((f) => f !== fn);
        },
        focus() { _focusedEl = this; },
        dispatch(ev, data) {
            (this._listeners[ev] || []).slice().forEach((fn) => fn(Object.assign(
                { type: ev, target: this, preventDefault() {}, stopPropagation() {} },
                data || {},
            )));
        },
    };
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
        (_docListeners.keydown || []).slice().forEach((fn) => fn({
            key, preventDefault() {}, stopPropagation() {}, shiftKey: false,
        }));
    },
};
global.window = {};
global.setTimeout = (fn) => { fn(); return 0; };
global.clearTimeout = () => {};
global.setInterval = () => 0;
global.clearInterval = () => {};
global.console = console;

// A payload that deliberately includes a class this test file has never heard of --
// the DOM-level auto-join proof.
//
// R4: the payload rows are toggle GROUPS. ``GROUP_MARKER`` is the multi-member case,
// carried here because it is the whole point of the round: one switch, four markers,
// and a denylist write that has to be their UNION. A fixture with only groups-of-one
// would render identically today and prove nothing about the merge.
const FUTURE_MARKER = 'future_review_dimension';
const GROUP_ID = 'commands_or_code';
const GROUP_MARKERS = ['spawn_argv', 'opaque_source_bash', 'opaque_source_repl'];
function makeState(overrides) {
    return Object.assign({
        enabled: true,
        sensitivity: 'standard',
        disabled_classes: [],
        advanced_group_intro: 'INTRO-FROM-SERVER',
        sub_toggle_footnote: 'FOOTNOTE-FROM-SERVER',
        liability_disclaimer: 'DISCLAIMER-FROM-SERVER',
        review_classes: [
            {
                group_id: GROUP_ID, markers: GROUP_MARKERS.slice(),
                label: 'Runs commands or code', description: 'desc-group',
                toggleable: true, enabled: true, mixed: false,
                why_you_might: 'WHY-GROUP', dangers: 'DANGER-GROUP',
                what_you_lose: 'LOSE-GROUP', consequence: '',
            },
            {
                group_id: 'delete_effect', markers: ['delete_effect'],
                label: 'Deletes', description: 'desc-delete',
                toggleable: true, enabled: true, mixed: false,
                why_you_might: 'WHY-DELETE', dangers: 'DANGER-DELETE',
                what_you_lose: 'LOSE-DELETE', consequence: '',
            },
            {
                group_id: FUTURE_MARKER, markers: [FUTURE_MARKER],
                label: 'A dimension from the future',
                description: 'desc-future', toggleable: true, enabled: true,
                mixed: false,
                why_you_might: 'WHY-FUTURE', dangers: 'DANGER-FUTURE',
                what_you_lose: 'LOSE-FUTURE', consequence: 'CONSEQUENCE-FROM-SERVER',
            },
            {
                group_id: 'failclosed', markers: ['failclosed'],
                label: 'Unreadable actions always get review',
                description: 'desc-failclosed', toggleable: false, enabled: false,
                mixed: false,
                why_you_might: '', dangers: '', what_you_lose: '', consequence: '',
            },
        ],
    }, overrides || {});
}

let _posts = [];
let _state = makeState();
let _postStatus = 200;
let _postThrows = false;
let _postBody = {};
global.fetch = async (url, opts) => {
    const method = (opts && opts.method) || 'GET';
    if (method === 'POST') {
        _posts.push({ url: String(url), body: JSON.parse((opts && opts.body) || '{}') });
        // A transport failure -- DNS, offline, the server gone. postConfig's catch
        // turns this into {status: 0}, which is the second silent-failure path.
        if (_postThrows && String(url).indexOf('a3-config') !== -1) {
            throw new Error('network down');
        }
        return { ok: _postStatus === 200, status: _postStatus, json: async () => _postBody };
    }
    return { ok: true, status: 200, json: async () => _state };
};

// ---------------------------------------------------------------------------
// Load both components
// ---------------------------------------------------------------------------

const PROJECT_ROOT = path.join(__dirname, '..', '..');
const TAB_PATH = path.join(PROJECT_ROOT, 'js', 'components', 'settings-tabs', 'security-tab.js');
const MODAL_PATH = path.join(PROJECT_ROOT, 'js', 'components', 'settings-tabs', 'security-warning-modal.js');
const tabSrc = fs.readFileSync(TAB_PATH, 'utf-8');
const modalSrc = fs.readFileSync(MODAL_PATH, 'utf-8');
// window.hrSaveRefusalOf (permsafe-B R2): index.html loads it before the tab.
eval(fs.readFileSync(path.join(PROJECT_ROOT, 'js', 'utils', 'save-refusal.js'), 'utf-8'));
eval(modalSrc);
eval(tabSrc);

// The DECLARED assist inventory, lifted out of the component's own array literal
// rather than hand-copied here. ASSIST_ROWS lives inside the component's IIFE and
// is not reachable after eval, so it is parsed out of the source and evaluated --
// which keeps every body string EXACT (two of them are built by concatenation) and
// keeps the set SIZED BY THE SOURCE. A sixth row added there joins the checks in
// section 6 automatically; a hand-list would silently keep covering five (ADR-072).
const ASSIST_SPEC = (function () {
    const m = tabSrc.match(/var ASSIST_ROWS = (\[[\s\S]*?\n {4}\]);/);
    if (!m) throw new Error('ASSIST_ROWS literal not found in security-tab.js -- the '
        + 'assist-body pins below cannot be derived, which is a FAILURE, not a skip');
    return eval(m[1]);
}());

assert(typeof global.window.SecurityTab === 'function', '0.1 SecurityTab is reachable');
assert(!!global.window.SecurityWarningModal, '0.2 SecurityWarningModal is reachable');
assert(typeof global.window.renderSecurityTab === 'function',
    '0.3 renderSecurityTab is exposed (the branch bootstrap.js dispatches to)');

function freshMount() {
    _posts = [];
    _postStatus = 200;
    _postThrows = false;
    _structuralInnerHTML = 0;
    const mount = makeElement('div');
    mount.setAttribute('id', 'settings-tab-content');
    return mount;
}

async function run() {
    // -----------------------------------------------------------------
    // 1 -- the tab paints, and reports a human is here
    // -----------------------------------------------------------------
    let mount = freshMount();
    await new global.window.SecurityTab().render(mount);

    assert(_posts.some((p) => p.url.indexOf('/security-interaction') !== -1),
        '1.1 rendering the tab reports a human interaction (rider 15(b))');
    assert(_structuralInnerHTML === 0, '1.2 no structural innerHTML (sec-9)');
    assert(!!document.getElementById('a3-overseer-mount'),
        '1.3 the relocated A3 widget has its mount point on this tab');
    assert(!!document.getElementById('security-lockdown-slot'),
        '1.4 the lockdown slot is anchored for s4');

    // -----------------------------------------------------------------
    // 2 -- the Advanced group is collapsed by default and announces itself
    // -----------------------------------------------------------------
    const disclosure = mount.querySelector('[data-security-advanced-toggle]');
    const group = mount.querySelector('[data-security-advanced-group]');
    assert(!!disclosure && !!group, '2.1 the Advanced group exists');
    assert(group.style.display === 'none', '2.2 it is COLLAPSED by default');
    assert(disclosure.getAttribute('aria-expanded') === 'false',
        '2.3 the disclosure reports its collapsed state to assistive tech');
    assert(disclosure.getAttribute('aria-controls') === 'security-advanced-group',
        '2.4 the disclosure points at what it controls');
    disclosure.dispatch('click');
    assert(group.style.display !== 'none' && disclosure.getAttribute('aria-expanded') === 'true',
        '2.5 clicking expands it and updates aria-expanded');

    // -----------------------------------------------------------------
    // 3 -- the rows are SERVER-GENERATED (the DOM-level auto-join proof)
    // -----------------------------------------------------------------
    assert(!!mount.querySelector(`[data-security-class-row=${FUTURE_MARKER}]`),
        '3.1 a review class this file never heard of still renders');
    assert(!!mount.querySelector(`[data-security-class-toggle=${FUTURE_MARKER}]`),
        '3.2 ... and it arrives with its own switch (a new class is never dark)');
    const deleteToggle = mount.querySelector('[data-security-class-toggle=delete_effect]');
    assert(!!deleteToggle && deleteToggle.checked === true,
        '3.3 an enabled class shows as ON');
    // R3 re-oracle: the labels are now REASONS ("Starts a program"), so the old
    // "Review <label>" template read "Review Starts a program". The aria name has to
    // survive the same grammar the visible label does.
    assert(deleteToggle.getAttribute('aria-label') === 'Review reason: Deletes',
        '3.4 every switch carries an aria-label naming the REASON it governs');

    // -----------------------------------------------------------------
    // 4 -- switching a class OFF runs the three-part gate
    // -----------------------------------------------------------------
    deleteToggle.checked = false;
    deleteToggle.dispatch('change');
    const modal = document.body.querySelector('[role=dialog]');
    assert(!!modal, '4.1 switching a class off opens the warning gate');
    assert(_posts.filter((p) => p.url.indexOf('a3-config') !== -1).length === 0,
        '4.2 nothing is written before the user confirms');

    const bodyText = modal.querySelector('[data-sec-warn-body]').textContent;
    assert(bodyText.indexOf('Why you might') !== -1
        && bodyText.indexOf('The dangers') !== -1
        && bodyText.indexOf('What you lose') !== -1,
        '4.3 all three rider-13 sections are present, in their required order');
    assert(bodyText.indexOf('WHY-DELETE') !== -1 && bodyText.indexOf('DANGER-DELETE') !== -1
        && bodyText.indexOf('LOSE-DELETE') !== -1,
        '4.4 the copy is the CLASS-SCOPED text from the server, not a generic blurb');
    assert(modal.querySelector('[data-sec-warn-footnote]').textContent === 'FOOTNOTE-FROM-SERVER',
        '4.5 the cross-class footnote is served, not duplicated in the frontend');
    assert(modal.querySelector('[data-sec-warn-disclaimer]').textContent === 'DISCLAIMER-FROM-SERVER',
        '4.6 the liability disclaimer is present (rider 13)');
    assert(!modal.querySelector('input[type=text]'),
        '4.7 NO typed word (design R-4: the typed phrase stays master-disable-only)');
    assert(document.activeElement === modal.querySelector('[data-sec-warn-action=cancel]'),
        '4.8 "Keep it on" holds focus -- the safe answer is the one Enter reaches');

    // Cancel: nothing written, AND the switch goes back
    document.dispatchKey('Escape');
    assert(_posts.filter((p) => p.url.indexOf('a3-config') !== -1).length === 0,
        '4.9 cancelling writes nothing');
    assert(deleteToggle.checked === true,
        '4.10 cancelling restores the switch -- it must never show OFF while the '
        + 'server still has the class ON');

    // Confirm: the denylist is posted with the class added
    deleteToggle.checked = false;
    deleteToggle.dispatch('change');
    document.body.querySelector('[data-sec-warn-action=confirm]').dispatch('click');
    // e2-s1 R2: the commit path now reports presence and WAITS for that report before
    // posting (security-tab.js _commit), so the write lands a microtask later than it
    // used to. The other confirm sites below already ticked; this one asserted the POST
    // synchronously. Timing only -- every assertion below is unchanged.
    await new Promise((r) => process.nextTick(r));
    const configPosts = _posts.filter((p) => p.url.indexOf('a3-config') !== -1);
    assert(configPosts.length === 1, '4.11 confirming writes exactly once');
    assert(JSON.stringify(configPosts[0].body.disabled_classes) === '["delete_effect"]',
        '4.12 the POST carries the DENYLIST with the class added');

    // -----------------------------------------------------------------
    // 5 -- locked rows: no switch at all, and they say so
    // -----------------------------------------------------------------
    mount = freshMount();
    await new global.window.SecurityTab().render(mount);
    mount.querySelector('[data-security-advanced-toggle]').dispatch('click');

    const locked = mount.querySelectorAll('[data-security-locked-row]');
    assert(locked.length >= 3,
        '5.1 BOTH hard-floor rows plus the fail-closed line render as locked');
    locked.forEach((row, i) => {
        assert(row.querySelectorAll('input').length === 0,
            `5.2.${i} locked row ${i} carries NO input -- not even a disabled one`);
    });
    assert(!mount.querySelector('[data-security-class-toggle=failclosed]'),
        '5.3 the non-toggleable class gets no switch');
    const lockedText = locked.map((r) => r.textContent).join(' ');
    assert(lockedText.indexOf('Always on') !== -1,
        '5.4 locked rows are labelled, not merely styled (colour is never the only signal)');

    // -----------------------------------------------------------------
    // 6 -- assists render honestly rather than writing nowhere
    // -----------------------------------------------------------------
    const assists = mount.querySelectorAll('[data-security-assist-row]');
    assert(assists.length === 5, '6.1 the full rider-13 assist inventory is listed');
    assists.forEach((row, i) => {
        assert(row.querySelector('input').disabled === true,
            `6.2.${i} assist ${i} is not clickable while its enforcement is unshipped`);
    });
    // R4b re-oracle, and the direction matters. The old note read "Arrives with the
    // enforcement slice -- there is nothing to switch yet" under a heading of
    // protections, and its aria-label said "(not yet available)". All five of these
    // protections are SHIPPED AND RUNNING; only their switches are unbuilt. An
    // underclaim on a safety surface passes every overclaim gate by construction --
    // it is trivially true against the code -- so it is pinned here in its own right.
    assert(assists[0].textContent.indexOf('Running now.') !== -1
        && assists[0].textContent.indexOf('switch has not been built yet') !== -1,
        '6.3 ... and names the unshipped SWITCH, never the shipped protection');
    assert(assists[0].textContent.indexOf('not yet available') === -1
        && assists[0].textContent.indexOf('nothing to switch yet') === -1,
        '6.4 ... and no longer tells the user a running protection is absent');
    assists.forEach((row, i) => {
        const aria = row.querySelector('input').getAttribute('aria-label');
        assert(aria.indexOf('(on, no switch yet)') !== -1
            && aria.indexOf('not yet available') === -1,
            `6.5.${i} assist ${i}'s accessible name says the protection is ON`);
    });

    // -----------------------------------------------------------------
    // 6.6-6.8 -- R1 (Spec NEEDS_REVISION): the assist BODY strings, pinned
    //
    // THE DEFECT THIS CLOSES. 6.3/6.4/6.5 were cited as pinning the assist-row
    // copy. None of them pins a single BODY string. security-tab.js renders
    // `assist.body` into its OWN <div>, separate from the "Running now. Its switch
    // has not been built yet." wrapper beneath it -- so 6.3's
    // indexOf('Running now.') passes whatever the body says, including nothing.
    // The one sentence on this surface that describes WHAT EACH PROTECTION DOES
    // was the one sentence no test could see.
    // -----------------------------------------------------------------
    assert(ASSIST_SPEC.length >= 5 && assists.length === ASSIST_SPEC.length,
        `6.6 every DECLARED assist row reaches the DOM (${ASSIST_SPEC.length} declared, `
        + `${assists.length} rendered) -- this parity is what makes 6.7 cover the whole `
        + 'set instead of the first five of six');
    ASSIST_SPEC.forEach((spec, i) => {
        const row = assists[i];
        const exact = row.querySelectorAll('div').filter(
            (d) => d.textContent === spec.body);
        assert(exact.length === 1,
            `6.7.${i} assist ${i} ("${spec.label}") renders its declared body VERBATIM `
            + 'in a node of its own -- a body that is dropped, truncated or swapped for '
            + 'the label is invisible to every other check on this row, because they '
            + 'all read the wrapper text instead');
    });

    // 6.8 -- the ONE row with a known future falsehood, pinned literally and BY
    // NAME. Selected by its source module, never by index, so a reordering of the
    // array cannot quietly move the pin onto a different sentence.
    const REACH_ROW = ASSIST_SPEC.filter((r) => r.source === 'reach.py')[0];
    assert(!!REACH_ROW && REACH_ROW.body
        === 'Asks before the assistant touches anything outside your project folder.',
        '6.8 the reach row\'s body is pinned LITERALLY because it is the one sentence '
        + 'in this inventory that a shipped knob makes FALSE: under '
        + '`out_of_workspace_write_block` the assistant does not ASK about an '
        + 'out-of-workspace write, it REFUSES it (permission_engine BLOCK, notice_id '
        + '"out_of_workspace_write_block"). Row 0 ("Limits which sites the assistant '
        + 'may fetch pages from.") uses a mechanism-neutral verb and stays true under '
        + 'every egress posture -- which is exactly why this row, and only this row, '
        + 'is called out. If you are here because this assertion reddened: the slice '
        + 'surfacing that switch must REWRITE this sentence (and this pin) rather '
        + 'than ship a surface that tells the user it asks when it refuses.');

    // -----------------------------------------------------------------
    // 7 -- census E5: the skip note is USER-side only
    // -----------------------------------------------------------------
    mount = freshMount();
    _state = makeState({
        disabled_classes: ['delete_effect'],
        review_classes: makeState().review_classes.map((r) => (
            r.group_id === 'delete_effect' ? Object.assign({}, r, { enabled: false }) : r
        )),
    });
    await new global.window.SecurityTab().render(mount);
    mount.querySelector('[data-security-advanced-toggle]').dispatch('click');
    const offRow = mount.querySelector('[data-security-class-row=delete_effect]');
    // R3 re-oracle: same property (the note is scoped to what the gate delivers, not
    // "this is not reviewed"), restated in the REASON model. The R1 wording asked the
    // reader to hold a set-membership rule at the moment they are reading one row.
    assert(offRow.textContent.indexOf('no longer counts as a reason for review') !== -1,
        '7.1 a switched-off row shows the skip note IN THE UI, scoped to what the '
        + 'gate actually delivers -- one reason removed, not one kind unreviewed');
    assert(tabSrc.indexOf('tool_result') === -1 && tabSrc.indexOf('conversation') === -1,
        '7.2 the skip note lives only here -- this component writes nothing into '
        + 'conversation history or a tool result (census E5 / rail R3)');
    _state = makeState();

    // -----------------------------------------------------------------
    // 8 -- a STAGED write does not fake success
    // -----------------------------------------------------------------
    mount = freshMount();
    await new global.window.SecurityTab().render(mount);
    mount.querySelector('[data-security-advanced-toggle]').dispatch('click');
    _postStatus = 202;
    const t = mount.querySelector('[data-security-class-toggle=delete_effect]');
    t.checked = false;
    t.dispatch('change');
    document.body.querySelector('[data-sec-warn-action=confirm]').dispatch('click');
    await new Promise((r) => process.nextTick(r));
    assert(t.checked === true,
        '8.1 a STAGED (202) write leaves the switch ON -- the change has not applied, '
        + 'so the control must not pretend it has');

    // -----------------------------------------------------------------
    // 10 -- R3: the COMPUTED CONSEQUENCE LINE, and where it now lives
    //
    // R1 put a static dependency sentence on the ROW. R3 retires it and computes the
    // answer instead -- which of this action's OTHER reasons are still on RIGHT NOW,
    // joined against the live denylist server-side -- and lands it at the moment of
    // consequence: inside the confirmation modal, under the three sections and above
    // the footnote. The row is where you BROWSE; the modal is where you COMMIT, and a
    // current-state warning is worth most at the second one.
    //
    // Both directions are pinned, because the failure modes are opposite: a row that
    // still carries the retired sentence states the same fact twice (and the two
    // drift), and a modal that omits the computed one loses the only current-state
    // warning on the surface.
    // -----------------------------------------------------------------
    mount = freshMount();
    await new global.window.SecurityTab().render(mount);
    mount.querySelector('[data-security-advanced-toggle]').dispatch('click');

    const futureRow = mount.querySelector(`[data-security-class-row=${FUTURE_MARKER}]`);
    assert(futureRow.textContent.indexOf('CONSEQUENCE-FROM-SERVER') === -1,
        '10.1 the RETIRED per-row dependency sentence is gone from the row -- one '
        + 'fact stated in two places is one fact that drifts');
    assert(!mount.querySelector('[data-security-class-dependency]'),
        '10.2 ... and its element with it');

    const depToggle = mount.querySelector(`[data-security-class-toggle=${FUTURE_MARKER}]`);
    depToggle.checked = false;
    depToggle.dispatch('change');
    let warnBody = document.body.querySelector('[data-sec-warn-body]');
    const consequence = warnBody.querySelector('[data-sec-warn-consequence]');
    assert(!!consequence && consequence.textContent === 'CONSEQUENCE-FROM-SERVER',
        '10.3 the modal renders the server-COMPUTED consequence line verbatim');
    assert(warnBody.textContent.indexOf('LOSE-FUTURE') !== -1,
        '10.4 ... alongside the class-scoped "what you lose" text, not instead of it');
    const kids = warnBody.children;
    assert(kids.indexOf(consequence) < kids.indexOf(
        warnBody.querySelector('[data-sec-warn-footnote]')),
        '10.5 ... and it sits ABOVE the cross-class footnote (the specific, '
        + 'current-state answer before the general rule)');
    document.dispatchKey('Escape');

    // Silence is a state, not an omission: a row the matrix gave no companions must
    // open a modal with NO box at all rather than an empty one.
    const plainToggle = mount.querySelector('[data-security-class-toggle=delete_effect]');
    plainToggle.checked = false;
    plainToggle.dispatch('change');
    assert(!document.body.querySelector('[data-sec-warn-consequence]'),
        '10.6 a row with no computed consequence paints no box -- silence beats a '
        + 'guess, and an empty box reads as a missing sentence');
    document.dispatchKey('Escape');

    // R4b re-oracle of the TOKENS, not of the property. The guard keys on the
    // consequence-line TEMPLATES rather than on the two-word fragment "still on",
    // because the ratified disclosure subtitle now legitimately contains that phrase
    // ("...reviewed while any of its reasons is still on"). A guard that reddens on
    // ratified copy is a guard that gets deleted; keyed on the templates it catches
    // the thing it was written for -- the tab composing a current-state claim only
    // the server can compute -- and nothing else.
    assert(tabSrc.indexOf('also count as') === -1
        && tabSrc.indexOf('usually also carry') === -1
        && tabSrc.indexOf('belongs to at least') === -1
        && tabSrc.indexOf('changes little on its own') === -1
        && tabSrc.indexOf('last reason still on') === -1,
        '10.7 the tab composes no consequence copy of its own (R-2: the server '
        + 'decides what the row says, and only the server can see the denylist)');

    // -----------------------------------------------------------------
    // 11 -- R1 item 2: a failed write is SURFACED, not silently reverted
    //
    // The revert was already right; the silence was not. An unexplained snap-back is
    // indistinguishable from a mis-click, and the sibling security-alert.js already
    // surfaces exactly this ("That did not go through...").
    // -----------------------------------------------------------------
    async function driveToggleOff(mnt) {
        const cb = mnt.querySelector('[data-security-class-toggle=delete_effect]');
        cb.checked = false;
        cb.dispatch('change');
        document.body.querySelector('[data-sec-warn-action=confirm]').dispatch('click');
        await new Promise((r) => process.nextTick(r));
        return cb;
    }

    mount = freshMount();
    await new global.window.SecurityTab().render(mount);
    mount.querySelector('[data-security-advanced-toggle]').dispatch('click');
    _postStatus = 500;
    let cb500 = await driveToggleOff(mount);
    let live = mount.querySelector('[data-security-live]');
    assert(!!live, '11.1 the tab has a status region for commit outcomes');
    assert(live.textContent.indexOf('did not go through') !== -1,
        '11.2 a 500 tells the user the change did NOT happen');
    assert(cb500.checked === true,
        '11.3 ... and the switch still reverts (the revert was never the bug)');

    mount = freshMount();
    await new global.window.SecurityTab().render(mount);
    mount.querySelector('[data-security-advanced-toggle]').dispatch('click');
    _postThrows = true;                       // postConfig's catch -> {status: 0}
    const cb0 = await driveToggleOff(mount);
    live = mount.querySelector('[data-security-live]');
    assert(live.textContent.indexOf('did not go through') !== -1,
        '11.4 a transport failure ({status:0}) is surfaced too -- the catch branch '
        + 'was the quieter half of the same silence');
    assert(cb0.checked === true, '11.5 ... and its switch reverts as well');

    // permsafe-B R2 (spec R2-4): a REFUSED save -- a command still running
    // changed the file -- says so in the server's own words, not the generic
    // line, and the switch still reverts.
    _postThrows = false;
    mount = freshMount();
    await new global.window.SecurityTab().render(mount);
    mount.querySelector('[data-security-advanced-toggle]').dispatch('click');
    const REFUSED = 'Not saved: a command that is still running changed a3_overseer.json, '
        + 'and HyperRelay put that change back. Wait for the command to finish, then save again.';
    _postStatus = 409;
    _postBody = { ok: false, error: REFUSED, message: REFUSED, reason: 'tampered_during_save' };
    const cb409 = await driveToggleOff(mount);
    live = mount.querySelector('[data-security-live]');
    assert(live.textContent.indexOf(REFUSED) !== -1,
        '11.8 a refused save shows the server\'s sentence (wait, then save again)');
    assert(cb409.checked === true, '11.9 ... and its switch reverts');
    _postBody = {};

    // 202 is unchanged: staged, not failed -- the alert takes it from here.
    mount = freshMount();
    await new global.window.SecurityTab().render(mount);
    mount.querySelector('[data-security-advanced-toggle]').dispatch('click');
    let alertCalls = 0;
    global.window.SecurityAlert = { checkNow() { alertCalls += 1; } };
    _postStatus = 202;
    const cb202 = await driveToggleOff(mount);
    live = mount.querySelector('[data-security-live]');
    assert(cb202.checked === true && alertCalls === 1,
        '11.6 a STAGED write still reverts the switch and wakes the alert');
    assert(live.textContent.indexOf('did not go through') === -1,
        '11.7 ... and is NOT reported as a failure -- staged is not failed');
    delete global.window.SecurityAlert;

    // -----------------------------------------------------------------
    // 12 -- R1 item 3: assistive tech hears the outcome
    // -----------------------------------------------------------------
    assert(live.getAttribute('role') === 'status'
        && live.getAttribute('aria-live') === 'polite',
        '12.1 the outcome region is a POLITE live region (sibling pattern: '
        + 'security-alert.js) -- toggle results were silent to screen readers');

    mount = freshMount();
    await new global.window.SecurityTab().render(mount);
    mount.querySelector('[data-security-advanced-toggle]').dispatch('click');
    const okCb = await driveToggleOff(mount);
    live = mount.querySelector('[data-security-live]');
    assert(okCb.checked === false, '12.2 an applied (200) write leaves the switch OFF');
    assert(live.textContent.indexOf('Deletes') !== -1,
        '12.3 ... and the change is announced by name, not left silent');

    // -----------------------------------------------------------------
    // 13 -- R3: the group intro, and the register the surface now speaks
    //
    // The intro is the string that repairs the mental model -- each switch is ONE
    // REASON, an action is reviewed while any reason is on, plainly safe commands were
    // never reviewed at all, and asks that come from your MODE survive all of it. It
    // is served, for the same no-drift reason as the footnote: the copy that drifts is
    // always the copy nobody is looking at.
    // -----------------------------------------------------------------
    mount = freshMount();
    await new global.window.SecurityTab().render(mount);

    const intro = mount.querySelector('[data-security-advanced-intro]');
    assert(!!intro && intro.textContent === 'INTRO-FROM-SERVER',
        '13.1 the group intro is rendered FROM THE PAYLOAD, verbatim');
    assert(tabSrc.indexOf('looks for reasons') === -1
        && tabSrc.indexOf('never reviewed to begin with') === -1,
        '13.2 ... and the tab carries no copy of its own to drift from');

    const advGroup = mount.querySelector('[data-security-advanced-group]');
    assert(advGroup.children.indexOf(intro) === 0,
        '13.3 the intro leads the group -- it frames the rows, so it cannot sit '
        + 'under them');

    // R4b: the phrase moved UP into the SECTION HEADER, where it fixes the grammar of
    // every label under it -- "What gets reviewed? Runs commands or code." was a noun
    // question answered by a verb phrase, and the cold read caught it because the
    // strings extract had omitted all section chrome. The disclosure title drops the
    // now-duplicated phrase; its teaching subtitle stays.
    const advSectionText = mount.querySelector(
        '[data-security-advanced-toggle]').parentNode.textContent;
    assert(advSectionText.indexOf('Reasons an action gets reviewed') !== -1,
        '13.4 the SECTION HEADER names REASONS, so the verb-first labels below it '
        + 'parse as list items rather than as wrong answers to a noun question');
    const disclosureText = mount.querySelector(
        '[data-security-advanced-toggle]').textContent;
    assert(disclosureText.indexOf('reasons an action gets reviewed') === -1,
        '13.4b ... and the disclosure title no longer repeats it 60 pixels down');
    assert(disclosureText.indexOf('Each switch is one reason') !== -1
        && disclosureText.indexOf('while any of its reasons is still on') !== -1,
        '13.5 ... while the subtitle still teaches the model in the collapsed state');

    // A payload with no intro paints no paragraph -- never a frontend fallback, which
    // is the drift this indirection exists to prevent.
    mount = freshMount();
    _state = makeState({ advanced_group_intro: '' });
    await new global.window.SecurityTab().render(mount);
    assert(!mount.querySelector('[data-security-advanced-intro]'),
        '13.6 an unserved intro renders NOTHING rather than a stale frontend copy');
    _state = makeState();

    // The modal's own R3 strings.
    mount = freshMount();
    await new global.window.SecurityTab().render(mount);
    mount.querySelector('[data-security-advanced-toggle]').dispatch('click');
    const titleToggle = mount.querySelector('[data-security-class-toggle=delete_effect]');
    titleToggle.checked = false;
    titleToggle.dispatch('change');
    // R4b: the label is QUOTED. One of the five labels is a clause ("HyperRelay can't
    // tell which files it touches"), and unquoted it stops the title being a sentence
    // at all. The computed consequence line quotes on the same rule, for the same
    // reason -- one quoting pattern, not two.
    assert(document.body.querySelector('#sec-warn-title').textContent
        === 'Switch off the reason "Deletes"?',
        '13.7 the modal title names -- and quotes -- the reason being switched off');
    assert(document.body.querySelector('[data-sec-warn-action=confirm]').textContent
        === 'Switch this reason off',
        '13.8 ... and the confirm button says what it does, in the same vocabulary');
    assert(document.body.querySelector('[data-sec-warn-action=cancel]').textContent
        === 'Keep this reason on',
        '13.9 ... and so does the safe answer -- a vague "Keep it on" beside a '
        + 'specific "Switch this reason off" makes the safer button the vaguer one');
    document.dispatchKey('Escape');

    // -----------------------------------------------------------------
    // 14 -- R4: ONE SWITCH, MANY MARKERS
    //
    // The merge's whole mechanism, and the part a screenshot cannot show. A group
    // switch owns a SET of markers; switching it off must write their UNION into the
    // flat denylist and switching it on must remove all of them. A write that carried
    // only one member would leave the user looking at an OFF switch while three of the
    // four reasons behind it were still sending actions to review -- the exact
    // "protection is off when it is not" direction this epic exists to close.
    // -----------------------------------------------------------------
    mount = freshMount();
    await new global.window.SecurityTab().render(mount);
    mount.querySelector('[data-security-advanced-toggle]').dispatch('click');

    const groupToggle = mount.querySelector(`[data-security-class-toggle=${GROUP_ID}]`);
    assert(!!groupToggle,
        '14.1 the merged command family renders as ONE switch, keyed by its group id');
    assert(!mount.querySelector('[data-security-class-toggle=spawn_argv]'),
        '14.2 ... and its member markers get no switches of their own');

    groupToggle.checked = false;
    groupToggle.dispatch('change');
    document.body.querySelector('[data-sec-warn-action=confirm]').dispatch('click');
    await new Promise((r) => process.nextTick(r));
    let groupPost = _posts.filter((p) => p.url.indexOf('a3-config') !== -1).pop();
    assert(JSON.stringify(groupPost.body.disabled_classes.slice().sort())
        === JSON.stringify(GROUP_MARKERS.slice().sort()),
        '14.3 switching the group OFF writes the UNION of its markers into the '
        + 'denylist -- not one of them, and not the group id');

    // ...and back on removes every member, including ones a stale config left behind.
    mount = freshMount();
    _state = makeState({
        disabled_classes: GROUP_MARKERS.concat(['delete_effect']),
        review_classes: makeState().review_classes.map((r) => (
            r.group_id === GROUP_ID ? Object.assign({}, r, { enabled: false }) : r
        )),
    });
    await new global.window.SecurityTab().render(mount);
    mount.querySelector('[data-security-advanced-toggle]').dispatch('click');
    const backOn = mount.querySelector(`[data-security-class-toggle=${GROUP_ID}]`);
    backOn.checked = true;
    backOn.dispatch('change');
    await new Promise((r) => process.nextTick(r));
    groupPost = _posts.filter((p) => p.url.indexOf('a3-config') !== -1).pop();
    assert(JSON.stringify(groupPost.body.disabled_classes) === '["delete_effect"]',
        '14.4 switching it back ON removes every member and leaves other reasons '
        + 'alone -- a switch must never quietly re-enable a protection next to it');

    // MIXED. A denylist written before the merge can disable a STRICT SUBSET of a
    // group. "On" would hide a protection the user already removed; "off" would claim
    // one still running. The row says so, and the box paints indeterminate.
    mount = freshMount();
    _state = makeState({
        disabled_classes: ['spawn_argv'],
        review_classes: makeState().review_classes.map((r) => (
            r.group_id === GROUP_ID
                ? Object.assign({}, r, { enabled: false, mixed: true })
                : r
        )),
    });
    await new global.window.SecurityTab().render(mount);
    mount.querySelector('[data-security-advanced-toggle]').dispatch('click');
    const mixedRow = mount.querySelector(`[data-security-class-row=${GROUP_ID}]`);
    const mixedCb = mount.querySelector(`[data-security-class-toggle=${GROUP_ID}]`);
    assert(mixedCb.indeterminate === true,
        '14.5 a partly-off group paints INDETERMINATE -- neither ticked nor cleared '
        + 'is the only honest rendering of "some of this switch is off"');
    assert(mixedRow.textContent.indexOf('Partly off from an earlier setting') !== -1,
        '14.6 ... and says so in words, with the one action that resets it');
    // 14.6b -- the INSTRUCTION half, which 14.6 claimed and did not check.
    //
    // Live smoke S2-a found the shipped instruction wrong twice ("switch it off and
    // on to reset": two actions, wrong first direction) and 14.6 passed anyway,
    // because it pins only the state prefix while its own message says "with the one
    // action that resets it". An assertion whose MESSAGE claims more than its
    // PREDICATE checks is how a wrong instruction ships past a green suite.
    //
    // The predicate now matches the claim: the line must name a SINGLE action, and
    // must not tell the user to switch it off first. checked=false + indeterminate
    // means one native click sets it ON -- so "off and on" sends them round a loop to
    // reach a state one click away.
    assert(mixedRow.textContent.indexOf('once') !== -1,
        '14.6b ... and the instruction names ONE action, not a two-step round trip');
    assert(mixedRow.textContent.indexOf('off and on') === -1,
        '14.6c ... and does not instruct the user to switch it OFF first -- from '
        + 'indeterminate a single click turns it ON, so that path is a detour');
    assert(mixedRow.textContent.indexOf('no longer counts as a reason') === -1,
        '14.7 ... and does NOT claim the whole reason is off, which it is not');

    // Toggling OFF from indeterminate normalises: the union, not the remainder.
    mixedCb.checked = false;
    mixedCb.dispatch('change');
    document.body.querySelector('[data-sec-warn-action=confirm]').dispatch('click');
    await new Promise((r) => process.nextTick(r));
    groupPost = _posts.filter((p) => p.url.indexOf('a3-config') !== -1).pop();
    assert(JSON.stringify(groupPost.body.disabled_classes.slice().sort())
        === JSON.stringify(GROUP_MARKERS.slice().sort()),
        '14.8 toggling OFF from indeterminate normalises to the whole group');
    _state = makeState();

    // -----------------------------------------------------------------
    // 15 -- R4b: the STAGED write finally says something
    //
    // 202 was the one response path that reverted the switch in complete silence. It
    // is not a failure -- so COMMIT_FAILED_TEXT would be a lie -- but an unexplained
    // snap-back is indistinguishable from a mis-click, which is the identical defect
    // R1 fixed for 500 and for the transport catch.
    // -----------------------------------------------------------------
    mount = freshMount();
    await new global.window.SecurityTab().render(mount);
    mount.querySelector('[data-security-advanced-toggle]').dispatch('click');
    global.window.SecurityAlert = { checkNow() {} };
    _postStatus = 202;
    const stagedCb = await driveToggleOff(mount);
    live = mount.querySelector('[data-security-live]');
    assert(live.textContent.indexOf('Not applied yet') !== -1,
        '15.1 a STAGED write tells the user their change is pending a check');
    assert(live.textContent.indexOf('did not go through') === -1,
        '15.2 ... without calling it a failure, because staged is not failed');
    assert(stagedCb.checked === true,
        '15.3 ... and the switch still reflects what the server actually holds');
    delete global.window.SecurityAlert;

    // -----------------------------------------------------------------
    // 16 -- R4b: section order reads monotonically by how much control you have
    //
    // What you can change -> running but not yet switchable -> never switchable.
    // Pinned because it is the kind of ordering a later edit reshuffles without
    // noticing it was saying anything.
    // -----------------------------------------------------------------
    mount = freshMount();
    await new global.window.SecurityTab().render(mount);
    // Read the SECTION HEADINGS off the page's own child list rather than searching
    // the flattened text: "Always on" also appears as a badge on every locked row,
    // including one INSIDE the Advanced group, so a text-index probe would compare
    // the badge against the heading and pass on a page in any order at all.
    const headings = mount.children[0].children
        .map((sec) => (sec.querySelector('h3') || { textContent: '' }).textContent)
        .filter(Boolean);
    const iReasons = headings.indexOf('Reasons an action gets reviewed');
    const iAssists = headings.indexOf('On, but not yet switchable');
    const iAlways = headings.indexOf('Always on');
    assert(iReasons !== -1 && iAssists !== -1 && iAlways !== -1,
        `16.1 all three sections render (${JSON.stringify(headings)})`);
    assert(iReasons < iAssists && iAssists < iAlways,
        '16.2 the page reads: what you can change, then what runs but has no switch '
        + 'yet, then what can never be switched');

    // -----------------------------------------------------------------
    // 9 -- sec-9 ceilings
    // -----------------------------------------------------------------
    const tabLines = tabSrc.split('\n').length;
    assert(tabLines < 1000,
        `9.1 security-tab.js stays under the sec-9 hard ceiling (${tabLines} lines)`);
    assert(modalSrc.split('\n').length < 1000, '9.2 security-warning-modal.js likewise');
    assert(!/innerHTML\s*=\s*[`'"]\s*</.test(tabSrc) && !/innerHTML\s*=\s*[`'"]\s*</.test(modalSrc),
        '9.3 neither component builds scaffolding with innerHTML');

    // -----------------------------------------------------------------
    // 10 -- ADR-072: the assist inventory is an enumeration standing for a class
    // -----------------------------------------------------------------
    // CQ Q7 (R4). ASSIST_ROWS is a hand-written array claiming to be "every
    // shipped-but-unswitchable protection". This pins the direction a test CAN
    // check -- that each disclosed row still names a module that exists. The other
    // direction (a NEW protection shipping elsewhere and never being added here) is
    // NOT machine-checkable and is stated as a closed set in the array's own comment
    // instead; see the note above ASSIST_ROWS.
    //
    // Why the enforced half matters on its own: a protection that is retired or
    // renamed while its row survives leaves the tab telling the user about something
    // that no longer runs -- an OVERCLAIM on a safety surface, the mirror of the
    // underclaim these rows were rewritten to fix.
    {
        const path = require('path');
        const confinementDir = path.join(__dirname, '..', '..', 'server',
            'engine_rebuild', 'confinement');
        const sources = [...tabSrc.matchAll(/source:\s*'([^']+)'/g)].map((m) => m[1]);

        assert(sources.length === 5,
            `10.1 every assist row declares a source module (found ${sources.length} of 5) `
            + '-- a row without one is invisible to the check below');

        const orphans = sources.filter(
            (s) => !fs.existsSync(path.join(confinementDir, s)));
        assert(orphans.length === 0,
            '10.2 every disclosed protection names a module that exists on disk'
            + (orphans.length ? ` -- ORPHANED: ${JSON.stringify(orphans)}. Either the `
                + 'protection was retired (delete the row, it is now an overclaim) or it '
                + 'moved (update the source).' : ''));
    }

    console.log(`\n  ${_passed} passed, ${_failed} failed`);
    process.exit(_failed === 0 ? 0 : 1);
}

run();
