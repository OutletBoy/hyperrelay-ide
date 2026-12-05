/**
 * T3.3.4 Slice 08 — Orchestra Event Log (Audit Trail)
 * =====================================================
 * Renders a scrollable, filterable event timeline in the Orchestra
 * side panel. Shows all lifecycle events with timestamps, types,
 * and summaries — persisted across browser refreshes via the
 * session.event_log backend field.
 *
 * Events are fetched from GET /api/orchestra/event-log?session_id=...
 * and also updated live via SSE events routed through handleOrchestraSSE.
 *
 * Created: T3.3.4 Slice 08 — 2026-03-22
 */

'use strict';

// ═══════════════════════════════════════════════════════════════════
// State
// ═══════════════════════════════════════════════════════════════════

let _events = [];
let _typeFilter = '';      // Empty = show all
let _expanded = true;      // Collapsed by default when many events

// ═══════════════════════════════════════════════════════════════════
// Event Type Metadata
// ═══════════════════════════════════════════════════════════════════

var EVENT_META = {
    orchestra_started:           { icon: 'fa-play',                color: 'emerald', label: 'Started' },
    orchestra_stopped:           { icon: 'fa-stop',                color: 'gray',    label: 'Stopped' },
    orchestra_cycle:             { icon: 'fa-rotate',              color: 'purple',  label: 'Cycle' },
    orchestra_decision:          { icon: 'fa-gavel',               color: 'blue',    label: 'Decision' },
    orchestra_worker_dispatch:   { icon: 'fa-paper-plane',         color: 'emerald', label: 'Dispatch' },
    orchestra_worker_complete:   { icon: 'fa-check-circle',        color: 'emerald', label: 'Worker Done' },
    orchestra_error:             { icon: 'fa-triangle-exclamation', color: 'red',    label: 'Error' },
    orchestra_escalation:        { icon: 'fa-bell',                color: 'orange',  label: 'Escalation' },
    orchestra_escalation_resolved: { icon: 'fa-bell-slash',        color: 'green',   label: 'Resolved' },
};

var COLOR_MAP = {
    emerald: { bg: 'bg-emerald-600/15', text: 'text-emerald-400', border: 'border-emerald-500/20' },
    gray:    { bg: 'bg-gray-600/15',    text: 'text-gray-400',    border: 'border-gray-500/20' },
    purple:  { bg: 'bg-purple-600/15',  text: 'text-purple-400',  border: 'border-purple-500/20' },
    blue:    { bg: 'bg-blue-600/15',    text: 'text-blue-400',    border: 'border-blue-500/20' },
    red:     { bg: 'bg-red-600/15',     text: 'text-red-400',     border: 'border-red-500/20' },
    orange:  { bg: 'bg-orange-600/15',  text: 'text-orange-400',  border: 'border-orange-500/20' },
    green:   { bg: 'bg-green-600/15',   text: 'text-green-400',   border: 'border-green-500/20' },
};

// ═══════════════════════════════════════════════════════════════════
// Rendering
// ═══════════════════════════════════════════════════════════════════

function renderEventLog(session) {
    if (!session) return '';
    var events = session.event_log || [];
    _events = events;

    if (events.length === 0) return '';

    // Apply filter
    var filtered = _typeFilter
        ? events.filter(function (e) { return (e.type || '').indexOf(_typeFilter) >= 0; })
        : events;

    // Show newest first
    var display = filtered.slice().reverse();
    var maxVisible = _expanded ? 50 : 8;
    var truncated = display.length > maxVisible;
    display = display.slice(0, maxVisible);

    var html = '<div class="border-t border-[#27272a] px-3 py-2">';

    // Header with toggle + filter
    html += '<div class="flex items-center justify-between mb-1.5">';
    html += '<button onclick="window._toggleEventLog()" class="text-[10px] text-gray-500 font-bold uppercase hover:text-gray-300 transition-colors">'
        + '<i class="fa-solid fa-timeline mr-1"></i>Event Log'
        + '<span class="ml-1 text-gray-600">(' + events.length + ')</span>'
        + '</button>';

    // Filter chips
    html += '<div class="flex items-center gap-1">';
    html += _renderFilterChip('', 'All');
    html += _renderFilterChip('orchestra_decision', 'Decisions');
    html += _renderFilterChip('orchestra_worker', 'Workers');
    html += _renderFilterChip('orchestra_error', 'Errors');
    html += '</div>';
    html += '</div>';

    // Events list
    if (_expanded) {
        html += '<div class="space-y-0.5 max-h-[300px] overflow-y-auto pr-1 orchestra-event-log-scroll">';
        for (var i = 0; i < display.length; i++) {
            html += _renderEventEntry(display[i]);
        }
        if (truncated) {
            html += '<div class="text-[9px] text-gray-600 text-center py-1">'
                + '… ' + (filtered.length - maxVisible) + ' more events</div>';
        }
        html += '</div>';
    }

    html += '</div>';
    return html;
}

