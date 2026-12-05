// js/components/message-regenerate-trigger.js
//
// MessageRegenerateTrigger -- pill-language Regenerate trigger for AI
// messages. Replaces the legacy `<span onclick="window.regenerateMessage(...)">`
// in js/features/history-poller.js + js/components/poll-history.js.
//
// AI-only by caller convention; the affordance observer in
// js/components/message-affordances.js only attaches MRT to .ai-msg hosts.
// The component itself does not enforce host class -- it trusts the
// observer to route correctly.
//
// Section 6.4 binding data-testid:
//   data-testid="message-regenerate-trigger"
//
// Section 5.9 + 5.9.b binding (Async-Start Glyph): on click, dispatch
// window.regenerateMessage and surface in-progress feedback (glyph swap
// to pulse + present-progressive aria-live announcement) for 1000ms; on
// missing or thrown dispatch, surface error-state feedback (glyph swap
// to error glyph + aria-live failure announcement). MRT is the ASYNC-START
// arm of section 5.9.b -- the action HAS BEEN ACCEPTED but is not yet complete,
// so the glyph signals "in progress" rather than "done". The success
// window is idempotent -- re-clicks during it are no-ops.
//
// Sprint 12.5 Slice 2B. Authored under ADR-004 (Premium Aesthetic Standard)
// + ADR-006 (Multi-Agent Symmetry) + ADR-007 (UX Industry Parity).

'use strict';

const ROOT_CLASS = 'mrt-trigger';
const HOST_CLASS = 'mrt-host';
const ARIA_LIVE_ID = 'mrt-aria-live';
const SUCCESS_REVERT_MS = 1000;

let _instanceCounter = 0;

// Rotating arrows glyph (regenerate). Inline SVG, no external dependency.
const REGEN_SVG =
    '<svg viewBox="0 0 16 16" fill="currentColor" aria-hidden="true" focusable="false">' +
    '<path d="M8 3a5 5 0 0 0-4.546 2.914.5.5 0 0 1-.908-.418A6 6 0 0 1 14 7.5h1.5a.25.25 0 0 1 .183.42l-2.5 2.687a.25.25 0 0 1-.366 0l-2.5-2.687A.25.25 0 0 1 10.5 7.5H13A5 5 0 0 0 8 3zm0 10a5 5 0 0 0 4.546-2.914.5.5 0 0 1 .908.418A6 6 0 0 1 2 8.5H.5a.25.25 0 0 1-.183-.42l2.5-2.687a.25.25 0 0 1 .366 0l2.5 2.687A.25.25 0 0 1 5.5 8.5H3a5 5 0 0 0 5 5z"/>' +
    '</svg>';

// Pulse glyph (async-start in-progress state, section 5.9.b). A pulsing
// dot signals "action accepted, in progress" -- distinct from the sync
// CHECKMARK used by MCC for "done". Animation runs via inline SMIL so the
// glyph is self-contained and does not depend on external CSS keyframes.
const PULSE_SVG =
    '<svg viewBox="0 0 16 16" fill="currentColor" aria-hidden="true" focusable="false">' +
    '<circle cx="8" cy="8" r="3" opacity="0.3">' +
    '<animate attributeName="opacity" values="0.3;1;0.3" dur="800ms" repeatCount="indefinite"/>' +
    '<animate attributeName="r" values="3;4;3" dur="800ms" repeatCount="indefinite"/>' +
    '</circle>' +
    '</svg>';

// Error glyph (failure state, section 5.9).
const ERROR_SVG =
    '<svg viewBox="0 0 16 16" fill="currentColor" aria-hidden="true" focusable="false">' +
    '<path d="M8 1a7 7 0 1 0 0 14A7 7 0 0 0 8 1zm0 12.5A5.5 5.5 0 1 1 8 2.5a5.5 5.5 0 0 1 0 11zM7.25 4.5a.75.75 0 0 1 1.5 0V8a.75.75 0 0 1-1.5 0V4.5zM8 11.5a1 1 0 1 1 0-2 1 1 0 0 1 0 2z"/>' +
    '</svg>';

export class MessageRegenerateTrigger {
    static attach(hostElement, opts) {
        const inst = new MessageRegenerateTrigger(hostElement, opts || {});
        inst._mount();
        return inst;
    }

    constructor(hostElement, { messageIndex } = {}) {
        if (!hostElement) {
            throw new Error('MessageRegenerateTrigger: hostElement is required.');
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
        trigger.setAttribute('data-testid', 'message-regenerate-trigger');
        trigger.setAttribute('aria-label', 'Regenerate response');
        trigger.setAttribute('title', 'Regenerate response');
        trigger.className = ROOT_CLASS;
        trigger.innerHTML = REGEN_SVG;
        trigger.addEventListener('click', this._onTriggerClick);
        this._host.appendChild(trigger);
        this._trigger = trigger;
        this._host.classList.add(HOST_CLASS);
    }

    _onTriggerClick(event) {
        if (event && typeof event.preventDefault === 'function') event.preventDefault();
        if (event && typeof event.stopPropagation === 'function') event.stopPropagation();
        if (this._isShowingSuccess) return;  // idempotence per section 5.9
        const msgId = this._host.getAttribute('data-msg-id') || '';
        if (typeof window.regenerateMessage !== 'function') {
            this._showError();
            return;
        }
        try {
            window.regenerateMessage(msgId);
            this._showSuccess();
        } catch (_) {
            this._showError();
        }
    }

    _showSuccess() {
        if (!this._trigger) return;
        this._isShowingSuccess = true;
        this._trigger.innerHTML = PULSE_SVG;
        this._announce('Regenerating response');
        setTimeout(() => {
            if (this._detached || !this._trigger) return;
            this._trigger.innerHTML = REGEN_SVG;
            this._isShowingSuccess = false;
        }, SUCCESS_REVERT_MS);
    }

    _showError() {
        if (!this._trigger) return;
        this._trigger.innerHTML = ERROR_SVG;
        this._announce('Regenerate failed');
        setTimeout(() => {
            if (this._detached || !this._trigger) return;
            this._trigger.innerHTML = REGEN_SVG;
        }, SUCCESS_REVERT_MS);
    }

    _announce(text) {
        // Lazily create a globally shared aria-live region. The contract
        // (section 5.9 a11y) is that an aria-live="polite" surface receives
        // the announcement text. Using a single shared region matches the
        // single-trigger-active-at-a-time UX (a user does not click two
        // regenerate buttons concurrently).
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

export const MRT_TRIGGER_CLASS = ROOT_CLASS;
export const MRT_HOST_CLASS = HOST_CLASS;
