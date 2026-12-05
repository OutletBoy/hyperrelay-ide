/*
 * reasonday-d3 fix 2 -- the live Agent panel (js/components/cognitive-params.js)
 * offers exactly the reasoning controls and effort levels each model's resolved
 * profile takes, and nothing for a model with no reasoning knob.
 *
 * Plan: docs/PLANS/rebuild-engine/2026-11-17-reasonday-d3-the-agent-panel-shows-reasoning-controls-from-the-profile.md
 *       (section "Revision 2026-11-18 06:13 (fix round 2, from the whole-job spec review)")
 *
 * Run through pytest: python.exe -m pytest tests/test_reasonday_panel.py
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');
const { pathToFileURL } = require('url');

const ROOT = path.join(__dirname, '..');
const FIXTURE_PATH = process.env.REASONDAY_PANEL_FIXTURE;

// ====================================================== lightweight DOM shim

const VOID_TAGS = new Set(['area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'source', 'track', 'wbr']);

function unescapeHtml(s) {
    return String(s || '')
        .replace(/&quot;/g, '"')
        .replace(/&#39;/g, "'")
        .replace(/&lt;/g, '<')
        .replace(/&gt;/g, '>')
        .replace(/&amp;/g, '&');
}

class DomNode {
    constructor(tag, attrs = {}) {
        this.tagName = tag.toLowerCase();
        this.attrs = { ...attrs };
        this.children = [];
        this.parent = null;
        this.listeners = {};
        this.style = {};
        this.offsetWidth = 0;
        this._value = attrs.value !== undefined ? attrs.value : undefined;
        this.checked = 'checked' in attrs;
        this.disabled = 'disabled' in attrs;
        this.classList = {
            contains: (c) => this._classes().includes(c),
            add: (c) => {
                const list = this._classes();
                if (!list.includes(c)) this.attrs.class = [...list, c].join(' ');
            },
            remove: (c) => {
                this.attrs.class = this._classes().filter((x) => x !== c).join(' ');
            },
            toggle: (c, force) => {
                const on = force === undefined ? !this.classList.contains(c) : !!force;
                if (on) this.classList.add(c); else this.classList.remove(c);
                return on;
            },
        };
    }

    _classes() {
        return String(this.attrs.class || '').split(/\s+/).filter(Boolean);
    }

    get className() { return this.attrs.class || ''; }
    set className(v) { this.attrs.class = String(v || ''); }

    get id() { return this.attrs.id || ''; }
    set id(v) { this.attrs.id = String(v || ''); }

    get value() {
        if (this._value !== undefined) return this._value;
        if (this.tagName === 'select') {
            const opts = this.querySelectorAll('option');
            const sel = opts.find((o) => 'selected' in o.attrs);
            const pick = sel || opts[0];
            return pick ? (pick.attrs.value !== undefined ? pick.attrs.value : pick.textContent) : '';
        }
        return '';
    }
    set value(v) { this._value = String(v); }

    get firstElementChild() {
        return this.children.find((c) => c instanceof DomNode) || null;
    }

    get textContent() {
        return this.children.map((c) => (typeof c === 'string' ? c : c.textContent)).join('');
    }
    set textContent(v) {
        this.children = [String(v == null ? '' : v)];
    }

    set innerHTML(html) {
        this.children = parseHtml(String(html == null ? '' : html), this);
    }

    getAttribute(name) {
        const k = name.toLowerCase();
        return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null;
    }

    setAttribute(name, val) {
        const k = name.toLowerCase();
        this.attrs[k] = String(val);
        if (k === 'checked') this.checked = true;
        if (k === 'disabled') this.disabled = true;
    }

    appendChild(child) {
        if (child instanceof DomNode) child.parent = this;
        this.children.push(child);
        return child;
    }

    contains(target) {
        if (target === this) return true;
        for (const c of this.children) {
            if (c instanceof DomNode && c.contains(target)) return true;
        }
        return false;
    }

    addEventListener(type, fn) {
        if (!this.listeners[type]) this.listeners[type] = [];
        this.listeners[type].push(fn);
    }

    dispatch(type, extra = {}) {
        const ev = {
            type,
            target: this,
            preventDefault() {},
            stopPropagation() {},
            ...extra,
        };
        for (const fn of this.listeners[type] || []) fn(ev);
    }

    click() { this.dispatch('click'); }

    querySelectorAll(selector) {
        const steps = selector.trim().split(/\s+/);
        let pool = this._descendants();
        for (let i = 0; i < steps.length; i++) {
            const matched = pool.filter((el) => matchesSimple(el, steps[i]));
            if (i === steps.length - 1) return matched;
            const next = [];
            for (const m of matched) {
                for (const d of m._descendants()) {
                    if (!next.includes(d)) next.push(d);
                }
            }
            pool = next;
        }
        return [];
    }

    querySelector(selector) {
        return this.querySelectorAll(selector)[0] || null;
    }

    _descendants() {
        const out = [];
        for (const c of this.children) {
            if (c instanceof DomNode) {
                out.push(c);
                out.push(...c._descendants());
            }
        }
        return out;
    }
}

function parseAttrs(raw) {
    const attrs = {};
    const rx = /([A-Za-z_:][\w:.-]*)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+)))?/g;
    let m;
    while ((m = rx.exec(raw))) {
        const key = m[1].toLowerCase();
        const val = m[2] !== undefined ? m[2] : (m[3] !== undefined ? m[3] : (m[4] !== undefined ? m[4] : ''));
        attrs[key] = unescapeHtml(val);
    }
    return attrs;
}

function parseHtml(html, rootParent) {
    const top = new DomNode('fragment');
    const stack = [top];
    const tokenRx = /<!--[\s\S]*?-->|<\/([A-Za-z][\w-]*)>|<([A-Za-z][\w-]*)(\s[^>]*)?>/g;
    let last = 0;
    let m;
    while ((m = tokenRx.exec(html))) {
        if (m.index > last) {
            const txt = unescapeHtml(html.slice(last, m.index));
            if (txt) stack[stack.length - 1].children.push(txt);
        }
        last = tokenRx.lastIndex;
        if (m[0].startsWith('<!--')) continue;
        if (m[1]) {
            const closeTag = m[1].toLowerCase();
            for (let i = stack.length - 1; i >= 1; i--) {
                if (stack[i].tagName === closeTag) {
                    stack.length = i;
                    break;
                }
            }
        } else if (m[2]) {
            const tag = m[2].toLowerCase();
            const rawAttrs = m[3] || '';
            const selfClose = /\/\s*$/.test(rawAttrs) || VOID_TAGS.has(tag);
            const cleanAttrs = rawAttrs.replace(/\/\s*$/, '');
            const node = new DomNode(tag, parseAttrs(cleanAttrs));
            stack[stack.length - 1].appendChild(node);
            if (!selfClose) stack.push(node);
        }
    }
    if (last < html.length) {
        const tail = unescapeHtml(html.slice(last));
        if (tail) stack[stack.length - 1].children.push(tail);
    }
    for (const c of top.children) {
        if (c instanceof DomNode) c.parent = rootParent;
    }
    return top.children;
}

function matchesSimple(el, step) {
    let rest = step;
    const attrs = [];
    rest = rest.replace(/\[([A-Za-z_:][\w:.-]*)(?:="([^"]*)")?\]/g, (_all, k, v) => {
        attrs.push([k.toLowerCase(), v]);
        return '';
    });
    const classes = [];
    rest = rest.replace(/\.([A-Za-z_-][\w-]*)/g, (_all, c) => {
        classes.push(c);
        return '';
    });
    const tag = rest.trim().toLowerCase();
    if (tag && el.tagName !== tag) return false;
    for (const c of classes) {
        if (!el.classList.contains(c)) return false;
    }
    for (const [k, v] of attrs) {
        const got = el.getAttribute(k);
        if (got === null) return false;
        if (v !== undefined && got !== v) return false;
    }
    return true;
}

function makeContainer() {
    return new DomNode('div');
}

function effortOptions(container) {
    return container.querySelectorAll('[data-cog-effort-options] .cog-effort-option');
}

function effortValues(container) {
    return effortOptions(container).map((o) => o.getAttribute('data-value'));
}

function selectedEffort(container) {
    const sel = container.querySelectorAll('[data-cog-effort-options] .cog-effort-option[aria-selected="true"]');
    assert.ok(sel.length <= 1, `multiple options selected: ${sel.map((x) => x.getAttribute('data-value'))}`);
    return sel[0] ? sel[0].getAttribute('data-value') : null;
}

// =================================================================== set-up

let CP;
let FX;

test.before(async () => {
    assert.ok(FIXTURE_PATH && fs.existsSync(FIXTURE_PATH),
        'REASONDAY_PANEL_FIXTURE is not set: run through tests/test_reasonday_panel.py');
    FX = JSON.parse(fs.readFileSync(FIXTURE_PATH, 'utf-8'));
    global.window = {};
    global.document = {
        head: null,
        listeners: {},
        addEventListener(type, fn) {
            if (!this.listeners[type]) this.listeners[type] = [];
            this.listeners[type].push(fn);
        },
        createElement(tag) { return new DomNode(tag); },
        getElementById() { return null; },
        querySelector() { return null; },
    };
    CP = await import(pathToFileURL(path.join(ROOT, 'js', 'components', 'cognitive-params.js')).href);
});

// ==================================================================== tests

test('test_every_manifest_row_matches_its_profile_controls', () => {
    for (const row of [...FX.rows, ...FX.invented]) {
        const c = makeContainer();
        const cap = row.cap;
        CP.mountCognitiveParams(c, cap, {});
        const wantEffort = !!cap.supports_reasoning_effort && Array.isArray(cap.effort_levels) && cap.effort_levels.length > 0;
        const section = c.querySelector('[data-cog-effort-section]');
        assert.equal(!!section, wantEffort, `${row.provider}:${row.model} effort section visibility`);
        if (wantEffort) {
            assert.deepEqual(effortValues(c), cap.effort_levels, `${row.provider}:${row.model} effort options`);
            const disabled = effortOptions(c).filter((o) => o.classList.contains('cog-effort-option--disabled'));
            assert.equal(disabled.length, 0, `${row.provider}:${row.model} must not show disabled fake options`);
            assert.equal(selectedEffort(c), cap.effort_default, `${row.provider}:${row.model} default effort`);
            assert.equal(CP.getCognitiveParamsValues(c).effort, cap.effort_default, `${row.provider}:${row.model} read effort`);
        } else {
            assert.equal(CP.getCognitiveParamsValues(c).effort, undefined, `${row.provider}:${row.model} must omit effort`);
        }
        // Budget input is Anthropic extended-thinking only.
        assert.equal(!!c.querySelector('[data-cog-budget-section]'), !!cap.supports_extended_thinking, `${row.provider}:${row.model} budget`);
        // Google thinking panel is visible iff supports_thinking_config.
        const gPanel = c.querySelector('[data-cog-panel="google"]');
        assert.equal(gPanel.getAttribute('data-visible'), cap.supports_thinking_config ? 'true' : 'false', `${row.provider}:${row.model} google`);
    }
});

test('test_late_profile_fills_levels', async () => {
    const c = makeContainer();
    // 1. Null profile before descriptor arrives -> no reasoning control rendered.
    assert.equal(CP.mountCognitiveParams(c, null, { effort: 'xhigh' }), null);
    assert.equal(c.querySelector('[data-cog-effort-section]'), null);
    assert.deepEqual(CP.getCognitiveParamsValues(c), {});

    // 2. Async loadAndMountCognitiveParams: loading skeleton shows zero controls,
    //    then resolving the fetch fills the model's exact levels and saved choice.
    const opus55 = FX.rows.find((r) => r.model === 'claude-opus-5-5');
    let resolveFetch;
    global.fetch = () => new Promise((res) => { resolveFetch = res; });
    const pending = CP.loadAndMountCognitiveParams(c, 'opus-55-id', { effort: 'xhigh' });
    assert.ok(c.querySelector('.cog-skeleton'), 'skeleton shown while profile is in flight');
    assert.equal(c.querySelector('[data-cog-effort-section]'), null, 'no effort control before profile arrives');

    resolveFetch({ ok: true, status: 200, json: async () => opus55.cap });
    await pending;
    assert.deepEqual(effortValues(c), ['low', 'medium', 'high', 'xhigh', 'max']);
    assert.equal(selectedEffort(c), 'xhigh');
    assert.equal(CP.getCognitiveParamsValues(c).effort, 'xhigh');
});

test('test_unknown_level_shown_plainly', () => {
    const opus = FX.rows.find((r) => r.model === 'claude-opus-5-5');
    const customCap = { ...opus.cap, effort_levels: ['low', 'turbo', 'high'], effort_default: 'turbo' };
    const c = makeContainer();
    CP.mountCognitiveParams(c, customCap, {});
    assert.deepEqual(effortValues(c), ['low', 'turbo', 'high']);
    assert.equal(selectedEffort(c), 'turbo');
    const turboOpt = effortOptions(c).find((o) => o.getAttribute('data-value') === 'turbo');
    assert.equal(turboOpt.querySelector('.cog-effort-option-label').textContent, 'turbo');
    assert.equal(c.querySelector('[data-cog-effort-trigger-label]').textContent, 'turbo');
    // Clicking 'low' then 'turbo' updates trigger and value cleanly.
    effortOptions(c)[0].click();
    assert.equal(CP.getCognitiveParamsValues(c).effort, 'low');
    turboOpt.click();
    assert.equal(CP.getCognitiveParamsValues(c).effort, 'turbo');
    assert.equal(c.querySelector('[data-cog-effort-trigger-label]').textContent, 'turbo');
});

test('test_no_knob_shows_no_control', () => {
    const o1Mini = FX.rows.find((r) => r.model === 'o1-mini');
    assert.ok(o1Mini, 'o1-mini is in the manifest fixture');
    assert.equal(o1Mini.cap.supports_reasoning_effort, false);
    assert.deepEqual(o1Mini.cap.effort_levels, []);

    for (const cap of [o1Mini.cap, ...FX.no_knob_overrides]) {
        assert.equal(cap.supports_reasoning_effort, false, cap.model);
        assert.deepEqual(cap.effort_levels, [], cap.model);
        assert.equal(cap.effort_default, '', cap.model);
        const c = makeContainer();
        CP.mountCognitiveParams(c, cap, { effort: 'high' });
        assert.equal(c.querySelector('[data-cog-effort-section]'), null, cap.model);
        assert.equal(CP.getCognitiveParamsValues(c).effort, undefined, cap.model);
    }

    // Defensive client check: even if supports_reasoning_effort were true with [] or ['none'], no control renders.
    for (const emptyLevels of [[], ['none']]) {
        const c = makeContainer();
        CP.mountCognitiveParams(c, { ...o1Mini.cap, supports_reasoning_effort: true, effort_levels: emptyLevels }, { effort: 'high' });
        assert.equal(c.querySelector('[data-cog-effort-section]'), null);
        assert.equal(CP.getCognitiveParamsValues(c).effort, undefined);
    }
});

test('test_override_levels_respected', () => {
    const c = makeContainer();
    CP.mountCognitiveParams(c, FX.narrowed_override, {});
    assert.deepEqual(effortValues(c), ['low', 'medium']);
    assert.equal(selectedEffort(c), 'medium');
    assert.equal(CP.getCognitiveParamsValues(c).effort, 'medium');

    // Single non-'none' level ('high') stays visible (only single 'none' means no knob),
    // and an out-of-range effort_default ('max') clamps to the remaining offered level.
    const cSingle = makeContainer();
    CP.mountCognitiveParams(cSingle, { ...FX.narrowed_override, effort_levels: ['high'], effort_default: 'max' }, {});
    assert.deepEqual(effortValues(cSingle), ['high']);
    assert.equal(selectedEffort(cSingle), 'high');
    assert.equal(CP.getCognitiveParamsValues(cSingle).effort, 'high');
});

test('test_stale_saved_level_falls_back', () => {
    const sonnet46 = FX.rows.find((r) => r.model === 'claude-sonnet-4-6');
    const gpt51 = FX.rows.find((r) => r.model === 'gpt-5.1');

    const c1 = makeContainer();
    CP.mountCognitiveParams(c1, sonnet46.cap, { effort: 'max' });
    assert.equal(selectedEffort(c1), sonnet46.cap.effort_default);
    assert.equal(CP.getCognitiveParamsValues(c1).effort, sonnet46.cap.effort_default);
    assert.notEqual(CP.getCognitiveParamsValues(c1).effort, 'max');

    const c2 = makeContainer();
    CP.mountCognitiveParams(c2, gpt51.cap, { effort: 'xhigh' });
    assert.equal(selectedEffort(c2), gpt51.cap.effort_default);
    assert.equal(CP.getCognitiveParamsValues(c2).effort, gpt51.cap.effort_default);
});

test('test_two_agents_own_levels', () => {
    const opus55 = FX.rows.find((r) => r.model === 'claude-opus-5-5');
    const gpt5 = FX.rows.find((r) => r.model === 'gpt-5');

    const cA = makeContainer();
    const cB = makeContainer();
    CP.mountCognitiveParams(cA, opus55.cap, { effort: 'xhigh' });
    CP.mountCognitiveParams(cB, gpt5.cap, { effort: 'minimal' });

    assert.deepEqual(effortValues(cA), ['low', 'medium', 'high', 'xhigh', 'max']);
    assert.deepEqual(effortValues(cB), ['minimal', 'low', 'medium', 'high']);
    assert.equal(CP.getCognitiveParamsValues(cA).effort, 'xhigh');
    assert.equal(CP.getCognitiveParamsValues(cB).effort, 'minimal');

    // Selecting 'low' on agent A leaves agent B untouched at 'minimal'.
    effortOptions(cA)[0].click();
    assert.equal(CP.getCognitiveParamsValues(cA).effort, 'low');
    assert.equal(CP.getCognitiveParamsValues(cB).effort, 'minimal');
});

test('test_capability_failure_shows_no_control', async () => {
    const c = makeContainer();
    global.fetch = async () => ({ ok: false, status: 503, text: async () => 'service unavailable' });
    const res = await CP.loadAndMountCognitiveParams(c, 'agent-down', { effort: 'high' });
    assert.equal(res, null);
    const errCard = c.querySelector('.cog-error-card');
    assert.ok(errCard, 'error card rendered on capability failure');
    assert.match(errCard.textContent, /Capability Lookup Failed/);
    assert.equal(c.querySelector('[data-cog-effort-section]'), null);
    assert.equal(c.querySelector('[data-cog-budget-section]'), null);
    assert.deepEqual(CP.getCognitiveParamsValues(c), {});
});

test('test_levels_named_plainly', () => {
    const opus55 = FX.rows.find((r) => r.model === 'claude-opus-5-5');
    const gpt55 = FX.rows.find((r) => r.model === 'gpt-5.5');
    const gpt5 = FX.rows.find((r) => r.model === 'gpt-5');

    for (const row of [opus55, gpt55, gpt5]) {
        const c = makeContainer();
        CP.mountCognitiveParams(c, row.cap, {});
        const sectionText = c.querySelector('[data-cog-effort-section]').textContent.toLowerCase();
        for (const banned of ['opus-4', 'opus 4', 'gpt-5', 'grok 3', 'gemini 3']) {
            assert.ok(!sectionText.includes(banned), `${row.model} effort section names "${banned}"`);
        }
        const opts = effortOptions(c);
        for (const opt of opts) {
            const val = opt.getAttribute('data-value');
            const label = opt.querySelector('.cog-effort-option-label').textContent.trim();
            const sub = opt.querySelector('.cog-effort-option-sublabel').textContent.trim();
            assert.ok(label.length > 0, `${val} has a label`);
            assert.ok(sub.length > 0, `${val} has plain words describing what it does`);
            if (val === row.cap.effort_default) {
                assert.equal(opt.getAttribute('data-default'), 'true', `${row.model} default ${val} marked by attribute`);
                assert.match(sub, /\bdefault\b/i, `${row.model} default ${val} marked in plain words`);
            } else {
                assert.notEqual(opt.getAttribute('data-default'), 'true', `${row.model} non-default ${val} not marked default`);
            }
        }
    }
});

test('test_unknown_model_gets_floor', () => {
    for (const entry of FX.norow) {
        const c = makeContainer();
        CP.mountCognitiveParams(c, entry.cap, { effort: 'high', thinking_level: 'high' });
        assert.equal(c.querySelector('[data-cog-effort-section]'), null, `${entry.provider}:${entry.model} effort`);
        assert.equal(c.querySelector('[data-cog-budget-section]'), null, `${entry.provider}:${entry.model} budget`);
        const gPanel = c.querySelector('[data-cog-panel="google"]');
        assert.equal(gPanel.getAttribute('data-visible'), 'false', `${entry.provider}:${entry.model} google`);
        const ext = c.querySelector('[data-cog-extended-thinking]');
        assert.equal(ext.disabled, true, `${entry.provider}:${entry.model} extended thinking disabled`);
        assert.equal(CP.getCognitiveParamsValues(c).effort, undefined);
    }
});
