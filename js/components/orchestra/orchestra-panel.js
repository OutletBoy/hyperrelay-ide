/**
 * T3.3.4 Slice 07 — Orchestra Panel
 * ====================================
 * // ANTI-MONOLITH: EXEMPT — Cohesive panel controller managing config capture/restore,
 * // control actions, polling, SSE routing, and rendering in a single lifecycle.
 * // Splitting would fragment state (session, config dirty tracking, poll interval).
 *
 * Right-side slide-out panel for Orchestra configuration, live status,
 * escalation handling, and controls (start/stop/pause/resume).
 *
 * Follows the same pattern as autopilot-panel.js.
 *
 * Created: T3.3.4 Slice 07 — 2026-03-21
 */

'use strict';

import { renderOrchestraConfig, getConfigValues, autoDetectAgents, saveConfigToStorage } from './orchestra-config.js';
import { renderOrchestraStatus } from './orchestra-status.js';
import { renderEscalationUI, clearEscalationUI } from './orchestra-escalation.js';
import { renderEventLog } from './orchestra-event-log.js';

// ═══════════════════════════════════════════════════════════════════
// State
// ═══════════════════════════════════════════════════════════════════

let _panelOpen = false;
let _session = null;
let _supervisorActive = false;
let _pollInterval = null;
let _configDirty = false;  // True once user edits any config field
let _lastSessionFingerprint = '';  // JSON snapshot to skip no-op re-renders
let _isPollingRefresh = false;  // Distinguishes poll vs user-initiated refresh
let _pendingUserMsg = '';  // B.4: Preserve user message input across re-renders
let _v2Enabled = false;   // Phase 2A: True when current session is V2
let _prevInteractionMode = null;  // Phase 2A: Saved mode before V2 override

// ═══════════════════════════════════════════════════════════════════
// Panel Toggle
// ═══════════════════════════════════════════════════════════════════

function toggleOrchestraPanel() {
    var panel = document.getElementById('orchestra-panel');
    var btn = document.getElementById('toggle-orchestra');
    if (!panel) return;

    if (_panelOpen) {
        closeOrchestraPanel();
    } else {
        openOrchestraPanel();
    }
}

function openOrchestraPanel() {
    var panel = document.getElementById('orchestra-panel');
    var btn = document.getElementById('toggle-orchestra');
    if (!panel) return;
    panel.classList.remove('translate-x-full');
    if (btn) { btn.classList.remove('bg-emerald-600'); btn.classList.add('bg-emerald-500'); }
    _panelOpen = true;
    refreshOrchestraPanel();
    _startPolling();
    document.dispatchEvent(new CustomEvent('hyperrelay:orchestra-panel-opened'));
}

function closeOrchestraPanel() {
    // Persist config state before closing
    _persistConfigIfDirty();
    var panel = document.getElementById('orchestra-panel');
    var btn = document.getElementById('toggle-orchestra');
    if (panel) panel.classList.add('translate-x-full');
    if (btn) { btn.classList.remove('bg-emerald-500'); btn.classList.add('bg-emerald-600'); }
    _panelOpen = false;
    _stopPolling();
}

// ═══════════════════════════════════════════════════════════════════
// Data Fetching
// ═══════════════════════════════════════════════════════════════════

