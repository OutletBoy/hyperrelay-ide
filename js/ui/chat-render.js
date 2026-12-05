/**
 * HyperRelay Chat Renderer
 * Handles the complex logic of transforming AI text into interactive HTML.
 * Includes Markdown parsing, Tool widget injection, and Thought extraction.
 */

import { WidgetFactory } from './widgets.js';
import { escapeHtml } from '../core/utils.js';
import { useLinkRenderer } from './markdown-links.js';

/**
 * Sprint 12.7 Phase 2 -- C1: Chat-turn shell builder.
 *
 * Constructs the new block-layout chat-turn shell per DESIGN-SPEC.md Section 7:
 *   <article class="chat-turn chat-message user-msg|ai-msg"
 *            data-role="user|assistant" data-msg-id="...">
 *     <div class="chat-rail" [data-streaming="true"]>...</div>
 *     <div class="chat-body"></div>
 *   </article>
 *
 * HYBRID compat: the article retains legacy classes (.chat-message + .user-msg /
 * .ai-msg) and data-msg-id to keep message-affordances.js,
 * file-diff-card, og-revert-pill, provenance-pill,
 * fork-rewind-warning-pill, streaming, and dedup operational between C1 and the
 * C6/C7 retirement slices (C3 retired message-edit-pencil at Sprint 12.7 C3b;
 * C4 retired message-action-menu at Sprint 12.7 C4b). The old internal header chrome (avatar,
 * timestamp, source badge, inline streaming indicator) is dropped -- .chat-rail
 * IS the header now. Callers append .msg-body or .stream-content (or both)
 * inside the returned body element as needed.
 *
 * @param {string} role - 'user' or 'assistant'
 * @param {string|null} providerLabel - e.g. "claude · sonnet 4.5"; null hides the provider span
 * @param {string|null} providerTooltip - hover tooltip text for the provider span
 * @param {boolean} isStreaming - true to enable the .dot pulse animation
 * @param {string|null} msgId - data-msg-id value (identity contract for affordances)
 * @param {{id?: string, name?: string}|null} [model] - modelname: an assistant turn's
 *     model; its rail reads "<agent> - <model>" (fillTurnIdentity), no role word
 * @returns {{ article: HTMLElement, rail: HTMLElement, body: HTMLElement }}
 */
export function buildTurnShell(role, providerLabel, providerTooltip, isStreaming, msgId, model) {
    const article = document.createElement('article');
    const legacyRoleClass = role === 'user' ? 'user-msg' : 'ai-msg';
    article.className = 'chat-turn chat-message ' + legacyRoleClass;
    article.setAttribute('data-role', role);
    if (msgId) {
        article.setAttribute('data-msg-id', msgId);
    }

    const rail = document.createElement('div');
    rail.className = 'chat-rail';
    if (isStreaming) rail.setAttribute('data-streaming', 'true');

    const dot = document.createElement('span');
    dot.className = 'dot';
    rail.appendChild(dot);

    if (role === 'assistant') {
        // modelname: who wrote it -- the agent and the model -- not the role word.
        fillTurnIdentity(rail, providerLabel, model);
    } else {
        const roleSpan = document.createElement('span');
        roleSpan.className = 'role';
        roleSpan.textContent = role;
        rail.appendChild(roleSpan);

        if (providerLabel) {
            const sep = document.createElement('span');
            sep.className = 'provider-sep';
            sep.textContent = '·';
            rail.appendChild(sep);

            const provider = document.createElement('span');
            provider.className = 'provider';
            provider.textContent = providerLabel;
            if (providerTooltip) {
                provider.setAttribute('title', providerTooltip);
            }
            rail.appendChild(provider);
        }
    }

    article.appendChild(rail);

    const body = document.createElement('div');
    body.className = 'chat-body';
    article.appendChild(body);

    return { article: article, rail: rail, body: body };
}

/**
 * modelname -- who wrote a reply: the agent's name and the model that answered,
 * one rule for every place a reply's header is drawn (buildTurnShell for the
 * live, handoff, external-stream and incremental-history bubbles;
 * turnIdentityHtml for the history poller's full redraw).
 * Plan: docs/PLANS/ide-chat-experience/2026-10-29-modelname-every-reply-names-its-model.md
 *
 * No model (a reply saved before modelname, an event that names none): the
 * agent alone -- no separator, never a guessed model. A model with no friendly
 * name: its id. A model named exactly like its agent: said once. The full
 * texts ride the tooltips; the CSS truncates each part with an ellipsis.
 */
