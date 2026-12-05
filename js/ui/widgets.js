/**
 * HyperRelay UI Widgets
 * Generates HTML for interactive elements (Tools, Patches, Files) in the chat.
 */

import { escapeHtml } from '../core/utils.js'; // We'll create this next

export const WidgetFactory = {
    /**
     * Creates a Tool Execution Widget (read_file, list_dir, etc.)
     */
    createToolWidget(toolCode, content, messageId) {
        const widgetId = `tool-${Date.now()}-${Math.random().toString(36).substr(2, 6)}`;

        // Parse content for line ranges (e.g., "file.html:150-180")
        let filePath = content;
        let lineRange = '';
        const rangeMatch = content.match(/^(.+):(\d+)-(\d+)$/);
        if (rangeMatch) {
            filePath = rangeMatch[1];
            lineRange = `lines ${rangeMatch[2]}-${rangeMatch[3]}`;
        }

        const iconMap = {
            'read_file': 'fa-file-code',
            'write_file': 'fa-file-pen',
            'list_dir': 'fa-folder-tree',
            'search': 'fa-magnifying-glass',
            'run_command': 'fa-terminal'
        };
        const icon = iconMap[toolCode] || 'fa-wrench';

        const colorMap = {
            'read_file': 'blue',
            'write_file': 'green',
            'list_dir': 'yellow',
            'search': 'purple',
            'run_command': 'orange'
        };
        const color = colorMap[toolCode] || 'gray';

        return `
            <div class="tool-widget my-3 bg-${color}-900/30 border border-${color}-500/50 rounded-lg overflow-hidden" data-tool-id="${widgetId}" data-tool-code="${toolCode}" data-tool-path="${filePath}">
                <div class="flex justify-between items-center px-3 py-2 bg-${color}-900/50">
                    <div class="flex items-center gap-2 text-${color}-300 text-xs font-mono">
                        <i class="fa-solid ${icon}"></i>
                        <span class="font-bold uppercase">${toolCode.replace('_', ' ')}</span>
                        <code class="text-${color}-200 bg-${color}-900/50 px-2 py-0.5 rounded">${escapeHtml(filePath)}</code>
                        ${lineRange ? `<span class="text-${color}-400/70">(${lineRange})</span>` : ''}
                    </div>
                    <button class="tool-execute-btn text-xs bg-${color}-600 hover:bg-${color}-500 text-white px-3 py-1 rounded transition-all flex items-center gap-1"
                            data-widget-id="${widgetId}"
                            data-tool-code="${toolCode}"
                            data-path="${encodeURIComponent(filePath)}">
                        <i class="fa-solid fa-play"></i> Execute
                    </button>
                </div>
                <div class="tool-output hidden p-3 bg-black/40 text-xs font-mono text-gray-300 max-h-64 overflow-auto"></div>
            </div>`;
    },

    /**
     * Creates a Patch Preview Widget
     */
    createPatchWidget(filepath, searchBlock, replaceBlock, messageId) {
        const blockId = 'patch-preview-' + Math.random().toString(36).substr(2, 9);
        const safeFilepath = filepath.replace(/"/g, '&quot;').replace(/'/g, '&#39;');
        const encodedSearch = encodeURIComponent(searchBlock);
        const encodedReplace = encodeURIComponent(replaceBlock);

        // Note: State check logic moved to UI controller, here we just render base state
        // The controller will update button state on load

        return `
            <div class="patch-card my-4 bg-amber-900/20 rounded-lg overflow-hidden border border-amber-600 shadow-lg" 
                 data-filepath="${safeFilepath}"
                 data-message-id="${messageId}"
                 data-diff-container="${blockId}">
                <div class="flex justify-between items-center px-4 py-2 bg-amber-900/40 border-b border-amber-700">
                    <span class="text-sm text-amber-300 flex items-center gap-2">
                        <i class="fa-solid fa-scissors"></i> PATCH: <code class="bg-amber-900/50 px-2 py-0.5 rounded">${escapeHtml(filepath)}</code>
                    </span>
                    <button class="apply-patch-btn bg-amber-600 hover:bg-amber-500 text-white px-3 py-1 rounded text-xs flex items-center gap-2 transition-all" 
                        data-filepath="${safeFilepath}" 
                        data-encoded-search="${encodedSearch}" 
                        data-encoded-replace="${encodedReplace}" 
                        data-message-id="${messageId}">
                        <i class="fa-solid fa-wand-magic-sparkles"></i> Apply Patch
                    </button>
                </div>
                <div id="${blockId}" class="p-3 font-mono text-xs overflow-x-auto bg-gray-950/50">
                    <i class="fa-solid fa-spinner fa-spin text-amber-400"></i> <span class="text-amber-300">Loading diff preview...</span>
                </div>
                <div class="hidden patch-search-data">${encodedSearch}</div>
                <div class="hidden patch-replace-data">${encodedReplace}</div>
                <div class="patch-status hidden px-4 py-2 border-t border-amber-700 text-xs"></div>
            </div>`;
    },

    /**
     * Phase E: Creates a Tool Approval Widget for high-risk tools
     * Shows approve/reject buttons for tools that need user confirmation
     */
    createToolApprovalWidget(sessionId, tool, params, message) {
        const widgetId = `approval-${Date.now()}-${Math.random().toString(36).substr(2, 6)}`;
        const paramsStr = JSON.stringify(params, null, 2);
        
        return `
            <div class="tool-approval-widget my-4 bg-red-900/30 border border-red-500/50 rounded-lg overflow-hidden" 
                 data-widget-id="${widgetId}" 
                 data-session-id="${sessionId}">
                <div class="px-4 py-3 bg-red-900/50 border-b border-red-700">
                    <div class="flex items-center gap-2 text-red-300 text-sm font-bold">
                        <i class="fa-solid fa-shield-halved"></i>
                        Tool Approval Required
                    </div>
                    <p class="text-red-200/80 text-xs mt-1">${escapeHtml(message || 'This tool requires your approval to execute.')}</p>
                </div>
                <div class="p-3 bg-black/40">
                    <div class="flex items-center gap-2 text-red-300 text-xs font-mono mb-2">
                        <i class="fa-solid fa-terminal"></i>
                        <span class="font-bold">${escapeHtml(tool)}</span>
                    </div>
                    <pre class="text-xs text-gray-300 bg-gray-900/50 p-2 rounded overflow-x-auto max-h-32">${escapeHtml(paramsStr)}</pre>
                </div>
                <div class="flex gap-2 p-3 bg-red-900/30 border-t border-red-700">
                    <button class="tool-approve-btn flex-1 bg-green-600 hover:bg-green-500 text-white px-4 py-2 rounded text-sm font-bold transition-all flex items-center justify-center gap-2"
                            data-session-id="${sessionId}"
                            data-action="approve">
                        <i class="fa-solid fa-check"></i> Approve
                    </button>
                    <button class="tool-reject-btn flex-1 bg-red-600 hover:bg-red-500 text-white px-4 py-2 rounded text-sm font-bold transition-all flex items-center justify-center gap-2"
                            data-session-id="${sessionId}"
                            data-action="reject">
                        <i class="fa-solid fa-xmark"></i> Reject
                    </button>
                </div>
            </div>`;
    }
};
