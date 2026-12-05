/**
 * T3.3.4 Slice 07 — Orchestra Config UI
 * ========================================
 * Configuration section inside the Orchestra panel.
 * Renders supervisor picker, worker multi-select, mission link,
 * safety policy tweaks, and cycle interval.
 *
 * Supports auto-detection from current chat + manual override.
 *
 * Created: T3.3.4 Slice 07 — 2026-03-21
 */

'use strict';

// ═══════════════════════════════════════════════════════════════════
// Render Config Section
// ═══════════════════════════════════════════════════════════════════

function renderOrchestraConfig(session) {
    var html = '<div class="px-3 py-2 space-y-2 text-xs">';

    // Supervisor
    html += _renderSupervisorPicker(session);

    // Workers
    html += _renderWorkerPicker(session);

    // Mission
    html += _renderMissionInput(session);

    // Cycle interval
    html += _renderCycleInterval(session);

    // V2 Mode toggle (Phase 2A)
    html += _renderV2Toggle(session);

    // Auto-detect button
    html += '<div class="pt-1">'
        + '<button id="orchestra-auto-detect-btn" '
        + 'class="w-full bg-[#27272a] hover:bg-[#333] text-gray-400 text-[10px] px-2 py-1 rounded border border-[#3f3f46] transition-colors">'
        + '<i class="fa-solid fa-wand-magic-sparkles mr-1 text-emerald-400"></i>'
        + 'Auto-detect from chat context'
        + '</button></div>';

    html += '</div>';
    return html;
}

function _renderSupervisorPicker(session) {
    // Priority: 1) persisted config, 2) session value, 3) main chat LLM
    var stored = _getStoredConfig();
    var currentId = (stored && stored.supervisor) ? stored.supervisor
        : (session ? session.supervisor_agent_id : '')
        || window.activeAgentId || '';
    var agents = _getAgentOptions();

    var html = '<div>'
        + '<label class="text-[10px] text-gray-500 font-bold uppercase block mb-0.5">'
        + '<i class="fa-solid fa-crown mr-1 text-amber-400"></i>Supervisor</label>'
        + '<select id="orchestra-supervisor-select" '
        + 'class="w-full bg-[#1e1e21] border border-[#3f3f46] rounded px-2 py-1 text-xs text-gray-300 focus:outline-none focus:border-emerald-500">';

    for (var i = 0; i < agents.length; i++) {
        var a = agents[i];
        var selected = a.id === currentId ? ' selected' : '';
        html += '<option value="' + _escAttr(a.id) + '"' + selected + '>'
            + _escHtml(a.name || a.id) + '</option>';
    }

    html += '</select></div>';
    return html;
}

function _renderWorkerPicker(session) {
    // Priority: 1) persisted config, 2) session workers
    var stored = _getStoredConfig();
    var existingWorkers = session && session.workers ? session.workers : [];
    var existingIds = {};
    if (stored && stored.workers && Object.keys(stored.workers).length > 0) {
        // Restore from localStorage
        for (var wid in stored.workers) {
            if (stored.workers.hasOwnProperty(wid) && stored.workers[wid].checked) {
                existingIds[wid] = stored.workers[wid].role || '';
            }
        }
    } else {
        for (var i = 0; i < existingWorkers.length; i++) {
            existingIds[existingWorkers[i].agent_id] = existingWorkers[i].role || '';
        }
    }
    var agents = _getAgentOptions();

    var html = '<div>'
        + '<label class="text-[10px] text-gray-500 font-bold uppercase block mb-0.5">'
        + '<i class="fa-solid fa-users mr-1 text-blue-400"></i>Workers '
        + '<span class="text-gray-600 font-normal">(check to include)</span></label>'
        + '<div class="space-y-0.5 max-h-[120px] overflow-y-auto" id="orchestra-worker-list">';

    for (var j = 0; j < agents.length; j++) {
        var a = agents[j];
        var checked = existingIds[a.id] !== undefined ? ' checked' : '';
        var role = existingIds[a.id] || '';
        html += '<div class="flex items-center gap-1.5 py-0.5">'
            + '<input type="checkbox" id="orchestra-worker-' + j + '" '
            + 'data-agent-id="' + _escAttr(a.id) + '" '
            + 'class="orchestra-worker-checkbox rounded border-gray-600 bg-[#1e1e21] text-emerald-500 focus:ring-emerald-500 w-3 h-3"'
            + checked + '>'
            + '<label for="orchestra-worker-' + j + '" class="text-gray-400 flex-1 truncate">'
            + _escHtml(a.name || a.id) + '</label>'
            + '<input type="text" placeholder="role" '
            + 'data-agent-id="' + _escAttr(a.id) + '" '
            + 'value="' + _escAttr(role) + '" '
            + 'class="orchestra-worker-role bg-[#1e1e21] border border-[#3f3f46] rounded px-1 py-0.5 text-[10px] text-gray-500 w-16 focus:outline-none focus:border-emerald-500">'
            + '</div>';
    }

    html += '</div></div>';
    return html;
}

