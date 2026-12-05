/**
 * bypass-consent-modal.js -- per-entry (stateless) typed-consent gate for BYPASS
 * mode (C2 Slice F3).
 *
 * BYPASS ("true yolo") is the only mode with no per-action approval, so entering
 * it is a deliberate, disclosed escalation (spec sec.6 / sec.9.5.3). Selecting
 * `bypass` in the mode selector NEVER commits the mode directly -- it opens THIS
 * modal (wired in interaction-mode.js:setInteractionMode alongside the auto/semiauto
 * confirm gates). The Enable control stays disabled until the user TYPES the confirm
 * word (BYPASS_CONFIRM_WORD === "bypass"); a synthetic click cannot shortcut the
 * typing. On a match the modal invokes the caller's onConfirm, which drives the
 * single funnel commitInteractionMode('bypass'). Escape / Cancel / backdrop click
 * invoke onCancel and leave the mode unchanged (the dropdown repaints the prior mode).
 *
 * STATELESS -- BINDING: no consent flag is ever persisted. The modal is shown on
 * EVERY entry; this file persists nothing to browser storage and makes no config
 * write (grep tripwire in tests/sprint_c2/test_f3_bypass_disclosure.py).
 *
 * The user-facing copy lives in js/components/bypass-consent-copy.js (Task 4, the
 * context-isolated BCG author) and is imported below -- this component owns behavior,
 * never wording. Scoped styles: styles/bypass-consent-modal.css (registered in
 * index.html per the component-CSS convention). Foundation-then-scoping
 * (universal-frontend-design-master sec.8): the modal shell is the standard zinc
 * dialog; the red danger theme layers on top (bypass is the peak of the danger
 * scale, deliberately distinct from heartbeat's rose everyday-caution).
 */

import {
    BYPASS_MODAL_TITLE,
    BYPASS_MODAL_BODY,
    BYPASS_CONFIRM_INSTRUCTION,
    BYPASS_CONFIRM_WORD,
    BYPASS_CANCEL_LABEL,
    BYPASS_ENABLE_LABEL,
} from './bypass-consent-copy.js';

