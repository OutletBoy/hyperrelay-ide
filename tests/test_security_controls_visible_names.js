// tests/test_security_controls_visible_names.js
//
// Copy pass 2026-07-25, item 4 -- the two SECURITY CONTROLS in the composer
// row must each carry a VISIBLE name, not a bare glyph.
//
// WHAT WAS WRONG. The active-grants chip (a shield) and the decision-history
// button (a clock-rotate) sit adjacent in the same toolbar row and were both
// icon-only. The product owner, describing their own IDE, referred to them BY
// SHAPE -- "the shield one", "the clock one". That IS the finding: a person
// who has used the surface for weeks cannot name the control they are about to
// click. Both already carried aria-labels, so assistive technology was served
// while sighted users got two unlabelled glyphs sitting side by side on the
// surface where consent decisions are reviewed and revoked. An icon is a
// mnemonic for a name you already know; it is not the name.
//
// WHY ONE FILE FOR TWO COMPONENTS. Same reason
// tests/test_approval_steer_vocabulary.js exists: the invariant is not "the
// chip has a label" or "the button has a label" independently -- it is that
// the two ADJACENT controls on one security surface are BOTH named. Split
// across two suites, either half can regress to a glyph alone and stay green,
// which reproduces exactly the state this fix removes. The row's own precedent
// is already in index.html: the mode selector beside these two renders
// `.mode-glyph` + a visible `.mode-label`, so a named control is the
// established grammar of this row, not a new one.
//
// AND WHY THE aria-LABEL IS ASSERTED TOO. Adding visible text is the kind of
// change that invites deleting the "redundant" aria-label. It is not
// redundant: an aria-label on a <button> WINS over its inner text, so the
// screen-reader name and the visible name are two separate contracts, and the
// existing one must not be spent to buy the new one.
//
// Instrument: the components are rendered through the real DOM shim and read
// out of the resulting tree -- not grepped. A source-text assertion could not
// tell a label that renders from one that sits in a comment, and could not see
// whether the icon stayed aria-hidden while the new text did not.
//
// Run: node tests/test_security_controls_visible_names.js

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

// The names under test. Short on purpose: this is a toolbar row, not a menu.
const GRANTS_NAME = 'Grants';
const HISTORY_NAME = 'History';

// ----------------------------------------------------------------------
// DOM shim -- createElement-only. Neither control's construction path
// (_ensureChip / _ensureButton) touches innerHTML, so the full parsing shim
// from tests/test_audit_history_panel.js is not needed here; carrying it
// anyway would be 200 lines of machinery no assertion in this file reads.
// ----------------------------------------------------------------------

const _byId = Object.create(null);

function textNode(data) {
    return { nodeType: 3, data: String(data), get textContent() { return this.data; } };
}

