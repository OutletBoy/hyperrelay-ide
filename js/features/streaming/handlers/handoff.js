import { StreamState } from '../stream-state.js';

/**
 * handoffHandler -- handles agent handoff events.
 *
 * Closure variables threaded through state:
 *   activeAgentId    -> state.activeAgentId  (read; mutated)
 *   activeAgentName  -> state.activeAgentName (read; mutated)
 *   streamRenderer   -> state.streamRenderer  (mutated: finalize/destroy/null/new)
 *   activeBubbleId   -> state.activeBubbleId  (mutated)
 *   contentDiv       -> state.contentDiv      (mutated)
 *   currentSessionId -> state.currentSessionId
 *   bubbles          -> state.bubbles         (mutated: push)
 *   fullText         -> state.fullText        (mutated: reset '')
 *   currentThoughtDiv -> state.currentThoughtDiv (mutated: null)
 *   activeTools      -> state.activeTools     (mutated: reset {})
 *
 * Local functions inlined:
 *   appendRelayChipToDom -- module-level in app.js, not on window; inlined here.
 *                           StreamState field gap: not in StreamState (note for Task 1B-3).
 *   finalizeStreamingBubble -- inlined body
 *   dispatchAgentIdentity   -- inlined as window.dispatchEvent(CustomEvent)
 *   createStreamingBubble   -- inlined body; chatHistory fetched via getElementById
 *
 * @param {StreamState} state
 * @param {object} event
 */
