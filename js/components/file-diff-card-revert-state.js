/**
 * file-diff-card-revert-state.js
 *
 * Revert surface render helpers and terminal-surface composers extracted
 * from file-diff-card.js (Sprint 12 Wave 3 Task 3-1 S9 decomposition).
 *
 * Exports (named + window registration):
 *   fdcReducedMotionActive()
 *   fdcReducedMotionAttr()
 *   fdcReducedMotionClass()
 *   fdcBasename(rawPath)
 *   fdcRenderRevertSlot(diff)
 *   fdcRenderRevertButton()
 *   fdcRenderConfirmSurface(diff)
 *   fdcRenderLoadingSurface()
 *   fdcRenderNoHistorySurface()
 *   fdcRenderBlockSurface(basenameStr)
 *   fdcRenderFileMissingSurface()
 *   fdcRenderGenericErrorSurface(errText)
 *   fdcGetFooterEl(rootEl)
 *   fdcGetSessionId(options, rootEl)
 *   fdcSetFooterHtml(footerEl, html, revertState)
 *   fdcRenderRevertButtonHtml()
 *   fdcRenderConfirmHtml(rootEl)
 *   fdcDispatchResponse(rootEl, footerEl, response)
 *   fdcCountAdditionsFromDom(rootEl)
 *   fdcBuildCardPreviewPayload(rootEl)
 *   fdcResolveConsumer(opts)
 *
 * Depends on: fdcEscapeHtml, fdcSplitPath (from file-diff-card.js scope when
 * loaded via the test eval harness; from window.FileDiffCardRevertHelpers in
 * production where both scripts are loaded by index.html in order).
 *
 * Production load order: file-diff-card-revert-state.js must be loaded
 * BEFORE file-diff-card.js so the helpers are available when the main
 * module resolves its import.
 */


// ============================================================================
// Reduced-motion helpers
// ============================================================================

function fdcReducedMotionActive() {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
        return false;
    }
    try {
        const mq = window.matchMedia('(prefers-reduced-motion: reduce)');
        return !!(mq && mq.matches);
    } catch (_) {
        return false;
    }
}

function fdcReducedMotionAttr() {
    return fdcReducedMotionActive() ? ' data-reduced-motion="true"' : '';
}

function fdcReducedMotionClass() {
    return fdcReducedMotionActive() ? ' fdc-revert--reduced-motion' : '';
}

function fdcBasename(rawPath) {
    // Inline split: mirrors fdcSplitPath.basename without requiring a shared
    // import. Self-contained so the sibling works in the test eval scope.
    const str = String(rawPath == null ? '' : rawPath);
    if (str.length === 0) return '';
    const lastFwd = str.lastIndexOf('/');
    const lastBack = str.lastIndexOf('\\');
    const lastSep = Math.max(lastFwd, lastBack);
    if (lastSep === -1) return str;
    return str.slice(lastSep + 1) || String(rawPath || '');
}

function fdcEscHtml(value) {
    // Local escape primitive -- keeps this sibling self-contained in the
    // eval harness without requiring the parent's fdcEscapeHtml to be in
    // scope first.
    return String(value == null ? '' : value)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}


// ============================================================================
// Revert affordance -- footer slot render helpers
// ============================================================================

function fdcRenderRevertSlot(diff) {
    return ''
        + '<div class="fdc-footer" data-fdc-slot="revert" data-fdc-revert-state="idle">'
        +     fdcRenderRevertButton()
        + '</div>';
}

function fdcRenderRevertButton() {
    // Counter-clockwise-arrow glyph as a Unicode literal -- ASCII-cp1252
    // safe via &#x21BA; entity (renders as a curved-arrow glyph in modern
    // browsers; falls back to text on legacy stacks).
    return ''
        + '<button type="button"'
        +         ' class="fdc-revert-btn' + fdcReducedMotionClass() + '"'
        +         ' data-fdc-action="revert-init"'
        +         ' aria-label="Revert this edit">'
        +     '<span class="fdc-revert-btn__glyph" aria-hidden="true">&#x21BA;</span>'
        +     '<span class="fdc-revert-btn__label">Revert</span>'
        + '</button>';
}

