// js/components/modal-shell.js
// Sprint 12.7 M1 -- Universal Modal Shell + Glass-Morphism.
// Spec: docs/superpowers/specs/2026-05-23-m1-universal-modal-shell-design.md.
// Per spec §1: M1 ships ZERO consumers; C7 in Round 3 is the first consumer.

'use strict';

// Tabbable selector for focus-trap (spec §2 item 6).
const TABBABLE_SELECTOR = 'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

export class ModalShell {
    constructor() {
        this._busy = false;
        this._isOpen = false;
        this._root = null;        // #modal-root
        this._scrim = null;       // .modal-scrim
        this._panel = null;       // .modal
        this._previousFocus = null;
        // Bound listener references (so removeEventListener works)
        this._onKeydown = this._onKeydown.bind(this);
        this._onScrimClick = this._onScrimClick.bind(this);
        this._onFocusIn = this._onFocusIn.bind(this);
        // Per-call opts cached for handler reads
        this._closeOnEsc = true;
        this._closeOnScrim = true;
    }

    get isBusy() {
        return this._busy;
    }

    /**
     * Open the modal with consumer-provided content.
     *
     * Per spec §5 Invariant B (BINDING per LA Finding C): busy-reset MUST be
     * the FIRST two executable statements, BEFORE the single-modal guard.
     * Bounded-leak safety: if the guard throws, the modal stays in clean state.
     *
     * Per spec §2 item 9 + LA Finding A (XSS safety by construction):
     *   title / eyebrow / shortcut -- string ONLY (textContent, safe)
     *   declaration / body / footer -- HTMLElement ONLY (no innerHTML XSS vector)
     * No string|HTMLElement union types anywhere.
     */
    open(opts) {
        // Invariant B (BINDING per spec §5): busy-reset MUST be the FIRST two
        // executable statements of open(), BEFORE the single-modal guard or any
        // other work.  Bounded-leak safety on guard-throw + downstream-throw.
        this._busy = false;
        if (this._panel) this._panel.setAttribute('aria-busy', 'false');

        // Single-modal-at-a-time guard (MUST throw, NOT fast-path per spec §2 + LA Nit 1).
        // Single-line form per LA M1-plan-review Finding I 2026-05-23: Test 5 asserts
        // both _isOpen + throw on the SAME line; multi-line if/throw blocks split
        // across two code_lines[] entries and fail the assertion.
        if (this._isOpen) throw new Error('ModalShell.open() called while another modal is open');

        opts = opts || {};
        this._closeOnEsc = (opts.closeOnEsc !== false);
        this._closeOnScrim = (opts.closeOnScrim !== false);

        // Snapshot focus to restore on close (spec §2 item 6).
        this._previousFocus = document.activeElement;

        this._root = document.getElementById('modal-root');
        if (!this._root) {
            throw new Error('ModalShell.open() requires <div id="modal-root"> in DOM');
        }

        this._buildDOM(opts);
        this._setBackgroundInert(true);
        this._isOpen = true;
        this._attachListeners();
        this._focusPanel();
    }

    /**
     * Close the modal.
     *
     * Per spec §5: close() ALWAYS works programmatically regardless of busy
     * state.  Only USER-initiated Esc / scrim dismissal are blocked by busy.
     * The consumer try/finally cleanup pattern works without needing an
     * explicit busy-reset call first; close itself resets the flag.
     */
    close() {
        if (!this._isOpen) return;
        this._detachListeners();
        this._setBackgroundInert(false);
        if (this._root) this._root.innerHTML = '';
        this._scrim = null;
        this._panel = null;
        this._isOpen = false;
        this._busy = false;
        // Restore focus to where it was before open()
        if (this._previousFocus && typeof this._previousFocus.focus === 'function') {
            this._previousFocus.focus();
        }
        this._previousFocus = null;
    }

    /**
     * Toggle busy state (spec §5 VERBATIM contract).
     *
     * setBusy(true) bundles FOUR behavioral side effects under one semantic anchor:
     *
     *   1. Sets the aria-busy attribute to "true" on the modal panel element.
     *   2. Blocks Esc-to-close (Esc handler returns early when this._busy).
     *   3. Blocks scrim-click-to-close (scrim handler returns early when this._busy).
     *   4. Focus trap remains active (not "frozen" -- nothing actually mutates
     *      about the trap when setBusy fires; the trap was already active from
     *      open() and stays active until close().  The 4th effect is named for
     *      symmetry with the dismissal-blocking effects, NOT because setBusy
     *      mutates trap state).
     *
     * setBusy(false) reverses effects 1-3.
     *
     * Invariant A: setBusy is the SOLE method that writes aria-busy on the
     * modal panel (open() reset-at-top is the only other legal location per
     * Invariant B).  No other shell method writes aria-busy.
     */
    setBusy(busy) {
        this._busy = !!busy;
        if (this._panel) {
            this._panel.setAttribute('aria-busy', this._busy ? 'true' : 'false');
        }
    }

    // -- Private helpers --

