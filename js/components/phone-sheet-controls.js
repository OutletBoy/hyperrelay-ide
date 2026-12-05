/*
 * phone-sheet-controls.js -- every way out of a phone sheet, in one file.
 *
 * Plan: docs/PLANS/ide-phone/
 *       2026-09-19-readaloud-8-no-sheet-closes-by-its-handle-and-the-test-cannot-fail.md
 *
 * WHAT THIS IS. The handle you drag, the button you press, the key you hit,
 * and the one sentence that tells somebody the dimmed area works too. It is
 * split out of phone-shell.js because "how do I get out of this thing" was
 * answered in four places and none of them worked, and because that file is
 * over the size ceiling (CLAUDE.md sec-9) and this is the logic this slice
 * touched.
 *
 * >>> THE BUG THIS FILE EXISTS FOR, MEASURED. <<< The drag was wired and the
 * code was sane. With touch-action left at its default, Chrome's gesture
 * recogniser is entitled to decide a drag down the handle was somebody
 * starting to scroll -- it takes the gesture and fires pointercancel, which
 * disarms the close, and the release then does nothing. Measured 2026-09-22
 * through the browser's real input pipeline: pointercancel arrived 16px into
 * an 80px drag and the sheet stayed open; with touch-action: none on the
 * handle the same drag ran through to pointerup and the sheet closed.
 *
 * The declaration that does that work is in phone-sheet-controls.css, with
 * the rest of these controls' pixels. This file owns the behaviour; that file owns the
 * surface. tests/test_ide_phone_sheets.py drives REAL touch and carries the
 * negative arm that fails if either half goes away.
 *
 * DETECTION IS THE VIEWPORT, NEVER THE DEVICE. No user agent is read here.
 * This module is installed by phone-shell.js, which has already decided.
 */