function fdcRenderConfirmSurface(diff) {
    const opLabel = (diff && diff.operation === 'write') ? 'write' : 'edit';
    const baseEsc = fdcEscHtml(fdcBasename(diff && diff.path));
    return ''
        + '<div class="fdc-revert-confirm' + fdcReducedMotionClass() + '"'
        +      ' role="group" aria-label="Confirm revert"' + fdcReducedMotionAttr() + '>'
        +     '<div class="fdc-revert-confirm__copy">'
        +         'Revert ' + fdcEscHtml(opLabel) + ' to '
        +         '<span class="fdc-revert-confirm__file">' + baseEsc + '</span>?'
        +     '</div>'
        +     '<div class="fdc-revert-confirm__buttons">'
        +         '<button type="button"'
        +                 ' class="fdc-revert-confirm-yes"'
        +                 ' data-fdc-action="revert-commit">'
        +             'Yes, revert'
        +         '</button>'
        +         '<button type="button"'
        +                 ' class="fdc-revert-confirm-cancel"'
        +                 ' data-fdc-action="revert-cancel">'
        +             'Cancel'
        +         '</button>'
        +     '</div>'
        + '</div>';
}

function fdcRenderLoadingSurface() {
    return ''
        + '<div class="fdc-revert-loading' + fdcReducedMotionClass() + '" aria-busy="true"'
        +      fdcReducedMotionAttr() + '>'
        +     '<span class="fdc-revert-loading__spinner" aria-hidden="true"></span>'
        +     '<span class="fdc-revert-loading__label">Reverting...</span>'
        + '</div>';
}

function fdcRenderNoHistorySurface() {
    return ''
        + '<div class="fdc-revert-no-history' + fdcReducedMotionClass() + '"'
        +      ' role="status"' + fdcReducedMotionAttr() + '>'
        +     '<span class="fdc-revert-no-history__glyph" aria-hidden="true">&#x2713;</span>'
        +     '<span class="fdc-revert-no-history__copy">Already reverted.</span>'
        + '</div>';
}

function fdcRenderBlockSurface(basenameStr) {
    // Out-of-band block UI -- rose/error tone. The body copy is the
    // T4-frozen text; the error string from the backend is descriptive
    // metadata only and is NOT surfaced verbatim because the UI builds
    // its own user-facing wording from the basename.
    const baseEsc = fdcEscHtml(basenameStr);
    return ''
        + '<div class="fdc-revert-block' + fdcReducedMotionClass() + '" role="alert"'
        +      fdcReducedMotionAttr() + '>'
        +     '<div class="fdc-revert-block__icon" aria-hidden="true">&#x26A0;</div>'
        +     '<div class="fdc-revert-block__body">'
        +         '<div class="fdc-revert-block__heading">Revert blocked</div>'
        +         '<div class="fdc-revert-block__copy">'
        +             '<span class="fdc-revert-block__file">' + baseEsc + '</span>'
        +             ' was modified outside this chat. Reverting would overwrite those changes.'
        +         '</div>'
        +     '</div>'
        +     '<button type="button"'
        +             ' class="fdc-revert-block__dismiss"'
        +             ' data-fdc-action="revert-dismiss-block">'
        +         'Dismiss'
        +     '</button>'
        + '</div>';
}

function fdcRenderFileMissingSurface() {
    return ''
        + '<div class="fdc-revert-error fdc-revert-error--missing' + fdcReducedMotionClass() + '"'
        +      ' role="alert"' + fdcReducedMotionAttr() + '>'
        +     '<div class="fdc-revert-error__icon" aria-hidden="true">&#x26A0;</div>'
        +     '<div class="fdc-revert-error__body">'
        +         '<div class="fdc-revert-error__heading">File no longer exists</div>'
        +         '<div class="fdc-revert-error__copy">'
        +             'The target file is no longer on disk. Cannot revert.'
        +         '</div>'
        +     '</div>'
        +     '<button type="button"'
        +             ' class="fdc-revert-error__dismiss"'
        +             ' data-fdc-action="revert-dismiss-block">'
        +         'Dismiss'
        +     '</button>'
        + '</div>';
}

function fdcRenderGenericErrorSurface(errText) {
    const safeErr = fdcEscHtml(errText && String(errText).length > 0
        ? String(errText)
        : 'Revert failed. Please try again.');
    return ''
        + '<div class="fdc-revert-error' + fdcReducedMotionClass() + '" role="alert"'
        +      fdcReducedMotionAttr() + '>'
        +     '<div class="fdc-revert-error__icon" aria-hidden="true">&#x26A0;</div>'
        +     '<div class="fdc-revert-error__body">'
        +         '<div class="fdc-revert-error__heading">Revert failed</div>'
        +         '<div class="fdc-revert-error__copy">' + safeErr + '</div>'
        +     '</div>'
        +     '<button type="button"'
        +             ' class="fdc-revert-error__retry"'
        +             ' data-fdc-action="revert-retry">'
        +         'Retry'
        +     '</button>'
        + '</div>';
}


