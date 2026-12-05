// tests/test_approval_card_modifier.js
//
// Approval-surface slice T2 -- the card MODIFIER redesign (spec
// docs/superpowers/specs/2026-07-24-approval-surface-ui-design.md sec 2.2).
//
// The card's three grant-scope buttons ([Allow once] [This session]
// [Remember for project]) are replaced by a decision row plus an OPTIONAL,
// DESELECTABLE, single-select remember-modifier row:
//
//     Remember: [This session] [For project]
//
// "Allow once" is deleted outright -- once IS what a bare Yes means. The wire
// contract is UNCHANGED: a Yes carrying a modifier POSTs
// {action:"accept", grant_scope:"session"|"project"}; a Yes without one POSTs
// no grant_scope at all.
//
// The two assertions that are invisible in normal use, and therefore the
// reason this file exists:
//
//   RIDER A (mechanism, not principle): clicking No -- or Reviewer's Choice --
//   AUTO-CLEARS the modifier BEFORE dispatch, and ONLY when a modifier was
//   actually active at that click does the dismissal copy say so
//   ("Denied this time -- nothing was remembered." /
//    "Ran once -- nothing was remembered."). A plain deny stays quiet. A
//   silently-ignored "For project" pill showing at decision time is the exact
//   consent mismatch this redesign targets, so the clear is proven AT DISPATCH
//   TIME (the fetch stub snapshots the modifier DOM state when the POST fires),
//   not merely after the fact.
//
//   SINGLE-SELECT + DESELECT: clicking the active modifier again clears it.
//
// Harness note: rebuild-approval-card.js is an ES MODULE
// (`export function renderApprovalCard`), so this file mirrors the
// export-strip + eval loader of tests/test_message_copy_clipboard_reference_fidelity.js
// rather than the classic-script pattern. The card builds itself through
// insertAdjacentHTML with NESTED elements (buttons inside rows inside the card
// root) and then queries them back by class, so the DOM shim below carries a
// REAL (small) HTML parser -- the flat "first div only" shims in the sibling
// card tests cannot exercise a button that lives two levels deep.
//
// Run: node tests/test_approval_card_modifier.js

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

// Copy under test.
//
// EM-DASH SWEEP 2026-07-26: all three of these strings lost an em dash. T2
// shipped them as "Denied this time — nothing was remembered." on the
// reasoning that the spec's wording register used a real em dash; the copy pass
// of 2026-07-25 then removed exactly one dash elsewhere on this card (the third
// button's, which the product owner read aloud as a run-on) and left these
// standing. The rule is now the CHARACTER, banned outright on this surface --
// see tests/test_approval_steer_vocabulary.js group 7, which sweeps every
// user-facing literal in both components rather than enumerating them.
//
// MANAGE_POINTER is capitalised and terminated because it is CONCATENATED after
// the scope confirmation: dropping its dash without adding a sentence boundary
// would have produced "Granted for this session manage in Grants", which the
// card's `role="status"` region announces verbatim. Group 10 pins the JOINED
// string, not the fragment -- a fragment assertion cannot see a run-on.
const DENY_NOTE = 'Denied this time. Nothing was remembered.';
const RC_ACCEPT_NOTE = 'Ran once. Nothing was remembered.';
const MANAGE_POINTER = 'Manage in Grants.';
const SESSION_CONFIRM_JOINED = 'Granted for this session. Manage in Grants.';
const PROJECT_CONFIRM_JOINED = 'Remembered for this project. Manage in Grants.';

// PART A -- the modifier row's persistent hint (exact text also pinned in
// tests/test_approval_steer_vocabulary.js group 6; asserted here because only a
// render can prove "present on every variant that shows the row").
const HINT_TEXT = "Grants the location. In Ask First you'll still be asked each time."
    + ' In auto modes the agent can proceed here without stopping.';
const HINT_FOOTNOTES = 'The A3 overseer can still independently review a promoted action.'
    + ' Session grants end with the session.';

