/**
 * a3-disable-modal.js -- bypass-grade typed-consent gate for turning the A3 overseer
 * OFF (A3-R1). Replaces the pre-R1 window.prompt with a real modal in the shipped
 * BYPASS consent visual family (the rose danger family; frontend-design sec.4 "one
 * destructive family, escalate via type/eyebrow/modal, not a second hue").
 *
 * WHY a modal, not a prompt: disabling a standing safety layer is a deliberate,
 * disclosed act -- the same class of decision as ENTERING bypass -- so it earns the
 * same friction: a warning-styled dialog, a typed confirm phrase in a real input, and
 * Cancel as the DEFAULT-FOCUSED safe action (diverging from the bypass modal, which
 * focuses the input: there the forward act is enabling; here the forward act REMOVES
 * safety, so the safe default is focused instead).
 *
 * The typed-phrase gate mirrors the server: the confirm control stays disabled until
 * the input EXACTLY matches the confirm word (default A3_DISABLE_CONFIRM_WORD, or an
 * override passed by the caller from the server-disclosed disable_consent_word).
 * Empty / whitespace / wrong phrase never confirms. Escape / Cancel / backdrop invoke
 * onCancel and change nothing (the settings toggle repaints its prior state).
 *
 * Copy lives in js/components/a3-disable-copy.js; scoped styles in
 * styles/a3-disable-modal.css (registered in index.html). Built via createElement
 * (CLAUDE.md sec.9: no structural innerHTML for modals -- matching the sibling
 * a3-overseer-settings.js widget idiom).
 */

import {
    A3_DISABLE_TITLE,
    A3_DISABLE_BODY,
    A3_DISABLE_CONFIRM_INSTRUCTION,
    A3_DISABLE_CONFIRM_WORD,
    A3_DISABLE_CANCEL_LABEL,
    A3_DISABLE_CONFIRM_LABEL,
} from './a3-disable-copy.js';

// Single-instance state. Only one disable modal is ever open at a time.
let _overlay = null;
let _lastFocused = null;
let _onKeydown = null;

function _mountRoot() {
    return document.getElementById('a3-disable-root')
        || document.getElementById('bypass-consent-root')
        || document.body;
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
    if (_lastFocused && typeof _lastFocused.focus === 'function') {
        try { _lastFocused.focus(); } catch (_) { /* element gone -- non-fatal */ }
    }
    _lastFocused = null;
}

// Fill the confirm-instruction label so the exact phrase to type STANDS OUT: the
// verb "type" is bolded and the confirm phrase is wrapped in a monospace rose token
// (.a3dm-confirm-word) mirroring the input below. Split on the first occurrence of the
// phrase; a graceful plain-text fallback if the copy no longer contains it. All nodes
// are text/elements (no innerHTML) -- the phrase is inserted as its own escaped node.
function _fillConfirmLabel(labelEl, instruction, word) {
    labelEl.textContent = '';
    const idx = word ? instruction.indexOf(word) : -1;
    if (idx < 0) {
        labelEl.textContent = instruction;   // fallback: phrase not present -> plain text
        return;
    }
    const before = instruction.slice(0, idx);
    const after = instruction.slice(idx + word.length);
    // Bold the verb "type" in the leading text (keyboard-directive emphasis).
    const verbMatch = /\btype\b/.exec(before);
    if (verbMatch) {
        labelEl.appendChild(document.createTextNode(before.slice(0, verbMatch.index)));
        const strong = document.createElement('strong');
        strong.className = 'a3dm-confirm-verb';
        strong.textContent = verbMatch[0];
        labelEl.appendChild(strong);
        labelEl.appendChild(document.createTextNode(before.slice(verbMatch.index + verbMatch[0].length)));
    } else {
        labelEl.appendChild(document.createTextNode(before));
    }
    const token = document.createElement('span');
    token.className = 'a3dm-confirm-word';
    token.textContent = word;
    labelEl.appendChild(token);
    labelEl.appendChild(document.createTextNode(after));
}

/**
 * Open the disable-consent modal.
 * @param {object} opts
 * @param {function} opts.onConfirm   -- invoked once, only after a typed-phrase match + confirm.
 * @param {function} opts.onCancel    -- invoked on Escape / Cancel / backdrop dismiss (no change).
 * @param {string}   [opts.confirmWord] -- override the confirm phrase (server-disclosed word).
 */
