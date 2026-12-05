// ================================================================
// T6.8b — Formatting Pipeline
// Extracted from index.html lines 3046–4329
// NOTE: 500-line rule waived — tightly coupled formatter chain
//       with closured messageId in formatAIResponse nested generators.
// ================================================================

import { useLinkRenderer } from '../ui/markdown-links.js';

// The one code-span rule: js/ui/code-spans.js (window.CodeSpans). Missing -> plain text, never a throw.
const _plainText = (t) => (t ? [{ type: 'text', value: t }] : []);
const _codeSpans = () => (typeof window !== 'undefined' && window.CodeSpans) ||
    { tokenizeInlineCodeSpans: _plainText, splitFencedBlocks: _plainText };

// Format message with syntax highlighting
// Phase 34: Split-Sanitize-Join - Prevents HTML injection in regular text
function formatMessageWithCode(text) {
    if (!text) return '';
    if (typeof text !== 'string') text = String(text);

    // 1. Basic Escape Helper
    const escapeHtml = (str) => str
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#039;");

    // 2. Syntax Highlight Configuration
    const langMap = { 'js': 'javascript', 'ts': 'typescript', 'py': 'python', 'sh': 'bash', 'shell': 'bash', 'html': 'markup' };

    // 3. Split by Fenced Code Blocks (backslashes inside fences are literal)
    const parts = _codeSpans().splitFencedBlocks(text);

    let formattedHtml = parts.map(part => {
        // A. Is this a Code Block?
        if (part.type === 'fence') {
            const lang = langMap[part.lang.toLowerCase()] || 'plaintext';
            const codeContent = part.code.trim(); // Raw code

            let highlightedCode = escapeHtml(codeContent);
            // Let Prism handle styling (Prism handles escaping internally); on error keep the escaped text
            if (typeof Prism !== 'undefined' && Prism.languages[lang]) {
                try { highlightedCode = Prism.highlight(codeContent, Prism.languages[lang], lang); } catch (e) { /* escaped */ }
            }
            return `<pre class="language-${lang}"><code class="language-${lang}">${highlightedCode}</code></pre>`;
        }

        // B. Inline Code (`code`, ``code``) and outside-code escaped backticks (\`)
        const inlineTokens = _codeSpans().tokenizeInlineCodeSpans(part.value);
        return inlineTokens.map(tok => {
            if (tok.type === 'code') return `<code>${escapeHtml(tok.value)}</code>`;
            if (tok.type === 'escaped-backtick') return '`';
            // C. Regular Text (SANITIZE IT, then convert markdown links)
            let sanitized = escapeHtml(tok.value);

            // D. Markdown Blockquotes: > text -> styled blockquote
            // Must be done BEFORE newline -> <br> conversion
            // Handle multi-line blockquotes (consecutive lines starting with &gt;)
            sanitized = sanitized.replace(
                /(^|\n)&gt;\s?([^\n]*)/g,
                '$1<blockquote class="border-l-4 border-purple-500 pl-3 my-2 text-gray-400 italic">$2</blockquote>'
            );

            // Convert newlines to <br> (but not inside blockquotes)
            sanitized = sanitized.replace(/\n/g, '<br>');

            // E. Markdown Links: [text](url) -> clickable <a> tags
            // Handles citation format [[1]](url) and regular [text](url)
            // Pattern handles nested brackets for citations like [[1]]
            sanitized = sanitized.replace(
                /\[((?:\[[^\]]*\]|[^\[\]])+)\]\((https?:\/\/[^\s)]+)\)/g,
                '<a href="$2" target="_blank" rel="noopener noreferrer" class="text-cyan-400 hover:text-cyan-300 underline">$1</a>'
            );

            return sanitized;
        }).join('');

    }).join('');

    // Phase 36: YouTube Vision - Embed YouTube videos
    const ytMatch = text.match(/(?:https?:\/\/)?(?:www\.)?(?:youtube\.com\/watch\?v=|youtu\.be\/)([a-zA-Z0-9_-]{11})/);
    if (ytMatch) {
        const videoId = ytMatch[1];
        const embedHtml = `
            <div class="my-4 w-full max-w-lg rounded-xl overflow-hidden border border-slate-700 shadow-2xl">
                <iframe class="w-full aspect-video" 
                        src="https://www.youtube.com/embed/${videoId}?modestbranding=1&rel=0" 
                        frameborder="0" 
                        allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture" 
                        allowfullscreen>
                </iframe>
            </div>`;
        formattedHtml += embedHtml;
    }

    return formattedHtml;
}

// ==========================================
// FILE WRITE SYSTEM - Parse <file> tags from AI with DIFF VIEW
// ==========================================

// Helper to prevent HTML injection in code
function escapeHtmlForDiff(text) {
    return text
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;");
}