// ----------------------------------------------------------------------
// DOM shim -- nested-capable. Elements are plain objects; the parser below
// builds a real tree from markup so querySelector finds descendants at any
// depth, exactly like the browser the card actually runs in.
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
        id: '',
        value: '',
        title: '',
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
            if (k === 'id') { this.id = val; _byId[val] = this; }
            if (k === 'style') {
                val.split(';').forEach((decl) => {
                    const i = decl.indexOf(':');
                    if (i === -1) return;
                    this.style[decl.slice(0, i).trim()] = decl.slice(i + 1).trim();
                });
            }
            if (k === 'value') this.value = val;
        },
        getAttribute(k) {
            return Object.prototype.hasOwnProperty.call(this._attributes, k) ? this._attributes[k] : null;
        },
        hasAttribute(k) { return Object.prototype.hasOwnProperty.call(this._attributes, k); },

        appendChild(child) {
            child.parentNode = this;
            this.childNodes.push(child);
            if (child.nodeType === 1) this.children.push(child);
            return child;
        },
        prepend(child) {
            child.parentNode = this;
            this.childNodes.unshift(child);
            if (child.nodeType === 1) this.children.unshift(child);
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
        remove() {
            _unregister(this);
            if (this.parentNode) this.parentNode.removeChild(this);
        },
        insertAdjacentElement(pos, node) {
            _insertAdjacentNodes(this, pos, [node]);
            return node;
        },
        insertAdjacentHTML(pos, html) {
            _insertAdjacentNodes(this, pos, parseHTML(html));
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
            this.childNodes.forEach((c) => _unregister(c));
            this.childNodes = [];
            this.children = [];
            if (v) parseHTML(v).forEach((n) => this.appendChild(n));
        },
        get innerHTML() {
            return this.childNodes.map(_serialize).join('');
        },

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
    return el;
}

function _unregister(node) {
    if (!node || node.nodeType !== 1) return;
    if (node.id && _byId[node.id] === node) delete _byId[node.id];
    (node.children || []).forEach(_unregister);
}

function _serialize(node) {
    if (node.nodeType === 3) return node.data;
    return `<${node.tagName.toLowerCase()}>${node.childNodes.map(_serialize).join('')}</${node.tagName.toLowerCase()}>`;
}

function _insertAdjacentNodes(target, pos, nodes) {
    if (pos === 'beforeend') {
        nodes.forEach((n) => target.appendChild(n));
        return;
    }
    if (pos === 'afterbegin') {
        nodes.slice().reverse().forEach((n) => target.prepend(n));
        return;
    }
    const parent = target.parentNode;
    if (!parent) { nodes.forEach((n) => target.appendChild(n)); return; }
    const at = (arr) => {
        const i = arr.indexOf(target);
        return i === -1 ? arr.length : (pos === 'beforebegin' ? i : i + 1);
    };
    nodes.forEach((n, k) => {
        n.parentNode = parent;
        parent.childNodes.splice(at(parent.childNodes) + k, 0, n);
        if (n.nodeType === 1) parent.children.splice(at(parent.children) + k, 0, n);
    });
}

// --- the small HTML parser --------------------------------------------------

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

// --- selector matching ------------------------------------------------------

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

global.document = {
    getElementById: (id) => _byId[id] || null,
    createElement: (tag) => makeElement(tag),
    createTextNode: (t) => textNode(t),
    body: makeElement('body'),
};

let _grantRefreshes = 0;
global.window = {
    ActiveGrantsIndicator: { refresh: () => { _grantRefreshes += 1; }, open: () => {}, close: () => {} },
};

// Every POST the card fires, with the modifier DOM state SNAPSHOTTED AT
// DISPATCH TIME -- the only way to prove rider A's "cleared BEFORE dispatch".
const posts = [];
let _watched = null;
global.fetch = async (url, opts) => {
    posts.push({
        url,
        body: JSON.parse((opts && opts.body) || '{}'),
        modifiersAtDispatch: _watched
            ? _watched.querySelectorAll('.rac-btn-modifier').map((b) => ({
                scope: b.getAttribute('data-scope'),
                pressed: b.getAttribute('aria-pressed'),
            }))
            : [],
    });
    return { ok: true, json: async () => ({ resolved: true }) };
};

// ----------------------------------------------------------------------
// Load the REAL component (export-strip + eval; it self-registers on window)
// ----------------------------------------------------------------------

const PROJECT_ROOT = path.join(__dirname, '..');
const componentPath = path.join(PROJECT_ROOT, 'js', 'components', 'rebuild-approval-card.js');
let src = fs.readFileSync(componentPath, 'utf-8');
src = src.replace(/^export\s+(function|const|let|var|class)\s+/gm, '$1 ');
src = src.replace(/^export\s*\{[\s\S]*?\}\s*;?\s*$/gm, '');
eval(src);