async function refreshOrchestraPanel() {
    var sessionId = window._orchestraSessionId;
    if (!sessionId) {
        _session = null;
        _supervisorActive = false;
        _lastSessionFingerprint = '';
        _renderPanel();
        return;
    }

    try {
        var res = await fetch('/api/orchestra/status?session_id=' + encodeURIComponent(sessionId));
        var data = await res.json();
        var newSession = data.session || null;
        var newActive = !!data.active;

        // Build fingerprint from server-side state that affects rendering
        var fingerprint = JSON.stringify({
            id: newSession ? newSession.id : null,
            status: newSession ? newSession.status : null,
            active: newActive,
            cycle: newSession ? newSession.supervisor_cycle_count : 0,
            dispatches: newSession ? newSession.worker_dispatch_count : 0,
            workers: newSession && newSession.worker_results ? newSession.worker_results.length : 0,
            escalation: newSession ? (newSession.active_escalation ? newSession.active_escalation.id : null) : null,
            decisions: newSession && newSession.decision_history ? newSession.decision_history.length : 0,
        });

        // Skip render if nothing changed AND this is a polling refresh
        if (_isPollingRefresh && fingerprint === _lastSessionFingerprint) {
            return;
        }

        _session = newSession;
        _supervisorActive = newActive;
        _lastSessionFingerprint = fingerprint;

        // Phase 2A: Sync V2 state from session data (survives page refresh).
        // Panel-local _v2Enabled drives layout (V2 role indicator etc).
        // window._orchestraV2Enabled is the runtime flag — only true when
        // the session is actively running to guard worker stream + role tracking.
        _v2Enabled = !!(newSession && newSession.v2_enabled);
        var v2Running = _v2Enabled && newActive;
        window._orchestraV2Enabled = v2Running;
        if (v2Running && newSession) {
            window._orchestraSupervisorAgentId = newSession.supervisor_agent_id || '';
        } else if (!v2Running) {
            window._orchestraSupervisorAgentId = null;
            window._orchestraCurrentRole = null;
            window._orchestraCurrentAgentName = null;
        }
    } catch (err) {
        console.warn('[Orchestra Panel] Fetch error:', err);
    }
    _renderPanel();
}

// ═══════════════════════════════════════════════════════════════════
// Rendering
// ═══════════════════════════════════════════════════════════════════

function _renderPanel() {
    var content = document.getElementById('orchestra-panel-content');
    if (!content) return;

    if (!_session) {
        _configDirty = false;
        content.innerHTML = _renderNoSession();
        _updateHeaderBadge('idle');
        return;
    }

    // Capture user-edited config BEFORE innerHTML wipe
    var savedConfig = _configDirty ? _captureConfigState() : null;

    var html = '';

    // Config section (collapsible when running)
    html += _renderConfigSection();

    // Controls
    html += _renderControls();

    // Phase 2A: V2 active-role indicator
    if (_v2Enabled) {
        html += _renderV2ActiveRole();
    }

    // Live status — show whenever session has been started at least once
    var st = _session.status;
    if (_supervisorActive || st === 'running' || st === 'paused' || st === 'waiting_user'
        || st === 'completed' || st === 'killed' || st === 'stopped'
        || _session.supervisor_cycle_count > 0) {
        html += renderOrchestraStatus(_session);
    }

    // Escalation
    if (_session.active_escalation) {
        html += renderEscalationUI(_session);
    }

    // B.4: User message input (only when session is active)
    var activeStatuses = ['running', 'paused', 'waiting_user'];
    if (activeStatuses.indexOf(st) >= 0) {
        html += _renderUserMessageInput();
    }

    // Event log / audit trail (Slice 08)
    html += renderEventLog(_session);

    // Decision history summary (legacy — kept as fallback if event_log is empty)
    if (!_session.event_log || _session.event_log.length === 0) {
        html += _renderDecisionSummary();
    }

    content.innerHTML = html;

    // Restore user edits after render (prevents polling from wiping input)
    if (savedConfig) {
        _restoreConfigState(savedConfig);
    }

    // B.4: Preserve user message input text across re-renders
    var msgInput = content.querySelector('#orchestra-user-msg-input');
    if (msgInput && _pendingUserMsg) {
        msgInput.value = _pendingUserMsg;
    }

    // Sync header badge with actual status
    _updateHeaderBadge(_session.status);

    // Bind events after render
    _bindPanelEvents();
}

// ═══════════════════════════════════════════════════════════════════
// B.4: User → Supervisor Messaging
// ═══════════════════════════════════════════════════════════════════

