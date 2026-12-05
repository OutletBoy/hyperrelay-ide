// ========== PHASE 1.7.2: SEQUENTIAL CONTENT RENDERER -- FACADE ==========
// Thin facade over js/ui/content-renderers/ extracted modules.
// Preserves the SequentialRenderer class API for zero-impact on all call sites.
// The render() method orchestration logic stays here; the 11 renderer functions
// now live in standalone modules under js/ui/content-renderers/.
// Refactored by Sprint 11 Wave 1A.

import { renderTaskArtifactWidget } from './ui/content-renderers/task-artifact-widget.js';
import { renderToolWidget } from './ui/content-renderers/tool-widget.js';
import { renderToolResult } from './ui/content-renderers/tool-result.js';
import { _renderWebSearchResult } from './ui/content-renderers/web-search-result.js';
import { renderArtifactCard } from './ui/content-renderers/artifact-card.js';
import { renderGenericArtifactCard } from './ui/content-renderers/generic-artifact-card.js';
import { renderCodeArtifactWidget } from './ui/content-renderers/code-artifact-widget.js';
import { renderHtmlArtifactWidget } from './ui/content-renderers/html-artifact-widget.js';
import { renderSvgArtifactWidget } from './ui/content-renderers/svg-artifact-widget.js';
import { renderMermaidArtifactWidget } from './ui/content-renderers/mermaid-artifact-widget.js';
import { _coalesceTextParts } from './ui/content-renderers/coalesce-text.js';

