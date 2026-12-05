// js/components/fork-rewind-warning-pill.js
//
// Static, unclickable warning pill that renders in the ORIGINAL chat at
// the anchor message after a successful Fork+Rewind. Spec section 5.3
// governs the contract:
//
//   - Label: "Code globally reverted by Fork" (counter-clockwise arrow
//     glyph + text). The text identifies WHAT happened; the title tooltip
//     names WHICH fork(s) triggered the revert at this anchor.
//
//   - Unclickable by design. A single anchor can be Fork+Rewind'd many
//     times (FORK / FORK2 / FORK3 / ...), so a click target would imply
//     a 1-to-1 mapping that does not hold. The pill renders as a <div>
//     with no click handler, no cursor:pointer, no focus ring, no hover
//     transform. The hover tooltip surfaces the navigation information
//     instead.
//
//   - Visual weight LOWER than the OG Revert pill (which is rose /
//     destructive). The warning palette is amber / yellow -- the file
//     state changed beneath this conversation, but the conversation
//     itself was preserved (the fork carries the truncated branch).
//
// Persistence: the backend writes an ide_event row of type
// ``fork_and_rewind`` into the parent chat at transaction commit time.
// Slice 12b will wire chat-load reconstruction so the pill survives a
// reload; Slice 10 ships the in-memory mount for the same-session
// experience.
//
// Mount API:
//
//   const handle = ForkRewindWarningPill.mount(anchorElement, {
//       newChatName,   // string -- e.g. "My Chat FORK"
//       timestamp,     // ISO-8601 -- when the transaction landed
//       ariaLabel,     // optional override of the assembled aria-label
//   });
//   ...
//   handle.detach();   // remove the pill from the DOM
//
// Multi-fork extension (Slice 12b):
//
//   Subsequent Fork+Rewind at the same anchor will call mount() again.
//   The current implementation appends an independent pill per call;
//   spec section 5.3 envisions a single pill whose tooltip enumerates
//   every fork chronologically. The single-pill aggregation lands when
//   the persistence wiring reads the parent chat's ide_event row list.
//   For Slice 10 v1 the contract is single-mount-per-call; future
//   reconciliation handled in Slice 12b without breaking this API.
//
// Sprint 12.6 Slice 10.

'use strict';

const PILL_CLASS = 'fork-rewind-warning-pill';
const PILL_TESTID = 'fork-rewind-warning-pill';

// Counter-clockwise arrow glyph -- visual continuity with the OG Revert
// pill and the provenance pill (both authored in this sprint). The glyph
// is inline SVG so the source stays cp1252-safe (no `↶` character) and
// the component carries no external asset dependency.
const PILL_GLYPH_SVG =
    '<svg viewBox="0 0 16 16" fill="currentColor" aria-hidden="true" focusable="false">' +
    '<path d="M2.5 8a5.5 5.5 0 0 1 9.9-3.3l1-1.4a.5.5 0 0 1 .9.3v3.6a.5.5 0 0 1-.5.5h-3.6a.5.5 0 0 1-.4-.8l1.1-1.4a4 4 0 1 0 .7 4.6.75.75 0 0 1 1.3.7A5.5 5.5 0 0 1 2.5 8Z"/>' +
    '</svg>';

// Label text -- spec section 5.3 verbatim. The label identifies the
// EVENT class ("Code globally reverted") and the AGENT class ("by Fork")
// without referencing a specific fork instance; the tooltip carries the
// instance-level information so the label stays stable across the
// 1-to-many anchor->fork relationship.
const PILL_LABEL_TEXT = 'Code globally reverted by Fork';

function _composeTitle(newChatName, timestamp) {
    const safeName = (typeof newChatName === 'string' && newChatName.length > 0)
        ? newChatName
        : 'a new fork';
    if (typeof timestamp === 'string' && timestamp.length > 0) {
        return 'Forked into ' + safeName + ' at ' + timestamp;
    }
    return 'Forked into ' + safeName;
}

