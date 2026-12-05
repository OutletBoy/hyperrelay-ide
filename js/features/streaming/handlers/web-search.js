/**
 * Web-search event handlers for the streaming pipeline.
 *
 * Extracted from app.js (Sprint 11 Wave 1B Task 2c).
 * Each function receives the mutable StreamState bag and the raw SSE event
 * object; all previously closure-captured variables are accessed as state.*
 * fields so these handlers are stateless and independently testable.
 *
 * @module handlers/web-search
 */

// StreamState type import -- JSDoc only, zero runtime cost.
/** @typedef {import('../stream-state.js').StreamState} StreamState */

export const webSearchHandlers = {

    /**
     * Handle the web_search_start SSE event.
     * Inserts a live "Searching..." card into the content area and tracks it
     * in state.activeTools so web_search_end can update it.
     *
     * @param {StreamState} state
     * @param {object} event
     * @param {string} [event.query]
     */
    start: function webSearchStart(state, event) {
        if (state.streamRenderer) state.streamRenderer.flush();
        const wsId = 'native-ws-' + Date.now();
        const queryText = (event.query && event.query.trim()) ? event.query.trim() : 'Searching the web...';
        const wsHtml = `
            <div id="${wsId}" class="tool-card web-search-card mb-2 border border-blue-500/30 bg-blue-950/30 rounded-lg overflow-hidden" data-tool-name="native_web_search">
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
                    <i class="fa-solid fa-magnifying-glass text-blue-400/50 mr-1"></i>
                    <span class="search-query-text">${queryText}</span>
                </div>
            </div>
        `;
        state.contentDiv.insertAdjacentHTML('beforeend', wsHtml);
        // Track the card for web_search_end
        state.activeTools[wsId] = {
            card: document.getElementById(wsId),
            statusEl: document.getElementById(wsId)?.querySelector('.status-indicator'),
            queryEl: document.getElementById(wsId)?.querySelector('.search-query-text'),
            isNativeSearch: true
        };
        // Store the latest native search card ID for web_search_end
        state.contentDiv._lastNativeWsId = wsId;
        if (window.ScrollManager) window.ScrollManager.onContentAdded();
        if (state.streamRenderer) state.streamRenderer.resume();
    },

    /**
     * Handle the web_search_end SSE event.
     * Updates the most-recent native web-search card to show a completed state.
     *
     * @param {StreamState} state
     * @param {object} event
     * @param {string} [event.query]
     */
    end: function webSearchEnd(state, event) {
        // Mark the latest native web search card as completed
        const wsId = state.contentDiv._lastNativeWsId;
        if (wsId && state.activeTools[wsId]) {
            const toolData = state.activeTools[wsId];
            if (toolData.statusEl) {
                toolData.statusEl.innerHTML = '<i class="fa-solid fa-check"></i> Completed';
                toolData.statusEl.className = 'status-indicator text-[10px] text-green-400 font-mono flex items-center gap-2';
            }
            // Update query text if it was generic and the end event has a real query
            if (toolData.queryEl && event.query && event.query.trim()) {
                const currentText = toolData.queryEl.textContent;
                if (currentText === 'Searching the web...' || !currentText.trim()) {
                    toolData.queryEl.textContent = event.query.trim();
                }
            }
        }
    },

    /**
     * Handle the citations SSE event.
     * Renders a source-links footer and retroactively linkifies inline (N)
     * citation markers in already-rendered text nodes.
     *
     * @param {StreamState} state
     * @param {object} event
     * @param {Array}  [event.sources]
     * @param {object} [event.citations]
     * @param {Array}  [event.citations.sources]
     */
    citations: function citationsHandler(state, event) {
        // T1.4: Render citation sources footer from native web search
        const sources = event.sources || (event.citations && event.citations.sources) || [];
        if (sources.length === 0) return;

        // Fallback: If no web search card was created during streaming
        // (e.g. OpenAI didn't emit web_search_start), create one retroactively
        if (!state.contentDiv.querySelector('.web-search-card')) {
            if (state.streamRenderer) state.streamRenderer.flush();
            const wsId = 'native-ws-fallback-' + Date.now();
            const wsHtml = `
                <div id="${wsId}" class="web-search-card mb-2 border border-blue-500/30 bg-blue-950/30 rounded-lg overflow-hidden" data-tool-name="web_search">
                    <div class="flex items-center justify-between px-3 py-2 bg-blue-900/20">
                        <div class="flex items-center gap-2">
                            <i class="fa-solid fa-globe text-blue-400 text-xs"></i>
                            <span class="text-xs font-medium text-blue-300">Web Search</span>
                        </div>
                        <span class="tool-status text-[10px] font-mono text-green-400/80">done</span>
                    </div>
                    <div class="px-3 py-1.5 text-[11px] text-blue-300/60 font-mono truncate ws-query-text">Searched the web</div>
                </div>
            `;
            state.contentDiv.insertAdjacentHTML('beforeend', wsHtml);
            if (state.streamRenderer) state.streamRenderer.resume();
        }

        const sourceItems = sources.map(s => {
            const url = s.url || '';
            const title = s.title || (url ? new URL(url).hostname : 'Source');
            const idx = s.index || '';
            return `<a href="${url}" target="_blank" rel="noopener noreferrer" class="citation-link inline-flex items-center gap-1 text-blue-300 hover:text-blue-200 transition-colors"><span class="text-blue-500/70">(${idx})</span> ${title}</a>`;
        }).join('<br>');

        const citationsHtml = `
            <div class="web-search-citations mt-2 mb-2 px-3 py-2 bg-blue-950/20 border border-blue-500/20 rounded-lg">
                <div class="text-[10px] text-blue-400/60 font-mono uppercase tracking-wider mb-1.5">Sources</div>
                <div class="text-xs leading-relaxed">${sourceItems}</div>
            </div>
        `;
        state.contentDiv.insertAdjacentHTML('beforeend', citationsHtml);

        // T1.4: Bridge -- retroactively linkify inline (N) markers
        // For providers with structural citations (OpenAI, Gemini), the
        // text body may contain (N) markers that _linkifyCitationNumbers
        // couldn't process (no text-based Sources footer to extract URLs).
        // Now that we have the source URLs from the citations event, scan
        // the rendered text and wrap unlinked (N) in clickable <a> tags.
        const urlMap = {};
        sources.forEach(s => {
            if (s.index && s.url) urlMap[String(s.index)] = s.url;
        });
        if (Object.keys(urlMap).length > 0) {
            // Walk all child elements EXCEPT the citations widget itself
            const children = state.contentDiv.querySelectorAll('p, li, span, td, div:not(.web-search-citations)');
            children.forEach(el => {
                if (el.closest('.web-search-citations')) return;
                // Only process text nodes inside this element
                const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT, null, false);
                const textNodes = [];
                let node;
                while ((node = walker.nextNode())) textNodes.push(node);
                textNodes.forEach(textNode => {
                    // Skip if parent is already a link
                    if (textNode.parentElement && textNode.parentElement.tagName === 'A') return;
                    const text = textNode.textContent;
                    if (!/\(\d+\)/.test(text)) return;
                    // Replace (N) with clickable link
                    const frag = document.createDocumentFragment();
                    let lastIdx = 0;
                    const re = /\((\d+)\)/g;
                    let match;
                    while ((match = re.exec(text)) !== null) {
                        const num = match[1];
                        const url = urlMap[num];
                        if (!url) continue;
                        // Add text before this match
                        if (match.index > lastIdx) {
                            frag.appendChild(document.createTextNode(text.slice(lastIdx, match.index)));
                        }
                        // Create clickable citation link
                        const a = document.createElement('a');
                        a.href = url;
                        a.target = '_blank';
                        a.rel = 'noopener noreferrer';
                        a.className = 'citation-ref';
                        a.title = `Source (${num})`;
                        a.textContent = `(${num})`;
                        frag.appendChild(a);
                        lastIdx = match.index + match[0].length;
                    }
                    if (lastIdx > 0) {
                        // Append remaining text after last match
                        if (lastIdx < text.length) {
                            frag.appendChild(document.createTextNode(text.slice(lastIdx)));
                        }
                        textNode.parentNode.replaceChild(frag, textNode);
                    }
                });
            });
        }

        if (window.ScrollManager) window.ScrollManager.onContentAdded();
    }

};
