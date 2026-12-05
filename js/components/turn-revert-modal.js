/**
 * turn-revert-modal.js -- the handler behind the kebab's "Revert this change".
 *
 * WHY THIS MODULE EXISTS (2026-07-26, LA-hit bug)
 * ----------------------------------------------
 * kebab-menu.js has called `window.openRevertModalForTurn(turn)` since C4a
 * (2026-05-20) behind a `typeof === 'function'` guard, and nothing in the tree
 * ever assigned that global. The C4a CQ flagged it as carry-forward #5 and
 * routed the wiring to C6/C7; C7 designed the function
 * (docs/superpowers/plans/2026-05-17-sprint12.7-phase2-chat.md:2372) but it
 * never landed. So even once the menu item became reachable again (see
 * turn-revert-scope.js), the click would have silently done nothing -- the same
 * class as the HOTFIX-theta dead `window.forkFromMessage`.
 *
 * WHICH REVERT PATH THIS DRIVES, AND WHY IT IS THE REAL ONE
 * ---------------------------------------------------------
 * Six revert paths exist in the frontend. Only one is a live PER-FILE revert:
 * the in-card Revert button, which folds into
 * `FileDiffCardRenderer.applyRevertAction(card, 'commit')` -> POST
 * /api/engine-rebuild/revert/last. This module drives exactly that call, once
 * per revertable card in the turn, after ONE turn-level confirmation.
 *
 * It is the real one because:
 *   - it is the only per-file revert with a live transport;
 *   - it is the same action the user already sees inside each card, so the
 *     turn-level item is an aggregation of an existing affordance, not a
 *     second opinion about what "revert" means;
 *   - driving it inherits its protections for free: the stale guard, the
 *     out-of-band hash check, and the per-card terminal surfaces (reverted /
 *     blocked / file-missing / error) that render in place.
 *
 * The alternative -- `revertService.previewCardRevert(opId)` -- is DEAD: it
 * routes through `_previewAndExecute`, which constructs `RevertPreviewModal`,
 * an identifier bound nowhere (revert_service.js imports only openActionRevert;
 * no module assigns window.RevertPreviewModal). It has zero callers. Routing
 * through it would have replaced a silent no-op with a ReferenceError.
 *
 * WHAT THIS MODULE DELIBERATELY DOES NOT DO
 * -----------------------------------------
 * No fetch. No endpoint literal. No new service method. On a data-loss surface,
 * a third parallel revert implementation is the defect, not the feature.
 *
 * SCOPE vs OG REVERT: this reverts FILES ONLY and leaves the conversation
 * intact. "REVERT CHAT AND FILES" (og_revert -> revertService.previewRewind)
 * is the one that also truncates history. Both sit in the same menu; the modal
 * declaration states the difference so the choice is made on the surface.
 */

'use strict';

import { openActionRevert } from './revert-modal-consumer.js';

const ACTION = 'Revert Turn';

const CANNOT_UNDO_TEXT =
    'Restored file contents cannot be recovered. Files changed outside this chat since the '
    + 'edit are left untouched.';

function _scope() {
    return (typeof window !== 'undefined' && window.TurnRevertScope) || null;
}

function _renderer() {
    return (typeof window !== 'undefined' && window.FileDiffCardRenderer) || null;
}

function _toast(message, tone) {
    if (typeof window !== 'undefined' && typeof window.showToast === 'function') {
        window.showToast(message, tone);
    }
}

// One preview row per card, in the shape buildFileListSlot renders (spec
// section 5.6 collation contract: net_action is 'delete' or 'restore').
//
// TWO THINGS THIS MAPPING MUST GET RIGHT, both caught in live verification:
//
// 1. net_action is ALWAYS 'restore' for this transport. /revert/last never
//    unlinks -- for an AI-created file it atomically writes the recorded
//    pre_content, which is the empty string, so the file is EMPTIED and left in
//    place (engine_rebuild_revert_core.py, the _atomic_replace path; verified
//    on disk: a 48-byte created file came back as 0 bytes, not removed).
//    Labelling that row "delete" would have the confirmation promise an
//    outcome the server does not perform. The create case is called out in the
//    warning text instead, where it can say what actually happens.
//
// 2. The stats are flipped to REVERT direction. fdcBuildCardPreviewPayload
//    counts the FORWARD edit (a 2-line create is +2/-0), but this row renders
//    the effect of the REVERT -- which removes those 2 lines. Passing the
//    forward stats through rendered an EMPTY stat cell, so the user saw a bare
//    filename and no indication of what confirming would do.
function _rowFor(card) {
    const renderer = _renderer();
    const path = (card && typeof card.getAttribute === 'function')
        ? (card.getAttribute('data-fdc-path') || '(unknown file)')
        : '(unknown file)';
    let forward = { added: 0, removed: 0 };
    if (renderer && typeof renderer.fdcBuildCardPreviewPayload === 'function') {
        try {
            const payload = renderer.fdcBuildCardPreviewPayload(card);
            if (payload && payload.diff_stats) forward = payload.diff_stats;
        } catch (_) { /* stats are decoration; the path is the load-bearing field */ }
    }
    const fAdded = Number.isFinite(forward.added) ? forward.added : 0;
    const fRemoved = Number.isFinite(forward.removed) ? forward.removed : 0;
    return {
        path: path,
        net_action: 'restore',
        // Undoing the forward edit removes what it added and restores what it removed.
        diff_stats: { added: fRemoved, removed: fAdded },
    };
}

