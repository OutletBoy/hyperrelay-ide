// Extracted from js/renderer.js -- static renderGenericArtifactCard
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

// T1.1: NEW ARTIFACT WIDGET RENDERERS
export function renderGenericArtifactCard(artifactType, title, isApplied = false, isCreate = false) {
    const typeIcons = {
        task: { icon: 'fa-list-check', color: 'green' },
        plan: { icon: 'fa-map', color: 'blue' },
        walkthrough: { icon: 'fa-route', color: 'amber' },
        code: { icon: 'fa-code', color: 'cyan' },
        html: { icon: 'fa-globe', color: 'orange' },
        svg: { icon: 'fa-bezier-curve', color: 'pink' },
        mermaid: { icon: 'fa-diagram-project', color: 'purple' }
    };
    const cfg = typeIcons[artifactType] || { icon: 'fa-file-alt', color: 'gray' };
    const verb = isCreate ? 'Created' : 'Updated';
    const statusText = isApplied ? verb : 'In Progress';
    const statusIcon = isApplied ? 'fa-check' : 'fa-spinner fa-spin';

    return `
        <div class="artifact-block my-2 bg-slate-800/40 border border-slate-700/50 rounded-lg overflow-hidden" data-type="${escapeHtml(artifactType)}">
            <div class="flex items-center gap-3 px-3 py-2.5">
                <div class="w-7 h-7 rounded-md bg-${cfg.color}-500/20 flex items-center justify-center flex-shrink-0">
                    <i class="fa-solid ${cfg.icon} text-${cfg.color}-400 text-sm"></i>
                </div>
                <div class="flex-1 min-w-0">
                    <div class="text-sm font-medium text-gray-200">${escapeHtml(title)}</div>
                    <div class="text-xs text-gray-500">${artifactType} artifact</div>
                </div>
                <div class="text-[10px] text-gray-500 flex items-center gap-1">
                    <i class="fa-solid ${statusIcon}"></i> ${statusText}
                </div>
            </div>
        </div>
    `;
}
