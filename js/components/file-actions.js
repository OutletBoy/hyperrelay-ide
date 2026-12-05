// ================================================================
// T6.8b — File Actions (Save, Patch, Undo)
// Extracted from index.html lines 4589–4947
// ================================================================

// State var (moved from inline script — only used by saveFile)
const activeWrites = new Map();  // filepath -> Promise

// Phase 27: Granular Undo - Revert a specific file change
async function undoGranularChange(filepath, messageId, buttonElement) {
    console.log('[GRANULAR UNDO] Reverting file:', filepath, 'from message:', messageId);

    // Save the data-content attribute if this is a file widget
    const savedContent = buttonElement.getAttribute('data-content');

    // Visual feedback
    buttonElement.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> Reverting...';
    buttonElement.disabled = true;

    try {
        const response = await fetch('/api/checkpoints/undo', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                message_id: messageId,
                file_path: filepath
            })
        });

        const result = await response.json();

        if (response.ok && result.status === 'success') {
            console.log('[GRANULAR UNDO] Success:', result.message);
            window.showToast(`✅ Reverted ${filepath}`, 'success');

            // Clear state — use card's data-widget-id to match the ID used during rendering
            // (SequentialRenderer adds -part-N suffix that generateWidgetId won't reproduce)
            const card = buttonElement.closest('.patch-card, .file-widget, .file-block');
            const cardWidgetId = card?.getAttribute('data-widget-id');
            if (cardWidgetId) {
                window.clearWidgetState(cardWidgetId);
            } else {
                // Fallback: try both types with regenerated IDs
                window.clearWidgetState(window.generateWidgetId('patch', messageId, filepath));
                window.clearWidgetState(window.generateWidgetId('file', messageId, filepath));
            }

            // Simple fix: Restore original button + add "Reverted" badge
            const isPatchWidget = buttonElement.classList.contains('undo-patch-btn');
            const parent = buttonElement.parentElement;

            // CRITICAL: Remove any old "Reverted" spans from previous undo cycles
            const oldRevertedSpans = parent.querySelectorAll('span.text-green-400');
            oldRevertedSpans.forEach(span => {
                if (span.textContent.includes('Reverted')) {
                    span.remove();
                }
            });

            if (isPatchWidget) {
                // For patches: get encoded search/replace from hidden divs
                const encodedSearch = card.querySelector('.patch-search-data')?.textContent || '';
                const encodedReplace = card.querySelector('.patch-replace-data')?.textContent || '';
                const safeFilepath = filepath.replace(/"/g, '&quot;').replace(/'/g, '&#39;');

                buttonElement.outerHTML = `
                    <span class="text-xs text-green-400 mr-2"><i class="fa-solid fa-check"></i> Reverted</span>
                    <button class="apply-patch-btn text-xs bg-gray-600 hover:bg-gray-500 text-white px-3 py-1 rounded transition-all"
                        data-filepath="${safeFilepath}"
                        data-encoded-search="${encodedSearch}"
                        data-encoded-replace="${encodedReplace}"
                        data-message-id="${messageId}"
                        title="Reapply this specific file change">
                        <i class="fa-solid fa-wand-magic-sparkles"></i> Reapply Patch
                    </button>
                `;
            } else {
                // For files: restore Save button with content
                buttonElement.outerHTML = `
                    <span class="text-xs text-green-400 mr-2"><i class="fa-solid fa-check"></i> Reverted</span>
                    <button class="file-save-btn" 
                        onclick="saveFile('${filepath}', '${messageId}', this)" 
                        data-content="${savedContent}"
                        title="Click to save this file">
                        <i class="fa-solid fa-check"></i> Accept & Save
                    </button>
                `;
            }

            // Refresh UI
            const activeTab = document.getElementById('active-tab-name');
            const activeFile = activeTab?.getAttribute('data-full-path');
            await window.refreshUI(activeFile);

        } else {
            console.error('[GRANULAR UNDO] Failed:', result.error);
            window.showToast(`❌ Undo failed: ${result.error}`, 'error');
            buttonElement.innerHTML = '<i class="fa-solid fa-rotate-left"></i> Undo Change';
            buttonElement.disabled = false;
        }

    } catch (error) {
        console.error('[GRANULAR UNDO] Error:', error);
        window.showToast(`❌ Undo error: ${error.message}`, 'error');
        buttonElement.innerHTML = '<i class="fa-solid fa-rotate-left"></i> Undo Change';
        buttonElement.disabled = false;
    }
}

