// js/features/time-travel/message-action-handlers.js
//
// Thin dispatch layer between trigger surfaces (currently the chat-panel
// header latest-turn shortcut; future surfaces may join) and the singleton
// revertService. The per-message action menu and the inline edit-pencil
// already call revertService directly with the messageIndex they own --
// adding an indirection layer there would carry no testability or
// modularity gain. The latest-turn shortcut is different: it must DERIVE
// the index from the live DOM (the latest .user-msg in chat history), and
// that derivation plus the chat-panel-header injection are the load-bearing
// pieces that benefit from extraction + dedicated test coverage.
//
// Public API:
//   handleLatestTurnRevert({ chatHistoryEl, revertService })
//     -> Promise<{ outcome: 'confirmed' | 'cancelled' | 'noop', reason? }>
//
//   mountLatestTurnShortcut({ chatHistoryEl, state, handleLatestTurnRevert })
//     -> { unmount: Function, button: HTMLElement | null }
//
// Sprint 12 Wave 2 Task 2-5.

'use strict';

import { revertService as defaultRevertService } from '../../services/revert_service.js';

// ---------------------------------------------------------------------------
// Index resolution
// ---------------------------------------------------------------------------

// Find the index of the latest user message in the supplied chat container.
// "Latest" = last `.user-msg` element in DOM order (chronological).
// Returns the zero-based index of that message within the run of `.user-msg`
// children; matches the spec section 5.1 at_message_index semantics the
// backend expects (and the same convention computeMessageIndex uses in
// js/components/user-message-affordances.js).
//
// Returns -1 when the container has no `.user-msg` children.
function _findLatestUserMessageIndex(chatHistoryEl) {
    if (!chatHistoryEl || typeof chatHistoryEl.querySelectorAll !== 'function') {
        return -1;
    }
    const all = chatHistoryEl.querySelectorAll('.user-msg');
    if (!all || all.length === 0) return -1;
    return all.length - 1;
}

// ---------------------------------------------------------------------------
// Dispatch handler
// ---------------------------------------------------------------------------

/**
 * Trigger Variant 3 (Fork and Rewind) on the latest user message in the
 * chat container. Used by the chat-panel-header latest-turn shortcut.
 *
 * Failure modes (all resolve to { outcome: 'noop', reason }):
 *   - chatHistoryEl null / missing -> reason: 'missing_chat_container'
 *   - chat container has no user messages -> reason: 'no_user_messages'
 *   - revertService missing previewForkAndRewind -> reason: 'service_drift'
 *   - revertService rejects -> reason: 'service_error', err captured
 *
 * @param {Object}      opts
 * @param {HTMLElement} opts.chatHistoryEl   -- the chat-history root.
 * @param {Object}      [opts.revertService] -- optional override of the
 *                                             default singleton.
 * @returns {Promise<{outcome: string, reason?: string, err?: Error, result?: any}>}
 */
export async function handleLatestTurnRevert(opts) {
    const o = opts || {};
    const chatHistoryEl = o.chatHistoryEl || null;
    const service = o.revertService || defaultRevertService;

    if (!chatHistoryEl) {
        // eslint-disable-next-line no-console
        console.warn('[time-travel/handlers] handleLatestTurnRevert: chatHistoryEl missing.');
        return { outcome: 'noop', reason: 'missing_chat_container' };
    }

    const messageIndex = _findLatestUserMessageIndex(chatHistoryEl);
    if (messageIndex < 0) {
        // eslint-disable-next-line no-console
        console.warn('[time-travel/handlers] handleLatestTurnRevert: no user messages.');
        return { outcome: 'noop', reason: 'no_user_messages' };
    }

    if (!service || typeof service.previewForkAndRewind !== 'function') {
        // eslint-disable-next-line no-console
        console.error(
            '[time-travel/handlers] handleLatestTurnRevert: revertService.previewForkAndRewind missing.'
        );
        return { outcome: 'noop', reason: 'service_drift' };
    }

    try {
        const result = await service.previewForkAndRewind(messageIndex);
        if (result && typeof result.outcome === 'string') return result;
        // Service drift on the return shape: optimistic fallback.
        return { outcome: 'confirmed', result };
    } catch (err) {
        // eslint-disable-next-line no-console
        console.error('[time-travel/handlers] handleLatestTurnRevert: service rejected.', err);
        return { outcome: 'noop', reason: 'service_error', err };
    }
}

// ---------------------------------------------------------------------------
// Chat-panel-header shortcut mount
// ---------------------------------------------------------------------------
//
// The cascade header in index.html is forbidden territory; the button must
// be injected at app boot. Visibility is gated on (a) chat container has
// at least one .user-msg AND (b) no stream is currently in flight. ADR-004
// design vocabulary lives in the inline-injected stylesheet below.

const STYLE_ID = 'lts-styles';

const SHORTCUT_CSS = [
    '.lts-button {',
    '    display: inline-flex; align-items: center; justify-content: center;',
    '    width: 1.6rem; height: 1.6rem; padding: 0; margin: 0; border: 0;',
    '    background: transparent; color: rgb(156, 163, 175);',
    '    border-radius: 0.25rem; cursor: pointer;',
    '    transition: color 160ms ease-out, background-color 160ms ease-out,',
    '                transform 160ms ease-out, opacity 160ms ease-out;',
    '}',
    '.lts-button:hover { color: rgb(255,255,255); background-color: rgb(39,39,42); transform: scale(1.05); }',
    '.lts-button:active { transform: scale(0.96); }',
    '.lts-button:focus-visible { outline: 2px solid rgb(34,211,238); outline-offset: 1px; color: rgb(255,255,255); }',
    '.lts-button[hidden] { display: none !important; }',
    '.lts-button .lts-icon { font-size: 0.85rem; line-height: 1; pointer-events: none; }',
    '@media (prefers-reduced-motion: reduce) {',
    '    .lts-button { transition: color 0ms, background-color 0ms, opacity 160ms ease-out; }',
    '    .lts-button:hover, .lts-button:active { transform: none; }',
    '}',
].join('\n');