const TURN_SEP = String.fromCharCode(0xb7);   // the middle dot

function _oneLine(v) {
    return typeof v === 'string' ? v.replace(/\s+/g, ' ').trim() : '';
}

export function turnIdentity(agentName, model) {
    const agent = _oneLine(agentName) || 'assistant';
    const id = _oneLine(model && model.id);
    let name = _oneLine(model && model.name) || id;
    if (name && name.toLowerCase() === agent.toLowerCase()) name = '';
    const modelTitle = name && id && id !== name ? name + ' (' + id + ')' : name;
    return { agent: agent, model: name, modelTitle: modelTitle, modelId: name ? id : '' };
}

/** The model a saved entry or a stream event names: {id, name}, or null. */
export function modelOf(src) {
    if (!src || typeof src !== 'object') return null;
    const id = typeof src.model === 'string' ? src.model : '';
    const name = typeof src.model_name === 'string' ? src.model_name : '';
    return _oneLine(id) || _oneLine(name) ? { id: id, name: name } : null;
}

function _identityNodes(doc, agentName, model) {
    const who = turnIdentity(agentName, model);
    const agent = doc.createElement('span');
    agent.className = 'agent';
    agent.textContent = who.agent;
    agent.setAttribute('title', who.agent);
    if (!who.model) return [agent];
    const sep = doc.createElement('span');
    sep.className = 'provider-sep';
    sep.textContent = TURN_SEP;
    const m = doc.createElement('span');
    m.className = 'model';
    m.textContent = who.model;
    m.setAttribute('title', who.modelTitle);
    m.setAttribute('data-model-id', who.modelId);
    return [agent, sep, m];
}

/** Append "<agent> - <model>" to an assistant rail. */
export function fillTurnIdentity(rail, agentName, model) {
    _identityNodes(rail.ownerDocument || document, agentName, model).forEach((n) => rail.appendChild(n));
}

/**
 * Re-label a drawn reply (an event named its agent or model after the bubble
 * was made). `agentName` empty keeps the shown agent; `model` null keeps the
 * shown model only while the agent is unchanged. False when there is no rail.
 */
export function relabelTurn(turn, agentName, model) {
    const rail = turn && turn.querySelector ? turn.querySelector('.chat-rail') : null;
    if (!rail) return false;
    const shown = rail.querySelector('.agent');
    const shownModel = rail.querySelector('.model');
    const oldAgent = shown ? shown.textContent : '';
    const agent = _oneLine(agentName) || oldAgent;
    let keep = model || null;
    if (!keep && shownModel && agent === oldAgent) {
        keep = { name: shownModel.textContent, id: shownModel.getAttribute('data-model-id') || '' };
    }
    rail.querySelectorAll('.agent, .provider-sep, .model, .role, .provider').forEach((n) => n.remove());
    const dot = rail.querySelector('.dot');
    const at = dot ? dot.nextSibling : rail.firstChild;
    _identityNodes(rail.ownerDocument || document, agent, keep).forEach((n) => rail.insertBefore(n, at));
    return true;
}

/**
 * modelname-b: the stream's first frame (`reply_model`) names the model the
 * server is running for this reply; the live bubble takes it, keeping its
 * agent. A frame with no model (an older server) changes nothing: the label
 * the bubble was drawn with stays. False when nothing changed.
 */
export function applyReplyModel(turn, frame) {
    const model = modelOf(frame);
    return model ? relabelTurn(turn, '', model) : false;
}

/** The same header as HTML, for the history poller's string-built redraw. */
export function turnIdentityHtml(agentName, model) {
    const who = turnIdentity(agentName, model);
    let html = '<span class="agent" title="' + escapeHtml(who.agent) + '">' + escapeHtml(who.agent) + '</span>';
    if (who.model) {
        html += '<span class="provider-sep">' + TURN_SEP + '</span>'
            + '<span class="model" title="' + escapeHtml(who.modelTitle) + '" data-model-id="'
            + escapeHtml(who.modelId) + '">' + escapeHtml(who.model) + '</span>';
    }
    return html;
}

