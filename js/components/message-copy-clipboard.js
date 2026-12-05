// js/components/message-copy-clipboard.js
//
// MessageCopyClipboard -- pill-language Copy trigger for chat messages.
// Replaces the legacy `<span onclick="copyMessage(...)">` inline buttons in
// js/features/history-poller.js + js/components/poll-history.js. Attaches
// to BOTH .user-msg and .ai-msg hosts via the generalized affordance
// observer in js/components/message-affordances.js (Sprint 12.5 Slice 2D).
//
// The component pattern follows the historic chat-message affordance trio
// (Sprint 12.5-era pills) that has been progressively retired through
// Sprint 12.7 Phase 2 (MessageEditPencil retired at C3b; MessageActionMenu
// retired at C4b). MCC and MessageRegenerateTrigger are the surviving members.
// The .css sibling owns the visual contract (host hover-reveal, absolute
// positioning at right: 4.25rem). This file owns structure + behavior.
//
// Section 6.4 binding data-testid:
//   data-testid="message-copy-trigger"
//
// Section 5.9 + 5.9.b binding (Sync-Completion Glyph): on click, write to
// the clipboard and surface success-state feedback (CHECKMARK_SVG glyph
// swap + past-tense "Message copied" aria-live announcement) for 1000ms;
// on missing clipboard API or thrown writeText, surface error-state
// feedback (ERROR_SVG glyph swap + "Copy failed" aria-live announcement).
// MCC is the SYNC arm of section 5.9.b -- the action IS DONE at swap time.
// The success window is idempotent -- re-clicks during it are no-ops.
//
// Sprint 12.5 Slice 2A. Authored under ADR-004 (Premium Aesthetic Standard)
// + ADR-006 (Multi-Agent Symmetry). Sprint 12.5 Slice 2D-1 polish pass adds
// section 5.9 retroactive feedback + box-shadow transition + keydown-handler
// removal (native button activation is browser-guaranteed).

'use strict';

const ROOT_CLASS = 'mcc-trigger';
const HOST_CLASS = 'mcc-host';
const ARIA_LIVE_ID = 'mcc-aria-live';
const SUCCESS_REVERT_MS = 1000;

let _instanceCounter = 0;

// Clipboard glyph SVG (inline; no external asset dependency). Rendered at
// currentColor so the trigger inherits text tint from its host.
const CLIPBOARD_SVG =
    '<svg viewBox="0 0 16 16" fill="currentColor" aria-hidden="true" focusable="false">' +
    '<path d="M5 1.5h6a1 1 0 0 1 1 1V3h1.5a1.5 1.5 0 0 1 1.5 1.5v9.5a1.5 1.5 0 0 1-1.5 1.5h-9A1.5 1.5 0 0 1 3 14V4.5A1.5 1.5 0 0 1 4.5 3H6V2.5a1 1 0 0 1-1-1zm1 1V3h4V2.5H6zM4.5 4a.5.5 0 0 0-.5.5V14a.5.5 0 0 0 .5.5h9a.5.5 0 0 0 .5-.5V4.5a.5.5 0 0 0-.5-.5H12V5a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V4H4.5z"/>' +
    '</svg>';

// Checkmark glyph (sync-completion success state, section 5.9.b).
const CHECKMARK_SVG =
    '<svg viewBox="0 0 16 16" fill="currentColor" aria-hidden="true" focusable="false">' +
    '<path d="M13.78 4.22a.75.75 0 0 1 0 1.06l-7.25 7.25a.75.75 0 0 1-1.06 0L2.22 9.28a.75.75 0 0 1 1.06-1.06L6 10.94l6.72-6.72a.75.75 0 0 1 1.06 0z"/>' +
    '</svg>';

// Error glyph (failure state, section 5.9).
const ERROR_SVG =
    '<svg viewBox="0 0 16 16" fill="currentColor" aria-hidden="true" focusable="false">' +
    '<path d="M8 1a7 7 0 1 0 0 14A7 7 0 0 0 8 1zm0 12.5A5.5 5.5 0 1 1 8 2.5a5.5 5.5 0 0 1 0 11zM7.25 4.5a.75.75 0 0 1 1.5 0V8a.75.75 0 0 1-1.5 0V4.5zM8 11.5a1 1 0 1 1 0-2 1 1 0 0 1 0 2z"/>' +
    '</svg>';