function _renderMissionInput(session) {
    var stored = _getStoredConfig();
    var missionGoal = '';
    if (stored && stored.mission) {
        missionGoal = stored.mission;
    } else if (session && session.mission && session.mission.goal) {
        missionGoal = session.mission.goal;
    }

    var html = '<div>'
        + '<label class="text-[10px] text-gray-500 font-bold uppercase block mb-0.5">'
        + '<i class="fa-solid fa-bullseye mr-1 text-rose-400"></i>Mission</label>'
        + '<textarea id="orchestra-mission-input" rows="3" '
        + 'placeholder="Paste mission markdown or describe the goal..." '
        + 'class="w-full bg-[#1e1e21] border border-[#3f3f46] rounded px-2 py-1 text-xs text-gray-300 resize-none focus:outline-none focus:border-emerald-500">'
        + _escHtml(missionGoal) + '</textarea>'
        + '</div>';
    return html;
}

function _renderV2Toggle(session) {
    var stored = _getStoredConfig();
    // V2 defaults ON. Only uncheck if stored config explicitly has v2Enabled===false.
    var checked = (!stored || stored.v2Enabled !== false) ? ' checked' : '';
    // Also check if session already has v2_enabled set
    if (!checked && session && session.v2_enabled) checked = ' checked';
    return '<div class="flex items-center gap-2 pt-1">'
        + '<input type="checkbox" id="orchestra-v2-toggle" '
        + 'class="orchestra-config-field accent-emerald-500 w-3.5 h-3.5 cursor-pointer"'
        + checked + '>'
        + '<label for="orchestra-v2-toggle" class="text-[10px] text-gray-400 cursor-pointer">'
        + '<i class="fa-solid fa-bolt mr-1 text-amber-400"></i>'
        + 'V2 Mode <span class="text-amber-400/70">(experimental)</span>'
        + '</label></div>';
}

function _renderCycleInterval(session) {
    var stored = _getStoredConfig();
    var intervalVal = (stored && stored.cycleInterval) ? stored.cycleInterval : 30;
    var html = '<div class="flex items-center gap-2">'
        + '<label class="text-[10px] text-gray-500 font-bold uppercase whitespace-nowrap">'
        + '<i class="fa-solid fa-clock mr-1 text-gray-500"></i>Cycle interval</label>'
        + '<input type="number" id="orchestra-cycle-interval" min="10" max="300" value="' + intervalVal + '" '
        + 'class="w-16 bg-[#1e1e21] border border-[#3f3f46] rounded px-2 py-0.5 text-xs text-gray-300 focus:outline-none focus:border-emerald-500">'
        + '<span class="text-[10px] text-gray-600">sec</span>'
        + '</div>';
    return html;
}

// ═══════════════════════════════════════════════════════════════════
// Get Config Values (read from DOM)
// ═══════════════════════════════════════════════════════════════════

function getConfigValues() {
    var result = {
        supervisorAgentId: '',
        workers: [],
        missionMarkdown: '',
        cycleInterval: 30,
        safetyPolicy: null,
        v2Enabled: true,
    };

    var supSel = document.getElementById('orchestra-supervisor-select');
    if (supSel) result.supervisorAgentId = supSel.value;

    var checkboxes = document.querySelectorAll('.orchestra-worker-checkbox:checked');
    var roles = document.querySelectorAll('.orchestra-worker-role');
    var roleMap = {};
    for (var r = 0; r < roles.length; r++) {
        var rId = roles[r].getAttribute('data-agent-id');
        if (rId) roleMap[rId] = roles[r].value || '';
    }
    for (var c = 0; c < checkboxes.length; c++) {
        var agentId = checkboxes[c].getAttribute('data-agent-id');
        if (agentId) {
            result.workers.push({
                agent_id: agentId,
                role: roleMap[agentId] || '',
            });
        }
    }

    var missionEl = document.getElementById('orchestra-mission-input');
    if (missionEl) result.missionMarkdown = missionEl.value.trim();

    var intervalEl = document.getElementById('orchestra-cycle-interval');
    if (intervalEl) result.cycleInterval = parseInt(intervalEl.value, 10) || 30;

    var v2Toggle = document.getElementById('orchestra-v2-toggle');
    if (v2Toggle) result.v2Enabled = v2Toggle.checked;

    return result;
}