export function handoffHandler(state, event) {
    // Rebuild engine emits {source_slug, target_slug, target_agent_id, chain}.
    // Stable engine emits {to_agent, slug, agent_id, ...}.  The Rebuild
    // dispatcher has already committed admission server-side; the follow-up
    // target turn is fired as a fresh POST by handleRebuildHandoff, so
    // this path must not also allocate a bubble here (that would leave an
    // empty placeholder next to the real handoff bubble).
    if (event && (event.target_slug || event.target_agent_id || Array.isArray(event.chain))) {
        if (typeof window.handleRebuildHandoff === 'function') {
            window.handleRebuildHandoff({}, event);
        } else {
            console.warn('[App] Rebuild handoff arrived but handler is not exposed on window');
        }
        return;
    }

    if (event && event.implicit === true) {
        return;
    }

    const toAgentName = event.to_agent || event.toAgentName || event.to_agent_name || event.to_agent_display || event.to_agent_id || event.slug || 'unknown';
    const toAgentSlug = event.slug || event.toAgentSlug || event.to_agent_slug || event.agent_id || null;

    // Only skip if the target agent is already the active one (duplicate event guard)
    if (toAgentSlug && toAgentSlug === state.activeAgentId) {
        return;
    }

    // Inline: appendRelayChipToDom({ action, fromAgent, toAgent, relayTag })
    if (typeof window.appendRelayChipToDom === 'function') {
        window.appendRelayChipToDom({
            action: 'executed',
            fromAgent: state.activeAgentName,
            toAgent: toAgentName,
            relayTag: toAgentSlug ? `[!${toAgentSlug}]` : null
        });
    }

    // Phase 28: Finalize old renderer before bubble transition
    // Sprint 12.7 HOTFIX-C5-alpha: pass 'handoff' so streaming-renderer
    // suppresses the hr:regenerationComplete dispatch. The stream isn't
    // ending -- a new bubble takes over below -- so the cross-slice
    // regenerate-spinner-clear contract should NOT fire here.
    if (state.streamRenderer) { state.streamRenderer.finalize('handoff'); state.streamRenderer.destroy(); state.streamRenderer = null; }

    // Inline: finalizeStreamingBubble(activeBubbleId)
    {
        const streamEl = document.getElementById(state.activeBubbleId);
        if (streamEl) {
            const streamingIndicator = streamEl.querySelector('.streaming-indicator');
            const revertActions = streamEl.querySelector('.revert-actions');
            if (streamingIndicator) streamingIndicator.classList.add('hidden');
            if (revertActions) revertActions.classList.remove('hidden');
        }
    }

    // Inline: dispatchAgentIdentity({ type, sessionId, previousAgent, newAgent, agentName, slug, implicit })
    try {
        window.dispatchEvent(new CustomEvent('hyperrelay:agent-identity', {
            detail: {
                type: 'handoff',
                sessionId: state.currentSessionId,
                previousAgent: state.activeAgentName,
                newAgent: toAgentName,
                agentName: toAgentName,
                slug: toAgentSlug,
                implicit: event.implicit === true
            }
        }));
    } catch (e) {
        console.warn('[App] Failed to dispatch hyperrelay:agent-identity event', e);
    }

    // Inline: createStreamingBubble(toAgentName)
    // Sprint 12.7 HOTFIX-beta2: route handoff target AI bubble through
    // buildTurnShell so the article carries .chat-turn for hover-tray
    // MutationObserver. Handoffs are core HyperRelay UX -- every multi-agent
    // chain produces a new bubble here, so this MUST migrate alongside the
    // primary streaming path for affordance consistency across the conversation.
    const bubbleId = 'stream-' + Date.now() + '-' + Math.floor(Math.random() * 1000);
    const chatHistory = document.getElementById('chat-history');
    let bubbleEl, contentDiv;

    if (typeof window.buildTurnShell === 'function') {
        // modelname: the model too, when the handoff event names it.
        const model = window.TurnIdentity ? window.TurnIdentity.modelOf(event) : null;
        const shell = window.buildTurnShell('assistant', toAgentName, null, true, bubbleId, model);
        shell.article.id = bubbleId;  // preserve id-based lookups
        contentDiv = document.createElement('div');
        contentDiv.className = 'stream-content';
        shell.body.appendChild(contentDiv);
        chatHistory.appendChild(shell.article);
        bubbleEl = shell.article;
    } else {
        // Defensive fallback to legacy markup.
        const streamHtml = `
            <div id="${bubbleId}" class="ai-message chat-message ai-msg relative group" data-msg-id="${bubbleId}">
                <div class="text-sm text-gray-300 space-y-2 w-full">
                    <div class="stream-content"></div>
                </div>
            </div>
        `;
        chatHistory.insertAdjacentHTML('beforeend', streamHtml);
        bubbleEl = document.getElementById(bubbleId);
        contentDiv = bubbleEl ? bubbleEl.querySelector('.stream-content') : null;
    }

    // Phase 24: New stream starting -- follow a person at the bottom; one
    // reading above keeps their place and gets the badge (chatscroll).
    if (window.ScrollManager) window.ScrollManager.onContentAdded();
    else chatHistory.scrollTop = chatHistory.scrollHeight;
    const nextBubble = { bubbleId, contentDiv };

    state.activeBubbleId = nextBubble.bubbleId;
    state.contentDiv = nextBubble.contentDiv;
    const configAgentId = event.agent_id || toAgentSlug;
    state.bubbles.push({ bubbleId: state.activeBubbleId, agentId: configAgentId, agentName: toAgentName });

    state.activeAgentName = toAgentName;
    if (toAgentSlug) state.activeAgentId = toAgentSlug;
    state.keyPoolModel = null;   // keypool-c2b: the send's model was the previous agent's; a card here sends none
    state.fullText = '';
    state.currentThoughtDiv = null;
    state.activeTools = {};

    // T1.2: Refresh Context Wheel after handoff (context grows with new agent)
    if (typeof window.refreshContextWheel === 'function') window.refreshContextWheel();

    // Phase 28: Create new renderer for the new bubble
    if (window.StreamingMarkdownRenderer && state.contentDiv) {
        state.streamRenderer = window.StreamingMarkdownRenderer.create(state.contentDiv);
    }
}
