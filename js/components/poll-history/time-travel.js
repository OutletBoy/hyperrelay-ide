// js/components/poll-history/time-travel.js
// pollhistmono (2026-09-25): split out of js/components/poll-history.js,
// which stays the entry file every importer uses and publishes these on
// window. The legacy undo / edit / regenerate actions; in the default shell
// mode js/app.js replaces revertToMessage, editMessage and regenerateMessage
// on window with js/features/time-travel/, and these delegate to it.

import { pollHistory } from './fetch.js';
import { showRevertConfirmationModal } from './revert-modal.js';

// Phase 24: UNDO & EDIT - Revert to message and populate draft input
async function revertToMessage(messageId) {
    if (isShellMode && window.HyperRelayApp && typeof window.HyperRelayApp.revertToMessage === 'function') {
        return await window.HyperRelayApp.revertToMessage(messageId);
    }

    const allMsgEls = chatHistory ? Array.from(chatHistory.querySelectorAll('.chat-message')) : [];
    const targetIndex = allMsgEls.findIndex(el => el.getAttribute('data-msg-id') === messageId);
    const totalVisible = allMsgEls.length;
    const messagesToRemove = targetIndex >= 0 ? totalVisible - targetIndex : 1;

    let scopeTitle = 'UNDO FROM THIS POINT';
    let scopeLine = `Remove this message and ${Math.max(messagesToRemove - 1, 0)} after it (${messagesToRemove} total)`;
    if (targetIndex === 0 && totalVisible > 0) {
        scopeTitle = 'CLEAR ENTIRE CHAT';
        scopeLine = `Remove ALL ${totalVisible} messages`;
    } else if (messagesToRemove <= 1) {
        scopeTitle = 'UNDO THIS MESSAGE';
        scopeLine = 'Remove this message';
    }

    const revertSummary = {
        title: scopeTitle,
        scope_line: scopeLine,
        messagesToRemove,
        totalVisible,
        is_full_wipe: targetIndex === 0 && totalVisible > 0,
    };

    // STEP 1: Try to fetch preview from backend
    showToast('⏳ Calculating impact...', 'info');

    try {
        const previewResponse = await fetch('/api/revert/preview', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                message_id: messageId,
                chat: currentChat
            })
        });

        // Check if response is valid JSON before parsing
        const responseText = await previewResponse.text();
        let previewResult;

        try {
            previewResult = JSON.parse(responseText);
        } catch (jsonError) {
            console.error('[Revert] Invalid JSON response:', responseText);
            throw new Error('Server returned invalid response');
        }

        if (!previewResponse.ok || previewResult.status !== 'success') {
            console.warn('[Revert] Preview failed, falling back to simple confirm');
            // Fallback: Show simple confirmation without preview
            if (confirm(`⏪ ${scopeTitle}\n\nPreview failed; the revert can still proceed.\n\nThis action will:\n• ${scopeLine}\n• Restore files to their state at this point\n• Restore or delete AI artifacts to match this point\n• Move this message to draft input for editing\n\nThis cannot be undone. Continue?`)) {
                await executeRevert(messageId);
            }
            return;
        }

        const impactList = previewResult.impact || [];
        const checkpointsAffected = previewResult.checkpoints_affected || null;  // PROMPT 4E
        const artifactsAffected = previewResult.artifacts_affected || null;

        // STEP 2: Show confirmation modal with preview
        showRevertConfirmationModal(impactList, async () => {
            await executeRevert(messageId);
        }, checkpointsAffected, artifactsAffected, revertSummary);  // Pass AI memory/artifact impact + scope summary

    } catch (error) {
        console.error('Revert preview error:', error);
        // Fallback: Show simple confirmation without preview
        if (confirm(`⏪ ${scopeTitle}\n\nPreview failed; the revert can still proceed.\n\nThis action will:\n• ${scopeLine}\n• Restore files to their state at this point\n• Restore or delete AI artifacts to match this point\n• Move this message to draft input for editing\n\nThis cannot be undone. Continue?`)) {
            await executeRevert(messageId);
        }
    }
}