const ICON_SVG =
    '<svg class="lts-icon" viewBox="0 0 16 16" width="14" height="14" ' +
    'fill="none" stroke="currentColor" stroke-width="1.6" ' +
    'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">' +
    '<path d="M3 6.5 A5 5 0 1 1 8 13"/>' +
    '<polyline points="3 2.5 3 6.5 7 6.5"/>' +
    '</svg>';

function _ensureStyles() {
    if (typeof document === 'undefined') return;
    if (document.getElementById(STYLE_ID)) return;
    const style = document.createElement('style');
    style.id = STYLE_ID;
    style.textContent = SHORTCUT_CSS;
    document.head.appendChild(style);
}

// Resolve via chat-refresh-btn so the button mounts inside the same flex
// strip that already hosts header buttons. If the cascade header is absent
// (e.g. shell mode without the chat pane), the resolver returns null and
// the mount silently no-ops rather than landing in the wrong DOM tree.
function _resolveHeaderStrip() {
    if (typeof document === 'undefined') return null;
    const refreshBtn = document.getElementById('chat-refresh-btn');
    return refreshBtn && refreshBtn.parentNode ? refreshBtn.parentNode : null;
}

/**
 * Mount the latest-turn revert shortcut into the cascade header.
 *
 * @param {Object}      opts
 * @param {HTMLElement} opts.chatHistoryEl           -- the #chat-history root.
 * @param {Object}      [opts.state]                 -- core/state singleton.
 * @param {Function}    [opts.handleLatestTurnRevert] -- override; default
 *                                                       resolves to the
 *                                                       handler exported
 *                                                       from this module.
 * @returns {{ unmount: Function, button: HTMLElement|null }}
 */
export function mountLatestTurnShortcut(opts) {
    const o = opts || {};
    const chatHistoryEl = o.chatHistoryEl || null;
    const state = o.state || null;
    const handler = (typeof o.handleLatestTurnRevert === 'function')
        ? o.handleLatestTurnRevert
        : handleLatestTurnRevert;

    if (!chatHistoryEl || typeof document === 'undefined') {
        return { unmount: () => {}, button: null };
    }

    _ensureStyles();
    const strip = _resolveHeaderStrip();
    if (!strip) return { unmount: () => {}, button: null };

    const button = document.createElement('button');
    button.setAttribute('type', 'button');
    button.setAttribute('id', 'latest-turn-revert-btn');
    button.setAttribute('data-testid', 'latest-turn-revert-button');
    button.setAttribute('aria-label', 'Revert latest turn (fork and rewind)');
    button.setAttribute('title', 'Revert latest turn (fork and rewind)');
    button.className = 'lts-button';
    button.innerHTML = ICON_SVG;

    let busy = false;
    button.addEventListener('click', async (ev) => {
        if (ev && typeof ev.preventDefault === 'function') ev.preventDefault();
        if (busy) return;
        busy = true;
        try {
            await handler({ chatHistoryEl });
        } catch (_) {
            // handler resolves errors to noop outcomes; nothing to surface.
        } finally {
            busy = false;
        }
    });

    // Insert before chat-refresh-btn so the button visually pairs with the
    // refresh affordance (both relate to chat-history state) and preserves
    // the established header button order.
    const refreshBtn = document.getElementById('chat-refresh-btn');
    if (refreshBtn && refreshBtn.parentNode === strip) {
        strip.insertBefore(button, refreshBtn);
    } else {
        strip.appendChild(button);
    }

    function _shouldShow() {
        const hasUserMsg = chatHistoryEl.querySelector('.user-msg') !== null;
        if (!hasUserMsg) return false;
        if (!state) return true;
        const streaming = state.isStreaming === true ||
                          state.isSending === true ||
                          state.isWaitingForAI === true;
        return !streaming;
    }

    function _refresh() {
        if (_shouldShow()) button.removeAttribute('hidden');
        else button.setAttribute('hidden', '');
    }

    _refresh();

    let observer = null;
    if (typeof window !== 'undefined' && typeof window.MutationObserver === 'function') {
        observer = new window.MutationObserver(() => _refresh());
        observer.observe(chatHistoryEl, { childList: true, subtree: true });
    }

    let stateTimer = null;
    if (typeof setInterval === 'function') {
        stateTimer = setInterval(() => _refresh(), 500);
    }

    function unmount() {
        if (observer) { try { observer.disconnect(); } catch (_) {} observer = null; }
        if (stateTimer) { try { clearInterval(stateTimer); } catch (_) {} stateTimer = null; }
        if (button.parentNode) { try { button.parentNode.removeChild(button); } catch (_) {} }
    }

    return { unmount, button };
}

// Re-export internal helpers for tests; not part of the supported public
// surface. Underscore-prefixed export matches the pattern in user-message-
// affordances.js for the same intent.
export const __test = { _findLatestUserMessageIndex };
