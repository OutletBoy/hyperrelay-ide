/**
 * Streaming Indicator Ordering -- Tripwire Tests
 * =============================================
 * Pins the by-construction guarantee added 2026-07-20: the StreamingMarkdownRenderer
 * keeps the "AI is working" streaming wave (`.streaming-meta`) structurally LAST in
 * the stream container, so every appended block (text / tool card / thought bubble /
 * approval card / web-search card) renders ABOVE it for the whole life of the stream.
 *
 * ROOT CAUSE this guards: the approval card (approval.js -> rebuild-approval-card.js)
 * appends straight into the container via insertAdjacentHTML('beforeend', ...) WITHOUT
 * the flush()/resume() dance the text/tool/thought/web-search handlers use, so the
 * card landed AFTER the wave and stayed there (indicator no longer last).
 *
 * MUTATION CAUGHT: delete or break the MutationObserver re-anchor in
 * streaming-renderer.js create() (or the _anchorWaveLast body) and Test 2 fails --
 * the simulated approval-card insertion leaves the wave non-last after observer
 * delivery. Test 1 additionally fails vacuous-deletion: if the observer is never
 * wired, no instance is registered.
 *
 * Run: node tests/test_streaming_indicator_order.js
 */

// ─── Minimal DOM Shim (Node.js environment) ──────────────────────────
const _docElements = {};
const _docHead = { children: [], appendChild(el) { this.children.push(el); } };

function _createElement(tag) {
    const el = {
        _tag: tag,
        id: '',
        className: '',
        textContent: '',
        innerHTML: '',
        parentNode: null,
        children: [],
        style: {},
        dataset: {},
        classList: {
            _classes: [],
            add(c) { if (!this._classes.includes(c)) this._classes.push(c); },
            remove(c) { this._classes = this._classes.filter(x => x !== c); },
            contains(c) { return this._classes.includes(c); },
        },
        setAttribute() {},
        getAttribute() { return null; },
        appendChild(child) {
            // Detach from any prior parent (models real Node.appendChild move semantics).
            if (child.parentNode && child.parentNode !== el) {
                const idx = child.parentNode.children.indexOf(child);
                if (idx > -1) child.parentNode.children.splice(idx, 1);
            }
            const existingIdx = el.children.indexOf(child);
            if (existingIdx > -1) el.children.splice(existingIdx, 1);
            child.parentNode = el;
            el.children.push(child);
            if (child.id) _docElements[child.id] = child;
            return child;
        },
        removeChild(child) {
            const idx = el.children.indexOf(child);
            if (idx > -1) el.children.splice(idx, 1);
            child.parentNode = null;
            return child;
        },
        // Models container.insertAdjacentHTML('beforeend', html): appends a new
        // last child. This is exactly how renderApprovalCard() inserts its card.
        insertAdjacentHTML(pos, html) {
            if (pos !== 'beforeend') return;
            const child = _createElement('div');
            const cm = /class="([^"]*)"/.exec(html);
            if (cm) child.className = cm[1];
            const im = /id="([^"]*)"/.exec(html);
            if (im) child.id = im[1];
            el.appendChild(child);
        },
        querySelector(sel) {
            if (sel.startsWith('.')) {
                const cls = sel.slice(1);
                for (const c of el.children) {
                    if (c.className && c.className.split(/\s+/).includes(cls)) return c;
                    const deep = c.querySelector ? c.querySelector(sel) : null;
                    if (deep) return deep;
                }
            }
            return null;
        },
        querySelectorAll() { return []; },
        addEventListener() {},
        removeEventListener() {},
        closest() { return null; },
    };
    return el;
}

// ─── MutationObserver Shim (records instances; manual delivery) ───────
// Real MutationObserver batches records into microtasks; the test drives that
// delivery synchronously via _trigger() so ordering is deterministic.
const _observers = [];
class ShimMutationObserver {
    constructor(cb) { this._cb = cb; this._connected = false; this._target = null; this._opts = null; _observers.push(this); }
    observe(target, opts) { this._target = target; this._opts = opts; this._connected = true; }
    disconnect() { this._connected = false; }
    takeRecords() { return []; }
    _trigger() { if (this._connected) this._cb([{ type: 'childList' }], this); }
}

// ─── Globals ─────────────────────────────────────────────────────────
global.document = {
    createElement: _createElement,
    getElementById(id) { return _docElements[id] || null; },
    head: _docHead,
    querySelectorAll() { return []; },
};
global.window = global;
global.MutationObserver = ShimMutationObserver;
// rAF as no-op: the render loop is irrelevant to ordering (the wave is anchored
// directly + by the observer, not by the render tick), and a no-op keeps the
// Node event loop from staying alive.
global.requestAnimationFrame = function () { return 1; };
global.cancelAnimationFrame = function () {};
global.Prism = { languages: {}, highlight: (c) => c };

