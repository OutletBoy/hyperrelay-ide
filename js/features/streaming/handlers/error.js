import { StreamState } from '../stream-state.js';
import { actions } from '../../../core/state.js';

/**
 * errorHandler -- handles agent service and stream errors.
 *
 * Closure variables threaded through state:
 *   streamRenderer       -> state.streamRenderer (mutated: finalize/destroy/null)
 *   activeBubbleId       -> state.activeBubbleId
 *   contentDiv           -> state.contentDiv
 *   currentSessionId     -> state.currentSessionId
 *
 * app.js module-level variables referenced (StreamState field gaps -- note for Task 1B-3):
 *   agenticStopRequested -> state.agenticStopRequested (NOT yet in StreamState)
 *   statusIndicator      -> state.statusIndicator      (NOT yet in StreamState)
 *   activeAgenticSessionId -- mutated via window.activeAgenticSessionId
 *
 * @param {StreamState} state
 * @param {Error} err
 */
export function errorHandler(state, err) {
    console.error('Agent Service Error:', err);
    // Phase 28: Finalize streaming renderer on error (preserves partial rendered content)
    if (state.streamRenderer) { state.streamRenderer.finalize(); state.streamRenderer.destroy(); state.streamRenderer = null; }
    if (state.agenticStopRequested) {
        try {
            actions.setSending(false);
        } catch (e) {
        }
        try {
            if (typeof window.setStreamingState === 'function') window.setStreamingState(false);
        } catch (e) {
        }
        {
            const streamEl = document.getElementById(state.activeBubbleId);
            if (streamEl) {
                const streamingIndicator = streamEl.querySelector('.streaming-indicator');
                const revertActions = streamEl.querySelector('.revert-actions');
                if (streamingIndicator) streamingIndicator.classList.add('hidden');
                if (revertActions) revertActions.classList.remove('hidden');
            }
        }
        return;
    }
    if (err && err.heartbeatActive) {
        if (typeof window.showToast === 'function') window.showToast(err.message, 'warning');
        {
            const streamEl = document.getElementById(state.activeBubbleId);
            if (streamEl) {
                const streamingIndicator = streamEl.querySelector('.streaming-indicator');
                const revertActions = streamEl.querySelector('.revert-actions');
                if (streamingIndicator) streamingIndicator.classList.add('hidden');
                if (revertActions) revertActions.classList.remove('hidden');
            }
        }
        actions.setSending(false);
        actions.setStreaming(false);
        if (typeof window.setStreamingState === 'function') window.setStreamingState(false);
        if (window.StagingManager) window.StagingManager.setStreaming(false);
        window.activeAgenticSessionId = null;
        setTimeout(() => {
            console.log('[06.1B] Heartbeat-active rejection reconciliation - syncing with server');
            if (typeof window.pollHistory === 'function') window.pollHistory();
        }, 150);
        return;
    }
    // Phase 27: Inline error card (preserves partial content -- Invariant C)
    if (window.ErrorHandler && state.contentDiv) {
        const classified = window.ErrorHandler.classifyError(err, null, 'streaming');
        const capturedSessionId = state.currentSessionId;
        window.ErrorHandler.renderErrorCard(classified, function () {
            return window.sendMessageStreaming(null, capturedSessionId);
        }, state.contentDiv);
    } else {
        state.contentDiv.innerHTML += `<div class="text-red-500 mt-2">Error: ${err.message}</div>`;
    }
    actions.setSending(false);
    actions.setStreaming(false); // PHASE 9.8: Resume pollHistory on error
    if (typeof window.setStreamingState === 'function') window.setStreamingState(false);
    // Phase 29: Re-enable reject buttons on error
    if (window.StagingManager) window.StagingManager.setStreaming(false);
    window.activeAgenticSessionId = null;
    if (state.statusIndicator) state.statusIndicator.setDisconnected(err.message);

    // PHASE 06.1B: Post-error reconciliation
    setTimeout(() => {
        console.log('[06.1B] Post-error reconciliation - syncing with server');
        if (typeof window.pollHistory === 'function') window.pollHistory();
    }, 500);
}
