/**
 * session-lifecycle.js
 * Handlers for session-scoped lifecycle events: session start, agent done,
 * stream done, and agent swap. Extracted from js/app.js sendMessageStreaming.
 *
 * Exports: sessionStartHandler, agentDoneHandler, doneHandler, agentSwapHandler
 */

import { actions } from '../../../core/state.js';
import { ChatRenderer, modelOf, relabelTurn } from '../../../ui/chat-render.js';

// ---------------------------------------------------------------------------
// sessionStartHandler
// Corresponds to onSessionStart in app.js (lines 1700-1740).
// Updates session/agent identity fields, syncs the bubble label, and
// dispatches the hyperrelay:agent-identity event.
// ---------------------------------------------------------------------------
export function sessionStartHandler(state, event) {
    // Backend sends snake_case (session_id, agent_id, agent_name).
    // Read both variants for robustness.
    const evtSessionId = event.session_id || event.sessionId;
    const evtAgentId = event.agent_id || event.agentId;
    const evtAgentName = event.agent_name || event.agentName;
    console.log('[App] Session started with agent:', evtAgentName, 'session:', evtSessionId);

    state.currentSessionId = evtSessionId || state.currentSessionId;
    window.activeAgenticSessionId = state.currentSessionId;

    // Persist for post-refresh recovery
    try { localStorage.setItem('lastAgenticSessionId', window.activeAgenticSessionId); } catch (_) { }

    state.activeAgentId = evtAgentId || state.activeAgentId;
    state.activeAgentName = evtAgentName || state.activeAgentName;

    // modelname: re-label the bubble's real header (the old purple-name span
    // lookup matched nothing buildTurnShell draws) when the event names its
    // agent or model; an event naming neither leaves the header as drawn.
    const evtModel = modelOf(event);
    if (evtAgentName || evtModel) relabelTurn(document.getElementById(state.activeBubbleId), evtAgentName, evtModel);

    const bubbleMeta = state.bubbles.find(b => b.bubbleId === state.activeBubbleId);
    if (bubbleMeta) {
        bubbleMeta.agentId = evtAgentId || bubbleMeta.agentId;
        bubbleMeta.agentName = evtAgentName || bubbleMeta.agentName;
    }

    // Inline: dispatchAgentIdentity(detail)
    try {
        window.dispatchEvent(new CustomEvent('hyperrelay:agent-identity', {
            detail: {
                type: 'start',
                sessionId: state.currentSessionId,
                agentId: state.activeAgentId,
                agentName: state.activeAgentName,
                slug: state.activeAgentId
            }
        }));
    } catch (e) {
        console.warn('[App] Failed to dispatch hyperrelay:agent-identity event', e);
    }
}

