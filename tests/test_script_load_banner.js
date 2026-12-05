/*
 * loadrefused: a script that fails to load is a visible banner, not a
 * silently dead feature.
 *
 * The guard is an INLINE first script in index.html so it cannot be the
 * thing that was refused. Tests extract that script; they do not keep a
 * second copy of the logic.
 *
 * Polarities:
 *   (a) a SCRIPT with a src produces the banner
 *   (b) a SCRIPT with no src does not (inline)
 *   (c) a non-SCRIPT error target does not
 *   (d) a clean load (no error) does not
 *   (e) the guard is the first <script> in index.html
 *
 * Run: node --test tests/test_script_load_banner.js
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');

const ROOT = path.join(__dirname, '..');
const INDEX = fs.readFileSync(path.join(ROOT, 'index.html'), 'utf-8');
const GUARD_RE = /<script\b([^>]*)>([\s\S]*?)<\/script>/i;

function firstScript() {
    const match = INDEX.match(GUARD_RE);
    assert.ok(match, 'index.html has no <script> tag');
    return { attrs: match[1] || '', body: match[2] || '', full: match[0] };
}

function makeEl(tag) {
    const attributes = {};
    const children = [];
    const el = {
        nodeType: 1,
        nodeName: String(tag).toUpperCase(),
        tagName: String(tag).toUpperCase(),
        children,
        childNodes: children,
        parentNode: null,
        style: {},
        id: '',
        textContent: '',
        innerHTML: '',
        setAttribute(k, v) {
            attributes[k] = String(v);
            if (k === 'id') el.id = String(v);
        },
        getAttribute(k) {
            if (k === 'id') return el.id || null;
            return Object.prototype.hasOwnProperty.call(attributes, k) ? attributes[k] : null;
        },
        hasAttribute(k) {
            return Object.prototype.hasOwnProperty.call(attributes, k) || (k === 'id' && !!el.id);
        },
        appendChild(child) {
            child.parentNode = el;
            children.push(child);
            return child;
        },
        insertBefore(child, ref) {
            child.parentNode = el;
            const idx = children.indexOf(ref);
            if (idx === -1) children.push(child);
            else children.splice(idx, 0, child);
            return child;
        },
    };
    return el;
}

function makeDoc() {
    const byId = Object.create(null);
    const html = makeEl('html');
    const body = makeEl('body');
    html.appendChild(body);
    const doc = {
        documentElement: html,
        body,
        createElement: makeEl,
        getElementById(id) { return byId[id] || null; },
        _index(el) { if (el.id) byId[el.id] = el; },
    };
    const realSet = html.appendChild;
    function track(el) {
        if (el && el.id) byId[el.id] = el;
        (el.children || []).forEach(track);
    }
    html.appendChild = function (child) {
        const out = realSet.call(html, child);
        track(child);
        return out;
    };
    html.insertBefore = function (child, ref) {
        child.parentNode = html;
        const idx = html.children.indexOf(ref);
        if (idx === -1) html.children.push(child);
        else html.children.splice(idx, 0, child);
        track(child);
        return child;
    };
    body.appendChild = function (child) {
        child.parentNode = body;
        body.children.push(child);
        track(child);
        return child;
    };
    body.insertBefore = function (child, ref) {
        child.parentNode = body;
        const idx = body.children.indexOf(ref);
        if (idx === -1) body.children.push(child);
        else body.children.splice(idx, 0, child);
        track(child);
        return child;
    };
    return doc;
}

function loadGuard() {
    const first = firstScript();
    assert.match(first.attrs, /id=["']hr-script-load-guard["']/,
        'the first <script> must be the inline guard (id=hr-script-load-guard), not a src that can be refused');
    assert.ok(!/\bsrc\s*=/.test(first.attrs),
        'the guard itself carries a src, so it can be the refused script');
    const listeners = [];
    const document = makeDoc();
    const windowObj = {
        document,
        addEventListener(type, fn, capture) {
            listeners.push({ type, fn, capture: !!capture });
        },
    };
    const run = new Function('window', first.body + '\nreturn window.HRScriptLoadGuard;');
    const guard = run(windowObj);
    assert.ok(guard, 'inline guard did not publish window.HRScriptLoadGuard');
    return { guard, window: windowObj, document, listeners };
}

test('(e) the script-load guard is the first script in index.html', () => {
    const first = firstScript();
    assert.match(first.attrs, /id=["']hr-script-load-guard["']/,
        'first <script> is not the inline guard; a refused earlier script would leave the banner dead too');
});

test('(a) a SCRIPT with a src produces the visible banner', () => {
    const { guard, document } = loadGuard();
    const script = makeEl('script');
    script.src = 'http://127.0.0.1:9/js/bootstrap.js';
    script.tagName = 'SCRIPT';
    guard.onError({ target: script });
    const banner = document.getElementById('hr-script-load-banner');
    assert.ok(banner, 'banner was not created for a failed script src');
    assert.equal(banner.getAttribute('data-testid'), 'script-load-banner');
    assert.equal(banner.getAttribute('role'), 'alert');
    const text = banner.children.map((c) => c.textContent).join(' ');
    assert.match(text, /bootstrap\.js/);
    assert.match(text, /failed to load/i);
});

test('(b) a SCRIPT with no src does not produce the banner', () => {
    const { guard, document } = loadGuard();
    const script = makeEl('script');
    script.tagName = 'SCRIPT';
    guard.onError({ target: script });
    assert.equal(document.getElementById('hr-script-load-banner'), null);
});

test('(c) a non-SCRIPT error target does not produce the banner', () => {
    const { guard, document } = loadGuard();
    const img = makeEl('img');
    img.src = 'http://127.0.0.1:9/missing.png';
    img.tagName = 'IMG';
    guard.onError({ target: img });
    assert.equal(document.getElementById('hr-script-load-banner'), null);
});

test('(d) a clean load does not produce the banner', () => {
    const { document, listeners } = loadGuard();
    assert.ok(listeners.some((l) => l.type === 'error' && l.capture),
        'guard did not install a capture-phase error listener');
    assert.equal(document.getElementById('hr-script-load-banner'), null);
});