function _esc(value) {
    return String(value ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

// Single-instance state. Only one consent modal is ever open at a time.
let _overlay = null;
let _lastFocused = null;
let _onKeydown = null;

function _mountRoot() {
    return document.getElementById('bypass-consent-root') || document.body;
}

function _bodyParagraphs() {
    // BYPASS_MODAL_BODY is an array of paragraphs (one contract point each).
    const parts = Array.isArray(BYPASS_MODAL_BODY) ? BYPASS_MODAL_BODY : [BYPASS_MODAL_BODY];
    return parts.map((p) => `<p class="bcm-body-p">${_esc(p)}</p>`).join('');
}

// Render the confirm instruction with the ACTION and the LITERAL emphasized so the
// user's eye lands on what to do + exactly what to enter. Built from our OWN escaped
// copy: the confirm word is wrapped in a monospace rose token that mirrors the input
// below (so it reads as an exact string, not prose), and the verb "type" is bolded.
// Both wraps are word-boundary + first-occurrence + a graceful no-op if the copy no
// longer contains the token. The visible <label> uses this; the input's aria-label
// keeps the PLAIN instruction (screen readers get clean prose, not markup).
function _confirmInstructionHtml() {
    let html = _esc(BYPASS_CONFIRM_INSTRUCTION);
    const word = _esc(BYPASS_CONFIRM_WORD);
    if (word) {
        html = html.replace(
            new RegExp('\\b' + word.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '\\b'),
            '<span class="bcm-confirm-word">' + word + '</span>'
        );
    }
    html = html.replace(/\btype\b/, '<strong class="bcm-confirm-verb">type</strong>');
    return html;
}

function _teardown() {
    if (_onKeydown) {
        document.removeEventListener('keydown', _onKeydown, true);
        _onKeydown = null;
    }
    if (_overlay && _overlay.parentNode) {
        _overlay.parentNode.removeChild(_overlay);
    }
    _overlay = null;
    // Return focus to the trigger (the mode selector) for keyboard continuity.
    if (_lastFocused && typeof _lastFocused.focus === 'function') {
        try { _lastFocused.focus(); } catch (_) { /* element gone -- non-fatal */ }
    }
    _lastFocused = null;
}

/**
 * Open the consent modal.
 * @param {object} opts
 * @param {function} opts.onConfirm -- invoked once, only after a typed-word match + Enable.
 * @param {function} opts.onCancel  -- invoked on Escape / Cancel / backdrop dismiss (no mode change).
 */
function open(opts) {
    opts = opts || {};
    const onConfirm = typeof opts.onConfirm === 'function' ? opts.onConfirm : function () {};
    const onCancel = typeof opts.onCancel === 'function' ? opts.onCancel : function () {};

    // Guard: a modal is already open -- ignore re-entry (never stack consent gates).
    if (_overlay) return;

    _lastFocused = document.activeElement;

    const overlay = document.createElement('div');
    overlay.className = 'bcm-overlay';
    overlay.setAttribute('role', 'presentation');
    overlay.innerHTML = `
        <div class="bcm-modal" role="dialog" aria-modal="true"
             aria-labelledby="bcm-title" aria-describedby="bcm-body">
            <div class="bcm-eyebrow" aria-hidden="true">
                <i class="fa-solid fa-triangle-exclamation"></i>
                <span>Higher risk</span>
            </div>
            <h2 class="bcm-title" id="bcm-title">${_esc(BYPASS_MODAL_TITLE)}</h2>
            <div class="bcm-body" id="bcm-body">${_bodyParagraphs()}</div>
            <label class="bcm-confirm-label" for="bcm-input">${_confirmInstructionHtml()}</label>
            <input class="bcm-input" id="bcm-input" type="text"
                   autocomplete="off" autocapitalize="off" autocorrect="off" spellcheck="false"
                   aria-label="${_esc(BYPASS_CONFIRM_INSTRUCTION)}">
            <div class="bcm-actions">
                <button type="button" class="bcm-btn bcm-btn-cancel">${_esc(BYPASS_CANCEL_LABEL)}</button>
                <button type="button" class="bcm-btn bcm-btn-enable" disabled>${_esc(BYPASS_ENABLE_LABEL)}</button>
            </div>
        </div>`;

    _mountRoot().appendChild(overlay);
    _overlay = overlay;

    const modal = overlay.querySelector('.bcm-modal');
    const input = overlay.querySelector('.bcm-input');
    const cancelBtn = overlay.querySelector('.bcm-btn-cancel');
    const enableBtn = overlay.querySelector('.bcm-btn-enable');

    // Typed-word gate: Enable is disabled until the input EXACTLY matches the
    // confirm word (paste is allowed -- the friction is the modal + the deliberate
    // typed word, not paste-hostility). Case/space-exact so it matches the route's
    // consent check (routes/engine_rebuild.py _post_set_mode).
    function _refreshEnable() {
        const matched = input.value.trim() === BYPASS_CONFIRM_WORD;
        enableBtn.disabled = !matched;
    }
    input.addEventListener('input', _refreshEnable);

    function _confirm() {
        if (input.value.trim() !== BYPASS_CONFIRM_WORD) return;   // guard: never confirm unmatched
        _teardown();
        onConfirm();
    }
    function _cancel() {
        _teardown();
        onCancel();
    }

    enableBtn.addEventListener('click', _confirm);
    cancelBtn.addEventListener('click', _cancel);
    // Enter in the input submits when matched (keyboard parity with the button).
    input.addEventListener('keydown', function (e) {
        if (e.key === 'Enter') { e.preventDefault(); _confirm(); }
    });
    // Backdrop click (outside the modal card) dismisses -- no mode change.
    overlay.addEventListener('mousedown', function (e) {
        if (e.target === overlay) _cancel();
    });

    // Escape closes + a minimal focus trap (Tab cycles within the dialog).
    _onKeydown = function (e) {
        if (e.key === 'Escape') { e.preventDefault(); _cancel(); return; }
        if (e.key !== 'Tab') return;
        const focusables = [input, cancelBtn];
        if (!enableBtn.disabled) focusables.push(enableBtn);
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        const active = document.activeElement;
        if (e.shiftKey && active === first) { e.preventDefault(); last.focus(); }
        else if (!e.shiftKey && active === last) { e.preventDefault(); first.focus(); }
        else if (!modal.contains(active)) { e.preventDefault(); first.focus(); }
    };
    document.addEventListener('keydown', _onKeydown, true);

    // Focus the input so typing starts immediately (and the trap has an anchor).
    input.focus();
}

window.BypassConsentModal = { open };

export { open };
