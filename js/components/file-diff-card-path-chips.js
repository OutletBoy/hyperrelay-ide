/**
 * file-diff-card-path-chips.js
 *
 * Q1 path-chip activation handlers and document-level click delegation
 * extracted from file-diff-card.js (Sprint 12 Wave 3 Task 3-1 S9 decomposition).
 *
 * Exports (named + window registration):
 *   fdcFindChipFromTarget(target, marker)
 *   fdcOpenPathInEditor(path)
 *   handleFdcPathChipActivation(evt)
 *   fdcInstallPathChipDelegation()
 *   fdcInstallClickDelegation()
 *
 * Production load order: this file must be loaded BEFORE file-diff-card.js.
 * The main module imports these names at the top of its import block.
 * In the eval-based test harness, the test loader evals this file first,
 * then transforms file-diff-card.js's import statement to read from
 * global.__fdcPathChips (parallel to the revert-preview-modal pattern).
 *
 * Dependencies: none external. fdcInstallClickDelegation references
 * applyRevertAction which lives in the main file-diff-card.js; in
 * production this is resolved via the window.FileDiffCardRenderer global.
 * In the test harness, applyRevertAction is available in the eval scope
 * because file-diff-card.js is evaled after this sibling.
 */


// ============================================================================
// Q1 -- Header path-cell click + keyboard activation
//
// `handleFdcPathChipActivation(evt)` is the chip-activation routine for the
// file-diff-card header path cell. It mirrors the tool-result-card chip
// handler: walk up to the marked element, on click route through to the
// shared `openPathInEditor` helper exposed by ToolResultCardRenderer, on
// Enter / Space do the same with preventDefault, on any other key do
// nothing. The walk-up is necessary because the header glyph + path span
// are descendants of the cell -- the user may click on the icon, not the
// cell directly.
//
// `fdcInstallPathChipDelegation()` installs document-level click + keydown
// listeners with a global re-entry guard so re-evaluation under hot-reload
// or test harnesses does not double-bind. The shared `openPathInEditor`
// helper is consumed via window.ToolResultCardRenderer to avoid duplicating
// the defensive scaffolding; if that surface is absent (TRC not loaded),
// the handler degrades to a console warn and does not throw.
// ============================================================================

function fdcFindChipFromTarget(target, marker) {
    let node = target;
    while (node && typeof node === 'object') {
        if (typeof node.hasAttribute === 'function' && node.hasAttribute(marker)) {
            return node;
        }
        if (typeof node.getAttribute === 'function' && node.getAttribute(marker) !== null) {
            return node;
        }
        node = node.parentNode || null;
    }
    return null;
}

function fdcOpenPathInEditor(path, chip) {
    // Prefer the shared helper exposed by tool-result-card.js (single source
    // of truth for the defensive open-file behavior). Fall back to a local
    // console warn so a load-order race or isolated test context still gets
    // a clean diagnostic instead of a silent failure. clickopen: the chip
    // goes along, so the edit opens as a diff of its change.
    if (typeof path !== 'string' || path.length === 0) return;
    if (typeof window !== 'undefined'
        && window.ToolResultCardRenderer
        && typeof window.ToolResultCardRenderer.openPathInEditor === 'function') {
        window.ToolResultCardRenderer.openPathInEditor(path, chip);
        return;
    }
    if (typeof window !== 'undefined' && typeof window.openFileInEditor === 'function') {
        try {
            window.openFileInEditor(path);
        } catch (err) {
            if (typeof console !== 'undefined' && console.warn) {
                console.warn('[Q1] openFileInEditor threw for path:', path, err);
            }
        }
        return;
    }
    if (typeof console !== 'undefined' && console.warn) {
        console.warn('[Q1] window.openFileInEditor unavailable; cannot open:', path);
    }
}

function handleFdcPathChipActivation(evt) {
    if (!evt || !evt.target) return;
    const chip = fdcFindChipFromTarget(evt.target, 'data-fdc-path-chip');
    if (!chip) return;
    if (evt.type === 'keydown') {
        const key = evt.key;
        if (key !== 'Enter' && key !== ' ' && key !== 'Spacebar') return;
        if (typeof evt.preventDefault === 'function') evt.preventDefault();
    }
    const path = chip.getAttribute('data-fdc-path');
    fdcOpenPathInEditor(path, chip);
}