const RAC = global.window.RebuildApprovalCard;
assert(RAC && typeof RAC.renderApprovalCard === 'function',
    '0.1 renderApprovalCard is reachable after export-strip');

// ----------------------------------------------------------------------
// Fixtures
// ----------------------------------------------------------------------

function mountCard(overrides) {
    const container = makeElement('div');
    const data = Object.assign({
        session_id: 'S1',
        tool_use_id: 'tu-1',
        tool_name: 'file_write',
        input: { path: '/abs/away/x.py', content: 'hello' },
        decision_card_kind: 'reach',
        decision_resolved_path: '/abs/away',
        decision_reason: 'outside the workspace',
    }, overrides || {});
    RAC.renderApprovalCard(data, container);
    const card = container.children[container.children.length - 1];
    _watched = card;
    return { card, container };
}

function clickModifier(card, scope) {
    const btn = card.querySelector(`.rac-btn-modifier[data-scope="${scope}"]`);
    if (!btn) {
        // Degrade instead of throwing: during the RED run the toggles do not
        // exist yet, and an abort here would hide every later group's failure.
        assert(false, `(harness) no .rac-btn-modifier[data-scope="${scope}"] to click`);
        return null;
    }
    btn.dispatch('click');
    return btn;
}

const flush = () => new Promise((r) => setTimeout(r, 0));
const pressedScopes = (card) => card.querySelectorAll('.rac-btn-modifier')
    .filter((b) => b.getAttribute('aria-pressed') === 'true')
    .map((b) => b.getAttribute('data-scope'));
const statusText = (card) => {
    const s = card.querySelector('.rac-status');
    return s ? s.textContent : '';
};

