/**
 * text-stream.js -- onText callback extracted from sendMessageStreaming.
 * Sprint 11 Wave 1B Task 2b.
 */

/**
 * Handle an incoming text chunk during streaming.
 *
 * @param {import('../stream-state.js').StreamState} state
 * @param {string} chunk
 */
export function textHandler(state, chunk) {
    // Phase 24: Dismiss typing indicator on first text chunk
    if (!state.typingIndicatorDismissed && window.ScrollManager) {
        window.ScrollManager.hideTypingIndicator();
        state.typingIndicatorDismissed = true;
    }
    state.rawFullText += chunk;  // Preserve [!slug] tags for relay detection
    const visibleChunk = (typeof window.getShowControlTagsSnapshot === 'function' ? window.getShowControlTagsSnapshot() : false)
        ? chunk
        : (typeof window.stripControlTagsForDisplay === 'function' ? window.stripControlTagsForDisplay(chunk) : chunk);
    state.fullText += visibleChunk;
    // Phase 28: Live markdown rendering during streaming
    if (state.streamRenderer) {
        state.streamRenderer.appendDelta(visibleChunk);
    } else {
        // Fallback: raw span-append (pre-Phase 28 behavior)
        const span = document.createElement('span');
        span.textContent = visibleChunk;
        state.contentDiv.appendChild(span);
    }
    // Phase 24: Notify scroll manager of streaming content
    if (window.ScrollManager) window.ScrollManager.onContentAdded();
    // T1.6 RC2c: Live Context Wheel update during streaming (5s debounce)
    if (typeof window.refreshContextWheel === 'function') window.refreshContextWheel();
}

/**
 * opus55bridge-b: progress notes -- the sentence or two a model writes between
 * tool calls for the person watching (Opus 5.5 returns them as progress-update
 * thinking blocks; the engine re-types them as progress_delta). They show
 * where narration between tool calls has always shown: as chat text, in their
 * own paragraph, ahead of the tool card they introduce. No new widget -- the
 * same streaming renderer the reply uses. They are NOT added to rawFullText,
 * so a note can never trigger relay-tag detection.
 */
function _sealSegment(state) {
    if (state.streamRenderer) {
        state.streamRenderer.flush();
        state.streamRenderer.resume();
    }
}

export const progressHandlers = {
    start(state) {
        if (!state.typingIndicatorDismissed && window.ScrollManager) {
            window.ScrollManager.hideTypingIndicator();
            state.typingIndicatorDismissed = true;
        }
        _sealSegment(state);
        if (state.fullText) state.fullText += '\n\n';
    },
    update(state, chunk) {
        if (!chunk) return;
        state.fullText += chunk;
        if (state.streamRenderer) {
            state.streamRenderer.appendDelta(chunk);
        } else {
            const span = document.createElement('span');
            span.textContent = chunk;
            state.contentDiv.appendChild(span);
        }
        if (window.ScrollManager) window.ScrollManager.onContentAdded();
    },
    end(state) {
        _sealSegment(state);
        state.fullText += '\n\n';
    },
};