function makeElement(tag) {
    const el = {
        tagName: String(tag).toUpperCase(),
        nodeType: 1,
        type: '',
        title: '',
        hidden: false,
        childNodes: [],
        children: [],
        style: {},
        _id: '',
        _attributes: {},
        _classes: new Set(),
        _listeners: {},

        set className(v) {
            this._classes = new Set(String(v).split(/\s+/).filter(Boolean));
            this._attributes.class = String(v);
        },
        get className() { return Array.from(this._classes).join(' '); },

        setAttribute(k, v) {
            const val = String(v);
            this._attributes[k] = val;
            if (k === 'class') this._classes = new Set(val.split(/\s+/).filter(Boolean));
            if (k === 'id') this.id = val;
        },
        getAttribute(k) {
            return Object.prototype.hasOwnProperty.call(this._attributes, k) ? this._attributes[k] : null;
        },
        hasAttribute(k) { return Object.prototype.hasOwnProperty.call(this._attributes, k); },
        removeAttribute(k) { delete this._attributes[k]; },

        appendChild(child) {
            child.parentNode = this;
            this.childNodes.push(child);
            if (child.nodeType === 1) this.children.push(child);
            return child;
        },
        contains(node) {
            if (node === this) return true;
            for (const c of this.children) if (c.contains && c.contains(node)) return true;
            return false;
        },
        getBoundingClientRect() {
            return { top: 0, left: 0, right: 0, bottom: 0, width: 0, height: 0 };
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
        removeEventListener() {},
        focus() {},
    };
    Object.defineProperty(el, 'id', {
        get() { return this._id; },
        set(v) { this._id = String(v); this._attributes.id = this._id; _byId[this._id] = this; },
        configurable: true,
        enumerable: true,
    });
    return el;
}

// Class / id / tag selectors only -- every lookup in this file is one of those.
function _select(root, sel, all) {
    const spec = { tag: null, id: null, classes: [] };
    (String(sel).trim().match(/[#.]?[^#.\s]+/g) || []).forEach((t) => {
        if (t.startsWith('#')) spec.id = t.slice(1);
        else if (t.startsWith('.')) spec.classes.push(t.slice(1));
        else spec.tag = t.toLowerCase();
    });
    const out = [];
    const walk = (node) => {
        for (const c of node.children || []) {
            let ok = true;
            if (spec.tag && c.tagName.toLowerCase() !== spec.tag) ok = false;
            if (spec.id && c.id !== spec.id) ok = false;
            for (const cl of spec.classes) if (!c._classes.has(cl)) ok = false;
            if (ok) out.push(c);
            walk(c);
        }
    };
    walk(root);
    if (all) return out;
    return out.length ? out[0] : null;
}

// ----------------------------------------------------------------------
// Globals the two components reach for
// ----------------------------------------------------------------------

const _docBody = makeElement('body');
const _grantsRoot = makeElement('span');
_grantsRoot.id = 'active-grants-root';
const _historyRoot = makeElement('span');
_historyRoot.id = 'audit-history-root';
_docBody.appendChild(_grantsRoot);
_docBody.appendChild(_historyRoot);

global.document = {
    readyState: 'complete',
    body: _docBody,
    getElementById: (id) => _byId[id] || null,
    createElement: (tag) => makeElement(tag),
    createTextNode: (t) => textNode(t),
    querySelector: (sel) => _select(_docBody, sel, false),
    querySelectorAll: (sel) => _select(_docBody, sel, true),
    addEventListener: () => {},
    removeEventListener: () => {},
};

// The grants indicator fetches at init to reveal any persisted project grants.
global.fetch = () => Promise.resolve({ ok: true, json: () => Promise.resolve({ grants: [] }) });

const _store = Object.create(null);
global.localStorage = {
    getItem: (k) => (Object.prototype.hasOwnProperty.call(_store, k) ? _store[k] : null),
    setItem: (k, v) => { _store[k] = String(v); },
    removeItem: (k) => { delete _store[k]; },
};
global.innerWidth = 1536;
global.window = global;

// ----------------------------------------------------------------------
// Load the REAL components (classic IIFE scripts -- plain eval, no strip),
// in index.html's order: the shared identity resolver first.
// ----------------------------------------------------------------------

const PROJECT_ROOT = path.join(__dirname, '..');
const FILES = [
    path.join(PROJECT_ROOT, 'js', 'components', 'session-identity.js'),
    path.join(PROJECT_ROOT, 'js', 'components', 'active-grants-indicator.js'),
    path.join(PROJECT_ROOT, 'js', 'components', 'audit-history-panel.js'),
];

for (const f of FILES) {
    if (!fs.existsSync(f)) {
        assert(false, `0.0 ${path.relative(PROJECT_ROOT, f)} exists`);
        console.log(`\n${_passed} passed, ${_failed + 1} failed`);
        process.exit(1);
    }
    eval(fs.readFileSync(f, 'utf-8'));
}

// ----------------------------------------------------------------------
// Helpers
// ----------------------------------------------------------------------

// The name a SIGHTED user can read off the control: the text of every
// descendant that is not aria-hidden, with the live count digits dropped.
// Written as a walk rather than a `.textContent` read because an icon font
// glyph is delivered as element content too -- the aria-hidden flag is the
// only thing that separates decoration from name.
function visibleText(el) {
    let out = '';
    const walk = (node) => {
        for (const c of node.childNodes) {
            if (c.nodeType === 3) { out += c.data; continue; }
            if (c.getAttribute && c.getAttribute('aria-hidden') === 'true') continue;
            if (c._classes && (c._classes.has('agi-count'))) continue;   // the live number, not a name
            walk(c);
        }
    };
    walk(el);
    return out.trim();
}

function run() {
    assert(window.ActiveGrantsIndicator && typeof window.ActiveGrantsIndicator.refresh === 'function',
        '0.1 window.ActiveGrantsIndicator is reachable after eval');
    assert(window.AuditHistoryPanel && typeof window.AuditHistoryPanel.open === 'function',
        '0.2 window.AuditHistoryPanel is reachable after eval');

    const chip = document.getElementById('active-grants-chip');
    const histBtn = document.getElementById('audit-history-btn');

    // --- 1 -------------------------------------------------------------------
    console.log('\n1. the GRANTS chip is a named control, not a shield');
    {
        assert(chip !== null, '1.1 the chip is mounted into #active-grants-root at init');
        assert(chip !== null && visibleText(chip) === GRANTS_NAME,
            `1.2 a sighted user reads exactly "${GRANTS_NAME}" off the chip `
            + `(got "${chip ? visibleText(chip) : '(no chip)'}") -- the count is excluded, `
            + 'because a number is not a name');
        assert(chip !== null && chip.getAttribute('aria-label') === 'Active access grants',
            '1.3 the aria-label SURVIVES the visible label -- an aria-label on a button '
            + 'overrides its inner text, so the two names are separate contracts and the '
            + 'longer spoken one must not be spent to buy the short visible one');
        assert(chip !== null && chip.querySelector('.agi-count') !== null,
            '1.4 the live grant COUNT is still rendered separately -- the label names the '
            + 'control, the count reports the state, and neither replaces the other');
        const icon = chip && chip.querySelector('i');
        assert(icon !== null && icon.getAttribute('aria-hidden') === 'true',
            '1.5 the shield icon stays aria-hidden -- it is now decoration beside a name, '
            + 'which is the only role an icon can honestly hold');
    }

    // --- 2 -------------------------------------------------------------------
    console.log('\n2. the HISTORY button is a named control, not a clock');
    {
        assert(histBtn !== null, '2.1 the button is mounted into #audit-history-root at init');
        assert(histBtn !== null && visibleText(histBtn) === HISTORY_NAME,
            `2.2 a sighted user reads exactly "${HISTORY_NAME}" off the button `
            + `(got "${histBtn ? visibleText(histBtn) : '(no button)'}")`);
        assert(histBtn !== null && histBtn.getAttribute('aria-label') === 'Decision history',
            '2.3 the aria-label SURVIVES the visible label (same contract as 1.3)');
        const icon = histBtn && histBtn.querySelector('i');
        assert(icon !== null && icon.getAttribute('aria-hidden') === 'true',
            '2.4 the clock-rotate icon stays aria-hidden');
    }

    // --- 3 -------------------------------------------------------------------
    // THE LOAD-BEARING GROUP. The finding was not "one control is unnamed" --
    // it was that TWO ADJACENT controls on the security surface were both
    // glyphs, so neither could be told from the other by reading. Either one
    // regressing to icon-only restores that state, and a per-component suite
    // would not see it.
    console.log('\n3. the two ADJACENT security controls are BOTH named, and named DIFFERENTLY');
    {
        const a = chip ? visibleText(chip) : '';
        const b = histBtn ? visibleText(histBtn) : '';
        assert(a.length > 0 && b.length > 0,
            '3.1 neither of the two adjacent controls is icon-only -- describing a control '
            + 'by its shape is what this fix removes');
        assert(a !== b,
            `3.2 ... and their names are DISTINCT ("${a}" vs "${b}"), so the row reads as two `
            + 'controls rather than one repeated twice');
        assert(chip !== null && histBtn !== null
            && chip.getAttribute('aria-label') !== histBtn.getAttribute('aria-label'),
            '3.3 their SPOKEN names stay distinct too -- the visible pass must not have '
            + 'collapsed the longer aria-labels into one');
    }

    console.log(`\n${_passed} passed, ${_failed} failed`);
    process.exit(_failed > 0 ? 1 : 0);
}

try {
    run();
} catch (err) {
    console.log(`  FAIL  (harness) uncaught: ${err && err.stack ? err.stack : err}`);
    console.log(`\n${_passed} passed, ${_failed + 1} failed`);
    process.exit(1);
}
