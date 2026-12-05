/**
 * thought-stream.js -- onThoughtStart/Update/End callbacks extracted from sendMessageStreaming.
 * Sprint 11 Wave 1B Task 2b.
 */

/**
 * Handle the start of a thought bubble block.
 *
 * @param {import('../stream-state.js').StreamState} state
 * @param {object} event
 */
function thoughtStart(state, event) {
    // Phase 24: Dismiss typing indicator on first content signal
    if (!state.typingIndicatorDismissed && window.ScrollManager) {
        window.ScrollManager.hideTypingIndicator();
        state.typingIndicatorDismissed = true;
    }
    // Phase 28: Flush streaming text before thought insertion
    if (state.streamRenderer) state.streamRenderer.flush();
    // PHASE 06.1C: Template parity with index.html (chevron, duration, proper styling)
    const details = document.createElement('details');
    details.className = 'thought-accordion bg-slate-800/50 border border-slate-700 rounded-lg my-2 overflow-hidden';
    details.open = true;
    details.dataset.thoughtStart = Date.now();  // Store start time on DOM element
    // Sprint 12.7 HOTFIX-thinking-markdown (LA verbatim 2026-05-22): regular
    // chat content renders via StreamingMarkdownRenderer (live markdown +
    // paragraphs + lists + code blocks).  Thought content was using raw
    // textContent + whitespace-pre-wrap which can't render Markdown
    // structure.  When Gemini emits reasoning as inline-formatted text
    // (bullets without newlines, **bold** markers, etc.), it appeared as
    // one wall of text -- LA-reported regression with screenshot evidence.
    // Drop the whitespace-pre-wrap; the markdown renderer produces real
    // <p>/<ul>/<strong> structure that matches the regular chat feel.
    details.innerHTML = `
        <summary class="flex items-center gap-2 px-3 py-2 cursor-pointer hover:bg-slate-700/50 text-xs text-gray-400">
            <i class="fa-solid fa-brain text-purple-400"></i>
            <span class="thought-label">Thinking...</span>
            <span class="thought-duration text-gray-600 ml-auto"></span>
            <i class="fa-solid fa-chevron-down text-gray-600 transition-transform"></i>
        </summary>
        <div class="thought-body thought-content px-3 py-2 text-xs text-gray-500 border-t border-slate-700/50 max-h-48 overflow-y-auto"></div>
    `;
    state.contentDiv.appendChild(details);
    details.classList.add('animate-pulse');
    const thoughtBody = details.querySelector('.thought-body');
    state.currentThoughtDiv = thoughtBody;
    // Create a per-thought markdown renderer, mirroring the regular
    // chat path (stream-controller.js:219 StreamingMarkdownRenderer.create
    // on initialBubble.contentDiv).  Stored on state so thoughtUpdate +
    // thoughtEnd can find it.
    if (window.StreamingMarkdownRenderer && thoughtBody) {
        // suppressWave: the streaming wave ("AI is working" indicator) belongs ONLY
        // in the main chat stream, never inside the thought bubble. We still want the
        // markdown renderer here for live reasoning formatting -- just not the wave.
        // (2026-06-04 LA bugfix: a duplicate wave was rendering inside thought bubbles.)
        state.currentThoughtRenderer = window.StreamingMarkdownRenderer.create(thoughtBody, { suppressWave: true });
    } else {
        state.currentThoughtRenderer = null;
    }
    // Phase 28: Resume streaming text segment after thought insertion
    if (state.streamRenderer) state.streamRenderer.resume();
}

/**
 * Append a chunk to the active thought bubble.
 *
 * Routes through StreamingMarkdownRenderer (same renderer the regular
 * chat content uses) so the structure of reasoning content matches the
 * structure of normal replies -- markdown headings, bullet lists, code
 * blocks, and bold/italic all render correctly.  This fixes the Gemini
 * "wall of text" regression LA reported 2026-05-22: Gemini emits
 * reasoning with Markdown-flavored formatting but no \n between bullets;
 * a Markdown renderer recognizes the structure and produces line breaks
 * even when the source is single-line.
 *
 * Falls back to raw textContent append when the renderer isn't available
 * (defensive: StreamingMarkdownRenderer is a module-load global so this
 * should never fire in practice, but the guard preserves correctness
 * if the renderer fails to attach).
 *
 * @param {import('../stream-state.js').StreamState} state
 * @param {string} chunk
 */
function thoughtUpdate(state, chunk) {
    if (!chunk) return;
    if (state.currentThoughtRenderer) {
        state.currentThoughtRenderer.appendDelta(chunk);
    } else if (state.currentThoughtDiv) {
        state.currentThoughtDiv.textContent += chunk;
    }
    if (window.ScrollManager) window.ScrollManager.onContentAdded();
}

/**
 * Close the active thought bubble and record its duration.
 *
 * @param {import('../stream-state.js').StreamState} state
 * @param {object} event
 */
function thoughtEnd(state, event) {
    if (state.currentThoughtDiv) {
        const details = state.currentThoughtDiv.closest('details');
        // Finalize the markdown renderer (commits any pending fenced-code
        // segment, hides the streaming cursor, etc.) BEFORE updating the
        // duration label.  Order matters because finalize() mutates the
        // .thought-body innerHTML and we want the duration update to
        // hit the post-finalize DOM.
        if (state.currentThoughtRenderer) {
            try { state.currentThoughtRenderer.finalize(); } catch (_e) { /* non-fatal */ }
            try { state.currentThoughtRenderer.destroy(); } catch (_e) { /* non-fatal */ }
            state.currentThoughtRenderer = null;
        }
        // PHASE 06.1C: Use backend-provided duration, fallback to DOM-stored start time
        let duration;
        if (event && event.duration !== undefined) {
            duration = event.duration;  // Backend-provided duration
        } else {
            const startTime = parseInt(details.dataset.thoughtStart, 10);
            duration = startTime ? ((Date.now() - startTime) / 1000).toFixed(1) : 0;
        }
        const label = details.querySelector('.thought-label');
        const durationSpan = details.querySelector('.thought-duration');
        if (label) label.textContent = `Thought for ${duration}s`;
        if (durationSpan) durationSpan.textContent = `${duration}s`;
        delete details.dataset.thoughtStart;  // Cleanup
        details.classList.remove('animate-pulse');
        details.open = false;
        state.currentThoughtDiv = null;
    }
}

/**
 * Named-object bundle for the three thought-stream callbacks.
 */
export const thoughtHandlers = {
    start: thoughtStart,
    update: thoughtUpdate,
    end: thoughtEnd,
};