/**
 * The live bubble's agent and model, from the same pick the send carries
 * (rebuild_stream_keypool.chatModelOverride: this chat's per-agent model, else
 * the agent's saved model -- the server's own order, stream_send_target). The
 * friendly name is the model picker's option text for that id, else the id.
 * The post-stream redraw then draws the saved entry's own model.
 */
export function liveTurnIdentity(agentId) {
    const w = typeof window !== 'undefined' ? window : {};
    const agents = Array.isArray(w._cachedAgents) ? w._cachedAgents : [];
    const agent = agents.find((a) => a && a.id === agentId) || null;
    const chatId = w.currentChat || 'default.json';
    const fromStore = typeof w.getChatActiveModel === 'function' ? w.getChatActiveModel(chatId, agentId) : undefined;
    const picks = (w._chatActiveModels && w._chatActiveModels[chatId]) || {};
    const pick = typeof fromStore === 'string' ? fromStore : (typeof picks[agentId] === 'string' ? picks[agentId] : '');
    const id = _oneLine(pick) || _oneLine(agent && agent.model);
    let name = '';
    const sel = id && typeof document !== 'undefined' ? document.getElementById('chat-model-selector') : null;
    Array.from((sel && sel.options) || []).forEach((o) => { if (!name && o.value === id) name = o.textContent; });
    return { agentName: _oneLine(agent && agent.name) || agentId, model: id ? { id: id, name: name } : null };
}

/**
 * Sprint 12.7 Phase 2 -- C2: User bubble + collapsible long prompts.
 *
 * Wraps a user turn's .chat-body content in a chromed .user-bubble. Measures
 * the wrapped text's natural scrollHeight against a 6-line threshold; when
 * exceeded, applies data-collapsible="true" + data-expanded="false" so the
 * CSS truncates with a fade-out gradient and an expand chevron is revealed.
 *
 * Wrap depth: .chat-body > .user-bubble > .user-text > [original children
 * including .msg-body]. Legacy descendant selectors like .user-msg .msg-body
 * still resolve through the deeper nesting -- HYBRID compat from C1 is preserved.
 *
 * Deferred-site guard (C1 beta directive): the 3 legacy call sites that still
 * emit <div class="chat-message user-msg|ai-msg"> without .chat-body / .chat-rail
 * (external-stream-handler.js remote user bubble, handoff bubble, external-stream-
 * heartbeat.js:55) reach this function via the global re-measure listeners
 * below. The body-null guard early-returns so those turns are left untouched
 * until they migrate to buildTurnShell in C3/C4/C6.
 *
 * Re-measurement triggers: document.fonts.ready (web fonts reflow text);
 * window.resize (column width); hr:splitterDragEnd (cascade panel width).
 *
 * @param {HTMLElement} turn - .chat-turn article
 */
const COLLAPSE_THRESHOLD = 13.5 * 1.6 * 6; // 6 lines at the user body type scale

export function applyUserBubbleCollapse(turn) {
    if (!turn || turn.dataset.role !== 'user') return;
    const body = turn.querySelector('.chat-body');
    if (!body) return; // deferred legacy sites lack .chat-body; leave untouched
    let bubble = body.querySelector('.user-bubble');
    if (!bubble) {
        // Wrap body content in a bubble on first render
        const inner = document.createElement('div');
        inner.className = 'user-text';
        while (body.firstChild) inner.appendChild(body.firstChild);
        bubble = document.createElement('div');
        bubble.className = 'user-bubble';
        bubble.setAttribute('data-collapsible', 'false');
        bubble.setAttribute('data-expanded', 'true');
        bubble.appendChild(inner);

        const expandLabel = document.createElement('span');
        expandLabel.className = 'user-expand-label';
        expandLabel.textContent = 'expand';
        // data-copy-exclude: UI chrome, not message content -- the hover-tray
        // copy walk skips stamped nodes (LA-reported 2026-07-24: copying a
        // collapsed bubble appended "expand" + the chevron to the clipboard).
        expandLabel.setAttribute('data-copy-exclude', '');
        bubble.appendChild(expandLabel);

        const btn = document.createElement('button');
        btn.className = 'user-expand';
        btn.setAttribute('aria-expanded', 'false');
        btn.setAttribute('aria-label', 'Expand long message');
        btn.setAttribute('data-copy-exclude', '');
        btn.innerHTML = '&#9662;';
        btn.addEventListener('click', function () {
            const expanded = bubble.getAttribute('data-expanded') === 'true';
            bubble.setAttribute('data-expanded', String(!expanded));
            btn.setAttribute('aria-expanded', String(!expanded));
        });
        bubble.appendChild(btn);

        body.appendChild(bubble);
    }

    const text = bubble.querySelector('.user-text');
    // Force re-measure: temporarily expand so scrollHeight reflects natural size
    bubble.setAttribute('data-collapsible', 'false');
    bubble.setAttribute('data-expanded', 'true');
    const naturalHeight = text.scrollHeight;
    // +6 is an anti-jitter buffer: prevents flicker when content sits exactly
    // at the threshold (per DESIGN-SPEC.md Section 10).
    if (naturalHeight > COLLAPSE_THRESHOLD + 6) {
        bubble.setAttribute('data-collapsible', 'true');
        bubble.setAttribute('data-expanded', 'false');
        const btn = bubble.querySelector('.user-expand');
        if (btn) btn.setAttribute('aria-expanded', 'false');
    }
}