function _renderUserMessageInput() {
    var html = '<div class="border-t border-[#27272a] px-3 py-2">';
    html += '<div class="text-[10px] text-gray-500 font-bold uppercase mb-1">'
        + '<i class="fa-solid fa-paper-plane mr-1"></i>Message Supervisor</div>';
    html += '<div class="flex items-center gap-1.5">';
    html += '<input id="orchestra-user-msg-input" type="text" '
        + 'placeholder="Send directive to supervisor..." '
        + 'class="flex-1 bg-[#1e1e1e] text-gray-300 text-[11px] border border-[#27272a] '
        + 'rounded px-2 py-1.5 focus:border-blue-500/50 focus:outline-none '
        + 'placeholder:text-gray-600" '
        + 'oninput="window._pendingUserMsg=this.value" '
        + 'onkeydown="if(event.key===\'Enter\'){window._sendOrchestraUserMsg();event.preventDefault()}" />';
    html += '<button onclick="window._sendOrchestraUserMsg()" '
        + 'class="bg-blue-600/80 hover:bg-blue-600 text-white text-[10px] px-2.5 py-1.5 '
        + 'rounded transition-colors flex-shrink-0">'
        + '<i class="fa-solid fa-paper-plane"></i></button>';
    html += '</div></div>';
    return html;
}

function _sendUserMessage() {
    var input = document.getElementById('orchestra-user-msg-input');
    if (!input) return;
    var msg = input.value.trim();
    if (!msg || !_session) return;

    var sessionId = _session.id || window._orchestraSessionId;
    if (!sessionId) return;

    // Clear input immediately
    input.value = '';
    _pendingUserMsg = '';

    // POST to backend
    fetch('/api/orchestra/user-message', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ session_id: sessionId, message: msg }),
    })
    .then(function (res) { return res.json(); })
    .then(function (data) {
        if (data.error) {
            console.error('[Orchestra] User message error:', data.error);
        }
    })
    .catch(function (err) {
        console.error('[Orchestra] User message failed:', err);
    });
}

window._sendOrchestraUserMsg = _sendUserMessage;
window._pendingUserMsg = '';

function _renderNoSession() {
    return '<div class="p-4 text-center text-gray-500 text-xs">'
        + '<i class="fa-solid fa-robot text-2xl text-emerald-500/30 mb-2"></i>'
        + '<p class="mt-2">No Orchestra session.</p>'
        + '<p class="mt-1 text-gray-600">Select 🤖 Orchestra mode to begin.</p>'
        + '</div>';
}

function _renderConfigSection() {
    var collapsed = _supervisorActive ? ' hidden' : '';
    var toggleIcon = _supervisorActive ? 'fa-chevron-down' : 'fa-chevron-up';
    var html = '<div class="border-b border-[#27272a]">';
    html += '<button onclick="window._toggleOrchestraConfig()" '
        + 'class="w-full flex items-center justify-between px-3 py-1.5 text-[10px] text-gray-400 font-bold uppercase hover:bg-[#27272a]/50">'
        + '<span><i class="fa-solid fa-gear mr-1"></i>Configuration</span>'
        + '<i class="fa-solid ' + toggleIcon + ' text-[8px]" id="orchestra-config-chevron"></i>'
        + '</button>';
    html += '<div id="orchestra-config-body" class="' + collapsed + '">';
    html += renderOrchestraConfig(_session);
    html += '</div></div>';
    return html;
}