async function run() {
    // --- 1 -----------------------------------------------------------------
    console.log('\n1. no "Allow once" button survives on either grant card kind');
    {
        const reach = mountCard({ decision_card_kind: 'reach' }).card;
        const egress = mountCard({ decision_card_kind: 'egress', tool_name: 'web_fetch' }).card;
        assert(reach.querySelectorAll('[data-scope="once"]').length === 0,
            '1.1 reach card renders NO [data-scope="once"] button');
        assert(egress.querySelectorAll('[data-scope="once"]').length === 0,
            '1.2 egress card renders NO [data-scope="once"] button');
        assert(reach.textContent.indexOf('Allow once') === -1,
            '1.3 the "Allow once" label is gone from the reach card entirely');
    }

    // --- 2 -----------------------------------------------------------------
    console.log('\n2. the modifier row is exactly session + project');
    {
        const { card } = mountCard({});
        const row = card.querySelector('.rac-modifier');
        const mods = card.querySelectorAll('.rac-btn-modifier');
        assert(row !== null, '2.1 a reach card renders a .rac-modifier row');
        assert(mods.length === 2, `2.2 exactly two modifier toggles render (got ${mods.length})`);
        assert(mods.map((b) => b.getAttribute('data-scope')).join(',') === 'session,project',
            '2.3 the toggles are data-scope session then project');
        assert(row && row.textContent.indexOf('Remember:') !== -1,
            '2.4 the row label reads "Remember:"');
        assert(mods.length === 2
            && mods[0].textContent.indexOf('This session') !== -1
            && mods[1].textContent.indexOf('For project') !== -1,
            '2.5 the toggle labels read "This session" / "For project"');
        assert(mods.every((b) => b.getAttribute('aria-pressed') === 'false'),
            '2.6 both toggles start UNSELECTED (the modifier is optional)');
    }

    // --- 3 -----------------------------------------------------------------
    console.log('\n3. the toggle is single-select AND deselectable');
    {
        const { card } = mountCard({});
        clickModifier(card, 'session');
        assert(pressedScopes(card).join(',') === 'session',
            '3.1 clicking a modifier marks it selected');
        clickModifier(card, 'session');
        assert(pressedScopes(card).length === 0,
            '3.2 clicking the ACTIVE modifier again CLEARS it (deselectable)');
        clickModifier(card, 'session');
        clickModifier(card, 'project');
        assert(pressedScopes(card).join(',') === 'project',
            '3.3 picking the other modifier deselects the first (single-select)');
    }

    // --- 4 -----------------------------------------------------------------
    console.log('\n4. Yes with NO modifier posts no grant_scope at all');
    {
        posts.length = 0;
        const { card } = mountCard({});
        card.querySelector('.rac-btn-yes').dispatch('click');
        await flush();
        assert(posts.length === 1, '4.1 Yes fires exactly one POST');
        assert(posts.length === 1 && posts[0].body.action === 'accept',
            '4.2 the POST carries action:"accept"');
        assert(posts.length === 1 && !('grant_scope' in posts[0].body),
            '4.3 a bare Yes body has NO grant_scope key (once IS what a bare Yes means)');
    }

    // --- 5 -----------------------------------------------------------------
    console.log('\n5. Yes + This session posts grant_scope "session"');
    {
        posts.length = 0;
        const { card } = mountCard({});
        clickModifier(card, 'session');
        card.querySelector('.rac-btn-yes').dispatch('click');
        await flush();
        assert(posts.length === 1 && posts[0].body.grant_scope === 'session',
            `5.1 Yes + This session POSTs grant_scope:"session" (got ${posts.length === 1 ? JSON.stringify(posts[0].body.grant_scope) : 'no post'})`);
        assert(posts.length === 1 && posts[0].body.action === 'accept',
            '5.2 it is still an accept, not a new action');
    }

    // --- 5b ----------------------------------------------------------------
    console.log('\n5b. Yes + For project posts grant_scope "project" (NOT "session")');
    {
        posts.length = 0;
        const { card } = mountCard({});
        clickModifier(card, 'project');
        card.querySelector('.rac-btn-yes').dispatch('click');
        await flush();
        assert(posts.length === 1 && posts[0].body.grant_scope === 'project',
            `5b.1 Yes + For project POSTs grant_scope:"project" (got ${posts.length === 1 ? JSON.stringify(posts[0].body.grant_scope) : 'no post'})`);
        assert(posts.length === 1 && posts[0].body.grant_scope !== 'session',
            '5b.2 the project toggle does NOT collapse to "session"');
    }

    // --- 6 -----------------------------------------------------------------
    console.log('\n6. No ignores the modifier AND clears it BEFORE dispatch (rider A)');
    {
        posts.length = 0;
        const { card } = mountCard({});
        clickModifier(card, 'project');
        card.querySelector('.rac-btn-no').dispatch('click');
        await flush();
        assert(posts.length === 1 && posts[0].body.action === 'deny',
            '6.1 No POSTs action:"deny"');
        assert(posts.length === 1 && !('grant_scope' in posts[0].body),
            '6.2 the deny body carries NO grant_scope');
        assert(posts.length === 1 && posts[0].modifiersAtDispatch.length === 2
            && posts[0].modifiersAtDispatch.every((m) => m.pressed === 'false'),
            '6.3 the modifier was already cleared in the DOM when the POST fired');
    }

    // --- 7 -----------------------------------------------------------------
    console.log("\n7. Reviewer's Choice ignores AND clears the modifier too");
    {
        posts.length = 0;
        const { card } = mountCard({ a3_recommendation: 'allow', a3_recommendation_reviewer: 'Grok' });
        clickModifier(card, 'session');
        card.querySelector('.rac-btn-rec').dispatch('click');
        await flush();
        assert(posts.length === 1 && posts[0].body.action === 'accept'
            && !('grant_scope' in posts[0].body),
            "7.1 Reviewer's Choice -> accept POSTs a plain accept, no grant_scope");
        assert(posts.length === 1 && posts[0].modifiersAtDispatch.every((m) => m.pressed === 'false'),
            "7.2 the modifier was cleared before the Reviewer's-Choice accept dispatched");

        posts.length = 0;
        const denyCard = mountCard({ a3_recommendation: 'refuse_recommend' }).card;
        clickModifier(denyCard, 'project');
        denyCard.querySelector('.rac-btn-rec').dispatch('click');
        await flush();
        assert(posts.length === 1 && posts[0].body.action === 'deny'
            && !('grant_scope' in posts[0].body),
            "7.3 Reviewer's Choice -> deny POSTs a plain deny, no grant_scope");
        assert(posts.length === 1 && posts[0].modifiersAtDispatch.every((m) => m.pressed === 'false'),
            "7.4 the modifier was cleared before the Reviewer's-Choice deny dispatched");
    }

    // --- 8 -----------------------------------------------------------------
    console.log('\n8. the "nothing was remembered" copy is CONDITIONAL on the deny path');
    {
        posts.length = 0;
        const withMod = mountCard({}).card;
        clickModifier(withMod, 'session');
        withMod.querySelector('.rac-btn-no').dispatch('click');
        await flush();
        assert(statusText(withMod).indexOf(DENY_NOTE) !== -1,
            '8.1 a deny WITH a modifier active states the dismissal copy plainly');

        posts.length = 0;
        const { card: plain, container } = mountCard({});
        plain.querySelector('.rac-btn-no').dispatch('click');
        await flush();
        assert(statusText(plain).indexOf('nothing was remembered') === -1,
            '8.2 a PLAIN deny renders no such copy (no standing noise)');
        assert(container.children.length === 0,
            '8.3 a plain deny keeps its current behavior: the card is removed outright');
    }

    // --- 8b ----------------------------------------------------------------
    console.log("\n8b. the Reviewer's-Choice ACCEPT path has its OWN conditional copy");
    {
        posts.length = 0;
        const withMod = mountCard({ a3_recommendation: 'allow' }).card;
        clickModifier(withMod, 'project');
        withMod.querySelector('.rac-btn-rec').dispatch('click');
        await flush();
        assert(statusText(withMod).indexOf(RC_ACCEPT_NOTE) !== -1,
            "8b.1 RC-accept WITH a modifier reads \"Ran once ... nothing was remembered.\"");
        assert(statusText(withMod).indexOf(DENY_NOTE) === -1,
            '8b.2 it does NOT reuse the deny copy (two distinct strings)');

        posts.length = 0;
        const { card: plainRc, container } = mountCard({ a3_recommendation: 'allow' });
        plainRc.querySelector('.rac-btn-rec').dispatch('click');
        await flush();
        assert(statusText(plainRc).indexOf('nothing was remembered') === -1,
            '8b.3 RC-accept with NO modifier renders no such copy');
        assert(container.children.length === 0,
            '8b.4 ... and keeps the plain dismiss behavior');
    }

    // --- 9 -----------------------------------------------------------------
    console.log('\n9. a plain (non-reach/egress) card has no modifier row at all');
    {
        const { card } = mountCard({ decision_card_kind: '', decision_resolved_path: '' });
        assert(card.querySelectorAll('.rac-modifier').length === 0,
            '9.1 no .rac-modifier row renders on a plain card');
        assert(card.querySelectorAll('.rac-btn-modifier').length === 0,
            '9.2 no modifier toggles render on a plain card');
        assert(card.querySelector('.rac-btn-yes') !== null && card.querySelector('.rac-btn-no') !== null,
            '9.3 the plain card still renders its Yes/No decision row');
    }

    // --- 10 ----------------------------------------------------------------
    console.log('\n10. a scope-accept confirmation names the scope AND points at Grants');
    {
        posts.length = 0;
        const { card } = mountCard({});
        clickModifier(card, 'session');
        card.querySelector('.rac-btn-yes').dispatch('click');
        await flush();
        const text = statusText(card);
        assert(text.indexOf('Granted for this session') !== -1,
            `10.1 the confirmation keeps the scope-named copy (got ${JSON.stringify(text)})`);
        assert(text.indexOf(MANAGE_POINTER) !== -1,
            '10.2 the confirmation gains the "Manage in Grants." pointer');
        assert(card.querySelectorAll('.rac-modifier').length === 0,
            '10.3 the modifier row is collapsed out of the confirmed card');

        posts.length = 0;
        const { card: proj } = mountCard({});
        clickModifier(proj, 'project');
        proj.querySelector('.rac-btn-yes').dispatch('click');
        await flush();
        assert(statusText(proj).indexOf('Remembered for this project') !== -1,
            '10.4 the project scope gets its own scope-named copy');
        assert(statusText(proj).indexOf(MANAGE_POINTER) !== -1,
            '10.5 ... with the same Grants pointer');

        // THE JOINED SENTENCE -- the assertion the em-dash sweep required.
        //
        // The pointer is a separate `.rac-manage-hint` span concatenated onto the
        // confirmation text, and the em dash between them WAS the sentence
        // boundary. Removing it without replacing it yields "Granted for this
        // session manage in Grants" -- which reads as a run-on and, because the
        // span carries `role="status"`, is ANNOUNCED as one. 10.2/10.5 above
        // cannot see that: a containment check on either half passes no matter
        // how the halves join. This is the assertion that can.
        assert(text.trim() === SESSION_CONFIRM_JOINED,
            `10.6 the session confirmation JOINS into "${SESSION_CONFIRM_JOINED}" `
            + `(got ${JSON.stringify(text.trim())}) -- two parseable sentences, no dash`);
        assert(statusText(proj).trim() === PROJECT_CONFIRM_JOINED,
            `10.7 ... and the project confirmation into "${PROJECT_CONFIRM_JOINED}" `
            + `(got ${JSON.stringify(statusText(proj).trim())})`);
    }

    // --- R (regression tripwires for two collisions the old scope row caused) -
    console.log('\nR. row-identity regressions (the old scope row shared BOTH classes)');
    {
        const { card } = mountCard({});
        const other = card.querySelector('.rac-btn-other');
        assert(other !== null && other.id === card.id + '-other-btn',
            'R.1 .rac-btn-other resolves to the REAL Other button, not a modifier toggle '
            + '(the old scope buttons carried rac-btn-other and shadowed it)');
        other.dispatch('click');
        const wrap = document.getElementById(card.id + '-steer');
        assert(wrap && wrap.style.display !== 'none' && other.textContent.indexOf('Send') !== -1,
            'R.2 clicking Other actually reveals the steer input and relabels to Send');

        const actions = card.querySelector('.rac-actions');
        assert(actions !== null && actions.querySelector('.rac-btn-yes') !== null,
            'R.3 .rac-actions resolves to the DECISION row (the modifier row must not '
            + 'carry rac-actions, or the loading/status swap lands on the wrong row)');

        // T2 CQ finding 1: R.1-R.3 ran only against the DEFAULT card kind (reach).
        // The id-lookup is card-kind-independent by construction, but the bug it
        // replaces was card-kind-SPECIFIC (it bit exactly the kinds that render a
        // scope row), so the other two kinds get their own assertions rather than
        // resting on a code-reading argument.
        const egressOther = mountCard({ decision_card_kind: 'egress', tool_name: 'web_fetch',
            decision_resolved_path: 'evil.example.com' }).card;
        const eo = egressOther.querySelector('.rac-btn-other');
        assert(eo !== null && eo.id === egressOther.id + '-other-btn',
            'R.4 the EGRESS card binds the real Other button too (the other kind that '
            + 'rendered a scope row, and so carried the same shadowing bug)');
        const plainOther = mountCard({ decision_card_kind: '', decision_resolved_path: '' }).card;
        const po = plainOther.querySelector('.rac-btn-other');
        assert(po !== null && po.id === plainOther.id + '-other-btn',
            'R.5 a PLAIN card (no modifier row at all) still binds its Other button');
    }

    // --- 11 ------------------------------------------------------------------
    // T2 CQ finding 2: the code comment states two open cards must not share a
    // modifier ("one shared variable would let the second card's pill silently
    // decide the first card's grant") -- a NAMED consent invariant with, until
    // now, no enforcer. A refactor hoisting activeModifier to module scope would
    // have shipped with all 45 prior assertions green. This is that enforcer.
    //
    // WHICH ASSERTION ACTUALLY ENFORCES IT (measured, not assumed -- Planner ran the
    // mutation): hoisting activeModifier to module scope reddens ONLY 11.4. The DOM
    // checks (11.1-11.3) still PASS under that mutation, because setModifier updates
    // each card's OWN button list from its own closure -- so the pressed-state stays
    // visually independent while the VALUE sent on the wire is shared. 11.4 (and the
    // 11.5 pairing) is therefore the load-bearing assertion; 11.1-11.3 document the
    // intent and guard the visual contract. Written down because the obvious way to
    // test "independence" is the DOM way, and the DOM way alone would ship green
    // against the exact refactor this group exists to catch.
    console.log('\n11. two open cards hold INDEPENDENT modifier state (named invariant)');
    {
        const a = mountCard({ tool_use_id: 'tu-A' }).card;
        const b = mountCard({ tool_use_id: 'tu-B' }).card;

        clickModifier(a, 'session');
        assert(pressedScopes(a).join(',') === 'session',
            "11.1 card A shows its own selection");
        assert(pressedScopes(b).length === 0,
            "11.2 card B is UNAFFECTED by card A's selection (module-scope state would "
            + "press B's toggle too)");

        clickModifier(b, 'project');
        assert(pressedScopes(a).join(',') === 'session',
            "11.3 selecting on B does not overwrite A's selection");

        const before = posts.length;
        a.querySelector('.rac-btn-yes').dispatch('click');
        await flush();
        assert(posts.length === before + 1 && posts[posts.length - 1].body.grant_scope === 'session',
            "11.4 card A's POST carries A's OWN scope on the wire, not B's");

        b.querySelector('.rac-btn-yes').dispatch('click');
        await flush();
        assert(posts[posts.length - 1].body.grant_scope === 'project',
            "11.5 card B's POST carries B's own scope -- the two never cross");
    }

    // --- 12 ----------------------------------------------------------------
    // PART A (approval-surface copy coherence, 2026-07-26) -- the hint line.
    //
    // WHY IT EXISTS. "Remember: [This session] [For project]" reads as
    // remembering the DECISION; it remembers the LOCATION. In Ask First the only
    // visible effect is calmer wording on the next card. In an auto mode it is
    // the difference between the agent stopping at a reach card and proceeding
    // without one -- so the row's consequence varies by mode more than its label
    // varies at all, and an unstated consequence there is a consent gap.
    //
    // WHY HERE AND NOT ONLY IN THE VOCABULARY SUITE. That suite pins the words
    // from source. Only a render can answer "on every card variant that shows
    // the row" -- 12.2/12.3 mount a reach card and an egress card, and 12.4
    // asserts the plain card (which has no row) grows no orphan hint.
    console.log('\n12. the modifier row carries its consequence on every variant showing it');
    {
        const reach = mountCard({ decision_card_kind: 'reach' }).card;
        const egress = mountCard({
            decision_card_kind: 'egress', tool_name: 'web_fetch',
            decision_resolved_path: 'evil.example.com',
        }).card;

        const hintOf = (c) => c.querySelector('.rac-modifier-hint');
        assert(hintOf(reach) !== null,
            '12.1 a REACH card renders a .rac-modifier-hint under its modifier row');
        assert(hintOf(reach) && hintOf(reach).textContent === HINT_TEXT,
            `12.2 its text is the agreed copy exactly (got ${JSON.stringify(
                hintOf(reach) ? hintOf(reach).textContent : null)})`);
        assert(hintOf(egress) !== null && hintOf(egress).textContent === HINT_TEXT,
            '12.3 an EGRESS card renders the SAME hint -- both grant-card kinds show the '
            + 'row, so both must state what it does');
        const plain = mountCard({ decision_card_kind: '', decision_resolved_path: '' }).card;
        assert(plain.querySelectorAll('.rac-modifier-hint').length === 0,
            '12.4 a PLAIN card renders no hint at all (no row to describe -- an orphan hint '
            + 'would describe an affordance that is not there)');

        // The a11y wiring, asserted as the ASSOCIATION rather than the presence
        // of two elements: a hint sitting beside the row is visual-only, and the
        // row is what a screen reader lands on.
        const row = reach.querySelector('.rac-modifier');
        const hint = hintOf(reach);
        assert(row && hint && hint.id.length > 0
            && row.getAttribute('aria-describedby') === hint.id,
            "12.5 the row's aria-describedby points AT the hint's id (got "
            + `${JSON.stringify(row ? row.getAttribute('aria-describedby') : null)} vs `
            + `${JSON.stringify(hint ? hint.id : null)})`);
        assert(hint && hint.getAttribute('title') === HINT_FOOTNOTES,
            '12.6 the two footnotes ride the hint as a title tooltip, verbatim');

        // Per-card ids. Two approval cards can be open at once (a parallel tool
        // batch cards each call); a shared describedby target would make one
        // card's row point into the other card's DOM.
        assert(hintOf(reach) && hintOf(egress) && hintOf(reach).id !== hintOf(egress).id,
            '12.7 two open cards carry DISTINCT hint ids -- the describedby target is '
            + 'per-render, like every other id on this card');
    }

    console.log(`\n${_passed} passed, ${_failed} failed`);
    process.exit(_failed > 0 ? 1 : 0);
}

run();
