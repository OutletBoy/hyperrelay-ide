/**
 * Phase 21: Code Block Actions (Apply, Copy)
 * 
 * Transforms every fenced code block in chat from read-only display into an
 * actionable IDE widget with Copy and Apply operations.
 * 
 * Works with both rendering pipelines:
 *   - Legacy: index.html::formatMessageWithCode()
 *   - Module: js/renderer.js::SequentialRenderer.render()
 * 
 * Usage:
 *   - ES Module:  import { CodeActions } from './ui/code-actions.js';
 *   - Global:     window.CodeActions.injectAll(container);
 */

const CodeActions = (() => {
    // ─── Constants ───────────────────────────────────────────────────────
    const ACTION_BAR_CLASS = 'code-action-bar';
    const FEEDBACK_DURATION_MS = 2000;
    const FEEDBACK_ERROR_DURATION_MS = 3000;
    const PRECEDING_TEXT_MAX_CHARS = 300;

    // Language → common file extension mapping (for heuristic matching)
    const LANG_EXT_MAP = {
        javascript: '.js', typescript: '.ts', python: '.py', java: '.java',
        csharp: '.cs', cpp: '.cpp', c: '.c', go: '.go', rust: '.rs',
        ruby: '.rb', php: '.php', swift: '.swift', kotlin: '.kt',
        html: '.html', markup: '.html', css: '.css', scss: '.scss',
        json: '.json', yaml: '.yaml', yml: '.yml', toml: '.toml',
        xml: '.xml', sql: '.sql', bash: '.sh', shell: '.sh',
        powershell: '.ps1', dockerfile: 'Dockerfile', markdown: '.md',
    };

    // ─── CSS Injection (once) ────────────────────────────────────────────
    let _cssInjected = false;

    function _injectCSS() {
        if (_cssInjected) return;
        _cssInjected = true;

        const style = document.createElement('style');
        style.textContent = `
            /* Phase 21: Code Block Action Bar */
            pre.code-actions-ready {
                position: relative;
            }
            .${ACTION_BAR_CLASS} {
                position: absolute;
                top: 6px;
                right: 6px;
                display: flex;
                gap: 4px;
                opacity: 0;
                transition: opacity 0.2s ease;
                z-index: 10;
                pointer-events: none;
            }
            pre.code-actions-ready:hover .${ACTION_BAR_CLASS},
            .${ACTION_BAR_CLASS}:hover {
                opacity: 1;
                pointer-events: auto;
            }
            .code-action-btn {
                padding: 3px 10px;
                border-radius: 4px;
                background: rgba(0, 0, 0, 0.7);
                color: #c8c8c8;
                border: 1px solid rgba(255, 255, 255, 0.12);
                cursor: pointer;
                font-size: 11px;
                font-family: inherit;
                display: inline-flex;
                align-items: center;
                gap: 4px;
                transition: background 0.15s, color 0.15s, border-color 0.15s;
                white-space: nowrap;
                line-height: 1.4;
            }
            .code-action-btn:hover {
                background: rgba(55, 55, 55, 0.95);
                color: #fff;
                border-color: rgba(255, 255, 255, 0.2);
            }
            .code-action-btn:disabled {
                opacity: 0.35;
                cursor: not-allowed;
            }
            .code-action-btn:disabled:hover {
                background: rgba(0, 0, 0, 0.7);
                color: #c8c8c8;
                border-color: rgba(255, 255, 255, 0.12);
            }
            .code-action-btn.feedback-success {
                background: rgba(22, 101, 52, 0.85);
                color: #86efac;
                border-color: rgba(134, 239, 172, 0.3);
            }
            .code-action-btn.feedback-error {
                background: rgba(127, 29, 29, 0.85);
                color: #fca5a5;
                border-color: rgba(252, 165, 165, 0.3);
            }
        `;
        document.head.appendChild(style);
    }

    // ─── File Path Detection ─────────────────────────────────────────────

    /**
     * Extract the preceding text content before a <pre> element.
     * Walks backward through DOM siblings collecting text.
     */
    function _getPrecedingText(preElement) {
        let text = '';
        let node = preElement.previousSibling;
        while (node && text.length < PRECEDING_TEXT_MAX_CHARS) {
            text = (node.textContent || '') + text;
            node = node.previousSibling;
        }
        return text.slice(-PRECEDING_TEXT_MAX_CHARS);
    }

    /**
     * Extract the language from a <pre> element's class list.
     * Returns 'plaintext' if no language class found.
     */
    function _extractLang(preElement) {
        const match = preElement.className.match(/language-(\w+)/);
        return match ? match[1] : 'plaintext';
    }

    /**
     * Extract raw code from a <pre> element.
     * Uses textContent of the <code> child to strip Prism.js spans.
     */
    function _extractRawCode(preElement) {
        const codeEl = preElement.querySelector('code');
        return codeEl ? codeEl.textContent : preElement.textContent;
    }

    /**
     * Detect the target file path for a code block.
     * 
     * Priority:
     *   1. Explicit `// filepath: ...` or `# filepath: ...` comment on first line
     *   2. Preceding text pattern: `src/app.js` or **src/app.js**: within 300 chars
     *   3. Language extension match against active file
     *   4. Active file fallback (from editor tab or state)
     *   5. null if nothing found
     * 
     * @param {HTMLPreElement} preElement
     * @returns {string|null} Detected file path or null
     */
    function detectFilePath(preElement) {
        const rawCode = _extractRawCode(preElement);
        const lang = _extractLang(preElement);

        // Strategy 1: Explicit filepath comment on first line
        const firstLine = rawCode.split('\n')[0] || '';
        const filepathComment = firstLine.match(
            /^(?:\/\/|#|--|\/\*)\s*filepath:\s*(.+?)(?:\s*\*\/)?$/i
        );
        if (filepathComment) {
            return filepathComment[1].trim();
        }

        // Strategy 2: Preceding text patterns
        const preceding = _getPrecedingText(preElement);
        if (preceding) {
            // Pattern: `path/to/file.ext`  (backtick-wrapped)
            const backtickPaths = [...preceding.matchAll(/`([^`]+\.\w{1,10})`/g)];
            if (backtickPaths.length > 0) {
                const candidate = backtickPaths[backtickPaths.length - 1][1];
                if (_looksLikeFilePath(candidate)) return candidate;
            }

            // Pattern: **path/to/file.ext**: or **path/to/file.ext**
            const boldPaths = [...preceding.matchAll(/\*\*([^*]+\.\w{1,10})\*\*:?/g)];
            if (boldPaths.length > 0) {
                const candidate = boldPaths[boldPaths.length - 1][1];
                if (_looksLikeFilePath(candidate)) return candidate;
            }
        }

        // Strategy 3: Active file extension match
        const activeFile = _getActiveFilePath();
        if (activeFile && lang !== 'plaintext') {
            const expectedExt = LANG_EXT_MAP[lang];
            if (expectedExt && activeFile.endsWith(expectedExt)) {
                return activeFile;
            }
        }

        // Strategy 4: Active file fallback (regardless of extension)
        if (activeFile) {
            return activeFile;
        }

        // Strategy 5: No target found
        return null;
    }

    /**
     * Basic heuristic: does this string look like a file path?
     */
    function _looksLikeFilePath(str) {
        if (!str || str.length < 3 || str.length > 260) return false;
        // Must contain a dot (extension) or a slash (directory)
        if (!str.includes('.') && !str.includes('/') && !str.includes('\\')) return false;
        // Reject URLs
        if (/^https?:\/\//i.test(str)) return false;
        // Reject common false positives
        if (/^[0-9.]+$/.test(str)) return false; // version numbers like 1.2.3
        return true;
    }

    /**
     * Get the currently active file path from the editor tab or app state.
     */
    function _getActiveFilePath() {
        // Try editor tab element
        const tabEl = document.getElementById('active-tab-name');
        if (tabEl) {
            const fullPath = tabEl.getAttribute('data-full-path');
            if (fullPath) return fullPath;
        }
        // Try app state
        if (typeof state !== 'undefined' && state && state.activeFile) {
            return state.activeFile;
        }
        if (typeof window.state !== 'undefined' && window.state && window.state.activeFile) {
            return window.state.activeFile;
        }
        return null;
    }

    // ─── Action Handlers ─────────────────────────────────────────────────

    /**
     * Copy raw code to clipboard with visual feedback.
     */
    async function handleCopy(rawCode, buttonEl) {
        try {
            await navigator.clipboard.writeText(rawCode);
            _showFeedback(buttonEl, '<i class="fa-solid fa-check"></i> Copied!', 'success');
        } catch (e) {
            // Fallback for insecure contexts
            try {
                const textarea = document.createElement('textarea');
                textarea.value = rawCode;
                textarea.style.position = 'fixed';
                textarea.style.opacity = '0';
                document.body.appendChild(textarea);
                textarea.select();
                document.execCommand('copy');
                document.body.removeChild(textarea);
                _showFeedback(buttonEl, '<i class="fa-solid fa-check"></i> Copied!', 'success');
            } catch (e2) {
                _showFeedback(buttonEl, 'Copy failed', 'error');
            }
        }
    }

    /**
     * Apply code to a file via the backend endpoint.
     * Phase 29 stub: checks window.STAGING_ENABLED for future staging integration.
     */
    async function handleApply(filepath, content, buttonEl) {
        if (!filepath) return;

        // Phase 29 future-proof: staging integration stub
        if (window.STAGING_ENABLED) {
            console.log('[CodeActions] Staging mode — routing through staging area (Phase 29)');
            // When Phase 29 is implemented, this will route to the staging API
            // For now, fall through to direct write
        }

        const originalHTML = buttonEl.innerHTML;
        buttonEl.innerHTML = '<i class="fa-solid fa-circle-notch fa-spin"></i> Applying...';
        buttonEl.disabled = true;

        try {
            const res = await (window.hrProjectFetch || fetch)('/api/files/apply', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    filepath: filepath,
                    content: content,
                    mode: 'replace'
                })
            });

            const data = await res.json();

            if (res.ok && data.ok) {
                _showFeedback(
                    buttonEl,
                    `<i class="fa-solid fa-check"></i> Applied! (${data.lines_written} lines)`,
                    'success'
                );
            } else {
                _showFeedback(
                    buttonEl,
                    `<i class="fa-solid fa-xmark"></i> ${data.error || 'Apply failed'}`,
                    'error',
                    FEEDBACK_ERROR_DURATION_MS
                );
            }
        } catch (e) {
            _showFeedback(
                buttonEl,
                `<i class="fa-solid fa-xmark"></i> Network error`,
                'error',
                FEEDBACK_ERROR_DURATION_MS
            );
        }
    }

    /**
     * Show temporary feedback on a button, then restore original content.
     */
    function _showFeedback(buttonEl, html, type, duration) {
        duration = duration || FEEDBACK_DURATION_MS;
        const originalHTML = buttonEl.innerHTML;
        const wasDisabled = buttonEl.disabled;
        buttonEl.innerHTML = html;
        buttonEl.disabled = true;
        buttonEl.classList.add(type === 'success' ? 'feedback-success' : 'feedback-error');

        setTimeout(() => {
            buttonEl.innerHTML = originalHTML;
            buttonEl.disabled = wasDisabled;
            buttonEl.classList.remove('feedback-success', 'feedback-error');
        }, duration);
    }

    // ─── DOM Injection ───────────────────────────────────────────────────

    /**
     * Inject an action bar into a single <pre> element.
     * Skips if already injected.
     */
    function injectCodeActions(preElement) {
        // Guard: already injected
        if (preElement.querySelector('.' + ACTION_BAR_CLASS)) return;

        _injectCSS();

        const rawCode = _extractRawCode(preElement);
        const lang = _extractLang(preElement);
        const detectedPath = detectFilePath(preElement);

        // Mark the <pre> for relative positioning
        preElement.classList.add('code-actions-ready');

        // Build action bar
        const bar = document.createElement('div');
        bar.className = ACTION_BAR_CLASS;

        // Copy button
        const copyBtn = document.createElement('button');
        copyBtn.className = 'code-action-btn';
        copyBtn.title = 'Copy code to clipboard';
        copyBtn.innerHTML = '<i class="fa-regular fa-copy"></i> Copy';
        copyBtn.addEventListener('click', (e) => {
            e.stopPropagation();
            handleCopy(rawCode, copyBtn);
        });
        bar.appendChild(copyBtn);

        // Apply button
        const applyBtn = document.createElement('button');
        applyBtn.className = 'code-action-btn';
        if (detectedPath) {
            const shortName = detectedPath.split(/[/\\]/).pop();
            applyBtn.title = `Apply to ${detectedPath}`;
            applyBtn.innerHTML = `<i class="fa-solid fa-file-import"></i> Apply to ${_escapeHtml(shortName)}`;
            applyBtn.addEventListener('click', (e) => {
                e.stopPropagation();
                handleApply(detectedPath, rawCode, applyBtn);
            });
        } else {
            applyBtn.title = 'No target file detected';
            applyBtn.innerHTML = '<i class="fa-solid fa-file-import"></i> Apply';
            applyBtn.disabled = true;
        }
        bar.appendChild(applyBtn);

        preElement.appendChild(bar);
    }

    /**
     * Scan a container for all eligible <pre> elements and inject action bars.
     * 
     * Selector: .ai-msg pre[class*="language-"], .ai-message pre[class*="language-"]
     * This targets assistant-message code blocks only, excluding:
     *   - User message code blocks
     *   - <file> widget code blocks (use Tailwind classes, not language-* classes on <pre>)
     * 
     * @param {HTMLElement} containerEl - The container to scan (e.g., chatContainer)
     */
    function injectAll(containerEl) {
        if (!containerEl) return;

        _injectCSS();

        const selector = [
            '.ai-msg pre[class*="language-"]',
            '.ai-message pre[class*="language-"]'
        ].join(', ');

        const preElements = containerEl.querySelectorAll(selector);
        preElements.forEach(pre => {
            // Skip if already injected
            if (pre.querySelector('.' + ACTION_BAR_CLASS)) return;
            injectCodeActions(pre);
        });
    }

    function _escapeHtml(str) {
        return str
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;');
    }

    // ─── Public API ──────────────────────────────────────────────────────
    return {
        injectAll,
        injectCodeActions,
        detectFilePath,
        handleCopy,
        handleApply,
    };
})();

// Expose as global for both <script> tag and ES module contexts
if (typeof window !== 'undefined') {
    window.CodeActions = CodeActions;
}
