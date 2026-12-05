/*
 * phone-sheet-motion.js -- how a phone sheet MOVES: under the finger, away
 * when it closes, back when it does not.
 *
 * Plan: docs/PLANS/ide-phone/
 *       2026-09-22-sheetmotion-the-sheet-must-follow-the-finger-and-animate-closed.md
 *
 * WHY. Once the swipe could close a sheet, the LA tried it on the phone: "there is
 * no animation, it looks bad, one second its open the next its closed". The sheet
 * did not move under the finger and then it vanished. This file is the motion;
 * phone-sheet-controls.js still decides WHEN a sheet closes and calls in here
 * for HOW it looks.
 *
 * WHAT MOVES. Only `transform` on the sheet and `opacity` on the dimmed backdrop,
 * so a drag never touches layout and stays on the compositor. The durations and
 * the curve are CSS custom properties in phone-sheet-controls.css, so one
 * reduced-motion media rule turns the release animations off. The finger-follow
 * itself stays on under reduced motion: that is direct manipulation, not
 * animation.
 *
 * The decision helpers at the top touch no DOM, so tests/test_phone_shell.js
 * can run them under node.
 */

(function () {
    'use strict';

    /* A release moving down at least this fast is a flick and closes the sheet
     * even short of the distance threshold. */
    var FLICK_PX_PER_MS = 0.5;
    /* A flick is judged on how the finger was moving just before it lifted. */
    var VELOCITY_WINDOW_MS = 100;
    /* Below this, the finger was tapping, not flicking. Same number as the tap
     * slop in phone-sheet-controls.js. */
    var FLICK_MIN_PX = 10;
    /* The timeout fallback waits this much past the animation, so a missed
     * transitionend can never leave a sheet stuck half closed. */
    var FALLBACK_SLACK_MS = 50;

    var DRAGGING = 'hr-sheet-dragging';
    var CLOSING = 'hr-sheet-closing';
    var RETURNING = 'hr-sheet-returning';

    /* ------------------------------------------------ decisions (no DOM) */

    /* Downward speed in px/ms over the last VELOCITY_WINDOW_MS. samples are
     * {t, y} in time order and the last one is the release. A finger that
     * paused before lifting has no samples in the window but the release
     * itself, and that is a speed of 0, not a flick. */
    function releaseVelocity(samples) {
        if (!samples || samples.length < 2) { return 0; }
        var last = samples[samples.length - 1];
        var first = null;
        for (var i = samples.length - 2; i >= 0; i -= 1) {
            if (last.t - samples[i].t > VELOCITY_WINDOW_MS) { break; }
            first = samples[i];
        }
        if (!first || last.t <= first.t) { return 0; }
        return (last.y - first.y) / (last.t - first.t);
    }

    /* Close when the sheet was pulled at least closePx, or flicked down. */
    function shouldClose(dy, velocity, closePx) {
        if (dy >= closePx) { return true; }
        return dy > FLICK_MIN_PX && velocity >= FLICK_PX_PER_MS;
    }

    /* The backdrop fades as the sheet leaves: 1 at rest, 0 fully dragged away. */
    function scrimOpacity(dy, height) {
        if (!(height > 0)) { return 1; }
        return Math.max(0, Math.min(1, 1 - Math.max(0, dy) / height));
    }

    /* ------------------------------------------------------- the surface */

    /* in-flight animations, keyed by sheet: { timer, onEnd, kind } */
    var runs = (typeof WeakMap === 'function') ? new WeakMap() : null;

    function ms(node, name) {
        var raw = window.getComputedStyle(node).getPropertyValue(name).trim();
        var value = parseFloat(raw);
        if (!isFinite(value)) { return 0; }
        return /ms$/.test(raw) ? value : (/s$/.test(raw) ? value * 1000 : value);
    }

    function strip(node) {
        if (!node) { return; }
        node.classList.remove(DRAGGING, CLOSING, RETURNING);
        node.style.transform = '';
        node.style.opacity = '';
    }

    function stop(sheet) {
        var run = runs && runs.get(sheet);
        if (!run) { return; }
        clearTimeout(run.timer);
        sheet.removeEventListener('transitionend', run.onEnd);
        runs.delete(sheet);
    }

    /* Where the sheet is right now, mid-animation included, in px. */
    function offset(sheet) {
        var matrix = window.getComputedStyle(sheet).transform;
        if (!matrix || matrix === 'none') { return 0; }
        return new window.DOMMatrixReadOnly(matrix).m42;
    }

    function closing(sheet) {
        var run = runs && runs.get(sheet);
        return !!(run && run.kind === 'close');
    }

    /* Drop everything this file put on the sheet and the backdrop, at once. */
    function reset(sheet, scrim) {
        if (!sheet) { return; }
        stop(sheet);
        strip(sheet);
        strip(scrim);
    }

    /* The finger is down: no transition may lag the sheet behind it. */
    function begin(sheet, scrim) {
        stop(sheet);
        sheet.classList.remove(CLOSING, RETURNING);
        sheet.classList.add(DRAGGING);
        if (scrim) {
            scrim.classList.remove(CLOSING, RETURNING);
            scrim.classList.add(DRAGGING);
        }
    }

    function follow(sheet, scrim, dy, height) {
        var y = Math.max(0, dy);
        sheet.style.transform = 'translateY(' + y + 'px)';
        if (scrim) { scrim.style.opacity = String(scrimOpacity(y, height)); }
    }

    function animate(sheet, scrim, kind, done) {
        stop(sheet);
        var cls = kind === 'close' ? CLOSING : RETURNING;
        var duration = ms(sheet, kind === 'close' ? '--hr-sheet-close-ms' : '--hr-sheet-return-ms');
        [sheet, scrim].forEach(function (node) {
            if (!node) { return; }
            node.classList.remove(DRAGGING, CLOSING, RETURNING);
            node.classList.add(cls);
        });
        /* Commit the starting position before the target is set, so the
         * transition has somewhere to start from even on a sheet that has
         * only just been shown. */
        void window.getComputedStyle(sheet).transform;
        sheet.style.transform = kind === 'close' ? 'translateY(100%)' : 'translateY(0px)';
        if (scrim) { scrim.style.opacity = kind === 'close' ? '0' : '1'; }

        var finished = false;
        function finish() {
            if (finished) { return; }
            finished = true;
            stop(sheet);
            if (done) { done(); }
            strip(sheet);
            strip(scrim);
        }
        if (!(duration > 0) || !runs) { finish(); return; }
        var onEnd = function (event) {
            if (event.target === sheet && event.propertyName === 'transform') { finish(); }
        };
        sheet.addEventListener('transitionend', onEnd);
        runs.set(sheet, {
            timer: setTimeout(finish, duration + FALLBACK_SLACK_MS),
            onEnd: onEnd,
            kind: kind
        });
    }

    /* Slide fully off-screen, THEN call done (which closes the sheet). */
    function slideAway(sheet, scrim, done) { animate(sheet, scrim, 'close', done); }

    /* Back to rest; the sheet stays open. */
    function springBack(sheet, scrim) { animate(sheet, scrim, 'return', null); }

    window.PhoneSheetMotion = {
        releaseVelocity: releaseVelocity,
        shouldClose: shouldClose,
        scrimOpacity: scrimOpacity,
        begin: begin,
        follow: follow,
        slideAway: slideAway,
        springBack: springBack,
        closing: closing,
        offset: offset,
        reset: reset,
        FLICK_PX_PER_MS: FLICK_PX_PER_MS,
        VELOCITY_WINDOW_MS: VELOCITY_WINDOW_MS
    };
})();