function fdcInstallPathChipDelegation() {
    if (typeof document === 'undefined' || typeof document.addEventListener !== 'function') {
        return;
    }
    if (typeof window === 'undefined') return;
    if (window.__fdcPathChipDelegationInstalled === true) return;
    window.__fdcPathChipDelegationInstalled = true;
    document.addEventListener('click', handleFdcPathChipActivation);
    document.addEventListener('keydown', handleFdcPathChipActivation);
}


// ============================================================================
// Document-level click delegation
//
// Production callers do not need to wire per-card listeners: a single
// document-level click handler routes data-fdc-action targets through
// applyRevertAction. The handler is idempotent (the global guard prevents
// double-installation if this module is re-evaluated, e.g. in dev hot-reload).
// ============================================================================

function fdcInstallClickDelegation() {
    if (typeof document === 'undefined' || typeof document.addEventListener !== 'function') {
        return;
    }
    if (typeof window === 'undefined') return;
    if (window.__fdcRevertDelegationInstalled === true) return;
    window.__fdcRevertDelegationInstalled = true;

    document.addEventListener('click', function (evt) {
        const target = evt && evt.target;
        if (!target || typeof target.getAttribute !== 'function') return;
        // Walk up to the nearest element carrying data-fdc-action.
        let node = target;
        let action = null;
        while (node && typeof node.getAttribute === 'function') {
            action = node.getAttribute('data-fdc-action');
            if (action) break;
            node = node.parentNode || null;
        }
        if (!action) return;
        // Find the enclosing card root.
        let root = node;
        while (root && typeof root.getAttribute === 'function') {
            const cls = root.className || '';
            if (typeof cls === 'string' && cls.indexOf('file-diff-card') !== -1) break;
            root = root.parentNode || null;
        }
        if (!root) return;
        // Hotfix-10 stale-card guard (production click path).
        //
        // applyRevertAction also short-circuits on data-fdc-stale="true"
        // for show-confirm + commit, but checking here as well prevents
        // even the cancel / dismiss / retry actions from re-entering a
        // stale card's footer state machine via a stray click. The CSS
        // sets pointer-events: none on the disabled button so this branch
        // is rare in practice -- defense in depth for accessibility paths.
        if (root.getAttribute && root.getAttribute('data-fdc-stale') === 'true') {
            if (action === 'revert-init' || action === 'revert-commit') return;
        }
        // Sprint 12 Wave 2 Task 2-6: revert-init opens the shared Variant 4
        // RevertPreviewModal in place of the prior inline confirm surface.
        // The other actions remain wired to their inline state-machine
        // verbs because they target either the inline confirm fallback
        // path (revert-cancel / revert-commit when the modal is unavailable)
        // or the kind-specific terminal surfaces rendered in the footer
        // slot (revert-dismiss-block / revert-retry).
        // applyRevertAction is exposed on window.FileDiffCardRenderer (set
        // by file-diff-card.js after it loads); in the eval-harness it is
        // in scope directly from the parent eval.
        const _applyRevertAction = (typeof applyRevertAction === 'function')
            ? applyRevertAction
            : (typeof window !== 'undefined'
                && window.FileDiffCardRenderer
                && typeof window.FileDiffCardRenderer.applyRevertAction === 'function'
                ? window.FileDiffCardRenderer.applyRevertAction
                : null);
        if (!_applyRevertAction) return;
        if (action === 'revert-init') _applyRevertAction(root, 'show-preview-modal');
        else if (action === 'revert-cancel') _applyRevertAction(root, 'cancel');
        else if (action === 'revert-commit') _applyRevertAction(root, 'commit');
        else if (action === 'revert-dismiss-block') _applyRevertAction(root, 'dismiss-block');
        else if (action === 'revert-retry') _applyRevertAction(root, 'retry');
    });
}


// ============================================================================
// Module surface
// ============================================================================

export {
    fdcFindChipFromTarget,
    fdcOpenPathInEditor,
    handleFdcPathChipActivation,
    fdcInstallPathChipDelegation,
    fdcInstallClickDelegation,
};

if (typeof window !== 'undefined') {
    window.FileDiffCardPathChips = {
        fdcFindChipFromTarget:       fdcFindChipFromTarget,
        fdcOpenPathInEditor:         fdcOpenPathInEditor,
        handleFdcPathChipActivation: handleFdcPathChipActivation,
        fdcInstallPathChipDelegation: fdcInstallPathChipDelegation,
        fdcInstallClickDelegation:   fdcInstallClickDelegation,
    };
}