function _renderControls() {
    var status = _session ? _session.status : 'idle';
    var html = '<div class="px-3 py-2 border-b border-[#27272a] flex items-center gap-1.5">';

    if (status === 'idle' || status === 'configuring' || status === 'stopped' || status === 'completed' || status === 'killed') {
        html += '<button onclick="window._orchestraStart()" '
            + 'class="flex-1 bg-emerald-600 hover:bg-emerald-500 text-white text-xs px-2 py-1.5 rounded font-medium transition-colors">'
            + '<i class="fa-solid fa-play mr-1"></i>Start</button>';
    } else if (status === 'running') {
        // B.6: Show interrupt button when a worker is actively running
        if (_session && _session.current_assignee) {
            html += '<button onclick="window._orchestraInterruptWorker()" '
                + 'class="flex-1 bg-orange-600 hover:bg-orange-500 text-white text-xs px-2 py-1.5 rounded font-medium transition-colors" '
                + 'title="Interrupt the active worker without stopping the orchestra">'
                + '<i class="fa-solid fa-hand mr-1"></i>Interrupt</button>';
        }
        html += '<button onclick="window._orchestraPause()" '
            + 'class="flex-1 bg-amber-600 hover:bg-amber-500 text-white text-xs px-2 py-1.5 rounded font-medium transition-colors">'
            + '<i class="fa-solid fa-pause mr-1"></i>Pause</button>';
        html += '<button onclick="window._orchestraStop()" '
            + 'class="flex-1 bg-red-600 hover:bg-red-500 text-white text-xs px-2 py-1.5 rounded font-medium transition-colors">'
            + '<i class="fa-solid fa-stop mr-1"></i>Stop</button>';
    } else if (status === 'paused' || status === 'waiting_user') {
        html += '<button onclick="window._orchestraResume()" '
            + 'class="flex-1 bg-emerald-600 hover:bg-emerald-500 text-white text-xs px-2 py-1.5 rounded font-medium transition-colors">'
            + '<i class="fa-solid fa-play mr-1"></i>Resume</button>';
        html += '<button onclick="window._orchestraStop()" '
            + 'class="flex-1 bg-red-600 hover:bg-red-500 text-white text-xs px-2 py-1.5 rounded font-medium transition-colors">'
            + '<i class="fa-solid fa-stop mr-1"></i>Stop</button>';
    }

    // Status badge
    html += '<span class="text-[9px] px-1.5 py-0.5 rounded ' + _getStatusBadgeClasses(status) + '">'
        + _getStatusLabel(status) + '</span>';

    html += '</div>';
    return html;
}

function _renderDecisionSummary() {
    if (!_session || !_session.decision_history || _session.decision_history.length === 0) {
        return '';
    }
    var recent = _session.decision_history.slice(-5).reverse();
    var html = '<div class="border-t border-[#27272a] px-3 py-2">';
    html += '<div class="text-[10px] text-gray-500 font-bold uppercase mb-1">'
        + '<i class="fa-solid fa-list-check mr-1"></i>Recent Decisions</div>';
    for (var i = 0; i < recent.length; i++) {
        var d = recent[i];
        var kind = d.kind || d.decision || '?';
        var target = d.target_worker_id || '';
        var summary = d.instruction || d.reasoning || '';
        html += '<div class="text-[10px] text-gray-400 py-0.5 flex items-start gap-1">';
        html += '<span class="' + _getDecisionBadgeClasses(kind) + ' px-1 rounded text-[8px] mt-0.5 whitespace-nowrap">'
            + kind.replace(/_/g, ' ') + '</span>';
        if (target) html += '<span class="text-gray-500">→ ' + _escHtml(target) + '</span>';
        if (summary) html += '<span class="text-gray-500 truncate">' + _escHtml(summary).substring(0, 60) + '</span>';
        html += '</div>';
    }
    html += '</div>';
    return html;
}

function _getStatusBadgeClasses(status) {
    var map = {
        idle: 'bg-gray-600/30 text-gray-400',
        configuring: 'bg-cyan-600/30 text-cyan-400',
        stopped: 'bg-gray-600/30 text-gray-400',
        running: 'bg-emerald-600/30 text-emerald-400',
        paused: 'bg-amber-600/30 text-amber-400',
        waiting_user: 'bg-purple-600/30 text-purple-400',
        completed: 'bg-blue-600/30 text-blue-400',
        killed: 'bg-red-600/30 text-red-400',
    };
    return map[status] || map.idle;
}

