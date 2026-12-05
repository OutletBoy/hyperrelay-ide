/**
 * Phase 22: Inline File Diff Viewer
 * 
 * Renders Windsurf-grade inline diff widgets for file modifications.
 * Shows green/red color-coded changes with dual line numbers,
 * +/- stats, and Accept/Reject actions.
 * 
 * Works with both rendering pipelines:
 *   - Streaming: app.js onToolResult callback
 *   - History:   renderer.js SequentialRenderer tool_result branch
 * 
 * Usage:
 *   window.DiffViewer.renderDiffWidget(diffData, toolId, messageId)
 *   window.DiffViewer.bindDiffActions(container)
 */

const DiffViewer = (() => {
    // ─── Constants ───────────────────────────────────────────────────────
    const COLLAPSE_THRESHOLD = 30;   // Total diff lines before auto-collapse
    const COLLAPSED_VISIBLE = 15;    // Lines shown when collapsed
    const LINE_NUM_WIDTH = 4;        // Minimum width for line number columns

    // ─── CSS Injection (once) ────────────────────────────────────────────
    let _cssInjected = false;

    function _injectCSS() {
        if (_cssInjected) return;
        _cssInjected = true;

        const style = document.createElement('style');
        style.textContent = `
            /* Phase 22: Inline Diff Viewer */
            .diff-widget {
                margin: 8px 0;
                border: 1px solid rgba(255, 255, 255, 0.08);
                border-radius: 8px;
                overflow: hidden;
                background: #0d1117;
                font-family: 'Cascadia Code', 'Fira Code', 'JetBrains Mono', 'Consolas', monospace;
                font-size: 12px;
                line-height: 1.5;
            }
            .diff-widget.diff-accepted {
                border-color: rgba(63, 185, 80, 0.3);
            }
            .diff-widget.diff-reverted {
                border-color: rgba(210, 153, 34, 0.3);
                opacity: 0.7;
            }

            /* Header */
            .diff-header {
                display: flex;
                align-items: center;
                justify-content: space-between;
                padding: 6px 12px;
                background: rgba(255, 255, 255, 0.04);
                border-bottom: 1px solid rgba(255, 255, 255, 0.06);
                gap: 8px;
            }
            .diff-header-left {
                display: flex;
                align-items: center;
                gap: 8px;
                min-width: 0;
                flex: 1;
            }
            .diff-filepath {
                color: #e6edf3;
                font-size: 12px;
                font-weight: 500;
                white-space: nowrap;
                overflow: hidden;
                text-overflow: ellipsis;
                cursor: pointer;
                transition: color 0.15s ease;
            }
            .diff-filepath:hover {
                color: #58a6ff;
                text-decoration: underline;
            }
            .diff-header-left {
                cursor: pointer;
            }
            .diff-badge {
                font-size: 10px;
                padding: 1px 6px;
                border-radius: 4px;
                font-weight: 600;
                white-space: nowrap;
                flex-shrink: 0;
            }
            .diff-badge-create {
                background: rgba(56, 139, 253, 0.15);
                color: #58a6ff;
            }
            .diff-badge-modify {
                background: rgba(210, 153, 34, 0.15);
                color: #d29922;
            }
            .diff-badge-delete {
                background: rgba(248, 81, 73, 0.15);
                color: #f85149;
            }
            .diff-badge-binary {
                background: rgba(139, 148, 158, 0.15);
                color: #8b949e;
            }
            .diff-stats {
                font-size: 11px;
                white-space: nowrap;
                flex-shrink: 0;
            }
            .diff-stats-add {
                color: #3fb950;
            }
            .diff-stats-del {
                color: #f85149;
                margin-left: 4px;
            }

            /* Action buttons */
            .diff-actions {
                display: flex;
                gap: 4px;
                flex-shrink: 0;
            }
            .diff-action-btn {
                font-size: 11px;
                padding: 2px 8px;
                border-radius: 4px;
                border: 1px solid rgba(255, 255, 255, 0.1);
                background: transparent;
                cursor: pointer;
                transition: all 0.15s ease;
                font-family: inherit;
            }
            .diff-accept-btn {
                color: #3fb950;
            }
            .diff-accept-btn:hover {
                background: rgba(63, 185, 80, 0.15);
                border-color: rgba(63, 185, 80, 0.3);
            }
            .diff-reject-btn {
                color: #d29922;
            }
            .diff-reject-btn:hover {
                background: rgba(210, 153, 34, 0.15);
                border-color: rgba(210, 153, 34, 0.3);
            }
            .diff-action-btn:disabled {
                opacity: 0.4;
                cursor: default;
                pointer-events: none;
            }
            .diff-action-btn.diff-btn-done {
                border-color: rgba(63, 185, 80, 0.3);
                color: #3fb950;
            }
            .diff-action-btn.diff-btn-reverted {
                border-color: rgba(210, 153, 34, 0.3);
                color: #d29922;
            }

            /* Diff body */
            .diff-body {
                overflow-x: auto;
                max-height: 600px;
                overflow-y: auto;
            }
            .diff-hunk {
                border-bottom: 1px solid rgba(255, 255, 255, 0.04);
            }
            .diff-hunk:last-child {
                border-bottom: none;
            }
            .diff-hunk-header {
                padding: 2px 12px;
                background: rgba(56, 139, 253, 0.08);
                color: rgba(139, 148, 158, 0.8);
                font-size: 11px;
            }

            /* Diff lines */
            .diff-line {
                display: flex;
                min-height: 20px;
            }
            .diff-line-num {
                width: 40px;
                min-width: 40px;
                text-align: right;
                padding: 0 8px 0 0;
                color: rgba(139, 148, 158, 0.5);
                user-select: none;
                -webkit-user-select: none;
                flex-shrink: 0;
                font-size: 11px;
            }
            .diff-line-marker {
                width: 16px;
                min-width: 16px;
                text-align: center;
                flex-shrink: 0;
                user-select: none;
                -webkit-user-select: none;
                font-size: 11px;
            }
            .diff-line-content {
                flex: 1;
                padding-right: 12px;
                white-space: pre;
                min-width: 0;
            }

            /* Line colors */
            .diff-line-add {
                background: rgba(46, 160, 67, 0.12);
            }
            .diff-line-add .diff-line-marker {
                color: #3fb950;
            }
            .diff-line-add .diff-line-content {
                color: #aff5b4;
            }
            .diff-line-del {
                background: rgba(248, 81, 73, 0.12);
            }
            .diff-line-del .diff-line-marker {
                color: #f85149;
            }
            .diff-line-del .diff-line-content {
                color: #ffa198;
            }
            .diff-line-ctx {
                background: transparent;
            }
            .diff-line-ctx .diff-line-marker {
                color: transparent;
            }
            .diff-line-ctx .diff-line-content {
                color: #8b949e;
            }

            /* Expander */
            .diff-expander {
                padding: 4px 12px;
                text-align: center;
                color: #58a6ff;
                font-size: 11px;
                cursor: pointer;
                background: rgba(56, 139, 253, 0.06);
                border-top: 1px solid rgba(255, 255, 255, 0.04);
                user-select: none;
                -webkit-user-select: none;
            }
            .diff-expander:hover {
                background: rgba(56, 139, 253, 0.12);
            }

            /* Truncation / binary notice */
            .diff-notice {
                padding: 8px 12px;
                text-align: center;
                color: #8b949e;
                font-size: 11px;
                font-style: italic;
            }

            /* Status overlay after action */
            .diff-status-overlay {
                padding: 4px 12px;
                font-size: 11px;
                text-align: center;
            }
            .diff-status-accepted {
                background: rgba(63, 185, 80, 0.08);
                color: #3fb950;
            }
            .diff-status-reverted {
                background: rgba(210, 153, 34, 0.08);
                color: #d29922;
            }
        `;
        document.head.appendChild(style);
    }

    // ─── Helpers ──────────────────────────────────────────────────────────

    function _escapeHtml(str) {
        if (!str) return '';
        return str
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;');
    }

    function _padNum(n, width) {
        if (n === null || n === undefined || n === '') return ' '.repeat(width);
        const s = String(n);
        return s.length >= width ? s : ' '.repeat(width - s.length) + s;
    }

    function _getFilename(filepath) {
        if (!filepath) return '';
        return filepath.replace(/\\/g, '/').split('/').pop() || filepath;
    }

    // ─── Core Rendering ──────────────────────────────────────────────────

    /**
     * Render a single diff line with dual line numbers.
     */
    function _renderLine(line, oldLineNum, newLineNum) {
        if (!line && line !== '') return '';

        let type = 'ctx';
        let marker = ' ';
        let content = line;

        if (line.startsWith('+')) {
            type = 'add';
            marker = '+';
            content = line.substring(1);
        } else if (line.startsWith('-')) {
            type = 'del';
            marker = '−';
            content = line.substring(1);
        } else if (line.startsWith(' ')) {
            content = line.substring(1);
        }

        const oldNum = type === 'add' ? '' : (oldLineNum || '');
        const newNum = type === 'del' ? '' : (newLineNum || '');

        return `<div class="diff-line diff-line-${type}">` +
            `<span class="diff-line-num">${_escapeHtml(String(oldNum))}</span>` +
            `<span class="diff-line-num">${_escapeHtml(String(newNum))}</span>` +
            `<span class="diff-line-marker">${marker}</span>` +
            `<span class="diff-line-content">${_escapeHtml(content)}</span>` +
            `</div>`;
    }

    /**
     * Render a single hunk with line tracking.
     */
    function _renderHunk(hunk, hunkIndex, shouldCollapse) {
        if (!hunk || !hunk.lines) return '';

        const lines = hunk.lines;
        const totalLines = lines.length;

        // Hunk header
        const hunkHeader = `@@ -${hunk.old_start},${hunk.old_lines} +${hunk.new_start},${hunk.new_lines} @@`;

        let html = `<div class="diff-hunk" data-hunk-index="${hunkIndex}">`;
        html += `<div class="diff-hunk-header">${_escapeHtml(hunkHeader)}</div>`;

        // Track line numbers
        let oldLine = hunk.old_start;
        let newLine = hunk.new_start;

        const visibleCount = shouldCollapse ? COLLAPSED_VISIBLE : totalLines;
        const hasHidden = shouldCollapse && totalLines > COLLAPSED_VISIBLE;

        for (let i = 0; i < totalLines; i++) {
            const line = lines[i];
            const isHidden = hasHidden && i >= visibleCount;
            const style = isHidden ? ' style="display:none" data-collapsed="true"' : '';

            let currentOld = null;
            let currentNew = null;

            if (line.startsWith('+')) {
                currentNew = newLine++;
            } else if (line.startsWith('-')) {
                currentOld = oldLine++;
            } else {
                currentOld = oldLine++;
                currentNew = newLine++;
            }

            html += `<div${style}>` + _renderLine(line, currentOld, currentNew) + `</div>`;
        }

        if (hasHidden) {
            const hiddenCount = totalLines - visibleCount;
            html += `<div class="diff-expander" onclick="DiffViewer._expandHunk(this, ${hunkIndex})">` +
                `<i class="fa-solid fa-chevron-down"></i> Show ${hiddenCount} more line${hiddenCount > 1 ? 's' : ''}` +
                `</div>`;
        }

        html += `</div>`;
        return html;
    }

    /**
     * Render the complete diff widget.
     * 
     * @param {Object} diffData - FileDiffData from server
     * @param {string} toolId - Tool call ID for DOM matching
     * @param {string} messageId - Message ID for revert API
     * @returns {string} HTML string
     */
    function renderDiffWidget(diffData, toolId, messageId, options) {
        _injectCSS();

        if (!diffData) return '';

        // Phase 29: Staging-aware options
        var isStaged = (options && options.staged) || false;
        var stagingSessionId = (options && options.sessionId) || '';
        var stagingFilepath = (options && options.filepath) || diffData.filepath || '';
        var stagingCallId = (options && options.callId) || '';

        const filepath = diffData.filepath || 'unknown';
        const diffType = diffData.diff_type || 'modify';
        const hunks = diffData.hunks || [];
        const stats = diffData.stats || { additions: 0, deletions: 0 };
        const isBinary = diffData.is_binary || false;
        const truncated = diffData.truncated || false;
        const filename = _getFilename(filepath);

        // Widget ID for DOM targeting
        const widgetId = `diff-${toolId || 'unknown'}`;

        // Badge
        let badgeClass = 'diff-badge-modify';
        let badgeText = 'Modified';
        if (diffType === 'create') {
            badgeClass = 'diff-badge-create';
            badgeText = 'New File';
        } else if (diffType === 'delete') {
            badgeClass = 'diff-badge-delete';
            badgeText = 'Deleted';
        }
        if (isBinary) {
            badgeClass = 'diff-badge-binary';
            badgeText = 'Binary';
        }

        // Stats display
        let statsHtml = '';
        if (!isBinary && (stats.additions > 0 || stats.deletions > 0)) {
            statsHtml = `<span class="diff-stats">`;
            if (stats.additions > 0) {
                statsHtml += `<span class="diff-stats-add">+${stats.additions}</span>`;
            }
            if (stats.deletions > 0) {
                statsHtml += `<span class="diff-stats-del">-${stats.deletions}</span>`;
            }
            statsHtml += `</span>`;
        }

        // Revert-critical identifiers from backend diff payload
        const resolvedPath = diffData.resolved_path || filepath;
        const checkpointMsgId = diffData.checkpoint_message_id || diffData.checkpoint_msg_id || '';

        // Action buttons — Phase 29: different labels/behavior for staged vs applied
        var actionsHtml;
        if (isStaged) {
            actionsHtml = `<div class="diff-actions">` +
                `<button class="diff-action-btn diff-accept-btn diff-staged-btn" ` +
                `data-widget-id="${widgetId}" ` +
                `data-staged="true" ` +
                `data-session-id="${_escapeHtml(stagingSessionId)}" ` +
                `data-staging-filepath="${_escapeHtml(stagingFilepath)}" ` +
                `data-call-id="${_escapeHtml(stagingCallId)}" ` +
                `data-change-type="${_escapeHtml(diffType)}" ` +
                `data-additions="${stats.additions}" ` +
                `data-deletions="${stats.deletions}" ` +
                `title="Accept staged change and write to disk (Ctrl+E)">✓ Confirm</button>` +
                `<button class="diff-action-btn diff-reject-btn diff-staged-btn" ` +
                `data-widget-id="${widgetId}" ` +
                `data-staged="true" ` +
                `data-session-id="${_escapeHtml(stagingSessionId)}" ` +
                `data-staging-filepath="${_escapeHtml(stagingFilepath)}" ` +
                `data-call-id="${_escapeHtml(stagingCallId)}" ` +
                `data-resolved-path="${_escapeHtml(resolvedPath)}" ` +
                `data-checkpoint-msg-id="${_escapeHtml(checkpointMsgId)}" ` +
                `title="Reject staged change — file stays unchanged (Ctrl+Shift+E)">✗ Reject</button>` +
                `</div>`;
        } else {
            const hasUndo = !!(resolvedPath && checkpointMsgId);
            actionsHtml = `<div class="diff-actions">` +
                `<button class="diff-action-btn diff-accept-btn diff-btn-done" disabled ` +
                `data-widget-id="${widgetId}" ` +
                `data-call-id="${_escapeHtml(stagingCallId)}" ` +
                `title="Already written to disk">✓ Applied</button>` +
                `<button class="diff-action-btn diff-reject-btn" ` +
                (hasUndo ? '' : 'disabled ') +
                `data-widget-id="${widgetId}" ` +
                `data-call-id="${_escapeHtml(stagingCallId)}" ` +
                `data-resolved-path="${_escapeHtml(resolvedPath)}" ` +
                `data-checkpoint-msg-id="${_escapeHtml(checkpointMsgId)}" ` +
                `title="Undo: revert file to pre-change state via checkpoint">↩ Undo</button>` +
                `</div>`;
        }

        // Header
        // Phase 29: Add data-staged attribute for staging-aware widget
        let html = `<div class="diff-widget${isStaged ? ' diff-staged' : ''}" id="${widgetId}" data-filepath="${_escapeHtml(filepath)}"${isStaged ? ' data-staged="true" data-session-id="' + _escapeHtml(stagingSessionId) + '" data-staging-filepath="' + _escapeHtml(stagingFilepath) + '"' : ''}>`;
        html += `<div class="diff-header">`;
        html += `<div class="diff-header-left">`;
        html += `<span class="diff-badge ${badgeClass}">${badgeText}</span>`;
        html += `<span class="diff-filepath" title="${_escapeHtml(filepath)}">${_escapeHtml(filename)}</span>`;
        html += statsHtml;
        html += `</div>`;
        html += actionsHtml;
        html += `</div>`;

        // Body
        if (isBinary) {
            html += `<div class="diff-notice">Binary file changed</div>`;
        } else if (hunks.length === 0) {
            html += `<div class="diff-notice">No text changes detected</div>`;
        } else {
            html += `<div class="diff-body">`;
            const totalLines = hunks.reduce((sum, h) => sum + (h.lines ? h.lines.length : 0), 0);
            const shouldCollapse = totalLines > COLLAPSE_THRESHOLD;

            for (let i = 0; i < hunks.length; i++) {
                html += _renderHunk(hunks[i], i, shouldCollapse);
            }

            if (truncated) {
                html += `<div class="diff-notice">Diff truncated — full change is larger</div>`;
            }
            html += `</div>`;
        }

        html += `</div>`;
        return html;
    }

    // ─── Staging Flush Persistence ────────────────────────────────────────
    // BUG-11f: Persist _stagingFlushData and _stagingFlushDataByCallId to
    // localStorage so accepted widget state survives page refresh. 
     function _persistStagingFlush() {
         try {
             if (window._stagingFlushData) localStorage.setItem('stagingFlushData', JSON.stringify(window._stagingFlushData));
             if (window._stagingFlushDataByCallId) localStorage.setItem('stagingFlushDataByCallId', JSON.stringify(window._stagingFlushDataByCallId));
         } catch(_) {}
     }
     window._persistStagingFlush = _persistStagingFlush;
 
    // ─── Interaction Handlers ────────────────────────────────────────────

    /**
     * Expand a collapsed hunk (called from inline onclick).
     */
    function _expandHunk(expanderEl, hunkIndex) {
        const hunk = expanderEl.closest('.diff-hunk');
        if (!hunk) return;

        const hidden = hunk.querySelectorAll('[data-collapsed="true"]');
        hidden.forEach(el => {
            el.style.display = '';
            el.removeAttribute('data-collapsed');
        });

        expanderEl.remove();
    }

    /**
     * BUG-11e: Handle Re-apply button click — write cached content back to disk.
     */
    async function _handleReapply(btn, widget) {
        var reapplyKey = btn.dataset.reapplyKey || '';
        var cached = window._reapplyCache && window._reapplyCache[reapplyKey];
        if (!cached || cached.content == null) {
            if (typeof window.showToast === 'function') window.showToast('Re-apply data not available', 'error');
            return;
        }
        var buttons = widget.querySelectorAll('.diff-action-btn');
        buttons.forEach(function(b) { b.disabled = true; });
        try {
            var _reapplyMsgId = 'reapply_' + Date.now();
            var response = await (window.hrProjectFetch || fetch)('/api/files/write', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ filename: cached.filepath, content: cached.content, message_id: _reapplyMsgId })
            });
            var data = await response.json();
            if (data.success || data.ok || response.ok) {
                btn.classList.add('diff-btn-done');
                btn.disabled = true;
                btn.textContent = '\u2713 Re-applied';
                widget.classList.add('diff-accepted');
                widget.classList.remove('diff-reverted');
                var overlay = widget.querySelector('.diff-status-overlay');
                if (overlay) overlay.remove();
                var newOvl = document.createElement('div');
                newOvl.className = 'diff-status-overlay diff-status-accepted';
                newOvl.textContent = '\u2713 Re-applied to disk';
                widget.appendChild(newOvl);
                if (window._diffRevertedFiles) delete window._diffRevertedFiles[reapplyKey];
                if (window._reapplyCache) delete window._reapplyCache[reapplyKey];
                try { var _ls = JSON.parse(localStorage.getItem('diffRevertedFiles') || '{}'); delete _ls[reapplyKey]; localStorage.setItem('diffRevertedFiles', JSON.stringify(_ls)); } catch(_e) {}
                try { var _lsRaDel = JSON.parse(localStorage.getItem('reapplyCache') || '{}'); delete _lsRaDel[reapplyKey]; localStorage.setItem('reapplyCache', JSON.stringify(_lsRaDel)); } catch(_e) {}
                var rejectBtn = widget.querySelector('.diff-reject-btn');
                if (rejectBtn) { rejectBtn.disabled = false; rejectBtn.classList.remove('diff-btn-reverted'); rejectBtn.textContent = '\u21a9 Undo'; rejectBtn.dataset.checkpointMsgId = _reapplyMsgId; rejectBtn.dataset.resolvedPath = cached.filepath; }
                if (typeof window.refreshUI === 'function') window.refreshUI(cached.filepath);
                if (typeof window.showToast === 'function') window.showToast('Re-applied ' + cached.filepath.split(/[\\/]/).pop(), 'success');
            } else {
                buttons.forEach(function(b) { b.disabled = false; });
                if (typeof window.showToast === 'function') window.showToast('Re-apply failed: ' + (data.error || 'Unknown error'), 'error');
            }
        } catch (err) {
            buttons.forEach(function(b) { b.disabled = false; });
            if (typeof window.showToast === 'function') window.showToast('Re-apply failed: ' + err.message, 'error');
        }
    }

    async function _handleRestage(btn, widget) {
        const filepath = btn.dataset.stagingFilepath || widget.getAttribute('data-staging-filepath') || widget.getAttribute('data-filepath') || '';
        let sessionId = btn.dataset.sessionId || window.activeAgenticSessionId || '';
        const callId = btn.dataset.callId || '';

        if (!sessionId) {
            try { sessionId = localStorage.getItem('lastAgenticSessionId') || ''; } catch(_) {}
        }
        if (!sessionId || !filepath) {
            if (typeof window.showToast === 'function') window.showToast('Re-stage failed: missing session or filepath', 'error');
            return;
        }

        const buttons = widget.querySelectorAll('.diff-action-btn');
        buttons.forEach(function(b) { b.disabled = true; });

        try {
            const response = await fetch('/api/staging/restage', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ session_id: sessionId, filepath: filepath, call_id: callId })
            });
            const data = await response.json();
            if (data.ok) {
                const restageKey = filepath + '::' + callId;
                if (window._diffRevertedFiles) delete window._diffRevertedFiles[restageKey];
                try { var _sRestage = JSON.parse(localStorage.getItem('diffRevertedFiles') || '{}'); delete _sRestage[restageKey]; localStorage.setItem('diffRevertedFiles', JSON.stringify(_sRestage)); } catch(_) {}
                const _restageMeta = {
                    filepath: filepath,
                    call_id: callId,
                    session_id: sessionId,
                };
                if (window.DiffReviewState && typeof window.DiffReviewState.restoreStagedReviewState === 'function') {
                    window.DiffReviewState.restoreStagedReviewState(widget, _restageMeta);
                } else {
                    widget.classList.remove('diff-reverted', 'diff-accepted');
                    widget.classList.add('diff-staged');
                    if (filepath) widget.setAttribute('data-staging-filepath', filepath);
                    const _restageOverlay = widget.querySelector('.diff-status-overlay');
                    if (_restageOverlay) _restageOverlay.remove();
                    const _restageAcceptBtn = widget.querySelector('.diff-accept-btn');
                    if (_restageAcceptBtn) {
                        _restageAcceptBtn.classList.remove('diff-btn-done', 'diff-btn-reverted');
                        _restageAcceptBtn.disabled = false;
                        _restageAcceptBtn.textContent = '✓ Confirm';
                        _restageAcceptBtn.title = 'Accept staged change and write to disk (Ctrl+E)';
                        _restageAcceptBtn.dataset.staged = 'true';
                        if (filepath) _restageAcceptBtn.dataset.stagingFilepath = filepath;
                        if (sessionId) _restageAcceptBtn.dataset.sessionId = sessionId;
                        if (callId) _restageAcceptBtn.dataset.callId = callId;
                        delete _restageAcceptBtn.dataset.restage;
                        delete _restageAcceptBtn.dataset.reapply;
                        delete _restageAcceptBtn.dataset.reapplyKey;
                    }
                    const _restageRejectBtn = widget.querySelector('.diff-reject-btn');
                    if (_restageRejectBtn) {
                        _restageRejectBtn.classList.remove('diff-btn-reverted');
                        _restageRejectBtn.disabled = false;
                        _restageRejectBtn.textContent = '✗ Reject';
                        _restageRejectBtn.title = 'Reject staged change — file stays unchanged (Ctrl+Shift+E)';
                        _restageRejectBtn.dataset.staged = 'true';
                        if (filepath) _restageRejectBtn.dataset.stagingFilepath = filepath;
                        if (sessionId) _restageRejectBtn.dataset.sessionId = sessionId;
                        if (callId) _restageRejectBtn.dataset.callId = callId;
                    }
                }
                var _restageStats = { additions: 0, deletions: 0 };
                try {
                    if (btn.dataset.diffStats) {
                        var _parsedStats = JSON.parse(btn.dataset.diffStats);
                        _restageStats = {
                            additions: Number(_parsedStats.additions || 0),
                            deletions: Number(_parsedStats.deletions || 0),
                        };
                    } else {
                        _restageStats = {
                            additions: Number(btn.dataset.additions || 0),
                            deletions: Number(btn.dataset.deletions || 0),
                        };
                    }
                } catch(_) {
                    _restageStats = {
                        additions: Number(btn.dataset.additions || 0),
                        deletions: Number(btn.dataset.deletions || 0),
                    };
                }
                if (window.StagingManager && typeof window.StagingManager.addFile === 'function') {
                    var _prevSuppress = window._suppressStagingAutoAccept;
                    window._suppressStagingAutoAccept = true;
                    try {
                        window.StagingManager.addFile(filepath, sessionId, btn.dataset.changeType || 'modify', _restageStats);
                    } finally {
                        if (typeof _prevSuppress === 'undefined') delete window._suppressStagingAutoAccept;
                        else window._suppressStagingAutoAccept = _prevSuppress;
                    }
                }
                if (typeof window.showToast === 'function') window.showToast('Restaged ' + filepath, 'success');
            } else {
                buttons.forEach(function(b) { b.disabled = false; });
                if (typeof window.showToast === 'function') window.showToast(data.error || data.message || 'Re-stage failed', 'error');
            }
        } catch (err) {
            buttons.forEach(function(b) { b.disabled = false; });
            console.error('[DiffViewer] Re-stage request failed:', err);
            if (typeof window.showToast === 'function') window.showToast('Re-stage request failed', 'error');
        }
    }

    /**
     * Handle Accept button click.
     */
    async function _handleAccept(btn) {
        const widgetId = btn.dataset.widgetId;
        const widget = document.getElementById(widgetId);
        if (!widget) return;

        if (btn.dataset.restage === 'true') { await _handleRestage(btn, widget); return; }

        if (btn.dataset.reapply === 'true') { await _handleReapply(btn, widget); return; }

        const buttons = widget.querySelectorAll('.diff-action-btn');
        buttons.forEach(b => b.disabled = true);

        if (btn.dataset.staged === 'true') {
            let sessionId = btn.dataset.sessionId || window.activeAgenticSessionId || '';
            const filepath = btn.dataset.stagingFilepath;
            const callId = btn.dataset.callId || '';

            if (!sessionId) {
                try {
                    const stored = localStorage.getItem('lastAgenticSessionId');
                    if (stored) {
                        sessionId = stored;
                        window.activeAgenticSessionId = sessionId;
                        console.log(`[DiffViewer] Recovered session_id from localStorage: ${sessionId}`);
                    }
                } catch (e) {
                    console.warn('[DiffViewer] Failed to read localStorage:', e);
                }
            }
            if (!sessionId) {
                console.warn('[DiffViewer] No session_id available — change may have been auto-accepted');
                btn.classList.add('diff-btn-done');
                btn.disabled = true;
                btn.textContent = '✓ Already confirmed';
                widget.classList.add('diff-accepted');
                widget.classList.remove('diff-staged');
                const status = document.createElement('div');
                status.className = 'diff-status-overlay diff-status-accepted';
                status.textContent = '✓ Already written to disk';
                widget.appendChild(status);
                if (window.StagingManager) window.StagingManager.updateFile(filepath, 'accepted');
                return;
            }

            try {
                const response = await fetch('/api/staging/accept', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ session_id: sessionId, filepath: filepath, call_id: callId, chat: window.currentChat || 'default.json' })
                });
                const data = await response.json();
                if (data.ok) {
                    btn.classList.add('diff-btn-done');
                    btn.disabled = true;
                    btn.textContent = '✓ Confirmed';
                    widget.classList.add('diff-accepted');
                    widget.classList.remove('diff-staged');
                    const status = document.createElement('div');
                    status.className = 'diff-status-overlay diff-status-accepted';
                    status.textContent = '✓ Written to disk';
                    widget.appendChild(status);
                    const rejectBtn = widget.querySelector('.diff-reject-btn');
                    if (rejectBtn) {
                        rejectBtn.disabled = false;
                        rejectBtn.textContent = '↩ Undo';
                        rejectBtn.title = 'Undo: revert file to pre-change state via checkpoint';
                        delete rejectBtn.dataset.staged;
                        rejectBtn.dataset.resolvedPath = data.resolved_path || '';
                        rejectBtn.dataset.checkpointMsgId = data.checkpoint_msg_id || '';
                    }
                    if (window.StagingManager) window.StagingManager.updateFile(filepath, 'accepted');
                    window._stagingFlushData = window._stagingFlushData || {};
                    window._stagingFlushData[filepath] = {
                        resolved_path: data.resolved_path || '',
                        checkpoint_msg_id: data.checkpoint_msg_id || ''
                    };
                    if (callId) {
                        window._stagingFlushDataByCallId = window._stagingFlushDataByCallId || {};
                        window._stagingFlushDataByCallId[callId] = {
                            filepath: filepath,
                            resolved_path: data.resolved_path || '',
                            checkpoint_msg_id: data.checkpoint_msg_id || '',
                            call_id: callId
                        };
                    }
                    if (window._diffRevertedFiles) { Object.keys(window._diffRevertedFiles).forEach(function(k) { if (k === filepath || k.startsWith(filepath + '::')) delete window._diffRevertedFiles[k]; }); }
                    if (window._reapplyCache) { Object.keys(window._reapplyCache).forEach(function(k) { if (k === filepath || k.startsWith(filepath + '::')) delete window._reapplyCache[k]; }); }
                    try { var _lsRaAcc = JSON.parse(localStorage.getItem('reapplyCache') || '{}'); var _lsRaAccCh = false; Object.keys(_lsRaAcc).forEach(function(k) { if (k === filepath || k.startsWith(filepath + '::')) { delete _lsRaAcc[k]; _lsRaAccCh = true; } }); if (_lsRaAccCh) localStorage.setItem('reapplyCache', JSON.stringify(_lsRaAcc)); } catch(_) {}
                    _persistStagingFlush();
                    if (typeof window.showToast === 'function') window.showToast('Accepted ' + filepath, 'success');
                    if (typeof window.refreshUI === 'function') window.refreshUI(filepath);
                } else {
                    const errMsg = data.error || data.message || 'Accept failed';
                    const isAlreadyHandled = errMsg.toLowerCase().includes('missing session') ||
                        errMsg.toLowerCase().includes('not found') ||
                        errMsg.toLowerCase().includes('no pending');
                    if (isAlreadyHandled) {
                        btn.classList.add('diff-btn-done');
                        btn.disabled = true;
                        btn.textContent = '✓ Already confirmed';
                        widget.classList.add('diff-accepted');
                        widget.classList.remove('diff-staged');
                        const status = document.createElement('div');
                        status.className = 'diff-status-overlay diff-status-accepted';
                        status.textContent = '✓ Already written to disk';
                        widget.appendChild(status);
                        if (window.StagingManager) window.StagingManager.updateFile(filepath, 'accepted');
                    } else {
                        buttons.forEach(b => b.disabled = false);
                        if (typeof window.showToast === 'function') window.showToast(errMsg, 'error');
                    }
                }
            } catch (err) {
                buttons.forEach(b => b.disabled = false);
                console.error('[DiffViewer] Staged accept failed:', err);
                if (typeof window.showToast === 'function') window.showToast('Accept request failed', 'error');
            }
            return;
        }

        btn.classList.add('diff-btn-done');
        btn.textContent = '✓ Applied';
        widget.classList.add('diff-accepted');

        const status = document.createElement('div');
        status.className = 'diff-status-overlay diff-status-accepted';
        status.textContent = '✓ Changes applied';
        widget.appendChild(status);
    }
     
     /**
      * Handle Reject/Revert button click.
      */
    async function _handleReject(btn) {
        const widgetId = btn.dataset.widgetId;
        const widget = document.getElementById(widgetId);
        if (!widget) return;

        const buttons = widget.querySelectorAll('.diff-action-btn');
        buttons.forEach(b => b.disabled = true);

        if (btn.dataset.staged === 'true') {
            let sessionId = btn.dataset.sessionId || window.activeAgenticSessionId || '';
            if (!sessionId) { try { sessionId = localStorage.getItem('lastAgenticSessionId') || ''; } catch(_){} }
            const filepath = btn.dataset.stagingFilepath;
            const callId = btn.dataset.callId || '';
            try {
                const response = await fetch('/api/staging/reject', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ session_id: sessionId, filepath: filepath, call_id: callId })
                });
                const data = await response.json();
                if (data.ok) {
                    var _srAcceptBtn = widget.querySelector('.diff-accept-btn');
                    var _srStats = { additions: 0, deletions: 0 };
                    if (_srAcceptBtn) {
                        if (_srAcceptBtn.dataset.diffStats) {
                            try {
                                var _srParsed = JSON.parse(_srAcceptBtn.dataset.diffStats);
                                _srStats = {
                                    additions: Number(_srParsed.additions || 0),
                                    deletions: Number(_srParsed.deletions || 0),
                                };
                            } catch(_) {}
                        } else {
                            _srStats = {
                                additions: Number(_srAcceptBtn.dataset.additions || 0),
                                deletions: Number(_srAcceptBtn.dataset.deletions || 0),
                            };
                        }
                    }
                    var _stagedRejectMeta = {
                        state: 'rejected_staged',
                        filepath: filepath,
                        call_id: callId,
                        session_id: sessionId,
                        change_type: (_srAcceptBtn && _srAcceptBtn.dataset && _srAcceptBtn.dataset.changeType) || 'modify',
                        stats: _srStats,
                    };
                    widget.classList.add('diff-reverted');
                    widget.classList.remove('diff-staged', 'diff-accepted');
                    btn.classList.add('diff-btn-reverted');
                    btn.disabled = true;
                    btn.textContent = '✗ Rejected';
                    btn.title = 'Change rejected — file stays unchanged';
                    btn.dataset.staged = 'true';
                    if (filepath) btn.dataset.stagingFilepath = filepath;
                    if (sessionId) btn.dataset.sessionId = sessionId;
                    if (callId) btn.dataset.callId = callId;
                    if (_srAcceptBtn) {
                        _srAcceptBtn.classList.remove('diff-btn-done');
                        _srAcceptBtn.disabled = false;
                        _srAcceptBtn.textContent = '↻ Re-stage';
                        _srAcceptBtn.title = 'Restore this rejected change to staged review';
                        _srAcceptBtn.dataset.restage = 'true';
                        _srAcceptBtn.dataset.staged = 'true';
                        if (filepath) _srAcceptBtn.dataset.stagingFilepath = filepath;
                        if (sessionId) _srAcceptBtn.dataset.sessionId = sessionId;
                        if (callId) _srAcceptBtn.dataset.callId = callId;
                        _srAcceptBtn.dataset.changeType = _stagedRejectMeta.change_type;
                        _srAcceptBtn.dataset.diffStats = JSON.stringify(_srStats);
                        delete _srAcceptBtn.dataset.reapply;
                        delete _srAcceptBtn.dataset.reapplyKey;
                    }
                    if (window.DiffReviewState && typeof window.DiffReviewState.applyRejectedStagedState === 'function') {
                        window.DiffReviewState.applyRejectedStagedState(widget, _stagedRejectMeta);
                    } else {
                        const existingOverlay = widget.querySelector('.diff-status-overlay');
                        if (existingOverlay) existingOverlay.remove();
                        const status = document.createElement('div');
                        status.className = 'diff-status-overlay diff-status-reverted';
                        status.textContent = '✗ Change rejected';
                        widget.appendChild(status);
                    }
                    if (window.StagingManager) window.StagingManager.updateFile(filepath, 'rejected');
                    var _compKey1 = filepath + '::' + callId;
                    window._diffRevertedFiles = window._diffRevertedFiles || {};
                    window._diffRevertedFiles[_compKey1] = _stagedRejectMeta;
                    try { var _s3 = JSON.parse(localStorage.getItem('diffRevertedFiles') || '{}'); _s3[_compKey1] = _stagedRejectMeta; localStorage.setItem('diffRevertedFiles', JSON.stringify(_s3)); } catch(_) {}
                    if (window._stagingFlushData) delete window._stagingFlushData[filepath];
                    if (callId && window._stagingFlushDataByCallId) delete window._stagingFlushDataByCallId[callId];
                    _persistStagingFlush();
                    if (typeof window.showToast === 'function') window.showToast('Rejected ' + filepath, 'info');
                    if (typeof window.refreshUI === 'function') window.refreshUI(filepath);
                } else {
                    const errMsg = data.error || data.message || '';
                    const isAlreadyAccepted = errMsg.toLowerCase().includes('not found') ||
                        errMsg.toLowerCase().includes('no staged') ||
                        errMsg.toLowerCase().includes('already accepted') ||
                        errMsg.toLowerCase().includes('no pending');
                    const fallbackPath = btn.dataset.resolvedPath;
                    const fallbackMsgId = btn.dataset.checkpointMsgId;

                    if (isAlreadyAccepted && fallbackPath && fallbackMsgId) {
                        console.log('[DiffViewer] Staging reject failed (already accepted) — falling back to checkpoint undo');
                        try {
                            var _reapplyContent2 = null;
                            var _diskPath2 = filepath || widget.getAttribute('data-staging-filepath') || widget.getAttribute('data-filepath') || '';
                            try { var _rr2 = await fetch('/api/files/read?path=' + encodeURIComponent(_diskPath2 || fallbackPath)); if (_rr2.ok) { var _rd2 = await _rr2.json(); _reapplyContent2 = _rd2.content != null ? _rd2.content : null; } } catch(_) {}
                            const undoRes = await fetch('/api/checkpoints/undo', {
                                method: 'POST',
                                headers: { 'Content-Type': 'application/json' },
                                body: JSON.stringify({ message_id: fallbackMsgId, file_path: fallbackPath })
                            });
                            const undoData = await undoRes.json();
                            if (undoData.status === 'success' || undoData.success) {
                                btn.classList.add('diff-btn-reverted');
                                btn.textContent = '✗ Reverted';
                                widget.classList.add('diff-reverted');
                                widget.classList.remove('diff-staged', 'diff-accepted');
                                var _revertFp = widget.getAttribute('data-staging-filepath') || widget.getAttribute('data-filepath') || filepath || fallbackPath;
                                var _compKey2 = _revertFp + '::' + callId;
                                var _fbAcceptBtn = widget.querySelector('.diff-accept-btn');
                                if (_fbAcceptBtn && _reapplyContent2 !== null) {
                                    _fbAcceptBtn.classList.remove('diff-btn-done');
                                    _fbAcceptBtn.disabled = false;
                                    _fbAcceptBtn.textContent = '↻ Re-apply';
                                    _fbAcceptBtn.dataset.reapply = 'true';
                                    _fbAcceptBtn.dataset.reapplyKey = _compKey2;
                                    window._reapplyCache = window._reapplyCache || {};
                                    window._reapplyCache[_compKey2] = { filepath: _diskPath2, content: _reapplyContent2 };
                                    try { var _lsRa2 = JSON.parse(localStorage.getItem('reapplyCache') || '{}'); _lsRa2[_compKey2] = window._reapplyCache[_compKey2]; localStorage.setItem('reapplyCache', JSON.stringify(_lsRa2)); } catch(_) {}
                                } else if (_fbAcceptBtn) {
                                    _fbAcceptBtn.classList.add('diff-btn-done');
                                    _fbAcceptBtn.disabled = true;
                                    _fbAcceptBtn.textContent = '↺ Changes undone';
                                }
                                const existingOverlay = widget.querySelector('.diff-status-overlay');
                                if (existingOverlay) existingOverlay.remove();
                                const status = document.createElement('div');
                                status.className = 'diff-status-overlay diff-status-reverted';
                                status.textContent = '✗ Reverted via checkpoint';
                                widget.appendChild(status);
                                window._diffRevertedFiles = window._diffRevertedFiles || {};
                                window._diffRevertedFiles[_compKey2] = true;
                                try { var _s2 = JSON.parse(localStorage.getItem('diffRevertedFiles') || '{}'); _s2[_compKey2] = true; localStorage.setItem('diffRevertedFiles', JSON.stringify(_s2)); } catch(_) {}
                                if (window._stagingFlushData) delete window._stagingFlushData[_revertFp];
                                if (fallbackMsgId && window._stagingFlushDataByCallId) delete window._stagingFlushDataByCallId[fallbackMsgId];
                                _persistStagingFlush();
                                if (typeof window.showToast === 'function') window.showToast('Reverted ' + (_diskPath2 || fallbackPath), 'success');
                                if (typeof window.refreshUI === 'function') window.refreshUI(_diskPath2 || filepath || fallbackPath);
                            } else {
                                buttons.forEach(b => b.disabled = false);
                                if (typeof window.showToast === 'function') window.showToast('Undo failed: ' + (undoData.error || 'Unknown error'), 'error');
                            }
                        } catch (undoErr) {
                            buttons.forEach(b => b.disabled = false);
                            console.error('[DiffViewer] Checkpoint undo fallback failed:', undoErr);
                            if (typeof window.showToast === 'function') window.showToast('Undo failed: ' + undoErr.message, 'error');
                        }
                    } else {
                        buttons.forEach(b => b.disabled = false);
                        if (typeof window.showToast === 'function') window.showToast(errMsg || 'Reject failed', 'error');
                    }
                }
            } catch (err) {
                buttons.forEach(b => b.disabled = false);
                console.error('[DiffViewer] Staged reject failed:', err);
                if (typeof window.showToast === 'function') window.showToast('Reject request failed', 'error');
            }
            return;
        }

        const resolvedPath = btn.dataset.resolvedPath;
        const checkpointMsgId = btn.dataset.checkpointMsgId;

        if (!resolvedPath || !checkpointMsgId) {
            console.error('[DiffViewer] Missing revert data: resolvedPath=' + resolvedPath + ' checkpointMsgId=' + checkpointMsgId);
            if (typeof window.showToast === 'function') {
                window.showToast('Cannot revert: missing checkpoint data', 'error');
            }
            buttons.forEach(b => b.disabled = false);
            return;
        }

        try {
            var _reapplyContent3 = null;
            var _diskPath3 = widget.getAttribute('data-filepath') || widget.getAttribute('data-staging-filepath') || '';
            try { var _rr3 = await fetch('/api/files/read?path=' + encodeURIComponent(_diskPath3 || resolvedPath)); if (_rr3.ok) { var _rd3 = await _rr3.json(); _reapplyContent3 = _rd3.content != null ? _rd3.content : null; } } catch(_) {}
            const response = await fetch('/api/checkpoints/undo', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    message_id: checkpointMsgId,
                    file_path: resolvedPath
                })
            });

            const data = await response.json();

            if (data.status === 'success' || data.success) {
                btn.classList.add('diff-btn-reverted');
                btn.textContent = '✗ Reverted';
                widget.classList.add('diff-reverted');
                widget.classList.remove('diff-accepted');

                var _revertKey = widget.getAttribute('data-staging-filepath') || widget.getAttribute('data-filepath') || resolvedPath;
                var _rvCallId3 = btn.dataset.callId || checkpointMsgId || '';
                var _compKey3 = _revertKey + '::' + _rvCallId3;
                const acceptBtn = widget.querySelector('.diff-accept-btn');
                if (acceptBtn && _reapplyContent3 !== null) {
                    acceptBtn.classList.remove('diff-btn-done');
                    acceptBtn.disabled = false;
                    acceptBtn.textContent = '↻ Re-apply';
                    acceptBtn.dataset.reapply = 'true';
                    acceptBtn.dataset.reapplyKey = _compKey3;
                    window._reapplyCache = window._reapplyCache || {};
                    window._reapplyCache[_compKey3] = { filepath: _diskPath3 || widget.dataset.filepath || resolvedPath, content: _reapplyContent3 };
                    try { var _lsRa3 = JSON.parse(localStorage.getItem('reapplyCache') || '{}'); _lsRa3[_compKey3] = window._reapplyCache[_compKey3]; localStorage.setItem('reapplyCache', JSON.stringify(_lsRa3)); } catch(_) {}
                } else if (acceptBtn) {
                    acceptBtn.classList.add('diff-btn-done');
                    acceptBtn.disabled = true;
                    acceptBtn.textContent = '↺ Changes undone';
                }

                const existingOverlay = widget.querySelector('.diff-status-overlay');
                if (existingOverlay) existingOverlay.remove();

                const status = document.createElement('div');
                status.className = 'diff-status-overlay diff-status-reverted';
                status.textContent = '✗ Changes reverted';
                widget.appendChild(status);

                const displayPath = widget.dataset.filepath || resolvedPath;
                window._diffRevertedFiles = window._diffRevertedFiles || {};
                window._diffRevertedFiles[_compKey3] = true;
                try { var _stored = JSON.parse(localStorage.getItem('diffRevertedFiles') || '{}'); _stored[_compKey3] = true; localStorage.setItem('diffRevertedFiles', JSON.stringify(_stored)); } catch(_) {}
                if (window._stagingFlushData) delete window._stagingFlushData[_revertKey];
                if (checkpointMsgId && window._stagingFlushDataByCallId) delete window._stagingFlushDataByCallId[checkpointMsgId];
                _persistStagingFlush();
                if (typeof window.showToast === 'function') {
                    window.showToast(`Reverted ${displayPath}`, 'success');
                }
                if (typeof window.refreshUI === 'function') window.refreshUI(displayPath);
            } else {
                buttons.forEach(b => b.disabled = false);
                const errMsg = data.error || data.message || 'Revert failed';
                if (typeof window.showToast === 'function') {
                    window.showToast(errMsg, 'error');
                } else {
                    console.error('[DiffViewer] Revert failed:', errMsg);
                }
            }
        } catch (err) {
            buttons.forEach(b => b.disabled = false);
            console.error('[DiffViewer] Revert request failed:', err);
            if (typeof window.showToast === 'function') {
                window.showToast('Revert request failed', 'error');
            }
        }
    }
     
     /**
      * T1.6 RC3: Mark a widget as reverted (mirrors markAutoAccepted for the reject path).
      * Called during reconciliation when _diffRevertedFiles has a matching entry.
     * @param {HTMLElement} widget - The diff widget element
     */
    function _markReverted(widget, revertMeta) {
        if (!widget || widget.classList.contains('diff-reverted')) return;

        var details = revertMeta && typeof revertMeta === 'object' ? revertMeta : null;
        if (details && details.state === 'rejected_staged' && window.DiffReviewState && typeof window.DiffReviewState.applyRejectedStagedState === 'function') {
            window.DiffReviewState.applyRejectedStagedState(widget, details);
            return;
        }

        widget.classList.add('diff-reverted');
        widget.classList.remove('diff-staged', 'diff-accepted');

        // Disable all action buttons
        const buttons = widget.querySelectorAll('.diff-action-btn');
        buttons.forEach(function(b) { b.disabled = true; });

        // BUG-11e: Show re-apply button if cached, otherwise show undone text
        const acceptBtn = widget.querySelector('.diff-accept-btn');
        if (acceptBtn) {
            var _mrFp = widget.getAttribute('data-staging-filepath') || widget.getAttribute('data-filepath') || '';
            var _mrCallId = (acceptBtn.dataset && acceptBtn.dataset.callId) || '';
            var _mrCompKey = _mrFp + '::' + _mrCallId;
            if (window._reapplyCache && window._reapplyCache[_mrCompKey]) {
                acceptBtn.classList.remove('diff-btn-done');
                acceptBtn.disabled = false;
                acceptBtn.textContent = '↻ Re-apply';
                acceptBtn.dataset.reapply = 'true';
                acceptBtn.dataset.reapplyKey = _mrCompKey;
            } else if (acceptBtn) {
                acceptBtn.classList.add('diff-btn-done');
                acceptBtn.disabled = true;
                acceptBtn.textContent = '↺ Changes undone';
            }
        }

        // Update reject button
        const rejectBtn = widget.querySelector('.diff-reject-btn');
        if (rejectBtn) {
            rejectBtn.classList.add('diff-btn-reverted');
            rejectBtn.disabled = true;
            rejectBtn.textContent = '✗ Reverted';
        }

        // Add/replace status overlay
        const existingOverlay = widget.querySelector('.diff-status-overlay');
        if (existingOverlay) existingOverlay.remove();
        const status = document.createElement('div');
        status.className = 'diff-status-overlay diff-status-reverted';
        status.textContent = '✗ Changes reverted';
        widget.appendChild(status);
    }

    /**
     * T1.6 RC3: Reconcile diff widget states after a DOM re-render (e.g. pollHistory).
     * Checks window._stagingFlushData for accepted files and window._diffRevertedFiles
     * for reverted files, then applies the correct visual state to matching widgets.
     * This MUST run on every bindDiffActions call, not just the first.
     * @param {HTMLElement} container
     */
    function _reconcileWidgetStates(container) {
        // BUG-11c: Restore reverted state from localStorage on refresh
        if (!window._diffRevertedFiles) {
            try {
                var _lsReverted = JSON.parse(localStorage.getItem('diffRevertedFiles') || '{}');
                if (Object.keys(_lsReverted).length > 0) window._diffRevertedFiles = _lsReverted;
            } catch(_) {}
        }
        // BUG-11f: Restore accepted state from localStorage on refresh.
        // ONLY in autonomous modes (auto/semiauto/heartbeat) — localStorage contains undo metadata
        // from previous auto-accept runs and must NOT bleed into Code/Manual-mode sessions.
        var _rws_isAutoMode = (window.interactionMode === 'auto' || window.interactionMode === 'semiauto' || window.interactionMode === 'heartbeat');
        if (_rws_isAutoMode && !window._stagingFlushData) {
            try {
                var _lsFlush = JSON.parse(localStorage.getItem('stagingFlushData') || '{}');
                if (Object.keys(_lsFlush).length > 0) window._stagingFlushData = _lsFlush;
            } catch(_) {}
        }
        if (_rws_isAutoMode && !window._stagingFlushDataByCallId) {
            try {
                var _lsFlushById = JSON.parse(localStorage.getItem('stagingFlushDataByCallId') || '{}');
                if (Object.keys(_lsFlushById).length > 0) window._stagingFlushDataByCallId = _lsFlushById;
            } catch(_) {}
        }
        // BUG-11e: Restore re-apply cache from localStorage on refresh
        if (!window._reapplyCache) {
            try {
                var _lsReapply = JSON.parse(localStorage.getItem('reapplyCache') || '{}');
                if (Object.keys(_lsReapply).length > 0) window._reapplyCache = _lsReapply;
            } catch(_) {}
        }

        // 1. Reconcile accepted files (from both manual accept + staging_flush).
        // Only applies in autonomous modes — in Code/Manual, the caches may contain stale data
        // from a previous Auto run, and staging_flush never fires in those modes anyway.
        if (_rws_isAutoMode && (window._stagingFlushData || window._stagingFlushDataByCallId)) {
            var stagedWidgets = container.querySelectorAll('.diff-widget.diff-staged[data-staging-filepath]');
            stagedWidgets.forEach(function(widget) {
                var fp = widget.getAttribute('data-staging-filepath');
                var acceptBtn = widget.querySelector('.diff-accept-btn');
                var rejectBtn = widget.querySelector('.diff-reject-btn');
                var callId = (acceptBtn && acceptBtn.dataset && acceptBtn.dataset.callId) ||
                    (rejectBtn && rejectBtn.dataset && rejectBtn.dataset.callId) || '';
                var undoMeta = checkAutoAccepted(fp, callId);
                if (undoMeta) {
                    markAutoAccepted(widget, undoMeta);
                }
            });
        }

        // 2. Reconcile reverted files — BUG-11e: composite key matching
        if (window._diffRevertedFiles) {
            var allWidgets = container.querySelectorAll('.diff-widget[data-staging-filepath], .diff-widget[data-filepath]');
            allWidgets.forEach(function(widget) {
                var fp = widget.getAttribute('data-staging-filepath') || widget.getAttribute('data-filepath');
                if (!fp) return;
                var _rAccBtn = widget.querySelector('.diff-accept-btn');
                var _rRejBtn = widget.querySelector('.diff-reject-btn');
                var _rCallId = (_rAccBtn && _rAccBtn.dataset && _rAccBtn.dataset.callId) ||
                    (_rRejBtn && _rRejBtn.dataset && _rRejBtn.dataset.callId) || '';
                var _rKey = fp + '::' + _rCallId;
                var _rMeta = window._diffRevertedFiles[_rKey];
                if (_rMeta) {
                    _markReverted(widget, _rMeta);
                }
            });
        }

        // 3. Async fallback: query staging API for widgets not covered by local state.
        // Handles auto-pilot accepts from another window on separate SSE streams (spectator mode).
        _asyncCheckStagingStatus(container);
    }

    /**
     * Bind Accept/Reject handlers to all diff widgets in a container.
     * Safe to call multiple times — event delegation binds once,
     * but state reconciliation runs on every call (T1.6 RC3).
     */
    function bindDiffActions(container) {
        if (!container) return;

        // Event delegation — bind ONCE per container element
        if (!container._diffViewerBound) {
            container._diffViewerBound = true;

            container.addEventListener('click', (e) => {
                const acceptBtn = e.target.closest('.diff-accept-btn');
                if (acceptBtn && !acceptBtn.disabled) {
                    e.preventDefault();
                    e.stopPropagation();
                    _handleAccept(acceptBtn);
                    return;
                }

                const rejectBtn = e.target.closest('.diff-reject-btn');
                if (rejectBtn && !rejectBtn.disabled) {
                    e.preventDefault();
                    e.stopPropagation();
                    _handleReject(rejectBtn);
                    return;
                }

                // Phase 30.5: Click on diff header (filepath/badge) → open file in editor
                const headerLeft = e.target.closest('.diff-header-left');
                if (headerLeft) {
                    const widget = headerLeft.closest('.diff-widget');
                    if (widget) {
                        const filepath = widget.getAttribute('data-filepath');
                        if (filepath && typeof window.openFileInEditor === 'function') {
                            e.preventDefault();
                            e.stopPropagation();
                            window.openFileInEditor(filepath);
                            if (window.FileReferences && typeof window.FileReferences.highlightInExplorer === 'function') {
                                window.FileReferences.highlightInExplorer(filepath);
                            }
                        }
                    }
                }
            });
        }

        // T1.6 RC3: Always reconcile widget states — runs on EVERY call
        // (including after pollHistory re-renders the entire chat container)
        _reconcileWidgetStates(container);
    }

    /**
     * Async fallback: check staging API for any staged widgets still showing
     * "Confirm" despite the file already being accepted server-side.
     * Non-blocking — fires a single GET request and updates widgets on response.
     * T1.6 RC3: Throttled to at most once per 5s since _reconcileWidgetStates
     * now calls this on every pollHistory cycle.
     * @param {HTMLElement} container
     */
    var _lastAsyncCheckTime = 0;
    var _ASYNC_CHECK_THROTTLE_MS = 5000;

    function _asyncCheckStagingStatus(container) {
        var now = Date.now();
        if (now - _lastAsyncCheckTime < _ASYNC_CHECK_THROTTLE_MS) return;
        _lastAsyncCheckTime = now;

        var stagedWidgets = container.querySelectorAll('.diff-widget.diff-staged[data-staging-filepath]');
        if (stagedWidgets.length === 0) return;

        // Determine session_id from the first widget's accept button or global state or localStorage
        var firstBtn = stagedWidgets[0].querySelector('.diff-accept-btn');
        var sessionId = (firstBtn && firstBtn.dataset.sessionId) || window.activeAgenticSessionId || '';
        // Only use localStorage fallback in autonomous modes — in Code/Manual mode the localStorage
        // value may be a stale session ID from a previous Auto run, which has no pending files and
        // would falsely trigger markAutoAccepted on all current Code-mode diff widgets.
        var isAutoMode = (window.interactionMode === 'auto' || window.interactionMode === 'semiauto' || window.interactionMode === 'heartbeat');
        if (!sessionId && isAutoMode) { try { sessionId = localStorage.getItem('lastAgenticSessionId') || ''; } catch(_){} }
        if (!sessionId) return;

        fetch('/api/staging/status?session_id=' + encodeURIComponent(sessionId))
            .then(function(r) { return r.json(); })
            .then(function(data) {
                // If the server returned an error, do not mark anything as accepted.
                if (!data.ok) return;
                var pendingFiles = data.pending_files || [];
                var pendingSet = {};
                for (var i = 0; i < pendingFiles.length; i++) {
                    pendingSet[pendingFiles[i]] = true;
                }

                stagedWidgets.forEach(function(widget) {
                    if (widget.classList.contains('diff-accepted') || widget.classList.contains('diff-reverted')) return;
                    var fp = widget.getAttribute('data-staging-filepath');
                    if (fp && !pendingSet[fp]) {
                        var acceptBtn = widget.querySelector('.diff-accept-btn');
                        var rejectBtn = widget.querySelector('.diff-reject-btn');
                        var callId = (acceptBtn && acceptBtn.dataset && acceptBtn.dataset.callId) ||
                            (rejectBtn && rejectBtn.dataset && rejectBtn.dataset.callId) || '';
                        var _asyncRvKey = fp + '::' + callId;
                        var _asyncRvMeta = window._diffRevertedFiles && window._diffRevertedFiles[_asyncRvKey];
                        if (_asyncRvMeta) {
                            _markReverted(widget, _asyncRvMeta);
                            return;
                        }
                        // Only auto-mark as accepted in autonomous modes. In Code/Manual mode,
                        // "not in pending list" can mean a stale session ID was used — not a real accept.
                        if (isAutoMode) {
                            var undoMeta = checkAutoAccepted(fp, callId) || {};
                            markAutoAccepted(widget, undoMeta);
                        }
                    }
                });
            })
            .catch(function() {}); // Silent — best-effort UX enhancement
    }

    // ─── Phase 29.1: Auto-Accept Helpers ────────────────────────────────

    /**
     * Mark a diff widget as auto-accepted (called from staging_flush handler).
     * Mirrors the manual accept UI but labels it "(auto)".
     * @param {HTMLElement} widget - The diff widget element
     * @param {Object} undoMeta - { resolved_path, checkpoint_msg_id }
     */
    function markAutoAccepted(widget, undoMeta) {
        if (!widget || widget.classList.contains('diff-accepted')) return;

        var _maFp = widget.getAttribute('data-staging-filepath') || widget.getAttribute('data-filepath') || '';
        if (_maFp) {
            if (window._diffRevertedFiles) { Object.keys(window._diffRevertedFiles).forEach(function(k) { if (k === _maFp || k.startsWith(_maFp + '::')) delete window._diffRevertedFiles[k]; }); }
            if (window._reapplyCache) { Object.keys(window._reapplyCache).forEach(function(k) { if (k === _maFp || k.startsWith(_maFp + '::')) delete window._reapplyCache[k]; }); }
            try { var _lr = JSON.parse(localStorage.getItem('diffRevertedFiles') || '{}'); var _lrChanged = false; Object.keys(_lr).forEach(function(k) { if (k === _maFp || k.startsWith(_maFp + '::')) { delete _lr[k]; _lrChanged = true; } }); if (_lrChanged) localStorage.setItem('diffRevertedFiles', JSON.stringify(_lr)); } catch(_) {}
            try { var _lrRa = JSON.parse(localStorage.getItem('reapplyCache') || '{}'); var _lrRaCh = false; Object.keys(_lrRa).forEach(function(k) { if (k === _maFp || k.startsWith(_maFp + '::')) { delete _lrRa[k]; _lrRaCh = true; } }); if (_lrRaCh) localStorage.setItem('reapplyCache', JSON.stringify(_lrRa)); } catch(_) {}
        }
        widget.classList.remove('diff-reverted');
        widget.classList.add('diff-accepted');
        widget.classList.remove('diff-staged');

        const acceptBtn = widget.querySelector('.diff-accept-btn');
        if (acceptBtn) {
            acceptBtn.classList.add('diff-btn-done');
            acceptBtn.disabled = true;
            acceptBtn.textContent = '✓ Already confirmed';
        }

        const existingOverlay = widget.querySelector('.diff-status-overlay');
        if (existingOverlay) existingOverlay.remove();
        const status = document.createElement('div');
        status.className = 'diff-status-overlay diff-status-accepted';
        status.textContent = '✓ Already written to disk';
        widget.appendChild(status);

        const rejectBtn = widget.querySelector('.diff-reject-btn');
        if (rejectBtn && undoMeta) {
            rejectBtn.disabled = false;
            rejectBtn.textContent = '↩ Undo';
            rejectBtn.title = 'Undo: revert file to pre-change state via checkpoint';
            delete rejectBtn.dataset.staged;
            if (undoMeta.resolved_path) {
                rejectBtn.dataset.resolvedPath = undoMeta.resolved_path;
            }
            if (undoMeta.checkpoint_msg_id) {
                rejectBtn.dataset.checkpointMsgId = undoMeta.checkpoint_msg_id;
            }
            if (undoMeta.call_id) {
                rejectBtn.dataset.callId = undoMeta.call_id;
            }
        }
        return null;
    }

    /**
     * Check if a filepath was already auto-accepted (for late-rendering widgets).
     * Called during renderDiffWidget for widgets that render after staging_flush.
     * @param {string} filepath - Normalized staging filepath
     * @returns {Object|null} undo metadata if auto-accepted, null otherwise
     */
    function checkAutoAccepted(filepath, callId) {
        // BUG-ORCH-2: Check callId first, then FALL THROUGH to filepath check.
        // Previously returned null when callId was truthy but not found,
        // missing orchestra/heartbeat auto-accepts cached by filepath.
        if (callId && window._stagingFlushDataByCallId && window._stagingFlushDataByCallId[callId]) {
            return window._stagingFlushDataByCallId[callId];
        }
        if (!window._stagingFlushData || !filepath) return null;
        return window._stagingFlushData[filepath] || null;
    }

    // ─── Public API ──────────────────────────────────────────────────────

    return {
        renderDiffWidget,
        bindDiffActions,
        markAutoAccepted,
        checkAutoAccepted,
        _expandHunk,  // Exposed for inline onclick
    };
})();

// Make globally accessible
window.DiffViewer = DiffViewer;
