/**
 * T9.0 Phase B.2 — Autopilot Panel
 * ===================================
 * Right-side panel showing autopilot task queue, status, diff preview,
 * and merge/reject action buttons for the human review gate (Invariant D).
 *
 * Architecture:
 * - Fetches state from /api/autopilot/* endpoints
 * - Listens to SSE events (autopilot_review_ready, autopilot_task_update,
 *   autopilot_merged, autopilot_rejected) via window event bus
 * - Panel toggle button in toolbar, badge shows review-pending count
 *
 * Created: T9.0 Phase B.2 — 2026-03-21
 */

'use strict';

// ═══════════════════════════════════════════════════════════════════
// State
// ═══════════════════════════════════════════════════════════════════

let _panelOpen = false;
let _tasks = [];
let _selectedTaskId = null;
let _diffCache = {};      // task_id -> diff string
let _pollInterval = null;

// ═══════════════════════════════════════════════════════════════════
// Status Badge Colors & Icons
// ═══════════════════════════════════════════════════════════════════

const STATUS_CONFIG = {
    next:        { label: 'Queued',      bg: 'bg-blue-600/20',    text: 'text-blue-400',    icon: 'fa-clock' },
    blocked:     { label: 'Blocked',     bg: 'bg-gray-600/20',    text: 'text-gray-400',    icon: 'fa-lock' },
    in_progress: { label: 'Running',     bg: 'bg-amber-600/20',   text: 'text-amber-400',   icon: 'fa-spinner fa-spin' },
    review:      { label: 'Review',      bg: 'bg-purple-600/20',  text: 'text-purple-400',  icon: 'fa-eye' },
    merged:      { label: 'Merged',      bg: 'bg-green-600/20',   text: 'text-green-400',   icon: 'fa-check-circle' },
    failed:      { label: 'Failed',      bg: 'bg-red-600/20',     text: 'text-red-400',     icon: 'fa-times-circle' },
    rejected:    { label: 'Rejected',    bg: 'bg-red-600/20',     text: 'text-red-300',     icon: 'fa-ban' },
};

// ═══════════════════════════════════════════════════════════════════
// Panel Toggle
// ═══════════════════════════════════════════════════════════════════

function toggleAutopilotPanel() {
    const panel = document.getElementById('autopilot-panel');
    const btn = document.getElementById('toggle-autopilot');
    if (!panel) return;

    if (_panelOpen) {
        panel.classList.add('translate-x-full');
        if (btn) { btn.classList.remove('bg-cyan-500'); btn.classList.add('bg-cyan-600'); }
        _panelOpen = false;
        _stopPolling();
    } else {
        panel.classList.remove('translate-x-full');
        if (btn) { btn.classList.remove('bg-cyan-600'); btn.classList.add('bg-cyan-500'); }
        _panelOpen = true;
        refreshAutopilotPanel();
        _startPolling();
    }
}

function closeAutopilotPanel() {
    const panel = document.getElementById('autopilot-panel');
    const btn = document.getElementById('toggle-autopilot');
    if (panel) panel.classList.add('translate-x-full');
    if (btn) { btn.classList.remove('bg-cyan-500'); btn.classList.add('bg-cyan-600'); }
    _panelOpen = false;
    _stopPolling();
}

// ═══════════════════════════════════════════════════════════════════
// Data Fetching
// ═══════════════════════════════════════════════════════════════════

async function refreshAutopilotPanel() {
    const content = document.getElementById('autopilot-task-list');
    if (!content) return;

    try {
        const resp = await fetch('/api/autopilot/queue');
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        _tasks = await resp.json();
        _renderTaskList();
        _updateBadge();
        _updateQueueCount();
    } catch (e) {
        console.error('[Autopilot Panel] Fetch error:', e);
        content.innerHTML = '<div class="text-center text-red-400 py-6 text-xs">Failed to load queue</div>';
    }
}

async function _fetchDiff(taskId) {
    if (_diffCache[taskId]) return _diffCache[taskId];
    try {
        const resp = await fetch(`/api/autopilot/diff/${encodeURIComponent(taskId)}`);
        if (!resp.ok) return null;
        const data = await resp.json();
        if (data.ok) {
            _diffCache[taskId] = data;
            return data;
        }
    } catch (e) {
        console.error('[Autopilot Panel] Diff fetch error:', e);
    }
    return null;
}

// ═══════════════════════════════════════════════════════════════════
// Rendering — Task List
// ═══════════════════════════════════════════════════════════════════