function _getStatusLabel(status) {
    var map = {
        idle: 'Idle',
        configuring: 'Ready',
        stopped: 'Stopped',
        running: 'Running',
        paused: 'Paused',
        waiting_user: 'Awaiting User',
        completed: 'Complete',
        killed: 'Stopped',
    };
    return map[status] || status;
}

function _updateHeaderBadge(status) {
    var badge = document.getElementById('orchestra-status-badge');
    if (!badge) return;
    var label = _getStatusLabel(status);
    var classes = _getStatusBadgeClasses(status);
    badge.textContent = label;
    badge.className = 'text-[9px] px-1.5 py-0.5 rounded-full font-bold ' + classes;
}

function _getDecisionBadgeClasses(kind) {
    var map = {
        dispatch_worker: 'bg-emerald-600/20 text-emerald-400',
        approve_and_continue: 'bg-blue-600/20 text-blue-400',
        reject_and_redirect: 'bg-amber-600/20 text-amber-400',
        request_user_decision: 'bg-purple-600/20 text-purple-400',
        complete_mission: 'bg-cyan-600/20 text-cyan-400',
        pause_orchestra: 'bg-gray-600/20 text-gray-400',
    };
    return map[kind] || 'bg-gray-600/20 text-gray-400';
}

function _escHtml(s) {
    if (typeof window.escapeHtml === 'function') return window.escapeHtml(s);
    var d = document.createElement('div');
    d.textContent = s;
    return d.innerHTML;
}

// ═══════════════════════════════════════════════════════════════════
// Panel Event Bindings
// ═══════════════════════════════════════════════════════════════════

function _bindPanelEvents() {
    // Config form auto-detect button
    var autoBtn = document.getElementById('orchestra-auto-detect-btn');
    if (autoBtn) {
        autoBtn.onclick = function () { autoDetectAgents(); _configDirty = true; };
    }

    // Mark config dirty on any user interaction with config fields
    _bindDirtyTracking();
}

function _bindDirtyTracking() {
    var fields = [
        document.getElementById('orchestra-supervisor-select'),
        document.getElementById('orchestra-mission-input'),
        document.getElementById('orchestra-cycle-interval'),
    ];
    for (var i = 0; i < fields.length; i++) {
        if (fields[i]) {
            fields[i].addEventListener('input', _markDirty);
            fields[i].addEventListener('change', _markDirty);
        }
    }
    var checkboxes = document.querySelectorAll('.orchestra-worker-checkbox');
    for (var j = 0; j < checkboxes.length; j++) {
        checkboxes[j].addEventListener('change', _markDirty);
    }
    var roles = document.querySelectorAll('.orchestra-worker-role');
    for (var k = 0; k < roles.length; k++) {
        roles[k].addEventListener('input', _markDirty);
    }
}

function _markDirty() {
    _configDirty = true;
    // Auto-persist to localStorage on every change
    _persistConfigIfDirty();
}

function _persistConfigIfDirty() {
    if (!_configDirty) return;
    var state = _captureConfigState();
    if (state) saveConfigToStorage(state);
}

// ═══════════════════════════════════════════════════════════════════
// Config State Capture / Restore
// ═══════════════════════════════════════════════════════════════════

function _captureConfigState() {
    var state = { supervisor: '', workers: {}, mission: '', cycleInterval: '' };

    var supSel = document.getElementById('orchestra-supervisor-select');
    if (supSel) state.supervisor = supSel.value;

    var missionEl = document.getElementById('orchestra-mission-input');
    if (missionEl) state.mission = missionEl.value;

    var intervalEl = document.getElementById('orchestra-cycle-interval');
    if (intervalEl) state.cycleInterval = intervalEl.value;

    // Capture checkbox + role pairs keyed by agent_id
    var checkboxes = document.querySelectorAll('.orchestra-worker-checkbox');
    for (var i = 0; i < checkboxes.length; i++) {
        var aid = checkboxes[i].getAttribute('data-agent-id');
        if (aid) state.workers[aid] = { checked: checkboxes[i].checked };
    }
    var roles = document.querySelectorAll('.orchestra-worker-role');
    for (var j = 0; j < roles.length; j++) {
        var rid = roles[j].getAttribute('data-agent-id');
        if (rid && state.workers[rid]) state.workers[rid].role = roles[j].value;
    }

    var v2Toggle = document.getElementById('orchestra-v2-toggle');
    if (v2Toggle) state.v2Enabled = v2Toggle.checked;

    return state;
}

