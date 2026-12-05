// Extracted from js/renderer.js -- static renderMermaidArtifactWidget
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

export function renderMermaidArtifactWidget(title, content, msgId, toolId, isApplied = false, isCreate = false) {
    const widgetId = `artifact-mermaid-${msgId}-${toolId}`;
    const safeTitle = escapeHtml(title || 'Mermaid Diagram');
    const verb = isCreate ? 'Created' : 'Updated';
    const statusText = isApplied ? verb : 'Drafting...';
    const statusIcon = isApplied ? 'fa-check' : 'fa-spinner fa-spin';

    // Strip mermaid fences if present
    let mermaidCode = (content || '').trim();
    const mermaidFenceMatch = mermaidCode.match(/^```mermaid\n?([\s\S]*?)```\s*$/);
    if (mermaidFenceMatch) {
        mermaidCode = mermaidFenceMatch[1].trim();
    }

    // Render as code block with a mermaid class for potential client-side rendering
    return `
        <div class="artifact-block my-3 bg-slate-900 border border-purple-500/20 rounded-lg overflow-hidden" data-artifact-id="${escapeHtml(widgetId)}" data-type="mermaid">
            <div class="flex items-center justify-between px-3 py-2 bg-slate-800/80 border-b border-slate-700/50">
                <div class="flex items-center gap-2 text-xs">
                    <i class="fa-solid fa-diagram-project text-purple-400"></i>
                    <span class="text-gray-200 font-medium">${safeTitle}</span>
                </div>
                <div class="text-[10px] text-gray-500 flex items-center gap-1">
                    <i class="fa-solid ${statusIcon}"></i> ${statusText}
                </div>
            </div>
            <div class="p-4 bg-slate-800/30 max-h-96 overflow-auto">
                <pre class="mermaid text-xs font-mono text-gray-300 whitespace-pre-wrap">${escapeHtml(mermaidCode)}</pre>
            </div>
        </div>
    `;
}