// StreamingWave shim: build() -> <div class="streaming-meta">, the real wave's root.
global.StreamingWave = {
    build() { const w = _createElement('div'); w.className = 'streaming-meta'; return w; },
    destroy(w) { if (w && w.parentNode) w.parentNode.removeChild(w); },
};

// ─── Load module under test ──────────────────────────────────────────
const fs = require('fs');
const path = require('path');
const src = fs.readFileSync(path.resolve(__dirname, '..', 'js', 'ui', 'streaming-renderer.js'), 'utf-8');
eval(src);
const SMR = window.StreamingMarkdownRenderer;

// ─── Tiny assert harness ─────────────────────────────────────────────
let _passed = 0, _failed = 0, _group = '';
function group(n) { _group = n; console.log(`\n=== ${n} ===`); }
function assert(cond, label) {
    if (cond) { _passed++; console.log(`  PASS [${_group}] ${label}`); }
    else { _failed++; console.error(`  FAIL [${_group}] ${label}`); }
}
function lastChild(container) {
    return container.children.length ? container.children[container.children.length - 1] : null;
}
function isWave(el) { return !!el && el.className && el.className.includes('streaming-meta'); }

// ═══════════════════════════════════════════════════════════════════════
group('1. Observer wired (mechanism exists)');
// Guards against silent deletion of the by-construction re-anchor.
const c1 = _createElement('div');
const obsBefore = _observers.length;
const inst1 = SMR.create(c1);
assert(inst1 !== null, '1.1 create() returns an instance');
assert(isWave(lastChild(c1)), '1.2 wave (.streaming-meta) is the LAST child right after create()');
assert(_observers.length === obsBefore + 1, '1.3 a MutationObserver was constructed by create()');
const obs1 = _observers[_observers.length - 1];
assert(obs1._connected === true, '1.4 the observer is observing (connected)');
assert(obs1._target === c1, '1.5 the observer watches the stream container');
assert(obs1._opts && obs1._opts.childList === true, '1.6 the observer watches childList mutations');

// ═══════════════════════════════════════════════════════════════════════
group('2. Approval-card insertion is re-anchored below the wave');
// Reproduces the exact defect: an insertion path that does NOT flush()/resume()
// (renderApprovalCard -> container.insertAdjacentHTML(beforeend)) drops a card
// AFTER the wave; the observer must move the wave back to last.
c1.insertAdjacentHTML('beforeend', '<div id="rac-1" class="rac-card"></div>');
assert(!isWave(lastChild(c1)), '2.1 immediately after insertion the wave is NOT last (regression state)');
assert(lastChild(c1).className.includes('rac-card'), '2.2 the approval card is the transient last child');
obs1._trigger(); // deliver the childList mutation (async in real DOM)
assert(isWave(lastChild(c1)), '2.3 after observer delivery the wave is re-anchored LAST');
assert(c1.children.some(ch => ch.className.includes('rac-card')), '2.4 the approval card is still present (moved above, not removed)');

// ═══════════════════════════════════════════════════════════════════════
group('3. Re-anchor converges (idempotent, no thrash)');
const beforeKids = c1.children.length;
obs1._trigger(); // second delivery -- wave already last, must be a no-op
assert(isWave(lastChild(c1)), '3.1 wave stays last on a redundant delivery');
assert(c1.children.length === beforeKids, '3.2 no child added/removed on redundant delivery');

// ═══════════════════════════════════════════════════════════════════════
group('4. flush()/resume() path still ends with the wave last');
// The existing tool/thought/web-search cooperation must keep working.
const c4 = _createElement('div');
const inst4 = SMR.create(c4);
inst4.appendDelta('hello');
inst4.flush(); // wave detached ahead of a tool card
assert(!isWave(lastChild(c4)) || c4.children.length === 1, '4.1 wave detached after flush()');
c4.insertAdjacentHTML('beforeend', '<div class="tool-card"></div>'); // tool card inserted while detached
const obs4 = _observers[_observers.length - 1];
obs4._trigger(); // observer must NOT re-add a detached wave prematurely
assert(lastChild(c4).className.includes('tool-card'), '4.2 detached wave is not force-added mid-insertion');
inst4.resume(); // resume re-attaches the wave last
assert(isWave(lastChild(c4)), '4.3 wave is last again after resume()');

// ═══════════════════════════════════════════════════════════════════════
group('5. Teardown disconnects the observer');
inst1.finalize();
assert(obs1._connected === false, '5.1 finalize() disconnects the observer');
inst4.destroy();
assert(obs4._connected === false, '5.2 destroy() disconnects the observer');

// ─── Summary ─────────────────────────────────────────────────────────
console.log(`\n${'='.repeat(60)}`);
console.log(`Streaming Indicator Ordering: ${_passed} passed, ${_failed} failed (${_passed + _failed} total)`);
console.log('='.repeat(60));
if (_failed > 0) process.exit(1);
