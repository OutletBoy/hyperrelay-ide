/**
 * regenerate-message.js
 * Sprint 11 Wave 2 Task 2-1 extraction; Sprint 12.5 Slice 2F engine-mode routing.
 *
 * Owns the regenerateMessage capability. Routes by window.engineMode:
 *   - Rebuild engine (window.engineMode === 'rebuild'): dispatches via
 *     revertService.regenerate(aiMessageIndex), which orchestrates preview +
 *     confirm + executeForkAndRewind + auto-resend through the rebuild revert
 *     pipeline (EditLog-aware). Spec section 5.10 (BINDING) + 5.10.b
 *     (Above-Anchor Revert Preservation, BINDING per LA 2026-05-10).
 *   - Stable engine (default / undefined): legacy /api/chat/regenerate flow
 *     preserved verbatim from the pre-2F implementation. The Stable engine's
 *     checkpoint manager handles rollback for non-Rebuild users.
 *
 * The MRT component (sealed at 49be8db post-2D-1) is unchanged -- it
 * dispatches via window.regenerateMessage(msgId), which is the entry point
 * that gains the routing.
 *
 * Defensive fallback: if window.engineMode === 'rebuild' but revertService
 * is unavailable (theoretical race; should not happen in practice), log a
 * console.warn and fall through to the Stable pipeline so the user is not
 * stranded with a non-functional Regenerate trigger.
 */

import { state } from '../../core/state.js';
import { pollHistory, resetLastHistoryFingerprint } from '../history-poller.js';
import * as streamController from '../streaming/stream-controller.js';
import { revertService } from '../../services/revert_service.js';

/**
 * Remove the given AI response (and everything after it), restore associated
 * file checkpoints, then re-fire the original user prompt as a fresh streaming
 * turn. Routes by window.engineMode (see module header).
 *
 * @param {string} messageId - data-msg-id of the AI message to regenerate from.
 * @returns {Promise<void>}
 */
export async function regenerateMessage(messageId) {
    // Guard: prevent regeneration during active streaming.
    if (state.isStreaming || state.isSending) {
        if (typeof window.showToast === 'function') {
            window.showToast('Cannot regenerate while AI is responding', 'warning');
        }
        return;
    }

    // Engine-mode routing per spec section 5.10 (Slice 2F).
    if (typeof window !== 'undefined' && window.engineMode === 'rebuild') {
        if (revertService && typeof revertService.regenerate === 'function') {
            return regenerateViaRebuildPipeline(messageId);
        }
        // Defensive fallback: rebuild mode active but revertService missing.
        // Should not happen in practice -- log and fall through to Stable so
        // the user retains a functional path.
        console.warn(
            '[regenerate-message] window.engineMode=rebuild but revertService.regenerate ' +
            'is unavailable; falling back to Stable /api/chat/regenerate path.'
        );
    }

    return regenerateViaStablePipeline(messageId);
}

/**
 * Rebuild-engine path: resolve the AI message's chronological index from the
 * DOM, then delegate to revertService.regenerate which handles the 5-step
 * preview + confirm + execute + auto-resend orchestration.
 *
 * @param {string} messageId - data-msg-id of the AI message.
 * @returns {Promise<void>}
 */
async function regenerateViaRebuildPipeline(messageId) {
    try {
        const chatContainer = document.getElementById('chat-history');
        const allMsgEls = chatContainer
            ? Array.from(chatContainer.querySelectorAll('.chat-message'))
            : [];
        const aiMessageIndex = allMsgEls.findIndex(
            (el) => el && el.getAttribute && el.getAttribute('data-msg-id') === messageId
        );
        if (aiMessageIndex < 0) {
            throw new Error('Cannot locate message in chat history.');
        }

        await revertService.regenerate(aiMessageIndex);
    } catch (error) {
        console.error('[regenerate-message] Rebuild path error:', error);
        if (typeof window.showToast === 'function') {
            window.showToast('Regenerate failed: ' + (error && error.message ? error.message : 'unknown'), 'error');
        }
    }
}

/**
 * Stable-engine path: legacy /api/chat/regenerate flow. Body extracted
 * verbatim from the pre-2F implementation (former lines 27-95) so Stable-
 * engine users keep the existing behavior. Preserved as a fallback so older
 * setups continue to function unchanged.
 *
 * @param {string} messageId - data-msg-id of the AI message.
 * @returns {Promise<void>}
 */
async function regenerateViaStablePipeline(messageId) {
    if (!confirm('🔄 REGENERATE RESPONSE?\n\nThis will:\n• Remove this AI response and all messages after it\n• Restore any file changes made by removed messages\n• Re-send the original prompt for a new response\n\nContinue?')) {
        return;
    }

    try {
        if (typeof window.showToast === 'function') {
            window.showToast('Regenerating response...', 'info');
        }

        const response = await fetch('/api/chat/regenerate', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                message_id: messageId,
                chat: state.currentChat
            })
        });

        const data = await response.json();

        if (response.ok && data.status === 'success') {
            const filesMsg = data.files_restored > 0 ? `, ${data.files_restored} files restored` : '';
            console.log(`[Phase 23] Regenerate success: ${data.messages_removed} messages removed${filesMsg}`);

            if (typeof window.showToast === 'function') {
                window.showToast(`Regenerating — ${data.messages_removed} messages removed${filesMsg}`, 'success');
            }

            // Phase 29 Bug Fix: Clear staging bar — regenerated changes are no longer pending
            if (window.StagingManager) window.StagingManager.reset();

            // Clear UI and re-poll
            const chatContainer = document.getElementById('chat-history');
            if (chatContainer) chatContainer.innerHTML = '';
            // Phase 24: Show skeleton while reloading chat history
            if (window.ScrollManager) window.ScrollManager.showSkeleton();

            // Phase 30: Refresh file explorer after regenerate (files may be restored/deleted)
            if (typeof window.loadFileTree === 'function') window.loadFileTree();

            resetLastHistoryFingerprint();
            await pollHistory(true);

            // Auto-send the original user message to the same target
            // skipUserPersist=true: user message already in chat (regenerate only removed AI msg onwards)
            const target = data.target || document.getElementById('target-selector')?.value || 'windsurf';
            const targetSelector = document.getElementById('target-selector');
            if (targetSelector) targetSelector.value = target;

            await streamController.sendMessageStreaming(data.user_message, null, true);
        } else {
            throw new Error(data.error || 'Regenerate failed');
        }
    } catch (error) {
        console.error('[Phase 23] Regenerate error:', error);
        if (typeof window.showToast === 'function') {
            window.showToast('Regenerate failed: ' + error.message, 'error');
        } else {
            console.error('[Phase 27] Regenerate failed (no toast available):', error.message);
        }
    }
}
