/**
 * Tool execution streaming handlers.
 *
 * Extracted from js/app.js (onToolStart / onToolDelta / onToolEnd callbacks).
 * Handles tool card rendering for both the Stable and Rebuild engine paths.
 *
 * @module features/streaming/handlers/tool-execution
 */

/**
 * Called when the stream signals that a tool call is beginning.
 * Flushes any in-flight streaming text, then mounts a tool card in the
 * active content container.  The Rebuild engine path mounts a
 * ToolResultCard via the global renderer and returns early; the Stable
 * engine path constructs an inline HTML card.
 *
 * @param {import('../stream-state.js').StreamState} state
 * @param {object} event
 * @param {string} [event.id]
 * @param {string} [event.tool]
 * @param {string} [event.name]
 * @param {*}      [event.input]
 * @param {string} [event.ux_verb]
 * @param {object} [event.params]
 */
export function toolStartHandler(state, event) {
    // Phase 28: Flush streaming text before tool card insertion
    if (state.streamRenderer) state.streamRenderer.flush();

    // Wave3a/T1: Rebuild engine routing.  The Rebuild stream
    // client adapts tool_use frames to the Stable callback
    // shape (id, tool, name, input) at rebuild_stream_client.js,
    // so the discriminator here is the active engine flag,
    // not the payload shape.  Mount a ToolResultCard in
    // loading state and register it under activeTools so the
    // matching onToolResult can resolve it in place.
    if (typeof window !== 'undefined'
        && window.engineMode === 'rebuild'
        && window.ToolResultCardRenderer
        && state.contentDiv) {
        // event.id is set by rebuild_stream_client (line 198-203) to
        // the upstream tool_use_id, so the middle clause
        // (event.tool_use_id) is dead.  Trim to the live fallback only.
        const rebuildCallId = event.id || ('tool-' + Date.now());
        const card = window.ToolResultCardRenderer.mountToolResultCard(state.contentDiv, {
            toolUseId: rebuildCallId,
            toolName: event.tool || event.name || 'tool',
            toolInput: event.input,
            startedAt: Date.now(),   // liveout-a: the card's running timer starts here
        });
        if (card) {
            state.activeTools[rebuildCallId] = {
                card,
                argsEl: null,
                statusEl: null,
                hasStreamed: false,
                rebuild: true,
            };
        }
        if (window.ScrollManager) window.ScrollManager.onContentAdded();
        if (state.streamRenderer) state.streamRenderer.resume();
        return;
    }

    // Phase 4.1: Handle native tool_start events
    const callId = event.id || 'tool-' + Date.now();
    const toolName = event.tool || event.name || 'unknown_tool';
    const uxVerb = event.ux_verb || 'Running';

    const VERB_ICONS = {
        'Reading': 'fa-book-open',
        'Writing': 'fa-pen-to-square',
        'Searching': 'fa-magnifying-glass',
        'Thinking': 'fa-brain',
        'Running': 'fa-terminal',
        'Patching': 'fa-wand-magic-sparkles',
        'Creating': 'fa-file-circle-plus',
        'Scanning': 'fa-radar'
    };
    const iconClass = VERB_ICONS[uxVerb] || 'fa-cog';

    // Phase 7: Ghost Writer UI
    // Create a "Black Terminal Card" for any tool that has args (write/patch/exec).
    // We start with "Running..." but prepare a code block for streaming.

    // T1.4: Web search gets a dedicated blue-themed card
    const isWebSearch = toolName.toLowerCase() === 'execute_web_search' || toolName.toLowerCase() === 'web_search';
    const isEditTool = !isWebSearch && ['Writing', 'Patching', 'Creating', 'Running', 'Executing'].includes(uxVerb);
    let toolHtml;

    if (isWebSearch) {
        toolHtml = `
        <div id="${callId}" class="tool-card web-search-card mb-2 border border-blue-500/30 bg-blue-950/30 rounded-lg overflow-hidden" data-tool-name="${toolName}">
            <div class="flex items-center justify-between px-3 py-2 bg-blue-900/20">
                <div class="flex items-center gap-2 text-xs text-blue-300">
                    <i class="fa-solid fa-globe text-blue-400"></i>
                    <span class="font-bold">Web Search</span>
                </div>
                <div class="status-indicator text-[10px] text-blue-400 font-mono animate-pulse flex items-center gap-2">
                    <i class="fa-solid fa-circle-notch fa-spin"></i> Searching...
                </div>
            </div>
            <div class="args-container px-3 py-2 text-xs font-mono text-blue-200/80 bg-blue-950/20">
                <i class="fa-solid fa-magnifying-glass text-blue-400/50 mr-1"></i> <span class="search-query-text"></span>
            </div>
        </div>
        `;
    } else {
        const terminalClass = isEditTool ? 'bg-black border-gray-800' : 'bg-gray-800/50 border-gray-700';
        const textClass = isEditTool ? 'text-green-400' : 'text-gray-500';
        const statusText = isEditTool ? 'Drafting...' : 'Running...';

        toolHtml = `
        <div id="${callId}" class="tool-card mb-2 border ${terminalClass} rounded p-2 transition-all">
            <div class="flex items-center justify-between mb-1">
                <div class="flex items-center gap-2 text-xs text-gray-300">
                    <i class="fa-solid ${iconClass} text-purple-400"></i>
                    <span class="font-bold opacity-80">${uxVerb}</span>
                    <span class="font-mono text-gray-500">${toolName}</span>
                </div>
                <div class="status-indicator text-[10px] ${textClass} font-mono animate-pulse flex items-center gap-2">
                    <i class="fa-solid fa-circle-notch fa-spin"></i> ${statusText}
                </div>
            </div>
            <!-- Streaming Args Container -->
            <div class="args-container hidden mt-2 text-xs font-mono text-gray-300 bg-[#1e1e1e] p-2 rounded max-h-48 overflow-auto border border-white/5 whitespace-pre-wrap"></div>
        </div>
        `;
    }
    state.contentDiv.insertAdjacentHTML('beforeend', toolHtml);

    // Cache elements for high-freq updates
    const card = document.getElementById(callId);
    state.activeTools[callId] = {
        card: card,
        argsEl: card.querySelector('.args-container'),
        statusEl: card.querySelector('.status-indicator'),
        hasStreamed: false
    };

    // T1.4: Populate web search query immediately from tool_start params.
    // tool_delta events fire from the LLM bridge BEFORE tool_start fires
    // from loop.py, so by the time this card exists, all deltas are gone.
    // The tool_start event carries the full params including query.
    if (isWebSearch && event.params) {
        const query = event.params.query || (typeof event.params === 'string' ? event.params : '');
        if (query) {
            const querySpan = card.querySelector('.search-query-text');
            if (querySpan) querySpan.textContent = query;
        }
    }
    // Phase 24: Notify scroll manager of new content
    if (window.ScrollManager) window.ScrollManager.onContentAdded();
    // Phase 28: Resume streaming text segment after tool card
    if (state.streamRenderer) state.streamRenderer.resume();
}