// ============================================================================
// State machine helpers (shared between applyRevertAction + fdcOpenRevertPreviewModal)
// ============================================================================

function fdcGetFooterEl(rootEl) {
    if (rootEl === null || typeof rootEl !== 'object') return null;
    if (typeof rootEl.querySelector === 'function') {
        const found = rootEl.querySelector('.fdc-footer');
        if (found) return found;
    }
    return null;
}

function fdcGetSessionId(options, rootEl) {
    if (options && typeof options.sessionId === 'string' && options.sessionId.length > 0) {
        return options.sessionId;
    }
    if (rootEl && typeof rootEl.getAttribute === 'function') {
        const attrVal = rootEl.getAttribute('data-fdc-session-id');
        if (typeof attrVal === 'string' && attrVal.length > 0) return attrVal;
    }
    return '';
}

function fdcSetFooterHtml(footerEl, html, revertState) {
    if (!footerEl) return;
    footerEl.innerHTML = html;
    if (typeof footerEl.setAttribute === 'function') {
        footerEl.setAttribute('data-fdc-revert-state', revertState);
    }
}

function fdcRenderRevertButtonHtml() {
    return fdcRenderRevertButton();
}

function fdcRenderConfirmHtml(rootEl) {
    const path = (rootEl && typeof rootEl.getAttribute === 'function')
        ? rootEl.getAttribute('data-fdc-path')
        : '';
    const opLabel = (rootEl && typeof rootEl.getAttribute === 'function')
        ? rootEl.getAttribute('data-fdc-operation-label')
        : 'edit';
    return fdcRenderConfirmSurface({ path: path || '', operation: opLabel || 'edit' });
}

function fdcDispatchResponse(rootEl, footerEl, response) {
    const kind = response && typeof response.kind === 'string' ? response.kind : 'internal';
    const path = (rootEl && typeof rootEl.getAttribute === 'function')
        ? (rootEl.getAttribute('data-fdc-path') || '')
        : '';
    const baseStr = fdcBasename(path);

    if (kind === 'reverted') {
        // Muted reverted-state visual: drop the footer entirely + flag the root.
        if (rootEl && typeof rootEl.setAttribute === 'function') {
            rootEl.setAttribute('data-fdc-state', 'reverted');
        }
        fdcSetFooterHtml(footerEl, '', 'reverted');
        // Hotfix-10: this card's edit has been undone, so the "latest per
        // path" tracker now resolves to the next-most-recent card on this
        // path -- which may previously have been data-fdc-stale="true". Ask
        // app.js to re-walk the enclosing scope so siblings transition
        // active <-> stale correctly. Best-effort: missing global means
        // the host page has not loaded the walker, in which case the
        // worst-case is a stale visual until the next pollHistory pass.
        if (typeof window !== 'undefined'
            && typeof window.applyDiffCardStaleness === 'function'
            && rootEl
            && rootEl.parentNode) {
            try {
                window.applyDiffCardStaleness(rootEl.parentNode);
            } catch (_) { /* best-effort; never throw from a UI handler */ }
        }
        return;
    }
    if (kind === 'no_history') {
        fdcSetFooterHtml(footerEl, fdcRenderNoHistorySurface(), 'no-history');
        return;
    }
    if (kind === 'hash_mismatch') {
        fdcSetFooterHtml(footerEl, fdcRenderBlockSurface(baseStr), 'block');
        return;
    }
    if (kind === 'file_missing') {
        fdcSetFooterHtml(footerEl, fdcRenderFileMissingSurface(), 'file-missing');
        return;
    }
    // atomic_write_failed | internal | validation | unrecognized
    const errText = (response && typeof response.error === 'string') ? response.error : '';
    fdcSetFooterHtml(footerEl, fdcRenderGenericErrorSurface(errText), 'error');
}


// ============================================================================
// Sprint 12 Wave 2 Task 2-6 -- Variant 4 payload + modal resolution helpers
// ============================================================================

