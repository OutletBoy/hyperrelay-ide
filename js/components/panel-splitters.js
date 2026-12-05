/*
 * Sprint 12.7 Phase 1 -- S8 Panel Splitters
 * DESIGN-SPEC.md Section 18
 *
 * Two drag splitters at grid columns 3 (explorer/editor) and 5 (editor/cascade).
 * Drag protocol: pointerdown -> setPointerCapture -> pointermove -> live applyWidth
 * -> pointerup releases. Keyboard nudge: ArrowLeft/Right 16px; Shift+arrow 64px;
 * Home maxes the panel; End mins it. Persists --explorer-w + --cascade-w via
 * localStorage keys hr.explorerW + hr.cascadeW. Restores on DOMContentLoaded.
 * Auto-applies .narrow (<440px) and .very-narrow (<360px) responsive classes
 * to the cascade panel so the S5-prescribed responsive rules activate.
 *
 * MIN constants are LA-directed clipping-prevention floors -- they prevent the
 * splitter drag from shrinking either panel below the width at which header
 * controls clip. The constants were measured during the S8 hands-on smoke per
 * the dispatch obligation (getBoundingClientRect() on the cascade-header and
 * explorer-header action clusters). See the commit body for the measurement
 * evidence behind the chosen values.
 */
(function () {
    'use strict';

    const STORAGE = {
        cascade: 'hr.cascadeW',
        explorer: 'hr.explorerW',
    };

    // MIN values revised across THREE LA-directed polish rounds:
    //
    //   cascade = 480px (LA-directed 2026-05-19 polish 4 after 540 was "too
    //     big" and 440 clipped buttons. 480 = above the .narrow threshold
    //     so label + middle-dot stay visible at the floor; below the default
    //     540 so splitter retains genuine 2-way utility; tight enough that
    //     the chat-switcher dropdown + button cluster don't collide. The
    //     .cascade-panel.narrow + .very-narrow CSS rules remain unreachable
    //     via splitter drag (defensive CSS for any future writer path that
    //     mutates --cascade-w directly).
    //
    //   explorer = 180px (unchanged; the EXPLORER label and 3 .exp-actions
    //     buttons remain fully visible with ~21px of breathing room; below
    //     ~160 the title and actions cluster collide).
    const MIN = { cascade: 480, explorer: 180 };

    // Sprint 12.7 S8 polish 4 (LA-directed 2026-05-19): sanity cap on
    // restored cascade widths. Earlier S7 + S8 polish-2 sessions persisted
    // bumped values (default 540 + 140 = 680) via the retired auto-bump.
    // Those stale localStorage values keep the cascade "too big" on every
    // reload until the user manually drags down. Clamp restored values
    // above the sanity cap (660 = default 540 + buffer 120) back to default
    // 540 once, then persist the corrected value so the cleanup is
    // idempotent. Future restore reads see only values within [MIN, sanity].
    const RESTORE_SANITY_CAP = { cascade: 660, explorer: 320 };
    const RESTORE_DEFAULT = { cascade: 540, explorer: 240 };

    // Sprint 12.7 S8 polish 6 (LA-directed 2026-05-19): swipe-toward-edge
    // dismiss gesture. The dismiss fires when the user drags the splitter
    // so far that the panel's CONCEPTUAL width (unclamped) would drop below
    // DISMISS_TRIGGER_FROM_EDGE_PX -- meaning the cursor has approached
    // within ~that many px of the screen edge on the panel's side.
    //
    // Cascade splitter (panel on right): dismiss when desiredWidth < 40,
    //   i.e. cursor is within ~40px of the viewport right edge.
    // Explorer splitter (panel on left): dismiss when desiredWidth < 40,
    //   i.e. cursor is within ~40px of the viewport left edge.
    //
    // The splitter visually freezes at MIN during the entire overshoot;
    // the gesture triggers at the screen edge, not just past MIN. 40px
    // chosen so the user does not have to literally hit the edge (which
    // would feel like fighting the OS) but does have to commit decisively.
    // Polish 5 used 60px past MIN which fired too early -- LA reported
    // "happens too soon, need to get really close to the edge."
    const DISMISS_TRIGGER_FROM_EDGE_PX = 40;
    const NUDGE = { small: 16, large: 64 };

    function _root() {
        return document.documentElement;
    }

    function _ide() {
        return document.body;
    }

    function _maxWidth(which) {
        const total = window.innerWidth;
        const rail = parseInt(getComputedStyle(_root()).getPropertyValue('--rail-w'), 10) || 48;
        const editorMin = 320;
        const otherWidth = which === 'cascade'
            ? parseInt(getComputedStyle(_root()).getPropertyValue('--explorer-w'), 10) || 240
            : parseInt(getComputedStyle(_root()).getPropertyValue('--cascade-w'), 10) || 540;
        // Subtract two 1px splitter slots from the total to mirror the grid template.
        return Math.max(MIN[which], total - rail - editorMin - otherWidth - 2);
    }

    function applyWidth(which, px) {
        const clamped = Math.max(MIN[which], Math.min(_maxWidth(which), px));
        const varName = which === 'cascade' ? '--cascade-w' : '--explorer-w';
        _root().style.setProperty(varName, clamped + 'px');
        try {
            localStorage.setItem(STORAGE[which], String(clamped));
        } catch (e) {}
        _applyResponsiveClasses();
    }

    function _applyResponsiveClasses() {
        const cascade = document.getElementById('chat-pane');
        if (!cascade) return;
        const w = cascade.offsetWidth;
        cascade.classList.toggle('narrow', w < 440);
        cascade.classList.toggle('very-narrow', w < 360);
    }

    function _restoreFromStorage() {
        try {
            // Sprint 12.7 S8 polish 4 (LA-directed 2026-05-19): sanity-cap
            // restored widths so stale auto-bumped values from earlier
            // sessions clamp back to default on the first restore after
            // the auto-bump retirement.
            let c = parseInt(localStorage.getItem(STORAGE.cascade), 10);
            let e = parseInt(localStorage.getItem(STORAGE.explorer), 10);
            if (!isNaN(c) && c > RESTORE_SANITY_CAP.cascade) {
                c = RESTORE_DEFAULT.cascade;
            }
            if (!isNaN(e) && e > RESTORE_SANITY_CAP.explorer) {
                e = RESTORE_DEFAULT.explorer;
            }
            if (!isNaN(c)) applyWidth('cascade', c);
            if (!isNaN(e)) applyWidth('explorer', e);
        } catch (err) {}
        _applyResponsiveClasses();
    }

    function _attach(splitter, which) {
        let originX = 0;
        let originW = 0;

        splitter.addEventListener('pointerdown', function (e) {
            splitter.setPointerCapture(e.pointerId);
            splitter.classList.add('dragging');
            _ide().classList.add('dragging');
            originX = e.clientX;
            const varName = which === 'cascade' ? '--cascade-w' : '--explorer-w';
            originW = parseInt(getComputedStyle(_root()).getPropertyValue(varName), 10) || 0;
            e.preventDefault();
        });

        splitter.addEventListener('pointermove', function (e) {
            if (!splitter.hasPointerCapture(e.pointerId)) return;
            const dx = e.clientX - originX;
            // For the cascade splitter, drag-left shrinks cascade (cascade is on the right);
            // for the explorer splitter, drag-right grows explorer (explorer is on the left).
            const delta = which === 'cascade' ? -dx : dx;
            const desiredWidth = originW + delta;

            // Sprint 12.7 S8 polish 6 (LA-directed): swipe-toward-edge dismiss.
            // Fire the corresponding panel hide toggle when the cursor reaches
            // within ~DISMISS_TRIGGER_FROM_EDGE_PX of the screen edge on the
            // panel's side. The dismiss condition reads as "the panel would
            // conceptually shrink below 40px" which geometrically corresponds
            // to the cursor approaching the viewport edge (cascade: right
            // edge; explorer: left edge).
            //
            // Splitter is hidden by the .no-* state-class rules (panel-
            // splitters.css polish 1) immediately after toggle; the in-flight
            // pointer capture terminates via the natural endDrag on pointerup.
            if (desiredWidth < DISMISS_TRIGGER_FROM_EDGE_PX) {
                if (window.IDEToolbar) {
                    if (which === 'cascade' && !document.body.classList.contains('no-chat')) {
                        window.IDEToolbar.toggleChat();
                    } else if (which === 'explorer' && !document.body.classList.contains('no-explorer')) {
                        window.IDEToolbar.toggleExplorer();
                    }
                }
                endDrag(e);
                return;
            }

            applyWidth(which, desiredWidth);
        });

        function endDrag(e) {
            splitter.classList.remove('dragging');
            _ide().classList.remove('dragging');
            try {
                splitter.releasePointerCapture(e.pointerId);
            } catch (err) {}
            document.dispatchEvent(new CustomEvent('hr:splitterDragEnd'));
        }

        splitter.addEventListener('pointerup', endDrag);
        splitter.addEventListener('pointercancel', endDrag);

        splitter.addEventListener('keydown', function (e) {
            const varName = which === 'cascade' ? '--cascade-w' : '--explorer-w';
            const current = parseInt(getComputedStyle(_root()).getPropertyValue(varName), 10) || 0;
            const step = e.shiftKey ? NUDGE.large : NUDGE.small;
            // For the cascade splitter, ArrowRight grows the editor (and shrinks the cascade);
            // for the explorer splitter, ArrowRight grows the explorer directly.
            const direction = which === 'cascade' ? -1 : 1;
            switch (e.key) {
                case 'ArrowLeft':
                    applyWidth(which, current - step * direction);
                    e.preventDefault();
                    break;
                case 'ArrowRight':
                    applyWidth(which, current + step * direction);
                    e.preventDefault();
                    break;
                case 'Home':
                    applyWidth(which, _maxWidth(which));
                    e.preventDefault();
                    break;
                case 'End':
                    applyWidth(which, MIN[which]);
                    e.preventDefault();
                    break;
            }
        });
    }

    window.addEventListener('resize', _applyResponsiveClasses);

    document.addEventListener('DOMContentLoaded', function () {
        const expSplitter = document.getElementById('splitter-explorer');
        const cascSplitter = document.getElementById('splitter-cascade');
        if (expSplitter) _attach(expSplitter, 'explorer');
        if (cascSplitter) _attach(cascSplitter, 'cascade');
        _restoreFromStorage();
    });

    window.PanelSplitters = { applyWidth: applyWidth, MIN: MIN };
})();
