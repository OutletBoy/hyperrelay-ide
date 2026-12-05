/**
 * T3.3.4 Slice 07 — Orchestra Mode Controller
 * ==============================================
 * Handles Orchestra mode lifecycle: start/stop sessions when mode is
 * selected/deselected, sync state on chat switch, manage panel visibility.
 *
 * Follows the same pattern as heartbeat-mode-controller.js.
 *
 * Created: T3.3.4 Slice 07 — 2026-03-21
 */

'use strict';

// ═══════════════════════════════════════════════════════════════════
// Helpers
// ═══════════════════════════════════════════════════════════════════

function _parseJson(response) {
    return response.text().then(function (raw) {
        if (!raw) return {};
        try { return JSON.parse(raw); }
        catch (_) { return { ok: false, error: raw }; }
    });
}

function _notify(message, type) {
    type = type || 'info';
    if (typeof window.showToast === 'function') {
        window.showToast(message, type);
        return;
    }
    (type === 'error' ? console.error : console.log)(message);
}

function _restoreSelector(mode) {
    var sel = document.getElementById('interaction-mode-selector');
    if (sel) sel.value = mode;
    if (typeof window._applyModeVisuals === 'function') {
        window._applyModeVisuals(mode);
    }
}

function _getContext() {
    var agentId = window.activeAgentId || '';
    if (!agentId) {
        var sel = document.getElementById('target-selector');
        // Sprint 12.7 dead-code sweep 2026-05-22: replaced the legacy
        // windsurf/antigravity filter with the canonical __none__
        // sentinel filter (post-HOTFIX-remove-placeholder-targets at
        // 38673a4 + HOTFIX-no-model-sentinel chain).  The dropdown can
        // no longer emit those placeholder values; only the sentinel
        // and real agent ids remain.
        if (sel && sel.value && sel.value !== '__none__') {
            agentId = sel.value;
        }
    }
    return {
        agentId: String(agentId).trim(),
        chatFile: String(window.currentChat || 'default.json').trim() || 'default.json',
    };
}

function _commitMode(mode, options) {
    options = options || {};
    if (typeof window.commitInteractionMode === 'function') {
        return window.commitInteractionMode(mode, options);
    }
    window.interactionMode = mode;
    _restoreSelector(mode);
    return Promise.resolve(true);
}

// ═══════════════════════════════════════════════════════════════════
// Orchestra Session API
// ═══════════════════════════════════════════════════════════════════

async function _findOrCreateSession(context) {
    // Check if a session already exists for this chat
    var statusRes = await fetch(
        '/api/orchestra/status?chat_file=' + encodeURIComponent(context.chatFile)
    );
    var statusData = await _parseJson(statusRes);
    if (statusData.session) {
        return statusData.session;
    }

    // No existing session — create one
    var createRes = await fetch('/api/orchestra/create', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
            chat_file: context.chatFile,
            supervisor_agent_id: context.agentId,
            supervisor_agent_name: _getAgentName(context.agentId),
        }),
    });
    var createData = await _parseJson(createRes);
    if (!createRes.ok || createData.error) {
        throw new Error(createData.error || createData.message || 'Failed to create Orchestra session');
    }
    return createData;
}

async function _loadOrchestraStatus(chatFile) {
    var res = await fetch(
        '/api/orchestra/status?chat_file=' + encodeURIComponent(chatFile)
    );
    var data = await _parseJson(res);
    return data;
}

function _getAgentName(agentId) {
    // Try to resolve name from agent roster
    if (window.agentConfigs && Array.isArray(window.agentConfigs)) {
        for (var i = 0; i < window.agentConfigs.length; i++) {
            if (window.agentConfigs[i].agent_id === agentId) {
                return window.agentConfigs[i].agent_name || window.agentConfigs[i].name || agentId;
            }
        }
    }
    return agentId;
}

// ═══════════════════════════════════════════════════════════════════
// Mode Transitions
// ═══════════════════════════════════════════════════════════════════

async function startOrchestraMode(mode, options) {
    options = options || {};
    var currentMode = String(window.interactionMode || 'code').trim();
    var context = _getContext();

    if (!context.agentId) {
        _restoreSelector(currentMode);
        _notify('Select an active agent before starting Orchestra.', 'warning');
        return false;
    }

    try {
        var session = await _findOrCreateSession(context);
        window._orchestraSessionId = session.id;

        // Open the panel automatically
        if (typeof window.openOrchestraPanel === 'function') {
            window.openOrchestraPanel();
        }

        await _commitMode(mode, options);
        _notify('🤖 Orchestra mode active — configure and start in the panel', 'info');
        return true;
    } catch (err) {
        _restoreSelector(currentMode);
        _notify('Orchestra start failed: ' + err.message, 'error');
        return false;
    }
}

async function stopOrchestraMode(mode, options) {
    options = options || {};
    var context = _getContext();

    // Stop any running supervisor
    if (window._orchestraSessionId) {
        try {
            await fetch('/api/orchestra/stop', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    session_id: window._orchestraSessionId,
                    reason: 'mode_switch',
                }),
            });
        } catch (_) { }
        window._orchestraSessionId = null;
    }

    // Close the panel
    if (typeof window.closeOrchestraPanel === 'function') {
        window.closeOrchestraPanel();
    }

    await _commitMode(mode, options);
    return true;
}

async function handleModeChange(mode, options) {
    options = options || {};
    var normalized = String(mode || '').trim();
    if (!normalized) return false;

    // Entering Orchestra mode
    if (normalized === 'orchestra') {
        return startOrchestraMode(normalized, options);
    }

    // Leaving Orchestra mode
    if (String(window.interactionMode || '').trim() === 'orchestra') {
        return stopOrchestraMode(normalized, options);
    }

    // Not related to Orchestra — pass through
    return null;
}

async function syncOrchestraForCurrentChat() {
    var context = _getContext();
    try {
        var data = await _loadOrchestraStatus(context.chatFile);
        if (data.session && data.active) {
            window._orchestraSessionId = data.session.id;
            if (typeof window.refreshOrchestraPanel === 'function') {
                window.refreshOrchestraPanel();
            }
            return 'orchestra';
        } else if (data.session) {
            window._orchestraSessionId = data.session.id;
            return null; // Session exists but not running — don't force mode
        }
    } catch (_) { }
    window._orchestraSessionId = null;
    return null;
}

// ═══════════════════════════════════════════════════════════════════
// Window Exposures
// ═══════════════════════════════════════════════════════════════════

window.OrchestraModeController = {
    handleModeChange: handleModeChange,
    syncCurrentChat: syncOrchestraForCurrentChat,
    startMode: startOrchestraMode,
    stopMode: stopOrchestraMode,
};

export {
    handleModeChange,
    startOrchestraMode,
    stopOrchestraMode,
    syncOrchestraForCurrentChat,
};
