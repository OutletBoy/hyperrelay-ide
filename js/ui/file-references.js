/**
 * HyperRelay Phase 30 — Clickable File References & File Change Cards
 *
 * Makes every file path mentioned in AI chat responses clickable:
 *   - Opens the file in the Monaco editor
 *   - Highlights the file in the explorer sidebar
 *   - Scrolls to a specific line if referenced (e.g. `file.js:42`)
 *
 * Also provides file change cards for tool results showing
 * filename, new/modified badge, and +/- line stats.
 *
 * Public API (exposed on window.FileReferences):
 *   detectFileReferences(htmlString)   — post-render scan & linkify
 *   openFileReference(element)         — click handler for .file-ref links
 *   highlightInExplorer(filepath)      — sidebar glow + scroll
 *   renderFileChangeCard(fileData)     — returns HTML for a change card
 */
(function () {
    'use strict';

    // ─── Constants ───────────────────────────────────────────────────
    var HIGHLIGHT_DURATION_MS = 2000;
    var MAX_DISPLAY_SEGMENTS = 3; // Show last N path segments in truncated display

    // Common file extensions to recognise as valid file paths
    var KNOWN_EXTENSIONS = [
        'js', 'ts', 'jsx', 'tsx', 'py', 'html', 'css', 'scss', 'less',
        'json', 'yaml', 'yml', 'xml', 'md', 'txt', 'csv', 'sql',
        'sh', 'bat', 'ps1', 'rb', 'go', 'rs', 'java', 'c', 'cpp',
        'h', 'hpp', 'cs', 'php', 'swift', 'kt', 'dart', 'vue',
        'svelte', 'toml', 'ini', 'cfg', 'env', 'dockerfile',
        'gitignore', 'lock', 'log', 'map', 'wasm'
    ];

    // Build a Set for O(1) lookups
    var _extSet = {};
    KNOWN_EXTENSIONS.forEach(function (e) { _extSet[e.toLowerCase()] = true; });

    // ─── Helpers ─────────────────────────────────────────────────────

    /**
     * Checks if a string looks like a valid file path reference.
     * Must have a file extension and at least one directory separator OR
     * be a known root-level file (e.g. `README.md`).
     */
    function _isFilePath(str) {
        if (!str || str.length < 3 || str.length > 260) return false;

        // Reject URLs
        if (/^https?:\/\//i.test(str)) return false;
        if (/^ftp:\/\//i.test(str)) return false;
        if (/^mailto:/i.test(str)) return false;

        // Reject pure version strings (1.2.3)
        if (/^\d+(\.\d+)+$/.test(str)) return false;

        // Reject npm package-style names without separators (e.g. "lodash.merge")
        // Unless it has a directory separator
        if (str.indexOf('/') === -1 && str.indexOf('\\') === -1) {
            // Single-segment: must have a known extension
            var dotIdx = str.lastIndexOf('.');
            if (dotIdx <= 0) return false;
            var ext = str.substring(dotIdx + 1).toLowerCase();
            if (!_extSet[ext]) return false;
            // Reject if it looks like a method call (has parens)
            if (/\(/.test(str)) return false;
            return true;
        }

        // Multi-segment: must have a file extension on the last segment
        var segments = str.replace(/\\/g, '/').split('/');
        var lastSeg = segments[segments.length - 1];
        if (!lastSeg) return false;
        var dotPos = lastSeg.lastIndexOf('.');
        if (dotPos <= 0) return false;
        var fileExt = lastSeg.substring(dotPos + 1).toLowerCase();

        // Accept known extensions, or if it has a separator and looks path-like
        return !!_extSet[fileExt];
    }

    /**
     * Extracts optional line number from a path reference.
     * e.g. "src/app.js:42" → { path: "src/app.js", line: 42 }
     *       "src/app.js"    → { path: "src/app.js", line: null }
     */
    function _parsePathAndLine(raw) {
        // clickopen: also "a.js:12-20" (a range), "a.js:12:5" (line:column)
        // and "a.js#L12" / "a.js#L12-L20" (the link form code hosts use).
        var match = raw.match(/^(.+?)(?::(\d+)(?:-(\d+))?(?::\d+)?|#L(\d+)(?:-L?(\d+))?)$/);
        if (match) {
            var line = parseInt(match[2] || match[4], 10);
            var end = parseInt(match[3] || match[5] || '', 10);
            return { path: match[1], line: line, lineEnd: end >= line ? end : null };
        }
        return { path: raw, line: null, lineEnd: null };
    }

    /**
     * Normalises a file path to forward-slash relative format.
     */
    function _normalizePath(fp) {
        if (!fp) return '';
        var s = fp.replace(/\\/g, '/');
        // Strip leading ./
        s = s.replace(/^\.\//, '');
        return s;
    }

    /**
     * Truncates a long path to the last N segments for display.
     * Returns the full path if short enough.
     */
    function _truncateDisplay(filepath) {
        var normalized = _normalizePath(filepath);
        var segments = normalized.split('/');
        if (segments.length <= MAX_DISPLAY_SEGMENTS) return normalized;
        return '…/' + segments.slice(-MAX_DISPLAY_SEGMENTS).join('/');
    }

    /**
     * Checks if a file path exists in the project file list.
     * Uses window.projectFiles (populated by loadProjectFiles in index.html).
     * Also checks StagingManager for files that are staged but not yet on disk.
     */
    function _fileExistsInProject(filepath) {
        var normalized = _normalizePath(filepath);
        var projectFiles = window.projectFiles || [];
        if (!projectFiles.length) return null; // Unknown — don't dim

        for (var i = 0; i < projectFiles.length; i++) {
            var pf = _normalizePath(projectFiles[i]);
            if (pf === normalized || pf.endsWith('/' + normalized) || normalized.endsWith('/' + pf)) {
                return true;
            }
        }

        // Phase 30 Fix: Also check staged files (created by AI but not yet accepted to disk)
        if (window.StagingManager && typeof window.StagingManager.getPendingFiles === 'function') {
            var pending = window.StagingManager.getPendingFiles();
            for (var j = 0; j < pending.length; j++) {
                var pf2 = _normalizePath(pending[j]);
                if (pf2 === normalized || pf2.endsWith('/' + normalized) || normalized.endsWith('/' + pf2)) {
                    return true;
                }
            }
        }

        return false;
    }

    /**
     * HTML-escapes a string for safe attribute insertion.
     */
    function _escAttr(str) {
        return str.replace(/&/g, '&amp;').replace(/"/g, '&quot;')
                  .replace(/'/g, '&#39;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
    }

    /**
     * HTML-escapes a string for safe text insertion.
     */
    function _escHtml(str) {
        return str.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
    }

    /**
     * Returns a Font Awesome icon class for a file extension.
     */
    function _getFileIcon(filepath) {
        var ext = filepath.split('.').pop().toLowerCase();
        var icons = {
            'py': 'fa-brands fa-python',
            'js': 'fa-brands fa-js',
            'ts': 'fa-brands fa-js',
            'jsx': 'fa-brands fa-react',
            'tsx': 'fa-brands fa-react',
            'html': 'fa-brands fa-html5',
            'css': 'fa-brands fa-css3-alt',
            'json': 'fa-solid fa-brackets-curly',
            'md': 'fa-solid fa-file-lines',
            'yaml': 'fa-solid fa-file-code',
            'yml': 'fa-solid fa-file-code',
            'sh': 'fa-solid fa-terminal',
            'bat': 'fa-solid fa-terminal'
        };
        return icons[ext] || 'fa-solid fa-file-code';
    }

    // ─── Core: detectFileReferences ──────────────────────────────────

    /**
     * Scans rendered HTML for backticked file path references and wraps
     * them in clickable <a class="file-ref"> elements.
     *
     * Uses a DOM-based approach: parses the HTML into a temporary container,
     * walks all <code> elements (markdown renders backticked text as <code>),
     * checks if their text content looks like a file path, and wraps them.
     *
     * CRITICAL: Skips <code> elements that are INSIDE <pre> blocks
     * (fenced code blocks) to avoid false positives.
     *
     * @param {string} htmlString — Rendered HTML after markdown processing
     * @returns {string} — HTML with file paths wrapped in clickable links
     */
    function detectFileReferences(htmlString) {
        if (!htmlString) return htmlString;

        // Parse into an inert DOM container via DOMParser.
        // Using DOMParser instead of div.innerHTML avoids triggering browser
        // Feature Policy warnings from iframes embedded in the AI's HTML.
        var _doc = new DOMParser().parseFromString(htmlString, 'text/html');
        var container = _doc.body;

        // Find all <code> elements (markdown renders `backticked text` as <code>)
        var codeElements = container.querySelectorAll('code');

        for (var i = 0; i < codeElements.length; i++) {
            var codeEl = codeElements[i];

            // CRITICAL: Skip <code> inside <pre> (fenced code blocks)
            if (_isInsidePreBlock(codeEl)) continue;

            // Skip if already wrapped in a file-ref link
            if (codeEl.parentElement && codeEl.parentElement.classList.contains('file-ref')) continue;

            // Skip if inside an existing link
            if (codeEl.closest('a')) continue;

            var rawText = codeEl.textContent.trim();
            if (!rawText) continue;

            // Parse line number suffix
            var parsed = _parsePathAndLine(rawText);

            // Check if this looks like a file path
            if (!_isFilePath(parsed.path)) continue;

            // Build the file reference link
            var normalized = _normalizePath(parsed.path);
            var exists = _fileExistsInProject(normalized);
            var dimClass = (exists === false) ? ' file-ref-dimmed' : '';
            var tooltip = (exists === false)
                ? 'File not found: ' + _escAttr(normalized)
                : 'Open ' + _escAttr(normalized);

            var displayText = _truncateDisplay(parsed.path);
            var lineAttr = (parsed.line ? ' data-line="' + parsed.line + '"' : '')
                + (parsed.lineEnd ? ' data-line-end="' + parsed.lineEnd + '"' : '');
            var lineDisplay = parsed.line ? '<span class="file-ref-line">:' + parsed.line
                + (parsed.lineEnd ? '-' + parsed.lineEnd : '') + '</span>' : '';
            var iconClass = _getFileIcon(parsed.path);

            var linkHtml =
                '<a class="file-ref' + dimClass + '" href="#"' +
                ' data-filepath="' + _escAttr(normalized) + '"' +
                lineAttr +
                ' onclick="FileReferences.openFileReference(this); return false;"' +
                ' title="' + tooltip + '">' +
                '<i class="' + iconClass + ' file-ref-icon"></i>' +
                '<span class="file-ref-path">' + _escHtml(displayText) + '</span>' +
                lineDisplay +
                '</a>';

            // Replace the <code> element with the link
            var wrapper = document.createElement('span');
            wrapper.innerHTML = linkHtml;
            codeEl.parentNode.replaceChild(wrapper.firstChild, codeEl);
        }

        _linkPlainText(_doc, container);
        return container.innerHTML;
    }

    // clickopen (T9): a file name WITH a line number in plain prose
    // ("see editor-pane.js:480") is a link too. The line number is required
    // here -- a bare name in prose is too often not meant as a file -- and
    // the name must end in a known extension. Code blocks, inline code and
    // existing links are left alone; a URL never matches (the character
    // before the path must be a space or an opening mark).
    var PLAIN_REF = /(^|[\s(\[{"',;])((?:[A-Za-z]:[\\/])?(?:[\w.\-]+[\\/])*[\w\-][\w.\-]*\.[A-Za-z0-9]+):(\d+)(?:-(\d+))?(?=$|[\s)\]}"',;.:!?])/g;

    function _linkPlainText(doc, container) {
        var walker = doc.createTreeWalker(container, 4 /* NodeFilter.SHOW_TEXT */);
        var nodes = [];
        while (walker.nextNode()) {
            var parent = walker.currentNode.parentElement;
            if (parent && parent.closest('pre, code, a, script, style, button')) continue;
            if (/\.[A-Za-z0-9]+:\d/.test(walker.currentNode.nodeValue)) nodes.push(walker.currentNode);
        }
        nodes.forEach(function (node) { _linkOneTextNode(doc, node); });
    }

    function _linkOneTextNode(doc, node) {
        var text = node.nodeValue;
        var frag = doc.createDocumentFragment();
        var last = 0;
        var found = false;
        var m;
        PLAIN_REF.lastIndex = 0;
        while ((m = PLAIN_REF.exec(text)) !== null) {
            if (!_isFilePath(m[2])) continue;
            var start = m.index + m[1].length;
            frag.appendChild(doc.createTextNode(text.slice(last, start)));
            var line = parseInt(m[3], 10);
            var end = m[4] ? parseInt(m[4], 10) : null;
            frag.appendChild(_plainLink(doc, _normalizePath(m[2]), line, end >= line ? end : null,
                text.slice(start, m.index + m[0].length)));
            last = m.index + m[0].length;
            found = true;
        }
        if (!found) return;
        frag.appendChild(doc.createTextNode(text.slice(last)));
        node.parentNode.replaceChild(frag, node);
    }

    function _plainLink(doc, filepath, line, lineEnd, shown) {
        var a = doc.createElement('a');
        var exists = _fileExistsInProject(filepath);
        a.className = 'file-ref file-ref-plain' + (exists === false ? ' file-ref-dimmed' : '');
        a.setAttribute('href', '#');
        a.setAttribute('data-filepath', filepath);
        a.setAttribute('data-line', String(line));
        if (lineEnd) a.setAttribute('data-line-end', String(lineEnd));
        a.setAttribute('onclick', 'FileReferences.openFileReference(this); return false;');
        a.setAttribute('title', (exists === false ? 'File not found: ' : 'Open ') + filepath + ' at line ' + line);
        a.textContent = shown;
        return a;
    }

    /**
     * Checks if an element is inside a <pre> block (fenced code block).
     */
    function _isInsidePreBlock(el) {
        var parent = el.parentElement;
        while (parent) {
            if (parent.tagName === 'PRE') return true;
            parent = parent.parentElement;
        }
        return false;
    }

    // ─── Core: openFileReference ─────────────────────────────────────

    /**
     * Click handler for .file-ref links.
     * Opens the file in the editor and highlights it in the explorer.
     *
     * @param {HTMLElement} element — The clicked <a class="file-ref"> element
     */
    function openFileReference(element) {
        if (!element) return;

        var filepath = element.getAttribute('data-filepath');
        var lineStr = element.getAttribute('data-line');
        var line = lineStr ? parseInt(lineStr, 10) : null;

        if (!filepath) return;

        // Phase 30 Fix: Don't hard-block dimmed files. The file may have been
        // created after the initial projectFiles load (e.g. staged by AI tool).
        // Attempt to open regardless — openFileInEditor handles 404 gracefully.
        var isDimmed = element.classList.contains('file-ref-dimmed');

        // clickopen: the shared opener finds a bare name in the project,
        // highlights the line (or range), selects the file in the explorer,
        // and says plainly when the file is gone or outside the project.
        if (window.OpenFileAt && typeof window.OpenFileAt.openAt === 'function') {
            var endStr = element.getAttribute('data-line-end');
            var lineEnd = endStr ? parseInt(endStr, 10) : null;
            window.OpenFileAt.openAt({ path: filepath, startLine: line, endLine: lineEnd || line })
                .then(function (result) {
                    if (result && result.ok && isDimmed) {
                        element.classList.remove('file-ref-dimmed');
                        element.title = result.path || filepath;
                    }
                });
            return;
        }

        console.log('[Phase 30] Opening file reference:', filepath, line ? '(line ' + line + ')' : '', isDimmed ? '(was dimmed)' : '');

        // 1. Open in editor (global function from index.html)
        // openFileInEditor returns true on success, false on failure (never rejects)
        if (typeof openFileInEditor === 'function') {
            openFileInEditor(filepath).then(function (success) {
                if (!success) {
                    // File couldn't be opened (not on disk, not staged)
                    if (typeof showToast === 'function') {
                        showToast('File not found: ' + filepath, 'warning');
                    }
                    return;
                }
                // Opened successfully — if it was dimmed, undim it now
                if (isDimmed) {
                    element.classList.remove('file-ref-dimmed');
                    element.title = filepath;
                }
                // 2. Scroll to line if specified
                if (line && window.editorInstance) {
                    try {
                        window.editorInstance.revealLineInCenter(line);
                        window.editorInstance.setPosition({ lineNumber: line, column: 1 });
                    } catch (e) {
                        console.warn('[Phase 30] Failed to scroll to line:', e);
                    }
                }
            });
        }

        // 3. Highlight in explorer sidebar
        highlightInExplorer(filepath);
    }

    // ─── Core: highlightInExplorer ───────────────────────────────────

    /**
     * Highlights a file in the explorer sidebar:
     *   1. Finds the matching [data-path] element
     *   2. Expands all parent folder containers
     *   3. Scrolls the element into view
     *   4. Adds a temporary glow animation (2s)
     *
     * @param {string} filepath — The file path to highlight
     */
    function highlightInExplorer(filepath) {
        if (!filepath) return;

        var normalized = _normalizePath(filepath);
        var fileTree = document.getElementById('file-tree');
        if (!fileTree) return;

        // Find the file element by data-path
        var fileEl = fileTree.querySelector('[data-path="' + CSS.escape(normalized) + '"]');

        // Fallback: try basename matching if full path doesn't match
        if (!fileEl) {
            var basename = normalized.split('/').pop();
            var allEntries = fileTree.querySelectorAll('[data-path]');
            for (var i = 0; i < allEntries.length; i++) {
                var entryPath = allEntries[i].getAttribute('data-path');
                if (entryPath && entryPath.split('/').pop() === basename) {
                    fileEl = allEntries[i];
                    break;
                }
            }
        }

        if (!fileEl) {
            console.log('[Phase 30] File not found in explorer tree:', normalized);
            return;
        }

        // Expand all parent folder containers up the DOM tree
        var parent = fileEl.parentElement;
        while (parent && parent !== fileTree) {
            if (parent.id && parent.id.startsWith('folder-') && parent.classList.contains('hidden')) {
                parent.classList.remove('hidden');
                // Rotate the folder arrow to open state
                var prevSibling = parent.previousElementSibling;
                if (prevSibling) {
                    var arrow = prevSibling.querySelector('.folder-arrow');
                    if (arrow) {
                        arrow.style.transform = 'rotate(90deg)';
                    }
                }
            }
            parent = parent.parentElement;
        }

        // Remove any existing highlight
        var oldHighlight = fileTree.querySelector('.file-explorer-highlight');
        if (oldHighlight) {
            oldHighlight.classList.remove('file-explorer-highlight');
        }

        // Add highlight class and scroll into view
        fileEl.classList.add('file-explorer-highlight');
        fileEl.scrollIntoView({ behavior: 'smooth', block: 'center' });

        // Remove highlight after duration
        setTimeout(function () {
            fileEl.classList.remove('file-explorer-highlight');
        }, HIGHLIGHT_DURATION_MS);
    }

    // ─── Core: renderFileChangeCard ──────────────────────────────────

    /**
     * Renders a file change card for tool results.
     *
     * @param {Object} fileData — File change information
     * @param {string} fileData.filepath    — The file path
     * @param {string} fileData.changeType  — "create" | "modify" | "delete"
     * @param {Object} fileData.stats       — { additions: N, deletions: N }
     * @param {string} [fileData.preview]   — Optional code preview snippet
     * @param {string} [fileData.language]   — Optional language for syntax highlighting
     * @returns {string} — HTML string for the change card
     */
    function renderFileChangeCard(fileData) {
        if (!fileData || !fileData.filepath) return '';

        var filepath = _normalizePath(fileData.filepath);
        var filename = filepath.split('/').pop();
        var changeType = fileData.changeType || 'modify';
        var stats = fileData.stats || {};
        var additions = stats.additions || 0;
        var deletions = stats.deletions || 0;
        var preview = fileData.preview || '';
        var language = fileData.language || _guessLanguage(filepath);

        // Badge
        var badgeClass, badgeText, headerIcon;
        switch (changeType) {
            case 'create':
                badgeClass = 'badge-new';
                badgeText = 'new';
                headerIcon = 'fa-solid fa-file-circle-plus text-green-400';
                break;
            case 'delete':
                badgeClass = 'badge-deleted';
                badgeText = 'deleted';
                headerIcon = 'fa-solid fa-file-circle-minus text-red-400';
                break;
            default:
                badgeClass = 'badge-modified';
                badgeText = 'modified';
                headerIcon = 'fa-solid fa-file-pen text-blue-400';
        }

        // Stats display
        var statsHtml = '';
        if (additions > 0) {
            statsHtml += '<span class="file-change-stat text-green-400">+' + additions + '</span>';
        }
        if (deletions > 0) {
            statsHtml += '<span class="file-change-stat text-red-400">-' + deletions + '</span>';
        }

        // Preview section (collapsible)
        var previewHtml = '';
        if (preview) {
            var safePreview = _escHtml(preview);
            previewHtml =
                '<div class="file-change-preview">' +
                '<pre class="language-' + _escAttr(language) + '"><code>' + safePreview + '</code></pre>' +
                '</div>';
        }

        return (
            '<div class="file-change-card" data-filepath="' + _escAttr(filepath) + '">' +
            '<div class="file-change-header" onclick="FileReferences.openFileReference(this)" ' +
            'data-filepath="' + _escAttr(filepath) + '" title="Open ' + _escAttr(filepath) + '">' +
            '<i class="' + headerIcon + '"></i>' +
            '<span class="file-change-name">' + _escHtml(filename) + '</span>' +
            '<span class="file-change-badge ' + badgeClass + '">' + badgeText + '</span>' +
            statsHtml +
            '</div>' +
            previewHtml +
            '</div>'
        );
    }

    /**
     * Guesses a highlight.js language from a file extension.
     */
    function _guessLanguage(filepath) {
        var ext = filepath.split('.').pop().toLowerCase();
        var map = {
            'py': 'python', 'js': 'javascript', 'ts': 'typescript',
            'jsx': 'javascript', 'tsx': 'typescript', 'html': 'markup',
            'css': 'css', 'json': 'json', 'md': 'markdown',
            'yaml': 'yaml', 'yml': 'yaml', 'sh': 'bash',
            'bat': 'batch', 'sql': 'sql', 'xml': 'xml',
            'rb': 'ruby', 'go': 'go', 'rs': 'rust',
            'java': 'java', 'c': 'c', 'cpp': 'cpp',
            'cs': 'csharp', 'php': 'php', 'swift': 'swift'
        };
        return map[ext] || 'plaintext';
    }

    // ─── Public API ──────────────────────────────────────────────────

    window.FileReferences = {
        detectFileReferences: detectFileReferences,
        openFileReference: openFileReference,
        highlightInExplorer: highlightInExplorer,
        renderFileChangeCard: renderFileChangeCard
    };

    console.log('📎 [Phase 30] FileReferences module initialized');
})();
