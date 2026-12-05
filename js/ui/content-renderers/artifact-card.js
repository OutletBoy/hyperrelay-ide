// Extracted from js/renderer.js -- static renderArtifactCard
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

// PHASE 35.4: Render pretty artifact card (Windsurf-style)
export function renderArtifactCard(type, filename, relativePath) {
    const icons = {
        task: { icon: 'fa-list-check', color: 'green', label: 'Task' },
        plan: { icon: 'fa-map', color: 'blue', label: 'Plan' },
        walkthrough: { icon: 'fa-route', color: 'amber', label: 'Walkthrough' },
        code: { icon: 'fa-code', color: 'cyan', label: 'Code' },
        html: { icon: 'fa-globe', color: 'orange', label: 'HTML Preview' },
        svg: { icon: 'fa-bezier-curve', color: 'pink', label: 'SVG Diagram' },
        mermaid: { icon: 'fa-diagram-project', color: 'purple', label: 'Mermaid Diagram' }
    };
    const config = icons[type] || icons.task;
    const safePath = relativePath.replace(/'/g, "\\'");

    return `
        <div class="artifact-card my-2 bg-slate-800/60 border border-slate-700/50 rounded-lg overflow-hidden hover:border-${config.color}-500/30 transition-all cursor-pointer group"
             onclick="openFileInEditor('${safePath}')">
            <div class="flex items-center gap-3 px-3 py-2.5">
                <div class="w-7 h-7 rounded-md bg-${config.color}-500/20 flex items-center justify-center flex-shrink-0">
                    <i class="fa-solid ${config.icon} text-${config.color}-400 text-sm"></i>
                </div>
                <div class="flex-1 min-w-0">
                    <div class="text-sm font-medium text-gray-200 group-hover:text-white transition-colors">${config.label} Created</div>
                    <div class="text-xs text-gray-500 truncate font-mono">${escapeHtml(filename)}</div>
                </div>
                <i class="fa-solid fa-chevron-right text-gray-600 group-hover:text-gray-400 transition-colors text-xs"></i>
            </div>
        </div>
    `;
}