// ---------------------------------------------------------------------------
// agentDoneHandler
// Corresponds to onAgentDone in app.js (lines 2041-2133).
// Finalizes the agent's bubble: updates label, performs virtual DOM swap for
// full_content, re-inserts preserved web-search cards and ToolResultCards,
// then hides the streaming indicator.
// ---------------------------------------------------------------------------
export function agentDoneHandler(state, event) {
    const agentId = event.agent_id || event.agentId || null;
    const agentName = event.agent || event.agent_name || event.agentName || null;
    const fullContent = event.full_content || event.fullContent || null;

    let bubbleIdToFinalize = state.activeBubbleId;
    if (agentId) {
        const match = [...state.bubbles].reverse().find(b => b.agentId === agentId);
        if (match) bubbleIdToFinalize = match.bubbleId;
    } else if (agentName) {
        const match = [...state.bubbles].reverse().find(b => b.agentName === agentName);
        if (match) bubbleIdToFinalize = match.bubbleId;
    }

    try {
        const streamEl = document.getElementById(bubbleIdToFinalize);
        if (agentName || modelOf(event)) relabelTurn(streamEl, agentName, modelOf(event));  // modelname
        const bubbleContentEl = streamEl ? streamEl.querySelector('.stream-content') : null;
        if (bubbleContentEl && fullContent) {
            // Preserve web search cards and citation widgets through DOM swap
            const savedWsCards = Array.from(bubbleContentEl.querySelectorAll('.web-search-card')).map(c => c.cloneNode(true));
            const savedCitations = Array.from(bubbleContentEl.querySelectorAll('.web-search-citations')).map(c => c.cloneNode(true));

            // Preserve ToolResultCard nodes through the innerHTML wipe;
            // re-insert each card at its natural position interleaved with
            // surrounding text blocks. Cards indexed by data-tool-use-id.
            const trcByIdA = {};
            Array.from(bubbleContentEl.querySelectorAll('.trc-card')).forEach(card => {
                const key = card.getAttribute('data-tool-use-id');
                if (key) trcByIdA[key] = card.cloneNode(true);
            });

            if (Array.isArray(fullContent) && window.SequentialRenderer) {
                const partsForRender = (typeof window.getShowControlTagsSnapshot === 'function' ? window.getShowControlTagsSnapshot() : false)
                    ? fullContent
                    : (typeof window.stripControlTagsFromContentParts === 'function' ? window.stripControlTagsFromContentParts(fullContent) : fullContent);
                bubbleContentEl.innerHTML = window.SequentialRenderer.render(partsForRender, bubbleIdToFinalize);
            } else if (typeof fullContent === 'string') {
                const msgText = (typeof window.getShowControlTagsSnapshot === 'function' ? window.getShowControlTagsSnapshot() : false)
                    ? fullContent
                    : (typeof window.stripControlTagsForDisplay === 'function' ? window.stripControlTagsForDisplay(fullContent) : fullContent);
                bubbleContentEl.innerHTML = ChatRenderer.formatAIResponseSafe(msgText, bubbleIdToFinalize);
            }

            // Re-insert preserved web search cards (top) and citations (bottom)
            if (savedWsCards.length > 0) {
                savedWsCards.forEach(card => {
                    const statusEl = card.querySelector('.status-indicator');
                    if (statusEl && statusEl.textContent.includes('Searching')) {
                        statusEl.innerHTML = '<i class="fa-solid fa-check"></i> Completed';
                        statusEl.className = 'status-indicator text-[10px] text-green-400 font-mono flex items-center gap-2';
                    }
                    bubbleContentEl.insertBefore(card, bubbleContentEl.firstChild);
                });
            }
            if (savedCitations.length > 0) {
                savedCitations.forEach(cit => bubbleContentEl.appendChild(cit));
            }

            // Re-insert ToolResultCards at their natural inline positions
            // by walking fullContent and placing each card after the rendered
            // text/thought block that precedes its tool_use part.
            if (Object.keys(trcByIdA).length > 0 && Array.isArray(fullContent)) {
                let renderedChildIdx = 0;
                for (const part of fullContent) {
                    if (part.type === 'text' || part.type === 'thought' || part.type === 'progress') {
                        renderedChildIdx++;
                    } else if ((part.type === 'tool_use' || part.type === 'tool') && trcByIdA[part.id]) {
                        const card = trcByIdA[part.id];
                        const refChild = bubbleContentEl.children[renderedChildIdx] || null;
                        if (refChild) {
                            bubbleContentEl.insertBefore(card, refChild);
                        } else {
                            bubbleContentEl.appendChild(card);
                        }
                        renderedChildIdx++;
                        delete trcByIdA[part.id];
                    }
                }
                // Safety: append any cards not matched in fullContent
                Object.values(trcByIdA).forEach(card => bubbleContentEl.appendChild(card));
            }

            // Post-render citation linkification
            ChatRenderer.linkifyCitationsInContainer(bubbleContentEl);
        }
    } catch (e) {
    }

    // Inline: finalizeStreamingBubble(bubbleIdToFinalize)
    {
        const streamEl = document.getElementById(bubbleIdToFinalize);
        if (streamEl) {
            const streamingIndicator = streamEl.querySelector('.streaming-indicator');
            const revertActions = streamEl.querySelector('.revert-actions');
            if (streamingIndicator) streamingIndicator.classList.add('hidden');
            if (revertActions) revertActions.classList.remove('hidden');
        }
    }

    // Do NOT play chime here -- doneHandler already plays it.
    // Playing in both agentDoneHandler and doneHandler causes a double chime
    // for any response that uses tools (web search, etc.).
}

