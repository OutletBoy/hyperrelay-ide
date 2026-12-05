// tests/test_security_panels_viewport_tracking.js
//
// Window-race slice -- the two composer-row security controls (the grants chip,
// active-grants-indicator.js; the history button, audit-history-panel.js) as
// SUBSCRIBERS rather than one-shot renderers.
//
// ONE DEFECT CLASS, THREE INSTANCES, all of the same shape: a surface that
// positions or renders ONCE and never re-subscribes goes stale the moment the
// world changes around it.
//
//   4b  The history panel wrote its offsets at open and never again. Measured
//       live before this slice: open at 900px (clamped left to 488) then WIDEN
//       to 1536 without closing -> the panel sits 684.1px from its button, mid-
//       screen. Shrink instead -> 624px off the right edge, wholly invisible.
//   4c  The grants panel had NO clamp at all (`left = rect.left`, bare). With
//       the bypass danger badge live -- the mode the defect was reported from --
//       the chip is pushed to x=1268 and the 320px panel spans to 1588.3 in a
//       1536 viewport: 52.3px off-screen, INCLUDING the Revoke buttons, which
//       are the whole point of the surface. Measured, not inferred.
//   4a  The grants chip pulls its count exactly once, at DOMContentLoaded --
//       which is BEFORE `window.currentChat` settles, so the shared resolver
//       cannot yet prove its chat-stamped identity and returns ''. Measured on
//       a live reload: the ONE mount fetch goes out as
//       `grants?session_id=` (empty) while resolve() returns the real id
//       moments later. Nothing re-fires, so a live SESSION grant reads as zero
//       -- a false negative on a security surface -- until the next grant event.
//
// WHY THESE ASSERTIONS AND NOT DOM ASSERTIONS. tests/test_viewport_anchor.js
// pins the shared module's math against fakes. This file's only job is the
// question that file structurally cannot answer: do the SHIPPING components
// actually route through it, and do they re-subscribe? So the discriminators
// here are behavioral -- a call recorded on the shared module, a listener count
// returning to baseline, a SECOND fetch carrying a session id the first one
// lacked. A source-grep for the module name would pass against a component that
// imported it and then went on using a private copy.
//
// Harness note: all three files under test are CLASSIC scripts (IIFEs assigning
// window globals), so this file uses the plain eval loader of
// tests/test_audit_history_panel.js. Load order mirrors index.html exactly --
// viewport-anchor and session-identity BEFORE both consumers -- so a regression
// in that ordering is visible here rather than only in a browser.
//
// Run: node tests/test_security_panels_viewport_tracking.js

'use strict';

const fs = require('fs');
const path = require('path');
const { pathToFileURL } = require('url');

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
// DOM shim -- small, because this file asserts on geometry and subscriptions
// rather than on rendered markup (the badge/escaping surface is already pinned
// by tests/test_audit_history_panel.js against a real innerHTML parser).
// ----------------------------------------------------------------------

const _byId = Object.create(null);

function textNode(data) { return { nodeType: 3, data, get textContent() { return this.data; } }; }