// Save file to disk when button is clicked
// Phase 28: Updated to accept messageId and use centralized state manager
async function saveFile(filepath, messageId, buttonElement) {
    // PHASE 1.2: DOUBLE-SAVE RACE CONDITION PREVENTION
    // If a write is already in flight for this file, block the duplicate
    if (activeWrites.has(filepath)) {
        console.log(`[PHASE 1.2] Blocking duplicate write to: ${filepath}`);
        return;  // Silently ignore - first request will handle it
    }

    // Retrieve the content from data attribute
    const rawContent = decodeURIComponent(buttonElement.getAttribute('data-content'));

    // Visual Feedback
    buttonElement.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> Saving...';
    buttonElement.disabled = true;
    buttonElement.style.background = '#666';

    // Mark this file as having an active write
    const writePromise = (async () => {
        try {
            // STEP 1: Fetch OLD content BEFORE saving (for revert tracking)
            let oldContent = '';
            try {
                const oldResponse = await fetch(`/api/files/read?path=${encodeURIComponent(filepath)}`);
                if (oldResponse.ok) {
                    const oldData = await oldResponse.json();
                    oldContent = oldData.content || '';
                }
            } catch (e) {
                console.log('New file - no old content');
            }

            // STEP 2: Save the new content WITH MESSAGE_ID for checkpoint
            // Phase 28: messageId now passed as parameter
            console.log('[CHECKPOINT] Saving file with message_id:', messageId);

            const response = await (window.hrProjectFetch || fetch)('/api/files/write', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    filename: filepath,
                    content: rawContent,
                    message_id: messageId  // CRITICAL: Send message_id for checkpoint
                })
            });

            // Check response.ok BEFORE parsing JSON to avoid parse errors on 404
            if (!response.ok) {
                let errorMsg = `HTTP ${response.status}`;
                try {
                    const errData = await response.json();
                    errorMsg = errData.error || errorMsg;
                } catch (e) { /* Non-JSON response */ }
                throw new Error(errorMsg);
            }

            const result = await response.json();

            if (response.ok) {

                // Phase 28: Save state using centralized manager
                // BUG-2/4 FIX: Use card's data-widget-id to match rendering path
                const fileCard = buttonElement.closest('.file-widget, .file-block');
                const widgetId = fileCard?.getAttribute('data-widget-id') || window.generateWidgetId('file', messageId, filepath);
                window.setWidgetState(widgetId, 'applied');
                console.log('[Phase 28] File state saved:', widgetId);

                // Replace with Undo Change button
                buttonElement.innerHTML = '<i class="fa-solid fa-rotate-left"></i> Undo Change';
                buttonElement.style.background = '#6b7280';
                buttonElement.disabled = false;
                buttonElement.className = 'undo-file-btn text-xs bg-gray-600 hover:bg-gray-500 text-white px-3 py-1 rounded transition-all';
                // BUG-3 FIX: Sync data attributes so event delegation uses the same
                // messageId that created the checkpoint (avoids partId mismatch)
                buttonElement.setAttribute('data-message-id', messageId);
                buttonElement.setAttribute('data-filepath', filepath);
                buttonElement.onclick = function () { undoGranularChange(filepath, messageId, this); };
                buttonElement.title = 'Revert this specific file change';

                // STEP 3: Track the edit for revert functionality
                try {
                    await fetch('/api/track_edit', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({
                            chat: window.currentChat,
                            file: filepath,
                            old_string: oldContent,
                            new_string: rawContent
                        })
                    });
                    console.log('[REVERT] Edit tracked for', filepath);
                } catch (e) {
                    console.warn('Could not track edit for revert:', e);
                }

                // Refresh UI after file save
                await window.refreshUI(filepath);
                window.showToast(' File saved successfully', 'success');

                // Phase 32: Check if manual relay should trigger
                if (messageId) {
                    await window.checkManualRelayTrigger(messageId);
                }
            } else {
                if (typeof window.showToast === 'function') window.showToast('Error saving file: ' + result.error, 'error');
                buttonElement.innerHTML = '<i class="fa-solid fa-xmark"></i> Retry';
                buttonElement.style.background = '#ef4444';
                buttonElement.disabled = false;
            }
        } catch (err) {
            console.error(err);
            if (typeof window.showToast === 'function') window.showToast('Network error occurred', 'error');
            buttonElement.innerHTML = '<i class="fa-solid fa-xmark"></i> Retry';
            buttonElement.style.background = '#ef4444';
            buttonElement.disabled = false;
        } finally {
            // PHASE 1.2: Clear the active write flag when done
            activeWrites.delete(filepath);
        }
    })();

    // Track this write operation
    activeWrites.set(filepath, writePromise);
}

