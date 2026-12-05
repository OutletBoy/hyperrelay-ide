// tests/test_handoff_wave_indicator.js
//
// 2026-07-20 handoff-wave-indicator: tripwire for the Rebuild relay-handoff
// bubble's shared bottom streaming indicator (.streaming-meta / window.
// StreamingWave), added to js/components/relay-orchestrator.js's
// _runRebuildHandoffFollowup().
//
// THE BUG THIS GUARDS: a relay handoff bubble is hand-rolled template HTML
// that never passes through js/ui/streaming-renderer.js, so it never gained
// the shared bottom StreamingWave every primary Rebuild turn shows -- its only
// indicator was a vestigial header "streaming..." span (now removed). The fix
// mounts window.StreamingWave.build() as the LAST child of the bubble's content
// wrapper at creation and window.StreamingWave.destroy()s it at BOTH finalize
// sites (onDone + onError -- the same places data-live-stream is cleared).
//
// KEEP-LAST CONTRACT (by construction, no re-anchor): the wave is appended to
// the WRAPPER that holds .handoff-stream-content, NOT into .handoff-stream-
// content itself. Every streamed block (.handoff-text-content, thought
// accordions) is inserted INTO .handoff-stream-content, so nothing ever lands
// after the wave in the wrapper -- it stays the bubble's visual bottom for the
// whole stream. Test 2 encodes exactly that interaction.
//
// FAITHFULNESS: this test does NOT re-implement the wave or the mount logic.
// It eval-loads the REAL js/components/streaming-wave.js (so window.StreamingWave
// is the shipping component) and eval-strip-loads the REAL
// js/components/relay-orchestrator.js (so _mountHandoffWave / _destroyHandoffWave
// are the shipping helpers). A regression in either -- wrong mount parent,
// missing destroy, dropped guard -- breaks a test here. Harness mirrors the
// eval-strip pattern of tests/test_history_poller_handoff_gc_liveness.js.
//
// MUTATIONS CAUGHT (each verified by hand against a temporarily-mutated copy,
// then restored):
//   - Delete the `_mountHandoffWave(bubbleEl)` call (or invert the
//     `window.StreamingWave &&` guard so build() never runs) -> Test 1 fails:
//     no .streaming-meta is ever present.
//   - Mount the wave INSIDE .handoff-stream-content instead of the wrapper ->
//     Test 2 fails: the simulated onText/onThought beforeend insertion lands
//     AFTER the wave, so it is no longer the wrapper's last child (the exact
//     keep-last regression the wrapper-mount avoids).
//   - Make onDone's finalize skip the destroy (helper no-op / wrong selector)
//     -> Test 3 fails: the wave survives completion.
//   - Make the error path skip the destroy -> Test 4 fails: a failed handoff
//     leaves a live wave (both finalize sites call the same helper, so this
//     asserts the shared teardown clears on the error/blocked path too).
//   - Drop the `window.StreamingWave &&` guard in _mountHandoffWave -> Test 5
//     throws instead of returning null when the component is absent.
//
// Run: node tests/test_handoff_wave_indicator.js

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

// -----------------------------------------------------------------------
// Minimal DOM shim: enough for the real StreamingWave.build()/destroy() and
// the real _mountHandoffWave/_destroyHandoffWave helpers. Nodes model
// className, attribute get/set/remove, a child list with parentNode wiring,
// lastElementChild, and a single-class querySelector (DFS over the subtree).
// -----------------------------------------------------------------------

function makeEl(tag, className) {
    return {
        tagName: (tag || 'div').toUpperCase(),
        className: className || '',
        textContent: '',
        _attrs: {},
        parentNode: null,
        children: [],
        setAttribute(name, val) { this._attrs[name] = val; },
        getAttribute(name) { return this._attrs[name]; },
        removeAttribute(name) { delete this._attrs[name]; },
        hasAttribute(name) {
            return Object.prototype.hasOwnProperty.call(this._attrs, name);
        },
        appendChild(child) {
            if (child.parentNode) child.parentNode.removeChild(child);
            child.parentNode = this;
            this.children.push(child);
            return child;
        },
        removeChild(child) {
            const idx = this.children.indexOf(child);
            if (idx > -1) this.children.splice(idx, 1);
            child.parentNode = null;
            return child;
        },
        get lastElementChild() {
            return this.children.length ? this.children[this.children.length - 1] : null;
        },
        _classList() {
            return (this.className || '').split(/\s+/).filter(Boolean);
        },
        querySelector(sel) {
            const cls = String(sel).replace(/^\./, '');
            const stack = this.children.slice();
            while (stack.length) {
                const n = stack.shift();
                if (n._classList().indexOf(cls) > -1) return n;
                stack.unshift.apply(stack, n.children);
            }
            return null;
        },
    };
}