// Section 5.9-c (copy fidelity, LA-reported 2026-07-05): plain .msg-body
// .textContent trusts whatever happens to be visible in the rendered DOM.
// Two reference-chip classes carry a canonical value in a data-* attribute
// that can diverge from -- or in the future be redesigned away from -- the
// visible label:
//   - .at-mention-link / .at-mention (js/core/utils.js wrapAtMentions,
//     js/components/at-autocomplete.js selectFile) -- data-file holds the
//     bare filename; the visible label is "@" + filename TODAY, but nothing
//     enforces that stays true through a future chip redesign.
//   - .file-ref (js/ui/file-references.js detectFileReferences) -- AI
//     markdown backtick file references. data-filepath holds the FULL
//     normalized path; the visible label is TRUNCATED for deep paths via
//     _truncateDisplay (e.g. ".../nested/file.js"), so plain textContent
//     already silently drops the leading path segments today.
// Reconstructing from the stable data-* attribute contract (rather than
// walking whatever text happens to be visible) makes copy immune to either
// gap, for both .user-msg and .ai-msg hosts (MCC is host-class-agnostic --
// see the symmetry guard in Group 3 of the test suite). Falls back to a
// generic recursive textContent walk for every other element (widgets,
// markdown, tool cards, etc.), so unrelated rich content is unaffected.
function _extractMessageText(root, inPre) {
    if (!root || !root.childNodes) {
        // Defensive fallback for a node shape without a real childNodes
        // list (e.g. a minimal test double that only stubs textContent).
        return (root && root.textContent) || '';
    }
    let out = '';
    const nodes = root.childNodes;
    for (let i = 0; i < nodes.length; i += 1) {
        const node = nodes[i];
        if (node.nodeType === Node.TEXT_NODE) {
            const t = node.textContent || '';
            // Markup-indentation guard (parity with hover-tray.js, LA-reported
            // 2026-07-24): a PURE-whitespace text node containing a newline is
            // template/wrapper indentation, not content -- except inside
            // <pre>, where whitespace-only nodes between syntax-highlight
            // spans are genuine code formatting.
            if (!inPre && /\n/.test(t) && !/\S/.test(t)) continue;
            out += t;
        } else if (node.nodeName === 'BR') {
            // Section 5.9-c: <br> contributes nothing to .textContent, so a
            // plain textContent walk silently runs adjacent lines together
            // (e.g. "line one" + "<br>" + "line two" -> "line oneline two").
            // Reproducing the message "as the user typed it" requires the
            // line break back.
            out += '\n';
        } else if (node.getAttribute && node.getAttribute('data-copy-exclude') !== null) {
            // UI chrome opted out of copy (parity with hover-tray.js -- e.g.
            // the user-bubble expand affordance). Skipped wholesale.
        } else if (node.getAttribute && node.getAttribute('data-file')) {
            out += '@' + node.getAttribute('data-file');
        } else if (node.classList && node.classList.contains('file-ref')) {
            const filepath = node.getAttribute('data-filepath') || '';
            const line = node.getAttribute('data-line');
            out += line ? (filepath + ':' + line) : filepath;
        } else if (node.nodeType === 1) {
            out += _extractMessageText(node, inPre || node.nodeName === 'PRE');
        }
    }
    return out;
}

export class MessageCopyClipboard {
    static attach(hostElement, opts) {
        const inst = new MessageCopyClipboard(hostElement, opts || {});
        inst._mount();
        return inst;
    }

    constructor(hostElement, { messageIndex } = {}) {
        if (!hostElement) {
            throw new Error('MessageCopyClipboard: hostElement is required.');
        }
        this._host = hostElement;
        this._messageIndex = typeof messageIndex === 'number' ? messageIndex : -1;
        this._instanceId = ++_instanceCounter;
        this._trigger = null;
        this._detached = false;
        this._isShowingSuccess = false;  // section 5.9 success-state tracking
        this._onTriggerClick = this._onTriggerClick.bind(this);
    }