function makeElement(tag) {
    const el = {
        tagName: String(tag).toUpperCase(),
        childNodes: [],
        children: [],
        parentNode: null,
        style: {},
        hidden: false,
        _attrs: Object.create(null),
        _listeners: Object.create(null),
        _rect: null,
        className: '',
        appendChild(child) {
            this.childNodes.push(child);
            if (child.nodeType !== 3) { this.children.push(child); child.parentNode = this; }
            return child;
        },
        setAttribute(k, v) {
            this._attrs[k] = String(v);
            if (k === 'id') _byId[v] = this;
        },
        getAttribute(k) { return Object.prototype.hasOwnProperty.call(this._attrs, k) ? this._attrs[k] : null; },
        contains(node) {
            if (node === this) return true;
            for (const c of this.children) if (c.contains && c.contains(node)) return true;
            return false;
        },
        getBoundingClientRect() {
            return this._rect || { top: 0, left: 0, right: 0, bottom: 0, width: 0, height: 0 };
        },
        get offsetWidth() { return (this._rect && this._rect.width) || 0; },
        get textContent() {
            let out = '';
            for (const n of this.childNodes) out += (n.nodeType === 3) ? n.data : n.textContent;
            return out;
        },
        set textContent(v) {
            this.childNodes = []; this.children = [];
            if (v !== '' && v != null) this.appendChild(textNode(v));
        },
        set innerHTML(v) { this.childNodes = []; this.children = []; if (v) { /* no parser needed here */ } },
        get innerHTML() { return ''; },
        querySelector(sel) {
            const want = sel.replace(/^\./, '');
            const walk = (node) => {
                for (const c of node.children) {
                    if (String(c.className || '').split(/\s+/).indexOf(want) !== -1) return c;
                    const deep = walk(c);
                    if (deep) return deep;
                }
                return null;
            };
            return walk(this);
        },
        querySelectorAll() { return []; },
        addEventListener(ev, fn) { (this._listeners[ev] = this._listeners[ev] || []).push(fn); },
        removeEventListener(ev, fn) {
            if (this._listeners[ev]) this._listeners[ev] = this._listeners[ev].filter((f) => f !== fn);
        },
        focus() {},
        dispatch(ev, data) {
            (this._listeners[ev] || []).slice().forEach((fn) => fn(Object.assign(
                { type: ev, target: this, preventDefault() {}, stopPropagation() {} }, data || {},
            )));
        },
    };
    Object.defineProperty(el, 'id', {
        get() { return this._attrs.id || ''; },
        set(v) { this._attrs.id = String(v); _byId[v] = this; },
    });
    return el;
}

const _docBody = makeElement('body');
const _grantsRoot = makeElement('span'); _grantsRoot.id = 'active-grants-root'; _docBody.appendChild(_grantsRoot);
const _historyRoot = makeElement('span'); _historyRoot.id = 'audit-history-root'; _docBody.appendChild(_historyRoot);

const _docListeners = Object.create(null);
global.document = {
    readyState: 'complete',
    documentElement: { clientWidth: 1536, clientHeight: 800 },
    body: _docBody,
    getElementById: (id) => _byId[id] || null,
    createElement: (tag) => makeElement(tag),
    createTextNode: (t) => textNode(t),
    querySelector: () => null,
    querySelectorAll: () => [],
    addEventListener(ev, fn) { (_docListeners[ev] = _docListeners[ev] || []).push(fn); },
    removeEventListener(ev, fn) {
        if (_docListeners[ev]) _docListeners[ev] = _docListeners[ev].filter((f) => f !== fn);
    },
    dispatchEvent(evt) {
        (_docListeners[evt.type] || []).slice().forEach((fn) => fn(evt));
        return true;
    },
};
global.CustomEvent = function (type, init) {
    return { type, detail: (init && init.detail) || null, preventDefault() {}, stopPropagation() {} };
};

// The window-level resize bookkeeping IS the subject of groups 2 and 3.
const _winListeners = Object.create(null);
function winCount(ev) { return (_winListeners[ev] || []).length; }
function fireResize() { (_winListeners.resize || []).slice().forEach((fn) => fn({ type: 'resize' })); }

// The fetch stub mirrors the ROUTE's contract, which is the whole of defect 4a:
// `live_grants(session_id)` matches session-scoped grants by id, so an EMPTY id
// returns no session grant. A stub that ignored the id would hide the defect.
const fetchState = { calls: [], auditEntries: [] };
const SESSION_GRANT = { kind: 'reach', scope: 'session', target: 'C:/x/secret.txt', origin: 'scope_button' };
global.fetch = (url) => {
    fetchState.calls.push(url);
    if (String(url).indexOf('/grants') !== -1) {
        const m = /session_id=([^&]*)/.exec(String(url));
        const sid = m ? decodeURIComponent(m[1]) : '';
        return Promise.resolve({ ok: true, json: () => Promise.resolve({ grants: sid ? [SESSION_GRANT] : [] }) });
    }
    return Promise.resolve({ ok: true, json: () => Promise.resolve({ entries: fetchState.auditEntries }) });
};
function grantsCalls() { return fetchState.calls.filter((u) => String(u).indexOf('/grants') !== -1); }

