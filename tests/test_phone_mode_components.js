// tests/test_phone_mode_components.js
//
// phonemode -- the two components, RENDERED.
//
// tests/test_phonemode.py measures the server, the sockets and the words. It
// reads the components as TEXT, which proves the strings are right and proves
// nothing at all about whether the renderer runs. `node --check` is weaker
// still: it parses. This file executes both components against a DOM shim and
// walks the panel through every state it can be in, because the first time the
// renderer is executed must not be in front of the person it was built for.
//
// The shim is the house pattern (tests/test_approval_card_modifier.js), cut
// down to what these two components actually touch, plus the two things that
// file never needed: createElementNS (the glyphs are drawn, not typed) and a
// MutationObserver (the switch re-mounts itself when ide-toolbar.js re-renders
// around it).
//
// Run: node tests/test_phone_mode_components.js
// Also run by tests/test_phonemode.py, so the slice's one check line covers it.

'use strict';

const fs = require('fs');
const path = require('path');

let _passed = 0;
let _failed = 0;
function assert(condition, label) {
    if (condition) { _passed += 1; console.log('  PASS  ' + label); }
    else { _failed += 1; console.log('  FAIL  ' + label); }
}
function eq(got, want, label) {
    assert(got === want, label + (got === want ? '' : '\n          got  ' + JSON.stringify(got) +
                                                     '\n          want ' + JSON.stringify(want)));
}

const ROOT = path.join(__dirname, '..');
const TOGGLE_SRC = fs.readFileSync(path.join(ROOT, 'js', 'components', 'phone-mode-toggle.js'), 'utf-8');
const PANEL_SRC = fs.readFileSync(path.join(ROOT, 'js', 'components', 'phone-mode-panel.js'), 'utf-8');

// ----------------------------------------------------------------------
// The ruled copy, read out of server/phonemode.py rather than retyped. A
// second hand-written copy here would drift, and this file would then agree
// with itself about the wrong words.
// ----------------------------------------------------------------------

const UI_TEXT = (function () {
    const source = fs.readFileSync(path.join(ROOT, 'server', 'phonemode.py'), 'utf-8');
    const block = source.slice(source.indexOf('UI_TEXT = {'), source.indexOf('\n}\n', source.indexOf('UI_TEXT = {')));
    const out = {};
    const re = /"([a-z0-9_]+)":\s*((?:"(?:[^"\\]|\\.)*"\s*)+|\(\s*(?:"(?:[^"\\]|\\.)*"\s*)+\))/g;
    let m;
    while ((m = re.exec(block)) !== null) {
        const pieces = m[2].match(/"(?:[^"\\]|\\.)*"/g) || [];
        out[m[1]] = pieces.map((p) => JSON.parse(p)).join('');
    }
    return out;
}());

// ----------------------------------------------------------------------
// DOM shim
// ----------------------------------------------------------------------

function makeElement(tag, ns) {
    const el = {
        nodeType: 1,
        tagName: String(tag).toUpperCase(),
        namespaceURI: ns || null,
        children: [],
        parentNode: null,
        _attrs: {},
        _text: '',
        _listeners: {},
        className: '',
        disabled: false,
        title: '',
        focused: false,
    };
    el.setAttribute = (name, value) => {
        el._attrs[name] = String(value);
        if (name === 'id') { el.id = String(value); }
        if (name === 'class') { el.className = String(value); }
    };
    el.getAttribute = (name) => (Object.prototype.hasOwnProperty.call(el._attrs, name) ? el._attrs[name] : null);
    el.removeAttribute = (name) => { delete el._attrs[name]; };
    el.appendChild = (kid) => { kid.parentNode = el; el.children.push(kid); return kid; };
    el.insertBefore = (kid, before) => {
        kid.parentNode = el;
        const at = el.children.indexOf(before);
        if (at < 0) { el.children.push(kid); } else { el.children.splice(at, 0, kid); }
        if (el._observer) { el._observer(); }
        return kid;
    };
    el.removeChild = (kid) => {
        const at = el.children.indexOf(kid);
        if (at >= 0) { el.children.splice(at, 1); kid.parentNode = null; }
        return kid;
    };
    el.addEventListener = (type, fn) => { (el._listeners[type] = el._listeners[type] || []).push(fn); };
    el.removeEventListener = (type, fn) => {
        el._listeners[type] = (el._listeners[type] || []).filter((f) => f !== fn);
    };
    el.dispatch = (type, event) => {
        (el._listeners[type] || []).slice().forEach((fn) => fn(event || { target: el }));
    };
    el.focus = () => { el.focused = true; _focused = el; };
    el.contains = (node) => {
        if (node === el) { return true; }
        return el.children.some((c) => c.contains && c.contains(node));
    };
    el.querySelector = (sel) => _select(el, sel)[0] || null;
    el.querySelectorAll = (sel) => _select(el, sel);
    Object.defineProperty(el, 'firstChild', { get: () => el.children[0] || null });
    Object.defineProperty(el, 'hidden', {
        get: () => el.getAttribute('hidden') !== null,
        set: (value) => { if (value) { el.setAttribute('hidden', 'hidden'); } else { el.removeAttribute('hidden'); } },
    });
    Object.defineProperty(el, 'textContent', {
        get: () => (el.children.length
            ? el.children.map((c) => c.textContent).join('')
            : el._text),
        set: (value) => { el.children = []; el._text = String(value); },
    });
    return el;
}

let _focused = null;