/**
 * Called as argument chunks stream in for an in-progress tool call.
 * Updates the tool card's args display incrementally.
 *
 * @param {import('../stream-state.js').StreamState} state
 * @param {object} event
 * @param {string} [event.chunk]
 * @param {string} [event.arguments_chunk]
 * @param {string} [event.args]
 * @param {string} [event.id]
 * @param {string} [event.call_id]
 */
export function toolDeltaHandler(state, event) {
    const deltaChunk = event.chunk || event.arguments_chunk || event.args || '';
    const callId = event.id || event.call_id;

    if (callId && state.activeTools[callId] && deltaChunk) {
        const toolData = state.activeTools[callId];
        const isSearchCard = toolData.card && (toolData.card.dataset.toolName === 'execute_web_search' || toolData.card.dataset.toolName === 'web_search');

        // First chunk: Reveal terminal logic
        if (!toolData.hasStreamed) {
            toolData.hasStreamed = true;
            if (!isSearchCard) {
                toolData.argsEl.classList.remove('hidden');
            }
            // Update status to "Drafting" explicitly if not already
            if (!isSearchCard && toolData.statusEl.textContent.includes('Running')) {
                toolData.statusEl.innerHTML = '<i class="fa-solid fa-pen-nib fa-fade"></i> Drafting...';
                toolData.statusEl.className = 'status-indicator text-[10px] text-cyan-400 font-mono flex items-center gap-2';
            }
        }

        // T1.4: Web search card -- accumulate raw JSON and extract query for display
        if (isSearchCard) {
            if (!toolData._rawArgs) toolData._rawArgs = '';
            toolData._rawArgs += deltaChunk;
            // Try to extract query from accumulated JSON
            const qMatch = toolData._rawArgs.match(/"query"\s*:\s*"([^"]+)"/);
            if (qMatch) {
                const querySpan = toolData.card.querySelector('.search-query-text');
                if (querySpan) querySpan.textContent = qMatch[1];
            }
        } else {
            toolData.argsEl.textContent += deltaChunk;
            // Auto-scroll
            toolData.argsEl.scrollTop = toolData.argsEl.scrollHeight;
        }
    }
}

/**
 * Called when a tool call completes.  Updates the tool card status indicator
 * to show completion.
 *
 * @param {import('../stream-state.js').StreamState} state
 * @param {object} event
 * @param {string} [event.id]
 * @param {string} [event.call_id]
 */
export function toolEndHandler(state, event) {
    // Update tool card status to completed
    const callId = event.id || event.call_id;
    if (callId && state.activeTools[callId]) {
        const toolData = state.activeTools[callId];
        if (toolData.statusEl) {
            toolData.statusEl.innerHTML = '<i class="fa-solid fa-check"></i> Completed';
            toolData.statusEl.className = 'status-indicator text-[10px] text-green-400 font-mono flex items-center gap-2';
        }
    }
}