function _composeAriaLabel(newChatName) {
    const safeName = (typeof newChatName === 'string' && newChatName.length > 0)
        ? newChatName
        : 'a new fork';
    return PILL_LABEL_TEXT + '. Forked into ' + safeName + '.';
}

/**
 * Static Fork+Rewind original-chat warning pill (Sprint 12.6 Slice 10).
 *
 * Public surface: a single static factory method
 * {@link ForkRewindWarningPill.mount}. The pill carries no per-instance
 * state beyond the rendered DOM node; consumers retain the returned
 * handle to detach when the chat re-renders.
 */
export class ForkRewindWarningPill {
    /**
     * Render the pill adjacent to an anchor message DOM node in the
     * parent chat.
     *
     * @param {HTMLElement} anchorElement -- the anchor host node in the
     *   parent chat. The pill mounts as its next sibling (or, for
     *   detached anchors, as a child as a defensive fallback).
     * @param {Object} opts
     * @param {string} opts.newChatName   -- fork chat display name (no
     *   .json suffix); shown in the hover tooltip.
     * @param {string} [opts.timestamp]   -- ISO-8601 timestamp the fork
     *   transaction landed at; appended to the tooltip when supplied.
     * @param {string} [opts.ariaLabel]   -- override for assembled label.
     * @returns {{ detach: Function, element: HTMLElement } | null}
     *   ``null`` when the host environment cannot mount (no document or
     *   no anchorElement). Callers treat null as a soft no-op.
     */
    static mount(anchorElement, opts) {
        if (!anchorElement || typeof document === 'undefined') return null;
        const safeOpts = opts || {};
        const newChatName = (typeof safeOpts.newChatName === 'string')
            ? safeOpts.newChatName : '';
        const timestamp = (typeof safeOpts.timestamp === 'string')
            ? safeOpts.timestamp : '';
        const aria = (typeof safeOpts.ariaLabel === 'string' && safeOpts.ariaLabel.length > 0)
            ? safeOpts.ariaLabel
            : _composeAriaLabel(newChatName);

        // <div> not <button>: spec section 5.3 mandates unclickable. A
        // button element would expose role=button to assistive tech and
        // suggest interactivity that does not exist. Using div with
        // role=status keeps the pill informational at the AT layer too.
        const pill = document.createElement('div');
        pill.className = PILL_CLASS;
        pill.setAttribute('role', 'status');
        pill.setAttribute('aria-live', 'polite');
        pill.setAttribute('aria-label', aria);
        pill.setAttribute('data-testid', PILL_TESTID);
        if (newChatName) pill.setAttribute('data-new-chat-name', newChatName);
        if (timestamp) pill.setAttribute('data-timestamp', timestamp);
        pill.setAttribute('title', _composeTitle(newChatName, timestamp));

        const iconSpan = document.createElement('span');
        iconSpan.className = 'fork-rewind-warning-pill-icon';
        iconSpan.setAttribute('aria-hidden', 'true');
        iconSpan.innerHTML = PILL_GLYPH_SVG;
        pill.appendChild(iconSpan);

        const textSpan = document.createElement('span');
        textSpan.className = 'fork-rewind-warning-pill-text';
        textSpan.textContent = PILL_LABEL_TEXT;
        pill.appendChild(textSpan);

        const parent = anchorElement.parentNode;
        if (parent && typeof parent.insertBefore === 'function') {
            parent.insertBefore(pill, anchorElement.nextSibling);
        } else {
            // Detached anchor (test fragments): nest the pill inside the
            // anchor so test harnesses can still locate the mounted node.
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

export const FORK_REWIND_WARNING_PILL_CLASS = PILL_CLASS;
export const FORK_REWIND_WARNING_PILL_TESTID = PILL_TESTID;

// Browser-global shim mirrors the convention used by the existing
// Slice 8/9 pill components for non-module script contexts.
if (typeof window !== 'undefined') {
    window.ForkRewindWarningPill = ForkRewindWarningPill;
}