    _buildDOM(opts) {
        // Scrim
        const scrim = document.createElement('div');
        scrim.className = 'modal-scrim';
        scrim.setAttribute('data-close', '1');
        scrim.setAttribute('aria-hidden', 'true');

        // Panel
        const panel = document.createElement('div');
        panel.className = 'modal';
        panel.setAttribute('role', 'dialog');
        panel.setAttribute('aria-modal', 'true');
        panel.setAttribute('aria-labelledby', 'modal-title');
        // aria-busy intentionally NOT set here: Invariant A (spec §5) requires
        // setBusy + open() reset-at-top to be the sole writers.  A missing
        // aria-busy attribute is ARIA-semantically equivalent to a value of
        // "false" on initial mount; setBusy will set it when the consumer
        // enters busy state.
        panel.setAttribute('tabindex', '-1');

        // Header
        const header = document.createElement('header');
        header.className = 'modal-head';

        if (typeof opts.eyebrow === 'string' && opts.eyebrow) {
            const eyebrow = document.createElement('div');
            eyebrow.className = 'modal-eyebrow';
            eyebrow.textContent = opts.eyebrow;
            header.appendChild(eyebrow);
        }

        const title = document.createElement('h3');
        title.className = 'modal-title';
        title.id = 'modal-title';
        title.textContent = opts.title || '';
        header.appendChild(title);

        panel.appendChild(header);

        // Declaration (HTMLElement ONLY per spec §2 item 9 + LA Finding A)
        if (opts.declaration instanceof HTMLElement) {
            const decl = document.createElement('p');
            decl.className = 'modal-decl';
            decl.appendChild(opts.declaration);
            panel.appendChild(decl);
        }

        // Body (HTMLElement ONLY; required)
        const body = document.createElement('div');
        body.className = 'modal-body';
        if (opts.body instanceof HTMLElement || (typeof DocumentFragment !== 'undefined' && opts.body instanceof DocumentFragment)) {
            body.appendChild(opts.body);
        }
        panel.appendChild(body);

        // Footer
        const foot = document.createElement('footer');
        foot.className = 'modal-foot';

        const shortcut = document.createElement('div');
        shortcut.className = 'modal-shortcut';
        shortcut.textContent = (typeof opts.shortcut === 'string' && opts.shortcut)
            ? opts.shortcut
            : 'Esc cancel · ↵ confirm';
        foot.appendChild(shortcut);

        if (opts.footer instanceof HTMLElement || (typeof DocumentFragment !== 'undefined' && opts.footer instanceof DocumentFragment)) {
            foot.appendChild(opts.footer);
        }
        panel.appendChild(foot);

        // Mount
        this._root.appendChild(scrim);
        this._root.appendChild(panel);
        this._scrim = scrim;
        this._panel = panel;
    }

    /**
     * Toggle inert + aria-hidden on all body children except #modal-root.
     * Spec §2 item 13 + LA Finding B 2026-05-23.
     * Closes the NVDA + Firefox virtual-cursor escape gap.
     */
    _setBackgroundInert(on) {
        const modalRoot = this._root;
        if (!modalRoot || !modalRoot.parentElement) return;
        // `sibling` is reassigned in the while loop -- `let`, NOT `const`.
        let sibling = modalRoot.parentElement.firstElementChild;
        while (sibling) {
            if (sibling !== modalRoot) {
                if (on) {
                    sibling.setAttribute('inert', '');
                    sibling.setAttribute('aria-hidden', 'true');
                } else {
                    sibling.removeAttribute('inert');
                    sibling.removeAttribute('aria-hidden');
                }
            }
            sibling = sibling.nextElementSibling;
        }
    }

    _attachListeners() {
        document.addEventListener('keydown', this._onKeydown, true);
        document.addEventListener('focusin', this._onFocusIn, true);
        if (this._scrim) this._scrim.addEventListener('click', this._onScrimClick);
    }

    _detachListeners() {
        document.removeEventListener('keydown', this._onKeydown, true);
        document.removeEventListener('focusin', this._onFocusIn, true);
        if (this._scrim) this._scrim.removeEventListener('click', this._onScrimClick);
    }

    _focusPanel() {
        if (!this._panel) return;
        const first = this._panel.querySelector(TABBABLE_SELECTOR);
        if (first) first.focus();
        else this._panel.focus();
    }

    _onKeydown(e) {
        if (!this._isOpen) return;
        if (e.key === 'Escape') {
            if (this._busy || !this._closeOnEsc) return;
            e.preventDefault();
            this.close();
            return;
        }
        if (e.key === 'Tab') {
            this._cycleFocus(e);
        }
    }

    _onScrimClick(e) {
        if (!this._isOpen) return;
        if (this._busy || !this._closeOnScrim) return;
        e.preventDefault();
        this.close();
    }

    _onFocusIn(e) {
        if (!this._isOpen || !this._panel) return;
        if (!this._panel.contains(e.target)) {
            this._focusPanel();
        }
    }

    _cycleFocus(e) {
        if (!this._panel) return;
        const tabbables = this._panel.querySelectorAll(TABBABLE_SELECTOR);
        if (tabbables.length === 0) return;
        const first = tabbables[0];
        const last = tabbables[tabbables.length - 1];
        const active = document.activeElement;
        if (e.shiftKey) {
            if (active === first || !this._panel.contains(active)) {
                e.preventDefault();
                last.focus();
            }
        } else {
            if (active === last) {
                e.preventDefault();
                first.focus();
            }
        }
    }
}