function _renderFilterChip(filter, label) {
    var active = _typeFilter === filter;
    var cls = active
        ? 'bg-emerald-600/30 text-emerald-400 border-emerald-500/30'
        : 'bg-[#1e1e1e] text-gray-500 border-[#27272a] hover:text-gray-300';
    return '<button onclick="window._filterEventLog(\'' + filter + '\')" '
        + 'class="text-[8px] px-1.5 py-0.5 rounded border ' + cls + ' transition-colors">'
        + label + '</button>';
}

function _renderEventEntry(event) {
    var type = event.type || '';
    var meta = EVENT_META[type] || { icon: 'fa-circle', color: 'gray', label: type.replace('orchestra_', '') };
    var colors = COLOR_MAP[meta.color] || COLOR_MAP.gray;
    var ts = event.ts ? _formatTime(event.ts) : '';

    var html = '<div class="flex items-start gap-1.5 py-0.5 group">';

    // Icon
    html += '<div class="w-4 h-4 rounded flex items-center justify-center flex-shrink-0 mt-0.5 '
        + colors.bg + ' ' + colors.text + '">'
        + '<i class="fa-solid ' + meta.icon + ' text-[7px]"></i></div>';

    // Content
    html += '<div class="min-w-0 flex-1">';
    html += '<div class="flex items-center gap-1">';
    html += '<span class="text-[9px] font-bold ' + colors.text + '">' + _escHtml(meta.label) + '</span>';
    html += '<span class="text-[8px] text-gray-600">' + ts + '</span>';

    // Cycle number badge
    var cycle = event.cycle_number || event.cycle_count;
    if (cycle) {
        html += '<span class="text-[7px] bg-[#27272a] text-gray-500 px-1 rounded">#' + cycle + '</span>';
    }
    html += '</div>';

    // Summary line
    var summary = _buildSummary(event);
    if (summary) {
        html += '<div class="text-[9px] text-gray-500 truncate leading-tight">' + _escHtml(summary) + '</div>';
    }

    html += '</div></div>';
    return html;
}

function _buildSummary(event) {
    var type = event.type || '';
    switch (type) {
        case 'orchestra_started':
            return 'Session started';
        case 'orchestra_stopped':
            return 'Reason: ' + (event.reason || 'unknown');
        case 'orchestra_cycle':
            return 'Cycle #' + (event.cycle_number || '?');
        case 'orchestra_decision':
            var kind = (event.decision_kind || '').replace(/_/g, ' ');
            var target = event.decision_target || '';
            return kind + (target ? ' → ' + target : '');
        case 'orchestra_worker_dispatch':
            return (event.worker_name || event.worker_id || 'Worker') + ' (' + (event.role || '') + ')';
        case 'orchestra_worker_complete':
            var dur = event.duration_seconds ? event.duration_seconds.toFixed(1) + 's' : '';
            var chars = event.response_chars ? event.response_chars.toLocaleString() + ' chars' : '';
            var parts = [event.success === false ? 'FAILED' : 'OK', dur, chars].filter(Boolean);
            return parts.join(' · ');
        case 'orchestra_error':
            return event.error || 'Unknown error';
        case 'orchestra_escalation':
            return 'Human intervention required';
        case 'orchestra_escalation_resolved':
            return 'User responded';
        default:
            return event.error || event.reason || '';
    }
}

function _formatTime(ts) {
    try {
        var d = new Date(ts * 1000);
        return d.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit', second: '2-digit' });
    } catch (_) {
        return '';
    }
}

function _escHtml(s) {
    if (typeof window.escapeHtml === 'function') return window.escapeHtml(s);
    var d = document.createElement('div');
    d.textContent = s;
    return d.innerHTML;
}

// ═══════════════════════════════════════════════════════════════════
// Interactions
// ═══════════════════════════════════════════════════════════════════

function toggleEventLog() {
    _expanded = !_expanded;
    // Trigger re-render via panel refresh
    if (typeof window.refreshOrchestraPanel === 'function') {
        window.refreshOrchestraPanel();
    }
}

function filterEventLog(filter) {
    _typeFilter = filter;
    if (typeof window.refreshOrchestraPanel === 'function') {
        window.refreshOrchestraPanel();
    }
}

// ═══════════════════════════════════════════════════════════════════
// Window Exposure
// ═══════════════════════════════════════════════════════════════════

window._toggleEventLog = toggleEventLog;
window._filterEventLog = filterEventLog;

export { renderEventLog, toggleEventLog, filterEventLog };
