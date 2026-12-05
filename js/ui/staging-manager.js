/**
 * Staging Manager for HyperRelay
 * ================================
 * Phase 29: Staged File Changes — Accept/Reject Workflow
 *
 * Manages the persistent "X files with changes" staging bar at the bottom
 * of the chat pane. Tracks pending staged file changes and provides
 * Accept All / Reject All bulk actions.
 *
 * Windsurf Cascade parity: mirrors the persistent changes bar behavior
 * where users can review, accept, or reject AI file modifications.
 *
 * Architecture:
 * - Self-contained IIFE → window.StagingManager
 * - CSS self-injected (no external stylesheet dependency)
 * - Event-driven: DiffViewer notifies on per-file accept/reject
 * - Streaming guard: Reject disabled during active streaming
 *
 * @author HyperRelay Architect
 * @phase 29
 */
const StagingManager = (function () {
    'use strict';

    // ─── State ──────────────────────────────────────────────────────
    let _initialized = false;
    let _containerSelector = '';
    let _barEl = null;
    let _countEl = null;
    let _pendingFiles = {};  // { filepath: { sessionId, changeType, stats } }
    let _isStreaming = false;
    let _cssInjected = false;

    // ─── CSS ────────────────────────────────────────────────────────
    function _injectCSS() {
        if (_cssInjected) return;
        _cssInjected = true;

        const style = document.createElement('style');
        style.id = 'staging-manager-css';
        style.textContent = `
            /* Phase 29: Staging Bar */
            .staging-bar {
                display: flex;
                align-items: center;
                justify-content: space-between;
                padding: 6px 12px;
                background: rgba(14, 17, 23, 0.95);
                border-top: 1px solid rgba(56, 189, 248, 0.2);
                border-bottom: 1px solid rgba(255, 255, 255, 0.05);
                backdrop-filter: blur(8px);
                z-index: 50;
                transition: all 0.25s ease;
                min-height: 32px;
                max-height: 36px;
                width: 100%;
                box-sizing: border-box;
                flex-shrink: 0;
            }
            .staging-bar.hidden {
                display: none !important;
            }
            .staging-bar-left {
                display: flex;
                align-items: center;
                gap: 8px;
                font-size: 13px;
                color: #94a3b8;
            }
            .staging-bar-left i {
                color: #38bdf8;
                font-size: 14px;
            }
            .staging-bar-count {
                color: #e2e8f0;
                font-weight: 600;
            }
            .staging-bar-right {
                display: flex;
                align-items: center;
                gap: 8px;
            }
            .staging-bar-btn {
                padding: 4px 12px;
                border-radius: 4px;
                font-size: 12px;
                font-weight: 600;
                cursor: pointer;
                transition: all 0.15s ease;
                border: 1px solid transparent;
            }
            .staging-bar-accept-all {
                background: rgba(34, 197, 94, 0.15);
                color: #4ade80;
                border-color: rgba(34, 197, 94, 0.3);
            }
            .staging-bar-accept-all:hover:not(:disabled) {
                background: rgba(34, 197, 94, 0.25);
                border-color: rgba(34, 197, 94, 0.5);
            }
            .staging-bar-reject-all {
                background: rgba(239, 68, 68, 0.1);
                color: #f87171;
                border-color: rgba(239, 68, 68, 0.2);
            }
            .staging-bar-reject-all:hover:not(:disabled) {
                background: rgba(239, 68, 68, 0.2);
                border-color: rgba(239, 68, 68, 0.4);
            }
            .staging-bar-btn:disabled {
                opacity: 0.4;
                cursor: not-allowed;
            }
            /* Staged diff widget pulsing border */
            .diff-widget.diff-staged {
                border-color: rgba(139, 92, 246, 0.4) !important;
                box-shadow: 0 0 0 1px rgba(139, 92, 246, 0.15);
            }
            .diff-widget.diff-staged .diff-header {
                background: rgba(139, 92, 246, 0.08) !important;
            }
            /* Staging bar slide animation */
            @keyframes staging-bar-slide-in {
                from { transform: translateY(100%); opacity: 0; }
                to { transform: translateY(0); opacity: 1; }
            }
            .staging-bar-animate-in {
                animation: staging-bar-slide-in 0.25s ease forwards;
            }
        `;
        document.head.appendChild(style);
    }

    // ─── DOM ────────────────────────────────────────────────────────
    function _createBar() {
        if (_barEl) return _barEl;

        _barEl = document.createElement('div');
        _barEl.id = 'staging-bar';
        _barEl.className = 'staging-bar hidden';
        _barEl.innerHTML =
            '<div class="staging-bar-left">' +
                '<i class="fa-solid fa-code-branch"></i>' +
                '<span class="staging-bar-count" id="staging-bar-count">0 files with changes</span>' +
            '</div>' +
            '<div class="staging-bar-right">' +
                '<button class="staging-bar-btn staging-bar-reject-all" id="staging-bar-reject-all" title="Reject all pending changes">Reject All</button>' +
                '<button class="staging-bar-btn staging-bar-accept-all" id="staging-bar-accept-all" title="Accept all pending changes">Accept All</button>' +
            '</div>';

        // Insert between the chat area and the input area.
        // Phase 24 wraps #chat-history inside #scroll-manager-wrapper.
        // The bar must go AFTER the wrapper (not inside it) so it stays
        // visible outside the scrollable region.
        var wrapper = document.getElementById('scroll-manager-wrapper');
        var chatHistory = document.getElementById('chat-history');
        var anchor = wrapper || chatHistory;
        if (anchor && anchor.nextElementSibling) {
            anchor.parentNode.insertBefore(_barEl, anchor.nextElementSibling);
        } else if (anchor && anchor.parentNode) {
            anchor.parentNode.appendChild(_barEl);
        } else {
            // Last resort fallback
            document.body.appendChild(_barEl);
        }

        _countEl = _barEl.querySelector('#staging-bar-count');

        // Wire button handlers
        _barEl.querySelector('#staging-bar-accept-all').addEventListener('click', _onAcceptAll);
        _barEl.querySelector('#staging-bar-reject-all').addEventListener('click', _onRejectAll);

        return _barEl;
    }

    // ─── Actions ────────────────────────────────────────────────────
    async function _onAcceptAll() {
        // Accept All is non-destructive: files are written to disk and the AI
        // continues generating.  Do NOT stop the stream here — only Reject All
        // needs to stop the stream (rejected changes invalidate the ongoing
        // generation context).

        var keys = Object.keys(_pendingFiles);
        if (keys.length === 0) return;

        // BUG 27 FIX: Robust session ID resolution with fallback chain
        var sessionId = _pendingFiles[keys[0]].sessionId;
        if (!sessionId && window.activeAgenticSessionId) {
            sessionId = window.activeAgenticSessionId;
            console.warn('[StagingManager] Accept: session ID fallback to activeAgenticSessionId:', sessionId);
        }
        if (!sessionId) {
            console.error('[StagingManager] No session ID available for accept');
            if (typeof window.showToast === 'function') {
                window.showToast('Accept failed: no active session', 'error');
            }
            return;
        }

        // Snapshot: capture current staged widgets BEFORE the async call.
        // Any widgets added by the AI during the await belong to a new batch
        // and must NOT be marked as confirmed by this accept-all round.
        var stagedWidgets = Array.from(document.querySelectorAll('.diff-widget.diff-staged'));

        var btn = _barEl.querySelector('#staging-bar-accept-all');
        btn.disabled = true;
        btn.textContent = 'Accepting...';

        try {
            var response = await fetch('/api/staging/accept', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ session_id: sessionId, chat: window.currentChat || 'default.json' })
            });
            var data = await response.json();
            if (data.ok) {
                // Remove ONLY the snapshotted keys from _pendingFiles.
                // Files added by addFile() during the await are preserved.
                for (var i = 0; i < keys.length; i++) {
                    delete _pendingFiles[keys[i]];
                }
                // Update ONLY snapshotted widgets — new ones stay staged
                var undoMap = data.undo_map || {};
                var undoMapByCallId = data.undo_map_by_call_id || {};
                var acceptedRecords = Array.isArray(data.accepted_records) ? data.accepted_records : [];
                var acceptedByCallId = {};
                for (var r = 0; r < acceptedRecords.length; r++) {
                    var rec = acceptedRecords[r] || {};
                    if (rec.call_id) acceptedByCallId[rec.call_id] = rec;
                }
                stagedWidgets.forEach(function (w) {
                    var acceptBtn = w.querySelector('.diff-accept-btn');
                    if (acceptBtn) {
                        acceptBtn.disabled = true;
                        acceptBtn.classList.add('diff-btn-done');
                        acceptBtn.textContent = '✓ Confirmed';
                    }
                    // Phase 29: Convert reject button to checkpoint-based Undo
                    var rejectBtn = w.querySelector('.diff-reject-btn');
                    var wFilepath = w.dataset.stagingFilepath || w.dataset.filepath || '';
                    var wCallId = '';
                    if (acceptBtn && acceptBtn.dataset) {
                        wCallId = acceptBtn.dataset.callId || '';
                    }
                    if (!wCallId && rejectBtn && rejectBtn.dataset) {
                        wCallId = rejectBtn.dataset.callId || '';
                    }

                    var undoInfo = (wCallId && (undoMapByCallId[wCallId] || acceptedByCallId[wCallId])) || undoMap[wFilepath] || {};
                    var _flushKey = _normalizePath(wFilepath);
                    if (_flushKey) {
                        var _undoMeta = {
                            filepath: _flushKey,
                            resolved_path: undoInfo.resolved_path || '',
                            checkpoint_msg_id: undoInfo.checkpoint_msg_id || wCallId || '',
                            call_id: wCallId || '',
                        };
                        if (wCallId) {
                            window._stagingFlushDataByCallId = window._stagingFlushDataByCallId || {};
                            window._stagingFlushDataByCallId[wCallId] = _undoMeta;
                        }
                        window._stagingFlushData = window._stagingFlushData || {};
                        window._stagingFlushData[_flushKey] = _undoMeta;
                        if (window._diffRevertedFiles) { Object.keys(window._diffRevertedFiles).forEach(function(k) { if (k === _flushKey || k.startsWith(_flushKey + '::')) delete window._diffRevertedFiles[k]; }); }
                        if (window._reapplyCache) { Object.keys(window._reapplyCache).forEach(function(k) { if (k === _flushKey || k.startsWith(_flushKey + '::')) delete window._reapplyCache[k]; }); }
                        try { var _lsr = JSON.parse(localStorage.getItem('diffRevertedFiles') || '{}'); var _lsrCh = false; Object.keys(_lsr).forEach(function(k) { if (k === _flushKey || k.startsWith(_flushKey + '::')) { delete _lsr[k]; _lsrCh = true; } }); if (_lsrCh) localStorage.setItem('diffRevertedFiles', JSON.stringify(_lsr)); } catch(_) {}
                        try { var _lsrRa = JSON.parse(localStorage.getItem('reapplyCache') || '{}'); var _lsrRaCh = false; Object.keys(_lsrRa).forEach(function(k) { if (k === _flushKey || k.startsWith(_flushKey + '::')) { delete _lsrRa[k]; _lsrRaCh = true; } }); if (_lsrRaCh) localStorage.setItem('reapplyCache', JSON.stringify(_lsrRa)); } catch(_) {}
                    }
                });
                // BUG-11f: Persist accepted state to localStorage (after all widgets processed)
                if (typeof window._persistStagingFlush === 'function') window._persistStagingFlush();
                stagedWidgets.forEach(function (w) {
                    var acceptBtn = w.querySelector('.diff-accept-btn');
                    var rejectBtn = w.querySelector('.diff-reject-btn');
                    var wFilepath = w.dataset.stagingFilepath || w.dataset.filepath || '';
                    var wCallId = '';
                    if (acceptBtn && acceptBtn.dataset) wCallId = acceptBtn.dataset.callId || '';
                    if (!wCallId && rejectBtn && rejectBtn.dataset) wCallId = rejectBtn.dataset.callId || '';
                    var undoInfo = (wCallId && (undoMapByCallId[wCallId] || acceptedByCallId[wCallId])) || undoMap[wFilepath] || {};
                    if (rejectBtn && undoInfo.resolved_path) {
                        rejectBtn.disabled = false;
                        rejectBtn.textContent = '↩ Undo';
                        rejectBtn.title = 'Undo: revert file to pre-change state via checkpoint';
                        delete rejectBtn.dataset.staged;
                        rejectBtn.dataset.resolvedPath = undoInfo.resolved_path;
                        rejectBtn.dataset.checkpointMsgId = undoInfo.checkpoint_msg_id || '';
                    } else if (rejectBtn) {
                        rejectBtn.disabled = true;
                    }
                    w.classList.add('diff-accepted');
                    w.classList.remove('diff-staged');
                    if (!w.querySelector('.diff-status-overlay')) {
                        var status = document.createElement('div');
                        status.className = 'diff-status-overlay diff-status-accepted';
                        status.textContent = '✓ Written to disk';
                        w.appendChild(status);
                    }
                });
                if (typeof window.showToast === 'function') {
                    window.showToast('Accepted ' + (data.accepted_count || keys.length) + ' file(s)', 'success');
                }
                // Phase 30: Refresh file explorer + editor after bulk accept.
                // Pass active editor file so content reloads if it was modified.
                var _activeTab = document.getElementById('active-tab-name');
                var _activeFile = _activeTab ? _activeTab.getAttribute('data-full-path') : null;
                if (typeof window.refreshUI === 'function') window.refreshUI(_activeFile);
            } else {
                if (typeof window.showToast === 'function') {
                    window.showToast(data.error || 'Accept all failed', 'error');
                }
            }
        } catch (err) {
            console.error('[StagingManager] Accept all failed:', err);
            if (typeof window.showToast === 'function') {
                window.showToast('Accept all request failed', 'error');
            }
        }

        btn.disabled = false;
        btn.textContent = 'Accept All';
        _updateBar();
    }

    async function _onRejectAll() {
        // Phase 30.5: If streaming is active, stop it first then reject (Cascade parity)
        if (_isStreaming) {
            if (typeof window.stopGeneration === 'function') {
                window.stopGeneration();
            } else if (typeof window.stopAgenticStreaming === 'function') {
                window.stopAgenticStreaming();
            }
            // Wait for stop to propagate to backend before rejecting.
            // 600ms allows the backend to mark stop_requested in session metadata,
            // which prevents the auto-accept-on-completion race condition.
            await new Promise(function (r) { setTimeout(r, 600); });
            _isStreaming = false;
            _updateBar();
        }

        var keys = Object.keys(_pendingFiles);
        if (keys.length === 0) return;

        // BUG 27 FIX: Robust session ID resolution with fallback chain.
        // Priority: (1) StagingManager's stored sessionId, (2) window.activeAgenticSessionId (app.js)
        var sessionId = _pendingFiles[keys[0]].sessionId;
        if (!sessionId && window.activeAgenticSessionId) {
            sessionId = window.activeAgenticSessionId;
            console.warn('[StagingManager] Session ID fallback to activeAgenticSessionId:', sessionId);
        }
        if (!sessionId) {
            console.error('[StagingManager] No session ID available for reject');
            if (typeof window.showToast === 'function') {
                window.showToast('Reject failed: no active session', 'error');
            }
            return;
        }

        // Snapshot staged widgets before async call (same pattern as Accept All)
        var stagedWidgets = Array.from(document.querySelectorAll('.diff-widget.diff-staged'));

        var btn = _barEl.querySelector('#staging-bar-reject-all');
        btn.disabled = true;
        btn.textContent = 'Rejecting...';

        try {
            var response = await fetch('/api/staging/reject', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ session_id: sessionId })
            });
            var data = await response.json();
            if (data.ok) {
                // Remove ONLY the snapshotted keys from _pendingFiles
                for (var i = 0; i < keys.length; i++) {
                    delete _pendingFiles[keys[i]];
                }
                // Update ONLY snapshotted widgets
                stagedWidgets.forEach(function (w) {
                    var rejectBtn = w.querySelector('.diff-reject-btn');
                    if (rejectBtn && !rejectBtn.disabled) {
                        rejectBtn.disabled = true;
                        rejectBtn.classList.add('diff-btn-reverted');
                        rejectBtn.textContent = '✗ Reverted';
                    }
                    var acceptBtn = w.querySelector('.diff-accept-btn');
                    if (acceptBtn) acceptBtn.disabled = true;
                    w.classList.add('diff-reverted');
                    w.classList.remove('diff-staged');
                    if (!w.querySelector('.diff-status-overlay')) {
                        var status = document.createElement('div');
                        status.className = 'diff-status-overlay diff-status-reverted';
                        status.textContent = '✗ Change discarded';
                        w.appendChild(status);
                    }
                });
                if (typeof window.showToast === 'function') {
                    window.showToast('Rejected ' + (data.rejected_count || keys.length) + ' file(s)', 'info');
                }
                // Phase 30: Refresh file explorer + editor after bulk reject.
                // Created files were never on disk; modified files are unchanged.
                // Pass active editor file so content reloads to original state.
                var _activeTab2 = document.getElementById('active-tab-name');
                var _activeFile2 = _activeTab2 ? _activeTab2.getAttribute('data-full-path') : null;
                if (typeof window.refreshUI === 'function') window.refreshUI(_activeFile2);
            } else {
                if (typeof window.showToast === 'function') {
                    window.showToast(data.error || 'Reject all failed', 'error');
                }
            }
        } catch (err) {
            console.error('[StagingManager] Reject all failed:', err);
            if (typeof window.showToast === 'function') {
                window.showToast('Reject all request failed', 'error');
            }
        }

        btn.disabled = false;
        btn.textContent = 'Reject All';
        _updateBar();
    }

    // ─── Path Normalization ────────────────────────────────────────
    // Backend normalizes staging keys to relative forward-slash paths.
    // Frontend must match to avoid addFile/onAutoAccept key mismatch.
    function _normalizePath(fp) {
        if (!fp) return '';
        // Convert backslashes, strip leading ./ or ./
        var s = fp.replace(/\\/g, '/');
        s = s.replace(/^\.\//g, '');
        return s;
    }

    // ─── State Management ───────────────────────────────────────────
    function _updateFileStatus(filepath, status) {
        if (status === 'accepted' || status === 'rejected') {
            var key = _normalizePath(filepath);
            // Direct match
            if (_pendingFiles[key]) {
                delete _pendingFiles[key];
            } else {
                // Fallback: match by basename for absolute vs relative path mismatches
                var basename = key.split('/').pop();
                var pendingKeys = Object.keys(_pendingFiles);
                for (var i = 0; i < pendingKeys.length; i++) {
                    var pk = pendingKeys[i];
                    if (pk === key || pk.split('/').pop() === basename) {
                        delete _pendingFiles[pk];
                        break;
                    }
                }
            }
        }
    }

    function _updateBar() {
        if (!_barEl) return;

        var count = Object.keys(_pendingFiles).length;
        if (_countEl) {
            _countEl.textContent = count + ' file' + (count !== 1 ? 's' : '') + ' with changes';
        }

        if (count > 0) {
            _barEl.classList.remove('hidden');
            if (!_barEl.classList.contains('staging-bar-animate-in')) {
                _barEl.classList.add('staging-bar-animate-in');
            }
        } else {
            _barEl.classList.add('hidden');
            _barEl.classList.remove('staging-bar-animate-in');
        }

        // Phase 30.5: Buttons remain enabled during streaming (Cascade parity).
        // Clicking either will stop the stream first, then execute the action.
        var rejectBtn = _barEl.querySelector('#staging-bar-reject-all');
        if (rejectBtn) {
            rejectBtn.disabled = false;
            rejectBtn.title = _isStreaming
                ? 'Stop generation & reject all pending changes'
                : 'Reject all pending changes';
        }
        var acceptBtn = _barEl.querySelector('#staging-bar-accept-all');
        if (acceptBtn) {
            acceptBtn.disabled = false;
            acceptBtn.title = 'Accept all pending changes';
        }
    }

    // ─── Public API ─────────────────────────────────────────────────

    function init(containerSelector) {
        if (_initialized) return;
        _initialized = true;
        _containerSelector = containerSelector || '#chat-history';
        _injectCSS();
        _createBar();
        console.log('📦 [Phase 29] StagingManager initialized');
    }

    function addFile(filepath, sessionId, changeType, stats) {
        var key = _normalizePath(filepath);
        _pendingFiles[key] = {
            sessionId: sessionId || '',
            changeType: changeType || 'modify',
            stats: stats || { additions: 0, deletions: 0 }
        };

        // Auto / Semi-Auto Mode: immediately accept the staged change without showing the bar
        // Both modes auto-accept file edits; only Auto also auto-accepts terminals & customizations
        if (!window._suppressStagingAutoAccept && (window.interactionMode === 'auto' || window.interactionMode === 'semiauto') && sessionId) {
            var autoKey = key;
            var autoSessionId = sessionId;
            // Find the newest staged widget for this file to get call_id
            var widgets = document.querySelectorAll('.diff-widget.diff-staged');
            var targetWidget = null;
            for (var i = widgets.length - 1; i >= 0; i--) {
                var fp = widgets[i].getAttribute('data-filepath') || '';
                if (_normalizePath(fp) === autoKey) {
                    targetWidget = widgets[i];
                    break;
                }
            }
            var callId = targetWidget
                ? (targetWidget.querySelector('.diff-accept-btn') || {}).dataset
                    ? (targetWidget.querySelector('.diff-accept-btn') || {}).dataset.callId || ''
                    : ''
                : '';

            var modeLabel = window.interactionMode === 'auto' ? 'Auto Mode' : 'Semi-Auto';
            console.log('⚡ [' + modeLabel + '] Auto-accepting staged file:', autoKey);
            fetch('/api/staging/accept', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    session_id: autoSessionId,
                    filepath: autoKey,
                    call_id: callId,
                    chat: window.currentChat || 'default.json'
                })
            }).then(function (resp) { return resp.json(); })
            .then(function (data) {
                if (data.ok) {
                    delete _pendingFiles[autoKey];
                    // BUG-11 FIX: Cache undo metadata so streaming-engine done handler
                    // can re-apply markAutoAccepted after SequentialRenderer re-render.
                    // staging_flush SSE won't fire if all files are already accepted.
                    var _undoMeta = {
                        filepath: autoKey,
                        resolved_path: data.resolved_path || '',
                        checkpoint_msg_id: data.checkpoint_msg_id || callId || '',
                        call_id: callId || '',
                    };
                    if (callId) {
                        if (!window._stagingFlushDataByCallId) window._stagingFlushDataByCallId = {};
                        window._stagingFlushDataByCallId[callId] = _undoMeta;
                    }
                    if (autoKey) {
                        if (!window._stagingFlushData) window._stagingFlushData = {};
                        window._stagingFlushData[autoKey] = _undoMeta;
                        // BUG-11e: Clear all composite keys matching this filepath — new accept supersedes old undo
                        if (window._diffRevertedFiles) { Object.keys(window._diffRevertedFiles).forEach(function(k) { if (k === autoKey || k.startsWith(autoKey + '::')) delete window._diffRevertedFiles[k]; }); }
                        if (window._reapplyCache) { Object.keys(window._reapplyCache).forEach(function(k) { if (k === autoKey || k.startsWith(autoKey + '::')) delete window._reapplyCache[k]; }); }
                        try { var _lsr = JSON.parse(localStorage.getItem('diffRevertedFiles') || '{}'); var _lsrCh = false; Object.keys(_lsr).forEach(function(k) { if (k === autoKey || k.startsWith(autoKey + '::')) { delete _lsr[k]; _lsrCh = true; } }); if (_lsrCh) localStorage.setItem('diffRevertedFiles', JSON.stringify(_lsr)); } catch(_) {}
                        try { var _lsrRa = JSON.parse(localStorage.getItem('reapplyCache') || '{}'); var _lsrRaCh = false; Object.keys(_lsrRa).forEach(function(k) { if (k === autoKey || k.startsWith(autoKey + '::')) { delete _lsrRa[k]; _lsrRaCh = true; } }); if (_lsrRaCh) localStorage.setItem('reapplyCache', JSON.stringify(_lsrRa)); } catch(_) {}
                    }
                    // BUG-11f: Persist accepted state to localStorage
                    if (typeof window._persistStagingFlush === 'function') window._persistStagingFlush();
                    // Update widget visuals
                    if (targetWidget) {
                        targetWidget.classList.remove('diff-staged', 'diff-reverted'); // BUG-11d: clear stale revert
                        targetWidget.classList.add('diff-accepted');
                        var btn = targetWidget.querySelector('.diff-accept-btn');
                        if (btn) {
                            btn.classList.add('diff-btn-done');
                            btn.disabled = true;
                            btn.textContent = '⚡ Auto';
                        }
                        var existingOvl = targetWidget.querySelector('.diff-status-overlay');
                        if (existingOvl) existingOvl.remove();
                        var statusEl = document.createElement('div');
                        statusEl.className = 'diff-status-overlay diff-status-accepted';
                        statusEl.textContent = '⚡ Auto-accepted';
                        targetWidget.appendChild(statusEl);
                    }
                    _updateBar();
                    if (typeof window.showToast === 'function') {
                        window.showToast('⚡ Auto-accepted: ' + autoKey.split('/').pop(), 'success');
                    }
                    if (typeof window.refreshUI === 'function') window.refreshUI(autoKey);
                } else {
                    // Accept failed — keep in pending (bar will show)
                    console.warn('[' + modeLabel + '] Accept failed:', data.error || data.message);
                    _updateBar();
                }
            }).catch(function (err) {
                console.error('[' + modeLabel + '] Accept request failed:', err);
                _updateBar();
            });
            return; // Don't show the bar — async accept in flight
        }

        _updateBar();
    }

    function removeFile(filepath) {
        delete _pendingFiles[_normalizePath(filepath)];
        _updateBar();
    }

    function updateFile(filepath, status) {
        _updateFileStatus(filepath, status);
        _updateBar();
    }

    function getCount() {
        return Object.keys(_pendingFiles).length;
    }

    function getPendingFiles() {
        return Object.keys(_pendingFiles);
    }

    // Phase 30.5: Get metadata for a specific pending file (session_id, changeType, stats)
    // Returns null if the file is not pending. Used by openFileInEditor() for diff view.
    function getFileInfo(filepath) {
        if (!filepath) return null;
        var key = _normalizePath(filepath);
        // Direct match
        if (_pendingFiles[key]) return _pendingFiles[key];
        // Fallback: basename match (handles absolute vs relative path differences)
        var basename = key.split('/').pop();
        var pendingKeys = Object.keys(_pendingFiles);
        for (var i = 0; i < pendingKeys.length; i++) {
            var pk = pendingKeys[i];
            if (pk.split('/').pop() === basename) return _pendingFiles[pk];
        }
        return null;
    }

    function setStreaming(streaming) {
        _isStreaming = !!streaming;
        _updateBar();
        // Phase 30.5: Individual reject buttons remain enabled during streaming (Cascade parity).
        // Users can reject individual files at any time — no streaming guard needed.
    }

    function show() {
        if (_barEl) _barEl.classList.remove('hidden');
    }

    function hide() {
        if (_barEl) _barEl.classList.add('hidden');
    }

    function reset() {
        _pendingFiles = {};
        _updateBar();
    }

    function destroy() {
        if (_barEl && _barEl.parentNode) {
            _barEl.parentNode.removeChild(_barEl);
        }
        _barEl = null;
        _countEl = null;
        _pendingFiles = {};
        _initialized = false;
        _isStreaming = false;
    }

    // Phase 29.1: Bulk auto-accept handler for staging_flush events
    function onAutoAccept(acceptedCount, acceptedFiles) {
        if (!acceptedFiles || acceptedFiles.length === 0) return;
        for (var i = 0; i < acceptedFiles.length; i++) {
            _updateFileStatus(acceptedFiles[i], 'accepted');
        }
        _updateBar();
        console.log('[StagingManager] Auto-accepted ' + acceptedCount + ' files');
    }

    // ─── Expose ─────────────────────────────────────────────────────
    return {
        init: init,
        addFile: addFile,
        removeFile: removeFile,
        updateFile: updateFile,
        getCount: getCount,
        getPendingFiles: getPendingFiles,
        getFileInfo: getFileInfo,
        setStreaming: setStreaming,
        show: show,
        hide: hide,
        reset: reset,
        destroy: destroy,
        onAutoAccept: onAutoAccept,
    };
})();

window.StagingManager = StagingManager;