function fdcCountAdditionsFromDom(rootEl) {
    // Walk the rendered diff body to count additions vs. deletions for the
    // synthetic preview payload. Mirrors fdcCountLines's semantics but
    // works against the rendered DOM rather than the original lines[]
    // array (which is not retained on the root after renderHtml exits).
    if (!rootEl || typeof rootEl.querySelectorAll !== 'function') {
        return { added: 0, removed: 0 };
    }
    let added = 0;
    let removed = 0;
    const additions = rootEl.querySelectorAll('.fdc-line--add');
    const deletions = rootEl.querySelectorAll('.fdc-line--del');
    if (additions && typeof additions.length === 'number') added = additions.length;
    if (deletions && typeof deletions.length === 'number') removed = deletions.length;
    return { added: added, removed: removed };
}

function fdcBuildCardPreviewPayload(rootEl) {
    // Compose the single-file payload the Variant 4 modal renders. Spec
    // section 5.1 RevertPreviewResponse.affected_files entry shape:
    //   { path, action: "edit" | "delete" | "restore", diff_stats }
    // For the per-card retrofit we always have an "edit" action (the card
    // is rendered for file_edit / file_write commits, not for revert-of-
    // delete or revert-of-create); diff_stats counts come from the DOM.
    const path = (rootEl && typeof rootEl.getAttribute === 'function')
        ? (rootEl.getAttribute('data-fdc-path') || '')
        : '';
    const stats = fdcCountAdditionsFromDom(rootEl);
    return { path: path, action: 'edit', diff_stats: stats };
}

function fdcResolveConsumer(opts) {
    // Test injection wins. Production uses the window global registered
    // by revert-modal-consumer.js (same pattern as the retired
    // window.RevertPreviewModal).
    if (opts && typeof opts.openCardRevert === 'function') return opts.openCardRevert;
    if (typeof window !== 'undefined' && typeof window.openCardRevert === 'function') {
        return window.openCardRevert;
    }
    return null;
}


// ============================================================================
// Module surface -- window registration for production and eval-harness access
// ============================================================================

export {
    fdcReducedMotionActive,
    fdcReducedMotionAttr,
    fdcReducedMotionClass,
    fdcBasename,
    fdcRenderRevertSlot,
    fdcRenderRevertButton,
    fdcRenderConfirmSurface,
    fdcRenderLoadingSurface,
    fdcRenderNoHistorySurface,
    fdcRenderBlockSurface,
    fdcRenderFileMissingSurface,
    fdcRenderGenericErrorSurface,
    fdcGetFooterEl,
    fdcGetSessionId,
    fdcSetFooterHtml,
    fdcRenderRevertButtonHtml,
    fdcRenderConfirmHtml,
    fdcDispatchResponse,
    fdcCountAdditionsFromDom,
    fdcBuildCardPreviewPayload,
    fdcResolveConsumer,
};

if (typeof window !== 'undefined') {
    window.FileDiffCardRevertState = {
        fdcReducedMotionActive:    fdcReducedMotionActive,
        fdcReducedMotionAttr:      fdcReducedMotionAttr,
        fdcReducedMotionClass:     fdcReducedMotionClass,
        fdcBasename:               fdcBasename,
        fdcRenderRevertSlot:       fdcRenderRevertSlot,
        fdcRenderRevertButton:     fdcRenderRevertButton,
        fdcRenderConfirmSurface:   fdcRenderConfirmSurface,
        fdcRenderLoadingSurface:   fdcRenderLoadingSurface,
        fdcRenderNoHistorySurface: fdcRenderNoHistorySurface,
        fdcRenderBlockSurface:     fdcRenderBlockSurface,
        fdcRenderFileMissingSurface:   fdcRenderFileMissingSurface,
        fdcRenderGenericErrorSurface:  fdcRenderGenericErrorSurface,
        fdcGetFooterEl:            fdcGetFooterEl,
        fdcGetSessionId:           fdcGetSessionId,
        fdcSetFooterHtml:          fdcSetFooterHtml,
        fdcRenderRevertButtonHtml: fdcRenderRevertButtonHtml,
        fdcRenderConfirmHtml:      fdcRenderConfirmHtml,
        fdcDispatchResponse:       fdcDispatchResponse,
        fdcCountAdditionsFromDom:  fdcCountAdditionsFromDom,
        fdcBuildCardPreviewPayload: fdcBuildCardPreviewPayload,
        fdcResolveConsumer: fdcResolveConsumer,
    };
}