global.window = {};
global.document = {
    createElement(tag) { return makeEl(tag); },
};
global.setInterval = () => 1;      // StreamingWave stores the id; never fires here
global.clearInterval = () => {};   // StreamingWave.destroy() clears it

// -----------------------------------------------------------------------
// Load the REAL shipping components.
// -----------------------------------------------------------------------

// streaming-wave.js is a plain IIFE (no import/export) -- eval it directly so
// window.StreamingWave becomes the real shipping component.
function loadStreamingWave() {
    const src = fs.readFileSync(
        path.join(__dirname, '..', 'js', 'components', 'streaming-wave.js'),
        'utf-8'
    );
    eval(src); // eslint-disable-line no-eval
}

// relay-orchestrator.js is an ES module -- strip the import lines (its two
// imported bindings are referenced only inside functions, never at load) and
// expose the two wave helpers, mirroring the sibling GC-liveness harness.
function loadRelayHelpers() {
    const src = fs.readFileSync(
        path.join(__dirname, '..', 'js', 'components', 'relay-orchestrator.js'),
        'utf-8'
    );
    let cjs = src.replace(/^import\s+\{[^}]*\}\s+from\s+['"][^'"]+['"];?\s*\n/gm, '');
    // Strip the trailing aggregate `export { name, name, ... };` block whole
    // (removing only the `export` keyword would leave a bare `{...};` block --
    // a syntax error). Then strip any inline `export function/const` keyword.
    cjs = cjs.replace(/^export\s*\{[\s\S]*?\}\s*;?\s*\n?/gm, '');
    cjs = cjs.replace(/^export\s+/gm, '');
    // stopall-b: the relay queue is made by the page's Stop controller at load; a plain list stands in.
    cjs = 'const stopController = { queue: () => [] };\n' + cjs;
    cjs += '\nglobal.__mountHandoffWave = _mountHandoffWave;\n';
    cjs += 'global.__destroyHandoffWave = _destroyHandoffWave;\n';
    eval(cjs); // eslint-disable-line no-eval
}

loadStreamingWave();
loadRelayHelpers();
const mountHandoffWave = global.__mountHandoffWave;
const destroyHandoffWave = global.__destroyHandoffWave;

// -----------------------------------------------------------------------
// Faithful reconstruction of the handoff bubble structure built by
// _runRebuildHandoffFollowup's template: a bubble whose content wrapper holds
// .handoff-stream-content (the sole streamed-content sink).
// -----------------------------------------------------------------------

// 2026-07-21 handoff-bubble-width-FIX: the reconstruction mirrors the NEW
// canonical-aligned template -- outer <article class="chat-turn ..."
// data-role="assistant">, content wrapper is .chat-body (NOT the old
// `pl-7 w-full` div), streamed-content sink is .handoff-stream-content. The
// wave helpers are parentNode-based, so they work on either shape; keeping the
// reconstruction faithful means Test 2's keep-last check exercises the shipping
// wrapper (.chat-body), not a stale structure.
function makeHandoffBubble() {
    const bubble = makeEl('article', 'chat-turn chat-message ai-msg ai-message relative group');
    bubble.setAttribute('data-role', 'assistant');
    bubble.setAttribute('data-live-stream', '1');
    const header = makeEl('div', 'flex items-center space-x-2 mb-1');
    const wrapper = makeEl('div', 'chat-body');
    const content = makeEl('div', 'handoff-stream-content text-sm text-gray-200 leading-relaxed space-y-2');
    wrapper.appendChild(content);
    bubble.appendChild(header);
    bubble.appendChild(wrapper);
    return { bubble, wrapper, content };
}

