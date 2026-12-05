/**
 * T3.4 — Over Time Mode Auto-Approve Toggle
 * ==========================================
 * Renders the tool-approval toggle into #overtime-approve-toggle container
 * inside the orchestra/Over Time panel footer.
 *
 * State: window.overtimeAutoApprove (bool), persisted to localStorage.
 * The streaming-engine.js payload picks this up as overtime_auto_approve.
 */

'use strict';

// ── State ────────────────────────────────────────────────────────────────────

const _STORAGE_KEY = 'hyperrelay_overtime_auto_approve';
window.overtimeAutoApprove = localStorage.getItem(_STORAGE_KEY) === 'true';

// ── Public API ────────────────────────────────────────────────────────────────

function setOvertimeAutoApprove(enabled) {
    window.overtimeAutoApprove = !!enabled;
    localStorage.setItem(_STORAGE_KEY, enabled ? 'true' : 'false');
    _render();
}

function getOvertimeAutoApprove() {
    return window.overtimeAutoApprove;
}

// ── Render ────────────────────────────────────────────────────────────────────

function _render() {
    const container = document.getElementById('overtime-approve-toggle');
    if (!container) return;

    const isAuto = window.overtimeAutoApprove;

    const manualClass = isAuto
        ? 'px-2 py-1 text-[10px] bg-[#27272a] text-gray-500 hover:text-gray-300 transition-colors cursor-pointer'
        : 'px-2 py-1 text-[10px] bg-cyan-700/80 text-white font-semibold cursor-pointer';
    const autoClass = isAuto
        ? 'px-2 py-1 text-[10px] bg-amber-600/90 text-white font-semibold cursor-pointer'
        : 'px-2 py-1 text-[10px] bg-[#27272a] text-gray-500 hover:text-gray-300 transition-colors cursor-pointer';

    const hint = isAuto
        ? '<span class="text-amber-400/70">All tools auto-approved</span>'
        : '<span class="text-cyan-400/70">Safety gates active</span>';

    container.innerHTML =
        '<div class="flex items-center justify-between">' +
            '<div>' +
                '<span class="text-[10px] text-gray-400 font-semibold uppercase tracking-wide">Tool Approval</span>' +
                '<div class="mt-0.5 text-[9px]">' + hint + '</div>' +
            '</div>' +
            '<div class="flex rounded overflow-hidden border border-[#3f3f46]">' +
                '<button class="' + manualClass + '" onclick="window.setOvertimeAutoApprove(false)" title="Require manual approval for each tool call">Manual</button>' +
                '<button class="' + autoClass + '" onclick="window.setOvertimeAutoApprove(true)" title="Auto-approve all tool calls in Over Time mode">Auto</button>' +
            '</div>' +
        '</div>';
}

// ── Init ──────────────────────────────────────────────────────────────────────

function _init() {
    _render();
    // Re-render whenever the panel opens (the DOM element might not exist until then)
    document.addEventListener('hyperrelay:orchestra-panel-opened', _render);
}

if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', _init);
} else {
    _init();
}

// ── Window Exposures ──────────────────────────────────────────────────────────

window.setOvertimeAutoApprove = setOvertimeAutoApprove;
window.getOvertimeAutoApprove = getOvertimeAutoApprove;
window._renderOvertimeToggle = _render;

export { setOvertimeAutoApprove, getOvertimeAutoApprove };