// getElementById reads the LIVE tree every time rather than a map of every
// element ever created. A map keeps answering for a node that has been removed
// or re-rendered away, which would have made three assertions here pass on
// wreckage -- and, worse, would have made "the setup steps are gone" and "the
// off page is gone" unfalsifiable.
function _byIdIn(root, id) {
    for (const child of root.children || []) {
        if (child.id === id) { return child; }
        const deeper = _byIdIn(child, id);
        if (deeper) { return deeper; }
    }
    return null;
}

function _select(root, sel) {
    const wanted = String(sel).split(',').map((s) => s.trim()).filter(Boolean);
    const hits = [];
    const walk = (node) => {
        (node.children || []).forEach((c) => {
            const tag = c.tagName.toLowerCase();
            const ok = wanted.some((w) => {
                if (w.startsWith('#')) { return c.id === w.slice(1); }
                if (w.startsWith('.')) { return c.className.split(/\s+/).indexOf(w.slice(1)) >= 0; }
                if (w.startsWith('[')) { return c.getAttribute(w.slice(1, -1)) !== null; }
                return tag === w;
            });
            if (ok) { hits.push(c); }
            walk(c);
        });
    };
    walk(root);
    return hits;
}

function freshWorld(hostname) {
    _focused = null;
    const body = makeElement('body');
    const docListeners = {};
    global.document = {
        body: body,
        hidden: false,
        createElement: (tag) => makeElement(tag),
        createElementNS: (ns, tag) => makeElement(tag, ns),
        getElementById: (id) => _byIdIn(body, id),
        querySelector: (sel) => _select(body, sel)[0] || null,
        addEventListener: (type, fn) => { (docListeners[type] = docListeners[type] || []).push(fn); },
        removeEventListener: (type, fn) => {
            docListeners[type] = (docListeners[type] || []).filter((f) => f !== fn);
        },
        _fire: (type, event) => { (docListeners[type] || []).slice().forEach((fn) => fn(event || {})); },
    };
    global.window = { location: { hostname: hostname } };
    // node 22 defines `navigator` as a getter-only global, so it is replaced
    // by definition rather than by assignment.
    Object.defineProperty(global, 'navigator', {
        value: { clipboard: null }, writable: true, configurable: true,
    });
    global.MutationObserver = function (fn) {
        this.observe = (target) => { target._observer = fn; };
    };
    global.console.warn = () => {};
    return { body: body };
}

// A fetch whose next answer the test sets. Every call is recorded, because
// "the panel re-read the state when it opened" is a claim about a REQUEST.
let _answers = {};
let _calls = [];
function setState(state) { _answers.state = state; }
global.fetch = function (url, opts) {
    _calls.push({ url: String(url), method: (opts && opts.method) || 'GET' });
    if (_answers.reject) { return Promise.reject(new Error('nothing answered')); }
    if (_answers.status) { return Promise.resolve({ ok: false, status: _answers.status }); }
    return Promise.resolve({
        ok: true,
        status: 200,
        json: () => Promise.resolve(_answers.state),
    });
};

function load() {
    eval(TOGGLE_SRC);          // eslint-disable-line no-eval
    eval(PANEL_SRC);           // eslint-disable-line no-eval
}

const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

// ----------------------------------------------------------------------
// The states the panel can be in
// ----------------------------------------------------------------------

const OFF = {
    on: false, locked_by_launcher: false, locked_note: '', text: UI_TEXT,
    wifi_url: '', anywhere_url: '',
    tailscale: { installed: false, ready: false, name: null, address: null },
};
const WIFI_ONLY = Object.assign({}, OFF, {
    on: true,
    wifi_url: 'http://192.168.1.23:8080/?k=example-key-one',
});
const ANYWHERE = Object.assign({}, WIFI_ONLY, {
    anywhere_url: 'http://this-pc.example-net.ts.net:8080/?k=example-key-one',
    tailscale: { installed: true, ready: true, name: 'this-pc.example-net.ts.net', address: '100.1.2.3' },
});
// ----------------------------------------------------------------------
// The loop door (slice phonemode-dash). THREE states, because the panel has
// three different things to do and only one of them is the happy one:
//   LOOP_OPEN     a code to scan
//   LOOP_BLOCKED  a sentence saying it did not open, and NO code
//   WIFI_ONLY     neither field set -- nothing was tried, so nothing is said
// ----------------------------------------------------------------------
const LOOP_OPEN = Object.assign({}, WIFI_ONLY, {
    loop_url: 'http://192.168.1.23:8099/dashboard.html?k=example-key-one',
    loop_problem: '',
});
const LOOP_BLOCKED = Object.assign({}, WIFI_ONLY, {
    loop_url: '',
    loop_problem: 'Another program on this PC is already using the address '
        + 'your loop needs, so it did not open. The IDE is still on your phone.',
});
const SIGNED_OUT = Object.assign({}, WIFI_ONLY, {
    tailscale: { installed: true, ready: false, name: null, address: null },
});
// A TORN payload: Tailscale is installed and NOT ready, and an anywhere url is
// on the wire anyway. The server cannot produce this today -- urls() only fills
// anywhere_url when ready -- and that is exactly why the panel must not take
// the server's word for it. The branch is READY, so this state has to render
// the wifi code as the lead; a panel that branched on `installed` would look
// identical in every other state and would lead with a dead code here.
const SIGNED_OUT_WITH_A_STALE_URL = Object.assign({}, ANYWHERE, {
    tailscale: { installed: true, ready: false, name: null, address: null },
});
const LOCKED = Object.assign({}, WIFI_ONLY, {
    locked_by_launcher: true, locked_note: 'Phone mode was started by the launcher window.',
});

