// tests/test_viewport_anchor.js
//
// Window-race slice (4b/4c/extraction) -- the SHARED viewport anchor:
// js/components/viewport-anchor.js.
//
// WHY THIS MODULE EXISTS, and therefore what this file has to pin.
//
//   Two security controls in the composer row (the grants chip and the history
//   button) each open a `position: fixed` panel anchored under themselves. The
//   history panel carried a right-edge clamp (D2); the grants panel carried
//   NONE (`left = rect.left`, bare). Both wrote their offsets exactly ONCE, at
//   open, and neither re-ran while the panel stayed open -- so a window resize
//   left the panel holding a viewport coordinate the layout had already moved
//   away from. Measured live at 1536px before this slice: open the panel at
//   900px (correctly clamped left to 488) then WIDEN to 1536 without closing,
//   and the panel sits 684.1px from the button it belongs to. Shrink instead and
//   it hangs 624px off the right edge, entirely invisible.
//
//   One defect, two copies of the same near-identical geometry -- which is the
//   shape session-identity.js was extracted to end (two copies of one rule fail
//   twice). So the clamp + the resize tracking live HERE, once, and both panels
//   consume them.
//
// This file pins the module ITSELF: the pure placement math with no DOM at all,
// and the attach/detach lifecycle. That BOTH real components route through it is
// a separate, behavioral question -- pinned in
// tests/test_security_panels_viewport_tracking.js, which loads the shipping
// components rather than this module's fakes.
//
// The pure function is the reason the math is testable without a browser: every
// edge case below (both edges, a panel wider than the viewport, a custom margin,
// an unmeasurable viewport) is one call and one assertion, where the pre-slice
// version could only be reached by opening a panel in a DOM shim.
//
// Run: node tests/test_viewport_anchor.js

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
// The window shim.
//
// `resize` listener bookkeeping is the whole point of group 3, so the shim
// counts registrations rather than swallowing them: "the listener is gone after
// close" is only a real assertion if a leak is observable here.
// ----------------------------------------------------------------------

const _listeners = Object.create(null);
function listenerCount(ev) { return (_listeners[ev] || []).length; }
function fireResize() {
    (_listeners.resize || []).slice().forEach((fn) => fn({ type: 'resize' }));
}

// ----------------------------------------------------------------------
// The FRAME shim (panel-drift slice).
//
// The settle re-verify is driven by requestAnimationFrame, so the queue is
// counted for the same reason the resize listeners are: "the loop retired
// itself" and "detach cancelled the pending frame" are only real assertions if
// a leak is observable here.
//
// Real rAF semantics are preserved deliberately: a callback registered DURING a
// frame runs on the NEXT one. The snapshot-then-clear below is what makes a
// self-rescheduling loop advance one frame per flush instead of spinning
// forever inside a single flush.
//
// The timestamp is the loop's ONLY clock -- it is the argument the browser
// already hands every rAF callback, so the test drives time by choosing the
// number it flushes with. No Date.now(), nothing wall-clock-dependent.
// ----------------------------------------------------------------------

const _frames = new Map();
let _nextFrameId = 1;
function frameCount() { return _frames.size; }
function flushFrame(timestamp) {
    const due = [..._frames.values()];
    _frames.clear();
    due.forEach((fn) => fn(timestamp));
}

global.window = {
    innerWidth: 1536,
    innerHeight: 800,
    addEventListener(ev, fn) { (_listeners[ev] = _listeners[ev] || []).push(fn); },
    removeEventListener(ev, fn) {
        if (_listeners[ev]) _listeners[ev] = _listeners[ev].filter((f) => f !== fn);
    },
    requestAnimationFrame(fn) {
        const id = _nextFrameId;
        _nextFrameId += 1;
        _frames.set(id, fn);
        return id;
    },
    cancelAnimationFrame(id) { _frames.delete(id); },
};
global.document = { documentElement: { clientWidth: 1536, clientHeight: 800 } };