(function () {
    'use strict';

    /* A finger that travelled further than this was dragging, not tapping.
     * Below it, a press on the handle is a tap and a tap closes; above it the
     * gesture owns the interaction and a short pull leaves the sheet alone. */
    var TAP_SLOP_PX = 10;

    var HINT_KEY = 'hr-phone-sheet-hint';
    var HINT_TEXT = 'Tap outside this panel to close it.';

    /* { sheet, explorer, isOpen(), close(), closePx } -- set by install() */
    var host = null;
    /* The drag in progress: { node, startY, fingerY, samples, follow, height } */
    var drag = null;
    var dragMoved = 0;

    /* How the sheet MOVES is phone-sheet-motion.js, loaded first. Without it
     * every close still works; it is just instant. */
    function motion() { return window.PhoneSheetMotion || null; }

    function scrim() { return document.getElementById('hr-phone-scrim'); }

    function make(tag, attrs) {
        var node = document.createElement(tag);
        Object.keys(attrs || {}).forEach(function (key) {
            if (key === 'text') { node.textContent = attrs[key]; return; }
            node.setAttribute(key, attrs[key]);
        });
        return node;
    }

    function open() { return !!(host && host.isOpen()); }

    /* The sheet on screen now: Files is the rehomed .file-explorer, every
     * other sheet is #hr-phone-sheet. */
    function openSheetNode() {
        var name = document.body.getAttribute('data-sheet');
        if (!name || !host) { return null; }
        return name === 'files' ? host.explorer : host.sheet;
    }

    /* EVERY way out lands here -- the swipe, the handle tap, the button,
     * Escape, the dimmed area -- so every close looks the same: the sheet
     * slides off, and only then does it close. */
    function close() {
        if (!open()) { return; }
        /* aimakeup b2: unsaved words in the make-up panel are asked about first */
        var mk = window.MakeupPanel;
        if (mk && typeof mk.holdSheetClose === 'function' && mk.holdSheetClose(close)) { return; }
        var node = openSheetNode();
        var m = motion();
        if (!m || !node) { host.close(); return; }
        if (m.closing(node)) { return; }   /* already on its way out */
        var which = document.body.getAttribute('data-sheet');
        m.slideAway(node, scrim(), function () {
            if (open() && document.body.getAttribute('data-sheet') === which) { host.close(); }
        });
    }

    /* ------------------------------------------------------------- handle */

    /* A thing that looks draggable and is announced to nobody is an
     * affordance that promises what the system cannot do. It was a
     * <div aria-hidden="true">; it is a control now, with a role, a name, a
     * tab stop and a key. */
    function grabHandle(id, label) {
        var node = make('div', {
            id: id,
            role: 'button',
            tabindex: '0',
            'aria-label': label
        });
        node.addEventListener('keydown', function (event) {
            var key = event.key;
            if (key !== 'Enter' && key !== ' ' && key !== 'Spacebar') { return; }
            event.preventDefault();
            close();
        });
        node.addEventListener('click', function () {
            /* A drag that fell short of the close threshold must not be
             * finished off by the click the browser sends afterwards -- that
             * would dismiss the sheet on every half-hearted pull. */
            if (dragMoved > TAP_SLOP_PX) { return; }
            close();
        });
        return node;
    }

    /* -------------------------------------------------------- close button */

    /* Gestures fail quietly on devices nobody here can hold. A button does
     * not. This is the control that ships even if everything else slips. */
    function closeButton(id, label) {
        var button = make('button', {
            id: id,
            type: 'button',
            class: 'hr-sheet-close',
            'aria-label': label,
            title: label
        });
        button.appendChild(make('i', { class: 'ri-close-line', 'aria-hidden': 'true' }));
        button.addEventListener('click', function (event) {
            event.preventDefault();
            event.stopPropagation();
            close();
        });
        return button;
    }

    /* ---------------------------------------------------------------- hint */

    function hintWanted() {
        try { return window.localStorage.getItem(HINT_KEY) !== 'done'; }
        catch (err) { return false; }   /* storage blocked: say nothing */
    }

    function dismissHint() {
        var row = document.getElementById('hr-sheet-hint');
        if (row) { row.classList.remove('is-showing'); }
        try { window.localStorage.setItem(HINT_KEY, 'done'); }
        catch (err) { /* nothing to remember it with; it will ask again */ }
    }

    function hintRow() {
        var row = make('div', { id: 'hr-sheet-hint', role: 'note' });
        row.appendChild(make('span', { text: HINT_TEXT }));
        var ok = make('button', {
            id: 'hr-sheet-hint-ok',
            type: 'button',
            text: 'Got it'
        });
        ok.addEventListener('click', dismissHint);
        row.appendChild(ok);
        return row;
    }

    /* ------------------------------------------------------------ gestures */

    /* Does this finger own its gesture? Only where touch-action is none can
     * the browser never take the drag for a scroll -- the handle and the
     * header (phone-sheet-controls.css). Anywhere else a finger may be the
     * start of a scroll, and a sheet that followed it would bob under every
     * scroll of its own body. A mouse gets the same rule: a mouse drag in the
     * body is selecting text, and the sheet must not ride along with it.
     * Read off the computed style, so the list of drag surfaces lives in the
     * stylesheet only. */
    function ownsGesture(target, root) {
        for (var n = target; n && n.nodeType === 1; n = n.parentNode) {
            if (window.getComputedStyle(n).touchAction === 'none') { return true; }
            if (n === root) { break; }
        }
        return false;
    }

    function bindGestures(node) {
        if (!node) { return; }
        node.addEventListener('pointerdown', function (event) {
            if (!open()) { return; }
            var m = motion();
            if (m && m.closing(node)) { return; }   /* it is leaving; let it */
            dragMoved = 0;
            var follow = !!m && ownsGesture(event.target, node);
            /* Caught mid spring-back, the sheet is picked up where it is. */
            var base = follow ? m.offset(node) : 0;
            drag = {
                node: node,
                startY: event.clientY - base,
                fingerY: event.clientY,
                samples: [{ t: event.timeStamp, y: event.clientY }],
                follow: follow,
                height: node.offsetHeight,
                captured: false
            };
            if (follow) { m.begin(node, scrim()); }
        });
        node.addEventListener('pointermove', function (event) {
            if (!drag || drag.node !== node) { return; }
            var moved = Math.abs(event.clientY - drag.fingerY);
            if (moved > dragMoved) { dragMoved = moved; }
            drag.samples.push({ t: event.timeStamp, y: event.clientY });
            if (drag.samples.length > 32) { drag.samples.shift(); }
            if (!drag.follow) { return; }
            /* Past the tap slop it is a drag: keep the pointer even if it
             * leaves the sheet (a mouse will), so the release is never lost
             * and the sheet never left hanging half down. */
            if (!drag.captured && dragMoved > TAP_SLOP_PX) {
                drag.captured = true;
                try { node.setPointerCapture(event.pointerId); } catch (err) { /* gone */ }
            }
            motion().follow(node, scrim(), event.clientY - drag.startY, drag.height);
        });
        node.addEventListener('pointerup', function (event) {
            if (!drag || drag.node !== node) { return; }
            var d = drag;
            drag = null;
            d.samples.push({ t: event.timeStamp, y: event.clientY });
            var dy = event.clientY - d.startY;
            var m = motion();
            var closePx = host ? host.closePx : 80;
            var velocity = m ? m.releaseVelocity(d.samples) : 0;
            var shut = m ? m.shouldClose(dy, velocity, closePx) : dy >= closePx;
            if (shut) { close(); return; }
            if (d.follow) { m.springBack(node, scrim()); }
        });
        /* >>> A pointercancel IS THE BUG, NOT AN EDGE CASE. <<< It means
         * something else -- a scroller, almost always -- has taken this
         * gesture. dragMoved is deliberately NOT reset: the finger really did
         * move, and the click that may follow must not be read as a tap. A
         * sheet that was following the finger goes back to rest rather than
         * freezing where the gesture was taken from it. */
        node.addEventListener('pointercancel', function () {
            if (!drag || drag.node !== node) { return; }
            var d = drag;
            drag = null;
            if (d.follow) { motion().springBack(node, scrim()); }
        });
    }

    function bindEscape() {
        document.addEventListener('keydown', function (event) {
            if (event.key !== 'Escape' && event.key !== 'Esc') { return; }
            if (!open()) { return; }
            // An open dialog in the sheet (Add a model, a model's edit view)
            // owns Escape: it closes that dialog only (argonglobal-b r2 1).
            if (document.querySelector('dialog[open]')) { return; }
            close();
        });
    }

    /* ------------------------------------------------------------- install */

    function install(opts) {
        host = opts || null;
        if (install.__done || !host) { return; }
        install.__done = true;

        var sheet = host.sheet;
        var body = document.getElementById('hr-sheet-body');
        if (sheet && body && !document.getElementById('hr-sheet-handle')) {
            sheet.insertBefore(grabHandle('hr-sheet-handle', 'Close this panel'), sheet.firstChild);
            sheet.insertBefore(hintRow(), body);
            sheet.appendChild(closeButton('hr-sheet-close', 'Close this panel'));
            bindGestures(sheet);
        }

        /* Files is the existing .file-explorer, CSS-rehomed rather than moved,
         * so its handle and its close button go into the explorer's own
         * header and are hidden again by CSS on the desktop. */
        var explorer = host.explorer;
        if (explorer && !document.getElementById('hr-files-sheet-handle')) {
            explorer.insertBefore(grabHandle('hr-files-sheet-handle', 'Close Files'), explorer.firstChild);
            var head = explorer.querySelector('.exp-head') || explorer;
            head.appendChild(closeButton('hr-files-sheet-close', 'Close Files'));
            bindGestures(explorer);
        }

        bindEscape();
    }

    /* Called by phone-shell.js every time a sheet opens, so the controls are
     * announced as what they close rather than as "button". */
    function opened(title) {
        /* A sheet opened while another was still sliding out: the new one
         * owns the screen, so nothing of the old motion may linger or fire. */
        var m = motion();
        drag = null;
        if (m && host) {
            m.reset(host.sheet, scrim());
            if (host.explorer) { m.reset(host.explorer, null); }
        }
        var label = 'Close ' + (title || 'this panel');
        ['hr-sheet-handle', 'hr-sheet-close'].forEach(function (id) {
            var node = document.getElementById(id);
            if (node) {
                node.setAttribute('aria-label', label);
                if (node.hasAttribute('title')) { node.setAttribute('title', label); }
            }
        });
        var row = document.getElementById('hr-sheet-hint');
        if (row) { row.classList.toggle('is-showing', hintWanted()); }
    }

    window.PhoneSheetControls = {
        install: install,
        opened: opened,
        /* the one close every way out uses; phone-shell.js routes its own
         * closes (the dimmed area, the open bar item) through it */
        dismiss: close,
        /* named for the tests, which have no finger and no storage prompt */
        __dismissHint: dismissHint,
        __hintWanted: hintWanted
    };
})();