// Apply patch to file using Atomic Diff (Phase 4)
// REFACTORED: Better logging, alerts, and handles pre-decoded or encoded input
// Phase 28: Updated to accept messageId and use centralized state manager
async function applyPatch(filepath, searchBlock, replaceBlock, messageId, buttonElement, isAutoMode = false) {
    console.log('[PATCH] Applying patch to:', filepath, '(Auto:', isAutoMode + ')');

    // CRITICAL FIX: Decode URL-encoded blocks before sending to server
    // The blocks come from onclick handlers as encodeURIComponent'd strings
    let decodedSearch = searchBlock;
    let decodedReplace = replaceBlock;

    try {
        // Check if the block looks URL-encoded (contains %20, %3C, etc.)
        if (searchBlock.includes('%')) {
            decodedSearch = decodeURIComponent(searchBlock);
            console.log('[PATCH] Decoded search block from URL encoding');
        }
        if (replaceBlock.includes('%')) {
            decodedReplace = decodeURIComponent(replaceBlock);
            console.log('[PATCH] Decoded replace block from URL encoding');
        }
    } catch (decodeErr) {
        console.warn('[PATCH] Decode failed, using original:', decodeErr);
    }

    console.log('[PATCH] Search block length:', decodedSearch.length);
    console.log('[PATCH] Replace block length:', decodedReplace.length);

    // Visual Feedback
    buttonElement.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> Applying...';
    buttonElement.disabled = true;
    buttonElement.style.background = '#666';

    // Find the status div and patch card
    const patchCard = buttonElement.closest('.patch-card');
    const statusDiv = patchCard?.querySelector('.patch-status');

    // Phase 28: messageId now passed as parameter
    console.log('[CHECKPOINT] Applying patch with message_id:', messageId);

    try {
        console.log('[PATCH] Sending request to /api/files/patch');
        const response = await (window.hrProjectFetch || fetch)('/api/files/patch', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                path: filepath,
                search: decodedSearch,
                replace: decodedReplace,
                message_id: messageId  // CRITICAL: Send message_id for checkpoint
            })
        });

        const result = await response.json();
        console.log('[PATCH] Server response:', result);

        if (response.ok && result.status === 'success') {
            console.log('[PATCH] Success!');

            // Phase 28: Save state using centralized manager
            // BUG-2/4 FIX: Use card's data-widget-id to match rendering path
            const widgetId = patchCard?.getAttribute('data-widget-id') || window.generateWidgetId('patch', messageId, filepath);
            window.setWidgetState(widgetId, 'applied');
            console.log('[Phase 28] Patch state saved:', widgetId);

            // Replace with Undo Change button
            buttonElement.innerHTML = '<i class="fa-solid fa-rotate-left"></i> Undo Change';
            buttonElement.style.background = '#6b7280';
            buttonElement.disabled = false;
            buttonElement.className = 'undo-patch-btn text-xs bg-gray-600 hover:bg-gray-500 text-white px-3 py-1 rounded transition-all';
            // BUG-3 FIX: Sync data attributes so event delegation uses the same
            // messageId that created the checkpoint (avoids partId mismatch)
            buttonElement.setAttribute('data-message-id', messageId);
            buttonElement.setAttribute('data-filepath', filepath);
            buttonElement.onclick = function () { undoGranularChange(filepath, messageId, this); };
            buttonElement.title = 'Revert this specific file change';

            if (statusDiv) {
                statusDiv.classList.remove('hidden');
                statusDiv.innerHTML = `<span class="text-green-400"><i class="fa-solid fa-check mr-1"></i>Patch applied successfully! (${result.replacements} replacement(s), new size: ${result.new_size} bytes)</span>`;
            }

            window.showToast('✓ Patch applied to ' + filepath, 'success');

            // Refresh UI after patch
            await window.refreshUI(filepath);

            // Phase 32: Check if manual relay should trigger
            if (!isAutoMode && messageId) {
                await window.checkManualRelayTrigger(messageId);
            }

            return { success: true, message: 'Patch applied successfully' }; // v5.0.3 Return
        } else {
            console.error('[PATCH] Failed:', result.message);
            buttonElement.innerHTML = '<i class="fa-solid fa-xmark"></i> Failed';
            buttonElement.style.background = '#ef4444';
            buttonElement.disabled = false;

            const errorMsg = result.message || 'Patch failed - unknown error';

            if (statusDiv) {
                statusDiv.classList.remove('hidden');
                statusDiv.innerHTML = `<span class="text-red-400"><i class="fa-solid fa-exclamation-triangle mr-1"></i>Failed: ${errorMsg}</span>`;
            }

            // Mark card as failed for Auto-Pilot (prevent re-execution)
            if (patchCard && isAutoMode) {
                patchCard.setAttribute('data-failed', 'true');
            }

            window.showToast('✗ Patch failed: ' + errorMsg.substring(0, 80), 'error');

            // Only show blocking alert in manual mode
            if (!isAutoMode) {
                if (typeof window.showToast === 'function') window.showToast('Patch failed: ' + filepath + ' — ' + errorMsg, 'error');
            } else {
                console.error('[AUTO-PILOT] Patch Failed:', filepath, errorMsg);
            }

            return { success: false, message: errorMsg }; // v5.0.3 Return
        }
    } catch (err) {
        console.error('[PATCH] Network error:', err);
        buttonElement.innerHTML = '<i class="fa-solid fa-xmark"></i> Error';
        buttonElement.disabled = false;

        if (statusDiv) {
            statusDiv.classList.remove('hidden');
            statusDiv.innerHTML = `<span class="text-red-400"><i class="fa-solid fa-exclamation-triangle mr-1"></i>Network error occurred</span>`;
        }

        // Mark card as failed for Auto-Pilot
        if (patchCard && isAutoMode) {
            patchCard.setAttribute('data-failed', 'true');
        }

        // Only show blocking alert in manual mode
        if (!isAutoMode) {
            if (typeof window.showToast === 'function') window.showToast('Patch failed: Network error — ' + err.message, 'error');
        } else {
            console.error('[AUTO-PILOT] Network error:', err.message);
        }

        return { success: false, message: err.message }; // v5.0.3 Return
    }
}

// ── Window Exposures ──
window.undoGranularChange = undoGranularChange;
window.saveFile = saveFile;
window.applyPatch = applyPatch;

// ── Exports ──
export { undoGranularChange, saveFile, applyPatch };
