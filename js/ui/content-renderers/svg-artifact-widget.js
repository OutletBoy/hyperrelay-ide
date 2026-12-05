// Extracted from js/renderer.js -- static renderSvgArtifactWidget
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

export function renderSvgArtifactWidget(title, content, msgId, toolId, isApplied = false, isCreate = false) {
    const widgetId = `artifact-svg-${msgId}-${toolId}`;
    const safeTitle = escapeHtml(title || 'SVG Diagram');
    const verb = isCreate ? 'Created' : 'Updated';
    const statusText = isApplied ? verb : 'Drafting...';
    const statusIcon = isApplied ? 'fa-check' : 'fa-spinner fa-spin';

    // Sanitize SVG: only allow the SVG content itself, escape script tags
    let svgContent = (content || '').replace(/<script[\s\S]*?<\/script>/gi, '');
    // Extract just the <svg>...</svg> if present
    const svgMatch = svgContent.match(/<svg[\s\S]*?<\/svg>/i);
    const renderedSvg = svgMatch ? svgMatch[0] : `<pre class="text-xs text-gray-400 p-4">${escapeHtml(content || 'No SVG content')}</pre>`;

    return `
        <div class="artifact-block my-3 bg-slate-900 border border-pink-500/20 rounded-lg overflow-hidden" data-artifact-id="${escapeHtml(widgetId)}" data-type="svg">
            <div class="flex items-center justify-between px-3 py-2 bg-slate-800/80 border-b border-slate-700/50">
                <div class="flex items-center gap-2 text-xs">
                    <i class="fa-solid fa-bezier-curve text-pink-400"></i>
                    <span class="text-gray-200 font-medium">${safeTitle}</span>
                </div>
                <div class="text-[10px] text-gray-500 flex items-center gap-1">
                    <i class="fa-solid ${statusIcon}"></i> ${statusText}
                </div>
            </div>
            <div class="p-4 bg-white/5 flex items-center justify-center max-h-96 overflow-auto">
                ${renderedSvg}
            </div>
        </div>
    `;
}
