/**
 * toolResultHandler -- processes tool_result events from the streaming pipeline.
 *
 * Handles two distinct payload shapes:
 *  - Rebuild-engine shape: {tool_use_id, content, is_error} -- routed to
 *    ToolResultCardRenderer for structured card resolution.
 *  - Stable-engine shape: {id, tool, output, diff, call_id, ...} -- renders
 *    inline output text and diff widgets into the active content bubble.
 *
 * No module-level imports -- all collaborators accessed via window.* globals
 * so this module remains side-effect-free on load.
 */

/**
 * @param {import('../stream-state.js').StreamState} state
 * @param {object} event
 */
export function toolResultHandler(state, event) {
    const contentDiv = state.contentDiv;
    const activeTools = state.activeTools;
    const currentSessionId = state.currentSessionId;

    // Wave3a/T1: Rebuild engine payload shape detection.
    // Rebuild fires tool_result with {tool_use_id, content,
    // is_error}; Stable fires with {id, tool, output, diff,
    // call_id, ...}.  Discriminator: presence of tool_use_id
    // and absence of Stable's output/diff/id/call_id.
    const isRebuildShape = event
        && typeof event.tool_use_id === 'string'
        && event.output == null
        && event.diff == null
        && event.id == null
        && event.call_id == null;
    if (isRebuildShape && window.ToolResultCardRenderer && contentDiv) {
        const tuid = event.tool_use_id;
        const resolved = window.ToolResultCardRenderer.resolveToolResultCard(contentDiv, {
            toolUseId: tuid,
            content: event.content,
            isError: !!event.is_error,
        });
        if (resolved && activeTools[tuid]) {
            // Replace the cached element reference with the
            // newly mounted resolved card so any later code
            // that touches activeTools[tuid].card sees the
            // current DOM node.
            activeTools[tuid].card = resolved;
            activeTools[tuid].statusEl = null;
            activeTools[tuid].argsEl = null;
        }
        if (resolved && window.RoleCardEnhancer) {
            window.RoleCardEnhancer.enhanceRoleCard(resolved);
        }
        // Hotfix-10: a freshly resolved file_edit/file_write card
        // becomes the new latest-on-path; the previous latest now
        // transitions to data-fdc-stale="true". Re-run the walk on
        // the message's contentDiv so the staleness map updates.
        if (typeof window.applyDiffCardStaleness === 'function') window.applyDiffCardStaleness(state.contentDiv);
        if (window.ScrollManager) window.ScrollManager.onContentAdded();
        return;
    }

    // T1.4: Show tool result content in the tool card (live streaming)
    const toolName = event.tool || event.name || '';
    const toolOutput = event.output || '';
    const callId = event.id || event.call_id;

    if (toolOutput && callId && activeTools[callId]) {
        const toolData = activeTools[callId];
        const lowerToolName = toolName.toLowerCase();

        // Web search: render formatted result below the query
        if (lowerToolName === 'execute_web_search' || lowerToolName === 'web_search') {
            // Build the accordion container
            const resultContainer = document.createElement('div');
            resultContainer.className = 'tool-result-content border-t border-blue-500/20';

            // Build the content HTML via SequentialRenderer or fallback
            let innerHtml;
            if (window.SequentialRenderer && window.SequentialRenderer._renderWebSearchResult) {
                innerHtml = window.SequentialRenderer._renderWebSearchResult(toolOutput, callId, '');
            } else {
                const escapedOutput = toolOutput.replace(/</g, '&lt;').replace(/>/g, '&gt;');
                innerHtml = `
                    <details open class="web-search-result my-2 bg-blue-950/20 border border-blue-500/20 rounded-lg overflow-hidden group">
                        <summary class="flex items-center gap-2 px-3 py-2 cursor-pointer select-none hover:bg-blue-900/20 transition-colors">
                            <i class="fa-solid fa-chevron-down text-blue-400/50 text-[10px] transition-transform group-open:rotate-0 -rotate-90"></i>
                            <span class="text-[10px] text-blue-400/60 font-mono uppercase tracking-wider">Search Results</span>
                        </summary>
                        <div class="px-3 py-2 text-xs text-gray-300 leading-relaxed max-h-96 overflow-y-auto whitespace-pre-wrap border-t border-blue-500/10">${escapedOutput}</div>
                    </details>
                `;
            }

            // T1.4: Typewriter-style progressive rendering
            // Parse the final HTML once, then stream it in character chunks
            // to give the visual impression of live streaming.
            resultContainer.style.opacity = '0';
            resultContainer.style.maxHeight = '0';
            resultContainer.style.overflow = 'hidden';
            resultContainer.style.transition = 'opacity 0.3s ease, max-height 0.5s ease';
            toolData.card.appendChild(resultContainer);

            // Expand animation after DOM insertion
            requestAnimationFrame(() => {
                resultContainer.innerHTML = innerHtml;
                resultContainer.style.opacity = '1';
                resultContainer.style.maxHeight = '2000px';
                // After transition completes, remove max-height constraint
                setTimeout(() => {
                    resultContainer.style.maxHeight = 'none';
                    resultContainer.style.overflow = '';
                }, 550);
            });

            // Update status to completed
            if (toolData.statusEl) {
                toolData.statusEl.innerHTML = '<i class="fa-solid fa-check"></i> Completed';
                toolData.statusEl.className = 'status-indicator text-[10px] text-green-400 font-mono flex items-center gap-2';
            }
            if (window.ScrollManager) window.ScrollManager.onContentAdded();
        }
        // Non-web-search tools: show output in collapsible section
        else if (toolOutput.length > 10) {
            // Only show for tools with meaningful output (not file tools handled by diff)
            const skipTools = ['write_file', 'create_file', 'patch_file', 'read_file'];
            if (!skipTools.includes(lowerToolName)) {
                const existing = toolData.card.querySelector('.tool-result-output');
                if (!existing) {
                    const outputContainer = document.createElement('div');
                    outputContainer.className = 'tool-result-output border-t border-gray-800';
                    const escapedOut = toolOutput.replace(/</g, '&lt;').replace(/>/g, '&gt;');
                    const truncated = escapedOut.length > 2000 ? escapedOut.substring(0, 2000) + '... (truncated)' : escapedOut;
                    outputContainer.innerHTML = `
                        <details class="px-2 py-1">
                            <summary class="text-[10px] text-gray-500 font-mono cursor-pointer">Output (${toolOutput.length} chars)</summary>
                            <pre class="mt-1 text-[10px] text-gray-400 font-mono whitespace-pre-wrap max-h-48 overflow-y-auto">${truncated}</pre>
                        </details>
                    `;
                    toolData.card.appendChild(outputContainer);
                }
            }
        }
    }

    // Phase 22: Render inline diff widget if tool_result contains diff data
    const diffData = event.diff;
    if (diffData && window.DiffViewer && callId) {
        // Phase 29 Bug Fix: Deduplication guard -- prevent duplicate diff widgets
        // from SSE retries, buffer replays, or Ghost Hunter re-emissions
        const existingWidget = contentDiv.querySelector('[data-widget-id="diff-' + callId + '"]');
        if (existingWidget) return;
        // Phase 29: Pass staging options if tool result is staged
        const diffOptions = event.staged ? {
            staged: true,
            sessionId: currentSessionId,
            filepath: event.staged_filepath || diffData.filepath || '',
            callId: callId || ''
        } : { callId: callId || '' };
        const diffHtml = window.DiffViewer.renderDiffWidget(diffData, callId, currentSessionId, diffOptions);
        if (diffHtml) {
            // BUG 17 FIX: Insert diff widget right after its matching tool card
            // to maintain correct content flow ordering during streaming.
            // Previously shadowed outer contentDiv with getElementById(activeBubbleId)
            // which appended to the bubble wrapper, not the .stream-content flow.
            const toolCard = callId ? document.getElementById(callId) : null;
            if (toolCard && toolCard.parentNode === contentDiv) {
                toolCard.insertAdjacentHTML('afterend', diffHtml);
                // Phase 30.5: Annotate tool card with filepath for delegation handler + CSS.
                // Event delegation on #chat-history (index.html) handles click-to-open.
                const _fp = event.staged_filepath || diffData.filepath || '';
                if (_fp) {
                    toolCard.setAttribute('data-filepath', _fp);
                    toolCard.title = 'Click to open ' + _fp + ' in editor';
                }
            } else {
                contentDiv.insertAdjacentHTML('beforeend', diffHtml);
            }
            window.DiffViewer.bindDiffActions(contentDiv);
            // Phase 29: Notify StagingManager of new staged file
            if (event.staged && window.StagingManager) {
                window.StagingManager.addFile(
                    event.staged_filepath || diffData.filepath || '',
                    currentSessionId,
                    event.change_type || diffData.diff_type || 'modify',
                    diffData.stats || { additions: 0, deletions: 0 }
                );
                // BUG 25 FIX: Auto-refresh editor if the staged file is currently open.
                // Without this, the editor shows stale content until manually reopened.
                var _stagedFp = event.staged_filepath || diffData.filepath || '';
                if (_stagedFp && typeof window.openFileInEditor === 'function') {
                    var _activeTab = document.getElementById('active-tab-name');
                    var _activePath = _activeTab ? (_activeTab.getAttribute('data-full-path') || _activeTab.textContent || '') : '';
                    var _normActive = _activePath.replace(/\\/g, '/').replace(/^\.\//, '');
                    var _normStaged = _stagedFp.replace(/\\/g, '/').replace(/^\.\//, '');
                    if (_normActive && (_normActive === _normStaged ||
                        _normActive.endsWith('/' + _normStaged) ||
                        _normStaged.endsWith('/' + _normActive))) {
                        window.openFileInEditor(_stagedFp);
                    }
                }
            }
            // Phase 30: Add staged filepath to projectFiles so file refs detect it as existing
            var stagedPath = event.staged_filepath || diffData.filepath || '';
            if (stagedPath && Array.isArray(window.projectFiles)) {
                var normStaged = stagedPath.replace(/\\/g, '/').replace(/^\.\//, '');
                var alreadyKnown = window.projectFiles.some(function (f) {
                    var nf = f.replace(/\\/g, '/').replace(/^\.\//, '');
                    return nf === normStaged || nf.endsWith('/' + normStaged);
                });
                if (!alreadyKnown) {
                    window.projectFiles.push(stagedPath);
                }
                // Undim any already-rendered file refs that match this path
                var dimmedRefs = contentDiv.querySelectorAll('.file-ref-dimmed');
                dimmedRefs.forEach(function (ref) {
                    var refPath = (ref.getAttribute('data-filepath') || '').replace(/\\/g, '/').replace(/^\.\//, '');
                    if (refPath === normStaged || normStaged.endsWith('/' + refPath) || refPath.endsWith('/' + normStaged)) {
                        ref.classList.remove('file-ref-dimmed');
                        ref.title = ref.getAttribute('data-filepath') || '';
                    }
                });
            }
            // Phase 24: Notify scroll manager of new content
            if (window.ScrollManager) window.ScrollManager.onContentAdded();
        }
    }
}