/** A minimal stand-in for an anchor/panel element: a rect and a style bag. */
function fakeEl(rect) {
    return {
        _rect: rect || { top: 0, left: 0, right: 0, bottom: 0, width: 0, height: 0 },
        style: {},
        getBoundingClientRect() { return this._rect; },
        get offsetWidth() { return this._rect.width; },
        get offsetHeight() { return this._rect.height; },
    };
}

const MODULE_PATH = path.join(__dirname, '..', 'js', 'components', 'viewport-anchor.js');
if (!fs.existsSync(MODULE_PATH)) {
    assert(false, '0.0 js/components/viewport-anchor.js exists (shared module not created yet)');
    console.log(`\n${_passed} passed, ${_failed} failed`);
    process.exit(1);
}
eval(fs.readFileSync(MODULE_PATH, 'utf-8'));

const VA = global.window.HRViewportAnchor;

console.log('\n0. the module publishes its contract');
assert(VA && typeof VA.place === 'function', '0.0 window.HRViewportAnchor.place is a function');
assert(VA && typeof VA.attach === 'function', '0.1 window.HRViewportAnchor.attach is a function');
assert(VA && VA.GUTTER === 12,
    '0.2 the default gutter is 12 -- the SAME number as the CSS `max-width: calc(100vw - 24px)` '
    + 'on both panels (12 per side); a clamp that disagreed with the CSS would fight it');

// ----------------------------------------------------------------------
// 1. The pure placement math -- no DOM, no component, no open panel.
// ----------------------------------------------------------------------
console.log('\n1. place() -- the pure clamp math');
{
    const panel = { width: 400, height: 300 };
    const vp = { width: 1536, height: 800 };

    // The live geometry the pre-slice smoke measured: button at 1172, panel 400
    // wide, 1536 viewport -> 1172 + 400 = 1572, i.e. 36px of the outcome-badge
    // column off-screen with no page scroll to recover it.
    const right = VA.place({ left: 1172, bottom: 400 }, panel, vp, 12);
    assert(right.left + panel.width <= vp.width - 12,
        `1.1 the RIGHT edge is clamped inside the gutter (left ${right.left} + 400 <= 1524)`);
    assert(right.left === 1124, `1.2 ... by exactly the overflow, not more (expected 1124, got ${right.left})`);

    // The clamp SHIFTS; it never re-anchors. A fix that always right-aligned
    // would satisfy 1.1 and detach the panel from its control everywhere else.
    const roomy = VA.place({ left: 100, bottom: 400 }, panel, vp, 12);
    assert(roomy.left === 100,
        `1.3 with room to spare the panel stays left-aligned under its anchor (expected 100, got ${roomy.left})`);

    // The LEFT edge is protected too: rescuing one edge must not sacrifice the
    // other. At 380px the CSS max-width has already shrunk the panel to 356.
    const narrow = VA.place({ left: 300, bottom: 0 }, { width: 356 }, { width: 380 }, 12);
    assert(narrow.left === 12,
        `1.4 at a 380px viewport the panel is clamped to the left gutter, not past it `
        + `(expected 12, got ${narrow.left})`);

    // Panel genuinely wider than the viewport: maxLeft goes NEGATIVE, and the
    // left-edge floor is what stops the panel being pushed off-screen left.
    const wider = VA.place({ left: 300, bottom: 0 }, { width: 500 }, { width: 380 }, 12);
    assert(wider.left === 12,
        `1.5 a panel WIDER than the viewport pins to the left gutter rather than overflowing `
        + `left (expected 12, got ${wider.left})`);
}