// ----------------------------------------------------------------------

async function atThePc() {
    console.log('\n1. at the PC');
    const world = freshWorld('127.0.0.1');
    const toolbar = makeElement('div');
    toolbar.setAttribute('id', 'ide-toolbar');
    world.body.appendChild(toolbar);
    setState(OFF);
    load();
    global.document._fire('DOMContentLoaded');
    await settle();

    const toggle = document.getElementById('phone-mode-toggle');
    assert(!!toggle, 'the switch is mounted into the toolbar');
    assert(toolbar.children[0] === toggle, 'it is the first thing in the toolbar');
    eq(toggle.getAttribute('aria-pressed'), 'false', 'off is announced as not pressed');
    eq(toggle.textContent, UI_TEXT.toolbar_label, 'the switch reads its ruled label');
    eq(toggle.title, UI_TEXT.toolbar_hint, 'the tooltip is the ruled hint');

    const chip = document.getElementById('phone-mode-chip');
    assert(!!chip && chip.hidden, 'the chip exists and is hidden while phone mode is off');

    // ide-toolbar.js re-rendering must not lose the switch.
    // What innerHTML = '...' actually does: the old children are DETACHED
    // (parentNode becomes null), which is precisely what the component's
    // re-mount guard reads. Clearing the array alone would leave the switch
    // still claiming the toolbar as its parent and the guard never reached.
    toolbar.children.forEach((c) => { c.parentNode = null; });
    toolbar.children = [];
    toolbar._observer();
    assert(toolbar.children.indexOf(document.getElementById('phone-mode-toggle')) >= 0,
        'the switch re-mounts itself after the toolbar re-renders around it');

    console.log('\n2. the panel, phone mode off');
    const callsBefore = _calls.length;
    toggle.dispatch('click');
    await settle();
    assert(_calls.length > callsBefore && _calls[_calls.length - 1].url.indexOf('/api/phonemode') === 0,
        'opening the panel re-reads the state, so Tailscale is detected now');
    const panel = document.getElementById('phone-mode-panel');
    assert(!panel.hidden, 'the panel is open');
    eq(toggle.getAttribute('aria-expanded'), 'true', 'the switch says the panel is open');
    eq(document.getElementById('phone-mode-panel-title').textContent, UI_TEXT.panel_title_off,
        'the title says phone mode is off');
    eq(document.getElementById('phone-mode-switch-btn').textContent, UI_TEXT.turn_on_label,
        'the button offers to turn it on');
    assert(!document.getElementById('phone-mode-wifi-qr'), 'there is no code to show while it is off');

    // >>> WHEN OFF, THIS PANEL IS THREE THINGS AND NOTHING ELSE (ruled
    // 2026-09-15): the consequence, the reach, and one big button. Turning
    // phone mode on is two presses and ONE DECISION, and the warning is the
    // only thing between them -- so anything else rendered here is one more
    // line to read past on the way to the button.
    //
    // Asserted as an EXHAUSTIVE shape, not as a list of things that happen to
    // be present: the paragraphs are counted and read back in order, and the
    // panel's every button is enumerated. A fourth paragraph, or a second
    // control, fails this.
    const offParagraphs = _select(panel, 'p').filter((p) => !p.hidden);
    eq(offParagraphs.length, 2, 'the off panel renders exactly two sentences');
    eq(offParagraphs[0].textContent, UI_TEXT.panel_warning,
        'the first is the consequence of turning it on');
    eq(offParagraphs[0].className, 'pm-warning', 'and it is dressed as the warning it is');
    eq(offParagraphs[1].textContent, UI_TEXT.panel_reach,
        'the second is what it does not reach');
    assert(UI_TEXT.panel_reach.indexOf('reachable from the open internet') >= 0,
        'the reach sentence says the ruled fact: nothing is reachable from the open internet');

    const offButtons = _select(panel, 'button');
    eq(offButtons.length, 2, 'the off panel has exactly two controls');
    eq(offButtons[0].id, 'phone-mode-panel-close', 'the close control on the head');
    eq(offButtons[1].id, 'phone-mode-switch-btn', 'and one big button, and nothing else');
    eq(offButtons[1].getAttribute('data-state'), 'off',
        'the button carries its state, so the stylesheet can size it without reading English');

    ['pm-qr', 'pm-url-row', 'pm-section', 'pm-steps'].forEach((cls) => {
        eq(_select(panel, '.' + cls).length, 0,
            'nothing of class ' + cls + ' is on the panel while phone mode is off');
    });
    assert(!document.getElementById('phone-mode-reset-btn'),
        'no Reset key while phone mode is off: with the door shut the key opens '
        + 'nothing, so a reset there would be a control with no effect');
    assert(!document.getElementById('phone-mode-anywhere-setup'),
        'no Tailscale setup steps until it is on');
    assert(!document.getElementById('phone-mode-anywhere-qr'), 'no from-anywhere code either');
    assert(panel.textContent.indexOf('http') < 0, 'and no address of any kind');

    console.log('\n   the OFF panel, exactly as rendered:');
    console.log('     title  : ' + JSON.stringify(
        document.getElementById('phone-mode-panel-title').textContent));
    offParagraphs.forEach((p, i) => {
        console.log('     line ' + (i + 1) + ' : ' + JSON.stringify(p.textContent));
    });
    console.log('     button : ' + JSON.stringify(
        document.getElementById('phone-mode-switch-btn').textContent));

    console.log('\n3. turning it on');
    setState(WIFI_ONLY);
    await window.PhoneMode.turnOn();
    await settle();
    eq(_calls[_calls.length - 1].method, 'POST', 'the switch is moved with a POST');
    eq(toggle.getAttribute('aria-pressed'), 'true', 'on is announced as pressed');
    assert(!chip.hidden, 'the chip is up');
    const chipSentence = () => _select(chip, '.pm-chip-text')[0].textContent;
    eq(chipSentence(), UI_TEXT.chip_text, 'the chip says the ruled sentence');
    const chipButtons = _select(chip, 'button');
    eq(chipButtons.length, 1, 'the chip has exactly one control while phone mode is on');
    eq(chipButtons[0].id, 'phone-mode-chip-off', 'and that control is Off');
    eq(document.getElementById('phone-mode-live').textContent, UI_TEXT.panel_title,
        'the new state is announced');

    console.log('\n4. the panel, on your wifi');
    eq(document.getElementById('phone-mode-panel-title').textContent, UI_TEXT.panel_title, 'the title flipped');
    assert(panel.textContent.indexOf(UI_TEXT.panel_warning) >= 0, 'the warning is on the panel');
    const wifiQr = document.getElementById('phone-mode-wifi-qr');
    assert(!!wifiQr, 'the wifi code is rendered');
    assert(wifiQr.getAttribute('src').indexOf('/api/phonemode/qr?which=wifi') === 0,
        'it is drawn by the code route');
    eq(wifiQr.getAttribute('alt'), UI_TEXT.qr_alt, 'the code carries its ruled alternative text');
    eq(document.getElementById('phone-mode-wifi-url').textContent, WIFI_ONLY.wifi_url,
        'the typed fallback is the wifi url');
    assert(!!document.getElementById('phone-mode-anywhere-setup'),
        'with no Tailscale, the three setup steps are shown in place');
    assert(!document.getElementById('phone-mode-anywhere-qr'), 'and no from-anywhere code is promised');
    eq(document.getElementById('phone-mode-switch-btn').textContent, UI_TEXT.turn_off_label,
        'the button now offers to turn it off');

    // >>> WITH NO TAILSCALE, THE WIFI CODE LEADS AND THERE IS NO FOLD. <<<
    // The wifi code is the only one that works here, so putting it behind a
    // disclosure would move the only working door one tap further away.
    assert(!document.getElementById('phone-mode-wifi-fold'),
        'the wifi code is under a fold while it is the ONLY code there is');
    const wifiFirstSections = _select(panel, '.pm-section');
    eq(wifiFirstSections[0].children[0].textContent, UI_TEXT.wifi_heading,
        'the first section on the panel is the wifi one');
    eq(document.getElementById('phone-mode-tailscale-what-it-is').textContent,
        UI_TEXT.tailscale_what_it_is,
        'and there is ONE sentence saying what Tailscale is, where the steps are');
    eq(chipSentence(), UI_TEXT.chip_text,
        'the chip says the wifi sentence while there is no door from anywhere');

    console.log('\n   the ON panel with NO Tailscale, exactly as rendered:');
    console.log('     heading: ' + JSON.stringify(wifiFirstSections[0].children[0].textContent));
    console.log('     hint   : ' + JSON.stringify(
        _select(wifiFirstSections[0], '.pm-hint')[0].textContent));
    console.log('     url    : ' + JSON.stringify(
        document.getElementById('phone-mode-wifi-url').textContent));
    console.log('     chip   : ' + JSON.stringify(chipSentence()));

    console.log('\n4b. Reset key -- the lock changes, the door does not');
    const reset = document.getElementById('phone-mode-reset-btn');
    assert(!!reset, 'Reset key is offered while phone mode is on');
    eq(reset.textContent, UI_TEXT.reset_key_label, 'and it reads its ruled label');
    const qrBefore = document.getElementById('phone-mode-wifi-qr').getAttribute('src');
    const RESET = Object.assign({}, WIFI_ONLY, {
        wifi_url: 'http://192.168.1.23:8080/?k=example-key-two',
    });
    setState(RESET);

    // qrstep D4: the panel's button asks once, in the SAME words as the
    // Tailscale guide's "Make a new key" -- the same action with the same
    // consequence must not be one tap here and a question there.
    const callsBeforeAsk = _calls.length;
    reset.dispatch('click');
    await settle();
    eq(_calls.length, callsBeforeAsk, 'the first press only ASKS: nothing is sent yet');
    const ask = document.getElementById('phone-mode-reset-ask');
    assert(!!ask, 'the panel asks before it makes a new key');
    eq(ask && ask.textContent, UI_TEXT.reset_key_ask, 'in the ruled words the guide uses too');
    const yes = document.getElementById('phone-mode-reset-confirm');
    const no = document.getElementById('phone-mode-reset-cancel');
    eq(yes && yes.textContent, UI_TEXT.reset_key_confirm_label, 'the yes button says what it does');
    eq(no && no.textContent, UI_TEXT.reset_key_cancel_label, 'and there is a way out');
    assert(_focused === yes, 'the caret moves to the question, so a keyboard user hears it');
    assert(!document.getElementById('phone-mode-reset-btn'),
        'the button is replaced by the question, not left beside it');

    no.dispatch('click');
    await settle();
    eq(_calls.length, callsBeforeAsk, 'Cancel sends nothing');
    assert(!document.getElementById('phone-mode-reset-ask'), 'Cancel closes the question');
    const resetAgain = document.getElementById('phone-mode-reset-btn');
    assert(!!resetAgain, 'and puts the button back');
    assert(_focused === resetAgain, 'with the caret on it');

    resetAgain.dispatch('click');
    await settle();
    document.getElementById('phone-mode-reset-confirm').dispatch('click');
    await settle();
    await settle();
    const resetCall = _calls[_calls.length - 1];
    eq(resetCall.method, 'POST', 'Reset key is a POST, so no <img> tag can fire it');
    assert(resetCall.url.indexOf('/api/phonemode/reset') === 0,
        'and it is the reset route, not the on/off one');
    assert(document.getElementById('phone-mode-switch-btn'),
        'the panel is still the on-panel: resetting the key did not close the door');
    eq(document.getElementById('phone-mode-wifi-url').textContent, RESET.wifi_url,
        'the panel shows the NEW code straight away, with no restart');
    assert(document.getElementById('phone-mode-wifi-qr').getAttribute('src') !== qrBefore,
        'the code PICTURE is re-fetched too -- a cached one would be a picture of '
        + 'the key that was just revoked');
    eq(document.getElementById('phone-mode-live').textContent, UI_TEXT.reset_key_done,
        'and the completion is spoken, because a changed code is not a change anybody sees');
    setState(WIFI_ONLY);
    await window.PhoneMode.refresh();
    await settle();

    console.log('\n5. copy');
    let copied = null;
    global.navigator.clipboard = { writeText: (v) => { copied = v; return Promise.resolve(); } };
    const copy = document.getElementById('phone-mode-wifi-copy');
    eq(copy.textContent, UI_TEXT.copy_label, 'copy starts idle');
    copy.dispatch('click');
    await settle();
    eq(copied, WIFI_ONLY.wifi_url, 'copy writes the url, key and all');
    eq(copy.textContent, UI_TEXT.copied_label, 'and says so, in the past tense');
    eq(copy.getAttribute('data-state'), 'done', 'with the completion state on the element');
    eq(document.getElementById('phone-mode-live').textContent, UI_TEXT.copied_label,
        'and announces it');

    console.log('\n6. copy that fails');
    global.navigator.clipboard = { writeText: () => Promise.reject(new Error('refused')) };
    const copy2 = document.getElementById('phone-mode-wifi-copy');
    copy2.dispatch('click');
    await settle();
    eq(copy2.getAttribute('data-state'), 'failed', 'a failed copy is not silent');
    eq(copy2.textContent, UI_TEXT.copy_failed_label, 'and says what to do instead');

    console.log('\n7. from anywhere, once Tailscale is up: ONE code leads');
    setState(ANYWHERE);
    await window.PhoneMode.refresh();
    await settle();
    assert(!!document.getElementById('phone-mode-anywhere-qr'), 'the anywhere code is rendered');
    eq(document.getElementById('phone-mode-anywhere-url').textContent, ANYWHERE.anywhere_url,
        'built from the Tailscale NAME, not the address');
    assert(!document.getElementById('phone-mode-anywhere-setup'), 'the setup steps are gone');
    assert(!document.getElementById('phone-mode-tailscale-what-it-is'),
        'and it stops explaining what Tailscale is to somebody already running it');

    // >>> THE LEAD, ASSERTED AS ORDER AND NOT AS PRESENCE. <<< Both codes being
    // on the panel is exactly the old layout; what changed is which one is
    // FIRST and which one the person is invited to bookmark.
    const anywhereSection = document.getElementById('phone-mode-anywhere');
    eq(_select(panel, '.pm-section')[0], anywhereSection,
        'the anywhere code is the FIRST section on the panel');
    eq(anywhereSection.children[0].textContent, UI_TEXT.anywhere_lead_heading,
        'and it is headed for what it does, not for the network it uses');
    const leadHint = _select(anywhereSection, '.pm-hint')[0];
    eq(leadHint.textContent, UI_TEXT.anywhere_lead_hint,
        'with the line that tells the person to bookmark it');
    eq(document.getElementById('phone-mode-anywhere-app-note').textContent,
        UI_TEXT.anywhere_app_note,
        'the phone side is stated, once');

    // The wifi code is UNDER A FOLD -- present, two taps away, never buried.
    const fold = document.getElementById('phone-mode-wifi-fold');
    assert(!!fold, 'the wifi code is gone entirely instead of being under a fold');
    eq(fold.tagName, 'DETAILS', 'the fold is a native disclosure, not a hand-rolled one');
    eq(fold.children[0].tagName, 'SUMMARY', 'and its first child is the summary');
    eq(fold.children[0].textContent, UI_TEXT.wifi_fold_label,
        'which asks the question the person who needs it would answer yes to');
    assert(!!_byIdIn(fold, 'phone-mode-wifi-qr'), 'the wifi code is inside the fold');
    assert(!!_byIdIn(fold, 'phone-mode-wifi-url'), 'and so is its typed line');
    eq(document.getElementById('phone-mode-wifi-url').textContent, ANYWHERE.wifi_url,
        'and it still carries the wifi url, unchanged');
    assert(panel.children.indexOf(anywhereSection) < panel.children.indexOf(fold),
        'the fold sits ABOVE the code it is an alternative to');

    eq(chipSentence(), UI_TEXT.chip_text_anywhere,
        'the chip reads the anywhere sentence while that door is open');

    console.log('\n   the ON panel WITH Tailscale, exactly as rendered:');
    console.log('     heading: ' + JSON.stringify(anywhereSection.children[0].textContent));
    console.log('     hint   : ' + JSON.stringify(leadHint.textContent));
    console.log('     url    : ' + JSON.stringify(
        document.getElementById('phone-mode-anywhere-url').textContent));
    console.log('     note   : ' + JSON.stringify(
        document.getElementById('phone-mode-anywhere-app-note').textContent));
    console.log('     fold   : ' + JSON.stringify(fold.children[0].textContent));
    console.log('     chip   : ' + JSON.stringify(chipSentence()));

    console.log('\n8. Tailscale installed but not signed in');
    setState(SIGNED_OUT);
    await window.PhoneMode.refresh();
    await settle();
    const signedOut = document.getElementById('phone-mode-anywhere-signed-out');
    assert(!!signedOut, 'the honest middle state has its own line');
    eq(signedOut.textContent, UI_TEXT.anywhere_signed_out, 'and it is the ruled one');
    assert(!document.getElementById('phone-mode-anywhere-setup'),
        'it does not send the person to install what they already have');

    // >>> LEAD ON READY, NEVER ON INSTALLED. <<< This state HAS Tailscale and
    // cannot use it. Leading with a code that cannot work is worse than leading
    // with the wifi code, because the person trusts the one on top and carries
    // it away with them.
    assert(!document.getElementById('phone-mode-wifi-fold'),
        'installed-but-not-signed-in put the wifi code under a fold, so the only '
        + 'code that works on this PC is now the hidden one');
    eq(_select(panel, '.pm-section')[0].children[0].textContent, UI_TEXT.wifi_heading,
        'and the wifi code is still what leads');
    eq(chipSentence(), UI_TEXT.chip_text,
        'the chip does not promise devices anywhere while that door cannot open');

    console.log('\n8b. installed, not ready, and a url on the wire anyway');
    setState(SIGNED_OUT_WITH_A_STALE_URL);
    await window.PhoneMode.refresh();
    await settle();
    assert(!document.getElementById('phone-mode-wifi-fold'),
        'a panel branching on `installed` led with a code that cannot work and '
        + 'put the only working one under a fold');
    eq(_select(panel, '.pm-section')[0].children[0].textContent, UI_TEXT.wifi_heading,
        'the wifi code leads, because READY is the branch and this PC is not');
    eq(chipSentence(), UI_TEXT.chip_text,
        'and the chip does not promise devices anywhere either');

    console.log('\n9. started by the launcher');
    setState(LOCKED);
    await window.PhoneMode.refresh();
    await settle();
    assert(document.getElementById('phone-mode-switch-btn').disabled,
        'the panel cannot pretend to close a door it did not open');
    assert(!!document.getElementById('phone-mode-locked'), 'and it says which window does');

    /* >>> THE CHIP CARRIES THE SAME RULE, AND UNTIL NOW NOTHING MEASURED IT. <<<
     * The case above asserts the PANEL's switch and the panel's note. The chip
     * has its own Off button, on screen whenever phone mode is on, and it is
     * the control the person actually reaches for -- the panel has to be opened
     * first. `offBtn.disabled = busy || locked` was correct and untested: with
     * `|| locked` deleted, this suite returned 108 passed, 0 failed, exit 0.
     * A guard with no proof is the class R1 had to fix in this same feature. */
    const chipOff = document.getElementById('phone-mode-chip-off');
    assert(!!chipOff, 'the chip is on screen while phone mode is on, lock or no lock');
    assert(chipOff.disabled,
        'the chip Off is live while the launcher holds the door, so the person '
        + 'presses the control they can actually see and nothing happens');

    /* And a dead control says WHY, in the SAME sentence the panel uses -- read
     * off the payload, never a second copy in the component, because a second
     * copy is a second place for it to drift. Without this the person presses a
     * button that does nothing and the explanation is inside a panel they have
     * not opened. */
    eq(chipOff.title, LOCKED.locked_note,
        'the disabled chip Off explains itself with the same sentence the panel uses');
    assert((chipOff.getAttribute('aria-label') || '').indexOf(LOCKED.locked_note) !== -1,
        'and a screen reader is told the reason too, not just sighted users');

    console.log('\n9b. the lock lifts');
    setState(WIFI_ONLY);
    await window.PhoneMode.refresh();
    await settle();
    const chipOffFree = document.getElementById('phone-mode-chip-off');
    assert(!chipOffFree.disabled, 'the chip Off works again when nothing holds the door');
    eq(chipOffFree.title, '',
        'and the reason is CLEARED, not left behind to explain a control that '
        + 'is now perfectly usable');

    console.log('\n10. something went wrong');
    setState(Object.assign({}, OFF, { problem: 'Another program on this PC is already using the address the IDE needs.' }));
    await window.PhoneMode.refresh();
    await settle();
    const problem = document.getElementById('phone-mode-problem');
    assert(!!problem && !problem.hidden, 'the failure is shown, not swallowed');
    assert(problem.textContent.length > 0, 'and it has something to say');

    console.log('\n11. closing');
    _focused = null;
    global.document._fire('keydown', { key: 'Escape', stopPropagation: () => {} });
    assert(panel.hidden, 'Escape closes the panel');
    eq(toggle.getAttribute('aria-expanded'), 'false', 'and the switch says so');
    assert(_focused === toggle, 'and the caret goes back to the switch');
}

