// tests/test_audit_history_panel.js
//
// Approval-surface slice T3 -- the confinement DECISION-HISTORY panel (spec
// docs/superpowers/specs/2026-07-24-approval-surface-ui-design.md sec 3.3).
//
// T1 completed the audit stream (decision outcomes + pointed grants + the
// GET /api/engine-rebuild/audit route); this panel is the only surface that
// makes it visible. The affordance is ALWAYS visible -- unlike the grants
// chip, which correctly hides at zero standing grants. That asymmetry is the
// whole point: a consumed once-grant leaves NO chip but DOES leave history,
// and that exact confusion is why the panel exists.
//
// What is invisible in normal use, and therefore the reason this file exists:
//
//   BADGE COMPLETENESS. T1 emits a WIDER outcome-token set than the spec's
//   prose list (`accepted:once`, `interrupted` and `granted:pointed` are real
//   -- agent_runner.py:489-529 + audit_hooks.py:62). Every token must reach
//   its OWN badge text; collapsing session/project/once into one "approved"
//   would read as correct in a screenshot and lose the consent distinction
//   that the whole T2 modifier redesign exists to make. Group 2 is one case
//   per emitted row shape, and group 2.X asserts the twelve are DISTINCT.
//
//   EXPANSION IS AN INTERACTION, NOT A RENDER. Group 4 asserts the recorded
//   `reason` is ABSENT before the expand is triggered and present after.
//   Reading the text out of the DOM without triggering the expand would pass
//   whether or not the toggle is wired at all -- measured on T2, where four
//   DOM assertions stayed green under the very module-scope refactor they
//   were written to catch and only the POST-body one failed. Mutation proof
//   (d) is the enforcer.
//
//   HETEROGENEOUS ROW SHAPES. `AuditLog.entries()` returns RAW rows of two
//   different shapes in one list: `record` rows (tier / promoted / reason /
//   resolved_path / decision_outcome) and `record_tamper` rows (event /
//   entries -- NO tier at all). Group 8 proves a tamper row badges correctly
//   and does not crash or blank the renderer.
//
// Harness note: audit-history-panel.js is a CLASSIC script (an IIFE that
// assigns window.AuditHistoryPanel), like the active-grants-indicator it
// mirrors -- so this file uses the plain eval loader of
// tests/test_hover_tray_copy_reference_fidelity.js, with NO export-strip. The
// DOM shim itself is the nested/parsing shim from
// tests/test_approval_card_modifier.js: a REAL innerHTML parser is required,
// because mutation proof (b) (render `reason` through innerHTML) can only be
// discriminated from textContent rendering if the shim actually parses markup
// into element nodes.
//
// Run: node tests/test_audit_history_panel.js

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
// Copy + badge vocabulary under test.
//
// EM-DASH SWEEP 2026-07-26. Two strings in this file lost an em dash: the
// `accepted:once` badge (was "approved — once") and the unresolved empty state
// (was "No active session — start a chat and take an action."). T3 shipped both
// with a real em dash because the spec's wording register used one. The rule on
// the approval surface is now the CHARACTER, banned outright -- a mechanical
// test cannot judge whether a given dash carries grammar, and the one that was
// removed on 2026-07-25 was removed precisely because it did. The sweep that
// enforces it across BOTH components lives in
// tests/test_approval_steer_vocabulary.js group 7.
//
// The once badge is the more interesting of the two: dropping the dash made
// `approved` a strict prefix of a SECOND badge in this table (it already was of
// "approved + session"), so the exact-match rule group 2 relies on is now
// load-bearing in one more place. 2.X is what keeps them distinct.
// ----------------------------------------------------------------------

const EMPTY_COPY = 'No decisions recorded this session.';
// D1(e): the panel used to render EMPTY_COPY for BOTH "this session decided
// nothing" and "no session id could be resolved". That conflation is what let a
// CRITICAL failure read as normal behavior for a whole slice -- the panel said
// "nothing happened" while the server held every decision. The two states now
// say different things, and group 10 asserts they are not the same string.
const UNRESOLVED_COPY = 'No active session. Start a chat and take an action.';

const BADGE = {
    cardShown: 'card shown',
    approved: 'approved',
    approvedOnce: 'approved once',
    approvedSession: 'approved + session',
    approvedProject: 'approved + project',
    denied: 'denied',
    // D3: the button the user clicks now says "Deny with instructions", so the
    // history must not report a word they never chose. `denied` and
    // `denied with instructions` read as ONE refusal family with two members:
    // both refused the call, one added direction. The SERVER token is still
    // `steered` (agent_runner.py) -- only the display text moved.
    //
    // Copy pass 2026-07-25: the dash left both halves of that pair at once (it
    // was "denied — with instruction") and "instruction" went plural, matching
    // the button word for word. tests/test_approval_steer_vocabulary.js is the
    // tripwire that fails when only one half moves.
    steered: 'denied with instructions',
    interrupted: 'interrupted',
    pointed: 'granted by pointing',
    // The label is the one the SHIPPING product already uses for this exact
    // concept: js/components/mode-exit-digest.js:21 renders
    // "<n> auto-ran (would have asked)", and AuditLog.digest's docstring names
    // that string as the established UI label for the promoted-SAFE_AUTO count
    // it deliberately keeps. Two words for one meaning is how a vocabulary
    // rots, so the panel says what the digest says.
    autoRan: 'auto-ran (would have asked)',
    blocked: 'blocked',
    tamper: 'tamper reverted',
    remembered: 'remembered',
};

// ----------------------------------------------------------------------
// DOM shim -- nested-capable, with a real (small) HTML parser behind the
// innerHTML setter. Ported from tests/test_approval_card_modifier.js.
// ----------------------------------------------------------------------

