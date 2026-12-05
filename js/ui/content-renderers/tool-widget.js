import { renderGenericArtifactCard } from './generic-artifact-card.js';
import { renderTaskArtifactWidget } from './task-artifact-widget.js';
import { renderCodeArtifactWidget } from './code-artifact-widget.js';
import { renderHtmlArtifactWidget } from './html-artifact-widget.js';
import { renderSvgArtifactWidget } from './svg-artifact-widget.js';
import { renderMermaidArtifactWidget } from './mermaid-artifact-widget.js';

// Local helpers (inlined from renderer.js, unexported)
function simpleHash(str) {
    let hash = 0;
    for (let i = 0; i < str.length; i++) {
        const char = str.charCodeAt(i);
        hash = ((hash << 5) - hash) + char;
        hash = hash & hash;
    }
    return Math.abs(hash).toString(36);
}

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

export function renderToolWidget(toolName, input, msgId, toolId, isApplied = false, resultOutput = '', isRejected = false) {
        const lowerName = toolName.toLowerCase();

        // === WRITE_FILE / CREATE_FILE ===
        // Phase 29: Suppress legacy tool widget — Phase 22 diff viewer handles file change rendering.
        // The diff widget (with Confirm/Revert for staged, Keep/Revert for applied) is the canonical UI.
        if (lowerName === 'write_file' || lowerName === 'create_file' || lowerName === 'patch_file') {
            return '';
        }
        if (false && (lowerName === 'write_file' || lowerName === 'create_file')) {
            const path = input.path || input.file_path || input.filename || 'unknown';
            const content = input.content || '';
            const encodedContent = encodeURIComponent(content);
            const widgetId = `file_${msgId}_${path.replace(/[^a-zA-Z0-9._-]/g, '_')}`;

            // Use isApplied from tool_result scan, fallback to localStorage
            let applied = isApplied;
            if (!applied) {
                try {
                    const states = JSON.parse(localStorage.getItem('widget_states') || '{}');
                    applied = states[widgetId]?.state === 'applied';
                } catch (e) { }
            }

            const buttonHtml = applied
                ? `<button class="undo-file-btn text-xs bg-gray-600 hover:bg-gray-500 text-white px-3 py-1 rounded transition-all flex items-center gap-1"
                        title="Revert this specific file change"
                        data-filepath="${escapeHtml(path)}"
                        data-message-id="${msgId}">
                    <i class="fa-solid fa-rotate-left"></i> Undo Change
                </button>`
                : `<button class="save-file-btn text-xs bg-cyan-600 hover:bg-cyan-500 text-white px-3 py-1 rounded transition-all flex items-center gap-1 shadow-sm"
                        title="Save this file to disk"
                        onclick="saveFileFromWidget(this, '${encodeURIComponent(path)}', '${widgetId}', '${msgId}')">
                    <i class="fa-solid fa-save"></i> Save
                </button>`;

            return `
                <div class="file-widget my-3 bg-slate-900 border border-slate-700 rounded-lg overflow-hidden shadow-lg"
                     data-file-path="${escapeHtml(path)}"
                     data-message-id="${msgId}"
                     data-widget-id="${widgetId}">
                    <div class="flex justify-between items-center px-4 py-2 bg-slate-800 border-b border-slate-700">
                        <div class="flex items-center gap-2 text-slate-300 text-xs font-mono">
                            <i class="fa-solid fa-file-code text-cyan-400"></i>
                            <span class="font-bold text-cyan-500">${escapeHtml(path)}</span>
                        </div>
                        <div class="flex items-center gap-2">
                            ${buttonHtml}
                        </div>
                    </div>
                    <div class="relative group">
                        <pre id="${widgetId}-content" class="m-0 p-4 overflow-x-auto text-xs font-mono bg-[#1e1e1e] text-[#d4d4d4] leading-relaxed max-h-64 overflow-y-auto">${escapeHtml(content)}</pre>
                        <div class="hidden" data-content="${encodedContent}"></div>
                    </div>
                </div>`;
        }


        // === RUN_COMMAND / RUN_TERMINAL / SHELL ===
        if (lowerName === 'run_command' || lowerName === 'run_terminal' || lowerName === 'shell') {
            const command = input.command || input.cmd || (typeof input === 'string' ? input : JSON.stringify(input));
            const encodedCmd = encodeURIComponent(command);
            const widgetId = `shell_${msgId}_${simpleHash(command)}`;

            // Use isApplied from tool_result scan, fallback to localStorage
            let executed = isApplied;
            let storedOutput = resultOutput;
            if (!executed) {
                try {
                    const states = JSON.parse(localStorage.getItem('widget_states') || '{}');
                    const stateObj = states[widgetId];
                    executed = stateObj?.state === 'executed' || stateObj?.state === 'failed';
                    if (stateObj?.output) storedOutput = stateObj.output;
                } catch (e) { }
            }

            let buttonHtml;
            let outputHtml = '';

            if (executed) {
                buttonHtml = `<div class="flex items-center gap-2">
                    <button class="shell-run-btn text-xs bg-gray-600 text-white px-3 py-1 rounded" disabled>
                        <i class="fa-solid fa-check"></i> Executed
                    </button>
                    <button class="text-xs bg-blue-600 hover:bg-blue-500 text-white px-2 py-1 rounded transition-all"
                            onclick="runTerminalCommand('${encodedCmd}', '${widgetId}')"
                            title="Run again">
                        <i class="fa-solid fa-rotate-right"></i>
                    </button>
                </div>`;

                if (storedOutput) {
                    outputHtml = `<div class="terminal-output p-4 border-t border-gray-800 bg-black text-green-400 font-mono text-xs whitespace-pre-wrap">${escapeHtml(storedOutput)}</div>`;
                }
            } else {
                buttonHtml = `<button class="shell-run-btn text-xs bg-green-600 hover:bg-green-500 text-white px-3 py-1 rounded transition-all"
                                     onclick="runTerminalCommand('${encodedCmd}', '${widgetId}')">
                       <i class="fa-solid fa-play"></i> Run
                   </button>`;
                outputHtml = `<div class="terminal-output hidden p-4 border-t border-gray-800 bg-black text-gray-300 font-mono text-xs whitespace-pre-wrap"></div>`;
            }

            return `<div class="my-4 bg-gray-900 rounded-lg overflow-hidden border border-gray-700 shadow-lg"
                     data-shell-id="${widgetId}"
                     data-message-id="${msgId}"
                     data-shell-key="${widgetId}">
                <div class="flex justify-between items-center px-4 py-2 bg-gray-800 border-b border-gray-700">
                    <span class="text-xs text-gray-400 font-mono flex items-center gap-2">
                        <i class="fa-solid fa-terminal"></i> TERMINAL
                    </span>
                    ${buttonHtml}
                </div>
                <div class="p-4 font-mono text-sm text-green-400 overflow-x-auto whitespace-pre">$ ${escapeHtml(command)}</div>
                ${outputHtml}
            </div>`;
        }

        // === READ_FILE ===
        if (lowerName === 'read_file' || lowerName === 'read') {
            const path = input.path || input.file_path || (typeof input === 'string' ? input : '');
            return `<div class="inline-flex items-center gap-2 my-2 px-3 py-2 bg-blue-900/40 border border-blue-600 rounded-lg">
                <i class="fa-solid fa-file-lines text-blue-400"></i>
                <span class="text-blue-300 text-sm font-medium">Reading:</span>
                <code class="text-blue-200 text-sm bg-blue-900/50 px-2 py-0.5 rounded">${escapeHtml(path)}</code>
            </div>`;
        }

        // === GENERATE_IMAGE (XAi Creative Studio) ===
        if (lowerName === 'generate_image') {
            const prompt = input.prompt || 'No prompt provided';
            const path = input.path || 'unknown_image.png';
            const status = isApplied ? 'Generated' : 'Generating...';
            const color = isApplied ? 'text-purple-400' : 'text-gray-400';

            // Only show image if successful
            let imageHtml = '';
            if (isApplied) {
                // Use /project/ route to serve local file
                const imgSrc = '/project/' + encodeURIComponent(path) + '?v=' + encodeURIComponent(toolId);
                imageHtml = `
                    <div class="mt-3 relative group rounded-lg overflow-hidden border border-purple-500/30 shadow-2xl shadow-purple-900/20">
                        <img src="${imgSrc}" class="w-full h-auto object-cover max-h-96 hover:scale-[1.02] transition-transform duration-300" alt="${escapeHtml(prompt)}" onerror="this.onerror=null; try { const p=this.parentElement; if(!p) return; this.src=''; p.innerHTML='<div class=\\'p-4 text-xs text-red-400 font-mono\\'><i class=\\'fa-solid fa-triangle-exclamation\\'></i> Image load failed.</div>'; } catch(e) {}"/>
                        <div class="absolute bottom-0 left-0 right-0 bg-gradient-to-t from-black/90 to-transparent p-4 opacity-0 group-hover:opacity-100 transition-opacity">
                            <p class="text-xs text-gray-300 font-mono truncate">${escapeHtml(path)}</p>
                        </div>
                    </div>
                    <div class="flex justify-end mt-2">
                        <button onclick="window.openFileInEditor('${escapeHtml(path)}')" class="text-xs bg-purple-900/50 hover:bg-purple-800 text-purple-200 px-3 py-1.5 rounded transition-all border border-purple-700/50 flex items-center gap-2">
                            <i class="fa-solid fa-expand"></i> View Full Size
                        </button>
                    </div>
                `;
            }

            return `
                <div class="tool-card mb-4 border border-purple-500/20 bg-slate-900/80 rounded-xl p-4 transition-all">
                    <div class="flex items-center justify-between mb-2">
                        <div class="flex items-center gap-2 text-xs text-gray-300">
                             <div class="w-6 h-6 rounded bg-purple-900/50 flex items-center justify-center text-purple-400">
                                <i class="fa-solid fa-paintbrush"></i>
                            </div>
                            <span class="font-bold text-gray-200 uppercase tracking-wider">Creative Studio</span>
                        </div>
                        <div class="status-indicator text-[10px] ${color} font-mono flex items-center gap-2">
                             ${isApplied ? '<i class="fa-solid fa-check-circle"></i>' : '<i class="fa-solid fa-circle-notch fa-spin"></i>'} ${status}
                        </div>
                    </div>
                    <div class="text-sm text-gray-400 italic font-serif border-l-2 border-purple-500/30 pl-3 py-1 mb-2">
                        "${escapeHtml(prompt)}"
                    </div>
                    <div class="text-[10px] text-gray-500 font-mono mb-2">
                        Saved to: <span class="text-gray-300">${escapeHtml(path)}</span>
                    </div>
                    ${imageHtml}
                </div>
            `;
        }

        // === GHOST WRITER UI (Black Terminal Card) ===
        // Matches streaming UI for Write/Patch/Edit tools
        // Phase 29: Exclude staged file tools — Phase 22 diff viewer handles them
        const isEditTool = ['edit_file', 'run_command', 'run_terminal'].includes(lowerName);

        if (isEditTool) {
            const uxVerb = lowerName.includes('write') ? 'Writing' :
                lowerName.includes('patch') ? 'Patching' :
                    lowerName.includes('run') ? 'Running' : 'Executing';

            const VERB_ICONS = {
                'Writing': 'fa-pen-to-square',
                'Patching': 'fa-wand-magic-sparkles',
                'Running': 'fa-terminal',
                'Executing': 'fa-microchip'
            };
            const iconClass = VERB_ICONS[uxVerb] || 'fa-cog';

            // Format args for display
            const argsText = typeof input === 'string' ? input :
                JSON.stringify(input, null, 2);

            // Determine status based on completion
            // If we are rendering history, the tool is likely done.
            const statusConfig = isApplied ?
                { text: 'Completed', color: 'text-green-400', icon: 'fa-check' } :
                { text: 'Executed', color: 'text-gray-500', icon: 'fa-check-circle' };

            return `
                <div class="tool-card mb-2 border bg-black border-gray-800 rounded p-2 transition-all">
                    <div class="flex items-center justify-between mb-1">
                        <div class="flex items-center gap-2 text-xs text-gray-300">
                            <i class="fa-solid ${iconClass} text-purple-400"></i>
                            <span class="font-bold opacity-80">${uxVerb}</span>
                            <span class="font-mono text-gray-500">${escapeHtml(toolName)}</span>
                        </div>
                        <div class="status-indicator text-[10px] ${statusConfig.color} font-mono flex items-center gap-2">
                             <i class="fa-solid ${statusConfig.icon}"></i> ${statusConfig.text}
                        </div>
                    </div>
                    <!-- Always visible args for history -->
                    <div class="args-container mt-2 text-xs font-mono text-gray-300 bg-[#1e1e1e] p-2 rounded max-h-48 overflow-auto border border-white/5 whitespace-pre-wrap">${escapeHtml(argsText)}</div>
                </div>
            `;
        }

        // === PHASE 35.4 + T1.1: CREATE_ARTIFACT / UPDATE_ARTIFACT ===
        // Route artifact types to dedicated widget renderers
        if (lowerName === 'create_artifact' || lowerName === 'update_artifact') {
            const artifactType = input.type || 'task';
            const title = input.title || 'Untitled';
            const content = input.content || '';
            const isCreate = lowerName === 'create_artifact';

            // Task and Plan both use the full task widget (they both have checklists)
            if (artifactType === 'task' || artifactType === 'plan') {
                // T1.1: Graceful fallback when content is missing on history reload
                if (!content && !isCreate) {
                    return renderGenericArtifactCard(artifactType, title, isApplied, isCreate);
                }
                return renderTaskArtifactWidget(title, content, msgId, toolId, isApplied);
            }

            // T1.1: Code artifact — syntax-highlighted code block
            if (artifactType === 'code') {
                return renderCodeArtifactWidget(title, content, msgId, toolId, isApplied, isCreate);
            }

            // T1.1: HTML artifact — sandboxed iframe preview
            if (artifactType === 'html') {
                return renderHtmlArtifactWidget(title, content, msgId, toolId, isApplied, isCreate);
            }

            // T1.1: SVG artifact — inline SVG render
            if (artifactType === 'svg') {
                return renderSvgArtifactWidget(title, content, msgId, toolId, isApplied, isCreate);
            }

            // T1.1: Mermaid artifact — diagram render
            if (artifactType === 'mermaid') {
                return renderMermaidArtifactWidget(title, content, msgId, toolId, isApplied, isCreate);
            }

            // Other artifact types (walkthrough, etc) use simpler card
            const icons = {
                walkthrough: { icon: 'fa-route', color: 'amber' },
                note: { icon: 'fa-sticky-note', color: 'yellow' },
                document: { icon: 'fa-file-lines', color: 'slate' }
            };
            const config = icons[artifactType] || { icon: 'fa-file-alt', color: 'gray' };
            const verb = isCreate ? 'Creating' : 'Updating';
            const statusText = isApplied ? 'Completed' : 'Drafting...';
            const statusIcon = isApplied ? 'fa-check' : 'fa-spinner fa-spin';

            return `
                <div class="artifact-tool-card my-2 bg-slate-800/40 border border-slate-700/50 rounded-lg overflow-hidden">
                    <div class="flex items-center gap-3 px-3 py-2">
                        <div class="w-6 h-6 rounded bg-${config.color}-500/20 flex items-center justify-center flex-shrink-0">
                            <i class="fa-solid ${config.icon} text-${config.color}-400 text-xs"></i>
                        </div>
                        <div class="flex-1 min-w-0">
                            <div class="text-xs text-gray-400">${verb} ${artifactType}</div>
                            <div class="text-sm text-gray-200 font-medium">${escapeHtml(title)}</div>
                        </div>
                        <div class="text-[10px] text-gray-500 flex items-center gap-1">
                            <i class="fa-solid ${statusIcon}"></i> ${statusText}
                        </div>
                    </div>
                </div>
            `;
        }

        // === EXECUTE_WEB_SEARCH: Dedicated search result card ===
        if (lowerName === 'execute_web_search' || lowerName === 'web_search') {
            const query = input.query || (typeof input === 'string' ? input : JSON.stringify(input));
            const statusConfig = isApplied
                ? { text: 'Completed', color: 'text-green-400', icon: 'fa-check' }
                : { text: 'Searching...', color: 'text-blue-400', icon: 'fa-circle-notch fa-spin' };

            return `
                <div class="tool-card web-search-card mb-2 border border-blue-500/30 bg-blue-950/30 rounded-lg overflow-hidden" data-tool-id="${toolId}" data-tool-name="${lowerName}">
                    <div class="flex items-center justify-between px-3 py-2 bg-blue-900/20">
                        <div class="flex items-center gap-2 text-xs text-blue-300">
                            <i class="fa-solid fa-globe text-blue-400"></i>
                            <span class="font-bold">Web Search</span>
                        </div>
                        <div class="status-indicator text-[10px] ${statusConfig.color} font-mono flex items-center gap-2">
                            <i class="fa-solid ${statusConfig.icon}"></i> ${statusConfig.text}
                        </div>
                    </div>
                    <div class="px-3 py-2 text-xs font-mono text-blue-200/80 bg-blue-950/20">
                        <i class="fa-solid fa-magnifying-glass text-blue-400/50 mr-1"></i> ${escapeHtml(query)}
                    </div>
                </div>
            `;
        }

        // === DEFAULT: Generic Tool Card (Video/Search/etc) ===
        const inputStr = typeof input === 'string' ? input : JSON.stringify(input, null, 2);
        const genericStatus = isRejected
            ? { text: 'denied', color: 'text-yellow-400', icon: 'fa-ban', border: 'border-yellow-500/30' }
            : isApplied
                ? { text: 'completed', color: 'text-green-400', icon: 'fa-circle-check', border: 'border-gray-700' }
                : { text: 'pending', color: 'text-gray-500', icon: 'fa-hourglass', border: 'border-gray-700' };
        return `
            <div class="content-part-tool tool-card bg-gray-900/50 border ${genericStatus.border} rounded-lg p-3 my-2 text-xs">
                <div class="flex items-center gap-2 mb-2 text-cyan-400 font-mono">
                    <i class="fa-solid fa-wrench"></i>
                    <span>${escapeHtml(toolName)}</span>
                    <span class="${genericStatus.color} ml-auto"><i class="fa-solid ${genericStatus.icon}"></i> ${genericStatus.text}</span>
                </div>
                <details class="px-1">
                    <summary class="cursor-pointer text-gray-400 hover:text-gray-300">
                        <i class="fa-solid fa-code text-xs"></i> View parameters
                    </summary>
                    <pre class="mt-2 text-[10px] text-gray-300 font-mono overflow-x-auto bg-black/30 p-2 rounded">${escapeHtml(inputStr)}</pre>
                </details>
            </div>
        `;
    }