// ---------------------------------------------------------------------------
// doneHandler
// Corresponds to onDone in app.js (lines 2247-2385).
// Finalizes the streaming renderer, performs the virtual DOM swap with the
// authoritative content array, re-inserts ToolResultCards, linkifies
// citations, injects code action bars and diff viewer bindings, plays the
// notification chime, and triggers a post-stream history reconciliation.
// ---------------------------------------------------------------------------
export function doneHandler(state, payload) {
    // Finalize streaming renderer before content replacement
    if (state.streamRenderer) {
        state.streamRenderer.finalize();
        state.streamRenderer.destroy();
        state.streamRenderer = null;
    }

    if (state.agenticStopRequested) {
        try {
            actions.setSending(false);
        } catch (e) {
        }
        try {
            if (typeof window.setStreamingState === 'function') window.setStreamingState(false);
        } catch (e) {
        }
        // Inline: finalizeStreamingBubble(state.activeBubbleId)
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

    let finalContentArray = null;
    let doneEvent = null;
    if (payload && Array.isArray(payload)) {
        finalContentArray = payload;
    } else if (payload && typeof payload === 'object') {
        doneEvent = payload;
        finalContentArray = payload.full_content || payload.fullContent || null;
    }

    actions.setSending(false);
    actions.setStreaming(false); // Resume pollHistory
    if (typeof window.setStreamingState === 'function') window.setStreamingState(false);
    // Re-enable reject buttons now that streaming is done
    if (window.StagingManager) window.StagingManager.setStreaming(false);
    window.activeAgenticSessionId = null; // Clear stale session ID on completion

    // Show revert buttons now that streaming is complete
    // Inline: finalizeStreamingBubble(state.activeBubbleId)
    {
        const streamEl = document.getElementById(state.activeBubbleId);
        if (streamEl) {
            const streamingIndicator = streamEl.querySelector('.streaming-indicator');
            const revertActions = streamEl.querySelector('.revert-actions');
            if (streamingIndicator) streamingIndicator.classList.add('hidden');
            if (revertActions) revertActions.classList.remove('hidden');
        }
    }

    if (doneEvent && (doneEvent.agent_name || modelOf(doneEvent))) {  // modelname: the real header
        relabelTurn(document.getElementById(state.activeBubbleId), doneEvent.agent_name, modelOf(doneEvent));
    }

    // VIRTUAL DOM SWAP
    // If we receive the authoritative Content-Part Array, use it to
    // replace the streaming DOM with the final, persisted state.

    // Preserve ToolResultCard nodes through the onDone virtual DOM swap
    // and re-insert each card at its natural inline position. Indexed by
    // data-tool-use-id for positional matching against finalContentArray.
    const trcByIdB = {};
    Array.from(state.contentDiv.querySelectorAll('.trc-card')).forEach(card => {
        const key = card.getAttribute('data-tool-use-id');
        if (key) trcByIdB[key] = card.cloneNode(true);
    });

    if (finalContentArray && Array.isArray(finalContentArray) && window.SequentialRenderer) {
        console.log('[App] Performing Virtual DOM Swap with unified content array');
        const showControlTags = (typeof window.getShowControlTagsSnapshot === 'function' ? window.getShowControlTagsSnapshot() : false);
        // Exclude tool_use/tool_result parts from SequentialRenderer to prevent
        // duplicate Stable-style cards alongside TRC cards.
        const baseArray = showControlTags
            ? finalContentArray
            : (typeof window.stripControlTagsFromContentParts === 'function' ? window.stripControlTagsFromContentParts(finalContentArray) : finalContentArray);
        const partsForRender = baseArray.filter(p =>
            p.type !== 'tool_use' && p.type !== 'tool' && p.type !== 'tool_result'
        );
        const finalHtml = window.SequentialRenderer.render(partsForRender, state.activeBubbleId);
        state.contentDiv.innerHTML = finalHtml;
    }
    // Fallback to text accumulation if no structured content
    else if (state.fullText) {
        // keypool-c2a: the keys-paused card outlives the text swap (the
        // history redraw that follows draws the saved one in its place).
        const poolCards = Array.from(state.contentDiv.querySelectorAll('[data-key-pool-card]'));
        // Replace accumulated spans with final formatted HTML (markdown)
        state.contentDiv.innerHTML = ChatRenderer.formatAIResponseSafe(state.fullText, 'stream-final');
        poolCards.forEach(card => state.contentDiv.appendChild(card));
    }

    // Re-insert ToolResultCards at their natural inline positions
    // by walking finalContentArray and placing each card after the rendered
    // text/thought block that precedes its tool_use part.
    if (Object.keys(trcByIdB).length > 0 && Array.isArray(finalContentArray)) {
        let renderedChildIdx = 0;
        for (const part of finalContentArray) {
            if (part.type === 'text' || part.type === 'thought' || part.type === 'progress') {
                renderedChildIdx++;
            } else if ((part.type === 'tool_use' || part.type === 'tool') && trcByIdB[part.id]) {
                const card = trcByIdB[part.id];
                const refChild = state.contentDiv.children[renderedChildIdx] || null;
                if (refChild) {
                    state.contentDiv.insertBefore(card, refChild);
                } else {
                    state.contentDiv.appendChild(card);
                }
                renderedChildIdx++;
                delete trcByIdB[part.id];
            }
        }
        // Safety: append any cards not matched in finalContentArray
        Object.values(trcByIdB).forEach(card => state.contentDiv.appendChild(card));
    }

    // Post-render citation linkification for ALL rendering paths
    ChatRenderer.linkifyCitationsInContainer(state.contentDiv);

    // Inject code action bars on the finalized streaming bubble
    if (window.CodeActions) {
        const bubbleEl = document.getElementById(state.activeBubbleId);
        if (bubbleEl) window.CodeActions.injectAll(bubbleEl.closest('.ai-msg, .ai-message') || bubbleEl);
    }

    // Bind diff viewer Accept/Reject actions on finalized bubble
    if (window.DiffViewer && state.contentDiv) {
        window.DiffViewer.bindDiffActions(state.contentDiv);
    }

    if (!state.agenticStopRequested && typeof window.playNotificationSound === 'function') {
        try { window.playNotificationSound(); } catch (e) { }
    }

    // Post-stream reconciliation: sync with server to ensure the
    // client reflects persisted state.
    setTimeout(() => {
        console.log('[App] Post-stream reconciliation - syncing with server');
        window.lastHistoryFingerprint = null;
        if (typeof window.pollHistory === 'function') window.pollHistory(true);
    }, 50);

    // Refresh Context Wheel after stream completes
    // force=true: Chat file now includes AI response -- bypass debounce for immediate update
    if (typeof window.refreshContextWheel === 'function') window.refreshContextWheel(true);
}

// ---------------------------------------------------------------------------
// agentSwapHandler
// Corresponds to onAgentSwap in app.js (lines 2445-2474).
// Updates the active agent name, dispatches a hot_swap agent-identity event,
// and updates the bubble label with animation feedback.
// ---------------------------------------------------------------------------
export function agentSwapHandler(state, event) {
    console.log('[App] Agent Swap detected:', event);
    state.activeAgentName = event.newAgent || state.activeAgentName;

    // Inline: dispatchAgentIdentity(detail)
    try {
        window.dispatchEvent(new CustomEvent('hyperrelay:agent-identity', {
            detail: {
                type: 'hot_swap',
                sessionId: state.currentSessionId,
                previousAgent: event.previousAgent,
                newAgent: event.newAgent,
                agentName: event.newAgent,
                slug: event.newAgent
            }
        }));
    } catch (e) {
        console.warn('[App] Failed to dispatch hyperrelay:agent-identity event', e);
    }

    // modelname: the swapped-in agent on the real header (its model when the event names it).
    if (event.newAgent || modelOf(event)) relabelTurn(document.getElementById(state.activeBubbleId), event.newAgent, modelOf(event));

    const bubbleMeta = state.bubbles.find(b => b.bubbleId === state.activeBubbleId);
    if (bubbleMeta) {
        bubbleMeta.agentId = event.newAgent || bubbleMeta.agentId;
        bubbleMeta.agentName = event.newAgent || bubbleMeta.agentName;
    }
}
