// js/components/message-affordances.js
//
// Position-aware pill orchestrator. Observes both .user-msg AND .ai-msg
// hosts in the chat container; per-host attaches a trigger set determined
// by the message's POSITION in the timeline:
//
//   last user message       -> MessageCopyClipboard only
//   last AI message         -> MessageRegenerateTrigger pill + MessageCopyClipboard
//   historical user / AI    -> MessageCopyClipboard only
//
// Pencil affordance retired in Sprint 12.7 C3b (replaced by the hover-tray
// Edit action mounted via js/components/hover-tray.js).
// Kebab affordance retired in Sprint 12.7 C4b (replaced by the chat-turn-
// anchored window.KebabMenu opened from hover-tray's More icon at
// js/components/kebab-menu.js).
// OG Revert primary pill retired in Sprint 12.7 HOTFIX-delta (LA directive
// 2026-05-21) -- the destructive revert now lives in the kebab menu as the
// 'og_revert' action, available from every user AND AI message. The pill
// was clipping over the kebab dropdown on the .chat-turn hover surface;
// consolidating into kebab eliminates the conflict and gives users a
// single discovery surface for all revert variants.
//
// computeMessageIndex returns the chronological index of the host within
// the chat container's `.chat-message` children -- across both message
// types. The "last-of-role" classification is computed against the same
// chronological walk so insertions at the tail shift only the formerly-last
// host of the matching role into the historical bucket. Per-host position
// is cached so the observer can detect when a mutation reclassifies a
// previously-mounted host and swap its trigger set without losing the copy
// affordance.
//
// Public API:
//   const handle = registerMessageAffordances({
//       chatContainer,                // required: the chat history root
//       MessageCopyClipboard,         // injected component class
//       MessageRegenerateTrigger,     // injected component class (AI last only)
//       revertService,                // retained for legacy injection signature
//   });
//   handle.disconnect();              // tear down observer + detach all
//
// Sprint 12.5 Slice 2D-2 origin; refactored Sprint 12.6 Slice 4 for
// position-aware affordance routing + Edit retirement; Sprint 12.7 C4b
// for kebab retirement (MAM removed; historical hosts collapse to MCC-only);
// Sprint 12.7 HOTFIX-delta for OG Revert primary pill retirement.

'use strict';

/**
 * Wire a MutationObserver against `chatContainer` so every newly inserted
 * `.user-msg` and `.ai-msg` element gains its position-appropriate trigger
 * set. Removed bubbles trigger detach to prevent listener leaks. After
 * every mutation batch, the orchestrator re-walks all live hosts to
 * reclassify the previously-last hosts that just became historical (and
 * vice versa) so the affordance set stays consistent with the timeline.
 *
 * @param {Object}      opts
 * @param {HTMLElement} opts.chatContainer            -- the chat-history root.
 * @param {Function}    opts.MessageCopyClipboard     -- the copy class.
 * @param {Function}    opts.MessageRegenerateTrigger -- the regen pill class.
 * @param {Object}      [opts.revertService]          -- retained in the opts
 *                                                       signature for legacy
 *                                                       callers; no longer
 *                                                       referenced after
 *                                                       Sprint 12.7 HOTFIX-delta
 *                                                       (OG Revert pill retired).
 * @returns {{ disconnect: Function, registry: Map }}
 */