// ═══════════════════════════════════════════════════════════════════
// Auto-Detect Agents from Chat Context
// ═══════════════════════════════════════════════════════════════════

function autoDetectAgents() {
    // Current agent = supervisor
    var currentAgent = window.activeAgentId || '';
    if (currentAgent) {
        var supSel = document.getElementById('orchestra-supervisor-select');
        if (supSel) supSel.value = currentAgent;
    }

    // All other configured agents = workers
    var agents = _getAgentOptions();
    var checkboxes = document.querySelectorAll('.orchestra-worker-checkbox');
    for (var i = 0; i < checkboxes.length; i++) {
        var agentId = checkboxes[i].getAttribute('data-agent-id');
        checkboxes[i].checked = (agentId !== currentAgent);
    }

    if (typeof window.showToast === 'function') {
        window.showToast('Auto-detected: ' + _getAgentName(currentAgent) + ' as Supervisor, '
            + (agents.length - 1) + ' workers', 'info');
    }
}

// ═══════════════════════════════════════════════════════════════════
// Agent Roster Helpers
// ═══════════════════════════════════════════════════════════════════

function _getAgentOptions() {
    var agents = [];
    if (window.agentConfigs && Array.isArray(window.agentConfigs)) {
        for (var i = 0; i < window.agentConfigs.length; i++) {
            var cfg = window.agentConfigs[i];
            agents.push({
                id: cfg.agent_id || cfg.id || '',
                name: cfg.agent_name || cfg.name || cfg.agent_id || '',
            });
        }
    }
    // Fallback: read from target-selector dropdown
    if (agents.length === 0) {
        var sel = document.getElementById('target-selector');
        if (sel) {
            for (var j = 0; j < sel.options.length; j++) {
                var opt = sel.options[j];
                if (opt.value && opt.value !== 'windsurf' && opt.value !== 'antigravity') {
                    agents.push({ id: opt.value, name: opt.textContent || opt.value });
                }
            }
        }
    }
    return agents;
}

function _getAgentName(agentId) {
    var agents = _getAgentOptions();
    for (var i = 0; i < agents.length; i++) {
        if (agents[i].id === agentId) return agents[i].name;
    }
    return agentId;
}

// ═══════════════════════════════════════════════════════════════════
// Per-Chat Config Persistence (localStorage)
// ═══════════════════════════════════════════════════════════════════

var _STORAGE_PREFIX = 'orchestra_config_';

function _getStorageKey() {
    var chat = String(window.currentChat || '').trim();
    if (!chat) return null;
    return _STORAGE_PREFIX + chat;
}

function _getStoredConfig() {
    var key = _getStorageKey();
    if (!key) return null;
    try {
        var raw = localStorage.getItem(key);
        if (!raw) return null;
        return JSON.parse(raw);
    } catch (_) { return null; }
}

function saveConfigToStorage(configState) {
    var key = _getStorageKey();
    if (!key || !configState) return;
    try {
        localStorage.setItem(key, JSON.stringify(configState));
    } catch (_) { }
}

function loadConfigFromStorage() {
    return _getStoredConfig();
}

function clearConfigFromStorage() {
    var key = _getStorageKey();
    if (!key) return;
    try { localStorage.removeItem(key); } catch (_) { }
}

// ═══════════════════════════════════════════════════════════════════
// Escaping
// ═══════════════════════════════════════════════════════════════════

function _escHtml(s) {
    if (!s) return '';
    var d = document.createElement('div');
    d.textContent = s;
    return d.innerHTML;
}

function _escAttr(s) {
    if (!s) return '';
    return String(s).replace(/"/g, '&quot;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

// ═══════════════════════════════════════════════════════════════════
// Exports
// ═══════════════════════════════════════════════════════════════════

export { renderOrchestraConfig, getConfigValues, autoDetectAgents, saveConfigToStorage, loadConfigFromStorage, clearConfigFromStorage };