// Re-measure on font load + window resize + splitter drag end. The global
// listeners scan every existing user turn; downstream callers (app.js fresh
// sends, history-poller replays, etc.) invoke window.applyUserBubbleCollapse
// directly on the newly-rendered turn for per-turn measurement.
if (typeof document !== 'undefined') {
    if (document.fonts && document.fonts.ready) {
        document.fonts.ready.then(function () {
            document.querySelectorAll('.chat-turn[data-role="user"]').forEach(applyUserBubbleCollapse);
        });
    }
    window.addEventListener('resize', function () {
        document.querySelectorAll('.chat-turn[data-role="user"]').forEach(applyUserBubbleCollapse);
    });
    document.addEventListener('hr:splitterDragEnd', function () {
        document.querySelectorAll('.chat-turn[data-role="user"]').forEach(applyUserBubbleCollapse);
    });
    window.applyUserBubbleCollapse = applyUserBubbleCollapse;
    window.buildTurnShell = buildTurnShell;
    window.TurnIdentity = { modelOf, relabelTurn, liveTurnIdentity, turnIdentityHtml, applyReplyModel };
}

export const ChatRenderer = {
    /**
     * Formats raw AI response text into safe, interactive HTML.
     * Preserves internal tags like <file>, <shell>, <delete> from being mangled by Markdown.
     * 
     * @param {string} text - The raw text from AI
     * @param {string} messageId - The ID of the message (for widget state)
     * @returns {string} Formatted HTML
     */
    formatAIResponseSafe(text, messageId) {
        if (!text) return '';
        if (typeof text !== 'string') text = String(text);
        messageId = messageId || '';

        // ========================================
        // STEP 1: EXTRACT THOUGHTS FIRST
        // ========================================

        // Normalize tags
        text = text.replace(/&lt;thought&gt;/gi, '<thought>');
        text = text.replace(/&lt;\/thought&gt;/gi, '</thought>');
        text = text.replace(/`<thought>`/gi, '<thought>');
        text = text.replace(/`<\/thought>`/gi, '</thought>');

        let thoughtHtml = '';
        const thoughtRegex = /<thought>([\s\S]*?)<\/thought>/gi;

        // Extract thoughts and convert to accordion HTML
        text = text.replace(thoughtRegex, (match, content) => {
            const cleanContent = content.trim();

            // First escape the content
            let formattedContent = escapeHtml(cleanContent);

            // Format markdown headers inside thoughts (after escaping)
            formattedContent = formattedContent.replace(/^(#{1,6})\s+(.+)$/gm, (m, hashes, title) => {
                return `<span class="text-orange-300 font-bold block mt-2">${title}</span>`;
            });
            formattedContent = formattedContent.replace(/\n/g, '<br>');

            thoughtHtml += `
                <details class="thought-accordion mb-4 border border-purple-500/20 bg-slate-900/50 rounded-lg overflow-hidden group">
                    <summary class="flex items-center gap-2 p-3 text-xs font-bold text-purple-300 uppercase cursor-pointer hover:bg-purple-500/10 select-none transition-all">
                        <i class="fa-solid fa-brain text-purple-400 group-open:animate-pulse"></i>
                        <span class="opacity-80">⚡ Thinking Process</span>
                    </summary>
                    <div class="p-4 text-sm font-mono text-slate-300 border-t border-purple-500/10 bg-black/30 leading-relaxed">
                        ${formattedContent}
                    </div>
                </details>`;

            return ''; // Remove from text so markdown doesn't see it
        });

        // ========================================
        // STEP 2: PROTECT SPECIAL TAGS FROM MARKDOWN
        // ========================================
        const placeholders = [];
        let idx = 0;

        // Protect <file> tags
        text = text.replace(/<file path="([^"]+)">([\s\S]*?)<\/file>/g, (match, path, content) => {
            // TODO: In Phase 4, we might want to use a Widget for this too
            // For now, preserving original placeholder logic
            placeholders.push(match);
            return `___PHOLD_${idx++}___`;
        });

        // Protect <shell> tags
        text = text.replace(/<shell>([\s\S]*?)<\/shell>/g, (match) => {
            placeholders.push(match);
            return `___PHOLD_${idx++}___`;
        });

        // Protect <delete> tags
        text = text.replace(/<delete path="([^"]+)"\s*\/>/g, (match) => {
            placeholders.push(match);
            return `___PHOLD_${idx++}___`;
        });

        // Protect <patch> tags (Atomic Diff)
        text = text.replace(/<patch path="([^"]+)">\s*<search>([\s\S]*?)<\/search>\s*<replace>([\s\S]*?)<\/replace>\s*<\/patch>/g,
            (match, path, searchBlock, replaceBlock) => {
                const widget = WidgetFactory.createPatchWidget(path, searchBlock, replaceBlock, messageId);
                placeholders.push(widget);
                return `___PHOLD_${idx++}___`;
            });

        // Protect <tool> tags (AI tool calls like read_file)
        text = text.replace(/<tool code="([^"]+)">([\s\S]*?)<\/tool>/g, (match, code, content) => {
            const widget = WidgetFactory.createToolWidget(code, content.trim(), messageId);
            placeholders.push(widget);
            return `___PHOLD_${idx++}___`;
        });

        // ========================================
        // STEP 3: MARKDOWN PARSING
        // ========================================

        // Use marked.js if available (global), otherwise simple escape
        let html = '';
        if (typeof marked !== 'undefined') {
            try {
                // Configure marked for code highlighting if hljs is present
                const markedOptions = {};
                if (typeof hljs !== 'undefined') {
                    markedOptions.highlight = function (code, lang) {
                        const language = hljs.getLanguage(lang) ? lang : 'plaintext';
                        return hljs.highlight(code, { language }).value;
                    };
                    markedOptions.langPrefix = 'hljs language-';
                }

                useLinkRenderer(marked);

                marked.setOptions(markedOptions);
                html = marked.parse(text);
            } catch (e) {
                console.error('Markdown parsing failed:', e);
                html = escapeHtml(text).replace(/\n/g, '<br>');
            }
        } else {
            html = escapeHtml(text).replace(/\n/g, '<br>');
        }

        // ========================================
        // STEP 4: RESTORE PLACEHOLDERS (WIDGETS)
        // ========================================

        // Restore in reverse order just in case of nested placeholders (though rare here)
        // Actually, simple replacement is fine since tokens are unique
        placeholders.forEach((ph, i) => {
            // Note: placeholders contains the HTML string (for widgets) or original tag string (for files)
            // If it's a raw tag (like <file>), we need to process it into a widget NOW

            // Check if it's a raw file tag
            if (ph.startsWith('<file')) {
                // Convert <file> to File Widget
                const match = ph.match(/<file path="([^"]+)">([\s\S]*?)<\/file>/);
                if (match) {
                    const path = match[1];
                    const content = match[2];
                    // We need a generateFileWidget function in WidgetFactory
                    // For now, let's keep the raw replacement logic or move generateFileWidget here
                    // Since I didn't add createFileWidget to WidgetFactory yet, let's defer or handle inline

                    // Temporary: Render file block inline (matching original logic)
                    const blockId = 'diff-' + Math.random().toString(36).substr(2, 9);
                    const encodedContent = encodeURIComponent(content);
                    const safePath = escapeHtml(path);

                    ph = `
                    <div class="file-block my-4 bg-[#1e1e1e] rounded-lg overflow-hidden border border-blue-900/50 shadow-lg" data-filepath="${safePath}">
                        <div class="flex justify-between items-center px-4 py-2 bg-[#252526] border-b border-[#333]">
                            <span class="text-sm text-blue-300 font-mono"><i class="fa-solid fa-file-code mr-2"></i>${safePath}</span>
                            <div class="flex space-x-2">
                                <button class="save-btn bg-blue-600 hover:bg-blue-500 text-white px-3 py-1 rounded text-xs flex items-center transition-colors"
                                    onclick="saveFile('${safePath}', '${messageId}', this)"
                                    data-content="${encodedContent}">
                                    <i class="fa-solid fa-save mr-1"></i> Save
                                </button>
                            </div>
                        </div>
                        <div id="${blockId}" class="p-3 overflow-x-auto text-xs font-mono bg-[#1e1e1e] text-gray-300">
                            <pre><code class="language-javascript">${escapeHtml(content)}</code></pre>
                        </div>
                    </div>`;
                }
            } else if (ph.startsWith('<shell')) {
                const match = ph.match(/<shell>([\s\S]*?)<\/shell>/);
                if (match) {
                    const cmd = match[1].trim();
                    const encodedCmd = encodeURIComponent(cmd);
                    ph = `
                     <div class="my-4 bg-gray-900 rounded-lg p-3 border-l-4 border-orange-500 font-mono text-xs">
                        <div class="flex justify-between items-center mb-2">
                            <span class="text-orange-400 font-bold">$ Terminal</span>
                            <button onclick="runTerminalCommand('${encodedCmd}')" class="text-orange-400 hover:text-white border border-orange-500 hover:bg-orange-600 px-2 py-0.5 rounded transition-colors">
                                Run
                            </button>
                        </div>
                        <div class="text-gray-300 whitespace-pre-wrap">${escapeHtml(cmd)}</div>
                     </div>`;
                }
            } else if (ph.startsWith('<delete')) {
                const match = ph.match(/<delete path="([^"]+)"\s*\/>/);
                if (match) {
                    const path = match[1];
                    ph = `
                    <div class="my-4 bg-red-900/20 rounded-lg p-3 border border-red-500/50 flex items-center justify-between">
                        <span class="text-red-300 text-sm"><i class="fa-solid fa-trash mr-2"></i>Delete: <code>${path}</code></span>
                        <button onclick="deleteItem('${path}')" class="bg-red-600 hover:bg-red-500 text-white px-3 py-1 rounded text-xs">Confirm</button>
                    </div>`;
                }
            }

            html = html.replace(`___PHOLD_${i}___`, ph);
        });

        // Phase 30: Detect and linkify file path references in rendered HTML
        if (window.FileReferences) {
            html = window.FileReferences.detectFileReferences(html);
        }

        // T1.4: Make inline (1),(2) citation numbers clickable links
        html = _linkifyCitationNumbers(html);

        // Prepend thoughts (Phase 25)
        return thoughtHtml + html;
    },

    /**
     * T1.4: DOM-based citation linkification for post-render content.
     *
     * Unlike _linkifyCitationNumbers (which operates on HTML strings inside
     * formatAIResponseSafe), this method operates on a live DOM container.
     * It is safe to call after streaming finalization or SequentialRenderer
     * DOM swaps — it preserves event listeners and widget state.
     *
     * Flow:
     *   1. Extract (N)→URL map from Sources footer via innerHTML regex
     *   2. Walk text nodes (DOM TreeWalker) to wrap inline (N) in clickable <a>
     *
     * @param {HTMLElement} containerEl — The .stream-content div to process
     */
    linkifyCitationsInContainer(containerEl) {
        if (!containerEl) return;

        const html = containerEl.innerHTML;
        if (!html) return;

        // Step 1: Extract (N) → URL map from Sources footer links (string-based)
        // Reuses the proven regex pattern from _linkifyCitationNumbers
        const sourcePattern = /\((\d+)\)\s*(?:<[^>]*>)*\s*<a\s+href="([^"]+)"[^>]*>/gi;
        const urlMap = {};
        let m;
        while ((m = sourcePattern.exec(html)) !== null) {
            urlMap[m[1]] = m[2];
        }

        if (Object.keys(urlMap).length === 0) return;

        // Step 2: Find the Sources section boundary to avoid double-linking
        const sourcesEls = containerEl.querySelectorAll('strong, b, h1, h2, h3, h4, h5, h6, p');
        let sourcesNode = null;
        for (const el of sourcesEls) {
            if (/^\s*Sources\s*:?\s*$/i.test(el.textContent)) {
                sourcesNode = el;
                break;
            }
        }

        // Step 3: Walk text nodes and wrap (N) in clickable links (DOM-based)
        const walker = document.createTreeWalker(containerEl, NodeFilter.SHOW_TEXT, null, false);
        const textNodes = [];
        let node;
        while ((node = walker.nextNode())) {
            // Skip nodes inside Sources footer or citations widget
            if (sourcesNode && (sourcesNode.contains(node) || (sourcesNode.parentElement && sourcesNode.parentElement.contains(node)))) {
                // Check if this text node is AFTER the Sources heading
                const nodePos = node.compareDocumentPosition(sourcesNode);
                if (nodePos & Node.DOCUMENT_POSITION_PRECEDING) continue; // sourcesNode is before node → skip
            }
            if (node.parentElement && node.parentElement.closest('.web-search-citations')) continue;
            if (node.parentElement && node.parentElement.tagName === 'A') continue;
            if (node.parentElement && node.parentElement.closest('pre, code')) continue;
            textNodes.push(node);
        }

        textNodes.forEach(textNode => {
            const text = textNode.textContent;
            if (!/\(\d+\)/.test(text)) return;

            const frag = document.createDocumentFragment();
            let lastIdx = 0;
            const re = /\((\d+)\)/g;
            let match;
            while ((match = re.exec(text)) !== null) {
                const num = match[1];
                const url = urlMap[num];
                if (!url) continue;
                if (match.index > lastIdx) {
                    frag.appendChild(document.createTextNode(text.slice(lastIdx, match.index)));
                }
                const a = document.createElement('a');
                a.href = url;
                a.target = '_blank';
                a.rel = 'noopener noreferrer';
                a.className = 'citation-ref';
                a.title = 'Source (' + num + ')';
                a.textContent = '(' + num + ')';
                frag.appendChild(a);
                lastIdx = match.index + match[0].length;
            }
            if (lastIdx > 0) {
                if (lastIdx < text.length) {
                    frag.appendChild(document.createTextNode(text.slice(lastIdx)));
                }
                textNode.parentNode.replaceChild(frag, textNode);
            }
        });
    }
};


