/**
 * staging-flush.js
 * Handler for staging_flush events emitted by the Rebuild engine.
 *
 * Receives auto-accept notifications from the backend and:
 *   - Stores undo metadata in window globals for late-rendering diff widgets (Invariant H).
 *   - Marks currently-rendered diff widgets as auto-accepted via DiffViewer.
 *   - Updates StagingManager pending count.
 *   - Shows toast notifications for accepted/failed files.
 *   - Refreshes the file explorer and active editor tab after writes land on disk.
 *
 * NOTE: This handler does not read StreamState at runtime.
 * The `state` parameter is present for interface consistency with other handlers.
 */

/**
 * @param {import('../stream-state.js').StreamState} state -- not used at runtime; present for interface parity
 * @param {Object} event -- staging_flush payload from the backend
 * @param {string} [event.reason]
 * @param {number} [event.accepted_count]
 * @param {string[]} [event.accepted_files]
 * @param {Object[]} [event.accepted_records]
 * @param {Object} [event.undo_map]
 * @param {Object} [event.undo_map_by_call_id]
 * @param {string[]} [event.errors]
 * @param {string} [event.from_agent]
 * @param {string|null} [event.to_slug]
 */
export function stagingFlushHandler(state, event) {
    // Phase 29.1: Auto-accept notification from backend
    const reason = event.reason || 'unknown';
    const acceptedCount = event.accepted_count || 0;
    const acceptedFiles = event.accepted_files || [];
    const acceptedRecords = Array.isArray(event.accepted_records) ? event.accepted_records : [];
    const undoMap = event.undo_map || {};
    const undoMapByCallId = event.undo_map_by_call_id || {};
    const errors = event.errors || [];
    const fromAgent = event.from_agent || 'AI';
    const toSlug = event.to_slug || null;

    console.log(`[Phase 29.1] staging_flush: ${acceptedCount} files (reason=${reason}, from=${fromAgent})`);

    // Store globally for late-rendering diff widgets (Invariant H)
    if (!window._stagingFlushData) window._stagingFlushData = {};
    for (const [key, meta] of Object.entries(undoMap)) {
        window._stagingFlushData[key] = meta;
    }

    // Canonical per-change map (no filepath collisions)
    if (!window._stagingFlushDataByCallId) window._stagingFlushDataByCallId = {};
    for (const [callId, meta] of Object.entries(undoMapByCallId)) {
        if (callId) window._stagingFlushDataByCallId[callId] = meta;
    }

    // Update all currently-rendered diff widgets that match flushed changes.
    // Prefer call_id mapping to avoid same-file collisions.
    if (window.DiffViewer && typeof window.DiffViewer.markAutoAccepted === 'function') {
        if (acceptedRecords.length > 0) {
            const stagedWidgets = document.querySelectorAll('.diff-widget.diff-staged[data-staging-filepath]');
            for (const rec of acceptedRecords) {
                const recFilepath = rec.filepath || '';
                const recCallId = rec.call_id || rec.checkpoint_msg_id || '';
                const recUndoMeta =
                    (recCallId && undoMapByCallId[recCallId]) ||
                    (recFilepath && undoMap[recFilepath]) ||
                    rec || {};

                if (recCallId) {
                    window._stagingFlushDataByCallId[recCallId] = {
                        filepath: recFilepath,
                        resolved_path: recUndoMeta.resolved_path || rec.resolved_path || '',
                        checkpoint_msg_id: recUndoMeta.checkpoint_msg_id || rec.checkpoint_msg_id || recCallId,
                        call_id: recCallId,
                    };
                }

                stagedWidgets.forEach(widget => {
                    const acceptBtn = widget.querySelector('.diff-accept-btn');
                    const rejectBtn = widget.querySelector('.diff-reject-btn');
                    const widgetCallId =
                        (acceptBtn && acceptBtn.dataset ? acceptBtn.dataset.callId : '') ||
                        (rejectBtn && rejectBtn.dataset ? rejectBtn.dataset.callId : '');
                    const widgetFilepath = widget.getAttribute('data-staging-filepath') || '';
                    if ((recCallId && widgetCallId === recCallId) || (!recCallId && recFilepath && widgetFilepath === recFilepath)) {
                        window.DiffViewer.markAutoAccepted(widget, recUndoMeta);
                    }
                });
            }
        } else {
            // Backward-compatible fallback for older event payloads
            for (const filepath of acceptedFiles) {
                const widgets = document.querySelectorAll(`[data-staging-filepath="${filepath}"]`);
                widgets.forEach(widget => {
                    window.DiffViewer.markAutoAccepted(widget, undoMap[filepath] || {});
                });
            }
        }
    }

    // Update StagingManager pending count
    if (window.StagingManager && typeof window.StagingManager.onAutoAccept === 'function') {
        window.StagingManager.onAutoAccept(acceptedCount, acceptedFiles);
    }

    // Toast notification
    if (acceptedCount > 0 && typeof window.showToast === 'function') {
        let label;
        if (reason === 'handoff') {
            label = `Auto-accepted ${acceptedCount} file${acceptedCount > 1 ? 's' : ''} for handoff${toSlug ? ' to ' + toSlug : ''}`;
        } else if (reason === 'handoff_chain_completion') {
            label = `Auto-accepted ${acceptedCount} file${acceptedCount > 1 ? 's' : ''} (chain complete)`;
        } else {
            label = `Auto-accepted ${acceptedCount} file${acceptedCount > 1 ? 's' : ''} (Auto-Pilot)`;
        }
        window.showToast(label, 'success');
    }
    if (errors.length > 0 && typeof window.showToast === 'function') {
        window.showToast(`${errors.length} file${errors.length > 1 ? 's' : ''} failed to auto-accept`, 'warning');
    }

    // Phase 30: Refresh file explorer + editor after auto-accept writes files to disk
    if (acceptedCount > 0) {
        // Refresh file tree once (covers all new/modified files)
        if (typeof window.loadFileTree === 'function') window.loadFileTree();
        // Check if ANY accepted file is currently open in the editor
        var activeTab = document.getElementById('active-tab-name');
        var activeFile = activeTab ? activeTab.getAttribute('data-full-path') : null;
        if (activeFile && typeof window.openFileInEditor === 'function') {
            var normActive = activeFile.replace(/\\/g, '/').toLowerCase();
            for (var ai = 0; ai < acceptedFiles.length; ai++) {
                var normAccepted = (acceptedFiles[ai] || '').replace(/\\/g, '/').toLowerCase();
                if (normActive === normAccepted ||
                    normActive.endsWith('/' + normAccepted) ||
                    normAccepted.endsWith('/' + normActive.split('/').pop())) {
                    window.openFileInEditor(activeFile);
                    break;
                }
            }
        }
    }
}