async function onThePhone() {
    console.log('\n12. on the phone');
    freshWorld('192.168.1.23');
    const toolbar = makeElement('div');
    toolbar.setAttribute('id', 'ide-toolbar');
    global.document.body.appendChild(toolbar);
    setState(OFF);
    load();
    global.document._fire('DOMContentLoaded');
    await settle();

    // phoneparity (2026-09-23): the phone is the desktop. Until then neither
    // the switch nor the panel existed on the phone. The chip stays a PC-only
    // warning: on the phone it covered the chat box and said nothing new.
    assert(!!document.getElementById('phone-mode-toggle'),
        'the switch is on the phone too: the surface answers the phone as it answers the PC');
    assert(!!document.getElementById('phone-mode-panel'), 'and the panel');
    assert(!document.getElementById('phone-mode-chip'), 'and no chip over the chat box');
    assert(!document.getElementById('phone-mode-off-page'), 'and no off page while the IDE answers');

    console.log('\n12b. Off on the phone asks first, inline, in the ruled words, caret on Cancel');
    setState(WIFI_ONLY);
    await window.PhoneMode.refresh();
    await settle();
    let nativeAsks = 0;
    global.window.confirm = () => { nativeAsks += 1; return true; };
    document.getElementById('phone-mode-toggle').dispatch('click');   // opens the panel
    await settle();
    _calls = [];
    eq(document.getElementById('phone-mode-switch-btn').textContent, UI_TEXT.turn_off_label,
        'the panel on the phone offers Off');
    document.getElementById('phone-mode-switch-btn').dispatch('click');
    await settle();
    const offAsk = document.getElementById('phone-mode-off-ask');
    assert(!!offAsk, 'Off on the phone asks inline');
    eq(offAsk.textContent, UI_TEXT.turn_off_from_phone_ask, 'in the ruled words');
    eq(document.getElementById('phone-mode-off-confirm').textContent,
        UI_TEXT.turn_off_from_phone_confirm_label, 'the yes in the ruled words');
    eq(document.getElementById('phone-mode-off-cancel').textContent,
        UI_TEXT.turn_off_from_phone_cancel_label, 'the cancel in the ruled words');
    assert(_focused === document.getElementById('phone-mode-off-cancel'),
        'the caret is on Cancel: a Yes cannot be undone from the phone');
    assert(!document.getElementById('phone-mode-switch-btn'), 'the question replaces the switch');
    assert(!_calls.some((c) => c.method === 'POST'), 'and asking sends nothing');
    document.getElementById('phone-mode-off-cancel').dispatch('click');
    await settle();
    assert(!document.getElementById('phone-mode-off-ask'), 'Cancel closes the question');
    assert(_focused === document.getElementById('phone-mode-switch-btn'), 'and the caret goes back to the switch');
    assert(!_calls.some((c) => c.method === 'POST'), 'and a No sends nothing');
    const refused = await window.PhoneMode.turnOff();
    assert(refused && refused.declined === true, 'turnOff() with no Yes on the phone is declined');
    assert(!_calls.some((c) => c.method === 'POST'), 'and sends nothing');
    document.getElementById('phone-mode-switch-btn').dispatch('click');
    await settle();
    document.getElementById('phone-mode-off-confirm').dispatch('click');
    await settle();
    assert(_calls.some((c) => c.method === 'POST' && /\/off$/.test(c.url)), 'and a Yes turns it off');
    eq(nativeAsks, 0, 'the browser confirm() is never used');
    delete global.window.confirm;
    setState(OFF);

    console.log('\n13. the switch is turned off under it');
    _answers.status = 403;              // the SERVER speaking: it no longer knows this phone
    global.document._fire('visibilitychange');
    await settle();
    await settle();
    const page = document.getElementById('phone-mode-off-page');
    assert(!!page, 'a refusal from the server shows the off page at once');
    eq(document.getElementById('phone-mode-off-title').textContent, UI_TEXT.off_page_title,
        'with the ruled title');
    assert(page.textContent.indexOf(UI_TEXT.off_page_body) >= 0, 'and the ruled body');
    const retry = document.getElementById('phone-mode-off-retry');
    eq(retry.textContent, UI_TEXT.off_page_retry, 'and a way to check again');

    console.log('\n14. and it comes back');
    _answers.status = 0;
    delete _answers.status;
    retry.dispatch('click');
    await settle();
    await settle();
    assert(!document.getElementById('phone-mode-off-page'),
        'checking again clears the page when the IDE answers');

    // phonelink D6: the PC shows "open on the IDE now" only while the phone's
    // requests are fresh, so a page the person is not looking at stops asking.
    console.log('\n15. a hidden phone page stops asking, and a shown one asks at once');
    const realSet = global.setInterval;
    const realClear = global.clearInterval;
    const cleared = [];
    const armed = [];
    global.clearInterval = (t) => { cleared.push(t); return realClear(t); };
    global.setInterval = (fn, ms) => { armed.push(ms); return realSet(fn, ms); };
    try {
        global.document.hidden = true;
        global.document._fire('visibilitychange');
        await settle();
        eq(cleared.length, 1, 'hiding the page stops the two-second probe');
        const before = _calls.length;
        global.document._fire('visibilitychange');     // still hidden: nothing asked
        await settle();
        eq(_calls.length, before, 'a hidden page asks nothing');
        global.document.hidden = false;
        global.document._fire('visibilitychange');
        await settle();
        assert(_calls.length > before && _calls[_calls.length - 1].url.indexOf('/api/health') === 0,
            'showing the page asks at once');
        eq(armed.length, 1, 'and starts the beat again, once');
    } finally {
        global.setInterval = realSet;
        global.clearInterval = realClear;
    }
}

