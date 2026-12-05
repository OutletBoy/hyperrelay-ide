// Extracted from js/renderer.js -- static renderHtmlArtifactWidget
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

export function renderHtmlArtifactWidget(title, content, msgId, toolId, isApplied = false, isCreate = false) {
    const widgetId = `artifact-html-${msgId}-${toolId}`;
    const safeTitle = escapeHtml(title || 'HTML Preview');
    const verb = isCreate ? 'Created' : 'Updated';
    const statusText = isApplied ? verb : 'Drafting...';
    const statusIcon = isApplied ? 'fa-check' : 'fa-spinner fa-spin';

    // Sandboxed iframe with srcdoc for safe HTML preview
    const escapedContent = escapeHtml(content || '<p>Empty</p>');

    return `
        <div class="artifact-block my-3 bg-slate-900 border border-orange-500/20 rounded-lg overflow-hidden" data-artifact-id="${escapeHtml(widgetId)}" data-type="html">
            <div class="flex items-center justify-between px-3 py-2 bg-slate-800/80 border-b border-slate-700/50">
                <div class="flex items-center gap-2 text-xs">
                    <i class="fa-solid fa-globe text-orange-400"></i>
                    <span class="text-gray-200 font-medium">${safeTitle}</span>
                </div>
                <div class="text-[10px] text-gray-500 flex items-center gap-1">
                    <i class="fa-solid ${statusIcon}"></i> ${statusText}
                </div>
            </div>
            <div class="relative bg-white rounded-b-lg">
                <iframe sandbox="allow-scripts" srcdoc="${escapedContent}" class="w-full border-0 rounded-b-lg" style="min-height: 200px; max-height: 400px;" onload="this.style.height = Math.min(this.contentWindow.document.body.scrollHeight + 20, 400) + 'px'"></iframe>
            </div>
        </div>
    `;
}