console.log('\n2. place() -- margin, vertical offset, and unmeasurable inputs');
{
    const panel = { width: 400, height: 300 };
    const vp = { width: 1536, height: 800 };

    const m40 = VA.place({ left: 1172, bottom: 400 }, panel, vp, 40);
    assert(m40.left === 1536 - 40 - 400,
        `2.1 the margin is honoured as a parameter, not a baked-in 12 (expected 1096, got ${m40.left})`);

    const dflt = VA.place({ left: 1172, bottom: 400 }, panel, vp);
    assert(dflt.left === 1124,
        `2.2 an omitted margin falls back to the 12px gutter (expected 1124, got ${dflt.left})`);

    assert(VA.place({ left: 100, bottom: 400 }, panel, vp, 12).top === 406,
        '2.3 the panel opens BELOW its anchor with the established 6px gap (bottom 400 -> top 406)');

    // An unmeasurable viewport or panel must leave the anchor alone rather than
    // guess a shift -- guessing would move the panel somewhere arbitrary on the
    // one surface a user consults to find out what was allowed.
    assert(VA.place({ left: 900, bottom: 10 }, panel, { width: 0 }, 12).left === 900,
        '2.4 a viewport that cannot be measured leaves the desired left untouched');
    assert(VA.place({ left: 900, bottom: 10 }, { width: 0 }, vp, 12).left === 900,
        '2.5 a panel that cannot be measured (still collapsed / hidden) leaves it untouched too');
}

// ----------------------------------------------------------------------
// 3. The attach/detach lifecycle.
//
// The defect this closes is a SUBSCRIPTION defect, so the assertions are about
// subscription: attached while open, GONE after close. Nothing may idle on the
// window when every panel is shut.
// ----------------------------------------------------------------------
console.log('\n3. attach()/detach() -- nothing idles while the panel is closed');
{
    const baseline = listenerCount('resize');
    assert(baseline === 0, `3.0 (sanity) no resize listener before attach (got ${baseline})`);

    const anchor = fakeEl({ top: 400, bottom: 422, left: 1172, right: 1249, width: 77, height: 22 });
    const panel = fakeEl({ top: 428, bottom: 728, left: 0, right: 400, width: 400, height: 300 });

    const detach = VA.attach(anchor, panel);
    assert(listenerCount('resize') === baseline + 1,
        `3.1 attach() subscribes to resize while the panel is open (got ${listenerCount('resize')})`);
    assert(panel.style.left === '1124px',
        `3.2 attach() positions IMMEDIATELY -- clamped -- so no frame paints unpositioned `
        + `(got ${panel.style.left})`);
    assert(panel.style.top === '428px', `3.3 ... and below the anchor (got ${panel.style.top})`);
    assert(panel.style.position === 'fixed', '3.4 ... as a fixed-position layer');

    // THE SLICE'S REASON TO EXIST: the world changes WHILE the panel is open.
    // The user widened the window; the anchor travelled right with the layout.
    window.innerWidth = 1920;
    anchor._rect = { top: 400, bottom: 422, left: 1500, right: 1577, width: 77, height: 22 };
    fireResize();
    assert(panel.style.left === '1500px',
        `3.5 a resize WHILE OPEN re-positions the panel onto its anchor's new coordinate `
        + `(expected 1500px, got ${panel.style.left}) -- the 684px detachment the LA reproduced`);

    // ... and the re-position is CLAMPED, not just recomputed: the same
    // arithmetic must apply on every run, not only the first.
    window.innerWidth = 1600;
    anchor._rect = { top: 400, bottom: 422, left: 1500, right: 1577, width: 77, height: 22 };
    fireResize();
    assert(panel.style.left === '1188px',
        `3.6 the re-position is clamped too (1600 - 12 - 400 = 1188; got ${panel.style.left})`);

    detach();
    assert(listenerCount('resize') === baseline,
        `3.7 detach() returns the listener count to BASELINE -- nothing idles while closed `
        + `(expected ${baseline}, got ${listenerCount('resize')})`);

    // After close, a resize must be inert. A handler that survived close would
    // keep writing offsets onto a hidden element forever.
    const frozen = panel.style.left;
    window.innerWidth = 1024;
    anchor._rect = { top: 0, bottom: 22, left: 50, right: 127, width: 77, height: 22 };
    fireResize();
    assert(panel.style.left === frozen,
        `3.8 a resize AFTER close does not re-position anything (still ${frozen})`);

    assert(typeof detach === 'function' && detach() === undefined,
        '3.9 detach() is idempotent -- calling it twice is not an error');
    assert(listenerCount('resize') === baseline,
        `3.10 ... and does not drive the count negative or re-add (got ${listenerCount('resize')})`);
}