// Execute the actual revert
async function executeRevert(messageId) {
    showToast('⏳ Undoing and preparing draft...', 'info');

    try {
        const response = await fetch('/api/revert', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ message_id: messageId, chat: currentChat })
        });

        const result = await response.json();

        if (response.ok && result.status === 'success') {
            const artifactMsg = result.artifacts_deleted > 0
                ? `, deleted ${result.artifacts_deleted} artifacts`
                : '';
            showToast(`✅ Undo complete! Restored ${result.files_restored} files${artifactMsg}, removed ${result.messages_removed} messages`, 'success');

            if (Array.isArray(result.artifact_cleanup_errors) && result.artifact_cleanup_errors.length > 0) {
                console.warn('[Revert] Artifact cleanup warnings:', result.artifact_cleanup_errors);
                showToast('⚠️ Revert completed with artifact cleanup warnings (see console)', 'warning');
            }

            // Phase 29 Bug Fix: Clear staging bar — reverted changes are no longer pending
            if (window.StagingManager) window.StagingManager.reset();

            currentHistoryLength = 0;
            chatHistory.innerHTML = '';
            lastHistory = [];
            window.lastHistory = [];
            isWaitingForAI = false;
            await pollHistory(true);

            const activeTab = document.getElementById('active-tab-name');
            const activeFile = activeTab?.getAttribute('data-full-path');
            await refreshUI(activeFile);

            // Bug 2 Fix: Force Context Wheel refresh after revert
            if (typeof refreshContextWheel === 'function') refreshContextWheel(true);

            if (result.draft_message) {
                const inputBox = document.getElementById('prompt-input');
                if (inputBox) {
                    inputBox.value = result.draft_message;
                    inputBox.style.height = '0px';
                    const newHeight = Math.min(inputBox.scrollHeight, 200);
                    inputBox.style.height = (newHeight) + 'px';
                    inputBox.style.overflowY = (inputBox.scrollHeight > 200) ? 'auto' : 'hidden';
                    inputBox.focus();
                }
            }
        } else {
            showToast('❌ Undo failed: ' + (result.error || 'Unknown error'), 'error');
        }
    } catch (error) {
        console.error('Undo error:', error);
        showToast('❌ Undo failed: ' + error.message, 'error');
    }
}