// ----------------------------------------------------------------------
// The loop door, rendered.
// ----------------------------------------------------------------------

async function bootPc(initial) {
    const world = freshWorld('127.0.0.1');
    const toolbar = makeElement('div');
    toolbar.setAttribute('id', 'ide-toolbar');
    world.body.appendChild(toolbar);
    setState(initial);
    load();
    global.document._fire('DOMContentLoaded');
    await settle();
}

async function theLoopDoor() {
    console.log('\n--- the third code: your loop ---');

    console.log('\n1. phone mode on, loop door OPEN');
    await bootPc(OFF);
    setState(LOOP_OPEN);
    await window.PhoneMode.turnOn();
    await settle();

    const section = document.getElementById('phone-mode-loop');
    assert(!!section, 'the loop section is rendered when the loop door is open');
    eq(section.children[0].textContent, UI_TEXT.loop_heading,
        'it is headed with the ruled words');
    const qr = document.getElementById('phone-mode-loop-qr');
    assert(!!qr, 'the loop code is rendered');
    assert(qr.getAttribute('src').indexOf('/api/phonemode/qr?which=loop') === 0,
        'and it is drawn by the code route, asking for the loop code');
    eq(qr.getAttribute('alt'), UI_TEXT.qr_alt, 'it carries the ruled alternative text');
    eq(document.getElementById('phone-mode-loop-url').textContent, LOOP_OPEN.loop_url,
        'the typed fallback is the loop address');
    eq(document.getElementById('phone-mode-loop-reach').textContent, UI_TEXT.loop_reach,
        'and the panel says what this second door exposes, in the ruled words');
    assert(!document.getElementById('phone-mode-loop-problem'),
        'no excuse is shown beside a code that works');

    // The copy button is the same one every other address gets. Reused, never
    // re-copied -- phonemode-split's finding.
    const copy = document.getElementById('phone-mode-loop-copy');
    assert(!!copy, 'the loop address has a Copy button like the others');
    eq(copy.textContent, UI_TEXT.copy_label, 'labelled with the same ruled word');

    console.log('\n   the loop section, exactly as rendered:');
    console.log('     heading: ' + JSON.stringify(section.children[0].textContent));
    console.log('     url    : ' + JSON.stringify(
        document.getElementById('phone-mode-loop-url').textContent));
    console.log('     reach  : ' + JSON.stringify(
        document.getElementById('phone-mode-loop-reach').textContent));

    console.log('\n2. the door that did NOT open -- a sentence, and NO code');
    await bootPc(OFF);
    setState(LOOP_BLOCKED);
    await window.PhoneMode.turnOn();
    await settle();

    const problem = document.getElementById('phone-mode-loop-problem');
    assert(!!problem, 'the panel says why the loop did not open');
    eq(problem.textContent, LOOP_BLOCKED.loop_problem,
        'in the server own plain sentence, not one invented here');
    assert(!document.getElementById('phone-mode-loop-qr'),
        '>>> and there is NO code beside it -- a dead code is worse than none');
    assert(!document.getElementById('phone-mode-loop-url'),
        'and no address to type either');
    assert(!!document.getElementById('phone-mode-loop'),
        'the section is still there, carrying the sentence');
    console.log('     says   : ' + JSON.stringify(problem.textContent));

    console.log('\n3. nothing tried -- the panel says NOTHING about the loop');
    await bootPc(OFF);
    setState(WIFI_ONLY);
    await window.PhoneMode.turnOn();
    await settle();
    assert(!document.getElementById('phone-mode-loop'),
        'no loop section at all when neither a code nor a reason was sent');
    assert(!document.getElementById('phone-mode-loop-qr'), 'and no code');
    assert(!!document.getElementById('phone-mode-wifi-qr'),
        'while the wifi code is still there, so this is not a dead panel');

    console.log('\n4. phone mode OFF shows no loop anything');
    await bootPc(OFF);
    setState(LOOP_OPEN);
    await window.PhoneMode.turnOn();
    await settle();
    assert(!!document.getElementById('phone-mode-loop'), 'on: the loop is there');
    setState(OFF);
    await window.PhoneMode.turnOff();
    await settle();
    assert(!document.getElementById('phone-mode-loop'),
        'off: the loop section is gone with everything else');
    assert(!document.getElementById('phone-mode-loop-qr'), 'and so is its code');
}

(async function main() {
    console.log('phonemode components -- rendered, not read\n');
    assert(Object.keys(UI_TEXT).length >= 30,
        'the ruled copy was read out of server/phonemode.py (' + Object.keys(UI_TEXT).length + ' strings)');
    try {
        await atThePc();
        await theLoopDoor();
        await onThePhone();
    } catch (err) {
        _failed += 1;
        console.log('  FAIL  the harness itself threw: ' + (err && err.stack));
    }
    console.log('\n' + _passed + ' passed, ' + _failed + ' failed');
    process.exit(_failed ? 1 : 0);
}());