console.log('\n4. attach() cannot leak a listener per re-open');
{
    const baseline = listenerCount('resize');
    const anchor = fakeEl({ top: 0, bottom: 22, left: 100, right: 177, width: 77, height: 22 });
    const panel = fakeEl({ top: 28, bottom: 328, left: 0, right: 400, width: 400, height: 300 });

    // A caller that opens twice without closing (the public open() is reachable
    // directly, not only through the toggle) must not leave two handlers behind.
    VA.attach(anchor, panel);
    const second = VA.attach(anchor, panel);
    assert(listenerCount('resize') === baseline + 1,
        `4.1 attaching twice to the SAME panel keeps exactly one subscription `
        + `(expected ${baseline + 1}, got ${listenerCount('resize')})`);
    second();
    assert(listenerCount('resize') === baseline,
        `4.2 ... and one detach clears it (expected ${baseline}, got ${listenerCount('resize')})`);
}

console.log('\n5. the module never throws where a browser API is absent');
{
    // Both consumers are classic scripts that also load under a DOM shim with no
    // window-level addEventListener at all (tests/test_audit_history_panel.js is
    // exactly that environment). Positioning must still happen there; only the
    // tracking degrades.
    const saved = window.addEventListener;
    delete window.addEventListener;
    const anchor = fakeEl({ top: 0, bottom: 22, left: 100, right: 177, width: 77, height: 22 });
    const panel = fakeEl({ top: 28, bottom: 328, left: 0, right: 400, width: 400, height: 300 });
    let threw = null;
    let detach = null;
    try { detach = VA.attach(anchor, panel); } catch (e) { threw = e; }
    assert(threw === null, `5.1 attach() does not throw without window.addEventListener (${threw})`);
    assert(panel.style.left === '100px',
        `5.2 ... and still positions the panel (got ${panel.style.left})`);
    assert(typeof detach === 'function' && detach() === undefined,
        '5.3 ... and still returns a callable detach');
    window.addEventListener = saved;
}

// ----------------------------------------------------------------------
// 6-9. THE PANEL-DRIFT SLICE -- the anchor moves when the layout SETTLES.
//
// A defect survived the window-race slice and was measured live rather than
// theorised: a panel opened WHILE THE CHAT PANE IS STILL LOADING drifts ~93px
// as the layout settles -- far enough that the panel covers its own trigger, so
// the close click lands on the panel and the user cannot dismiss it.
//
// WHY THE RESIZE SUBSCRIPTION ABOVE CANNOT SEE IT, and why a ResizeObserver on
// the anchor could not either: the window never changes size, and the anchor's
// own box never changes size. `.ahp-btn` is an inline-flex pill whose content is
// written once at construction. What changes is the anchor's POSITION -- the
// chat pane finishes loading, `.composer-controls` (flex-wrap: wrap) reflows,
// the composer row travels, and the panel holds the coordinate it was handed at
// open.
//
// So the trigger cannot be an event ABOUT a size. It is a bounded post-open
// re-verify: `place()` already recomputes `top` from the live rect on every
// call, so simply re-running `position()` for a short window after open follows
// the anchor wherever it went, without asking WHY it moved.
// ----------------------------------------------------------------------