function _restoreConfigState(state) {
    if (!state) return;

    var supSel = document.getElementById('orchestra-supervisor-select');
    if (supSel && state.supervisor) supSel.value = state.supervisor;

    var missionEl = document.getElementById('orchestra-mission-input');
    if (missionEl && state.mission !== undefined) missionEl.value = state.mission;

    var intervalEl = document.getElementById('orchestra-cycle-interval');
    if (intervalEl && state.cycleInterval) intervalEl.value = state.cycleInterval;

    // Restore checkbox + role pairs
    var checkboxes = document.querySelectorAll('.orchestra-worker-checkbox');
    for (var i = 0; i < checkboxes.length; i++) {
        var aid = checkboxes[i].getAttribute('data-agent-id');
        if (aid && state.workers[aid]) {
            checkboxes[i].checked = state.workers[aid].checked;
        }
    }
    var roles = document.querySelectorAll('.orchestra-worker-role');
    for (var j = 0; j < roles.length; j++) {
        var rid = roles[j].getAttribute('data-agent-id');
        if (rid && state.workers[rid] && state.workers[rid].role !== undefined) {
            roles[j].value = state.workers[rid].role;
        }
    }
}

// ═══════════════════════════════════════════════════════════════════
// Control Actions
// ═══════════════════════════════════════════════════════════════════

async function _orchestraStart() {
    if (!_session) return;
    var config = getConfigValues();

    // Persist config to localStorage
    var state = _captureConfigState();
    if (state) saveConfigToStorage(state);

    // Sync supervisor + workers to backend session
    var updatePayload = { session_id: _session.id };
    var needsUpdate = false;

    if (config.supervisorAgentId && config.supervisorAgentId !== _session.supervisor_agent_id) {
        updatePayload.supervisor_agent_id = config.supervisorAgentId;
        needsUpdate = true;
    }
    if (config.workers && config.workers.length > 0) {
        updatePayload.workers = config.workers;
        needsUpdate = true;
    }
    if (needsUpdate) {
        try {
            await fetch('/api/orchestra/update-session', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(updatePayload),
            });
        } catch (_) { }
    }

    // Update safety policy if changed
    if (config.safetyPolicy) {
        try {
            await fetch('/api/orchestra/safety-policy', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    session_id: _session.id,
                    policy: config.safetyPolicy,
                }),
            });
        } catch (_) { }
    }

    // Bind mission if provided
    if (config.missionMarkdown) {
        try {
            await fetch('/api/orchestra/mission', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    session_id: _session.id,
                    mission_markdown: config.missionMarkdown,
                }),
            });
        } catch (_) { }
    }

    // Start supervisor
    try {
        var startBody = {
            session_id: _session.id,
            cycle_interval: config.cycleInterval || 30,
        };
        // Phase 2A: Pass v2_enabled flag from UI toggle
        if (config.v2Enabled) {
            startBody.v2_enabled = true;
        }
        var res = await fetch('/api/orchestra/start', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(startBody),
        });
        var data = await res.json();
        if (!res.ok || data.ok === false) {
            _notify('Orchestra start failed: ' + (data.error || 'Unknown'), 'error');
            return;
        }

        // ── Phase 2A: V2 branch — auto-send first_chat_request ────────
        if (data.v2 && data.first_chat_request) {
            _v2Enabled = true;
            window._orchestraV2Enabled = true;
            window._orchestraSupervisorAgentId = data.first_chat_request.agent_id || '';
            window._orchestraCurrentRole = 'supervisor';
            window._orchestraCurrentAgentName = '';
            _notify('🤖 Orchestra V2 started — supervisor entering main chat', 'info');
            _configDirty = false;
            refreshOrchestraPanel();
            _sendFirstChatRequest(data.first_chat_request);
            return;
        }

        // ── V1 path (unchanged) ──────────────────────────────────────
        _notify('🤖 Orchestra supervisor started', 'info');
        _configDirty = false;
    } catch (err) {
        _notify('Orchestra start failed: ' + err.message, 'error');
    }
    refreshOrchestraPanel();
}