// ════════════════════════════════════════════════════════════════════════════
// T1.4: Citation Number Linkifier
// Scans rendered HTML for a Sources footer, extracts (N)→URL map from the
// <a> tags there, then wraps inline (N) patterns in the body with clickable
// links pointing to the same URL. Opens in new tab.
// ════════════════════════════════════════════════════════════════════════════

function _linkifyCitationNumbers(html) {
    if (!html || typeof html !== 'string') return html;

    // Step 1: Extract (N) → URL map from Sources footer links
    // Pattern matches: (N) <a href="url" ...>text</a>  (with optional whitespace/tags between)
    const sourcePattern = /\((\d+)\)\s*(?:<[^>]*>)*\s*<a\s+href="([^"]+)"[^>]*>/gi;
    const urlMap = {};
    let m;
    while ((m = sourcePattern.exec(html)) !== null) {
        urlMap[m[1]] = m[2];
    }

    if (Object.keys(urlMap).length === 0) return html;

    // Step 2: Find the Sources section boundary to avoid double-linking
    // Look for "Sources:" in bold, heading, or plain text
    const sourcesIdx = html.search(/(?:<strong>|<b>|<h\d[^>]*>)?\s*Sources\s*:?\s*(?:<\/strong>|<\/b>|<\/h\d>)?/i);
    const bodyHtml = sourcesIdx > 0 ? html.substring(0, sourcesIdx) : html;
    const footerHtml = sourcesIdx > 0 ? html.substring(sourcesIdx) : '';

    // Step 3: Replace (N) in body with clickable citation links
    // Skip (N) already inside <a> tags or <code>/<pre> blocks
    const linkedBody = bodyHtml.replace(/(?:<[^>]+>)?\((\d+)\)(?:<\/[^>]+>)?/g, function (fullMatch, num) {
        // Skip if already wrapped in a link
        if (fullMatch.includes('<a ') || fullMatch.includes('</a>')) return fullMatch;
        const url = urlMap[num];
        if (!url) return fullMatch;
        return '<a href="' + url + '" target="_blank" rel="noopener noreferrer" class="citation-ref" title="Source (' + num + ')">' +
            '(' + num + ')' +
            '</a>';
    });

    return linkedBody + footerHtml;
}