console.log('\n6. attach() follows an anchor that MOVES while the layout settles (no resize at all)');
{
    window.innerWidth = 1536;
    const baseline = listenerCount('resize');
    assert(frameCount() === 0, `6.0 (sanity) no frame is pending before attach (got ${frameCount()})`);

    // The measured geometry: the history button in the composer row, its panel
    // 400 wide. Everything below moves VERTICALLY only -- the horizontal axis is
    // the window-race slice's business and is deliberately held still here.
    const anchor = fakeEl({ top: 500, bottom: 522, left: 300, right: 390, width: 90, height: 22 });
    const panel = fakeEl({ top: 528, bottom: 828, left: 0, right: 400, width: 400, height: 300 });

    const detach = VA.attach(anchor, panel);
    // THIS FIXTURE IS THE LIVE GEOMETRY, and it does not fit below: the anchor
    // sits in the composer row near the floor (bottom 522), so opening downward
    // would put the panel's own 300px at 528..828 in an 800px window -- the
    // bottom edge off-screen, which is exactly what the user reported. It opens
    // ABOVE instead: 500 - 6 - 300. The old expectation (528) encoded the defect.
    assert(panel.style.top === '194px',
        `6.1 (baseline) the panel FLIPS above an anchor with no room below `
        + `(500 - 6 - 300; got ${panel.style.top})`);
    assert(parseFloat(panel.style.top) + 300 <= 800 - 12,
        '6.1b ... and its BOTTOM EDGE is inside the viewport, which is the whole point');
    assert(frameCount() === 1,
        `6.2 attach() schedules exactly ONE settle frame alongside the resize subscription `
        + `(got ${frameCount()})`);
    assert(listenerCount('resize') === baseline + 1,
        '6.2b ... and the resize subscription is untouched -- the new trigger is additive, not a swap');

    // THE SLICE'S REASON TO EXIST. The chat pane finishes loading and the
    // composer row is pushed down 93px. NO resize event is fired -- the window
    // never changed size -- and the anchor's own rect is the same 90x22 box.
    const T0 = 16;   // the first frame's timestamp; the settle budget starts here
    anchor._rect = { top: 593, bottom: 615, left: 300, right: 390, width: 90, height: 22 };
    flushFrame(T0);
    assert(panel.style.top === '287px',
        `6.3 the panel FOLLOWS its anchor's new position with no resize event and no size change `
        + `(expected 287px = 593 - 6 - 300 on the flipped side, got ${panel.style.top}) -- pre-fix `
        + 'it held its old offset while the button travelled, i.e. the panel came to cover its own trigger');
    assert(parseFloat(panel.style.top) < 593,
        '6.3b ... and stays ABOVE the anchor it flipped over, rather than drifting back across it');

    // Still inside the window: the settle is a process, not one jump.
    anchor._rect = { top: 618, bottom: 640, left: 300, right: 390, width: 90, height: 22 };
    flushFrame(T0 + 32);
    assert(panel.style.top === '312px',
        `6.4 ... and keeps following for as long as the settle window lasts `
        + `(expected 312px = 618 - 6 - 300, got ${panel.style.top})`);

    // BOUNDED. The loop retires itself; it must not idle for the life of an
    // open panel the way the resize subscription legitimately does.
    flushFrame(T0 + VA.SETTLE_MS);
    assert(frameCount() === 0,
        `6.5 the settle loop is BOUNDED -- once the budget is spent it stops scheduling (got ${frameCount()})`);

    const settled = panel.style.top;
    anchor._rect = { top: 678, bottom: 700, left: 300, right: 390, width: 90, height: 22 };
    flushFrame(T0 + VA.SETTLE_MS + 16);
    assert(panel.style.top === settled,
        `6.6 ... and a move after the budget is no longer followed (still ${settled}) -- the resize `
        + 'subscription remains the standing tracker for the rest of the open panel');

    detach();
    assert(listenerCount('resize') === baseline,
        `6.7 detach() still returns the resize count to baseline (got ${listenerCount('resize')})`);
}

console.log('\n7. detach() releases the settle loop, not just the resize listener');
{
    const anchor = fakeEl({ top: 500, bottom: 522, left: 300, right: 390, width: 90, height: 22 });
    const panel = fakeEl({ top: 528, bottom: 828, left: 0, right: 400, width: 400, height: 300 });

    const detach = VA.attach(anchor, panel);
    assert(frameCount() === 1, `7.1 open -> one pending settle frame (got ${frameCount()})`);
    detach();
    assert(frameCount() === 0,
        `7.2 detach() cancels the pending frame -- the queue returns to baseline exactly as the `
        + `listener count does (got ${frameCount()})`);

    // The cancel is the tidiness; the STOPPED FLAG is the guarantee. An
    // environment without cancelAnimationFrame must still go inert on close,
    // because a frame already in flight cannot be recalled in any environment.
    const savedCancel = window.cancelAnimationFrame;
    delete window.cancelAnimationFrame;

    const anchor2 = fakeEl({ top: 500, bottom: 522, left: 300, right: 390, width: 90, height: 22 });
    const panel2 = fakeEl({ top: 528, bottom: 828, left: 0, right: 400, width: 400, height: 300 });
    const detach2 = VA.attach(anchor2, panel2);
    const frozen = panel2.style.top;
    detach2();
    anchor2._rect = { top: 593, bottom: 615, left: 300, right: 390, width: 90, height: 22 };
    flushFrame(16);
    assert(panel2.style.top === frozen,
        `7.3 with no cancelAnimationFrame available the queued frame still fires -- and does NOTHING, `
        + `because detach set the loop stopped (still ${frozen})`);
    assert(frameCount() === 0,
        `7.4 ... and a stopped loop does not re-schedule itself, so nothing runs while the panel `
        + `is closed (got ${frameCount()})`);

    window.cancelAnimationFrame = savedCancel;
}