    detach() {
        if (this._detached) return;
        this._detached = true;
        if (this._trigger) {
            this._trigger.removeEventListener('click', this._onTriggerClick);
            if (this._trigger.parentNode) {
                this._trigger.parentNode.removeChild(this._trigger);
            }
            this._trigger = null;
        }
        if (this._host && this._host.classList) {
            this._host.classList.remove(HOST_CLASS);
        }
    }

    _mount() {
        const trigger = document.createElement('button');
        trigger.setAttribute('type', 'button');
        trigger.setAttribute('data-testid', 'message-copy-trigger');
        trigger.setAttribute('aria-label', 'Copy message');
        trigger.setAttribute('title', 'Copy message');
        trigger.className = ROOT_CLASS;
        trigger.innerHTML = CLIPBOARD_SVG;
        trigger.addEventListener('click', this._onTriggerClick);

        this._host.appendChild(trigger);
        this._trigger = trigger;
        this._host.classList.add(HOST_CLASS);
    }

    _onTriggerClick(event) {
        if (event && typeof event.preventDefault === 'function') event.preventDefault();
        if (event && typeof event.stopPropagation === 'function') event.stopPropagation();
        if (this._isShowingSuccess) return;  // idempotence per section 5.9
        this._performCopy();
    }

    _performCopy() {
        const body = this._host.querySelector('.msg-body');
        // trim(): edge whitespace on a whole-message copy is wrapper artifact
        // (parity with the hover-tray call site).
        const text = body ? _extractMessageText(body).trim() : '';
        if (!navigator.clipboard || typeof navigator.clipboard.writeText !== 'function') {
            // The user MUST learn the action did not complete (section 5.9).
            this._showError();
            return;
        }
        navigator.clipboard.writeText(text)
            .then(() => this._showSuccess())
            .catch(() => this._showError());
    }

    _showSuccess() {
        if (!this._trigger) return;
        this._isShowingSuccess = true;
        this._trigger.innerHTML = CHECKMARK_SVG;
        // Past-tense announcement -- sync-completion arm of section 5.9.b.
        this._announce('Message copied');
        setTimeout(() => {
            if (this._detached || !this._trigger) return;
            this._trigger.innerHTML = CLIPBOARD_SVG;
            this._isShowingSuccess = false;
        }, SUCCESS_REVERT_MS);
    }

    _showError() {
        if (!this._trigger) return;
        this._trigger.innerHTML = ERROR_SVG;
        this._announce('Copy failed');
        setTimeout(() => {
            if (this._detached || !this._trigger) return;
            this._trigger.innerHTML = CLIPBOARD_SVG;
        }, SUCCESS_REVERT_MS);
    }

    _announce(text) {
        // Lazily create a globally shared aria-live region. The contract
        // (section 5.9 a11y) is that an aria-live="polite" surface receives
        // the announcement text. Using a single shared region matches the
        // single-trigger-active-at-a-time UX (a user does not click two
        // copy buttons concurrently).
        let live = document.getElementById(ARIA_LIVE_ID);
        if (!live) {
            live = document.createElement('div');
            live.id = ARIA_LIVE_ID;
            live.setAttribute('aria-live', 'polite');
            live.setAttribute('aria-atomic', 'true');
            // Visually hidden via the standard sr-only clip pattern. No
            // external CSS dependency -- the styles are inlined so the
            // a11y contract holds even if a stylesheet fails to load.
            live.style.cssText =
                'position:absolute;width:1px;height:1px;overflow:hidden;' +
                'clip:rect(0 0 0 0);white-space:nowrap;border:0;padding:0;margin:-1px;';
            document.body.appendChild(live);
        }
        live.textContent = text;
    }
}

export const MCC_TRIGGER_CLASS = ROOT_CLASS;
export const MCC_HOST_CLASS = HOST_CLASS;