// Phase 23: Edit a user message — inline textarea, submit to backend, auto-send
async function editMessage(messageId) {
    // Delegate to shell mode if available
    if (isShellMode && typeof window.editMessage === 'function') {
        return await window.editMessage(messageId);
    }

    // Guard: prevent editing during active streaming
    if (isSending || isWaitingForAI) {
        showToast('Cannot edit while AI is responding', 'warning');
        return;
    }

    const msgEl = document.querySelector('[data-msg-id="' + messageId + '"]');
    if (!msgEl) return;

    const bodyEl = msgEl.querySelector('.msg-body') || msgEl.querySelector('.leading-relaxed');
    if (!bodyEl) return;

    const currentText = (bodyEl.innerText || bodyEl.textContent || '').trim();

    // Already in edit mode? Skip
    if (msgEl.querySelector('.p23-edit-textarea')) return;

    const originalHtml = bodyEl.innerHTML;

    bodyEl.innerHTML = '<div class="p23-edit-container">' +
        '<textarea class="p23-edit-textarea w-full bg-gray-800 border border-blue-500 rounded-lg p-3 text-sm text-gray-200 resize-y focus:outline-none focus:ring-2 focus:ring-blue-500/50" rows="4">' +
        currentText.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;') +
        '</textarea>' +
        '<div class="flex items-center gap-2 mt-2">' +
        '<button class="p23-edit-submit bg-blue-600 hover:bg-blue-500 text-white px-3 py-1.5 rounded text-xs font-medium transition-colors flex items-center gap-1">' +
        '<i class="fa-solid fa-paper-plane"></i> Submit Edit</button>' +
        '<button class="p23-edit-cancel bg-gray-700 hover:bg-gray-600 text-gray-300 px-3 py-1.5 rounded text-xs font-medium transition-colors">Cancel</button>' +
        '<span class="text-[10px] text-gray-500 ml-2">Ctrl+Enter to submit • Esc to cancel</span>' +
        '</div></div>';

    const textarea = bodyEl.querySelector('.p23-edit-textarea');
    const submitBtn = bodyEl.querySelector('.p23-edit-submit');
    const cancelBtn = bodyEl.querySelector('.p23-edit-cancel');

    textarea.focus();
    textarea.setSelectionRange(textarea.value.length, textarea.value.length);

    const cancelEdit = () => { bodyEl.innerHTML = originalHtml; };

    const submitEdit = async () => {
        const newText = textarea.value.trim();
        if (!newText) { showToast('Message cannot be empty', 'error'); return; }
        if (newText === currentText) { cancelEdit(); return; }

        submitBtn.disabled = true;
        cancelBtn.disabled = true;
        textarea.disabled = true;
        submitBtn.innerHTML = '<i class="fa-solid fa-circle-notch fa-spin"></i> Editing...';

        try {
            const response = await fetch('/api/chat/edit', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ message_id: messageId, new_text: newText, chat: currentChat })
            });
            const data = await response.json();

            if (response.ok && data.status === 'success') {
                const filesMsg = data.files_restored > 0 ? ', ' + data.files_restored + ' files restored' : '';
                showToast('Edit applied — ' + data.messages_removed + ' messages removed' + filesMsg, 'success');

                // Phase 29 Bug Fix: Clear staging bar — edited changes are no longer pending
                if (window.StagingManager) window.StagingManager.reset();

                currentHistoryLength = 0;
                chatHistory.innerHTML = '';
                lastHistory = [];
                window.lastHistory = [];

                // Phase 30: Refresh file explorer after edit (files may be restored/deleted)
                window.loadFileTree();

                await pollHistory(true);

                // Bug 2 Fix: Force Context Wheel refresh after edit (before auto-send)
                if (typeof refreshContextWheel === 'function') refreshContextWheel(true);

                // Auto-send the edited message
                // skipUserPersist=true: user message already in chat from /api/chat/edit
                if (typeof window.sendMessageStreaming === 'function') {
                    await window.sendMessageStreaming(newText, null, true);
                } else {
                    const inputBox = document.getElementById('prompt-input');
                    if (inputBox) {
                        inputBox.value = newText;
                        sendMessage();
                    }
                }
            } else {
                throw new Error(data.error || 'Edit failed');
            }
        } catch (error) {
            console.error('[Phase 23] Edit error:', error);
            showToast('Edit failed: ' + error.message, 'error');
            cancelEdit();
        }
    };

    cancelBtn.addEventListener('click', cancelEdit);
    submitBtn.addEventListener('click', submitEdit);
    textarea.addEventListener('keydown', (e) => {
        if (e.key === 'Escape') { e.preventDefault(); cancelEdit(); }
        else if (e.key === 'Enter' && e.ctrlKey) { e.preventDefault(); submitEdit(); }
    });
}