// Reverting a file this response CREATED leaves an empty file behind rather
// than removing it (see _rowFor note 1). Say so, and only when it applies --
// a blanket warning on every revert would be noise the user learns to skip.
function _cannotUndoTextFor(cards) {
    const hasCreate = cards.some(function (c) {
        return c && typeof c.getAttribute === 'function'
            && c.getAttribute('data-fdc-operation') === 'create';
    });
    return hasCreate
        ? CANNOT_UNDO_TEXT + ' A file this response created is emptied, not removed from disk.'
        : CANNOT_UNDO_TEXT;
}

// A card whose root carries data-fdc-state="reverted" completed successfully;
// every other terminal state (block / file-missing / error) left its own
// surface rendered inside the card, which is where the user reads the detail.
function _revertedOk(card) {
    return !!(card && typeof card.getAttribute === 'function'
        && card.getAttribute('data-fdc-state') === 'reverted');
}

/**
 * Open the per-turn file-revert confirmation for one assistant turn.
 *
 * @param {HTMLElement} turn - the .chat-turn host the kebab was opened on.
 * @returns {Promise<{outcome: 'confirmed'|'cancelled'|'noop', reverted?: number, total?: number}>}
 */
export function openRevertModalForTurn(turn) {
    const scope = _scope();
    const renderer = _renderer();

    if (!scope || !renderer || typeof renderer.applyRevertAction !== 'function') {
        // Fail loudly rather than opening a modal whose Confirm cannot act --
        // a confirmation the app cannot honor is worse than no affordance.
        _toast('Revert is unavailable: the file-diff renderer did not load.', 'error');
        return Promise.resolve({ outcome: 'noop' });
    }

    const cards = scope.revertableCardsIn(turn);
    if (cards.length === 0) {
        // Reachable when the DOM changes between menu build and click (a
        // sibling revert landing, a poll re-render staling a card).
        _toast('Nothing left to revert in this response.', 'info');
        return Promise.resolve({ outcome: 'noop' });
    }

    return new Promise(function (resolve) {
        const handle = openActionRevert({
            action: ACTION,
            payload: {
                affected_files: cards.map(_rowFor),
                cannotUndoText: _cannotUndoTextFor(cards),
            },
            onConfirm: function () { _run(); },
            onCancel: function () {
                handle.close();
                resolve({ outcome: 'cancelled' });
            },
        });

        async function _run() {
            handle.setExecuting();
            // Sequential, not parallel: two cards can name the same path, and
            // the transport pops the latest EditLog record per (session, path).
            // Overlapping them would race two pops against one stack.
            for (let i = 0; i < cards.length; i += 1) {
                try {
                    await renderer.applyRevertAction(cards[i], 'commit');
                } catch (_) {
                    // applyRevertAction renders its own failure surface in the
                    // card; one file failing must not abandon the rest.
                }
            }
            handle.close();

            const reverted = cards.filter(_revertedOk).length;
            const total = cards.length;
            if (reverted === total) {
                _toast('Reverted ' + total + (total === 1 ? ' file.' : ' files.'), 'success');
            } else {
                // Never round up: the per-card surfaces carry the reason, and
                // the count the user is told must match what is on disk.
                _toast(
                    'Reverted ' + reverted + ' of ' + total + ' files. See the cards for what was kept.',
                    'error'
                );
            }
            resolve({ outcome: 'confirmed', reverted: reverted, total: total });
        }
    });
}

// Published for kebab-menu.js, which is a classic script and reads the global.
if (typeof window !== 'undefined') {
    window.openRevertModalForTurn = openRevertModalForTurn;
}
