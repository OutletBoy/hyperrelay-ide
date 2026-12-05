/**
 * T3.3.4 Slice 07 — Orchestra Status Display
 * ==============================================
 * Renders the live status section inside the Orchestra panel:
 * current cycle number, session status, last decision, active worker,
 * worker dispatch count, failure counters.
 *
 * Created: T3.3.4 Slice 07 — 2026-03-21
 */

'use strict';

// ═══════════════════════════════════════════════════════════════════
// Render Status Section
// ═══════════════════════════════════════════════════════════════════

function renderOrchestraStatus(session) {
    if (!session) return '';

    var html = '<div class="px-3 py-2 border-b border-[#27272a]">';
    html += '<div class="text-[10px] text-gray-500 font-bold uppercase mb-1.5">'
        + '<i class="fa-solid fa-signal mr-1 text-emerald-400"></i>Live Status</div>';

    // Status grid
    html += '<div class="grid grid-cols-2 gap-x-3 gap-y-1 text-[10px]">';

    // Cycle count
    html += _statRow('Cycle', '#' + (session.supervisor_cycle_count || 0), 'fa-rotate');

    // Dispatches
    html += _statRow('Dispatches', String(session.worker_dispatch_count || 0), 'fa-paper-plane');

    // Workers
    var workerCount = session.workers ? session.workers.length : 0;
    html += _statRow('Workers', String(workerCount), 'fa-users');

    // Mission goal (truncated)
    var goal = '—';
    if (session.mission && session.mission.goal) {
        goal = session.mission.goal.length > 40
            ? session.mission.goal.substring(0, 40) + '…'
            : session.mission.goal;
    }
    html += '</div>';

    // Mission goal (full width)
    if (session.mission && session.mission.goal) {
        html += '<div class="mt-1.5 text-[10px] text-gray-500">'
            + '<i class="fa-solid fa-bullseye mr-1 text-rose-400/60"></i>'
            + '<span class="text-gray-400">' + _escHtml(goal) + '</span></div>';
    }

    // Active worker in-flight indicator
    var workerInFlight = (session.current_assignee && session.status === 'running')
        || ((session.worker_dispatch_count || 0) > (session.worker_results ? session.worker_results.length : 0));
    if (workerInFlight) {
        var assignee = session.current_assignee || '...';
        html += '<div class="mt-1.5 p-1.5 bg-emerald-900/20 rounded border border-emerald-500/30 animate-pulse">';
        html += '<div class="flex items-center gap-1.5">';
        html += '<span class="relative flex h-2.5 w-2.5">'
            + '<span class="animate-ping absolute inline-flex h-full w-full rounded-full bg-emerald-400 opacity-75"></span>'
            + '<span class="relative inline-flex rounded-full h-2.5 w-2.5 bg-emerald-500"></span>'
            + '</span>';
        html += '<span class="text-[10px] text-emerald-300 font-medium">Worker active</span>';
        html += '<span class="text-[10px] text-emerald-400/70">' + _escHtml(assignee) + '</span>';
        html += '</div>';
        html += '<div class="text-[9px] text-gray-500 mt-0.5 ml-4">Executing task... check main chat for live output</div>';
        html += '</div>';
    }

    // Latest worker result
    if (session.worker_results && session.worker_results.length > 0) {
        var latest = session.worker_results[session.worker_results.length - 1];
        html += '<div class="mt-1.5 p-1.5 bg-[#1e1e21] rounded border border-[#27272a]">';
        html += '<div class="text-[9px] text-gray-500 font-bold uppercase mb-0.5">'
            + 'Latest Worker Result</div>';
        html += '<div class="flex items-center gap-1.5">';
        var successIcon = latest.success
            ? '<i class="fa-solid fa-check-circle text-emerald-400"></i>'
            : '<i class="fa-solid fa-times-circle text-red-400"></i>';
        html += successIcon;
        html += '<span class="text-[10px] text-gray-300">'
            + _escHtml(latest.worker_name || latest.worker_id || '?') + '</span>';
        if (latest.response_summary) {
            html += '<span class="text-[9px] text-gray-500 truncate flex-1">'
                + _escHtml(latest.response_summary.substring(0, 80)) + '</span>';
        }
        html += '</div></div>';
    }

    html += '</div>';
    return html;
}

// ═══════════════════════════════════════════════════════════════════
// Helpers
// ═══════════════════════════════════════════════════════════════════

function _statRow(label, value, icon) {
    return '<div class="flex items-center gap-1 text-gray-500">'
        + '<i class="fa-solid ' + icon + ' w-3 text-center text-gray-600"></i>'
        + '<span>' + _escHtml(label) + '</span></div>'
        + '<div class="text-gray-300 font-medium">' + _escHtml(value) + '</div>';
}

function _escHtml(s) {
    if (!s) return '';
    var d = document.createElement('div');
    d.textContent = s;
    return d.innerHTML;
}

// ═══════════════════════════════════════════════════════════════════
// Exports
// ═══════════════════════════════════════════════════════════════════

export { renderOrchestraStatus };