async function _orchestraPause() {
    if (!_session) return;
    try {
        await fetch('/api/orchestra/pause', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ session_id: _session.id }),
        });
        _notify('Orchestra paused', 'info');
    } catch (_) { }
    refreshOrchestraPanel();
}

async function _orchestraResume() {
    if (!_session) return;
    try {
        await fetch('/api/orchestra/resume', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ session_id: _session.id }),
        });
        _notify('Orchestra resumed', 'info');
    } catch (_) { }
    refreshOrchestraPanel();
}

async function _orchestraStop() {
    if (!_session) return;
    var confirmed = confirm('Stop the Orchestra supervisor? Workers will be halted.');
    if (!confirmed) return;
    try {
        await fetch('/api/orchestra/stop', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ session_id: _session.id, reason: 'user_stopped' }),
        });
        _notify('Orchestra stopped', 'info');
    } catch (_) { }
    _resetV2State();
    refreshOrchestraPanel();
}

async function _orchestraInterruptWorker() {
    if (!_session) return;
    try {
        var res = await fetch('/api/orchestra/interrupt-worker', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ session_id: _session.id }),
        });
        var data = await res.json();
        if (data.ok) {
            _notify('Worker interrupted — supervisor will reassign', 'info');
        } else {
            _notify(data.error || 'Interrupt failed', 'error');
        }
    } catch (_) {
        _notify('Failed to interrupt worker', 'error');
    }
    refreshOrchestraPanel();
}

function _notify(msg, type) {
    if (typeof window.showToast === 'function') window.showToast(msg, type || 'info');
}

// ═══════════════════════════════════════════════════════════════════
// Phase 2A: V2 Helpers
// ═══════════════════════════════════════════════════════════════════

function _sendFirstChatRequest(req) {
    // Switch the UI target selector to the supervisor agent
    var targetSel = document.getElementById('target-selector');
    if (targetSel) targetSel.value = req.agent_id;
    window.activeAgentId = req.agent_id;

    // RC#2 fix: Set interaction_mode for the ENTIRE V2 session.
    // Do NOT restore via microtask — sendMessageStreaming is async and
    // reads window.interactionMode AFTER multiple awaits. The mode
    // stays as orchestra_supervisor until _resetV2State() clears it.
    _prevInteractionMode = window.interactionMode;
    window.interactionMode = 'orchestra_supervisor';

    if (typeof window.sendMessageStreaming === 'function') {
        // RC#1 fix: Pass skipUserPersist=true (3rd arg) so the streaming
        // engine does NOT save req.message as a user bubble via /api/send.
        // The mission text is already visible as the config mission field.
        window.sendMessageStreaming(req.message, null, true);
    }
}

function _resetV2State() {
    _v2Enabled = false;
    window._orchestraV2Enabled = false;
    window._orchestraSupervisorAgentId = null;
    window._orchestraCurrentRole = null;
    window._orchestraCurrentAgentName = null;
    // RC#2 fix: Restore interaction mode to pre-V2 value
    if (_prevInteractionMode !== null) {
        window.interactionMode = _prevInteractionMode;
        _prevInteractionMode = null;
    }
}