const _store = Object.create(null);
global.localStorage = {
    getItem: (k) => (Object.prototype.hasOwnProperty.call(_store, k) ? _store[k] : null),
    setItem: (k, v) => { _store[k] = String(v); },
    removeItem: (k) => { delete _store[k]; },
};

global.window = global;
global.innerWidth = 1536;
global.innerHeight = 800;
window.addEventListener = function (ev, fn) { (_winListeners[ev] = _winListeners[ev] || []).push(fn); };
window.removeEventListener = function (ev, fn) {
    if (_winListeners[ev]) _winListeners[ev] = _winListeners[ev].filter((f) => f !== fn);
};

// ----------------------------------------------------------------------
// Load the real components, in index.html's order.
// ----------------------------------------------------------------------
const ROOT = path.join(__dirname, '..');
const FILES = {
    anchor: path.join(ROOT, 'js', 'components', 'viewport-anchor.js'),
    identity: path.join(ROOT, 'js', 'components', 'session-identity.js'),
    grants: path.join(ROOT, 'js', 'components', 'active-grants-indicator.js'),
    history: path.join(ROOT, 'js', 'components', 'audit-history-panel.js'),
    // CQ CRITICAL 2026-07-26: the SHELL-MODE chat writer (the default per
    // index.html:699). Group 5 drives THIS, not a hand-dispatched event.
    state: path.join(ROOT, 'js', 'core', 'state.js'),
};
for (const [name, p] of Object.entries(FILES)) {
    if (!fs.existsSync(p)) {
        assert(false, `0.0 ${path.relative(ROOT, p)} exists (${name} not created yet)`);
        console.log(`\n${_passed} passed, ${_failed} failed`);
        process.exit(1);
    }
}
eval(fs.readFileSync(FILES.anchor, 'utf-8'));
eval(fs.readFileSync(FILES.identity, 'utf-8'));
eval(fs.readFileSync(FILES.grants, 'utf-8'));
eval(fs.readFileSync(FILES.history, 'utf-8'));

const tick = () => new Promise((r) => setTimeout(r, 0));

const chip = () => document.getElementById('active-grants-chip');
const grantsPanel = () => document.getElementById('active-grants-panel');
const historyBtn = () => document.getElementById('audit-history-btn');
const historyPanel = () => document.getElementById('audit-history-panel');

/** Give an anchor + its panel real geometry, the way a laid-out browser would. */
function geometry(anchorEl, panelEl, anchorLeft, panelWidth) {
    anchorEl._rect = {
        top: 500, bottom: 522, left: anchorLeft, right: anchorLeft + 90, width: 90, height: 22,
    };
    panelEl._rect = {
        top: 528, bottom: 828, left: 0, right: panelWidth, width: panelWidth, height: 300,
    };
}