function _renderTaskList() {
    const content = document.getElementById('autopilot-task-list');
    if (!content) return;

    if (_tasks.length === 0) {
        content.innerHTML = `
            <div class="text-center text-gray-500 py-8">
                <i class="fa-solid fa-robot text-3xl mb-2 text-cyan-400/30"></i>
                <p class="text-xs">No autopilot tasks</p>
                <p class="text-[10px] text-gray-600 mt-1">Import tasks from an implementation plan</p>
                <button onclick="window._autopilotImportPlan()"
                    class="mt-3 text-[11px] px-3 py-1 rounded bg-cyan-600/40 text-cyan-300 hover:bg-cyan-600/60 transition-colors">
                    <i class="fa-solid fa-file-import mr-1"></i> Import Plan
                </button>
            </div>`;
        return;
    }

    // Sort: review first, then in_progress, then next, then rest
    const priority = { review: 0, in_progress: 1, next: 2, blocked: 3, failed: 4, rejected: 5, merged: 6 };
    const sorted = [..._tasks].sort((a, b) => (priority[a.status] ?? 99) - (priority[b.status] ?? 99));

    content.innerHTML = sorted.map(t => _renderTaskRow(t)).join('');
}

function _renderTaskRow(task) {
    const cfg = STATUS_CONFIG[task.status] || STATUS_CONFIG.next;
    const isSelected = task.id === _selectedTaskId;
    const selectedCls = isSelected ? 'ring-1 ring-cyan-500/50 bg-[#1e1e20]' : '';
    const isReview = task.status === 'review';

    return `
        <div class="px-2 py-2 rounded hover:bg-cyan-500/5 cursor-pointer transition-colors ${selectedCls}"
             onclick="window._autopilotSelectTask('${_esc(task.id)}')" data-task-id="${_esc(task.id)}">
            <div class="flex items-center justify-between">
                <div class="flex items-center gap-2 min-w-0 flex-1">
                    <i class="fa-solid ${cfg.icon} ${cfg.text} text-xs flex-shrink-0"></i>
                    <span class="text-sm text-gray-200 truncate">${_esc(task.title)}</span>
                </div>
                <span class="${cfg.bg} ${cfg.text} text-[10px] px-1.5 py-0.5 rounded-full font-medium flex-shrink-0">${cfg.label}</span>
            </div>
            ${isReview ? `
            <div class="flex gap-1.5 mt-1.5 pl-5">
                <button onclick="event.stopPropagation(); window._autopilotViewDiff('${_esc(task.id)}')"
                    class="text-[10px] px-2 py-0.5 rounded bg-purple-600/30 text-purple-300 hover:bg-purple-600/50 transition-colors">
                    <i class="fa-solid fa-code-compare mr-0.5"></i> Diff
                </button>
                <button onclick="event.stopPropagation(); window._autopilotMerge('${_esc(task.id)}')"
                    class="text-[10px] px-2 py-0.5 rounded bg-green-600/30 text-green-300 hover:bg-green-600/50 transition-colors">
                    <i class="fa-solid fa-code-merge mr-0.5"></i> Merge
                </button>
                <button onclick="event.stopPropagation(); window._autopilotReject('${_esc(task.id)}')"
                    class="text-[10px] px-2 py-0.5 rounded bg-red-600/30 text-red-300 hover:bg-red-600/50 transition-colors">
                    <i class="fa-solid fa-times mr-0.5"></i> Reject
                </button>
            </div>` : ''}
            ${task.id === _selectedTaskId ? _renderTaskDetail(task) : ''}
        </div>`;
}

function _renderTaskDetail(task) {
    const scope = task.scope || 'backend';
    const branch = task.branch || '—';
    const files = (task.files || []).join(', ') || '—';
    const doneWhen = task.done_when || '—';

    return `
        <div class="mt-2 pl-5 text-[10px] text-gray-400 space-y-0.5 border-t border-[#27272a] pt-1.5">
            <div><span class="text-gray-500">Scope:</span> ${_esc(scope)}</div>
            <div><span class="text-gray-500">Branch:</span> <code class="text-cyan-400/80">${_esc(branch)}</code></div>
            <div><span class="text-gray-500">Files:</span> ${_esc(files)}</div>
            <div><span class="text-gray-500">Done when:</span> ${_esc(doneWhen)}</div>
            ${task.retry_count > 0 ? `<div><span class="text-gray-500">Retries:</span> <span class="text-amber-400">${task.retry_count}</span></div>` : ''}
        </div>`;
}

// ═══════════════════════════════════════════════════════════════════
// Rendering — Diff Preview
// ═══════════════════════════════════════════════════════════════════