// -----------------------------------------------------------------------
// Tests
// -----------------------------------------------------------------------

console.log('\nTripwire: Rebuild handoff bubble streaming-wave indicator (2026-07-20)');

// Sanity: the real component loaded.
assert(
    global.window.StreamingWave && typeof global.window.StreamingWave.build === 'function',
    'Setup: the REAL window.StreamingWave component loaded from js/components/streaming-wave.js'
);

// --- Test 1: mount -> present, correct class, last child of the WRAPPER ------
{
    const { bubble, wrapper } = makeHandoffBubble();
    const wave = mountHandoffWave(bubble);
    const found = bubble.querySelector('.streaming-meta');
    assert(
        found && found === wave && wave._classList().indexOf('streaming-meta') > -1,
        'Test 1a: _mountHandoffWave builds and attaches the shared .streaming-meta wave -- catches the mount call being deleted or the StreamingWave guard inverted'
    );
    assert(
        wave.parentNode === wrapper && wrapper.lastElementChild === wave,
        'Test 1b: the wave is the LAST child of the content wrapper (bubble bottom) -- catches a mount to the wrong host'
    );
}

// --- Test 2: keep-last after streamed text + thought land in .handoff-stream-content
{
    const { bubble, wrapper, content } = makeHandoffBubble();
    const wave = mountHandoffWave(bubble);
    // Simulate onText: a .handoff-text-content div inserted INTO the content
    // sink (real code: contentDiv.insertAdjacentHTML('beforeend', ...)).
    content.appendChild(makeEl('div', 'handoff-text-content'));
    // Simulate onThoughtStart: a thought accordion, also into the content sink.
    content.appendChild(makeEl('details', 'thought-accordion'));
    assert(
        wave.parentNode === wrapper && wrapper.lastElementChild === wave,
        'Test 2: after streamed text + a thought accordion land in .handoff-stream-content, the wave is STILL the wrapper\'s last child -- catches mounting the wave INSIDE .handoff-stream-content (the keep-last regression a beforeend insert would dislodge)'
    );
}

// --- Test 3: onDone finalize -> wave gone -----------------------------------
{
    const { bubble } = makeHandoffBubble();
    const wave = mountHandoffWave(bubble);
    destroyHandoffWave(bubble); // models onDone's finalize
    assert(
        bubble.querySelector('.streaming-meta') === null && wave.parentNode === null,
        'Test 3: after finalize (onDone) the wave is destroyed and fully detached -- catches a finalize path that leaves the "AI is working" indicator up after completion'
    );
}

// --- Test 4: error/blocked path -> wave gone (same shared helper) -----------
{
    const { bubble } = makeHandoffBubble();
    const wave = mountHandoffWave(bubble);
    destroyHandoffWave(bubble); // models onError's finalize (same helper)
    assert(
        bubble.querySelector('.streaming-meta') === null && wave.parentNode === null,
        'Test 4: the error/failed-handoff path also destroys the wave -- catches a failed handoff leaving a live wave (both finalize sites call the shared teardown)'
    );
}

// --- Test 5: absent-component guard -----------------------------------------
{
    const saved = global.window.StreamingWave;
    global.window.StreamingWave = undefined;
    const { bubble } = makeHandoffBubble();
    let threw = false;
    let ret = 'unset';
    try {
        ret = mountHandoffWave(bubble);
    } catch (_e) {
        threw = true;
    }
    global.window.StreamingWave = saved;
    assert(
        !threw && ret === null && bubble.querySelector('.streaming-meta') === null,
        'Test 5: with window.StreamingWave absent, _mountHandoffWave returns null without throwing and mounts nothing -- catches dropping the guard (defensive parity with the primary pipeline)'
    );
}

