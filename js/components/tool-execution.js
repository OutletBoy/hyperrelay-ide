// ================================================================
// T6.8b — Tool Widget System + Execution + Continuation Queue
// Extracted from index.html lines 3150–3498
// ================================================================

import { stopController } from '../features/streaming/stop-controller.js';
import { askNewEngine } from '../services/engine_dispatcher.js';

// State vars (moved from inline script — only used by this module)
// stopall-b: a Stop empties the queue (a queued continuation never starts after one).
const toolContinuationQueue = stopController.queue();
let isToolContinuationStreaming = false;

// ==========================================
// TOOL WIDGET SYSTEM - Handle AI tool calls like read_file
// ==========================================
function createToolWidget(toolCode, content, messageId) {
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
                    <code class="text-${color}-200 bg-${color}-900/50 px-2 py-0.5 rounded">${window.escapeHtmlForDiff(filePath)}</code>
                    ${lineRange ? `<span class="text-${color}-400/70">(${lineRange})</span>` : ''}
                </div>
                <button class="tool-execute-btn text-xs bg-${color}-600 hover:bg-${color}-500 text-white px-3 py-1 rounded transition-all flex items-center gap-1"
                        onclick="executeToolCall('${widgetId}', '${toolCode}', '${encodeURIComponent(filePath)}')">
                    <i class="fa-solid fa-play"></i> Execute
                </button>
            </div>
            <div class="tool-output hidden p-3 bg-black/40 text-xs font-mono text-gray-300 max-h-64 overflow-auto"></div>
        </div>`;
}

// Execute a tool call (read_file, list_dir, search, etc.)
// PROMPT 8.2: Added skipContinuation param - when true, caller handles batched continuation
// stopall-e: *cause* is the flow's stamp, taken now (before the read or search wait): the person's click
// (the Execute button), or auto-pilot's own. A Stop during the wait refuses the continuation.
async function executeToolCall(widgetId, toolCode, encodedPath, skipContinuation = false,
                               cause = stopController.stampClick()) {
    const widget = document.querySelector(`[data-tool-id="${widgetId}"]`);
    if (!widget) return;

    const btn = widget.querySelector('.tool-execute-btn');
    const output = widget.querySelector('.tool-output');
    const filePath = decodeURIComponent(encodedPath);

    // Show loading state
    btn.disabled = true;
    btn.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> Running...';
    output.classList.remove('hidden');
    output.innerHTML = '<span class="text-gray-500">Executing...</span>';

    try {
        let result;

        if (toolCode === 'read_file') {
            let path = filePath;
            let startLine = null, endLine = null;
            const rangeMatch = filePath.match(/^(.+):(\d+)-(\d+)$/);
            if (rangeMatch) {
                path = rangeMatch[1];
                startLine = parseInt(rangeMatch[2]);
                endLine = parseInt(rangeMatch[3]);
            }
            const response = await fetch(`/api/files/read?path=${encodeURIComponent(path)}`);
            if (response.ok) {
                const data = await response.json();
                let content = data.content || '';
                if (startLine && endLine) {
                    const lines = content.split('\n');
                    content = lines.slice(startLine - 1, endLine).join('\n');
                }
                result = { success: true, content: content, toolType: 'read_file', query: path };
                console.log(`[TOOL] ✅ read_file success for: ${path}`);
                // PROMPT 8.2: Only schedule continuation if not batched by Auto-Pilot
                if (!skipContinuation) {
                    stopController.later(() => continueWithToolResults('read_file', path, content, cause), 300);   // stopall-b
                }
            } else {
                result = { success: false, error: 'File not found' };
            }
        } else if (toolCode === 'list_dir' || toolCode === 'read_dir') {
            const response = await fetch('/api/files/list');
            if (response.ok) {
                const files = await response.json();
                const listingText = files.join('\n');
                result = { success: true, content: listingText, toolType: toolCode, query: filePath };
                // PROMPT 8.2: Only schedule continuation if not batched by Auto-Pilot
                if (!skipContinuation) {
                    stopController.later(() => continueWithToolResults(toolCode, filePath, listingText, cause), 300);
                }
            } else {
                result = { success: false, error: 'Failed to list directory' };
            }
        } else if (toolCode === 'search') {
            const searchQuery = filePath;
            console.log(`[TOOL] Executing web search: "${searchQuery}"`);
            const response = await fetch(`/api/tools/search?q=${encodeURIComponent(searchQuery)}`);
            if (response.ok) {
                const data = await response.json();
                const searchResults = data.results || 'No results found';
                result = { success: true, content: searchResults, toolType: 'search', query: searchQuery };
                // PROMPT 8.2: Only schedule continuation if not batched by Auto-Pilot
                if (!skipContinuation) {
                    stopController.later(() => continueWithToolResults('search', searchQuery, searchResults, cause), 500);
                }
            } else {
                const errData = await response.json().catch(() => ({}));
                result = { success: false, error: errData.error || 'Search failed' };
            }
        } else {
            result = { success: false, error: `Unknown tool: ${toolCode}` };
        }

        // Update UI
        if (result.success) {
            btn.innerHTML = '<i class="fa-solid fa-check"></i> Done';
            btn.className = btn.className.replace(/bg-\w+-600/, 'bg-green-600');
            output.innerHTML = `<pre class="whitespace-pre-wrap text-green-300">${window.escapeHtmlForDiff(result.content)}</pre>`;
            console.log(`[TOOL] ${toolCode} executed successfully`);
        } else {
            btn.innerHTML = '<i class="fa-solid fa-xmark"></i> Failed';
            btn.className = btn.className.replace(/bg-\w+-600/, 'bg-red-600');
            output.innerHTML = `<span class="text-red-400">${result.error}</span>`;
        }
    } catch (error) {
        btn.innerHTML = '<i class="fa-solid fa-xmark"></i> Error';
        btn.className = btn.className.replace(/bg-\w+-600/, 'bg-red-600');
        output.innerHTML = `<span class="text-red-400">${window.escapeHtmlForDiff(error.message)}</span>`;
    }
}

// Continue AI response after tool execution (e.g., search results)
// PROMPT 5.1 FIX: Now enqueues and serializes to prevent concurrent 429 errors
// stopall-b: *cause* is the stamp of the flow that asked for it (auto-pilot); a flow stopped since is refused.
async function continueWithToolResults(toolType, query, results, cause = null) {
    console.log(`[TOOL-CONTINUE] 📥 Enqueueing ${toolType} continuation...`);
    if (!toolContinuationQueue.push({ toolType, query, results, stopStamp: cause })) return;

    // If already streaming, the queue will be drained by processNextToolContinuation
    if (isToolContinuationStreaming) {
        console.log(`[TOOL-CONTINUE] ⏳ Queue size: ${toolContinuationQueue.length} (waiting for current stream)`);
        return;
    }

    // Start processing the queue
    processNextToolContinuation();
}

// PROMPT 5.1: Process tool continuations one at a time.
// oneengine-a: a continuation is answered by the new engine -- the results go in as the chat's next
// message (shown, saved, answered), the twin of the old legacy V1 stream that answered them
// off the record. A Stop empties the queue, and a continuation whose flow was stopped since
// (*stopStamp*) sends nothing.
async function processNextToolContinuation() {
    if (isToolContinuationStreaming) return;
    const item = toolContinuationQueue.shift();
    if (!item) return;

    const { toolType, query, results, stopStamp } = item;
    isToolContinuationStreaming = true;
    try {
        const what = toolType === 'batch' ? 'the tools (' + query + ')' : toolType + ' ' + query;
        await askNewEngine('Results of ' + what + ':\n\n' + results + '\n\nPlease continue from these results.', stopStamp);
    } catch (err) {
        if (!stopController.isStop(err)) console.error('[TOOL-CONTINUE] the new engine could not be asked:', err);
    } finally {
        isToolContinuationStreaming = false;
        if (toolContinuationQueue.length > 0) processNextToolContinuation();
    }
}

// ── Window Exposures ──
window.createToolWidget = createToolWidget;
window.executeToolCall = executeToolCall;
window.continueWithToolResults = continueWithToolResults;
window.processNextToolContinuation = processNextToolContinuation;

// ── Exports ──
export { createToolWidget, executeToolCall, continueWithToolResults, processNextToolContinuation };
