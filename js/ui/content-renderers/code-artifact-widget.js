// Extracted from js/renderer.js -- static renderCodeArtifactWidget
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

export function renderCodeArtifactWidget(title, content, msgId, toolId, isApplied = false, isCreate = false) {
    const widgetId = `artifact-code-${msgId}-${toolId}`;
    const safeTitle = escapeHtml(title || 'Code');
    const verb = isCreate ? 'Created' : 'Updated';
    const statusText = isApplied ? verb : 'Drafting...';
    const statusIcon = isApplied ? 'fa-check' : 'fa-spinner fa-spin';

    // Extract language hint from first line if it's a fenced code block
    let lang = '';
    let codeBody = content || '';
    const fenceMatch = codeBody.match(/^```(\w*)\n?([\s\S]*?)```\s*$/);
    if (fenceMatch) {
        lang = fenceMatch[1] || '';
        codeBody = fenceMatch[2] || '';
    }
    const langLabel = lang ? ` (${escapeHtml(lang)})` : '';

    return `
        <div class="artifact-block my-3 bg-slate-900 border border-cyan-500/20 rounded-lg overflow-hidden" data-artifact-id="${escapeHtml(widgetId)}" data-type="code">
            <div class="flex items-center justify-between px-3 py-2 bg-slate-800/80 border-b border-slate-700/50">
                <div class="flex items-center gap-2 text-xs">
                    <i class="fa-solid fa-code text-cyan-400"></i>
                    <span class="text-gray-200 font-medium">${safeTitle}${langLabel}</span>
                </div>
                <div class="text-[10px] text-gray-500 flex items-center gap-1">
                    <i class="fa-solid ${statusIcon}"></i> ${statusText}
                </div>
            </div>
            <pre class="m-0 p-4 overflow-x-auto text-xs font-mono bg-[#1e1e1e] text-[#d4d4d4] leading-relaxed max-h-80 overflow-y-auto"><code>${escapeHtml(codeBody)}</code></pre>
        </div>
    `;
}
