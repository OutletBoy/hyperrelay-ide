// js/components/og-revert-pill.js
//
// Static in-chat marker that follows a successful OG Revert. The pill
// renders directly after the rewind anchor message and carries the
// label "Reverted - N files" plus an optional timestamp tooltip. It is
// intentionally non-interactive: no click handler, no cursor:pointer,
// no hover transform. Spec section 5.1 governs the placement and content;
// spec section 5.4 governs the visual treatment (counter-clockwise arrow
// glyph, muted rose tone, font one step smaller than message text).
//
// Mount API:
//   const handle = OGRevertPill.mount(anchorElement, {
//       revertedCount,   // file count rendered in the label
//       keptCount,       // S6c (AC6): drifted/binary files KEPT by the revert;
//                        // when > 0 the label appends the reason-NEUTRAL
//                        // "kept M -- left unchanged" fragment. 0/absent keeps
//                        // the pre-S6c label byte-identical (no-drift path).
//       timestamp,       // ISO-8601 timestamp surfaced via title + aria-label
//       ariaLabel,       // optional override of the assembled aria-label
//   });
//   ...
//   handle.detach();     // remove the pill from the DOM
//
// The mount inserts the pill as the next sibling of the anchor so the
// chronological position in the chat scroll matches "directly below the
// anchor" per spec section 5.1. If the anchor has no parent (detached
// node), the pill appends as a child of the anchor as a defensive
// fallback so callers can still observe the rendered output in test
// harnesses that mount fragments outside the live document.
//
// Sprint 12.6 Slice 8.

'use strict';

const PILL_CLASS = 'og-revert-pill';
const PILL_TESTID = 'og-revert-pill-static';

// Inline counter-clockwise arrow glyph. Matches the iconography family
// established in message-affordances.js OGREVERT_GLYPH_SVG so the
// destructive-revert visual contract is single-sourced. Authored inline
// to keep this module free of external asset dependencies and ASCII-safe
// in the source file (no non-cp1252 characters).
const PILL_GLYPH_SVG =
    '<svg viewBox="0 0 16 16" fill="currentColor" aria-hidden="true" focusable="false">' +
    '<path d="M2.5 8a5.5 5.5 0 0 1 9.9-3.3l1-1.4a.5.5 0 0 1 .9.3v3.6a.5.5 0 0 1-.5.5h-3.6a.5.5 0 0 1-.4-.8l1.1-1.4a4 4 0 1 0 .7 4.6.75.75 0 0 1 1.3.7A5.5 5.5 0 0 1 2.5 8Z"/>' +
    '</svg>';

function _composeLabel(count, keptCount) {
    const safeCount = Number.isFinite(count) ? count : 0;
    const noun = safeCount === 1 ? 'file' : 'files';
    // Hyphen separator chosen over the spec's middle-dot example for cp1252
    // terminal friendliness (matches the revert-preview-payloads.js precedent
    // of substituting ASCII separators for the visual intent of a dot).
    let label = 'Reverted - ' + safeCount + ' ' + noun;
    // Track-3 S6c (AC6): when the revert kept drifted/binary files, append the
    // reason-NEUTRAL "kept M -- left unchanged" fragment so the user SEES what
    // was preserved. NEUTRAL by necessity -- the execute `skipped_drifted` wire
    // is reason-blind (spec section 4), so the pill must NOT claim a per-cause
    // reason ("you edited this" is preview-only). keptCount 0/absent keeps the
    // label byte-identical to the pre-S6c no-drift label (no-regression).
    const safeKept = Number.isFinite(keptCount) ? keptCount : 0;
    if (safeKept > 0) {
        label += ', kept ' + safeKept + ' -- left unchanged';
    }
    return label;
}

function _composeAriaLabel(label, timestamp) {
    if (typeof timestamp === 'string' && timestamp.length > 0) {
        return label + ' at ' + timestamp;
    }
    return label;
}

/**
 * Static OG Revert pill component (Sprint 12.6 Slice 8 / spec section 5.1).
 *
 * Public surface: a single static factory method {@link OGRevertPill.mount}.
 * Instances are not exposed because the pill carries no per-instance state
 * beyond the rendered DOM node; consumers retain the returned handle to
 * detach when the chat re-renders.
 */
export class OGRevertPill {
    /**
     * Render the pill adjacent to an anchor message DOM node.
     *
     * @param {HTMLElement} anchorElement -- the rewind-anchor host node.
     * @param {Object}      opts
     * @param {number}      opts.revertedCount -- file count for the label.
     * @param {number}      [opts.keptCount]   -- drifted/binary files kept by
     *   the revert (S6c / AC6). > 0 appends the reason-NEUTRAL
     *   "kept M -- left unchanged" fragment; 0/absent keeps the pre-S6c label.
     * @param {string}      [opts.timestamp]   -- ISO-8601 revert timestamp.
     * @param {string}      [opts.ariaLabel]   -- override for assembled label.
     * @returns {{ detach: Function, element: HTMLElement } | null}
     *   ``null`` when the host environment cannot mount (no document or no
     *   anchorElement). Callers should treat null as a soft no-op and
     *   continue without a pill rather than treating it as an error.
     */
    static mount(anchorElement, opts) {
        if (!anchorElement || typeof document === 'undefined') return null;
        const safeOpts = opts || {};
        const count = Number.isFinite(safeOpts.revertedCount)
            ? safeOpts.revertedCount
            : 0;
        const keptCount = Number.isFinite(safeOpts.keptCount)
            ? safeOpts.keptCount
            : 0;
        const ts = (typeof safeOpts.timestamp === 'string') ? safeOpts.timestamp : '';

        const label = _composeLabel(count, keptCount);
        const aria = (typeof safeOpts.ariaLabel === 'string' && safeOpts.ariaLabel.length > 0)
            ? safeOpts.ariaLabel
            : _composeAriaLabel(label, ts);

        const pill = document.createElement('div');
        pill.className = PILL_CLASS;
        pill.setAttribute('role', 'status');
        pill.setAttribute('aria-live', 'polite');
        pill.setAttribute('aria-label', aria);
        pill.setAttribute('data-testid', PILL_TESTID);
        if (ts) {
            pill.setAttribute('data-timestamp', ts);
            pill.setAttribute('title', 'Reverted at ' + ts);
        }
        pill.setAttribute('data-reverted-count', String(count));
        pill.setAttribute('data-kept-count', String(keptCount));

        const iconSpan = document.createElement('span');
        iconSpan.className = 'og-revert-pill-icon';
        iconSpan.setAttribute('aria-hidden', 'true');
        iconSpan.innerHTML = PILL_GLYPH_SVG;
        pill.appendChild(iconSpan);

        const textSpan = document.createElement('span');
        textSpan.className = 'og-revert-pill-text';
        textSpan.textContent = label;
        pill.appendChild(textSpan);

        const parent = anchorElement.parentNode;
        if (parent && typeof parent.insertBefore === 'function') {
            parent.insertBefore(pill, anchorElement.nextSibling);
        } else {
            // Fallback for detached anchors (test fragments): nest the pill
            // inside the anchor so the test harness can still locate it.
            anchorElement.appendChild(pill);
        }

        return {
            element: pill,
            detach: function detach() {
                if (pill.parentNode) {
                    pill.parentNode.removeChild(pill);
                }
            },
        };
    }
}

export const OG_REVERT_PILL_CLASS = PILL_CLASS;
export const OG_REVERT_PILL_TESTID = PILL_TESTID;

if (typeof window !== 'undefined') {
    window.OGRevertPill = OGRevertPill;
}
