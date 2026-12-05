function escapeApprovalHtml(value) {
    return String(value || '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function formatApprovalParams(params) {
    try {
        return JSON.stringify(params || {}, null, 2);
    } catch (_) {
        return '{}';
    }
}

export function renderApprovalCardHtml(eventData = {}) {
    const approvalSessionId = String(eventData.session_id || '');
    const approvalAgentId = String(eventData.agent_id || '');
    const toolName = String(eventData.tool || 'tool');
    const paramsText = formatApprovalParams(eventData.params);

    return `
        <div class="approval-card my-3 p-4 bg-amber-900/40 border border-amber-500/60 rounded-lg" data-session-id="${escapeApprovalHtml(approvalSessionId)}" data-agent-id="${escapeApprovalHtml(approvalAgentId)}">
            <div class="flex items-center gap-2 mb-2">
                <i class="fa-solid fa-shield-halved text-amber-400"></i>
                <span class="text-amber-300 font-semibold">Tool Approval Required</span>
            </div>
            <div class="text-sm text-gray-300 mb-3">
                <span class="text-white font-mono">${escapeApprovalHtml(toolName)}</span> wants to execute:
                <pre class="mt-2 p-2 bg-black/40 rounded text-xs overflow-x-auto">${escapeApprovalHtml(paramsText)}</pre>
            </div>
            <div class="flex gap-2">
                <button onclick="approveAgentTool('${escapeApprovalHtml(approvalSessionId)}')"
                        class="px-4 py-2 bg-green-600 hover:bg-green-500 text-white rounded text-sm font-medium transition-colors">
                    <i class="fa-solid fa-check mr-1"></i> Approve
                </button>
                <button onclick="rejectAgentTool('${escapeApprovalHtml(approvalSessionId)}')"
                        class="px-4 py-2 bg-red-600 hover:bg-red-500 text-white rounded text-sm font-medium transition-colors">
                    <i class="fa-solid fa-xmark mr-1"></i> Reject
                </button>
            </div>
        </div>`;
}

window.ApprovalCardRenderer = {
    renderApprovalCardHtml,
};