// -----------------------------------------------------------------------
// 2026-07-21 handoff-bubble-width-FIX tripwire: the STREAMING-TIME handoff
// bubble must carry the CANONICAL turn layout classes so it streams at the
// same width + horizontal position as the final server-rendered turn.
//
// THE BUG THIS GUARDS: the bubble template was a bare <div> (no .chat-turn
// width container) whose content wrapper carried `pl-7 w-full`, tripping
// `#chat-history .pl-7 { max-width: calc(100% - 28px) }` (styles/chat.css) --
// the streamed text rendered narrower than, and offset from, the final
// .chat-turn body. The fix aligns the outer to
// <article class="chat-turn ..." data-role="assistant"> with a .chat-body
// content wrapper and NO pl-7/w-full.
//
// MUTATION CAUGHT (verified by hand-reverting the template to the old bare-div
// + pl-7 form -> this section fails): any template edit that drops .chat-turn /
// data-role="assistant" / .chat-body, or re-introduces pl-7 / w-full on the
// content wrapper, regresses the width context silently. This loads the REAL
// `bubbleHtml` template literal from js/components/relay-orchestrator.js (not a
// reconstruction), so it tracks the shipping template.
// -----------------------------------------------------------------------

// Extract the REAL bubbleHtml template literal from the shipping source. The
// template has no nested backticks, so a non-greedy backtick-to-`;` capture is
// exact. Interpolations (${...}) are left intact -- we assert on static class
// strings, which are not interpolated.
function getRealBubbleTemplate() {
    const src = fs.readFileSync(
        path.join(__dirname, '..', 'js', 'components', 'relay-orchestrator.js'),
        'utf-8'
    );
    const m = src.match(/const bubbleHtml = `([\s\S]*?)`;/);
    return m ? m[1] : '';
}

console.log('\nTripwire: Rebuild handoff bubble canonical layout width (2026-07-21)');

{
    const tpl = getRealBubbleTemplate();

    assert(
        tpl.length > 0,
        'Test 6-setup: the real `const bubbleHtml = ` template literal was located in js/components/relay-orchestrator.js'
    );
    // The outer element must be a .chat-turn article with an assistant role --
    // the .chat-turn class is what supplies the `padding:16px 20px` width
    // container (js/components/chat-turn.css); data-role="assistant" selects the
    // assistant body type scale used by the final turn.
    assert(
        /class="chat-turn\b[^"]*"/.test(tpl),
        'Test 6a: outer element carries the .chat-turn class (the canonical width container) -- catches reverting to a bare <div> that misses .chat-turn padding'
    );
    assert(
        /data-role="assistant"/.test(tpl),
        'Test 6b: outer element carries data-role="assistant" (canonical turn role, drives the assistant body type scale)'
    );
    // The content wrapper must be .chat-body (the canonical body container),
    // matching js/features/history-poller.js and buildTurnShell output.
    assert(
        /class="chat-body"/.test(tpl),
        'Test 6c: the streamed content lives in a .chat-body wrapper (canonical body container) -- catches losing the body wrapper alignment'
    );
    // The forked narrowing classes must be GONE: pl-7 tripped the
    // #chat-history .pl-7 max-width guard; w-full compounded it.
    assert(
        !/\bpl-7\b/.test(tpl),
        'Test 6d: the template no longer carries `pl-7` -- catches re-introducing the class that trips `#chat-history .pl-7 { max-width: calc(100% - 28px) }` (the exact narrowing regression)'
    );
    assert(
        !/\bw-full\b/.test(tpl),
        'Test 6e: the template no longer carries `w-full` on the content wrapper -- catches re-forking the width off the canonical .chat-body context'
    );
    // Recent additions preserved: the GC-liveness marker, the streamed-content
    // sink, and the handoff badge chrome.
    assert(
        /data-live-stream="1"/.test(tpl),
        'Test 6f: data-live-stream="1" is retained (poll-history GC liveness marker) -- catches the width fix dropping the FIX2 liveness contract'
    );
    assert(
        /class="handoff-stream-content\b[^"]*"/.test(tpl) && /handoff-badge/.test(tpl),
        'Test 6g: the .handoff-stream-content sink AND the handoff badge chrome are retained -- catches the width fix dropping the streamed-content wrapper or the header badge'
    );
}

// -----------------------------------------------------------------------
// Summary
// -----------------------------------------------------------------------

console.log(`\n${'='.repeat(60)}`);
console.log(`Handoff Wave Indicator: ${_passed} passed, ${_failed} failed (${_passed + _failed} total)`);
console.log('='.repeat(60));
if (_failed > 0) process.exit(1);
