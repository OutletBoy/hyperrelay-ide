/**
 * T3.3.4 Slice 07 — Orchestra Escalation UI
 * ============================================
 * Renders escalation cards when the supervisor or safety gates
 * require user input. Shows numbered options, free-form text input,
 * and quick-action buttons (approve, stop, pause).
 *
 * Created: T3.3.4 Slice 07 — 2026-03-21
 */

'use strict';

// ═══════════════════════════════════════════════════════════════════
// Render Escalation UI
// ═══════════════════════════════════════════════════════════════════

function renderEscalationUI(session) {
    if (!session || !session.active_escalation) return '';

    var esc = session.active_escalation;
    var html = '<div class="px-3 py-2 border-b border-[#27272a]">';

    // Header with pulsing indicator
    html += '<div class="flex items-center gap-2 mb-2">'
        + '<span class="relative flex h-2.5 w-2.5">'
        + '<span class="animate-ping absolute inline-flex h-full w-full rounded-full bg-purple-400 opacity-75"></span>'
        + '<span class="relative inline-flex rounded-full h-2.5 w-2.5 bg-purple-500"></span>'
        + '</span>'
        + '<span class="text-[10px] text-purple-400 font-bold uppercase">Escalation — Awaiting Decision</span>'
        + '</div>';

    // Trigger badge
    var triggerLabel = esc.trigger || 'unknown';
    var ruleName = esc.rule_name || '';
    html += '<div class="flex items-center gap-1.5 mb-1.5">';
    html += '<span class="text-[9px] px-1.5 py-0.5 rounded bg-purple-600/20 text-purple-400">'
        + _escHtml(triggerLabel) + '</span>';
    if (ruleName) {
        html += '<span class="text-[9px] px-1.5 py-0.5 rounded bg-gray-600/20 text-gray-400">'
            + _escHtml(ruleName) + '</span>';
    }
    if (esc.cycle_number) {
        html += '<span class="text-[9px] text-gray-500">cycle #' + esc.cycle_number + '</span>';
    }
    html += '</div>';

    // Summary
    html += '<div class="text-xs text-gray-300 mb-2 leading-relaxed">'
        + _escHtml(esc.summary || 'Decision required') + '</div>';

    // Details
    if (esc.details) {
        html += '<div class="text-[10px] text-gray-500 mb-2 bg-[#1e1e21] rounded p-1.5 border border-[#27272a]">'
            + _escHtml(esc.details) + '</div>';
    }

    // Numbered options
    if (esc.options && esc.options.length > 0) {
        html += '<div class="space-y-1 mb-2">';
        for (var i = 0; i < esc.options.length; i++) {
            var num = i + 1;
            html += '<button onclick="window._orchestraEscalationRespond(\'' + num + '\')" '
                + 'class="w-full text-left bg-[#1e1e21] hover:bg-[#27272a] border border-[#3f3f46] '
                + 'hover:border-emerald-500/50 rounded px-2 py-1.5 text-xs text-gray-300 transition-colors">'
                + '<span class="text-emerald-400 font-bold mr-1.5">' + num + '.</span>'
                + _escHtml(esc.options[i])
                + '</button>';
        }
        html += '</div>';
    }

    // Free-form input
    html += '<div class="flex items-center gap-1.5">'
        + '<input type="text" id="orchestra-escalation-input" '
        + 'placeholder="Type a response or instruction..." '
        + 'class="flex-1 bg-[#1e1e21] border border-[#3f3f46] rounded px-2 py-1 text-xs text-gray-300 '
        + 'focus:outline-none focus:border-emerald-500" '
        + 'onkeydown="if(event.key===\'Enter\')window._orchestraEscalationRespond()">'
        + '<button onclick="window._orchestraEscalationRespond()" '
        + 'class="bg-emerald-600 hover:bg-emerald-500 text-white text-xs px-2 py-1 rounded transition-colors">'
        + '<i class="fa-solid fa-paper-plane"></i></button>'
        + '</div>';

    // Quick actions
    html += '<div class="flex items-center gap-1 mt-1.5">'
        + '<button onclick="window._orchestraEscalationRespond(\'approve\')" '
        + 'class="text-[9px] px-1.5 py-0.5 rounded bg-emerald-600/20 text-emerald-400 hover:bg-emerald-600/40 transition-colors">'
        + 'Approve</button>'
        + '<button onclick="window._orchestraEscalationRespond(\'stop\')" '
        + 'class="text-[9px] px-1.5 py-0.5 rounded bg-red-600/20 text-red-400 hover:bg-red-600/40 transition-colors">'
        + 'Stop</button>'
        + '<button onclick="window._orchestraEscalationRespond(\'pause\')" '
        + 'class="text-[9px] px-1.5 py-0.5 rounded bg-amber-600/20 text-amber-400 hover:bg-amber-600/40 transition-colors">'
        + 'Pause</button>'
        + '<button onclick="window._orchestraEscalationRespond(\'continue\')" '
        + 'class="text-[9px] px-1.5 py-0.5 rounded bg-blue-600/20 text-blue-400 hover:bg-blue-600/40 transition-colors">'
        + 'Continue</button>'
        + '</div>';

    html += '</div>';
    return html;
}

// ═══════════════════════════════════════════════════════════════════
// Submit Escalation Response
// ═══════════════════════════════════════════════════════════════════

async function submitEscalationResponse(response) {
    var sessionId = window._orchestraSessionId;
    if (!sessionId) return;

    // If no explicit response, read from input
    if (!response) {
        var input = document.getElementById('orchestra-escalation-input');
        if (input && input.value.trim()) {
            response = input.value.trim();
        } else {
            return; // Nothing to send
        }
    }

    try {
        var res = await fetch('/api/orchestra/escalation/respond', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                session_id: sessionId,
                response: response,
            }),
        });
        var data = await res.json();
        if (!res.ok || data.error) {
            if (typeof window.showToast === 'function') {
                window.showToast('Escalation response failed: ' + (data.error || 'Unknown'), 'error');
            }
            return;
        }

        var action = data.directive ? data.directive.action : '';
        if (typeof window.showToast === 'function') {
            window.showToast('Escalation resolved → ' + (action || 'ok'), 'info');
        }

        // Refresh panel
        if (typeof window.refreshOrchestraPanel === 'function') {
            window.refreshOrchestraPanel();
        }
    } catch (err) {
        if (typeof window.showToast === 'function') {
            window.showToast('Escalation error: ' + err.message, 'error');
        }
    }
}

function clearEscalationUI() {
    var container = document.getElementById('orchestra-escalation-container');
    if (container) container.innerHTML = '';
}

// ═══════════════════════════════════════════════════════════════════
// Helpers
// ═══════════════════════════════════════════════════════════════════

function _escHtml(s) {
    if (!s) return '';
    var d = document.createElement('div');
    d.textContent = s;
    return d.innerHTML;
}

// ═══════════════════════════════════════════════════════════════════
// Window Exposures
// ═══════════════════════════════════════════════════════════════════

window._orchestraEscalationRespond = submitEscalationResponse;

export { renderEscalationUI, clearEscalationUI, submitEscalationResponse };
