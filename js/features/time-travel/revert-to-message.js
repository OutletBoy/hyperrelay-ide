/**
 * revert-to-message.js
 * Sprint 11 Wave 2 Task 2-1 extraction.
 *
 * Owns the revertToMessage capability: previews the impact of a history revert,
 * shows the rich confirmation modal (or falls back to window.confirm), and on
 * user approval calls /api/revert to restore files and remove messages.
 *
 * Extracted from js/app.js (lines 968-1150) -- mechanical extraction only.
 * app.js continues to expose window.revertToMessage during the transition
 * period; Task 2-2-2 wires this export into the app bootstrap.
 */

import { state } from '../../core/state.js';
import { pollHistory, resetLastHistoryFingerprint } from '../history-poller.js';

/**
 * Revert the conversation to the state it was in immediately before the
 * given message, restoring file checkpoints and removing downstream messages.
 *
 * @param {string} messageId - data-msg-id of the message to revert from.
 * @returns {Promise<void>}
 */
export async function revertToMessage(messageId) {
    // ════════════════════════════════════════════════════════════════
    // SMART SCOPE SUMMARY: exact message window affected by this revert
    // ════════════════════════════════════════════════════════════════
    const chatContainer = document.getElementById('chat-history');
    const allMsgEls = chatContainer ? Array.from(chatContainer.querySelectorAll('.chat-message')) : [];
    const targetIndex = allMsgEls.findIndex(el => el.getAttribute('data-msg-id') === messageId);
    const totalVisible = allMsgEls.length;
    const messagesToRemove = targetIndex >= 0 ? totalVisible - targetIndex : 1;

    let scopeTitle = 'UNDO FROM THIS POINT';
    let scopeLine = `Remove this message and ${Math.max(messagesToRemove - 1, 0)} after it (${messagesToRemove} total)`;
    let isFullWipe = false;
    if (targetIndex === 0 && totalVisible > 0) {
        scopeTitle = 'CLEAR ENTIRE CHAT';
        scopeLine = `Remove ALL ${totalVisible} messages`;
        isFullWipe = true;
    } else if (messagesToRemove <= 1) {
        scopeTitle = 'UNDO THIS MESSAGE';
        scopeLine = 'Remove this message';
    }

    const revertSummary = {
        title: scopeTitle,
        scope_line: scopeLine,
        messagesToRemove,
        totalVisible,
        is_full_wipe: isFullWipe,
    };

    // Capture user message text BEFORE revert for auto-fill (Windsurf-style)
    let revertedUserText = null;
    const targetEl = document.querySelector(`[data-msg-id="${messageId}"]`);
    if (targetEl && targetEl.classList.contains('user-msg')) {
        const bodyEl = targetEl.querySelector('.leading-relaxed');
        if (bodyEl) revertedUserText = (bodyEl.innerText || bodyEl.textContent || '').trim();
    }

    console.log('[Revert] Reverting to message:', messageId, revertedUserText ? '(user msg — will auto-fill)' : '');

    const fallbackConfirm = (previewFailed = false) => {
        const previewLine = previewFailed ? 'Preview failed, but you can still revert.\n\n' : '';
        const confirmMsg = `⏪ ${scopeTitle}?\n\n${previewLine}This will:\n• ${scopeLine}\n• Restore files to their state at this point\n• Restore or delete AI artifacts to match this point\n\nThis cannot be undone. Continue?`;
        return confirm(confirmMsg);
    };

    const performRevert = async () => {
        try {
            const response = await fetch('/api/revert', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    message_id: messageId,
                    chat: state.currentChat
                })
            });

            const result = await response.json();

            if (response.ok && result.status === 'success') {
                const artifactMsg = result.artifacts_deleted > 0
                    ? `, ${result.artifacts_deleted} artifacts synced`
                    : '';
                if (typeof window.showToast === 'function') {
                    window.showToast(
                        `✅ Revert complete — restored ${result.files_restored || 0} files${artifactMsg}, removed ${result.messages_removed || 0} messages`,
                        'success'
                    );
                }

                if (Array.isArray(result.artifact_cleanup_errors) && result.artifact_cleanup_errors.length > 0) {
                    console.warn('[Revert] Artifact cleanup warnings:', result.artifact_cleanup_errors);
                    if (typeof window.showToast === 'function') {
                        window.showToast('⚠️ Revert completed with artifact cleanup warnings (see console)', 'warning');
                    }
                }

                // Phase 29 Bug Fix: Clear staging bar — reverted changes are no longer pending
                if (window.StagingManager) window.StagingManager.reset();

                // Clear and refresh UI
                const chatContainer = document.getElementById('chat-history');
                if (chatContainer) chatContainer.innerHTML = '';
                // Phase 24: Show skeleton while reloading chat history
                if (window.ScrollManager) window.ScrollManager.showSkeleton();

                // Phase 30: Refresh file explorer after revert (files may be created/deleted/reverted)
                if (typeof window.loadFileTree === 'function') window.loadFileTree();

                // Trigger poll to reload history (force=true bypasses streaming guard,
                // fingerprint reset ensures DOM re-render — matches edit/regenerate pattern)
                resetLastHistoryFingerprint();
                state.isFirstLoad = true; // Scroll to bottom after revert (container was cleared → prevScrollTop=0)
                await pollHistory(true);

                // Refresh Context Wheel (force=true bypasses 5s debounce, reads model from UI dropdown)
                if (typeof window.refreshContextWheel === 'function') window.refreshContextWheel(true);

                // Auto-fill input with reverted user message text (Windsurf-style)
                // Also check backend response for draft_message as fallback
                const draftText = revertedUserText || result.draft_message || null;
                if (draftText) {
                    const input = document.getElementById('user-input') || document.getElementById('prompt-input');
                    if (input) {
                        // Rehydrate '@<file>' tokens into the same atomic .at-mention
                        // chip the autocomplete dropdown creates, so a resend round-trips
                        // through the identical send-time representation as the original
                        // message instead of leaving mentions as inert plain text.
                        if (input.id === 'prompt-input' && typeof window.setComposerTextWithAtMentions === 'function') {
                            window.setComposerTextWithAtMentions(draftText);
                        } else {
                            input.value = draftText;
                        }
                        // Auto-resize textarea for multi-line content
                        input.style.height = '0px';
                        const newHeight = Math.min(input.scrollHeight, 200);
                        input.style.height = newHeight + 'px';
                        input.style.overflowY = (input.scrollHeight > 200) ? 'auto' : 'hidden';
                        input.focus();
                        // Place cursor at end of text. #prompt-input is a contenteditable
                        // div (no native setSelectionRange) -- use the composer's own
                        // cursor API when available, matching getComposerText()'s notion
                        // of length (accounts for the chip round-trip above).
                        if (typeof input.setSelectionRange === 'function') {
                            input.setSelectionRange(input.value.length, input.value.length);
                        } else if (typeof window.setComposerCursorOffset === 'function') {
                            window.setComposerCursorOffset(window.getComposerText().length);
                        }
                    }
                }

            } else {
                if (typeof window.showToast === 'function') window.showToast('❌ Revert failed: ' + (result.error || 'Unknown error'), 'error');
            }
        } catch (error) {
            console.error('Revert error:', error);
            if (typeof window.showToast === 'function') window.showToast('❌ Revert failed: ' + error.message, 'error');
        }
    };

    if (typeof window.showToast === 'function') {
        window.showToast('⏳ Calculating revert impact...', 'info');
    }

    try {
        const previewResponse = await fetch('/api/revert/preview', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                message_id: messageId,
                chat: state.currentChat
            })
        });

        const previewText = await previewResponse.text();
        let previewResult;

        try {
            previewResult = JSON.parse(previewText);
        } catch (jsonError) {
            console.error('[Revert] Invalid preview JSON response:', previewText);
            throw new Error('Invalid preview response');
        }

        if (!previewResponse.ok || previewResult.status !== 'success') {
            console.warn('[Revert] Preview failed, using fallback confirm');
            if (!fallbackConfirm(true)) return;
            await performRevert();
            return;
        }

        const impactList = Array.isArray(previewResult.impact) ? previewResult.impact : [];
        const checkpointsAffected = previewResult.checkpoints_affected || null;
        const artifactsAffected = previewResult.artifacts_affected || null;

        if (typeof window.showRevertConfirmationModal === 'function') {
            window.showRevertConfirmationModal(
                impactList,
                async () => {
                    await performRevert();
                },
                checkpointsAffected,
                artifactsAffected,
                revertSummary,
            );
            return;
        }

        // Last-resort fallback when rich modal helper is unavailable
        const fallbackWithPreview = `⏪ ${scopeTitle}?\n\nThis will:\n• ${scopeLine}\n• Revert ${impactList.length} file checkpoint(s)\n• Sync ${artifactsAffected && artifactsAffected.count ? artifactsAffected.count : 0} artifact file(s)\n• Clear ${checkpointsAffected && checkpointsAffected.count ? checkpointsAffected.count : 0} AI checkpoint(s)\n\nThis cannot be undone. Continue?`;
        if (!confirm(fallbackWithPreview)) return;
        await performRevert();
    } catch (error) {
        console.error('[Revert] Preview error:', error);
        if (!fallbackConfirm(true)) return;
        await performRevert();
    }
}