export function registerMessageAffordances(opts) {
    const {
        chatContainer,
        MessageCopyClipboard,
        MessageRegenerateTrigger,
    } = opts || {};

    if (!chatContainer || typeof window === 'undefined' || typeof window.MutationObserver !== 'function') {
        // Graceful no-op when run in an environment that cannot observe
        // the DOM (e.g. headless smoke shim before mount). The caller's
        // disconnect() remains callable but does nothing.
        return { disconnect: () => {}, registry: new Map() };
    }

    // Per-host registry. Each entry pairs the trigger bundle with the
    // position classification under which those triggers were attached.
    // Reclassification compares the cached position against the freshly
    // computed one and swaps trigger sets only when they disagree.
    const registry = new Map();

    function isEligibleHost(messageEl) {
        if (!messageEl || !messageEl.classList) return false;
        if (!messageEl.classList.contains('user-msg') && !messageEl.classList.contains('ai-msg')) {
            return false;
        }
        const msgId = messageEl.getAttribute && messageEl.getAttribute('data-msg-id');
        if (msgId && msgId.startsWith('sys_')) return false;
        if (messageEl.getAttribute && messageEl.getAttribute('data-ext-temp') === '1') return false;
        return true;
    }

    function computeMessageIndex(messageEl) {
        if (!messageEl || !chatContainer) return -1;
        const all = chatContainer.querySelectorAll('.chat-message');
        for (let i = 0; i < all.length; i += 1) {
            if (all[i] === messageEl) return i;
        }
        return -1;
    }

    /**
     * Walk the live DOM to determine the chronological index of the last
     * eligible user and AI host. System-event and ext-temp rows are excluded
     * from the "last" computation so a trailing sys_ row never demotes the
     * real last user/AI host into the historical bucket.
     *
     * @returns {{ lastUserIdx: number, lastAiIdx: number, lastUserEl: HTMLElement|null, lastAiEl: HTMLElement|null }}
     */
    function computeLastIndices() {
        const all = chatContainer.querySelectorAll('.chat-message');
        let lastUserIdx = -1;
        let lastAiIdx = -1;
        let lastUserEl = null;
        let lastAiEl = null;
        for (let i = 0; i < all.length; i += 1) {
            const el = all[i];
            if (!isEligibleHost(el)) continue;
            if (el.classList.contains('user-msg')) {
                lastUserIdx = i;
                lastUserEl = el;
            } else if (el.classList.contains('ai-msg')) {
                lastAiIdx = i;
                lastAiEl = el;
            }
        }
        return { lastUserIdx, lastAiIdx, lastUserEl, lastAiEl };
    }

    /**
     * Classify a host into one of four position buckets. The bucket name
     * is the cache key the observer uses to detect reclassification.
     *
     * @param {HTMLElement} messageEl
     * @param {{ lastUserEl: HTMLElement|null, lastAiEl: HTMLElement|null }} ctx
     * @returns {'last-user'|'last-ai'|'historical-user'|'historical-ai'|null}
     */
    function classifyPosition(messageEl, ctx) {
        if (!isEligibleHost(messageEl)) return null;
        const isUser = messageEl.classList.contains('user-msg');
        if (isUser) return messageEl === ctx.lastUserEl ? 'last-user' : 'historical-user';
        return messageEl === ctx.lastAiEl ? 'last-ai' : 'historical-ai';
    }

    /**
     * Attach the trigger set prescribed by the position classification.
     * MessageCopyClipboard attaches on every eligible host regardless of
     * position (copy is role-symmetric and position-agnostic per spec
     * section 5.8). The kebab vs primary-pill choice is the position-aware
     * piece.
     */
    function mountForPosition(messageEl, position) {
        const messageIndex = computeMessageIndex(messageEl);
        if (messageIndex < 0) return null;

        const triggers = {};
        try {
            if (MessageCopyClipboard) {
                triggers.copy = MessageCopyClipboard.attach(messageEl, { messageIndex });
            }
            if (position === 'last-ai') {
                if (MessageRegenerateTrigger) {
                    triggers.regen = MessageRegenerateTrigger.attach(messageEl, { messageIndex });
                }
            }
            // Sprint 12.7 HOTFIX-delta: OG Revert primary pill retired; the
            // destructive revert now lives in the kebab as 'og_revert' for
            // any message anchor. last-user attaches MCC only (above).
            // historical-user OR historical-ai -- MCC only (already attached
            // above as triggers.copy). Kebab retired in Sprint 12.7 C4b; the
            // canonical kebab now lives at js/components/kebab-menu.js and
            // is opened from the hover-tray More icon (not orchestrated here).
        } catch (err) {
            // eslint-disable-next-line no-console
            console.error('[message-affordances] mount failed:', err);
            for (const t of Object.values(triggers)) {
                try { if (t && t.detach) t.detach(); } catch (_) {}
            }
            return null;
        }
        return triggers;
    }

    function detachAll(triggers) {
        if (!triggers) return;
        for (const t of Object.values(triggers)) {
            try { if (t && t.detach) t.detach(); } catch (_) {}
        }
    }

    function detachAffordances(messageEl) {
        const entry = registry.get(messageEl);
        if (!entry) return;
        detachAll(entry.triggers);
        // Strip the reveal-host marker classes so a future re-render of
        // the same DOM node (e.g., chat polling) starts from a clean slate.
        if (messageEl.classList) {
            messageEl.classList.remove('mam-host');
        }
        registry.delete(messageEl);
    }

    /**
     * Refresh affordances across all eligible hosts in the chat container.
     * For each host: compute its current position; if it is not yet in the
     * registry, mount the matching trigger set; if it is registered under
     * a different position, detach and re-mount; if it is registered under
     * the same position, no-op. Hosts that leave the eligible set (sys_
     * tag added late, ext-temp set, removed from DOM) are detached.
     */
    function refreshAll() {
        const ctx = computeLastIndices();
        const seen = new Set();
        const all = chatContainer.querySelectorAll('.user-msg, .ai-msg');
        for (let i = 0; i < all.length; i += 1) {
            const el = all[i];
            if (!isEligibleHost(el)) {
                // If a previously eligible host became ineligible, detach.
                if (registry.has(el)) detachAffordances(el);
                continue;
            }
            seen.add(el);
            const position = classifyPosition(el, ctx);
            if (!position) continue;
            const existing = registry.get(el);
            if (existing && existing.position === position) continue;
            if (existing) {
                detachAffordances(el);
            }
            const triggers = mountForPosition(el, position);
            if (triggers) {
                registry.set(el, { triggers, position });
            }
        }
        // Detach any registry entries whose host left the live DOM and was
        // not picked up by the removedNodes path (defensive).
        for (const el of Array.from(registry.keys())) {
            if (!seen.has(el)) detachAffordances(el);
        }
    }

    const observer = new window.MutationObserver(() => {
        // A single refresh per batch handles both insertions and removals
        // uniformly; the previous per-node attach/detach pattern could
        // miss reclassification of the message that just lost "last" rank.
        refreshAll();
    });

    observer.observe(chatContainer, { childList: true, subtree: true });

    // Initial pass so any messages already rendered (e.g., from a
    // synchronous pollHistory before the observer mounted) gain their
    // affordances immediately.
    refreshAll();

    function disconnect() {
        observer.disconnect();
        for (const el of Array.from(registry.keys())) detachAffordances(el);
    }

    return { disconnect, registry };
}

// Sprint 12.7 HOTFIX-delta: attachOgRevertPrimaryPill +
// OGREVERT_PRIMARY_CLASS_NAME + OGREVERT_PRIMARY_TESTID_NAME exports retired
// alongside the function itself. The OG Revert affordance is now invoked via
// the kebab menu 'og_revert' action (js/components/kebab-menu.js).