class SequentialRenderer {
    // entry (keypool-c2b): the saved chat entry being drawn, when the history
    // redraw has it -- the keys-paused card takes its id and agent for Continue.
    static render(contentArray, msgId, entry) {
        if (!Array.isArray(contentArray)) return '';

        // ════════════════════════════════════════════════════════════════════════
        // SAFETY NET: Normalize any turn-buffer format items ({role, content})
        // to content-part format ({type, text}) before rendering.
        // The backend should already normalize, but this prevents blank chat
        // if raw turn buffer items slip through.
        // ════════════════════════════════════════════════════════════════════════
        const normalizedArray = contentArray.map(part => {
            if (!part || typeof part !== 'object') return part;
            if (part.type) return part; // Already in content-part format
            // Turn buffer format: {role: "assistant", content: "...", is_turn_local: true}
            if (typeof part.content === 'string' && part.content.trim()) {
                return { type: 'text', text: part.content };
            }
            return part;
        });

        // ════════════════════════════════════════════════════════════════════════
        // PHASE 9.9.9: CONTENT PART COALESCING
        // During relay handoffs, text can get fragmented into many small parts.
        // Merge adjacent text parts to prevent scrambled/duplicated display.
        // ════════════════════════════════════════════════════════════════════════
        const coalescedArray = this._coalesceTextParts(normalizedArray);

        let html = '';

        // Map tool_use_id -> tool name for contextual tool_result rendering
        const toolUseNames = {};
        // Phase 29 Bug Fix: Track rendered diff widget IDs to prevent duplicate patch cards
        const renderedDiffIds = new Set();

        // PHASE 2.6: Pre-scan for successful tool_results to determine applied state
        // Maps tool_use_id -> { success: bool, output: string }
        const toolResults = {};
        // Pre-scan: for files with multiple staged patches, record which call_id is LAST.
        // Only the last staged tool_result for a given filepath gets a cumulative diff widget;
        // earlier ones are rendered as plain tool cards (no diff widget) to match the
        // single accumulated staging entry in the backend.
        const lastStagedCallIdByFilepath = {};
        coalescedArray.forEach(part => {
            if (part.type === 'tool_result' && part.staged && part.staged_filepath) {
                lastStagedCallIdByFilepath[part.staged_filepath] = part.tool_use_id || '';
            }
        });

        coalescedArray.forEach(part => {
            if (part.type === 'tool_use' || part.type === 'tool') {
                const toolId = part.id || '';
                const name = part.name || part.tool || '';
                if (toolId && name) toolUseNames[toolId] = name;
            }
            if (part.type === 'tool_result') {
                const toolUseId = part.tool_use_id || '';
                const content = part.content || part.output || '';
                const isError = part.is_error || false;
                // Detect success by looking for "successfully" or absence of error
                const isSuccess = !isError && (
                    content.toLowerCase().includes('success') ||
                    content.toLowerCase().includes('wrote') ||
                    content.toLowerCase().includes('created') ||
                    content.toLowerCase().includes('executed') ||
                    !content.toLowerCase().includes('error')
                );
                toolResults[toolUseId] = { success: isSuccess, output: content };
            }
        });

        const lastPoolCard = coalescedArray.reduce(
            (at, p, i) => (p && p.type === 'key_pool_paused' ? i : at), -1);

        coalescedArray.forEach((part, index) => {
            const partId = `${msgId}-part-${index}`;

            if (part.type === 'thought') {
                // Render Thought Accordion
                const content = part.text || part.content || '';
                const duration = part.duration ? `${part.duration}s` : '';

                html += `
                            <div class="content-part-thought">
                                <details class="thought-accordion bg-slate-800/50 border border-slate-700 rounded-lg my-2 overflow-hidden">
                                    <summary class="flex items-center gap-2 px-3 py-2 cursor-pointer hover:bg-slate-700/50 text-xs text-gray-400">
                                        <i class="fa-solid fa-brain text-purple-400"></i>
                                        <span class="thought-label">Thinking Process</span>
                                        ${duration ? `<span class="thought-duration text-gray-600 ml-auto">${duration}</span>` : ''}
                                        <i class="fa-solid fa-chevron-down text-gray-600 transition-transform"></i>
                                    </summary>
                                    <div class="thought-content px-3 py-2 text-xs text-gray-500 border-t border-slate-700/50 whitespace-pre-wrap max-h-96 overflow-y-auto">${this.escapeHtml(content)}</div>
                                </details>
                            </div>
                        `;
            }
            else if (part.type === 'text') {
                // Render Text (via Widget Pipeline)
                let content = part.text || part.content || '';

                // PHASE 9.9.7: Filter out raw markdown checklists that duplicate artifact content
                // The model sometimes outputs checklist items as visible text AND in tool params
                // Handle both multiline AND inline checklists (items separated by &#10; or actual newlines)
                content = content.replace(/&#10;/g, '\n').replace(/&#13;/g, '');  // Decode entities first
                content = content.replace(/[-*]\s*\[[ xX]\]\s+[^\n]+/g, '').trim();  // Strip checklist items

                // Skip empty text parts after filtering
                if (!content) return;

                // Pass through legacy formatter to handle Markdown + Widgets
                const renderedText = formatAIResponseSafe(content, partId);

                html += `<div class="content-part-text">${renderedText}</div>`;
            }
            else if (part.type === 'progress') {
                // opus55bridge-b: a saved progress note (display-only; never
                // replayed to the model). Same text path as a reply paragraph,
                // so a reloaded turn reads exactly as it streamed.
                const content = part.text || '';
                if (!content) return;
                html += `<div class="content-part-text content-part-progress">${formatAIResponseSafe(content, partId)}</div>`;
            }
            else if (part.type === 'refusal') {
                // opus55bridge-d: the provider declined. The same card the
                // live stream mounts (js/components/refusal-card.js), so a
                // reloaded chat reads exactly as it did live.
                if (window.RefusalCard) html += window.RefusalCard.html(part);
            }
            else if (part.type === 'key_pool_paused') {
                // keypool-c2a: the keys-paused card, the same component the
                // live stream builds (js/components/key-pool-card.js); one
                // card per reply -- the last one. keypool-c2b: with the saved
                // entry it carries that entry's id and agent (Continue).
                if (window.KeyPoolCard && index === lastPoolCard) html += window.KeyPoolCard.html(part, { entry });
            }
            else if (part.type === 'tool_use' || part.type === 'tool') {
                // PHASE 2.6: Render Interactive Tool Widgets
                // JSON structure: { type: "tool_use", id: "...", tool: "write_file", params: { path, content } }
                const name = part.name || part.tool || 'Unknown Tool';
                const input = part.input || part.args || part.params || {};
                const toolId = part.id || `tool-${partId}`;

                // Check if this tool has a successful result
                const result = toolResults[toolId];
                const isApplied = result?.success || false;
                const isRejected = result && !result.success && (result.output || '').toLowerCase().includes('rejected');

                html += this.renderToolWidget(name, input, msgId, toolId, isApplied, result?.output, isRejected);
            }
            else if (part.type === 'tool_result') {
                // PHASE 2.6: Render Tool Result
                const content = part.content || part.output || part.result || '';
                const toolUseId = part.tool_use_id || '';
                const isError = part.is_error || false;
                const artifacts = Array.isArray(part.artifacts) ? part.artifacts : [];
                const toolName = toolUseNames[toolUseId] || '';
                let diffData = part.diff_data || null;
                const stagedFilepath = part.staged_filepath || diffData?.filepath || '';
                const pendingFileInfo = (!part.staged && stagedFilepath && window.StagingManager && typeof window.StagingManager.getFileInfo === 'function')
                    ? window.StagingManager.getFileInfo(stagedFilepath)
                    : null;
                let isStaged = part.staged || !!pendingFileInfo;

                // MULTI-PATCH DEDUP: if multiple tool_results are staged for the same
                // filepath, only the LAST one (matching lastStagedCallIdByFilepath) gets
                // a cumulative diff widget. Earlier ones are rendered as plain tool cards
                // so they don't map to a now-deleted staging entry (backend merged them).
                if (isStaged && stagedFilepath && lastStagedCallIdByFilepath[stagedFilepath] !== undefined) {
                    if (lastStagedCallIdByFilepath[stagedFilepath] !== toolUseId) {
                        isStaged = false;
                        diffData = null; // Render as plain tool card — no fake "Applied" widget
                    }
                }

                // Inject accepted undo metadata into diffData so non-staged widgets
                // render with a working Undo button after page refresh
                if (diffData && !isStaged && (part.accepted_resolved_path || part.accepted_checkpoint_msg_id)) {
                    if (part.accepted_resolved_path) diffData.resolved_path = part.accepted_resolved_path;
                    if (part.accepted_checkpoint_msg_id) diffData.checkpoint_msg_id = part.accepted_checkpoint_msg_id;
                }

                // Phase 29 Bug Fix: Skip duplicate diff widgets (same tool_use_id)
                if (diffData && toolUseId && renderedDiffIds.has(toolUseId)) return;
                if (diffData && toolUseId) renderedDiffIds.add(toolUseId);

                html += this.renderToolResult(content, toolUseId, isError, artifacts, toolName, diffData, msgId, isStaged);
            }
            else if (part.type === '__rebuild_tool_anchor') {
                // Hotfix-10a: placeholder anchor for Rebuild-engine tool cards.
                // app.js's persistence-render path emits these in place of
                // tool_use/tool_result content parts so the renderer preserves
                // their position in the content_parts array. The post-DOM-swap
                // remount loop replaces each anchor with the real tool-result-
                // card, faithfully restoring the streamed ordering across
                // reload (Defect B-prime fix). Anchor element is invisible
                // (empty div, no styling); the class is purely a hook.
                const tuid = (typeof part.tool_use_id === 'string' && part.tool_use_id) ? part.tool_use_id : '';
                if (!tuid) return;  // anchor with no id is unrecoverable; skip
                html += `<div class="rebuild-tool-anchor" data-rebuild-tool-anchor="${this.escapeHtml(tuid)}"></div>`;
            }
            else if (part.type === 'web_search') {
                // 1b-render-persistence: re-mount the native web-search activity
                // card on finalize, matching the LIVE streaming card
                // (js/features/streaming/handlers/web-search.js) completed state
                // EXACTLY -- same .web-search-card / .search-query-text classes
                // and completed status -- so there is no visual morph when the
                // message re-renders from saved parts. Display-only; no
                // interactive remount needed (unlike tool_use/tool_result).
                const q = (part.query || '').trim();
                const queryText = q ? this.escapeHtml(q) : 'Searched the web';
                html += `
                    <div class="tool-card web-search-card mb-2 border border-blue-500/30 bg-blue-950/30 rounded-lg overflow-hidden" data-tool-name="native_web_search">
                        <div class="flex items-center justify-between px-3 py-2 bg-blue-900/20">
                            <div class="flex items-center gap-2 text-xs text-blue-300">
                                <i class="fa-solid fa-globe text-blue-400"></i>
                                <span class="font-bold">Web Search</span>
                            </div>
                            <div class="status-indicator text-[10px] text-green-400 font-mono flex items-center gap-2">
                                <i class="fa-solid fa-check"></i> Completed
                            </div>
                        </div>
                        <div class="args-container px-3 py-2 text-xs font-mono text-blue-200/80 bg-blue-950/20">
                            <i class="fa-solid fa-magnifying-glass text-blue-400/50 mr-1"></i>
                            <span class="search-query-text">${queryText}</span>
                        </div>
                    </div>
                `;
            }
            else if (part.type === 'citations') {
                // T1.4-FIX: Render Sources footer from persisted citations content part
                const citData = part.citations || {};
                const sources = citData.sources || [];
                if (sources.length > 0) {
                    const sourceItems = sources.map((s, i) => {
                        const url = s.url || '';
                        const title = s.title || s.domain || url;
                        return `<a href="${this.escapeHtml(url)}" target="_blank" rel="noopener noreferrer" class="citation-link inline-flex items-center gap-1 text-blue-300 hover:text-blue-200 transition-colors"><span class="text-blue-500/70">(${i + 1})</span> ${this.escapeHtml(title)}</a>`;
                    }).join('<br>');
                    html += `
                        <div class="web-search-citations mt-3 pt-2 border-t border-blue-500/20">
                            <div class="text-[10px] text-blue-400/60 font-mono uppercase tracking-wider mb-1.5">Sources</div>
                            <div class="text-xs leading-relaxed">${sourceItems}</div>
                        </div>
                    `;
                }
            }
        });
        return html;
    }

    // ── Pass-through static methods (11 total) ─────────────────────────────────
    // Each delegates to the extracted module function. Call sites using
    // SequentialRenderer.methodName(...) continue to work unchanged.

    static renderTaskArtifactWidget(...args) { return renderTaskArtifactWidget(...args); }
    static renderToolWidget(...args) { return renderToolWidget(...args); }
    static renderToolResult(...args) { return renderToolResult(...args); }
    static _renderWebSearchResult(...args) { return _renderWebSearchResult(...args); }
    static renderArtifactCard(...args) { return renderArtifactCard(...args); }
    static renderGenericArtifactCard(...args) { return renderGenericArtifactCard(...args); }
    static renderCodeArtifactWidget(...args) { return renderCodeArtifactWidget(...args); }
    static renderHtmlArtifactWidget(...args) { return renderHtmlArtifactWidget(...args); }
    static renderSvgArtifactWidget(...args) { return renderSvgArtifactWidget(...args); }
    static renderMermaidArtifactWidget(...args) { return renderMermaidArtifactWidget(...args); }
    static _coalesceTextParts(...args) { return _coalesceTextParts(...args); }

    // ── Internal utility methods (kept on class -- used by render() via this.X) ─

    static normalizeArtifactPath(p) {
        let s = String(p || '').replace(/\\/g, '/');
        const lower = s.toLowerCase();

        // If an absolute path accidentally slips through, try to strip everything up to the project root folder.
        const marker = '/hyperrelay/';
        const idx = lower.lastIndexOf(marker);
        if (idx !== -1) {
            s = s.slice(idx + marker.length);
        }

        // Common case: keep only assets/... if present.
        const assetsIdx = s.toLowerCase().indexOf('assets/');
        if (assetsIdx !== -1) {
            s = s.slice(assetsIdx);
        }

        return s;
    }

    static simpleHash(str) {
        let hash = 0;
        for (let i = 0; i < str.length; i++) {
            const char = str.charCodeAt(i);
            hash = ((hash << 5) - hash) + char;
            hash = hash & hash;
        }
        return Math.abs(hash).toString(36);
    }

    static escapeHtml(text) {
        if (!text) return '';
        if (typeof text !== 'string') text = String(text);
        return text
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;")
            .replace(/'/g, "&#039;");
    }
}

// Expose to global scope
window.SequentialRenderer = SequentialRenderer;