console.log('\n8. attach() twice supersedes the settle loop rather than stacking a second');
{
    const baseline = listenerCount('resize');
    const anchor = fakeEl({ top: 500, bottom: 522, left: 300, right: 390, width: 90, height: 22 });
    const panel = fakeEl({ top: 528, bottom: 828, left: 0, right: 400, width: 400, height: 300 });

    VA.attach(anchor, panel);
    const second = VA.attach(anchor, panel);
    assert(frameCount() === 1,
        `8.1 attaching twice to the SAME panel leaves exactly ONE settle loop (got ${frameCount()})`);
    assert(listenerCount('resize') === baseline + 1,
        `8.2 ... and still exactly one resize subscription (got ${listenerCount('resize')})`);

    second();
    assert(frameCount() === 0, `8.3 ... and the one detach clears the settle loop (got ${frameCount()})`);
    assert(listenerCount('resize') === baseline,
        `8.4 ... and the resize listener with it (got ${listenerCount('resize')})`);
}

console.log('\n9. the module degrades where the frame scheduler is absent');
{
    // The whole file runs with NO ResizeObserver defined -- that is the ambient
    // condition of this shim, and the reason a trigger built on one would have
    // needed a guard here. The settle loop's own dependency is
    // requestAnimationFrame, so that is what this group takes away.
    // tests/test_security_panels_viewport_tracking.js is the same environment
    // for real (node defines no rAF), so this degradation is exercised by the
    // shipping components too, not only here.
    const savedRaf = window.requestAnimationFrame;
    delete window.requestAnimationFrame;

    const anchor = fakeEl({ top: 500, bottom: 522, left: 100, right: 190, width: 90, height: 22 });
    const panel = fakeEl({ top: 528, bottom: 828, left: 0, right: 400, width: 400, height: 300 });
    let threw = null;
    let detach = null;
    try { detach = VA.attach(anchor, panel); } catch (e) { threw = e; }

    assert(threw === null, `9.1 attach() does not throw without requestAnimationFrame (${threw})`);
    // Same live geometry as group 6, so the same flip applies: 500 - 6 - 300.
    // Degrading without a scheduler must not degrade the PLACEMENT -- only the
    // settle re-verify is lost, and the one placement it does make is still correct.
    assert(panel.style.top === '194px' && panel.style.left === '100px',
        `9.2 ... and still positions the panel once, flip included (got ${panel.style.left} / ${panel.style.top})`);
    assert(typeof detach === 'function' && detach() === undefined,
        '9.3 ... and still returns a callable detach -- only the settle tracking degrades');

    window.requestAnimationFrame = savedRaf;
}

