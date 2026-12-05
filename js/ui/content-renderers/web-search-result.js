// Extracted from js/renderer.js -- static _renderWebSearchResult
// Part of Sprint 11 Wave 1A monolith decomposition.

function escapeHtml(text) {
    if (!text) return '';
    if (typeof text !== 'string') text = String(text);
    return text
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#039;");
}

// T1.4: Render web search result as a formatted card with Sources footer
export function _renderWebSearchResult(content, toolUseId, artifactsHtml) {
    if (!content) return '';

    // Split content into main text and Sources footer
    let mainText = content;
    let sourcesHtml = '';
    const sourcesIdx = content.indexOf('\nSources:');
    if (sourcesIdx !== -1) {
        mainText = content.substring(0, sourcesIdx).trim();
        const sourcesBlock = content.substring(sourcesIdx).trim();
        // Parse Sources footer lines: (N) [domain](url)
        const sourceLines = sourcesBlock.split('\n').slice(1); // Skip "Sources:" header
        if (sourceLines.length > 0) {
            const sourceItems = sourceLines.map(line => {
                const match = line.match(/^\((\d+)\)\s*\[([^\]]+)\]\(([^)]+)\)/);
                if (match) {
                    const num = match[1];
                    const domain = match[2];
                    const url = match[3];
                    return `<a href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer" class="citation-link inline-flex items-center gap-1 text-blue-300 hover:text-blue-200 transition-colors"><span class="text-blue-500/70">(${num})</span> ${escapeHtml(domain)}</a>`;
                }
                return line ? `<span class="text-gray-500">${escapeHtml(line)}</span>` : '';
            }).filter(Boolean).join('<br>');

            sourcesHtml = `
                <div class="mt-3 pt-2 border-t border-blue-500/20">
                    <div class="text-[10px] text-blue-400/60 font-mono uppercase tracking-wider mb-1.5">Sources</div>
                    <div class="text-xs leading-relaxed">${sourceItems}</div>
                </div>
            `;
        }
    }

    // Basic markdown-like formatting for the main text
    let formattedMain = escapeHtml(mainText)
        .replace(/\*\*([^*]+)\*\*/g, '<strong class="text-gray-200">$1</strong>')
        .replace(/\*([^*]+)\*/g, '<em>$1</em>')
        .replace(/\n\*\s+/g, '\n• ')
        .replace(/\n/g, '<br>');

    return `
        <details open class="web-search-result my-2 bg-blue-950/20 border border-blue-500/20 rounded-lg overflow-hidden group">
            <summary class="flex items-center gap-2 px-3 py-2 cursor-pointer select-none hover:bg-blue-900/20 transition-colors">
                <i class="fa-solid fa-chevron-down text-blue-400/50 text-[10px] transition-transform group-open:rotate-0 -rotate-90"></i>
                <span class="text-[10px] text-blue-400/60 font-mono uppercase tracking-wider">Search Results</span>
            </summary>
            <div class="px-3 py-2 text-xs text-gray-300 leading-relaxed max-h-96 overflow-y-auto border-t border-blue-500/10">
                ${formattedMain}
            </div>
            ${sourcesHtml}
            ${artifactsHtml}
        </details>
    `;
}
