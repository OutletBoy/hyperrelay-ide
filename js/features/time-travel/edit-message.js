/**
 * edit-message.js
 * Sprint 11 Wave 2 Task 2-1 extraction.
 *
 * Owns the editMessage capability: renders an inline textarea over a user
 * message bubble, submits the updated text to /api/chat/edit, clears and
 * re-polls history, then fires a new streaming turn via streamController.
 *
 * Extracted from js/app.js (lines 1156-1301) -- mechanical extraction only.
 * app.js continues to expose window.editMessage during the transition period;
 * Task 2-2-2 wires this export into the app bootstrap.
 */

import { state } from '../../core/state.js';
import { pollHistory, resetLastHistoryFingerprint } from '../history-poller.js';
import * as streamController from '../streaming/stream-controller.js';
import { escapeHtml } from '../../core/utils.js';

/**
 * Open an inline editor on the given message bubble. On submission, reverts
 * history through the backend and re-fires the updated message as a new
 * streaming turn.
 *
 * @param {string} messageId - data-msg-id of the user message to edit.
 * @returns {Promise<void>}
 */
export async function editMessage(messageId) {
    // Guard: prevent editing during active streaming
    if (state.isStreaming || state.isSending) {
        if (typeof window.showToast === 'function') {
            window.showToast('Cannot edit while AI is responding', 'warning');
        }
        return;
    }

    const msgEl = document.querySelector(`[data-msg-id="${messageId}"]`);
    if (!msgEl) return;

    // Find the message body element
    const bodyEl = msgEl.querySelector('.msg-body') || msgEl.querySelector('.leading-relaxed');
    if (!bodyEl) return;

    // Get current message text (strip HTML to get plain text)
    const currentText = (bodyEl.innerText || bodyEl.textContent || '').trim();

    // Already in edit mode? Skip
    if (msgEl.querySelector('.p23-edit-textarea')) return;

    // Save original HTML for cancel restoration
    const originalHtml = bodyEl.innerHTML;

    // Transform into editable textarea
    bodyEl.innerHTML = `
        <div class="p23-edit-container">
            <textarea class="p23-edit-textarea w-full bg-gray-800 border border-blue-500 rounded-lg p-3 text-sm text-gray-200 resize-y focus:outline-none focus:ring-2 focus:ring-blue-500/50" rows="4">${escapeHtml(currentText)}</textarea>
            <div class="flex items-center gap-2 mt-2">
                <button class="p23-edit-submit bg-blue-600 hover:bg-blue-500 text-white px-3 py-1.5 rounded text-xs font-medium transition-colors flex items-center gap-1">
                    <i class="fa-solid fa-paper-plane"></i> Submit Edit
                </button>
                <button class="p23-edit-cancel bg-gray-700 hover:bg-gray-600 text-gray-300 px-3 py-1.5 rounded text-xs font-medium transition-colors">
                    Cancel
                </button>
                <span class="text-[10px] text-gray-500 ml-2">Ctrl+Enter to submit • Esc to cancel</span>
            </div>
        </div>
    `;

    const textarea = bodyEl.querySelector('.p23-edit-textarea');
    const submitBtn = bodyEl.querySelector('.p23-edit-submit');
    const cancelBtn = bodyEl.querySelector('.p23-edit-cancel');

    // Focus and place cursor at end
    textarea.focus();
    textarea.setSelectionRange(textarea.value.length, textarea.value.length);

    // Cancel handler — restore original content
    const cancelEdit = () => {
        bodyEl.innerHTML = originalHtml;
    };

    // Submit handler — call backend, re-poll, auto-send
    const submitEdit = async () => {
        const newText = textarea.value.trim();
        if (!newText) {
            if (typeof window.showToast === 'function') {
                window.showToast('Message cannot be empty', 'error');
            }
            return;
        }

        // If text unchanged, just cancel
        if (newText === currentText) {
            cancelEdit();
            return;
        }

        // Disable UI during operation
        submitBtn.disabled = true;
        cancelBtn.disabled = true;
        textarea.disabled = true;
        submitBtn.innerHTML = '<i class="fa-solid fa-circle-notch fa-spin"></i> Editing...';

        try {
            const response = await fetch('/api/chat/edit', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    message_id: messageId,
                    new_text: newText,
                    chat: state.currentChat
                })
            });

            const data = await response.json();

            if (response.ok && data.status === 'success') {
                const filesMsg = data.files_restored > 0 ? `, ${data.files_restored} files restored` : '';
                console.log(`[Phase 23] Edit success: ${data.messages_removed} messages removed${filesMsg}`);

                if (typeof window.showToast === 'function') {
                    window.showToast(`Edit applied — ${data.messages_removed} messages removed${filesMsg}`, 'success');
                }

                // Phase 29 Bug Fix: Clear staging bar — edited changes are no longer pending
                if (window.StagingManager) window.StagingManager.reset();

                // Clear UI and re-poll
                const chatContainer = document.getElementById('chat-history');
                if (chatContainer) chatContainer.innerHTML = '';
                // Phase 24: Show skeleton while reloading chat history
                if (window.ScrollManager) window.ScrollManager.showSkeleton();

                // Phase 30: Refresh file explorer after edit (files may be restored/deleted)
                if (typeof window.loadFileTree === 'function') window.loadFileTree();

                resetLastHistoryFingerprint();
                await pollHistory(true);

                // Auto-send the edited message to generate new AI response
                // skipUserPersist=true: user message already updated in chat by /api/chat/edit
                const target = data.target || document.getElementById('target-selector')?.value || 'windsurf';
                const targetSelector = document.getElementById('target-selector');
                if (targetSelector) targetSelector.value = target;

                await streamController.sendMessageStreaming(newText, null, true);
            } else {
                throw new Error(data.error || 'Edit failed');
            }
        } catch (error) {
            console.error('[Phase 23] Edit error:', error);
            if (typeof window.showToast === 'function') {
                window.showToast('Edit failed: ' + error.message, 'error');
            }
            // Restore original on error
            cancelEdit();
        }
    };

    cancelBtn.addEventListener('click', cancelEdit);
    submitBtn.addEventListener('click', submitEdit);

    // Keyboard shortcuts
    textarea.addEventListener('keydown', (e) => {
        if (e.key === 'Escape') {
            e.preventDefault();
            cancelEdit();
        } else if (e.key === 'Enter' && e.ctrlKey) {
            e.preventDefault();
            submitEdit();
        }
    });
}