console.log('\n10. the settle budget reports when it is nearly spent');
{
    // SETTLE_MS is CALIBRATED (three cold loads: 1049 / 1070 / 1298ms), not
    // derived, so a slower machine can outrun it -- and when it does the panel
    // drifts and STAYS drifted, which looks exactly like a window that had
    // nothing left to correct. The warn is the difference between a silent
    // regression and one visible in the console. Asserting it here keeps the
    // diagnostic from decaying into a comment.
    const anchor = fakeEl({ left: 100, top: 40, bottom: 60, width: 30, height: 20 });
    const panel = fakeEl({ left: 0, top: 0, bottom: 0, width: 320, height: 200 });

    const realWarn = console.warn;
    const warnings = [];
    console.warn = (msg) => { warnings.push(String(msg)); };

    const detach = window.HRViewportAnchor.attach(anchor, panel);

    // A frame EARLY in the budget, with the anchor moving: no warn -- an early
    // correction is the loop doing its job, not a signal.
    anchor._rect = { left: 100, top: 60, bottom: 80, width: 30, height: 20 };
    flushFrame(0);
    flushFrame(100);
    const earlyWarns = warnings.length;

    // A frame in the LAST 15% of the budget, still moving: that is the signal.
    anchor._rect = { left: 100, top: 300, bottom: 320, width: 30, height: 20 };
    flushFrame(window.HRViewportAnchor.SETTLE_MS * 0.95);
    const lateWarns = warnings.length;

    console.warn = realWarn;
    detach();

    assert(earlyWarns === 0,
        `10.1 an early correction does NOT warn -- that is the loop working (got ${earlyWarns})`);
    assert(lateWarns === 1,
        `10.2 a correction in the final 15% of the budget DOES warn (got ${lateWarns})`);
    assert(lateWarns === 1 && /still moving at/.test(warnings[0]) && /SETTLE_MS/.test(warnings[0]),
        '10.3 ... and the message names the elapsed time and what to re-measure');
}

console.log('\n11. the vertical axis: prefer below, flip when there is no room, bound when neither fits');
{
    // The user-reported defect: both panels hang off the composer row at the
    // BOTTOM of the window, so "always open downward" put their bottom edge
    // off-screen. The CSS capped HEIGHT (62vh / 60vh) but nothing bounded
    // top + height. These are the cases the suite never had.
    const VP = { width: 1536, height: 800 };
    const panel = { width: 400, height: 300 };

    // BELOW stays preferred while it fits -- a control near the TOP must not flip.
    const high = VA.place({ left: 300, top: 40, bottom: 62 }, panel, VP);
    assert(high.top === 68,
        `11.1 a top-anchored control still opens BELOW (62 + 6; got ${high.top})`);
    assert(high.maxHeight === null,
        '11.2 ... with no height bound, so the stylesheet governs');

    // FLIP for a bottom-anchored control.
    const low = VA.place({ left: 300, top: 500, bottom: 522 }, panel, VP);
    assert(low.top === 194,
        `11.3 a bottom-anchored control FLIPS above (500 - 6 - 300; got ${low.top})`);
    assert(low.top + panel.height <= VP.height - 12,
        '11.4 ... and the panel BOTTOM lands inside the viewport -- the reported defect');
    assert(low.top > 0,
        '11.5 ... without pushing the TOP off the other edge instead');

    // NEITHER side fits: bound the height rather than run off an edge. A panel
    // taller than the window has no placement that fits, so the answer is to end
    // on-screen and scroll internally.
    const tall = { width: 400, height: 900 };
    const squeezed = VA.place({ left: 300, top: 500, bottom: 522 }, tall, VP);
    assert(typeof squeezed.maxHeight === 'number' && squeezed.maxHeight > 0,
        `11.6 a panel that fits NEITHER way gets a height bound (got ${squeezed.maxHeight})`);
    assert(squeezed.top + squeezed.maxHeight <= VP.height - 12,
        '11.7 ... and that bound keeps its bottom edge on-screen');
    assert(squeezed.maxHeight <= 522 - 6 - 12,
        '11.8 ... taking the roomier side (above, here) rather than the nearer one');

    // Degradation: an unmeasurable viewport must not invent a placement.
    const blind = VA.place({ left: 300, top: 500, bottom: 522 }, panel, { width: 1536 });
    assert(blind.top === 528 && blind.maxHeight === null,
        `11.9 with no viewport HEIGHT the vertical axis is left alone, as the horizontal one `
        + `already is with no width (got ${blind.top} / ${blind.maxHeight})`);
}

console.log(`\n${_passed} passed, ${_failed} failed`);
process.exit(_failed > 0 ? 1 : 0);