const _byId = Object.create(null);
const VOID_TAGS = new Set(['input', 'br', 'img', 'hr', 'meta', 'link', 'source']);

function _decode(s) {
    return String(s)
        .replace(/&lt;/g, '<')
        .replace(/&gt;/g, '>')
        .replace(/&quot;/g, '"')
        .replace(/&#39;/g, "'")
        .replace(/&#(\d+);/g, (_m, d) => String.fromCharCode(Number(d)))
        .replace(/&amp;/g, '&');
}

function textNode(data) {
    return {
        nodeType: 3,
        nodeName: '#text',
        data: String(data),
        parentNode: null,
        get textContent() { return this.data; },
    };
}

function makeElement(tag) {
    const el = {
        tagName: String(tag).toUpperCase(),
        nodeType: 1,
        nodeName: String(tag).toUpperCase(),
        value: '',
        title: '',
        type: '',
        hidden: false,
        parentNode: null,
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
        get classList() {
            const set = this._classes;
            return {
                add: (...a) => a.forEach((x) => set.add(x)),
                remove: (...a) => a.forEach((x) => set.delete(x)),
                contains: (x) => set.has(x),
            };
        },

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
        removeChild(child) {
            let i = this.childNodes.indexOf(child);
            if (i !== -1) this.childNodes.splice(i, 1);
            i = this.children.indexOf(child);
            if (i !== -1) this.children.splice(i, 1);
            child.parentNode = null;
            return child;
        },
        contains(node) {
            if (node === this) return true;
            for (const c of this.children) if (c.contains && c.contains(node)) return true;
            return false;
        },
        // Group 11 (the D2 right-edge clamp) is the only group that needs real
        // geometry, and it needs it on TWO elements at once -- the button being
        // anchored to and the panel being measured. `_rect`, when set by a test,
        // is what the component reads; everything else keeps the zero rect the
        // other groups have always seen.
        getBoundingClientRect() {
            if (this._rect) return this._rect;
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
        set innerHTML(v) {
            this.childNodes = [];
            this.children = [];
            if (v) parseHTML(v).forEach((n) => this.appendChild(n));
        },
        get innerHTML() { return this.childNodes.map(_serialize).join(''); },

        querySelector(sel) { return _select(this, sel, false); },
        querySelectorAll(sel) { return _select(this, sel, true); },

        addEventListener(ev, fn) { (this._listeners[ev] = this._listeners[ev] || []).push(fn); },
        removeEventListener(ev, fn) {
            if (this._listeners[ev]) this._listeners[ev] = this._listeners[ev].filter((f) => f !== fn);
        },
        focus() { this._focused = true; },
        dispatch(ev, data) {
            const handlers = (this._listeners[ev] || []).slice();
            const eventObj = Object.assign(
                { type: ev, target: this, preventDefault() {}, stopPropagation() {} },
                data || {},
            );
            handlers.forEach((fn) => fn(eventObj));
        },
    };
    // `id` as an accessor so BOTH `el.id = 'x'` and setAttribute('id', 'x')
    // register with document.getElementById (the component may use either).
    Object.defineProperty(el, 'id', {
        get() { return this._id; },
        set(v) { this._id = String(v); this._attributes.id = this._id; _byId[this._id] = this; },
        configurable: true,
        enumerable: true,
    });
    return el;
}

function _serialize(node) {
    if (node.nodeType === 3) return node.data;
    const t = node.tagName.toLowerCase();
    return `<${t}>${node.childNodes.map(_serialize).join('')}</${t}>`;
}

const TAG_RE = /<(\/?)([a-zA-Z][^\s/>]*)((?:[^>"']|"[^"]*"|'[^']*')*)>/g;
const ATTR_RE = /([a-zA-Z_:][-a-zA-Z0-9_:.]*)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+))/g;

function parseHTML(html) {
    const frag = makeElement('#fragment');
    const stack = [frag];
    let last = 0;
    let m;
    TAG_RE.lastIndex = 0;
    while ((m = TAG_RE.exec(html)) !== null) {
        if (m.index > last) stack[stack.length - 1].appendChild(textNode(_decode(html.slice(last, m.index))));
        last = TAG_RE.lastIndex;
        const closing = m[1] === '/';
        const tag = m[2];
        const attrs = m[3] || '';
        if (closing) {
            if (stack.length > 1) stack.pop();
            continue;
        }
        const el = makeElement(tag);
        ATTR_RE.lastIndex = 0;
        let a;
        while ((a = ATTR_RE.exec(attrs)) !== null) {
            const raw = a[2] != null ? a[2] : (a[3] != null ? a[3] : a[4]);
            el.setAttribute(a[1], _decode(raw));
        }
        stack[stack.length - 1].appendChild(el);
        const selfClosing = /\/\s*$/.test(attrs) || VOID_TAGS.has(tag.toLowerCase());
        if (!selfClosing) stack.push(el);
    }
    if (last < html.length) stack[stack.length - 1].appendChild(textNode(_decode(html.slice(last))));
    return frag.childNodes.slice().map((n) => { n.parentNode = null; return n; });
}

function _parseCompound(part) {
    const spec = { tag: null, id: null, classes: [], attrs: [] };
    let rest = part;
    rest = rest.replace(/\[([^\]=]+)(?:=(?:"([^"]*)"|'([^']*)'|([^\]]*)))?\]/g, (_m, k, d, s, u) => {
        spec.attrs.push({ name: k.trim(), value: d != null ? d : (s != null ? s : (u != null ? u : null)) });
        return '';
    });
    const tokens = rest.match(/[#.]?[^#.]+/g) || [];
    tokens.forEach((t) => {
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
    if (all) return current;
    return current.length ? current[0] : null;
}

// ----------------------------------------------------------------------
// Globals the component reaches for
// ----------------------------------------------------------------------

const _docBody = makeElement('body');
const _mountRoot = makeElement('span');
_mountRoot.id = 'audit-history-root';
_docBody.appendChild(_mountRoot);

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

// The fetch stub. `calls` is the behavioral discriminator for assertion 9
// (re-open must RE-FETCH -- a cache would leave the count at 1).
const fetchState = { calls: [], payload: { entries: [] }, mode: 'ok' };
global.fetch = (url) => {
    fetchState.calls.push(url);
    if (fetchState.mode === 'reject') return Promise.reject(new Error('network down'));
    if (fetchState.mode === 'notok') {
        return Promise.resolve({ ok: false, json: () => Promise.resolve({}) });
    }
    const payload = fetchState.payload;
    return Promise.resolve({ ok: true, json: () => Promise.resolve(payload) });
};

// D1: the shared resolver reads localStorage for its chat-stamped reload entry.
const _store = Object.create(null);
global.localStorage = {
    getItem: (k) => (Object.prototype.hasOwnProperty.call(_store, k) ? _store[k] : null),
    setItem: (k, v) => { _store[k] = String(v); },
    removeItem: (k) => { delete _store[k]; },
};

// D2: the clamp reads the viewport width. Group 11 reassigns this per case.
global.innerWidth = 1536;

global.window = global;

// ----------------------------------------------------------------------
// Load the REAL components (classic IIFE scripts -- plain eval, no strip)
//
// LOAD ORDER IS THE CONTRACT. session-identity.js and viewport-anchor.js must
// both be evaluated BEFORE the panel, exactly as index.html wires them: the
// panel resolves its session through window.HRSessionIdentity and places itself
// through window.HRViewportAnchor, so a panel that loaded first would see
// undefined for either. Loading them in the real order here means a regression
// in that ordering is visible to this suite rather than only in a browser.
//
// viewport-anchor.js joined this list in the window-race slice, when group 11's
// clamp moved OUT of this component and into the shared module the sibling
// grants panel also consumes. Group 11's assertions are unchanged -- they pin
// the panel's resulting `style.left`, which is behaviour and survives the
// extraction; what changed is only which files this harness has to stand up to
// reproduce the browser. (The panel degrades to unpositioned rather than
// throwing when the module is absent, which is precisely why the omission
// showed up as a NaN offset here instead of a crash.)
// ----------------------------------------------------------------------

const PROJECT_ROOT = path.join(__dirname, '..');
const identityPath = path.join(PROJECT_ROOT, 'js', 'components', 'session-identity.js');
const anchorPath = path.join(PROJECT_ROOT, 'js', 'components', 'viewport-anchor.js');
const componentPath = path.join(PROJECT_ROOT, 'js', 'components', 'audit-history-panel.js');

if (!fs.existsSync(identityPath)) {
    assert(false, '0.0 js/components/session-identity.js exists (shared resolver not created yet)');
    console.log(`\n${_passed} passed, ${_failed} failed`);
    process.exit(1);
}
eval(fs.readFileSync(identityPath, 'utf-8'));

if (!fs.existsSync(anchorPath)) {
    assert(false, '0.0b js/components/viewport-anchor.js exists (shared anchor not created yet)');
    console.log(`\n${_passed} passed, ${_failed} failed`);
    process.exit(1);
}
eval(fs.readFileSync(anchorPath, 'utf-8'));

if (!fs.existsSync(componentPath)) {
    assert(false, '0.1 js/components/audit-history-panel.js exists (component not created yet)');
    console.log(`\n${_passed} passed, ${_failed} failed`);
    process.exit(1);
}
eval(fs.readFileSync(componentPath, 'utf-8'));

assert(window.HRSessionIdentity && typeof window.HRSessionIdentity.resolve === 'function',
    '0.0 window.HRSessionIdentity is reachable and loaded BEFORE the panel');
assert(window.AuditHistoryPanel && typeof window.AuditHistoryPanel.open === 'function',
    '0.1 window.AuditHistoryPanel is reachable after eval');

// Every group EXCEPT group 10 exercises a RESOLVED session -- the normal case,
// and the only case in which "no decisions recorded this session" is the honest
// empty string. Publishing an identity here is what keeps those groups' empty-
// state assertions meaningful instead of silently re-testing the unresolved path.
window.currentChat = 'harness-chat.json';
window.HRSessionIdentity.publish('harness-session-id', 'harness-chat.json');

// ----------------------------------------------------------------------
// Fixtures + helpers
// ----------------------------------------------------------------------

const TS = '2026-07-24T10:11:12+00:00';

function recordRow(over) {
    // The FULL `record` row shape as AuditLog.record writes it -- every field,
    // not just the ones a given assertion reads (universal-tdd sec 7
    // anti-pattern 4: an incomplete mock hides structural assumptions).
    return Object.assign({
        ts: TS,
        mode: 'code',
        tool_name: 'file_write',
        tier: 'ASK_USER',
        never_auto: false,
        promoted: false,
        reason: 'outside the workspace',
        resolved_path: '/abs/away/x.py',
        a3_verdict: null,
        a3_reason: null,
        grant_applied: null,
        a3_substitution: null,
        a3_bypass_denied: false,
        a3_consult_status: null,
        decision_outcome: null,
    }, over || {});
}

function tamperRow(over) {
    // The `record_tamper` shape -- a DIFFERENT schema in the SAME list: no
    // tier, no decision_outcome, an `event` token and an `entries` array.
    return Object.assign({
        ts: TS,
        mode: 'code',
        tool_name: 'file_write',
        event: 'protected_tamper_restored',
        entries: [{ path: 'relay/roster.json', kind: 'protected', restored: true, displaced_content: 'junk' }],
    }, over || {});
}

const flush = () => new Promise((r) => setTimeout(r, 0));

function historyButton() {
    return _mountRoot.querySelector('.ahp-btn') || document.getElementById('audit-history-btn');
}

function panelEl() {
    return document.getElementById('audit-history-panel');
}

/** Serve `entries`, click the REAL history button open, and settle the fetch. */
async function openWith(entries, mode) {
    fetchState.payload = { entries: entries };
    fetchState.mode = mode || 'ok';
    const btn = historyButton();
    if (!btn) return null;
    btn.dispatch('click');
    await flush();
    await flush();
    return panelEl();
}

async function closePanel() {
    const btn = historyButton();
    if (btn) btn.dispatch('click');
    await flush();
}

const rowsOf = (panel) => (panel ? panel.querySelectorAll('.ahp-row') : []);
const badgeTextOf = (row) => {
    const b = row && row.querySelector('.ahp-badge-text');
    return b ? b.textContent : '(no .ahp-badge-text)';
};

/** The badge a single delivered row produces, end to end through the panel. */
async function badgeForSingle(entry) {
    const panel = await openWith([entry]);
    const rows = rowsOf(panel);
    const text = rows.length === 1 ? badgeTextOf(rows[0]) : `(expected 1 row, got ${rows.length})`;
    await closePanel();
    return { text, rows };
}

async function run() {
    // --- 1 -------------------------------------------------------------------
    console.log('\n1. the history affordance renders even with ZERO entries (always visible)');
    {
        const btn = historyButton();
        assert(btn !== null && btn !== undefined,
            '1.1 a .ahp-btn history button is mounted into #audit-history-root at init');
        assert(btn && btn.hidden !== true,
            '1.2 it is NOT hidden at zero entries (the grants chip hides; this must not -- '
            + 'a consumed once-grant leaves no chip but DOES leave history)');
        assert(btn && btn.tagName === 'BUTTON' && (btn.getAttribute('aria-label') || '').length > 0,
            '1.3 it is a real <button> carrying an aria-label (icon-only affordance)');

        const panel = await openWith([]);
        assert(panel !== null && panel.textContent.indexOf(EMPTY_COPY) !== -1,
            '1.4 opening it at zero entries renders the panel with the empty-state copy');
        await closePanel();
    }

    // --- 2 -------------------------------------------------------------------
    // ONE case per row shape the panel RENDERS. The token set was read at
    // source (agent_runner.py:489-529 -- denied / accepted / accepted:<scope> /
    // steered / interrupted; audit_hooks.py:62 -- granted:pointed) and is
    // WIDER than the spec's prose list.
    //
    // NOT every emitted shape is rendered: a natively-safe SAFE_AUTO row
    // (tier SAFE_AUTO, `promoted` falsy) is filtered out entirely and so has
    // no badge to assert -- group 2c owns that contract instead. This group is
    // therefore the RENDERED badge table, not the emitted-row table.
    console.log('\n2. the RENDERED badge table -- one case per rendered row shape, each its OWN text');
    const observed = {};
    {
        const cases = [
            ['2.1  ASK_USER card row, no decision_outcome', recordRow({}), BADGE.cardShown],
            ['2.2  decision_outcome "accepted"', recordRow({ decision_outcome: 'accepted' }), BADGE.approved],
            ['2.3  decision_outcome "accepted:once"', recordRow({ decision_outcome: 'accepted:once' }), BADGE.approvedOnce],
            ['2.4  decision_outcome "accepted:session"', recordRow({ decision_outcome: 'accepted:session' }), BADGE.approvedSession],
            ['2.5  decision_outcome "accepted:project"', recordRow({ decision_outcome: 'accepted:project' }), BADGE.approvedProject],
            ['2.6  decision_outcome "denied"', recordRow({ decision_outcome: 'denied' }), BADGE.denied],
            ['2.7  decision_outcome "steered"', recordRow({ decision_outcome: 'steered' }), BADGE.steered],
            ['2.8  decision_outcome "interrupted"', recordRow({ decision_outcome: 'interrupted' }), BADGE.interrupted],
            ['2.9  decision_outcome "granted:pointed"',
                recordRow({ decision_outcome: 'granted:pointed', tool_name: '(pointed)', grant_applied: 'reach:session' }),
                BADGE.pointed],
            ['2.10 SAFE_AUTO AND promoted', recordRow({ tier: 'SAFE_AUTO', promoted: true }), BADGE.autoRan],
            ['2.11 tier BLOCK', recordRow({ tier: 'BLOCK' }), BADGE.blocked],
            ['2.12 an `event` field (record_tamper shape)', tamperRow({}), BADGE.tamper],
            // The grant-application row: ASK_USER with a `grant_applied` and NO
            // decision_outcome. The literal tier rule would call it "card
            // shown", but it is the CONSEQUENCE of a card, not a second card --
            // the same line AuditLog.digest draws when it excludes these rows
            // from its card count (R1-a). The branch was flagged as a judgment
            // call at authoring and had zero coverage until now.
            ['2.13 a `grant_applied` row, no decision_outcome',
                recordRow({ grant_applied: 'reach:session' }), BADGE.remembered],
        ];
        // 2.14 / 2.15 close a gap a spec review surfaced (round 2, MINOR): the
        // component has TWO fallbacks, not one, and NEITHER had coverage --
        // which is also how the spec came to describe them as a single thing.
        //   _RECORDED  -- a LITERAL 'recorded', for a row matching no tier branch.
        //   the dynamic path -- an UNRECOGNISED decision_outcome SHOWS ITSELF
        //                       ("forward compatibility ... a history that quietly
        //                       mislabels an unknown decision is worse than one
        //                       that says a word the reader has to look up").
        // They are deliberately different behaviours. Kept OUT of `observed`:
        // the dynamic badge's text is whatever token arrives, so folding it into
        // the distinctness set would assert something about the fixture, not the
        // component.
        const fallbackCases = [
            ['2.14 an UNRECOGNISED decision_outcome shows ITSELF, not a generic label',
                recordRow({ decision_outcome: 'accepted:some_future_scope' }),
                'accepted:some_future_scope'],
            ['2.15 a row matching no tier branch falls back to the literal "recorded"',
                recordRow({ tier: 'SOMETHING_UNKNOWN' }), 'recorded'],
        ];
        for (const [label, entry, want] of fallbackCases) {
            const got = await badgeForSingle(entry);
            assert(got.text === want, `${label} -> badge "${want}" (got "${got.text}")`);
        }
        // The distinction itself, asserted directly: an unknown TOKEN must not
        // collapse onto the literal 'recorded' string. A single shared fallback
        // would satisfy 2.15 alone.
        {
            const unknownToken = await badgeForSingle(
                recordRow({ decision_outcome: 'accepted:some_future_scope' }));
            const noBranch = await badgeForSingle(recordRow({ tier: 'SOMETHING_UNKNOWN' }));
            assert(unknownToken.text !== noBranch.text,
                '2.16 the two fallbacks are DISTINCT -- an unknown token does not '
                + `collapse onto the literal "recorded" (got "${unknownToken.text}" vs "${noBranch.text}")`);
        }
        for (const [label, entry, want] of cases) {
            const got = await badgeForSingle(entry);
            observed[want] = got.text;
            assert(got.text === want, `${label} -> badge "${want}" (got "${got.text}")`);
        }

        // The anti-collapse enforcer. "Do not collapse session/project/once
        // into one 'approved'" is the named invariant; twelve identical-looking
        // exact-text assertions would still all pass if two of them happened to
        // map to the SAME string, so the distinctness is asserted directly.
        const rendered = Object.keys(observed).map((k) => observed[k]);
        assert(new Set(rendered).size === rendered.length,
            `2.X all thirteen badge texts are DISTINCT (got ${new Set(rendered).size} unique of ${rendered.length})`);
    }

    // --- 2b ------------------------------------------------------------------
    console.log('\n2b. a pointed grant gets its OWN row class (no card was ever shown)');
    {
        const panel = await openWith([recordRow({ decision_outcome: 'granted:pointed', tool_name: '(pointed)' })]);
        const rows = rowsOf(panel);
        assert(rows.length === 1 && rows[0]._classes.has('ahp-row-pointed'),
            '2b.1 the granted:pointed row carries .ahp-row-pointed (visually distinct from '
            + 'decisions the user was ASKED about -- "pointing IS the grant")');
        await closePanel();
    }

    // --- 2c ------------------------------------------------------------------
    // The panel is a DECISION history, and a natively-safe read is not a
    // decision. `_audit_record` fires on essentially every dispatched tool
    // (tool_dispatcher.py:384) and every allowlisted tool resolves to
    // tier=SAFE_AUTO with `promoted` unset (permission_engine.py:712-716), so
    // rendering them buries the handful of rows the panel exists to show under
    // every routine file read of the session.
    //
    // This is not a new policy invented at the UI: AuditLog.digest() already
    // excludes exactly this row shape, on purpose and by docstring ("Natively-
    // safe reads are excluded on purpose"). The filter makes the panel agree
    // with the count the product already shows the user.
    //
    // PROMOTED SAFE_AUTO rows STILL RENDER -- those are "what autonomy
    // enabled", the signal digest deliberately KEEPS. The discrimination is on
    // `promoted`, not on tier, and 2c.3 is what proves it: a filter that
    // dropped all SAFE_AUTO rows would satisfy 2c.1/2c.2 and still be wrong.
    console.log('\n2c. natively-safe SAFE_AUTO rows are FILTERED OUT; promoted ones are not');
    {
        const panel = await openWith([
            recordRow({ tool_name: 'promoted_one', tier: 'SAFE_AUTO', promoted: true }),
            recordRow({ tool_name: 'routine_read', tier: 'SAFE_AUTO', promoted: false }),
            recordRow({ tool_name: 'a_decision', decision_outcome: 'denied' }),
        ]);
        const tools = rowsOf(panel).map((r) => {
            const t = r.querySelector('.ahp-tool');
            return t ? t.textContent : '(no .ahp-tool)';
        });
        assert(tools.length === 2,
            `2c.1 three delivered rows render as TWO (got ${tools.length}: ${JSON.stringify(tools)})`);
        assert(tools.indexOf('routine_read') === -1,
            `2c.2 the natively-safe SAFE_AUTO row is NOT RENDERED AT ALL (got ${JSON.stringify(tools)})`);
        assert(tools.indexOf('promoted_one') !== -1
            && badgeTextOf(rowsOf(panel)[0]) === BADGE.autoRan,
            `2c.3 the PROMOTED SAFE_AUTO row still renders and badges "${BADGE.autoRan}" `
            + '-- the filter discriminates on `promoted`, not on tier');
        assert(tools.indexOf('a_decision') !== -1,
            '2c.4 the ordinary decision row is untouched by the filter');
        await closePanel();

        // A session of nothing but routine reads must reach the QUIET empty
        // state, not a panel with a header and a void under it.
        const p2 = await openWith([
            recordRow({ tool_name: 'read_a', tier: 'SAFE_AUTO', promoted: false }),
            recordRow({ tool_name: 'read_b', tier: 'SAFE_AUTO', promoted: false }),
        ]);
        assert(p2 && rowsOf(p2).length === 0,
            `2c.5 a list of ONLY natively-safe rows renders zero rows (got ${p2 ? rowsOf(p2).length : 'no panel'})`);
        assert(p2 && p2.textContent.indexOf(EMPTY_COPY) !== -1,
            '2c.6 ... and falls through to the empty-state copy, never a blank panel');
        await closePanel();
    }

    // --- 3 -------------------------------------------------------------------
    console.log('\n3. reviewer status renders where a consult ran, and ONLY there');
    {
        const panel = await openWith([
            recordRow({ tool_name: 'reviewed_one', a3_verdict: 'allow', a3_consult_status: 'verdict' }),
            recordRow({ tool_name: 'failed_one', a3_consult_status: 'failed_after_failover:timeout' }),
            recordRow({ tool_name: 'no_consult_one', a3_consult_status: 'not_in_band' }),
            // The SECOND half of the two-branch OR in _reviewerTextFor. Only
            // the `failed_after_failover` prefix was covered, so a regression
            // in the `advisory_failed` half shipped green.
            recordRow({ tool_name: 'advisory_failed_one', a3_consult_status: 'advisory_failed:parse' }),
        ]);
        const rows = rowsOf(panel);
        assert(rows.length === 4, `3.0 (sanity) four rows rendered (got ${rows.length})`);
        const rev = (i) => {
            const r = rows[i] && rows[i].querySelector('.ahp-reviewer');
            return r ? r.textContent : null;
        };
        assert(rev(0) === 'reviewed: allow',
            `3.1 a row with an A3 verdict reads "reviewed: allow" (got ${JSON.stringify(rev(0))})`);
        assert(rev(1) === 'reviewer unavailable',
            `3.2 a consult that failed after failover reads "reviewer unavailable" (got ${JSON.stringify(rev(1))})`);
        assert(rev(2) === null,
            `3.3 a row where NO consult ran renders no .ahp-reviewer at all (got ${JSON.stringify(rev(2))})`);
        assert(rev(3) === 'reviewer unavailable',
            '3.4 an ADVISORY consult that failed reads "reviewer unavailable" too -- the other '
            + `half of the same OR, previously uncovered (got ${JSON.stringify(rev(3))})`);
        await closePanel();
    }

    // --- 4 -------------------------------------------------------------------
    // The interaction, not the render. See the file header: a DOM assertion
    // that merely reads the text out would pass whether or not the expand is
    // wired at all. Mutation proof (d) is the enforcer for THIS group.
    console.log('\n4. the row detail EXPANDS -- the reason is absent before, present after');
    {
        const REASON = 'user resolved the approval card: denied';
        const panel = await openWith([recordRow({ decision_outcome: 'denied', reason: REASON })]);
        const row = rowsOf(panel)[0];
        assert(row !== undefined, '4.0 (sanity) the row rendered');

        assert(row && row.querySelector('.ahp-detail') === null,
            '4.1 BEFORE the expand: no .ahp-detail exists in the row');
        assert(row && row.textContent.indexOf(REASON) === -1,
            '4.2 BEFORE the expand: the recorded reason text is NOT in the row at all '
            + '(a reason rendered always-visible would make this whole group vacuous)');

        const toggle = row && row.querySelector('.ahp-row-main');
        assert(toggle !== null && toggle !== undefined,
            '4.3 the row exposes a .ahp-row-main <button> as the expand control (keyboard-reachable)');
        assert(toggle && toggle.getAttribute('aria-expanded') === 'false',
            '4.4 it reports aria-expanded="false" while collapsed');

        if (toggle) toggle.dispatch('click');

        const detail = row && row.querySelector('.ahp-detail');
        assert(detail !== null && detail !== undefined,
            '4.5 AFTER the expand: .ahp-detail exists');
        assert(detail && detail.hidden !== true && detail.textContent.indexOf(REASON) !== -1,
            '4.6 AFTER the expand: the detail is visible and shows the recorded reason text');
        assert(toggle && toggle.getAttribute('aria-expanded') === 'true',
            '4.7 ... and aria-expanded flipped to "true"');

        if (toggle) toggle.dispatch('click');
        const detail2 = row && row.querySelector('.ahp-detail');
        assert(detail2 && detail2.hidden === true && toggle.getAttribute('aria-expanded') === 'false',
            '4.8 clicking again COLLAPSES it again (a real toggle, not a one-way reveal)');
        await closePanel();
    }

    // --- 5 -------------------------------------------------------------------
    console.log('\n5. NEWEST-FIRST ordering is preserved exactly as the route delivered it');
    {
        const delivered = ['newest', 'middle', 'oldest'];
        const panel = await openWith(delivered.map((n) => recordRow({ tool_name: n })));
        const rendered = rowsOf(panel).map((r) => {
            const t = r.querySelector('.ahp-tool');
            return t ? t.textContent : '(no .ahp-tool)';
        });
        assert(rendered.join(',') === delivered.join(','),
            `5.1 the rendered row order matches the delivered order (got ${JSON.stringify(rendered)}) `
            + '-- the route already sorts newest-first; the panel must not re-order it');
        await closePanel();
    }

    // --- 6 -------------------------------------------------------------------
    // Lens 3: `reason` and `resolved_path` are model/tool-derived. Nothing may
    // round-trip through innerHTML. The shim parses markup for real, so an
    // innerHTML render produces a SCRIPT element and LOSES the literal tags
    // from textContent -- which is exactly what makes this discriminating.
    console.log('\n6. untrusted strings render as TEXT, never as markup (lens 3)');
    {
        const XSS = '<script>alert(1)</script>';
        const panel = await openWith([recordRow({ reason: 'boom ' + XSS, resolved_path: '/tmp/' + XSS })]);
        const row = rowsOf(panel)[0];
        const toggle = row && row.querySelector('.ahp-row-main');
        if (toggle) toggle.dispatch('click');

        const detail = row && row.querySelector('.ahp-detail');
        assert(detail && detail.textContent.indexOf(XSS) !== -1,
            '6.1 the reason renders the <script> tags as LITERAL TEXT (textContent-built)');
        assert(row && row.querySelectorAll('script').length === 0,
            '6.2 no <script> ELEMENT was created anywhere in the row');

        const target = row && row.querySelector('.ahp-target');
        assert(target && target.textContent.indexOf(XSS) !== -1,
            '6.3 the resolved_path label is textContent-built too (the other untrusted sink)');
        assert(panel && panel.querySelectorAll('script').length === 0,
            '6.4 ... and the panel as a whole contains no <script> element');
        await closePanel();
    }

    // --- 7 -------------------------------------------------------------------
    console.log('\n7. the empty state covers BOTH an empty session and a failed fetch');
    {
        const panel = await openWith([]);
        assert(panel && panel.textContent.indexOf(EMPTY_COPY) !== -1,
            '7.1 an EMPTY entries list renders the quiet empty-state copy');
        assert(panel && rowsOf(panel).length === 0, '7.2 ... and no rows');
        await closePanel();

        let threw = null;
        try {
            const p2 = await openWith([], 'reject');
            assert(p2 && p2.textContent.indexOf(EMPTY_COPY) !== -1,
                '7.3 a REJECTED fetch (audit log unbound / network down) renders the same empty state');
        } catch (err) {
            threw = err;
        }
        assert(threw === null, `7.4 a failed fetch throws nothing into the caller (got ${threw})`);
        await closePanel();

        const p3 = await openWith([], 'notok');
        assert(p3 && p3.textContent.indexOf(EMPTY_COPY) !== -1,
            '7.5 a non-OK HTTP response renders the empty state too (never a blocked UI)');
        await closePanel();
    }

    // --- 8 -------------------------------------------------------------------
    console.log('\n8. a record_tamper-shaped row (NO tier) badges and does not crash the renderer');
    {
        // Deliberately INTERLEAVED with normal rows: the renderer must survive
        // two schemas in ONE list, which is what entries() actually returns.
        const panel = await openWith([
            recordRow({ tool_name: 'before_tamper', decision_outcome: 'denied' }),
            tamperRow({}),
            recordRow({ tool_name: 'after_tamper', decision_outcome: 'accepted' }),
        ]);
        const rows = rowsOf(panel);
        assert(rows.length === 3,
            `8.1 all three rows render -- the tamper row does not blank the list (got ${rows.length})`);
        assert(rows.length === 3 && badgeTextOf(rows[1]) === BADGE.tamper,
            `8.2 the tamper row badges "${BADGE.tamper}" (got "${rows.length === 3 ? badgeTextOf(rows[1]) : 'n/a'}")`);
        assert(rows.length === 3 && badgeTextOf(rows[0]) === BADGE.denied
            && badgeTextOf(rows[2]) === BADGE.approved,
            '8.3 its neighbours are unaffected (defensive field-keying, not a uniform schema)');
        const toggle = rows.length === 3 && rows[1].querySelector('.ahp-row-main');
        let tamperThrew = null;
        try { if (toggle) toggle.dispatch('click'); } catch (err) { tamperThrew = err; }
        assert(tamperThrew === null,
            `8.4 expanding a tamper row (which has NO "reason" field) throws nothing (got ${tamperThrew})`);
        await closePanel();
    }

    // --- 9 -------------------------------------------------------------------
    // The behavioral discriminator for ADR-026 view-over-canonical-state: a
    // local cache would leave the call count at 1 while every DOM assertion
    // above still passed.
    console.log('\n9. re-opening RE-FETCHES (fetch-on-open every time, no local cache)');
    {
        fetchState.calls.length = 0;
        await openWith([recordRow({ decision_outcome: 'denied' })]);
        assert(fetchState.calls.length === 1,
            `9.1 the first open fetches exactly once (got ${fetchState.calls.length})`);
        assert(fetchState.calls[0] && fetchState.calls[0].indexOf('/api/engine-rebuild/audit') === 0,
            `9.2 it hits the T1 audit route (got ${JSON.stringify(fetchState.calls[0])})`);
        await closePanel();

        await openWith([recordRow({ decision_outcome: 'denied' })]);
        assert(fetchState.calls.length === 2,
            `9.3 RE-opening fetches AGAIN -- no cache (got ${fetchState.calls.length} total calls)`);
        await closePanel();
    }

    // --- 10 ------------------------------------------------------------------
    // D1(e). The defect this closes is not "the panel showed the wrong rows" --
    // it is that the panel said "nothing happened" when the truth was "I lost
    // the session id". One string for two facts is why a CRITICAL failure read
    // as normal behavior for an entire slice, and why the smoke could only reach
    // the empty state THROUGH the bug (handback §3.5).
    //
    // Mutation proof (b) collapses these two states back onto one string; 10.3
    // is what must go red.
    console.log('\n10. UNRESOLVED and EMPTY are different facts and say different things');
    {
        // Force the unresolved state through the real resolver: no live global,
        // no pending card, and no chat to fall back on.
        //
        // D4 FIXTURE UPDATE (behavior change, not a weakened assertion). This
        // case used to set `currentChat = 'a-different-chat.json'` -- enough to
        // miss the resolver's chat-stamped store bound, and therefore enough to
        // be unresolvable back when a session id was the panel's only way to ask
        // a question. It is not enough any more: with a chat in hand the panel
        // asks the route BY CHAT and the server resolves it to the same id the
        // writer used, so an empty list there is the honest quiet case, not a
        // lost identity. Genuinely unresolvable now means having NEITHER, which
        // is what this fixture states -- the assertions below are unchanged.
        window.activeAgenticSessionId = null;
        window.currentChat = '';

        const unresolved = await openWith([]);
        assert(unresolved && unresolved.textContent.indexOf(UNRESOLVED_COPY) !== -1,
            `10.1 with no resolvable session the panel renders "${UNRESOLVED_COPY}"`);
        assert(unresolved && unresolved.textContent.indexOf(EMPTY_COPY) === -1,
            '10.2 ... and does NOT claim the session recorded nothing -- the server may hold '
            + 'every decision; the panel simply cannot say which session is current');
        await closePanel();

        // Back to a resolvable session. The SAME zero-row payload must now read
        // as the genuinely-quiet case.
        window.currentChat = 'harness-chat.json';
        window.HRSessionIdentity.publish('harness-session-id', 'harness-chat.json');

        const empty = await openWith([]);
        assert(empty && empty.textContent.indexOf(EMPTY_COPY) !== -1,
            '10.3a a RESOLVED session with zero decisions renders the quiet empty copy');
        assert(empty && empty.textContent.indexOf(UNRESOLVED_COPY) === -1,
            '10.3b ... and not the unresolved copy');
        await closePanel();

        assert(EMPTY_COPY !== UNRESOLVED_COPY,
            '10.3 the two copies are DISTINCT STRINGS -- asserted directly, because 10.1 and '
            + '10.3a would both pass if the component rendered one shared string for both states');
        assert(UNRESOLVED_COPY.toLowerCase().indexOf('no decisions') === -1,
            '10.4 the unresolved copy never reads as "nothing happened" -- that phrasing is the '
            + 'exact false reassurance DEFECT-1 delivered to the user');
    }

    // --- 11 ------------------------------------------------------------------
    // D2. The outcome badge column IS this panel's contract, and it sits on the
    // panel's right edge. The panel was positioned `left: <button.left>` with a
    // fixed width and no clamp, so at a measured 1536px viewport it spanned
    // 1172 -> 1572: 36px off-screen, badges clipped, and no page scroll to
    // recover them (handback DEFECT-2). The CSS max-width could not save it --
    // a max-width constrains WIDTH, not the left offset it is placed at.
    //
    // Asserted at more than one viewport width on purpose: a single hardcoded
    // subtraction would satisfy one case and still overflow the others.
    // Mutation proof (c) removes the clamp; 11.1-11.3 must go red.
    console.log('\n11. the panel is CLAMPED inside the viewport -- the badge column stays reachable');
    {
        const GUTTER = 12;              // the CSS gutter: max-width: calc(100vw - 24px)
        const PANEL_W = 400;            // .ahp-panel width
        const btn = historyButton();
        const panel = panelEl();
        assert(panel !== null && panel !== undefined, '11.0 (sanity) the panel element exists');

        /** Place the button at `btnLeft` in a `vw`-wide viewport; return the panel's left. */
        async function leftAt(vw, btnLeft, panelW) {
            const w = panelW || PANEL_W;
            global.innerWidth = vw;
            window.innerWidth = vw;
            btn._rect = {
                top: 400, bottom: 422, left: btnLeft, right: btnLeft + 30, width: 30, height: 22,
            };
            panel._rect = {
                top: 428, bottom: 428 + 300, left: 0, right: w, width: w, height: 300,
            };
            await openWith([recordRow({ decision_outcome: 'denied' })]);
            const left = parseFloat(panel.style.left);
            await closePanel();
            return left;
        }

        // The exact geometry the smoke measured live.
        const l1536 = await leftAt(1536, 1172);
        assert(l1536 + PANEL_W <= 1536 - GUTTER,
            `11.1 at 1536px with the button at 1172, the panel's RIGHT edge stays inside the `
            + `viewport gutter (left ${l1536} + ${PANEL_W} <= ${1536 - GUTTER})`);

        const l1280 = await leftAt(1280, 1000);
        assert(l1280 + PANEL_W <= 1280 - GUTTER,
            `11.2 the same holds at 1280px (left ${l1280} + ${PANEL_W} <= ${1280 - GUTTER})`);

        const l1024 = await leftAt(1024, 900);
        assert(l1024 + PANEL_W <= 1024 - GUTTER,
            `11.3 ... and at 1024px (left ${l1024} + ${PANEL_W} <= ${1024 - GUTTER})`);

        // The clamp must SHIFT, not RE-ANCHOR. A fix that always right-aligned
        // the panel would satisfy 11.1-11.3 and detach the panel from its button
        // everywhere else, which is a new defect rather than a fix.
        const anchored = await leftAt(1536, 100);
        assert(anchored === 100,
            `11.4 with room to spare the panel stays anchored under its button, left-aligned `
            + `(expected 100, got ${anchored}) -- the clamp only engages on overflow`);

        // A viewport narrower than the panel: the CSS max-width shrinks the panel,
        // so the measured width shrinks with it. The clamp must not push the
        // panel off the LEFT edge while rescuing the right one.
        const narrow = await leftAt(380, 300, 356);
        assert(narrow >= GUTTER,
            `11.5 at 380px the panel is still on-screen at the left edge too `
            + `(left ${narrow} >= ${GUTTER}) -- clamping one edge must not sacrifice the other`);

        // Leave the shim as the other groups found it.
        btn._rect = null;
        panel._rect = null;
        global.innerWidth = 1536;
        window.innerWidth = 1536;
    }

    console.log(`\n${_passed} passed, ${_failed} failed`);
    process.exit(_failed > 0 ? 1 : 0);
}

run().catch((err) => {
    console.log(`  FAIL  (harness) uncaught: ${err && err.stack ? err.stack : err}`);
    console.log(`\n${_passed} passed, ${_failed + 1} failed`);
    process.exit(1);
});