function open(opts) {
    opts = opts || {};
    const onConfirm = typeof opts.onConfirm === 'function' ? opts.onConfirm : function () {};
    const onCancel = typeof opts.onCancel === 'function' ? opts.onCancel : function () {};
    const confirmWord = (typeof opts.confirmWord === 'string' && opts.confirmWord)
        ? opts.confirmWord : A3_DISABLE_CONFIRM_WORD;

    // Guard: a modal is already open -- ignore re-entry (never stack consent gates).
    if (_overlay) return;

    _lastFocused = document.activeElement;

    const overlay = document.createElement('div');
    overlay.className = 'a3dm-overlay';
    overlay.setAttribute('role', 'presentation');

    const modal = document.createElement('div');
    modal.className = 'a3dm-modal';
    modal.setAttribute('role', 'dialog');
    modal.setAttribute('aria-modal', 'true');
    modal.setAttribute('aria-labelledby', 'a3dm-title');
    modal.setAttribute('aria-describedby', 'a3dm-body');

    // Eyebrow -- color PAIRED with a warning glyph + text, never color alone
    // (frontend-design sec.7 color-only signaling prohibition).
    const eyebrow = document.createElement('div');
    eyebrow.className = 'a3dm-eyebrow';
    eyebrow.setAttribute('aria-hidden', 'true');
    const icon = document.createElement('i');
    icon.className = 'fa-solid fa-triangle-exclamation';
    const eyebrowText = document.createElement('span');
    eyebrowText.textContent = 'Removing protection';
    eyebrow.appendChild(icon);
    eyebrow.appendChild(eyebrowText);

    const title = document.createElement('h2');
    title.className = 'a3dm-title';
    title.id = 'a3dm-title';
    title.textContent = A3_DISABLE_TITLE;

    const body = document.createElement('div');
    body.className = 'a3dm-body';
    body.id = 'a3dm-body';
    const paras = Array.isArray(A3_DISABLE_BODY) ? A3_DISABLE_BODY : [A3_DISABLE_BODY];
    for (const p of paras) {
        const el = document.createElement('p');
        el.className = 'a3dm-body-p';
        el.textContent = p;
        body.appendChild(el);
    }

    const label = document.createElement('label');
    label.className = 'a3dm-confirm-label';
    label.setAttribute('for', 'a3dm-input');
    // Emphasize the exact phrase to type as a monospace rose token that MIRRORS the
    // input below (same font family), so the user reads it as a literal to reproduce,
    // not a word in a sentence -- the same treatment the bypass consent modal gives its
    // confirm word. Built with createElement (no structural innerHTML, sec.9); the
    // input's aria-label carries the PLAIN instruction for screen readers.
    _fillConfirmLabel(label, A3_DISABLE_CONFIRM_INSTRUCTION, confirmWord);

    const input = document.createElement('input');
    input.className = 'a3dm-input';
    input.id = 'a3dm-input';
    input.type = 'text';
    input.autocomplete = 'off';
    input.setAttribute('autocapitalize', 'off');
    input.setAttribute('autocorrect', 'off');
    input.spellcheck = false;
    input.setAttribute('aria-label', A3_DISABLE_CONFIRM_INSTRUCTION);

    const actions = document.createElement('div');
    actions.className = 'a3dm-actions';
    const cancelBtn = document.createElement('button');
    cancelBtn.type = 'button';
    cancelBtn.className = 'a3dm-btn a3dm-btn-cancel';
    cancelBtn.textContent = A3_DISABLE_CANCEL_LABEL;
    const confirmBtn = document.createElement('button');
    confirmBtn.type = 'button';
    confirmBtn.className = 'a3dm-btn a3dm-btn-confirm';
    confirmBtn.textContent = A3_DISABLE_CONFIRM_LABEL;
    confirmBtn.disabled = true;
    actions.appendChild(cancelBtn);
    actions.appendChild(confirmBtn);

    modal.appendChild(eyebrow);
    modal.appendChild(title);
    modal.appendChild(body);
    modal.appendChild(label);
    modal.appendChild(input);
    modal.appendChild(actions);
    overlay.appendChild(modal);

    _mountRoot().appendChild(overlay);
    _overlay = overlay;

    // Typed-phrase gate: confirm is disabled until the input EXACTLY matches the
    // confirm word. trim() so leading/trailing whitespace never counts as a match;
    // an internal space (the phrase is two words) is preserved.
    function _refreshConfirm() {
        confirmBtn.disabled = input.value.trim() !== confirmWord;
    }
    input.addEventListener('input', _refreshConfirm);

    function _confirm() {
        if (input.value.trim() !== confirmWord) return;   // guard: never confirm unmatched
        _teardown();
        onConfirm();
    }
    function _cancel() {
        _teardown();
        onCancel();
    }

    confirmBtn.addEventListener('click', _confirm);
    cancelBtn.addEventListener('click', _cancel);
    input.addEventListener('keydown', function (e) {
        if (e.key === 'Enter') { e.preventDefault(); _confirm(); }
    });
    // Backdrop click (outside the modal card) dismisses -- no change.
    overlay.addEventListener('mousedown', function (e) {
        if (e.target === overlay) _cancel();
    });

    // Escape closes + a minimal focus trap (Tab cycles within the dialog).
    _onKeydown = function (e) {
        if (e.key === 'Escape') { e.preventDefault(); _cancel(); return; }
        if (e.key !== 'Tab') return;
        const focusables = [cancelBtn, input];
        if (!confirmBtn.disabled) focusables.push(confirmBtn);
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        const active = document.activeElement;
        if (e.shiftKey && active === first) { e.preventDefault(); last.focus(); }
        else if (!e.shiftKey && active === last) { e.preventDefault(); first.focus(); }
        else if (!modal.contains(active)) { e.preventDefault(); first.focus(); }
    };
    document.addEventListener('keydown', _onKeydown, true);

    // Cancel is the DEFAULT-FOCUSED safe action (A3-R1): the forward act removes
    // safety, so the safe path gets the focus, not the input.
    cancelBtn.focus();
}

if (typeof window !== 'undefined') window.A3DisableModal = { open };

export { open };
