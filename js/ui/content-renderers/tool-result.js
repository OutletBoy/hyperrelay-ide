// ═══════════════════════════════════════════════════════════════════════════════
// TOOL RESULT RENDERER
// Renders tool_result content parts -- diff widgets, artifact images, web search
// cards, and generic tool result output blocks.
// Extracted from SequentialRenderer by Sprint 11 Wave 1A.
// ═══════════════════════════════════════════════════════════════════════════════

import { _renderWebSearchResult } from './web-search-result.js';

// Local helper -- normalize artifact path to a relative project-root path.
function normalizeArtifactPath(p) {
    let s = String(p || '').replace(/\\/g, '/');
    const lower = s.toLowerCase();

    // If an absolute path accidentally slips through, try to strip everything up to the project root folder.
    const marker = '/hyperrelay/';
    const idx = lower.lastIndexOf(marker);
    if (idx !== -1) {
        s = s.slice(idx + marker.length);
    }

    // Common case: keep only assets/... if present.
    const assetsIdx = s.toLowerCase().indexOf('assets/');
    if (assetsIdx !== -1) {
        s = s.slice(assetsIdx);
    }

    return s;
}

// Local helper -- escape text for safe HTML insertion.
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

// PHASE 2.6: Render tool result block
// PHASE 35.4: Detect artifact creation and render pretty cards
// PHASE 37: Industry-standard suppression -- tool_use cards already show status
export function renderToolResult(content, toolUseId, isError, artifacts = [], toolName = '', diffData = null, msgId = '', isStaged = false) {
    // Phase 22: If diff data is present, render inline diff widget
    if (diffData && !isError && window.DiffViewer) {
        // Phase 29: Pass staging options if this was a staged change
        // T6.8c FIX 3b: Recover sessionId from localStorage if window global is empty (post-refresh)
        var _recoveredSessionId = window.activeAgenticSessionId || '';
        if (!_recoveredSessionId) { try { _recoveredSessionId = localStorage.getItem('lastAgenticSessionId') || ''; } catch(_){} }
        var diffOptions = isStaged ? { staged: true, sessionId: _recoveredSessionId, filepath: diffData.filepath || '', callId: toolUseId || '' } : { callId: toolUseId || '' };
        return window.DiffViewer.renderDiffWidget(diffData, toolUseId, msgId, diffOptions);
    }

    // Industry standard: suppress most non-error tool results that have a matching
    // tool_use card already rendered above. The tool_use card displays completion
    // status via the pre-scan; raw result output (ASCII tables, memory data, paths)
    // is internal implementation detail that should not leak to the user.
    // EXCEPTION: Web search results contain citations and sources that users MUST see.
    const _toolsWithVisibleResults = ['execute_web_search', 'web_search'];
    if (!isError && toolName && !_toolsWithVisibleResults.includes(toolName.toLowerCase())) {
        return '';
    }

    // Render any file artifacts returned by tools (e.g., generate_image)
    const normalizedArtifacts = (Array.isArray(artifacts) ? artifacts : [])
        .filter(p => typeof p === 'string' && p.trim().length > 0)
        .map(p => normalizeArtifactPath(p));

    let artifactsHtml = '';
    if (normalizedArtifacts.length > 0) {
        const itemsHtml = normalizedArtifacts.map(p => {
            const lower = p.toLowerCase();
            const isImage = lower.endsWith('.png') || lower.endsWith('.jpg') || lower.endsWith('.jpeg') || lower.endsWith('.webp') || lower.endsWith('.gif');
            const href = '/project/' + encodeURIComponent(p) + '?t=' + Date.now();
            if (isImage) {
                return `
                        <div class="mt-2">
                            <img src="${href}" alt="${escapeHtml(p)}"
                                 class="max-w-xs max-h-60 rounded-lg border border-slate-600 shadow-md cursor-pointer hover:opacity-90 transition"
                                 onclick="window.open('${href}', '_blank')"
                                 onerror="this.onerror=null; this.outerHTML='<div class=\\'text-xs text-red-400\\'>&#x274C; Image not found: ${escapeHtml(p)}</div>';" />
                            <div class="mt-1 flex items-center justify-between gap-2">
                                <code class="text-[10px] text-gray-500 font-mono truncate">${escapeHtml(p)}</code>
                                <button class="text-[10px] bg-purple-900/40 hover:bg-purple-800 text-purple-200 px-2 py-1 rounded border border-purple-700/40"
                                        onclick="openFileInEditor('${escapeHtml(p).replace(/'/g, "\\'")}')">
                                    Open
                                </button>
                            </div>
                        </div>
                    `;
            }

            return `
                    <div class="mt-2 flex items-center justify-between gap-2">
                        <a class="text-xs text-cyan-300 hover:text-cyan-200 underline font-mono truncate" href="${href}" target="_blank">${escapeHtml(p)}</a>
                        <button class="text-[10px] bg-slate-800 hover:bg-slate-700 text-gray-200 px-2 py-1 rounded border border-slate-700"
                                onclick="openFileInEditor('${escapeHtml(p).replace(/'/g, "\\'")}')">
                            Open
                        </button>
                    </div>
                `;
        }).join('');

        artifactsHtml = `
                <div class="mt-2 pt-2 border-t border-slate-700/50">
                    <div class="text-[10px] text-gray-500 font-mono mb-1">Artifacts</div>
                    ${itemsHtml}
                </div>
            `;
    }

    const bgClass = isError ? 'bg-red-900/20 border-red-700' : 'bg-green-900/20 border-green-700';
    const textClass = isError ? 'text-red-300' : 'text-green-300';
    const icon = isError ? 'fa-triangle-exclamation' : 'fa-circle-check';

    // Truncate long output for display
    let displayContent = content;
    if (typeof content === 'string' && content.length > 5000) {
        displayContent = content.substring(0, 5000) + '... (truncated)';
    }

    // T1.4: Web search results get a dedicated card with formatted content
    const _lowerToolName = (toolName || '').toLowerCase();
    if ((_lowerToolName === 'execute_web_search' || _lowerToolName === 'web_search') && !isError) {
        return _renderWebSearchResult(displayContent, toolUseId, artifactsHtml);
    }

    return `
            <div class="tool-result${isError ? ' error' : ''} my-2 px-3 py-2 ${bgClass} border rounded-lg text-xs">
                <div class="flex items-center gap-2 ${textClass} font-semibold mb-1">
                    <i class="fa-solid ${icon}"></i>
                    <span>Tool Result${toolUseId ? ` (${toolUseId.substring(0, 8)}...)` : ''}</span>
                </div>
                <pre class="font-mono text-gray-400 whitespace-pre-wrap overflow-x-auto max-h-48 overflow-y-auto">${escapeHtml(displayContent)}</pre>
                ${artifactsHtml}
            </div>
        `;
}
