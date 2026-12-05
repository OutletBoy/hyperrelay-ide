/**
 * Phase 28: StreamingMarkdownRenderer
 *
 * Provides live markdown rendering + syntax highlighting during SSE streaming.
 * Replaces raw span-append with incremental parsed markdown, fenced code blocks
 * with Prism.js highlighting, and a blinking cursor at the insertion point.
 *
 * Pattern: Self-contained IIFE → window.StreamingMarkdownRenderer (factory)
 * Usage:
 *   const renderer = StreamingMarkdownRenderer.create(contentDiv);
 *   renderer.appendDelta(chunk);   // on each text_delta
 *   renderer.flush();              // before tool/thought insertion
 *   renderer.resume();             // after tool/thought insertion
 *   renderer.finalize();           // on stream end
 *   renderer.destroy();            // cleanup
 */
window.StreamingMarkdownRenderer = (function () {
    'use strict';

    // ─── Constants ────────────────────────────────────────────────────
    var STYLE_ID = 'streaming-renderer-styles';
    var SEGMENT_CLASS = 'sr-segment';
    var CURSOR_CLASS = 'sr-cursor';
    var STREAMING_CODE_CLASS = 'sr-streaming-code';
    var LANG_ALIASES = {
        js: 'javascript',
        ts: 'typescript',
        py: 'python',
        sh: 'bash',
        shell: 'bash',
        html: 'markup',
        htm: 'markup',
        yml: 'yaml',
        md: 'markdown',
        rb: 'ruby',
        rs: 'rust',
        cs: 'csharp',
        cpp: 'cpp',
        c: 'c',
        go: 'go',
        java: 'java',
        php: 'php',
        sql: 'sql',
        xml: 'markup',
        dockerfile: 'docker',
        tf: 'hcl'
    };

    var _stylesInjected = false;

    // ─── Style Injection ──────────────────────────────────────────────

    function _injectStyles() {
        if (_stylesInjected) return;
        if (document.getElementById(STYLE_ID)) { _stylesInjected = true; return; }

        var style = document.createElement('style');
        style.id = STYLE_ID;
        style.textContent = [
            // Streaming cursor — blinking bar
            '.' + CURSOR_CLASS + '::after {',
            '    content: "\\2588";',
            '    animation: sr-blink 1s step-end infinite;',
            '    color: #a78bfa;',
            '    font-weight: normal;',
            '    margin-left: 1px;',
            '}',
            '@keyframes sr-blink { 50% { opacity: 0; } }',

            // Segment styling
            '.' + SEGMENT_CLASS + ' {',
            '    min-height: 0;',
            '}',

            // Streaming code block — subtle pulsing border to indicate "still receiving"
            '.' + STREAMING_CODE_CLASS + ' {',
            '    border-left: 3px solid #a78bfa;',
            '    animation: sr-code-pulse 2s ease-in-out infinite;',
            '}',
            '@keyframes sr-code-pulse {',
            '    0%, 100% { border-left-color: #a78bfa; }',
            '    50% { border-left-color: #6d28d9; }',
            '}',

            // Streaming rendered markdown — match existing chat styles
            '.' + SEGMENT_CLASS + ' h1 { font-size: 1.5em; font-weight: 700; margin: 0.5em 0 0.25em; color: #e5e7eb; }',
            '.' + SEGMENT_CLASS + ' h2 { font-size: 1.3em; font-weight: 700; margin: 0.4em 0 0.2em; color: #e5e7eb; }',
            '.' + SEGMENT_CLASS + ' h3 { font-size: 1.15em; font-weight: 600; margin: 0.3em 0 0.15em; color: #d1d5db; }',
            '.' + SEGMENT_CLASS + ' h4, .' + SEGMENT_CLASS + ' h5, .' + SEGMENT_CLASS + ' h6 { font-size: 1em; font-weight: 600; margin: 0.25em 0 0.1em; color: #d1d5db; }',
            '.' + SEGMENT_CLASS + ' p { margin: 0.3em 0; }',
            '.' + SEGMENT_CLASS + ' ul, .' + SEGMENT_CLASS + ' ol { margin: 0.3em 0; padding-left: 1.5em; }',
            '.' + SEGMENT_CLASS + ' li { margin: 0.15em 0; }',
            '.' + SEGMENT_CLASS + ' hr { border: none; border-top: 1px solid #374151; margin: 0.5em 0; }',
            '.' + SEGMENT_CLASS + ' strong { font-weight: 700; color: #f3f4f6; }',
            '.' + SEGMENT_CLASS + ' em { font-style: italic; color: #d1d5db; }',
            '.' + SEGMENT_CLASS + ' code:not([class*="language-"]) {',
            '    background: rgba(139, 92, 246, 0.15);',
            '    color: #c4b5fd;',
            '    padding: 0.15em 0.35em;',
            '    border-radius: 3px;',
            '    font-size: 0.9em;',
            '    font-family: ui-monospace, SFMono-Regular, "SF Mono", Menlo, Consolas, monospace;',
            '}',
            '.' + SEGMENT_CLASS + ' pre {',
            '    margin: 0.4em 0;',
            '    border-radius: 6px;',
            '    overflow-x: auto;',
            '}',
            '.' + SEGMENT_CLASS + ' pre code {',
            '    display: block;',
            '    padding: 0.75em 1em;',
            '    font-size: 0.85em;',
            '    line-height: 1.5;',
            '    font-family: ui-monospace, SFMono-Regular, "SF Mono", Menlo, Consolas, monospace;',
            '}',

            // Enhanced typing indicator (animated dots in bubble)
            '.sr-typing-dots {',
            '    display: inline-flex;',
            '    align-items: center;',
            '    gap: 3px;',
            '}',
            '.sr-typing-dots .sr-dot {',
            '    width: 6px;',
            '    height: 6px;',
            '    background: #22d3ee;',
            '    border-radius: 50%;',
            '    animation: sr-dot-fade 1.4s ease-in-out infinite;',
            '}',
            '.sr-typing-dots .sr-dot:nth-child(2) { animation-delay: 0.2s; }',
            '.sr-typing-dots .sr-dot:nth-child(3) { animation-delay: 0.4s; }',
            '@keyframes sr-dot-fade {',
            '    0%, 80%, 100% { opacity: 0.3; transform: scale(0.8); }',
            '    40% { opacity: 1; transform: scale(1); }',
            '}',

            // Citation links — clean, subtle, clickable (Sources footer)
            '.citation-link {',
            '    color: #93c5fd;',
            '    text-decoration: none;',
            '    border-bottom: 1px dotted rgba(147, 197, 253, 0.4);',
            '    transition: color 0.15s, border-bottom-color 0.15s;',
            '    cursor: pointer;',
            '}',
            '.citation-link:hover {',
            '    color: #bfdbfe;',
            '    border-bottom-color: #bfdbfe;',
            '}',

            // Inline citation reference numbers — (1), (2) etc.
            '.citation-ref {',
            '    color: #93c5fd;',
            '    text-decoration: none;',
            '    font-size: 0.85em;',
            '    font-weight: 600;',
            '    padding: 0 1px;',
            '    border-radius: 3px;',
            '    transition: color 0.15s, background 0.15s;',
            '    cursor: pointer;',
            '}',
            '.citation-ref:hover {',
            '    color: #fff;',
            '    background: rgba(59, 130, 246, 0.3);',
            '}',

            // Web search result accordion — smooth open/close
            '.web-search-result > summary {',
            '    list-style: none;',
            '}',
            '.web-search-result > summary::-webkit-details-marker {',
            '    display: none;',
            '}',
            '.web-search-result > summary::marker {',
            '    display: none;',
            '    content: "";',
            '}',
            // Chevron rotation via group-open utility
            '.web-search-result:not([open]) > summary .fa-chevron-down {',
            '    transform: rotate(-90deg);',
            '}',
            '.web-search-result[open] > summary .fa-chevron-down {',
            '    transform: rotate(0deg);',
            '}'
        ].join('\n');

        document.head.appendChild(style);
        _stylesInjected = true;
    }

    // ─── HTML Escaping ────────────────────────────────────────────────

    function _escapeHtml(text) {
        if (!text) return '';
        return text
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#039;');
    }

    // ─── Inline Markdown Rendering ────────────────────────────────────

    // The one code-span rule: js/ui/code-spans.js (window.CodeSpans). Missing -> plain text, never a throw.
    function _codeSpanTokens(text) {
        var cs = window.CodeSpans;
        if (cs && typeof cs.tokenizeInlineCodeSpans === 'function') return cs.tokenizeInlineCodeSpans(text);
        return text ? [{ type: 'text', value: text }] : [];
    }

    /**
     * Render inline markdown formatting on an already-escaped line.
     * Handles: bold, italic, inline code, links.
     * @param {string} escapedLine -- HTML-escaped text
     * @returns {string} HTML with inline formatting
     */
    function _renderInline(escapedLine) {
        if (!escapedLine) return '';

        // Tokenize code spans and escaped backticks first, shielding their output
        // from link/bold/italic regexes so underscores or backslashes inside paths
        // never get mangled.
        var tokens = _codeSpanTokens(escapedLine);
        var slots = [];
        var result = '';
        for (var k = 0; k < tokens.length; k++) {
            var tok = tokens[k];
            if (tok.type === 'code') {
                result += '\u0000SRCODE' + slots.length + '\u0000';
                slots.push('<code>' + tok.value + '</code>');
            } else if (tok.type === 'escaped-backtick') {
                result += '\u0000SRCODE' + slots.length + '\u0000';
                slots.push('`');
            } else {
                result += tok.value;
            }
        }

        // Markdown links: [text](url) -- must come before bold/italic
        result = result.replace(/\[([^\]]+?)\]\((https?:\/\/[^)]+)\)/g, function (m, text, url) {
            return '<a href="' + url + '" target="_blank" rel="noopener noreferrer" class="citation-link">' + text + '</a>';
        });

        // Bold: **text** or __text__
        result = result.replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>');
        result = result.replace(/__(.+?)__/g, '<strong>$1</strong>');

        // Italic: *text* or _text_ (but not inside **)
        result = result.replace(/(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)/g, '<em>$1</em>');
        result = result.replace(/(?<!_)_(?!_)(.+?)(?<!_)_(?!_)/g, '<em>$1</em>');

        if (slots.length > 0) {
            result = result.replace(/\u0000SRCODE(\d+)\u0000/g, function (m, idxStr) {
                var idxNum = Number(idxStr);
                return idxNum < slots.length ? slots[idxNum] : m;
            });
        }

        return result;
    }

    // ─── Syntax Highlighting ──────────────────────────────────────────

    /**
     * Highlight code using Prism.js, falling back to escaped plain text.
     * @param {string} code — Raw code text (NOT escaped)
     * @param {string} lang — Language identifier
     * @returns {string} Highlighted HTML
     */
    function _highlightCode(code, lang) {
        var resolvedLang = LANG_ALIASES[lang] || lang || 'plaintext';

        if (typeof Prism !== 'undefined' && Prism.languages && Prism.languages[resolvedLang]) {
            try {
                return Prism.highlight(code, Prism.languages[resolvedLang], resolvedLang);
            } catch (e) {
                // Fallback on Prism error
                return _escapeHtml(code);
            }
        }

        return _escapeHtml(code);
    }

    // ─── Streaming Markdown Parser ────────────────────────────────────

    /**
     * Parse a text buffer into streaming-safe HTML.
     * Handles partial content gracefully — unclosed code blocks, lists, etc.
     *
     * @param {string} buffer — Raw accumulated text
     * @returns {{ html: string, inCodeBlock: boolean, codeLang: string }}
     */
    function _parseStreamingMarkdown(buffer) {
        if (!buffer) return { html: '', inCodeBlock: false, codeLang: '' };

        var lines = buffer.split('\n');
        // The last element might be an incomplete line (no trailing \n)
        // If the buffer ends with \n, the last element is '' (complete)
        var hasTrailingNewline = buffer.charAt(buffer.length - 1) === '\n';
        var pendingLine = hasTrailingNewline ? null : lines.pop();

        var html = '';
        var inCodeBlock = false;
        var fenceChar = '';
        var fenceLen = 0;
        var codeLang = '';
        var codeBuffer = '';
        var inList = false;
        var listType = '';

        function isClosingFence(candidate) {
            var m = candidate.match(/^(`{3,}|~{3,})\s*$/);
            return !!(m && m[1].charAt(0) === fenceChar && m[1].length >= fenceLen);
        }

        function closeList() {
            if (inList) {
                html += '</' + listType + '>';
                inList = false;
                listType = '';
            }
        }

        for (var i = 0; i < lines.length; i++) {
            var line = lines[i];

            // ── Inside code block ──
            if (inCodeBlock) {
                // Check for closing fence matching opening char and length
                if (isClosingFence(line)) {
                    // Close code block
                    var highlighted = _highlightCode(codeBuffer, codeLang);
                    var langClass = codeLang ? 'language-' + (_escapeHtml(LANG_ALIASES[codeLang] || codeLang)) : '';
                    html += '<pre class="' + langClass + '"><code class="' + langClass + '">' +
                        highlighted + '</code></pre>';
                    inCodeBlock = false;
                    fenceChar = '';
                    fenceLen = 0;
                    codeLang = '';
                    codeBuffer = '';
                } else {
                    // Accumulate code
                    if (codeBuffer) codeBuffer += '\n';
                    codeBuffer += line;
                }
                continue;
            }

            // ── Opening code fence ──
            var fenceMatch = line.match(/^(`{3,}|~{3,})(\w*)\s*$/);
            if (fenceMatch) {
                closeList();
                inCodeBlock = true;
                fenceChar = fenceMatch[1].charAt(0);
                fenceLen = fenceMatch[1].length;
                codeLang = fenceMatch[2] || '';
                codeBuffer = '';
                continue;
            }

            // ── Horizontal rule ──
            if (/^([-*_])\1{2,}\s*$/.test(line)) {
                closeList();
                html += '<hr>';
                continue;
            }

            // ── Headers ──
            var headerMatch = line.match(/^(#{1,6})\s+(.+)/);
            if (headerMatch) {
                closeList();
                var level = headerMatch[1].length;
                html += '<h' + level + '>' + _renderInline(_escapeHtml(headerMatch[2])) + '</h' + level + '>';
                continue;
            }

            // ── Unordered list items ──
            var ulMatch = line.match(/^(\s*)([-*+])\s+(.*)/);
            if (ulMatch) {
                if (!inList || listType !== 'ul') {
                    closeList();
                    html += '<ul>';
                    inList = true;
                    listType = 'ul';
                }
                html += '<li>' + _renderInline(_escapeHtml(ulMatch[3])) + '</li>';
                continue;
            }

            // ── Ordered list items ──
            var olMatch = line.match(/^(\s*)\d+[.)]\s+(.*)/);
            if (olMatch) {
                if (!inList || listType !== 'ol') {
                    closeList();
                    html += '<ol>';
                    inList = true;
                    listType = 'ol';
                }
                html += '<li>' + _renderInline(_escapeHtml(olMatch[2])) + '</li>';
                continue;
            }

            // ── Non-list line: close any open list ──
            closeList();

            // ── Empty line ──
            if (!line.trim()) {
                // Don't stack <br> tags
                if (html && !html.endsWith('<br>') && !html.endsWith('</pre>') && !html.endsWith('</ul>') && !html.endsWith('</ol>')) {
                    html += '<br>';
                }
                continue;
            }

            // ── Regular text paragraph ──
            html += '<p>' + _renderInline(_escapeHtml(line)) + '</p>';
        }

        // Close any open list at end of completed lines
        closeList();

        // ── Handle unclosed code block ──
        if (inCodeBlock) {
            // A final pending line (no trailing newline) that is the closing fence closes the
            // block cleanly; any other pending line joins the still-streaming code buffer.
            var closedAtEnd = pendingLine !== null && isClosingFence(pendingLine);
            if (pendingLine !== null && !closedAtEnd) {
                if (codeBuffer) codeBuffer += '\n';
                codeBuffer += pendingLine;
            }
            pendingLine = null; // consumed
            var tailLangClass = codeLang ? 'language-' + (_escapeHtml(LANG_ALIASES[codeLang] || codeLang)) : '';
            html += '<pre class="' + tailLangClass + (closedAtEnd ? '' : ' ' + STREAMING_CODE_CLASS) + '"><code class="' +
                tailLangClass + '">' + _highlightCode(codeBuffer, codeLang) + '</code></pre>';
            if (closedAtEnd) {
                inCodeBlock = false;
                codeLang = '';
            }
        }

        // ── Handle pending (incomplete) line outside code block ──
        if (pendingLine !== null && pendingLine.length > 0 && !inCodeBlock) {
            // Check if pending line is a header
            var pendingHeaderMatch = pendingLine.match(/^(#{1,6})\s+(.*)/);
            if (pendingHeaderMatch) {
                var pLevel = pendingHeaderMatch[1].length;
                html += '<h' + pLevel + '>' + _renderInline(_escapeHtml(pendingHeaderMatch[2])) + '</h' + pLevel + '>';
            }
            // Check if pending line is a list item
            else if (/^(\s*)([-*+])\s+(.*)/.test(pendingLine)) {
                var pUlMatch = pendingLine.match(/^(\s*)([-*+])\s+(.*)/);
                html += '<ul><li>' + _renderInline(_escapeHtml(pUlMatch[3])) + '</li></ul>';
            }
            else if (/^(\s*)\d+[.)]\s+(.*)/.test(pendingLine)) {
                var pOlMatch = pendingLine.match(/^(\s*)\d+[.)]\s+(.*)/);
                html += '<ol><li>' + _renderInline(_escapeHtml(pOlMatch[2])) + '</li></ol>';
            }
            // Check if it looks like a code fence opening (no content yet)
            else if (/^(`{3,}|~{3,})(\w*)$/.test(pendingLine)) {
                // Opening fence on pending line -- don't render yet, wait for content
                var pendingFence = pendingLine.match(/^(`{3,}|~{3,})(\w*)$/);
                inCodeBlock = true;
                codeLang = pendingFence ? (pendingFence[2] || '') : '';
                // Render an empty streaming code block placeholder
                var placeholderLangClass = codeLang ? 'language-' + (_escapeHtml(LANG_ALIASES[codeLang] || codeLang)) : '';
                html += '<pre class="' + placeholderLangClass + ' ' + STREAMING_CODE_CLASS + '"><code class="' + placeholderLangClass + '"></code></pre>';
            }
            else {
                // Regular inline text
                html += '<span>' + _renderInline(_escapeHtml(pendingLine)) + '</span>';
            }
        }

        return { html: html, inCodeBlock: inCodeBlock, codeLang: codeLang };
    }

    // ─── Instance Factory ─────────────────────────────────────────────

    /**
     * Create a new StreamingMarkdownRenderer instance for a streaming bubble.
     * @param {HTMLElement} containerEl — The .stream-content div
     * @returns {object} Renderer instance
     */
    function create(containerEl, options) {
        if (!containerEl) return null;

        _injectStyles();

        // Sprint 12.7 C5 bugfix (2026-06-04, LA-reported during S2.5-b grok-4
        // live-verify): the streaming wave is the MAIN-CHAT-STREAM "AI is working"
        // indicator and must NEVER render inside a thought bubble. Thought bubbles
        // create their own renderer (for live markdown of the reasoning text) and
        // pass { suppressWave: true } to keep the markdown but drop the wave, so
        // only one wave shows -- in the main stream.
        var _suppressWave = !!(options && options.suppressWave);

        // ── Instance state ──
        var _container = containerEl;
        var _fullBuffer = '';           // All text across all segments
        var _activeBuffer = '';         // Current segment's text
        var _activeSegment = null;      // Current <div class="sr-segment"> element
        var _waveEl = null;             // Sprint 12.7 C5: streaming-wave indicator (replaces sr-cursor)
        var _waveObserver = null;       // 2026-07-20 FIX: keeps the wave structurally last (see _anchorWaveLast)
        var _dirty = false;             // True if new deltas since last render
        var _rafId = null;              // requestAnimationFrame ID
        var _destroyed = false;
        var _finalized = false;
        var _segments = [];             // Array of sealed segment elements

        // ── Create initial segment + streaming wave ──
        _activeSegment = document.createElement('div');
        _activeSegment.className = SEGMENT_CLASS;
        _container.appendChild(_activeSegment);

        // Sprint 12.7 C5: replace blinking cursor with 5-bar wave + cycling word.
        // The hover-tray/kebab "is streaming" detector relies on .chat-rail[data-streaming="true"]
        // (set by C1 buildTurnShell at chat-render.js:48), not on this element.
        if (window.StreamingWave && !_suppressWave) {
            _waveEl = window.StreamingWave.build();
            _container.appendChild(_waveEl);

            // 2026-07-20 FIX (streaming-indicator ordering): the wave is the
            // "AI is working" indicator and must ALWAYS be the last child of the
            // container -- every appended block (text segment, tool card, thought
            // bubble, approval card, web-search card) belongs ABOVE it. The
            // text/tool/thought/web-search handlers cooperate via flush()/resume(),
            // but any insertion path that appends straight into the container
            // WITHOUT that dance (e.g. the approval card at approval.js ->
            // rebuild-approval-card.js container.insertAdjacentHTML('beforeend'))
            // would land AFTER the wave and stay there. Rather than add a
            // "move the indicator" call to each handler (scattered + easy to
            // forget on the next handler added), we re-anchor BY CONSTRUCTION:
            // one MutationObserver on the container re-appends the wave last
            // whenever a childList mutation leaves it non-last. One mechanism,
            // every block type, no per-handler cooperation required.
            if (typeof MutationObserver !== 'undefined') {
                _waveObserver = new MutationObserver(_anchorWaveLast);
                _waveObserver.observe(_container, { childList: true });
            }
        }

        // ── Wave Anchoring ──

        /**
         * Re-append the streaming wave so it is the LAST child of the container.
         * Idempotent: if the wave is already last (or is currently detached by
         * flush()), it does nothing -- so the appendChild it performs, which
         * itself fires the observer again, converges immediately with no loop.
         * This is the single by-construction guarantee that every appended block
         * renders above the "AI is working" indicator, regardless of which
         * handler inserted it.
         */
        function _anchorWaveLast() {
            if (_destroyed || _finalized || !_waveEl) return;
            // Detached (flush() pulled it out ahead of a tool/thought card) --
            // resume() will re-attach it; don't fight that transient state.
            if (_waveEl.parentNode !== _container) return;
            var kids = _container.children;
            if (kids.length && kids[kids.length - 1] === _waveEl) return; // already last
            _container.appendChild(_waveEl);
        }

        // ── Render Loop ──

        function _renderTick() {
            if (_destroyed || _finalized) return;

            if (_dirty) {
                _dirty = false;
                var result = _parseStreamingMarkdown(_activeBuffer);
                if (_activeSegment) {
                    _activeSegment.innerHTML = result.html;
                }
                // Ensure streaming wave stays last child of container
                if (_waveEl && _waveEl.parentNode === _container) {
                    _container.appendChild(_waveEl);
                }
            }

            _rafId = requestAnimationFrame(_renderTick);
        }

        // Start render loop
        _rafId = requestAnimationFrame(_renderTick);

        // ── Public Methods ──

        /**
         * Append a text delta to the buffer. Schedules re-render.
         * @param {string} text — Text chunk from SSE text_delta
         */
        function appendDelta(text) {
            if (_destroyed || _finalized || !text) return;
            _fullBuffer += text;
            _activeBuffer += text;
            _dirty = true;
        }

        /**
         * Flush (seal) the current text segment.
         * Call this BEFORE a tool/thought/approval card is inserted into the container.
         * The current segment is finalized and won't be re-rendered.
         */
        function flush() {
            if (_destroyed || _finalized) return;

            // Final render of active segment
            if (_activeBuffer) {
                var result = _parseStreamingMarkdown(_activeBuffer);
                if (_activeSegment) {
                    _activeSegment.innerHTML = result.html;
                }
            }

            // Seal
            if (_activeSegment) {
                _segments.push(_activeSegment);
            }
            _activeSegment = null;
            _activeBuffer = '';
            _dirty = false;

            // Remove wave temporarily (tool/thought card will be appended next).
            // Keeps the wave element + its word-swap interval alive for resume().
            if (_waveEl && _waveEl.parentNode) {
                _waveEl.parentNode.removeChild(_waveEl);
            }
        }

        /**
         * Resume text rendering after a tool/thought/approval card insertion.
         * Creates a new segment and re-attaches the streaming wave.
         */
        function resume() {
            if (_destroyed || _finalized) return;

            // Create new segment
            _activeSegment = document.createElement('div');
            _activeSegment.className = SEGMENT_CLASS;
            _container.appendChild(_activeSegment);

            // Re-attach streaming wave
            if (_waveEl) {
                _container.appendChild(_waveEl);
            }

            _activeBuffer = '';
            _dirty = false;
        }

        /**
         * Finalize rendering. Called on stream end.
         * Does a final render pass and removes the cursor.
         *
         * @param {string} [reason] - optional cause hint. Pass 'handoff'
         *   from the handoff handler so the cross-slice
         *   hr:regenerationComplete event is SUPPRESSED (the stream is
         *   not actually ending -- a new bubble is about to take over).
         *   Sprint 12.7 HOTFIX-S12.7-C5-alpha (LA-approved 2026-05-21):
         *   addresses Stable-engine mid-stream handoff where Rebuild
         *   early-return at handoff.js:35-42 does not fire and the
         *   downstream finalize() dispatch would prematurely clear the
         *   hover-tray regenerate spinner state.
         */
        function finalize(reason) {
            if (_destroyed || _finalized) return;
            _finalized = true;

            // Cancel rAF
            if (_rafId) {
                cancelAnimationFrame(_rafId);
                _rafId = null;
            }

            // Final render of active segment
            if (_activeBuffer && _activeSegment) {
                var result = _parseStreamingMarkdown(_activeBuffer);
                _activeSegment.innerHTML = result.html;
            }

            // Seal active segment
            if (_activeSegment) {
                _segments.push(_activeSegment);
                _activeSegment = null;
            }

            // Sprint 12.7 C5 cross-slice contract closure (sub-plan line 2539).
            // Notify hover-tray.js:148-152 regenerate listener that the stream is complete
            // so the kebab/tray spinner state clears. Dispatched BEFORE wave teardown so
            // any DOM-introspecting listener observes consistent end-of-stream state.
            // HOTFIX-C5-alpha: suppress when caller is the handoff handler -- the stream
            // continues in the new bubble; the regenerate spinner (if active) belongs to
            // the prior turn and should NOT clear until the handoff target finalizes.
            if (reason !== 'handoff') {
                try {
                    document.dispatchEvent(new CustomEvent('hr:regenerationComplete'));
                } catch (_) { /* CustomEvent ctor unsupported in legacy env -- non-fatal */ }
            }

            // Stop re-anchoring: the wave is about to be torn down.
            if (_waveObserver) {
                _waveObserver.disconnect();
                _waveObserver = null;
            }

            // Destroy streaming wave (removes from DOM + clears word-swap interval)
            if (_waveEl && window.StreamingWave) {
                window.StreamingWave.destroy(_waveEl);
            }
            _waveEl = null;

            // C5 deferred data-streaming removal: the rail flag is the
            // hover-tray / message-actions "still streaming" detector. Leave
            // it on and a finished desktop turn mounts an empty row.
            var turn = _container && _container.closest && _container.closest('.chat-turn');
            var rail = turn && turn.querySelector && turn.querySelector('.chat-rail');
            if (rail && rail.removeAttribute) rail.removeAttribute('data-streaming');
        }

        /**
         * Destroy the renderer instance. Cleans up rAF and references.
         */
        function destroy() {
            if (_destroyed) return;
            _destroyed = true;

            if (_rafId) {
                cancelAnimationFrame(_rafId);
                _rafId = null;
            }

            // Stop re-anchoring (idempotent if finalize ran first).
            if (_waveObserver) {
                _waveObserver.disconnect();
                _waveObserver = null;
            }

            // Destroy streaming wave if still attached (idempotent if finalize ran first)
            if (_waveEl && window.StreamingWave) {
                window.StreamingWave.destroy(_waveEl);
            }
            _waveEl = null;

            _container = null;
            _activeSegment = null;
            _segments = [];
            _fullBuffer = '';
            _activeBuffer = '';
        }

        /**
         * Get the full accumulated raw text (for fallback rendering on finalize).
         * @returns {string}
         */
        function getFullText() {
            return _fullBuffer;
        }

        return {
            appendDelta: appendDelta,
            flush: flush,
            resume: resume,
            finalize: finalize,
            destroy: destroy,
            getFullText: getFullText
        };
    }

    // ─── Static Helpers (exposed for typing indicator) ────────────────

    /**
     * Generate HTML for an animated typing indicator (3 dots).
     * Can be used in bubble templates.
     * @returns {string} HTML string
     */
    function typingDotsHTML() {
        return '<span class="sr-typing-dots">' +
            '<span class="sr-dot"></span>' +
            '<span class="sr-dot"></span>' +
            '<span class="sr-dot"></span>' +
            '</span>';
    }

    // ─── Public API ───────────────────────────────────────────────────

    return {
        create: create,
        typingDotsHTML: typingDotsHTML,

        // Exposed for testing
        _parseStreamingMarkdown: _parseStreamingMarkdown,
        _escapeHtml: _escapeHtml,
        _renderInline: _renderInline,
        _highlightCode: _highlightCode,
        _injectStyles: _injectStyles,
        LANG_ALIASES: LANG_ALIASES
    };
})();