function _renderDiffView(diffData) {
    const detail = document.getElementById('autopilot-detail');
    if (!detail) return;

    const lines = (diffData.diff || '').split('\n');
    const rendered = lines.map(line => {
        if (line.startsWith('+') && !line.startsWith('+++')) {
            return `<div class="text-green-400 bg-green-900/10">${_esc(line)}</div>`;
        }
        if (line.startsWith('-') && !line.startsWith('---')) {
            return `<div class="text-red-400 bg-red-900/10">${_esc(line)}</div>`;
        }
        if (line.startsWith('@@')) {
            return `<div class="text-cyan-400/60">${_esc(line)}</div>`;
        }
        if (line.startsWith('diff ')) {
            return `<div class="text-purple-400 font-semibold mt-2">${_esc(line)}</div>`;
        }
        return `<div class="text-gray-400">${_esc(line)}</div>`;
    }).join('');

    detail.innerHTML = `
        <div class="p-2 border-t border-[#27272a]">
            <div class="flex items-center justify-between mb-2">
                <span class="text-xs text-gray-300 font-semibold">
                    <i class="fa-solid fa-code-compare text-purple-400 mr-1"></i>Diff Preview
                </span>
                <button onclick="document.getElementById('autopilot-detail').innerHTML=''"
                    class="text-[10px] text-gray-500 hover:text-gray-300">
                    <i class="fa-solid fa-times"></i>
                </button>
            </div>
            <pre class="text-[10px] font-mono leading-relaxed overflow-auto max-h-[50vh] bg-[#0d0d0f] rounded p-2 border border-[#27272a]">${rendered}</pre>
            ${diffData.stat ? `<pre class="text-[10px] text-gray-500 mt-1 font-mono">${_esc(diffData.stat)}</pre>` : ''}
        </div>`;
    detail.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
}

// ═══════════════════════════════════════════════════════════════════
// Actions
// ═══════════════════════════════════════════════════════════════════

window._autopilotImportPlan = function() {
    if (typeof window.openFilePicker !== 'function') {
        // Fallback if file picker not loaded
        const filePath = prompt('Path to implementation plan (.md file):');
        if (filePath && filePath.trim()) _doImportPlan(filePath.trim());
        return;
    }
    window.openFilePicker({
        title: 'Import Implementation Plan',
        extensions: ['.md'],
        onSelect: function(filePath) { _doImportPlan(filePath); },
    });
};

async function _doImportPlan(filePath) {
    const detail = document.getElementById('autopilot-detail');
    if (detail) detail.innerHTML = '<div class="p-4 text-center"><i class="fa-solid fa-spinner fa-spin text-cyan-400"></i><span class="ml-2 text-xs text-gray-400">Parsing plan...</span></div>';

    try {
        const resp = await fetch('/api/autopilot/import', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ path: filePath }),
        });
        const data = await resp.json();

        if (data.ok) {
            const msg = `Imported ${data.imported_count} task(s) from "${data.plan_title || filePath}"` +
                (data.skipped_count ? ` (${data.skipped_count} skipped — already in queue)` : '');
            if (typeof window.showToast === 'function') window.showToast(msg, 'success');
            if (detail) detail.innerHTML = '';
            refreshAutopilotPanel();
        } else {
            const warn = (data.warnings || []).join('; ') || 'No tasks found in plan';
            if (typeof window.showToast === 'function') window.showToast(`Import failed: ${warn}`, 'error');
            if (detail) detail.innerHTML = `<div class="p-2 text-xs text-red-400">${_esc(warn)}</div>`;
        }
    } catch (e) {
        console.error('[Autopilot] Import error:', e);
        if (typeof window.showToast === 'function') window.showToast('Import request failed', 'error');
        if (detail) detail.innerHTML = '';
    }
}

window._autopilotSelectTask = function(taskId) {
    _selectedTaskId = (_selectedTaskId === taskId) ? null : taskId;
    _renderTaskList();
};

window._autopilotViewDiff = async function(taskId) {
    const detail = document.getElementById('autopilot-detail');
    if (detail) detail.innerHTML = '<div class="p-4 text-center"><i class="fa-solid fa-spinner fa-spin text-cyan-400"></i></div>';
    const data = await _fetchDiff(taskId);
    if (data) {
        _renderDiffView(data);
    } else {
        if (detail) detail.innerHTML = '<div class="p-2 text-xs text-red-400">Could not load diff</div>';
    }
};

window._autopilotMerge = async function(taskId) {
    if (!confirm(`Merge task "${taskId}" into main? This cannot be undone.`)) return;
    try {
        const resp = await fetch('/api/autopilot/merge', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ task_id: taskId }),
        });
        const data = await resp.json();
        if (data.ok) {
            if (typeof window.showToast === 'function') window.showToast(`Merged ${taskId}`, 'success');
            delete _diffCache[taskId];
            refreshAutopilotPanel();
        } else {
            if (typeof window.showToast === 'function') window.showToast(`Merge failed: ${data.error || 'Unknown error'}`, 'error');
        }
    } catch (e) {
        console.error('[Autopilot] Merge error:', e);
        if (typeof window.showToast === 'function') window.showToast('Merge request failed', 'error');
    }
};