async function run() {
    console.log('\n0. the surfaces and the shared module are all reachable');
    assert(!!window.HRViewportAnchor, '0.0 window.HRViewportAnchor loaded FIRST, as index.html wires it');
    assert(!!window.ActiveGrantsIndicator, '0.1 window.ActiveGrantsIndicator is reachable');
    assert(!!window.AuditHistoryPanel, '0.2 window.AuditHistoryPanel is reachable');
    assert(chip() !== null && historyBtn() !== null, '0.3 both controls mounted into their roots');

    window.currentChat = 'harness-chat.json';
    window.HRSessionIdentity.publish('harness-session', 'harness-chat.json');

    // --- 1 -------------------------------------------------------------------
    // BOTH panels consume the ONE shared module. Asserted by recording calls on
    // the module itself: a component that kept a private copy of the geometry
    // would open a panel without ever reaching this seam.
    console.log('\n1. both panels route their positioning through the SHARED module');
    {
        const realAttach = window.HRViewportAnchor.attach;
        const seen = [];
        window.HRViewportAnchor.attach = function (anchorEl, panelEl) {
            seen.push(anchorEl && anchorEl.id);
            return realAttach.apply(this, arguments);
        };

        geometry(chip(), grantsPanel() || makeElement('div'), 300, 320);
        window.ActiveGrantsIndicator.open();
        await tick();
        window.ActiveGrantsIndicator.close();

        geometry(historyBtn(), historyPanel() || makeElement('div'), 300, 400);
        window.AuditHistoryPanel.open();
        await tick();
        window.AuditHistoryPanel.close();

        window.HRViewportAnchor.attach = realAttach;

        assert(seen.indexOf('active-grants-chip') !== -1,
            `1.1 the GRANTS panel anchors through HRViewportAnchor (saw ${JSON.stringify(seen)})`);
        assert(seen.indexOf('audit-history-btn') !== -1,
            `1.2 the HISTORY panel anchors through HRViewportAnchor (saw ${JSON.stringify(seen)})`);
    }

    // --- 2 -------------------------------------------------------------------
    // 4c: the grants panel had NO clamp. Same contract as the history panel's.
    console.log('\n2. the GRANTS panel is clamped inside the viewport (4c -- it had no clamp at all)');
    {
        window.innerWidth = 1536; global.innerWidth = 1536;
        geometry(chip(), grantsPanel(), 1268, 320);   // the measured bypass-badge geometry
        window.ActiveGrantsIndicator.open();
        const left = parseFloat(grantsPanel().style.left);
        assert(left + 320 <= 1536 - 12,
            `2.1 at the measured live geometry (chip at 1268, 320px panel, 1536 viewport) the panel's `
            + `RIGHT edge -- the Revoke column -- stays on screen (left ${left} + 320 <= 1524)`);
        assert(left === 1204, `2.2 ... shifted by exactly the overflow (expected 1204, got ${left})`);
        window.ActiveGrantsIndicator.close();

        geometry(chip(), grantsPanel(), 200, 320);
        window.ActiveGrantsIndicator.open();
        assert(parseFloat(grantsPanel().style.left) === 200,
            '2.3 with room to spare it stays anchored under the chip -- the clamp SHIFTS, never re-anchors');
        window.ActiveGrantsIndicator.close();
        await tick();
    }

    // --- 3 -------------------------------------------------------------------
    // 4b: the world changes WHILE the panel is open. This is the assertion the
    // last smoke could not make, because its protocol re-opened the panel
    // between measurements -- and a re-opened panel re-positions by definition.
    console.log('\n3. a resize WHILE OPEN re-positions each panel onto its control');
    {
        window.innerWidth = 900; global.innerWidth = 900;
        geometry(historyBtn(), historyPanel(), 536, 400);
        window.AuditHistoryPanel.open();
        const narrow = parseFloat(historyPanel().style.left);
        assert(narrow === 488, `3.0 (baseline) at 900px the panel clamps left to 488 (got ${narrow})`);

        // Widen WITHOUT closing -- the LA's exact repro.
        window.innerWidth = 1536; global.innerWidth = 1536;
        historyBtn()._rect = { top: 500, bottom: 522, left: 1172, right: 1262, width: 90, height: 22 };
        fireResize();
        const widened = parseFloat(historyPanel().style.left);
        assert(widened === 1124,
            `3.1 HISTORY: widening while open re-clamps onto the button's new coordinate `
            + `(expected 1124, got ${widened}) -- pre-slice this stayed at 488, 684px adrift`);
        window.AuditHistoryPanel.close();
        await tick();

        window.innerWidth = 1536; global.innerWidth = 1536;
        geometry(chip(), grantsPanel(), 300, 320);
        window.ActiveGrantsIndicator.open();
        window.innerWidth = 700; global.innerWidth = 700;
        chip()._rect = { top: 500, bottom: 522, left: 500, right: 590, width: 90, height: 22 };
        fireResize();
        const shrunk = parseFloat(grantsPanel().style.left);
        assert(shrunk + 320 <= 700 - 12,
            `3.2 GRANTS: shrinking while open keeps the panel on screen (left ${shrunk} + 320 <= 688)`);
        window.ActiveGrantsIndicator.close();
        await tick();
    }

    // --- 4 -------------------------------------------------------------------
    // The lifecycle half. A tracker that outlived close would keep writing
    // offsets onto a hidden element for the rest of the session.
    console.log('\n4. nothing idles on the window while the panels are closed');
    {
        const baseline = winCount('resize');
        assert(baseline === 0,
            `4.0 with both panels closed there is NO resize listener at all (got ${baseline})`);

        geometry(historyBtn(), historyPanel(), 300, 400);
        window.AuditHistoryPanel.open();
        assert(winCount('resize') === 1, `4.1 opening the history panel subscribes (got ${winCount('resize')})`);
        geometry(chip(), grantsPanel(), 300, 320);
        window.ActiveGrantsIndicator.open();
        assert(winCount('resize') === 2,
            `4.2 opening the grants panel subscribes independently (got ${winCount('resize')})`);

        window.AuditHistoryPanel.close();
        window.ActiveGrantsIndicator.close();
        await tick();
        assert(winCount('resize') === baseline,
            `4.3 closing BOTH returns the count to baseline (expected ${baseline}, got ${winCount('resize')})`);

        // Re-open/close cycles must not accumulate.
        for (let i = 0; i < 3; i += 1) {
            window.AuditHistoryPanel.open();
            window.AuditHistoryPanel.close();
        }
        await tick();
        assert(winCount('resize') === baseline,
            `4.4 three open/close cycles leak nothing (expected ${baseline}, got ${winCount('resize')})`);

        // And a resize after close must be inert.
        geometry(historyBtn(), historyPanel(), 300, 400);
        window.AuditHistoryPanel.open();
        window.AuditHistoryPanel.close();
        const frozen = historyPanel().style.left;
        window.innerWidth = 400; global.innerWidth = 400;
        historyBtn()._rect = { top: 0, bottom: 22, left: 10, right: 100, width: 90, height: 22 };
        fireResize();
        assert(historyPanel().style.left === frozen,
            `4.5 a resize after close re-positions nothing (still ${frozen})`);
        window.innerWidth = 1536; global.innerWidth = 1536;
        await tick();
    }

    // --- 5 -------------------------------------------------------------------
    // 4a: the chip must PULL when the identity becomes resolvable, not wait for
    // a push that only the next grant will send.
    //
    // The reload race, reproduced in its real order: the chip mounts and fetches
    // while `window.currentChat` is still the bootstrap default, so the shared
    // resolver's chat-stamp bound cannot be proven and resolve() is ''. Then the
    // restore lands and currentChat becomes the stamped chat.
    console.log('\n5. the grants chip re-pulls when the session identity settles (4a: the false zero)');
    {
        // A live SESSION grant exists server-side, stamped to the chat the
        // reload will restore.
        _store.hrSessionIdentity = JSON.stringify({ sessionId: 'restored-session', chatId: 'restored-chat.json' });
        window.activeAgenticSessionId = '';
        window.currentChat = 'default.json';      // the bootstrap default, pre-restore
        assert(window.HRSessionIdentity.resolve() === '',
            '5.0 (baseline) at mount time the identity is genuinely unresolvable -- the bound is doing '
            + 'its job; the defect is asking exactly once at this instant');

        fetchState.calls.length = 0;
        window.ActiveGrantsIndicator.refresh();   // the mount-time pull
        await tick();
        const mountCalls = grantsCalls();
        assert(mountCalls.length === 1 && /session_id=$/.test(mountCalls[0]),
            `5.1 the mount pull goes out with an EMPTY session id, exactly as measured live `
            + `(got ${JSON.stringify(mountCalls)})`);
        assert(chip().hidden === true,
            '5.2 ... so the chip hides at zero -- the false negative the user sees after a reload');

        // The restore lands. CQ CRITICAL 2026-07-26: this step used to hand-dispatch
        // the event, which passed VACUOUSLY -- it proved the chip listens, never that
        // anything speaks. The shipped boot-restore runs through ChatManager ->
        // actions.setChat (shell mode is the default), which did NOT announce, so the
        // hand-dispatch hid a live false-zero on exactly this repro. Drive the REAL
        // writer instead; asserting on its observable effect is what discriminates.
        // Loaded through the REAL module loader (state.js is an ES module) so the
        // assertion cannot drift from shipped semantics the way an edited copy would.
        const { actions } = await import(pathToFileURL(FILES.state).href);
        assert(typeof actions.setChat === 'function',
            '5.2b the shell-mode chat writer is reachable from the test (it is the DEFAULT '
            + 'path: create / rename / delete / boot-restore all mutate the chat HERE)');
        actions.setChat('restored-chat.json');
        await tick();

        const after = grantsCalls();
        assert(after.length === 2,
            `5.3 the settling identity triggers a SECOND pull -- no new grant event required `
            + `(expected 2 grants fetches, got ${after.length})`);
        assert(/session_id=restored-session$/.test(after[1]),
            `5.4 ... and that pull carries the now-resolvable session id (got ${after[1]})`);
        assert(chip().hidden === false,
            '5.5 the chip is now VISIBLE with the live grant it had been hiding');
        assert(chip().querySelector('.agi-count').textContent === '1',
            '5.6 ... and reports the real count');
    }

    // ------------------------------------------------------------------
    // 6. WRITER COMPLETENESS -- the guard the CQ CRITICAL earned.
    //
    // Group 5 drives ONE real writer. That is what the shipped reload path
    // uses, but it is not the claim the chip depends on: the claim is that
    // EVERY writer of window.currentChat either announces the change or is a
    // mirror of one that does. The slice shipped believing there was a single
    // choke point; there were two, and the second one -- the DEFAULT path --
    // was silent. No behavioral test can enumerate writers, so the source is
    // the right oracle here, and a fifth writer added later is exactly the
    // regression this exists to stop.
    // ------------------------------------------------------------------
    {
        const ANNOUNCERS = ['js/core/state.js', 'js/components/chat-list.js'];
        // Verified benign 2026-07-26 by reading each call site, not by assuming:
        //   js/app.js:348      syncLegacyGlobals() -- 3 of its 4 callers are wrappers
        //                      that run AFTER the announcing setChat; the 4th is the
        //                      else-branch reached only when currentChat is EMPTY,
        //                      where there is no change to announce.
        //   js/bootstrap.js:21 the boot seed ('default.json'), set before the chip
        //                      mounts; a later real switch announces, and when none
        //                      fires the seed was already the live value at mount.
        const MIRRORS = ['js/app.js', 'js/bootstrap.js'];
        const WRITE = /window\.currentChat\s*=(?!=)/;

        const walk = (dir, out) => {
            for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
                const p = path.join(dir, entry.name);
                if (entry.isDirectory()) walk(p, out);
                else if (entry.name.endsWith('.js')) out.push(p);
            }
            return out;
        };
        // BOUNDARY: js/ only. Verified 2026-07-26 that no .html file writes
        // window.currentChat -- but index.html does carry an inline script (it is
        // where shell mode is set), so a future inline writer would sit outside this
        // walk. Widen the boundary here if that changes.
        const writers = new Set();
        for (const file of walk(path.join(ROOT, 'js'), [])) {
            for (const line of fs.readFileSync(file, 'utf-8').split('\n')) {
                const code = line.replace(/\/\/.*$/, '');
                if (WRITE.test(code)) writers.add(path.relative(ROOT, file).replace(/\\/g, '/'));
            }
        }
        const known = new Set([...ANNOUNCERS, ...MIRRORS]);
        const unknown = [...writers].filter((w) => !known.has(w));
        assert(unknown.length === 0,
            '6.1 every file writing window.currentChat is a known announcer or a documented '
            + 'mirror -- a NEW writer must either announce hyperrelay:chat-changed or be '
            + `listed here with the reason it need not (unaccounted: ${JSON.stringify(unknown)})`);
        // Match the dispatch FORM, not the event NAME. A bare substring check goes
        // green forever the moment any comment mentions the event -- and chat-list.js
        // has nothing but this assertion covering it (state.js is also exercised
        // behaviorally by group 5).
        const ANNOUNCE = /dispatchEvent\(\s*new CustomEvent\(\s*['"]hyperrelay:chat-changed/;
        for (const a of ANNOUNCERS) {
            const src = fs.readFileSync(path.join(ROOT, a), 'utf-8');
            assert(ANNOUNCE.test(src),
                `6.2 ${a} still DISPATCHES the change it writes (not merely mentions it)`);
        }
    }

    console.log(`\n${_passed} passed, ${_failed} failed`);
    process.exit(_failed > 0 ? 1 : 0);
}

run().catch((err) => {
    console.log(`  FAIL  (harness) uncaught: ${err && err.stack ? err.stack : err}`);
    console.log(`\n${_passed} passed, ${_failed + 1} failed`);
    process.exit(1);
});