// Phase 23: Regenerate an AI response — remove + restore files + auto-send
async function regenerateMessage(messageId) {
    // Delegate to shell mode if available
    if (isShellMode && typeof window.regenerateMessage === 'function') {
        return await window.regenerateMessage(messageId);
    }

    if (isSending || isWaitingForAI) {
        showToast('Cannot regenerate while AI is responding', 'warning');
        return;
    }

    if (!confirm('🔄 REGENERATE RESPONSE?\n\nThis will:\n• Remove this AI response and all messages after it\n• Restore any file changes made by removed messages\n• Re-send the original prompt for a new response\n\nContinue?')) {
        return;
    }

    try {
        showToast('Regenerating response...', 'info');

        const response = await fetch('/api/chat/regenerate', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ message_id: messageId, chat: currentChat })
        });
        const data = await response.json();

        if (response.ok && data.status === 'success') {
            const filesMsg = data.files_restored > 0 ? ', ' + data.files_restored + ' files restored' : '';
            showToast('Regenerating — ' + data.messages_removed + ' messages removed' + filesMsg, 'success');

            // Phase 29 Bug Fix: Clear staging bar — regenerated changes are no longer pending
            if (window.StagingManager) window.StagingManager.reset();

            currentHistoryLength = 0;
            chatHistory.innerHTML = '';
            lastHistory = [];
            window.lastHistory = [];

            // Phase 30: Refresh file explorer after regenerate (files may be restored/deleted)
            window.loadFileTree();

            await pollHistory(true);

            // Bug 2 Fix: Force Context Wheel refresh after regenerate (before auto-send)
            if (typeof refreshContextWheel === 'function') refreshContextWheel(true);

            // Auto-send the original user message
            // skipUserPersist=true: user message already in chat (regenerate only removed AI msg onwards)
            if (typeof window.sendMessageStreaming === 'function') {
                const targetSelector = document.getElementById('target-selector');
                if (targetSelector) {
                    const regenTarget = data.target || 'windsurf';
                    // Guard: Never route regeneration to a summarizer agent
                    const isSumm = (_cachedAgents || []).some(a => a.id === regenTarget && a.is_summarizer);
                    if (!isSumm) targetSelector.value = regenTarget;
                }
                await window.sendMessageStreaming(data.user_message, null, true);
            } else {
                const inputBox = document.getElementById('prompt-input');
                if (inputBox) {
                    inputBox.value = data.user_message;
                    sendMessage();
                }
            }
        } else {
            throw new Error(data.error || 'Regenerate failed');
        }
    } catch (error) {
        console.error('[Phase 23] Regenerate error:', error);
        showToast('Regenerate failed: ' + error.message, 'error');
    }
}

// CASCADE REVERT: Reverts this message AND all messages after it
async function revertFromIndex(messageIndex) {
    const allEditsToRevert = [];

    for (let i = lastHistory.length - 1; i >= messageIndex; i--) {
        const msg = lastHistory[i];
        if (msg.edits && msg.edits.length > 0) {
            // Add edits in reverse order within each message too
            for (let j = msg.edits.length - 1; j >= 0; j--) {
                allEditsToRevert.push(msg.edits[j]);
            }
        }
    }

    if (allEditsToRevert.length === 0) {
        if (typeof showToast === 'function') showToast('No edits found to revert', 'info');
        return;
    }

    const fileList = [...new Set(allEditsToRevert.map(e => e.file))].join(', ');
    const count = allEditsToRevert.length;

    if (!confirm(`This will revert ${count} edit(s) in: ${fileList}\n\nAll changes from this point forward will be undone. Continue?`)) {
        return;
    }

    let successCount = 0;
    let failCount = 0;

    for (const edit of allEditsToRevert) {
        try {
            // Build request body - supports both diff-based and file deletion
            const requestBody = { file: edit.file };
            if (edit.action === 'delete') {
                requestBody.action = 'delete';
            } else {
                requestBody.old_string = edit.old_string;
                requestBody.new_string = edit.new_string;
            }

            const response = await fetch('/api/revert', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ ...requestBody, chat: currentChat })
            });

            if (response.ok) {
                successCount++;
            } else {
                failCount++;
                const error = await response.json();
                console.error('Revert failed:', edit.file, error.error);
            }
        } catch (error) {
            failCount++;
            console.error('Revert failed:', edit.file, error.message);
        }
    }

    if (failCount === 0) {
        showToast(`✅ Reverted ${successCount} edit(s)!`, 'success');
    } else {
        showToast(`⚠️ Reverted ${successCount}, ${failCount} failed`, 'error');
    }

    // Refresh UI after revert (file tree + active editor)
    const activeTab = document.getElementById('active-tab-name');
    const activeFile = activeTab?.getAttribute('data-full-path');
    await refreshUI(activeFile);

    // Force full re-render of chat (to update diff views)
    currentHistoryLength = 0;
    isWaitingForAI = false;
    await pollHistory(true);
}

export { revertToMessage, executeRevert, editMessage, regenerateMessage, revertFromIndex };
