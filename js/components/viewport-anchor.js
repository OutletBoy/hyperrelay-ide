// js/components/viewport-anchor.js
// Window-race slice -- the ONE place a `position: fixed` popover works out where
// to sit under the control that opened it, and the one place it learns that the
// window changed while it was open.
//
// WHY THIS EXISTS. Two security controls in the composer row each open a fixed
// panel anchored under themselves: the grants chip (active-grants-indicator.js)
// and the history button (audit-history-panel.js). Each carried its own copy of
// the geometry, and the two copies had DIFFERENT bugs:
//
//   * The history panel clamped its right edge (D2) but wrote the offset exactly
//     ONCE, at open. Measured live: open at a 900px viewport -- correctly clamped
//     left to 488 -- then WIDEN to 1536 without closing, and the panel holds 488
//     while its button travels to 1172. 684.1px adrift, mid-screen, still open.
//     Shrink instead and it hangs 624px past the right edge, wholly invisible.
//   * The grants panel had no clamp AT ALL (`left = rect.left`, bare). With the
//     bypass danger badge live -- the mode the defect was reported from -- the
//     chip sits at x=1268 and the 320px panel spans to 1588.3 in a 1536 viewport:
//     52.3px off-screen, and the clipped column is the Revoke buttons.
//
// Two copies of one rule fail twice; one rule with a publish seam fails nowhere.
// That is the same reasoning that extracted session-identity.js out of these
// exact two files, and this module is deliberately its sibling in shape: a
// classic IIFE global, pinned in index.html BEFORE both consumers, guarded so a
// load-order regression degrades instead of throwing.
//
// TWO HALVES, ON PURPOSE. `place()` is pure arithmetic -- rects in, offsets out,
// no DOM, no globals -- so every edge case is one call and one assertion in
// tests/test_viewport_anchor.js. `attach()` is the stateful half: it positions
// once and keeps the panel honest for as long as it stays open. Splitting them
// is what makes the math testable without a browser and the subscription
// testable without arithmetic.
//
// BOTH AXES ARE HANDLED, but differently, and the difference is the point.
// The horizontal axis CLAMPS: a panel shifted sideways is still under its
// control. The vertical axis FLIPS: both panels hang off the composer row at the
// BOTTOM of the window, so sliding one up until it fits would park it over the
// control that opened it -- the exact interception the settle fix removed. Below
// stays preferred while it fits, so a top-anchored consumer is unaffected.
//
// This shipped clamping the horizontal axis only, on the reasoning that the CSS
// height caps (`max-height: 60vh` / `62vh`) already bounded the vertical one.
// They bound HEIGHT; nothing bounded top + height, so the panels ended below the
// fold and the user reported never seeing a bottom edge (2026-07-27). The
// reasoning was sound about the stylesheet and wrong about the sum.
(function () {
    'use strict';

    // The CSS gutter both panels are already sized inside:
    // `max-width: calc(100vw - 24px)` is 12px of breathing room per side. The
    // clamp honours the SAME number so the two never disagree about where the
    // edge is.
    var GUTTER = 12;
    // The established gap between a control and the panel it opens.
    var GAP = 6;

    // How long after open a panel keeps re-verifying where its anchor actually
    // is. See `attach()` for why a second trigger exists at all; this is the
    // budget that keeps it bounded.
    //
    // MEASURED, NOT GUESSED. Instrumented from document-start across three cold
    // loads at 1536px (2026-07-26 browser pass, evidence in
    // docs/superpowers/handbacks/2026-07-26-panel-drift-evidence/): timing the
    // history button's rect from the first frame it exists -- which is the
    // earliest instant a user could click it -- the composer row kept moving for
    // 1049ms, 1070ms and 1298ms respectively before coming to rest. The third
    // load travelled 692.7 -> 724.8 -> 660.6 -> 628.5: a 96.3px span and a 64.2px
    // net drift, the same magnitude class as the 92.9px originally reported.
    // The budget is set above the slowest observed settle with headroom, because
    // being short here does not degrade the fix gracefully -- it silently leaves
    // the panel adrift by whatever the LAST correction would have been. An
    // earlier 600ms guess would have caught the 306-405ms moves and missed every
    // one of the three final corrections.
    var SETTLE_MS = 2000;

    /**
     * Where a panel should sit, given where its anchor is and how much room there is.
     *
     * Pure: no DOM reads, no globals, no side effects. The clamp SHIFTS the panel
     * by exactly the overflow -- it never re-anchors it. While there is room the
     * panel stays left-aligned under its control; an always-right-aligned
     * placement would satisfy the edge cases and detach the panel from its
     * control everywhere else, which is a new defect rather than a fix.
     *
     * The left edge is protected too: on a viewport narrower than the panel the
     * clamp must not trade one clipped edge for the other.
     *
     * @param {{left: number, top: number, bottom: number}} anchorRect  the control's rect
     * @param {{width: number, height: number}} panelSize  the panel's measured size
     * @param {{width: number, height: number}} viewport   the box the panel must stay
     *   inside. A PARAMETER, not a global read: several chat windows side by side
     *   would each pass their own pane's box, and nothing below assumes this one
     *   starts at the window's origin.
     * @param {number} [margin=GUTTER]                     gutter to keep on each side
     * @returns {{left: number, top: number, maxHeight: number|null}}
     *   `left` is clamped inside the gutter on BOTH edges.
     *   `top` prefers below the anchor, FLIPS above it when the panel does not
     *   fit below, and falls back to the roomier side when it fits neither.
     *   `maxHeight` is null in every case where the panel fits as-is -- meaning
     *   the STYLESHEET's cap governs and the caller must not write an inline one.
     *   It is a number only in the fits-neither-way case, where the placement
     *   itself has to bound the height for the panel to end on-screen.
     *   With no measurable width the horizontal axis is left alone; with no
     *   measurable height the vertical axis is, symmetrically -- an unmeasurable
     *   box gets no guessed placement.
     */
    function place(anchorRect, panelSize, viewport, margin) {
        var gutter = (typeof margin === 'number') ? margin : GUTTER;
        var desiredLeft = (anchorRect && anchorRect.left) || 0;
        var below = ((anchorRect && anchorRect.bottom) || 0) + GAP;

        var vw = (viewport && viewport.width) || 0;
        var pw = (panelSize && panelSize.width) || 0;
        // Nothing measurable to clamp against. Leaving the anchor alone is the
        // conservative answer: a guessed shift would move the panel somewhere
        // arbitrary on a surface a user consults to find out what was allowed.
        if (!vw || !pw) return { left: desiredLeft, top: below, maxHeight: null };

        var maxLeft = vw - gutter - pw;
        var left = Math.max(gutter, Math.min(desiredLeft, maxLeft));

        // ---- VERTICAL ----------------------------------------------------
        // Both panels hang off the composer row, which sits at the BOTTOM of the
        // window, so "open downward" is wrong by construction: `below` starts
        // near the floor and the panel's own height carries it off-screen. The
        // CSS caps HEIGHT (62vh / 60vh) but nothing bounded top + height, which
        // is why the bottom edge was never visible.
        //
        // FLIP, do not merely clamp. Sliding the panel up until it fits would
        // cover the control that opened it -- the same interception the settle
        // fix just removed. Opening ABOVE a bottom-anchored control is what the
        // geometry actually calls for; below stays preferred while it fits, so
        // a control near the TOP is unaffected.
        var vh = (viewport && viewport.height) || 0;
        var ph = (panelSize && panelSize.height) || 0;
        if (!vh || !ph) return { left: left, top: below, maxHeight: null };

        var roomBelow = vh - gutter - below;
        if (ph <= roomBelow) return { left: left, top: below, maxHeight: null };

        var above = ((anchorRect && anchorRect.top) || 0) - GAP - ph;
        var roomAbove = ((anchorRect && anchorRect.top) || 0) - GAP - gutter;
        if (ph <= roomAbove) return { left: left, top: above, maxHeight: null };

        // Fits neither way: take the roomier side and BOUND THE HEIGHT to what
        // is actually there, so the panel ends on-screen and scrolls internally
        // rather than running off an edge. Returning maxHeight keeps that a
        // placement decision rather than something each consumer re-derives.
        if (roomAbove > roomBelow) {
            return { left: left, top: gutter, maxHeight: Math.max(0, roomAbove) };
        }
        return { left: left, top: below, maxHeight: Math.max(0, roomBelow) };
    }

    // The bounding box a panel must stay inside. Today that is the window, and
    // `place()` takes it as a PARAMETER rather than reading it -- which is what
    // makes the multi-pane case (several chat windows side by side, each with
    // its own composer and its own anchors) a matter of passing a different box,
    // not of rewriting the placement. A pane would pass its own rect; nothing in
    // `place()` assumes the box starts at the window's origin except this reader.
    function _viewport() {
        try {
            return {
                width: window.innerWidth
                    || (document.documentElement && document.documentElement.clientWidth)
                    || 0,
                height: window.innerHeight
                    || (document.documentElement && document.documentElement.clientHeight)
                    || 0,
            };
        } catch (_) { return { width: 0, height: 0 }; }
    }

    function _sizeOf(el) {
        try {
            var r = el.getBoundingClientRect ? el.getBoundingClientRect() : null;
            return {
                width: (r && r.width) ? r.width : (el.offsetWidth || 0),
                height: (r && r.height) ? r.height : (el.offsetHeight || 0),
            };
        } catch (_) { return { width: 0, height: 0 }; }
    }

    // Frame scheduling, guarded the same way `_viewport` and `_sizeOf` are: this
    // module also loads under a DOM shim, and there the scheduler is simply
    // absent. `_raf` returning 0 is the "no scheduler" answer, and 0 is also the
    // "nothing pending" id, so a single falsy check covers both at the call site.
    function _raf(fn) {
        try {
            if (window && typeof window.requestAnimationFrame === 'function') {
                return window.requestAnimationFrame(fn);
            }
        } catch (_) { /* fall through to the degraded answer */ }
        return 0;
    }

    function _cancelRaf(id) {
        if (!id) return;
        try {
            if (window && typeof window.cancelAnimationFrame === 'function') {
                window.cancelAnimationFrame(id);
            }
        } catch (_) { /* nothing to undo */ }
    }

    /**
     * Measure the live geometry and write the panel's offsets.
     *
     * The caller must UNHIDE the panel first: `hidden` collapses the element, so
     * a panel measured while still hidden is 0 wide -- and a 0-width panel makes
     * the right-edge clamp a no-op, which is the very defect it exists to fix.
     *
     * @param {Object} anchorEl  the control the panel belongs to
     * @param {Object} panelEl   the panel
     */
    function position(anchorEl, panelEl) {
        if (!anchorEl || !panelEl) return;
        var rect;
        try { rect = anchorEl.getBoundingClientRect(); } catch (_) { return; }
        if (!rect) return;
        var at = place(rect, _sizeOf(panelEl), _viewport());
        panelEl.style.position = 'fixed';
        panelEl.style.top = at.top + 'px';
        panelEl.style.left = at.left + 'px';
        // Only written when placement had to bound it; otherwise cleared, so the
        // stylesheet's own cap governs and a one-off squeeze never sticks to the
        // element after the window grows again.
        panelEl.style.maxHeight = (at.maxHeight === null || at.maxHeight === undefined)
            ? '' : (at.maxHeight + 'px');
    }

    /**
     * Position the panel now, and keep it on its anchor for as long as it is open.
     *
     * The returned detach MUST be called on close: a tracker that outlived its
     * panel would keep writing offsets onto a hidden element for the rest of the
     * session. Attaching twice to the same panel replaces the first subscription
     * rather than stacking a second, so a caller that reaches open() directly
     * (both components expose it) cannot leak one listener per call.
     *
     * The re-position is synchronous in the resize handler -- two rect reads and
     * two style writes on one element. Coalescing it through a frame callback
     * would buy nothing measurable here and would put the shipping path and the
     * test path on different schedules.
     *
     * TWO TRIGGERS, BECAUSE A PANEL GOES STALE TWO WAYS. `resize` answers "the
     * window changed". It cannot answer the second question, measured live and
     * not theorised: a panel opened WHILE THE CHAT PANE IS STILL LOADING drifts
     * 92.9px as the layout settles -- far enough that it covers its own trigger,
     * so the close click is intercepted by the panel and the user cannot dismiss
     * it. No resize fires there; the window never changes size. A ResizeObserver
     * on the anchor would be just as blind, because the anchor's own box never
     * changes size either -- `.ahp-btn` is an inline-flex pill whose content is
     * written once at construction. What changes is the anchor's POSITION: the
     * chat pane finishes loading, `.composer-controls` (flex-wrap: wrap) reflows,
     * the composer row travels, and the panel holds the coordinate it was handed
     * at open.
     *
     * So the second trigger cannot be an event ABOUT a size. It is a BOUNDED
     * post-open re-verify: `place()` recomputes `top` from the live rect on every
     * call, so simply re-running `position()` each frame for SETTLE_MS follows
     * the anchor wherever it went, without ever asking why it moved. That
     * mechanism-independence is the point -- it catches the chat-pane settle, a
     * flex-wrap reflow, a late font metric and an async sibling mount with one
     * rule. The alternative considered (observe a layout ancestor) has to know
     * WHICH ancestor's size change caused the move; the only ancestor a generic
     * geometry module can reach blind is document.body, and in a viewport-locked
     * shell that never resizes at all -- a subscription that looks like a fix and
     * is inert.
     *
     * It is BOUNDED rather than standing for the same reason the resize handler
     * is released on close: nothing may idle. The budget covers the settle and
     * then retires; `resize` remains the standing tracker for the rest of the
     * open panel.
     *
     * THIS FUNCTION SUPPLIES THE WINDOW AS THE BOUNDING BOX. `place()` takes the
     * box as a parameter and reads no globals, so the placement math is already
     * portable to a pane that is not the whole window -- but that portability is
     * not exposed here, and BOTH shipped consumers call `attach()`, not
     * `place()`. So today every panel is bounded by the window, whatever else is
     * on screen.
     *
     * TRIGGER (multi-pane, planned): when several chat windows sit side by side,
     * each pane must bound its own panels. That needs a box, or a supplier for
     * one, threaded through here and passed at both call sites --
     * audit-history-panel.js and active-grants-indicator.js. Deliberately NOT
     * added ahead of a consumer, because an unused parameter is untested
     * surface. The remaining work is small and mechanical; it is not zero, and
     * this is the line someone will be standing on when it starts to matter.
     *
     * @param {Object} anchorEl
     * @param {Object} panelEl
     * @returns {function(): void} detach -- idempotent; releases BOTH triggers
     */
    function attach(anchorEl, panelEl) {
        // A second attach on the same panel supersedes the first.
        if (panelEl && typeof panelEl._hrAnchorDetach === 'function') panelEl._hrAnchorDetach();

        position(anchorEl, panelEl);

        var onResize = function () { position(anchorEl, panelEl); };
        var subscribed = false;
        try {
            if (window && typeof window.addEventListener === 'function') {
                window.addEventListener('resize', onResize);
                subscribed = true;
            }
        } catch (_) { subscribed = false; }

        // The settle re-verify. `stopped` -- not the cancel -- is what
        // GUARANTEES nothing runs after close: a frame already in flight cannot
        // be recalled in any environment, and cancelAnimationFrame may itself be
        // absent. The cancel is the tidiness; the flag is the contract.
        var stopped = false;
        var settleFrame = 0;
        var settleStart = null;

        var onFrame = function (t) {
            settleFrame = 0;
            if (stopped) return;
            // Read the offsets around the write so a CORRECTION is distinguishable
            // from a no-op frame. No API change: position()'s contract is untouched.
            var beforeTop = panelEl && panelEl.style ? panelEl.style.top : null;
            var beforeLeft = panelEl && panelEl.style ? panelEl.style.left : null;
            position(anchorEl, panelEl);
            // The timestamp the scheduler hands us IS the clock -- no Date.now(),
            // nothing wall-clock-dependent, and the shipping path and the test
            // path measure the budget the same way. A scheduler that hands us no
            // timestamp gives us no way to bound the loop, so it re-verifies once
            // and retires rather than spinning for the life of the panel.
            if (typeof t !== 'number') return;
            if (settleStart === null) settleStart = t;
            var elapsed = t - settleStart;
            // SETTLE_MS is CALIBRATED, not derived -- 2000 came from three cold
            // loads on one machine (1049 / 1070 / 1298ms). A bigger chat, a colder
            // cache or a slower disk can outrun it, and when it does the panel
            // drifts and STAYS drifted: the original defect back with no signal,
            // because a window that ends early looks exactly like one that had
            // nothing left to correct. So say so. A correction landing in the last
            // 15% means the budget is nearly spent and the next machine may not
            // make it -- visible in the console before a user has to find it. The
            // fix if this fires is a re-measurement, not a reflexively bigger
            // number.
            if (elapsed > SETTLE_MS * 0.85 && panelEl && panelEl.style
                && (panelEl.style.top !== beforeTop || panelEl.style.left !== beforeLeft)) {
                try {
                    console.warn('[HRViewportAnchor] anchor still moving at '
                        + Math.round(elapsed) + 'ms of a ' + SETTLE_MS
                        + 'ms settle budget -- re-measure SETTLE_MS against this load.');
                } catch (_) { /* a diagnostic must never break placement */ }
            }
            if (elapsed >= SETTLE_MS) return;
            settleFrame = _raf(onFrame);
        };
        settleFrame = _raf(onFrame);

        var detach = function () {
            stopped = true;
            _cancelRaf(settleFrame);
            settleFrame = 0;
            if (subscribed) {
                subscribed = false;
                try { window.removeEventListener('resize', onResize); } catch (_) { /* nothing to undo */ }
            }
            if (panelEl && panelEl._hrAnchorDetach === detach) panelEl._hrAnchorDetach = null;
        };
        if (panelEl) panelEl._hrAnchorDetach = detach;
        return detach;
    }

    window.HRViewportAnchor = {
        place: place,
        position: position,
        attach: attach,
        GUTTER: GUTTER,
        GAP: GAP,
        SETTLE_MS: SETTLE_MS,
    };
})();