window._autopilotReject = async function(taskId) {
    const reason = prompt('Rejection reason (optional):') || 'Rejected by human reviewer';
    try {
        const resp = await fetch('/api/autopilot/reject', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ task_id: taskId, reason }),
        });
        const data = await resp.json();
        if (data.ok) {
            if (typeof window.showToast === 'function') window.showToast(`Rejected ${taskId}`, 'info');
            delete _diffCache[taskId];
            refreshAutopilotPanel();
        } else {
            if (typeof window.showToast === 'function') window.showToast(`Reject failed: ${data.error || 'Unknown error'}`, 'error');
        }
    } catch (e) {
        console.error('[Autopilot] Reject error:', e);
        if (typeof window.showToast === 'function') window.showToast('Reject request failed', 'error');
    }
};

// ═══════════════════════════════════════════════════════════════════
// Badge
// ═══════════════════════════════════════════════════════════════════

function _updateQueueCount() {
    const badge = document.getElementById('autopilot-queue-count');
    if (badge) badge.textContent = _tasks.length;
}

function _updateBadge() {
    const badge = document.getElementById('autopilot-review-count');
    if (!badge) return;
    const reviewCount = _tasks.filter(t => t.status === 'review').length;
    badge.textContent = reviewCount;
    badge.classList.toggle('hidden', reviewCount === 0);
}

// ═══════════════════════════════════════════════════════════════════
// Polling (when panel is open)
// ═══════════════════════════════════════════════════════════════════

function _startPolling() {
    _stopPolling();
    _pollInterval = setInterval(() => {
        if (_panelOpen) refreshAutopilotPanel();
    }, 10000);
}

function _stopPolling() {
    if (_pollInterval) { clearInterval(_pollInterval); _pollInterval = null; }
}

// ═══════════════════════════════════════════════════════════════════
// SSE Event Listeners (B.3 integration point)
// ═══════════════════════════════════════════════════════════════════

function _handleAutopilotSSE(type, data) {
    switch (type) {
        case 'autopilot_review_ready':
            if (typeof window.showToast === 'function') {
                window.showToast(`Autopilot: "${data.title || data.task_id}" ready for review`, 'info');
            }
            if (typeof window.playNotificationSound === 'function') {
                try { window.playNotificationSound(); } catch (_) {}
            }
            if (_panelOpen) refreshAutopilotPanel();
            else _updateBadgeFromSSE(1);
            break;

        case 'autopilot_merged':
            if (typeof window.showToast === 'function') {
                window.showToast(`Autopilot: "${data.title || data.task_id}" merged`, 'success');
            }
            if (_panelOpen) refreshAutopilotPanel();
            break;

        case 'autopilot_rejected':
            if (typeof window.showToast === 'function') {
                window.showToast(`Autopilot: "${data.title || data.task_id}" rejected`, 'info');
            }
            if (_panelOpen) refreshAutopilotPanel();
            break;

        case 'autopilot_task_update':
            if (_panelOpen) refreshAutopilotPanel();
            break;

        case 'autopilot_error':
            if (typeof window.showToast === 'function') {
                window.showToast(`Autopilot error: ${data.error || data.task_id}`, 'error');
            }
            if (_panelOpen) refreshAutopilotPanel();
            break;
    }
}

function _updateBadgeFromSSE(delta) {
    const badge = document.getElementById('autopilot-review-count');
    if (!badge) return;
    const current = parseInt(badge.textContent || '0', 10);
    const next = Math.max(0, current + delta);
    badge.textContent = next;
    badge.classList.toggle('hidden', next === 0);
}

// ═══════════════════════════════════════════════════════════════════
// Utilities
// ═══════════════════════════════════════════════════════════════════

function _esc(s) {
    return String(s || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

// ═══════════════════════════════════════════════════════════════════
// Global Exports
// ═══════════════════════════════════════════════════════════════════

window.toggleAutopilotPanel = toggleAutopilotPanel;
window.closeAutopilotPanel = closeAutopilotPanel;
window.refreshAutopilotPanel = refreshAutopilotPanel;
window._handleAutopilotSSE = _handleAutopilotSSE;

console.log('✅ [T9.0] Autopilot panel module loaded');

export { toggleAutopilotPanel, closeAutopilotPanel, refreshAutopilotPanel, _handleAutopilotSSE };