function _renderV2ActiveRole() {
    var role = window._orchestraCurrentRole || 'supervisor';
    var name = window._orchestraCurrentAgentName || '';
    var icon = role === 'supervisor' ? '🎯' : '💻';
    var label = role === 'supervisor' ? 'Supervisor active' : 'Worker: ' + _escHtml(name);
    var bgClass = role === 'supervisor' ? 'bg-purple-900/20 border-purple-500/20' : 'bg-emerald-900/20 border-emerald-500/20';
    return '<div class="px-3 py-1.5 border-b border-[#27272a]">' +
        '<div class="flex items-center gap-2 ' + bgClass + ' rounded px-2 py-1 border">' +
        '<span class="text-[10px] font-bold text-gray-300">' + icon + ' ' + label + '</span>' +
        '</div></div>';
}

// ═══════════════════════════════════════════════════════════════════
// Config Toggle
// ═══════════════════════════════════════════════════════════════════

function _toggleOrchestraConfig() {
    var body = document.getElementById('orchestra-config-body');
    var chevron = document.getElementById('orchestra-config-chevron');
    if (!body) return;
    body.classList.toggle('hidden');
    if (chevron) {
        chevron.classList.toggle('fa-chevron-down');
        chevron.classList.toggle('fa-chevron-up');
    }
}

// ═══════════════════════════════════════════════════════════════════
// Polling
// ═══════════════════════════════════════════════════════════════════

function _startPolling() {
    _stopPolling();
    _pollInterval = setInterval(function () {
        if (_panelOpen) {
            _isPollingRefresh = true;
            refreshOrchestraPanel().finally(function () { _isPollingRefresh = false; });
        }
    }, 5000);
}

function _stopPolling() {
    if (_pollInterval) {
        clearInterval(_pollInterval);
        _pollInterval = null;
    }
}

// ═══════════════════════════════════════════════════════════════════
// SSE Event Handler
// ═══════════════════════════════════════════════════════════════════

function handleOrchestraSSE(eventType, data) {
    // Only process events for our session
    if (data && data.session_id && window._orchestraSessionId
        && data.session_id !== window._orchestraSessionId) {
        return;
    }

    switch (eventType) {
        case 'orchestra_stopped':
            _resetV2State();
            // fall through to refresh
        case 'orchestra_started':
        case 'orchestra_decision':
        case 'orchestra_cycle':
        case 'orchestra_error':
        case 'orchestra_worker_dispatch':
        case 'orchestra_worker_complete':
            if (_panelOpen) refreshOrchestraPanel();
            break;
        case 'orchestra_escalation':
            // Force panel open on escalation
            if (!_panelOpen) openOrchestraPanel();
            else refreshOrchestraPanel();
            // Audio notification
            if (typeof window.playNotificationSound === 'function') {
                try { window.playNotificationSound(); } catch (_) { }
            }
            break;
        case 'orchestra_escalation_resolved':
            if (_panelOpen) refreshOrchestraPanel();
            break;
    }

    // Update toggle button badge
    _updateBadge(data);
}

function _updateBadge(data) {
    var badge = document.getElementById('orchestra-escalation-count');
    if (!badge) return;
    if (_session && _session.active_escalation) {
        badge.textContent = '!';
        badge.classList.remove('hidden');
    } else {
        badge.classList.add('hidden');
    }
}

// ═══════════════════════════════════════════════════════════════════
// Window Exposures
// ═══════════════════════════════════════════════════════════════════

window.toggleOrchestraPanel = toggleOrchestraPanel;
window.openOrchestraPanel = openOrchestraPanel;
window.closeOrchestraPanel = closeOrchestraPanel;
window.refreshOrchestraPanel = refreshOrchestraPanel;
window._orchestraStart = _orchestraStart;
window._orchestraPause = _orchestraPause;
window._orchestraResume = _orchestraResume;
window._orchestraStop = _orchestraStop;
window._orchestraInterruptWorker = _orchestraInterruptWorker;
window._toggleOrchestraConfig = _toggleOrchestraConfig;
window._handleOrchestraSSE = handleOrchestraSSE;

export {
    toggleOrchestraPanel,
    openOrchestraPanel,
    closeOrchestraPanel,
    refreshOrchestraPanel,
    handleOrchestraSSE,
};