// ==========================================
// ANTIGRAVITY: Generate Artifact Widget (Task Cards)
// ================================================================
function generateArtifactWidget(type, title, content, messageId) {
    const widgetId = `artifact-${messageId}-${Date.now()}`;
    const icon = type === 'task' ? 'fa-list-check' : 'fa-file-alt';

    // Parse content sections
    let filesEditedHtml = '';
    let progressHtml = '';
    let otherContentHtml = '';

    // Extract "### Files Edited" section
    const filesMatch = content.match(/###\s*Files Edited\s*\n([\s\S]*?)(?=###|$)/i);
    if (filesMatch) {
        const fileLines = filesMatch[1].trim().split('\n').filter(line => line.trim());
        filesEditedHtml = `
            <div class="artifact-section">
                <div class="artifact-section-title">
                    <i class="fa-solid fa-folder-open"></i> Files Edited
                </div>
                <div class="flex flex-wrap gap-1">
                    ${fileLines.map(line => {
            const filePath = line.replace(/^[-*]\s*/, '').replace(/`/g, '').trim();
            return `<span class="file-link" onclick="openFileInEditor('${filePath}')">
                            <i class="fa-solid fa-file-code"></i> ${filePath}
                        </span>`;
        }).join('')}
                </div>
            </div>`;
    }

    // Extract "### Progress Updates" section
    const progressMatch = content.match(/###\s*Progress Updates?\s*\n([\s\S]*?)(?=###|$)/i);
    if (progressMatch) {
        const progressLines = progressMatch[1].trim().split('\n').filter(line => line.trim());
        progressHtml = `
            <div class="artifact-section">
                <div class="artifact-section-title">
                    <i class="fa-solid fa-spinner"></i> Progress
                </div>
                <ul class="progress-list">
                    ${progressLines.map((line, idx) => {
            const isComplete = line.includes('[x]') || line.includes('[X]');
            const text = line.replace(/^\d+\.\s*/, '').replace(/\[[ xX]\]\s*/, '').trim();
            const statusClass = isComplete ? 'completed' : '';
            return `<li class="${statusClass}">
                            <span class="step-number">${isComplete ? '&#10003;' : (idx + 1)}</span>
                            <span class="step-text">${text}</span>
                        </li>`;
        }).join('')}
                </ul>
            </div>`;
    }

    // Any remaining content
    let remainingContent = content
        .replace(/###\s*Files Edited[\s\S]*?(?=###|$)/gi, '')
        .replace(/###\s*Progress Updates?[\s\S]*?(?=###|$)/gi, '')
        .trim();

    if (remainingContent) {
        otherContentHtml = `<div class="artifact-section text-sm text-gray-400">${remainingContent.replace(/\n/g, '<br>')}</div>`;
    }

    return `
        <div class="artifact-block" data-artifact-id="${widgetId}" data-type="${type}">
            <div class="artifact-header" onclick="this.parentElement.classList.toggle('collapsed')">
                <div class="artifact-title">
                    <i class="fa-solid ${icon}"></i>
                    <span>${title}</span>
                    <span class="status-badge in-progress">In Progress</span>
                </div>
                <i class="fa-solid fa-chevron-down chevron"></i>
            </div>
            <div class="artifact-content">
                ${filesEditedHtml}
                ${progressHtml}
                ${otherContentHtml}
            </div>
        </div>`;
}

// Safe formatter: Formats message but preserves content inside <file>, <shell>, <delete> tags
function formatAIResponseSafe(text, messageId) {
    if (!text) return '';
    if (typeof text !== 'string') {
        text = String(text);
    }
    messageId = messageId || '';

    // ========================================
    // PHASE 1.2: VISUAL POLISH - Hide technical notes from chat bubbles
    // These are logged to console but not shown to user
    // ========================================
    if (text.includes('[Agentic Safety]') || text.includes('[FINAL RESPONSE]')) {
        console.log('[PHASE 1.2] Stripping technical notes from visible text');
        text = text.replace(/\[Agentic Safety\][^\n]*/g, '');
        text = text.replace(/\[FINAL RESPONSE\][^\n]*/g, '');
        text = text.replace(/\n{3,}/g, '\n\n');  // Clean up extra newlines
    }

    // ========================================
    // PHASE 25: EXTRACT THOUGHTS FIRST (Critical UX Fix)
    // Problem: Browser treats <thought> as invisible DOM elements
    // Solution: Extract and render as HTML BEFORE markdown parsing
    // ========================================

    // STEP 0: Unescape HTML-encoded thought tags (in case they got escaped somewhere)
    text = text.replace(/&lt;thought&gt;/gi, '<thought>');
    text = text.replace(/&lt;\/thought&gt;/gi, '</thought>');

    text = text.replace(/&lt;patch\b/gi, '<patch');
    text = text.replace(/&lt;\/patch&gt;/gi, '</patch>');
    text = text.replace(/&lt;search&gt;/gi, '<search>');
    text = text.replace(/&lt;\/search&gt;/gi, '</search>');
    text = text.replace(/&lt;replace&gt;/gi, '<replace>');
    text = text.replace(/&lt;\/replace&gt;/gi, '</replace>');

    // Auto-close unclosed thought tags (guard only, no diagnostic logging)
    if (text.includes('<thought>') && !text.includes('</thought>')) {
        text = text + '</thought>';
    }

    // Temporarily replace special tags with placeholders (to protect from HTML escaping)
    const placeholders = [];
    let idx = 0;

    // THOUGHTS: Extract and use placeholder system (must happen BEFORE security escaping)
    text = text.replace(/<thought>([\s\S]*?)<\/thought>/gi, (match, content) => {
        const cleanContent = content.trim();
        // HTML escape function for thought content only
        const escapeForHtml = (str) => str
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#039;')
            .replace(/`/g, '&#96;');

        let formattedContent = escapeForHtml(cleanContent);
        formattedContent = formattedContent.replace(/^(#{1,6})\s+(.+)$/gm, (m, hashes, title) => {
            return `<span class="text-orange-300 font-bold block mt-2">${title}</span>`;
        });
        formattedContent = formattedContent.replace(/\n/g, '<br>');

        const thoughtHtml = `
            <details class="thought-accordion bg-slate-800/50 border border-slate-700 rounded-lg my-2 overflow-hidden">
                <summary class="flex items-center gap-2 px-3 py-2 cursor-pointer hover:bg-slate-700/50 text-xs text-gray-400">
                    <i class="fa-solid fa-brain text-purple-400"></i>
                    <span class="thought-label">Native Reasoning</span>
                    <span class="ml-auto text-purple-500/50">
                        <i class="fa-solid fa-chevron-down"></i>
                    </span>
                </summary>
                <div class="thought-content p-3 text-sm font-mono text-gray-300 border-t border-slate-700 bg-slate-900/50 leading-relaxed">
                    ${formattedContent}
                </div>
            </details>`;

        // Use placeholder system to protect from security escaping
        placeholders.push(thoughtHtml);
        return `[[PHOLD_${idx++}]]`;
    });

    // TOOL JSON BLOCKS: Parse raw JSON tool calls from history (for persistence after refresh)
    // Matches: {"tool": "write_file", "params": {...}}
    const toolJsonRegex = /```json\s*\n?\s*(\{[\s\S]*?"tool"[\s\S]*?\})\s*\n?```|(\{\s*"tool"\s*:\s*"[^"]+"\s*,\s*"params"\s*:\s*\{[\s\S]*?\}\s*\})/g;
    text = text.replace(toolJsonRegex, (match, codeBlock, inline) => {
        const jsonStr = codeBlock || inline;
        try {
            const toolCall = JSON.parse(jsonStr);
            if (toolCall.tool && toolCall.params) {
                console.log('[TOOL JSON] 🔧 Rendering tool card from history:', toolCall.tool);

                const toolName = toolCall.tool;
                const toolParams = JSON.stringify(toolCall.params, null, 2);

                const toolHtml = `
                    <div class="tool-card my-2 bg-gray-900/60 border border-cyan-500/30 rounded-lg text-xs">
                        <div class="flex items-center justify-between px-3 py-2 border-b border-cyan-500/20 bg-cyan-900/10">
                            <span class="flex items-center gap-2">
                                <i class="fa-solid fa-wrench text-cyan-400"></i>
                                <span class="text-cyan-300 font-semibold">${toolName}</span>
                            </span>
                            <span class="text-green-400">
                                <i class="fa-solid fa-circle-check"></i> completed
                            </span>
                        </div>
                        <details class="px-3 py-2">
                            <summary class="cursor-pointer text-gray-400 hover:text-gray-300">
                                <i class="fa-solid fa-code text-xs"></i> View parameters
                            </summary>
                            <pre class="mt-2 text-[10px] text-gray-300 font-mono overflow-x-auto">${toolParams}</pre>
                        </details>
                    </div>`;

                placeholders.push(toolHtml);
                return `[[PHOLD_${idx++}]]`;
            }
        } catch (e) {
            // Not valid JSON or not a tool call - leave as-is
        }
        return match;
    });

    // Protect <file> tags (preserve newlines inside)
    text = text.replace(/<file path="([^"]+)">([\s\S]*?)<\/file>/g, (match, path, content) => {
        // Phase 27 FIX: Use proper widgetId with messageId for checkpoint/undo integration
        const widgetId = window.generateWidgetId('file', messageId, path);
        const contentId = `file-content-${Date.now()}-${Math.random().toString(36).substr(2, 6)}`;

        // Helper for escaping HTML inside this block to prevent ReferenceErrors
        const safeEscape = (str) => str
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;")
            .replace(/'/g, "&#039;");

        // Check widget state for undo button
        const stateObj = window.getWidgetState(widgetId);
        const isApplied = stateObj?.state === 'applied';

        // Create a File Widget that looks like a code block with actions
        const fileWidget = `
            <div class="file-widget my-3 bg-slate-900 border border-slate-700 rounded-lg overflow-hidden shadow-lg" 
                 data-file-path="${path}" 
                 data-message-id="${messageId}"
                 data-widget-id="${widgetId}">
                <div class="flex justify-between items-center px-4 py-2 bg-slate-800 border-b border-slate-700">
                    <div class="flex items-center gap-2 text-slate-300 text-xs font-mono">
                        <i class="fa-solid fa-file-code text-cyan-400"></i>
                        <span class="font-bold text-cyan-500">${path}</span>
                    </div>
                    <div class="flex items-center gap-2">
                        ${isApplied ? `
                        <button class="undo-file-btn text-xs bg-gray-600 hover:bg-gray-500 text-white px-3 py-1 rounded transition-all flex items-center gap-1"
                                title="Revert this specific file change"
                                data-filepath="${path}"
                                data-message-id="${messageId}">
                            <i class="fa-solid fa-rotate-left"></i> Undo Change
                        </button>
                        ` : `
                        <button class="save-file-btn text-xs bg-cyan-600 hover:bg-cyan-500 text-white px-3 py-1 rounded transition-all flex items-center gap-1 shadow-sm"
                                title="Save this file to disk"
                                onclick="saveFileFromWidget(this, '${encodeURIComponent(path)}', '${widgetId}', '${messageId}')">
                            <i class="fa-solid fa-save"></i> Save
                        </button>
                        `}
                        <button class="copy-btn text-xs bg-slate-700 hover:bg-slate-600 text-slate-300 px-2 py-1 rounded transition-all"
                                title="Copy code"
                                onclick="navigator.clipboard.writeText(document.getElementById('${contentId}').textContent)">
                            <i class="fa-regular fa-copy"></i>
                        </button>
                    </div>
                </div>
                <div class="relative group">
                    <pre class="m-0 p-4 overflow-x-auto text-xs font-mono bg-[#1e1e1e] text-[#d4d4d4] leading-relaxed"><code id="${contentId}" class="language-javascript">${safeEscape(content.trim())}</code></pre>
                    <!-- Auto-Pilot Target Marker (Invisible) -->
                    <div class="auto-pilot-target hidden" data-action="write_file" data-path="${path}" data-content-id="${contentId}"></div>
                </div>
            </div>`;

        placeholders.push(fileWidget);
        return `[[PHOLD_${idx++}]]`;
    });

    // Protect <shell> tags
    text = text.replace(/<shell>([\s\S]*?)<\/shell>/g, (match) => {
        placeholders.push(match);
        return `[[PHOLD_${idx++}]]`;
    });

    // Protect <delete> tags
    text = text.replace(/<delete path="([^"]+)"\s*\/>/g, (match) => {
        placeholders.push(match);
        return `[[PHOLD_${idx++}]]`;
    });

    // Protect <patch> tags (Atomic Diff - Phase 4)
    text = text.replace(/<patch path=["']([^"']+)["']>\s*<search>([\s\S]*?)<\/search>\s*<replace>([\s\S]*?)<\/replace>\s*<\/patch>/g,
        (match, path, searchBlock, replaceBlock) => {
            const blockId = 'patch-preview-' + Math.random().toString(36).substr(2, 9);
            const safeFilepath = path.replace(/"/g, '&quot;').replace(/'/g, '&#39;');
            // PROMPT 6 FIX: Strip outer newlines only (preserve indentation + internal whitespace)
            const normalizedSearch = searchBlock.replace(/^\n+/, '').replace(/\n+$/, '');
            const normalizedReplace = replaceBlock.replace(/^\n+/, '').replace(/\n+$/, '');
            const encodedSearch = encodeURIComponent(normalizedSearch);
            const encodedReplace = encodeURIComponent(normalizedReplace);
            const encodedFilepath = encodeURIComponent(path);

            const widgetId = window.generateWidgetId('patch', messageId, path);
            const stateObj = window.getWidgetState(widgetId);

            const buttonHtml = stateObj?.state === 'applied'
                ? `<button class="undo-patch-btn" 
                data-filepath="${safeFilepath}" 
                data-message-id="${messageId}"
                style="background: #6b7280; cursor: pointer;" 
                title="Revert this specific file change">
                <i class="fa-solid fa-rotate-left"></i> Undo Change
            </button>`
                : `<button class="apply-patch-btn" 
                data-filepath="${safeFilepath}" 
                data-encoded-search="${encodedSearch}" 
                data-encoded-replace="${encodedReplace}" 
                data-message-id="${messageId}"
                title="Click to apply this patch">
                <i class="fa-solid fa-wand-magic-sparkles"></i> Apply Patch
            </button>`;

            const patchWidget = `<div class="patch-card my-4 bg-amber-900/20 rounded-lg overflow-hidden border border-amber-600 shadow-lg" 
                 data-filepath="${safeFilepath}"
                 data-message-id="${messageId}"
                 data-widget-id="${widgetId}"
                 data-diff-container="${blockId}"
                 data-encoded-filepath="${encodedFilepath}"
                 data-encoded-search="${encodedSearch}"
                 data-encoded-replace="${encodedReplace}">
            <div class="flex justify-between items-center px-4 py-2 bg-amber-900/40 border-b border-amber-700">
                <span class="text-sm text-amber-300 flex items-center gap-2">
                    <i class="fa-solid fa-scissors"></i> PATCH: <code class="bg-amber-900/50 px-2 py-0.5 rounded">${escapeHtmlForDiff(path)}</code>
                </span>
                ${buttonHtml}
            </div>
            <div id="${blockId}" class="p-3 font-mono text-xs overflow-x-auto bg-gray-950/50">
                <i class="fa-solid fa-spinner fa-spin text-amber-400"></i> <span class="text-amber-300">Loading diff preview...</span>
            </div>
            <div class="hidden patch-search-data">${encodedSearch}</div>
            <div class="hidden patch-replace-data">${encodedReplace}</div>
            <div class="patch-status hidden px-4 py-2 border-t border-amber-700 text-xs"></div>
        </div>`;

            placeholders.push(patchWidget);
            return `[[PHOLD_${idx++}]]`;
        });

    // Protect <tool> tags (AI tool calls like read_file)
    text = text.replace(/<tool code="([^"]+)">([\s\S]*?)<\/tool>/g, (match, code, content) => {
        // Create a tool call widget that can be executed
        const toolWidget = window.createToolWidget(code, content.trim(), messageId);
        placeholders.push(toolWidget);
        return `[[PHOLD_${idx++}]]`;
    });

    // ================================================================
    // ANTIGRAVITY: Protect <artifact> tags and render as Task Cards
    // ================================================================
    text = text.replace(/<artifact\s+type="([^"]+)"\s+title="([^"]+)">([\s\S]*?)<\/artifact>/g, (match, type, title, content) => {
        const artifactWidget = generateArtifactWidget(type, title, content.trim(), messageId);
        placeholders.push(artifactWidget);
        return `[[PHOLD_${idx++}]]`;
    });

    // Phase 38: Convert music widget tags to HTML
    text = text.replace(/\[WIDGET:MUSIC src="([^"]+)" bpm="([^"]+)" prompt="([^"]+)"\]/g, (match, src, bpm, prompt) => {
        const uniqueId = `music-${Date.now()}-${Math.random().toString(36).substr(2, 9)}`;
        const musicWidget = `
            <div class="music-card bg-slate-900 border border-cyan-500/50 rounded-xl overflow-hidden shadow-lg my-4 p-0 relative" data-src="${src}" data-id="${uniqueId}">
                <!-- Header -->
                <div class="flex justify-between items-center px-4 py-2 bg-slate-950/80 border-b border-slate-800">
                    <div class="flex items-center gap-2 text-cyan-400 text-xs font-mono font-bold uppercase truncate flex-1">
                        <i class="fa-solid fa-music"></i> 
                        <span class="truncate">${prompt}</span>
                    </div>
                    <div class="text-[10px] text-slate-500 whitespace-nowrap ml-2">${bpm} BPM</div>
                </div>
                <!-- Waveform Target -->
                <div id="waveform-${uniqueId}" class="waveform-container w-full h-24 bg-slate-900/50 backdrop-blur"></div>
                <!-- Control Bar -->
                <div class="flex items-center justify-between px-4 py-3 bg-slate-950/80 border-t border-slate-800">
                    <div class="flex items-center gap-3">
                        <!-- Play/Pause Button -->
                        <button class="play-btn-control w-10 h-10 flex items-center justify-center bg-cyan-500 hover:bg-cyan-400 text-white rounded-full transition-all shadow-md" data-waveform-id="waveform-${uniqueId}" title="Play/Pause">
                            <i class="fa-solid fa-play text-sm"></i>
                        </button>
                        <!-- Time Display -->
                        <div class="time-display text-xs text-slate-400 font-mono" data-waveform-id="waveform-${uniqueId}">
                            <span class="current-time">0:00</span> / <span class="duration-time">0:00</span>
                        </div>
                    </div>
                    <div class="flex items-center gap-2">
                        <!-- Download Button -->
                        <a href="${src}" download class="download-btn flex items-center gap-2 px-4 py-2 bg-slate-800 hover:bg-slate-700 text-cyan-400 text-xs font-semibold rounded-lg transition-all" title="Download audio file">
                            <i class="fa-solid fa-download"></i>
                            <span>Save</span>
                        </a>
                    </div>
                </div>
                <!-- Loading Overlay -->
                <div class="loading-overlay absolute inset-0 flex items-center justify-center bg-slate-900/80 backdrop-blur z-20" style="display: flex;">
                    <div class="flex flex-col items-center gap-2">
                        <div class="w-8 h-8 border-4 border-cyan-500 border-t-transparent rounded-full animate-spin"></div>
                        <div class="text-cyan-400 text-xs font-mono">Loading...</div>
                    </div>
                </div>
            </div>`;
        placeholders.push(musicWidget);
        return `[[PHOLD_${idx++}]]`;
    });

    // Phase 34: Convert image widget tags to HTML (Creative Studio Card)
    text = text.replace(/\[WIDGET:IMAGE path="([^"]+)" prompt="([^"]+)"\]/g, (match, path, prompt) => {
        const uniqueId = `image-${Date.now()}-${Math.random().toString(36).substr(2, 9)}`;
        // Build the image URL using project file serving endpoint
        const imageUrl = `/project/${encodeURIComponent(path)}`;
        const imageWidget = `
            <div class="image-card bg-gradient-to-br from-purple-900/40 to-pink-900/30 border border-purple-500/50 rounded-xl overflow-hidden shadow-lg my-4 relative" data-image-id="${uniqueId}">
                <!-- Header -->
                <div class="flex justify-between items-center px-4 py-2 bg-purple-950/80 border-b border-purple-800/50">
                    <div class="flex items-center gap-2 text-purple-300 text-xs font-mono font-bold uppercase">
                        <i class="fa-solid fa-palette"></i>
                        <span>Creative Studio</span>
                    </div>
                    <div class="flex items-center gap-2">
                        <span class="text-[10px] text-purple-400/70 italic truncate max-w-[200px]">${prompt}</span>
                    </div>
                </div>
                <!-- Image Container -->
                <div class="relative bg-black/30 p-2 flex items-center justify-center min-h-[200px]">
                    <!-- Loading State -->
                    <div class="image-loading absolute inset-0 flex items-center justify-center bg-purple-900/50 backdrop-blur z-10" id="loading-${uniqueId}">
                        <div class="flex flex-col items-center gap-2">
                            <div class="w-8 h-8 border-4 border-purple-500 border-t-transparent rounded-full animate-spin"></div>
                            <div class="text-purple-300 text-xs font-mono">Loading image...</div>
                        </div>
                    </div>
                    <!-- The Generated Image -->
                    <img src="${imageUrl}" 
                         alt="${prompt}" 
                         class="max-w-full max-h-[400px] rounded-lg shadow-xl border border-purple-500/30 object-contain"
                         onload="document.getElementById('loading-${uniqueId}').style.display='none';"
                         onerror="document.getElementById('loading-${uniqueId}').innerHTML='<div class=\\'text-red-400 text-xs\\'>Failed to load image</div>';">
                </div>
                <!-- Footer / Actions -->
                <div class="flex items-center justify-between px-4 py-3 bg-purple-950/80 border-t border-purple-800/50">
                    <div class="flex items-center gap-2 text-purple-300 text-xs">
                        <i class="fa-solid fa-folder-open text-purple-400"></i>
                        <code class="bg-purple-900/50 px-2 py-0.5 rounded">${path}</code>
                    </div>
                    <div class="flex items-center gap-2">
                        <!-- Open in Browser -->
                        <a href="${imageUrl}" target="_blank" 
                           class="flex items-center gap-1.5 px-3 py-1.5 bg-purple-800/60 hover:bg-purple-700/70 text-purple-200 text-xs font-semibold rounded-lg transition-all" 
                           title="Open full size">
                            <i class="fa-solid fa-expand"></i>
                            <span>View</span>
                        </a>
                        <!-- Download Button -->
                        <a href="${imageUrl}" download="${path.split('/').pop()}" 
                           class="flex items-center gap-1.5 px-3 py-1.5 bg-pink-800/60 hover:bg-pink-700/70 text-pink-200 text-xs font-semibold rounded-lg transition-all" 
                           title="Download image">
                            <i class="fa-solid fa-download"></i>
                            <span>Save</span>
                        </a>
                    </div>
                </div>
            </div>`;
        placeholders.push(imageWidget);
        return `[[PHOLD_${idx++}]]`;
    });

    // Note: <thought> tags already extracted above, no need to protect

    // ========================================
    // PHASE 34: HTML INJECTION SECURITY
    // Sanitize remaining text to prevent accidental/malicious HTML rendering
    // At this point, all "Good Tags" are safely stored in placeholders
    // Any remaining < or > characters should be escaped to prevent UI breakage
    // ========================================
    text = text.replace(/</g, '&lt;').replace(/>/g, '&gt;');

    // Format the rest (markdown, newlines to <br>)
    text = formatMessageWithCode(text);

    // backslashpath: shield code and literal backticks from marked.parse(), whose CommonMark escape
    // reads `E:\switch\breeze\</code>` as `\<` and leaves the <code> open over the rest of the reply.
    text = text.replace(/<pre\b[^>]*>[\s\S]*?<\/pre>|<code>[\s\S]*?<\/code>|`/g, (m) => { placeholders.push(m); return `[[PHOLD_${idx++}]]`; });

    // Convert remaining tags to UI widgets
    let bodyHtml = formatAIResponse(text, messageId);

    // Restore protected tags AFTER markdown parsing in one pass (placeholder-like code text never expands)
    bodyHtml = bodyHtml.replace(/\[\[PHOLD_(\d+)\]\]/g, (m, i) => (Number(i) < placeholders.length ? placeholders[Number(i)] : m));

    // Phase 30: Detect and linkify file path references in rendered HTML
    if (window.FileReferences) {
        bodyHtml = window.FileReferences.detectFileReferences(bodyHtml);
    }

    // T1.4: Make inline (1),(2) citation numbers clickable links
    bodyHtml = _linkifyCitationNumbers(bodyHtml);

    // Thoughts are now rendered INLINE (not prepended) - just return bodyHtml
    return bodyHtml;
}

// ════════════════════════════════════════════════════════════════
// T1.4: Citation Number Linkifier
// Scans rendered HTML for a Sources footer, extracts (N)→URL map
// from <a> tags there, then wraps inline (N) in the body with
// clickable links pointing to the same URL. Opens in new tab.
// ════════════════════════════════════════════════════════════════
function _linkifyCitationNumbers(html) {
    if (!html || typeof html !== 'string') return html;

    // Step 1: Extract (N) → URL map from Sources footer links
    // Matches: (N) followed by an <a href="url"...> (with optional tags between)
    const sourcePattern = /\((\d+)\)\s*(?:<[^>]*>)*\s*<a\s+href="([^"]+)"[^>]*>/gi;
    const urlMap = {};
    let m;
    while ((m = sourcePattern.exec(html)) !== null) {
        urlMap[m[1]] = m[2];
    }

    if (Object.keys(urlMap).length === 0) return html;

    // Step 2: Find the Sources section boundary to avoid double-linking
    const sourcesIdx = html.search(/(?:<strong>|<b>|<h\d[^>]*>)?\s*Sources\s*:?\s*(?:<\/strong>|<\/b>|<\/h\d>)?/i);
    const bodyHtml = sourcesIdx > 0 ? html.substring(0, sourcesIdx) : html;
    const footerHtml = sourcesIdx > 0 ? html.substring(sourcesIdx) : '';

    // Step 3: Replace (N) in body with clickable citation links
    const linkedBody = bodyHtml.replace(/\((\d+)\)/g, function (fullMatch, num) {
        const url = urlMap[num];
        if (!url) return fullMatch;
        return '<a href="' + url + '" target="_blank" rel="noopener noreferrer" class="citation-ref" title="Source (' + num + ')">' +
            '(' + num + ')' + '</a>';
    });

    return linkedBody + footerHtml;
}

// 1. Generate the UI structure (Synchronous)
function formatAIResponse(text, messageId) {
    // ... (rest of the code remains the same)
    // Safety check - ensure text is a string
    if (!text) return '';
    if (typeof text !== 'string') {
        text = String(text);
    }
    messageId = messageId || '';

    // ========================================
    // PHASE 10: Markdown Rendering Pipeline
    // Pattern: Extract → Parse → Restore (protects custom XML tags)
    // ========================================

    // Widget HTML generators (extracted for reuse)
    function generateShellWidget(command) {
        const cmd = command.trim();
        const encodedCmd = encodeURIComponent(cmd);

        // Phase 29: Use deterministic hash-based ID
        const widgetId = window.generateWidgetId('shell', messageId, cmd);
        const stateObj = window.getWidgetState(widgetId);

        let buttonHtml;
        let outputHtml = '';

        if (stateObj?.state === 'executed' || stateObj?.state === 'failed') {
            // Phase 29: Command already executed - show locked state with Re-Run option
            const isSuccess = stateObj.state === 'executed';
            buttonHtml = `<div class="flex items-center gap-2">
                <button class="shell-run-btn text-xs ${isSuccess ? 'bg-gray-600' : 'bg-red-600'} text-white px-3 py-1 rounded" disabled>
                    <i class="fa-solid fa-${isSuccess ? 'check' : 'xmark'}"></i> ${isSuccess ? 'Executed' : 'Failed'}
                </button>
                <button class="text-xs bg-blue-600 hover:bg-blue-500 text-white px-2 py-1 rounded transition-all" 
                        onclick="runTerminalCommand('${encodedCmd}', '${widgetId}')" 
                        title="Run again">
                    <i class="fa-solid fa-rotate-right"></i>
                </button>
            </div>`;

            // Phase 29: Show persistent output if it exists
            if (stateObj.output) {
                const outputClass = isSuccess ? 'text-green-400' : 'text-red-400';
                outputHtml = `<div class="terminal-output p-4 border-t border-gray-800 bg-black ${outputClass} font-mono text-xs whitespace-pre-wrap">${escapeHtmlForDiff(stateObj.output)}</div>`;
            }
        } else {
            // Not yet executed - show Run button
            buttonHtml = `<button class="shell-run-btn text-xs bg-green-600 hover:bg-green-500 text-white px-3 py-1 rounded transition-all" 
                                     onclick="runTerminalCommand('${encodedCmd}', '${widgetId}')">
                   <i class="fa-solid fa-play"></i> Run
               </button>`;
            outputHtml = `<div class="terminal-output hidden p-4 border-t border-gray-800 bg-black text-gray-300 font-mono text-xs whitespace-pre-wrap"></div>`;
        }

        return `<div class="my-4 bg-gray-900 rounded-lg overflow-hidden border border-gray-700 shadow-lg" 
                     data-shell-id="${widgetId}" 
                     data-message-id="${messageId}">
            <div class="flex justify-between items-center px-4 py-2 bg-gray-800 border-b border-gray-700">
                <span class="text-xs text-gray-400 font-mono flex items-center gap-2">
                    <i class="fa-solid fa-terminal"></i> TERMINAL
                </span>
                ${buttonHtml}
            </div>
            <div class="p-4 font-mono text-sm text-green-400 overflow-x-auto whitespace-pre">$ ${cmd}</div>
            ${outputHtml}
        </div>`;
    }

    function generateDeleteWidget(filepath) {
        return `<div class="my-4 bg-red-900/30 rounded-lg overflow-hidden border border-red-700 shadow-lg">
            <div class="flex justify-between items-center px-4 py-3">
                <span class="text-sm text-red-300 flex items-center gap-2">
                    <i class="fa-solid fa-trash"></i> Delete: <code class="bg-red-900/50 px-2 py-0.5 rounded">${filepath}</code>
                </span>
                <button onclick="deleteFile(this, '${filepath}')" 
                        class="text-xs bg-red-600 hover:bg-red-500 text-white px-3 py-1 rounded transition flex items-center gap-1">
                    <i class="fa-solid fa-trash"></i> Delete File
                </button>
            </div>
        </div>`;
    }

    function generateToolWidget(toolCode, toolContent) {
        const content = toolContent.trim();
        if (toolCode === 'search') {
            return `<div class="inline-flex items-center gap-2 my-2 px-3 py-2 bg-purple-900/40 border border-purple-600 rounded-lg">
                <i class="fa-solid fa-magnifying-glass text-purple-400"></i>
                <span class="text-purple-300 text-sm font-medium">Searching:</span>
                <code class="text-purple-200 text-sm bg-purple-900/50 px-2 py-0.5 rounded">${content}</code>
            </div>`;
        } else if (toolCode === 'read_file') {
            return `<div class="inline-flex items-center gap-2 my-2 px-3 py-2 bg-blue-900/40 border border-blue-600 rounded-lg">
                <i class="fa-solid fa-file-lines text-blue-400"></i>
                <span class="text-blue-300 text-sm font-medium">Reading:</span>
                <code class="text-blue-200 text-sm bg-blue-900/50 px-2 py-0.5 rounded">${content}</code>
            </div>`;
        } else if (toolCode === 'artifact') {
            // PHASE 35.3: Artifact card for task/plan/walkthrough files
            const safePath = content.replace(/'/g, "\\'");
            const filename = content.split('/').pop();
            const isTask = content.includes('task');
            const icon = isTask ? 'fa-list-check text-green-400' : 'fa-cube text-purple-400';
            const label = isTask ? 'Task Created' : 'Artifact Created';
            const bgColor = isTask ? 'bg-green-900/30 border-green-600' : 'bg-purple-900/30 border-purple-600';
            return `<div class="flex items-center gap-3 my-3 px-4 py-3 ${bgColor} rounded-lg cursor-pointer hover:brightness-110 transition-all" onclick="openFileInEditor('${safePath}')">
                <i class="fa-solid ${icon} text-lg"></i>
                <div class="flex-1">
                    <div class="text-sm font-medium text-white">${label}</div>
                    <code class="text-xs text-gray-400">${filename}</code>
                </div>
                <i class="fa-solid fa-arrow-right text-gray-500"></i>
            </div>`;
        } else {
            return `<div class="inline-flex items-center gap-2 my-2 px-3 py-2 bg-gray-800 border border-gray-600 rounded-lg">
                <i class="fa-solid fa-gear text-gray-400"></i>
                <span class="text-gray-300 text-sm font-medium">Tool: ${toolCode}</span>
                <code class="text-gray-200 text-sm bg-gray-700 px-2 py-0.5 rounded">${content}</code>
            </div>`;
        }
    }

    function generatePatchWidget(filepath, searchBlock, replaceBlock) {
        const blockId = 'patch-preview-' + Math.random().toString(36).substr(2, 9);
        const safeFilepath = filepath.replace(/"/g, '&quot;').replace(/'/g, '&#39;');
        // PROMPT 6 FIX: Strip outer newlines only (preserve indentation + internal whitespace)
        const normalizedSearch = searchBlock.replace(/^\n+/, '').replace(/\n+$/, '');
        const normalizedReplace = replaceBlock.replace(/^\n+/, '').replace(/\n+$/, '');
        const encodedSearch = encodeURIComponent(normalizedSearch);
        const encodedReplace = encodeURIComponent(normalizedReplace);
        const encodedFilepath = encodeURIComponent(filepath);

        // Phase 28: Use centralized state manager
        const widgetId = window.generateWidgetId('patch', messageId, filepath);
        const stateObj = window.getWidgetState(widgetId);

        const buttonHtml = stateObj?.state === 'applied'
            ? `<button class="undo-patch-btn" 
                data-filepath="${safeFilepath}" 
                data-message-id="${messageId}"
                style="background: #6b7280; cursor: pointer;" 
                title="Revert this specific file change">
                <i class="fa-solid fa-rotate-left"></i> Undo Change
            </button>`
            : `<button class="apply-patch-btn" 
                data-filepath="${safeFilepath}" 
                data-encoded-search="${encodedSearch}" 
                data-encoded-replace="${encodedReplace}" 
                data-message-id="${messageId}"
                title="Click to apply this patch">
                <i class="fa-solid fa-wand-magic-sparkles"></i> Apply Patch
            </button>`;

        return `<div class="patch-card my-4 bg-amber-900/20 rounded-lg overflow-hidden border border-amber-600 shadow-lg" 
                     data-filepath="${safeFilepath}"
                     data-message-id="${messageId}"
                     data-widget-id="${widgetId}"
                     data-diff-container="${blockId}"
                     data-encoded-filepath="${encodedFilepath}"
                     data-encoded-search="${encodedSearch}"
                     data-encoded-replace="${encodedReplace}">
            <div class="flex justify-between items-center px-4 py-2 bg-amber-900/40 border-b border-amber-700">
                <span class="text-sm text-amber-300 flex items-center gap-2">
                    <i class="fa-solid fa-scissors"></i> PATCH: <code class="bg-amber-900/50 px-2 py-0.5 rounded">${escapeHtmlForDiff(filepath)}</code>
                </span>
                ${buttonHtml}
            </div>
            <div id="${blockId}" class="p-3 font-mono text-xs overflow-x-auto bg-gray-950/50">
                <i class="fa-solid fa-spinner fa-spin text-amber-400"></i> <span class="text-amber-300">Loading diff preview...</span>
            </div>
            <div class="hidden patch-search-data">${encodedSearch}</div>
            <div class="hidden patch-replace-data">${encodedReplace}</div>
            <div class="patch-status hidden px-4 py-2 border-t border-amber-700 text-xs"></div>
        </div>`;
    }

    function generateFileWidget(filepath, content) {
        const blockId = 'diff-' + Math.random().toString(36).substr(2, 9);
        const encodedContent = encodeURIComponent(content);

        // Phase 28: Use centralized state manager
        const widgetId = window.generateWidgetId('file', messageId, filepath);
        const stateObj = window.getWidgetState(widgetId);

        // Check if already saved
        let buttonHtml;
        if (stateObj?.state === 'applied') {
            buttonHtml = `<button class="undo-file-btn" 
                onclick="undoGranularChange('${filepath}', '${messageId}', this)" 
                style="background: #6b7280; cursor: pointer;" 
                title="Revert this specific file change">
                <i class="fa-solid fa-rotate-left"></i> Undo Change
            </button>`;
        } else {
            buttonHtml = `<button class="save-btn" 
                onclick="saveFile('${filepath}', '${messageId}', this)" 
                data-content="${encodedContent}"
                title="Click to save this file">
                <i class="fa-solid fa-check"></i> Accept & Save
            </button>`;
        }

        return `<div class="file-block" 
                     data-message-id="${messageId}" 
                     data-widget-id="${widgetId}">
            <div class="file-header">
                <span><i class="fa-solid fa-file-code" style="margin-right: 6px;"></i>${filepath}</span>
                ${buttonHtml}
            </div>
            <div id="${blockId}" class="diff-container"><i class="fa-solid fa-spinner fa-spin"></i> Loading Diff...</div>
            <img src="" onerror="renderDiff('${blockId}', '${filepath}', '${encodedContent}')" style="display:none;"/>
        </div>`;
    }

    // 1. Generate the UI structure with Markdown (Synchronous)
    // ========================================
    // STEP 1: EXTRACT - Find custom tags, replace with placeholders
    // ========================================
    const widgetStore = {};
    let widgetCounter = 0;

    function extractAndStore(regex, generator) {
        text = text.replace(regex, (...args) => {
            const placeholder = `[[[WIDGET_${widgetCounter}]]]`;
            widgetStore[placeholder] = generator(...args.slice(1, -2)); // Skip full match and offset/string
            widgetCounter++;
            return placeholder;
        });
    }

    // Note: <thought> tags are extracted earlier in formatAIResponseSafe

    // Extract <shell>...</shell>
    extractAndStore(/<shell>([\s\S]*?)<\/shell>/g, (cmd) => generateShellWidget(cmd));

    // Extract <delete path="..." />
    extractAndStore(/<delete path="([^"]+)"\s*\/>/g, (path) => generateDeleteWidget(path));

    // Extract <tool code="...">...</tool>
    extractAndStore(/<tool\s+code="(\w+)">([\s\S]*?)<\/tool>/g, (code, content) => generateToolWidget(code, content));

    // Extract <patch>...</patch>
    extractAndStore(/<patch path="([^"]+)">\s*<search>([\s\S]*?)<\/search>\s*<replace>([\s\S]*?)<\/replace>\s*<\/patch>/g,
        (path, search, replace) => generatePatchWidget(path, search, replace));

    // Extract <file>...</file>
    extractAndStore(/<file path="([^"]+)">([\s\S]*?)<\/file>/g,
        (path, content) => generateFileWidget(path, content));

    // ========================================
    // STEP 2: PARSE - Run Markdown on safe text with placeholders
    // ========================================
    if (typeof marked !== 'undefined') {
        // Configure marked for safe rendering
        useLinkRenderer(marked);
        marked.setOptions({
            breaks: true,        // Convert \n to <br>
            gfm: true,           // GitHub Flavored Markdown
            headerIds: false,    // Don't add IDs to headers
            mangle: false        // Don't mangle email links
        });

        try {
            text = marked.parse(text);
        } catch (e) {
            console.warn('[Phase 10] Markdown parsing failed:', e);
            // Fall back to basic line breaks
            text = text.replace(/\n/g, '<br>');
        }
    } else {
        // Fallback: basic line break handling if marked not loaded
        text = text.replace(/\n/g, '<br>');
    }

    // ========================================
    // STEP 3: RESTORE - Replace placeholders with widget HTML
    // ========================================
    for (const [placeholder, html] of Object.entries(widgetStore)) {
        // Use split/join for reliable replacement (handles special regex chars)
        text = text.split(placeholder).join(html);
    }

    // ========================================
    // STEP 4: HIGHLIGHT - Syntax highlight code blocks
    // ========================================
    // Defer highlighting to after DOM insertion
    setTimeout(() => {
        if (typeof hljs !== 'undefined') {
            document.querySelectorAll('#chat-history pre code').forEach((block) => {
                if (!block.classList.contains('hljs')) {
                    hljs.highlightElement(block);
                }
            });
        }
    }, 100);

    return text;
}

// ── Window Exposures ──
window.formatMessageWithCode = formatMessageWithCode;
window.escapeHtmlForDiff = escapeHtmlForDiff;
window.generateArtifactWidget = generateArtifactWidget;
window.formatAIResponseSafe = formatAIResponseSafe;
window._linkifyCitationNumbers = _linkifyCitationNumbers;
window.formatAIResponse = formatAIResponse;

// ── Exports ──
export {
    formatMessageWithCode, escapeHtmlForDiff, generateArtifactWidget,
    formatAIResponseSafe, _linkifyCitationNumbers, formatAIResponse
};
