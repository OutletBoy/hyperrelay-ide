import { normalizeHeartbeatConfigForRequest } from '../settings-tabs/customizations/sections/heartbeat-runtime-config.js';

function parseJsonResponse(response) {
    return response.text().then((rawText) => {
        if (!rawText) {
            return {};
        }
        try {
            return JSON.parse(rawText);
        } catch (error) {
            return { ok: false, error: rawText, message: rawText };
        }
    });
}

function getActiveHeartbeatContext(overrides = {}) {
    // Fallback chain: explicit override → global activeAgentId → target-selector dropdown.
    // After page load / server restart, activeAgentId may be null even though the
    // dropdown visually shows a selected agent. Reading the dropdown value prevents
    // the "Select an active agent" error in that scenario.
    let agentId = overrides.agentId ?? window.activeAgentId ?? '';
    if (!agentId) {
        const sel = document.getElementById('target-selector');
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
        chatFile: String(overrides.chatFile ?? window.currentChat ?? 'default.json').trim() || 'default.json',
    };
}

function notify(message, type = 'info') {
    if (typeof window.showToast === 'function') {
        window.showToast(message, type);
        return;
    }
    const logger = type === 'error' ? console.error : console.log;
    logger(message);
}

function restoreSelector(mode) {
    const selector = document.getElementById('interaction-mode-selector');
    if (selector) {
        selector.value = mode;
    }
    if (typeof window._applyModeVisuals === 'function') {
        window._applyModeVisuals(mode);
    }
}

function getHeartbeatIndicatorStore() {
    if (!window.heartbeatChatIndicators || typeof window.heartbeatChatIndicators !== 'object') {
        window.heartbeatChatIndicators = {};
    }
    return window.heartbeatChatIndicators;
}

function getFallbackNonHeartbeatMode(currentMode = '') {
    const normalizedCurrentMode = String(currentMode || '').trim();
    if (normalizedCurrentMode && normalizedCurrentMode !== 'heartbeat') {
        return normalizedCurrentMode;
    }
    const remembered = String(
        window.lastNonHeartbeatInteractionMode
        || localStorage.getItem('hyperrelay_last_non_heartbeat_interaction_mode')
        || 'code',
    ).trim();
    if (!remembered || remembered === 'heartbeat') {
        return 'code';
    }
    return remembered;
}

function buildIdeStatePayload(mode, context, options = {}) {
    if (options.ideStatePayload && typeof options.ideStatePayload === 'object') {
        return { ...options.ideStatePayload };
    }
    const payload = { mode };
    if (context.chatFile) {
        payload.chat = context.chatFile;
    }
    if (context.agentId) {
        payload.agent = context.agentId;
    }
    return payload;
}

function deriveHeartbeatSurfaceState(statusPayload) {
    const session = statusPayload?.session || null;
    const beats = Array.isArray(statusPayload?.beats) ? statusPayload.beats : [];
    const latestBeat = beats[0] || null;
    if (!session) {
        return 'stopped';
    }
    if (session.last_error || latestBeat?.state === 'error' || latestBeat?.decision_kind === 'alert') {
        return 'alerting';
    }
    if (session.runtime_state === 'running' || session.runtime_state === 'waiting_authorization' || session.active_task_id) {
        return 'active';
    }
    return 'sleeping';
}

function broadcastHeartbeatIndicators() {
    document.dispatchEvent(new CustomEvent('hyperrelay:heartbeat-indicators-updated', {
        detail: { indicators: { ...getHeartbeatIndicatorStore() } },
    }));
    if (window.ChatSwitcher && typeof window.ChatSwitcher.sync === 'function') {
        window.ChatSwitcher.sync();
    }
}

async function loadHeartbeatStatus(agentId, chatFile) {
    if (!agentId) {
        return { session: null, tasks: [], ledger: [], beats: [] };
    }
    const url = `/api/heartbeat/status?agent_id=${encodeURIComponent(agentId)}&chat_file=${encodeURIComponent(chatFile)}`;
    const response = await fetch(url);
    const payload = await parseJsonResponse(response);
    if (!response.ok || payload.ok === false) {
        throw new Error(payload.message || payload.error || 'Failed to load Heartbeat status');
    }
    return payload;
}

async function refreshHeartbeatChatIndicators({ agentId, chatFile, statusPayload } = {}) {
    const context = getActiveHeartbeatContext({ agentId, chatFile });
    const payload = statusPayload || await loadHeartbeatStatus(context.agentId, context.chatFile);
    const session = payload?.session || null;
    const indicator = {
        state: deriveHeartbeatSurfaceState(payload),
        runtimeState: String(session?.runtime_state || '').trim(),
        activeTaskId: String(session?.active_task_id || '').trim(),
        nextDueAt: String(session?.planner_next_due_at || '').trim(),
        nextWindowStartAt: String(session?.planner_next_window_start_at || '').trim(),
        updatedAt: new Date().toISOString(),
        agentId: context.agentId,
    };
    getHeartbeatIndicatorStore()[context.chatFile] = indicator;
    broadcastHeartbeatIndicators();
    return indicator;
}

function clearHeartbeatChatIndicator(chatFile) {
    const activeChatFile = String(chatFile || '').trim() || 'default.json';
    getHeartbeatIndicatorStore()[activeChatFile] = {
        state: 'stopped',
        runtimeState: '',
        activeTaskId: '',
        nextDueAt: '',
        nextWindowStartAt: '',
        updatedAt: new Date().toISOString(),
        agentId: '',
    };
    broadcastHeartbeatIndicators();
}

function getHeartbeatStateForChat(chatFile) {
    const key = String(chatFile || '').trim() || 'default.json';
    return getHeartbeatIndicatorStore()[key] || { state: 'stopped' };
}

async function commitMode(mode, options = {}) {
    if (typeof window.commitInteractionMode === 'function') {
        return window.commitInteractionMode(mode, options);
    }
    window.interactionMode = mode;
    restoreSelector(mode);
    return true;
}

async function startHeartbeatMode(mode, options = {}) {
    const currentMode = String(window.interactionMode || 'code').trim() || 'code';
    const context = getActiveHeartbeatContext(options);
    if (!context.agentId) {
        restoreSelector(currentMode);
        notify('Select an active agent before starting Heartbeat.', 'warning');
        return false;
    }

    let statusPayload = await loadHeartbeatStatus(context.agentId, context.chatFile);
    if (!statusPayload.session) {
        const response = await fetch('/api/heartbeat/start', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                agent_id: context.agentId,
                chat_file: context.chatFile,
                config: normalizeHeartbeatConfigForRequest(),
            }),
        });
        const payload = await parseJsonResponse(response);
        if (!response.ok || payload.ok === false) {
            restoreSelector(currentMode);
            notify(`Heartbeat start failed: ${payload.message || payload.error || 'Unknown error'}`, 'error');
            return false;
        }
        statusPayload = payload.status || await loadHeartbeatStatus(context.agentId, context.chatFile);
        // Refresh file tree so auto-created HEARTBEAT.md appears immediately
        if (typeof window.loadFileTree === 'function') {
            window.loadFileTree();
        }
    }

    await refreshHeartbeatChatIndicators({
        agentId: context.agentId,
        chatFile: context.chatFile,
        statusPayload,
    });

    await commitMode(mode, {
        ...options,
        ideStatePayload: buildIdeStatePayload(mode, context, options),
    });

    // Phase 5.1: Start the countdown timer immediately
    if (window.HeartbeatCountdown && typeof window.HeartbeatCountdown.start === 'function') {
        window.HeartbeatCountdown.start();
    }
    return true;
}

async function stopHeartbeatMode(mode, options = {}) {
    const context = getActiveHeartbeatContext(options);
    const currentMode = String(window.interactionMode || 'heartbeat').trim() || 'heartbeat';
    if (!context.agentId) {
        restoreSelector(currentMode);
        notify('Select an active agent before changing Heartbeat mode.', 'warning');
        return false;
    }

    // Kill in-flight beat rendering FIRST (same as stopGeneration)
    if (window._externalStreamHandler && typeof window._externalStreamHandler.forceFinalize === 'function') {
        window._externalStreamHandler.forceFinalize();
    }
    if (typeof window.abortAllStreams === 'function') {
        window.abortAllStreams({ source: 'MODE_SWITCH' });
    }

    const statusPayload = await loadHeartbeatStatus(context.agentId, context.chatFile);
    if (statusPayload.session) {
        const response = await fetch('/api/heartbeat/stop', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                agent_id: context.agentId,
                chat_file: context.chatFile,
            }),
        });
        const payload = await parseJsonResponse(response);
        if (!response.ok || payload.ok === false) {
            restoreSelector('heartbeat');
            notify(`Heartbeat stop failed: ${payload.message || payload.error || 'Unknown error'}`, 'error');
            return false;
        }
        await refreshHeartbeatChatIndicators({
            agentId: context.agentId,
            chatFile: context.chatFile,
            statusPayload: payload.status,
        });
    } else {
        clearHeartbeatChatIndicator(context.chatFile);
    }

    await commitMode(mode, {
        ...options,
        ideStatePayload: buildIdeStatePayload(mode, context, options),
    });

    // Phase 5.1: Stop the countdown timer immediately
    if (window.HeartbeatCountdown && typeof window.HeartbeatCountdown.stop === 'function') {
        window.HeartbeatCountdown.stop();
    }
    return true;
}

async function handleModeChange(mode, options = {}) {
    const normalizedMode = String(mode || '').trim();
    if (!normalizedMode) {
        return false;
    }
    if (options.skipHeartbeatLifecycle) {
        const result = await commitMode(normalizedMode, options);
        // Even when skipping lifecycle (e.g. started from another window), refresh
        // heartbeat chat indicators so the chat switcher shows the heart icon.
        if (normalizedMode === 'heartbeat') {
            const ctx = getActiveHeartbeatContext(options);
            if (ctx.agentId) {
                const statusPayload = await loadHeartbeatStatus(ctx.agentId, ctx.chatFile);
                await refreshHeartbeatChatIndicators({
                    agentId: ctx.agentId,
                    chatFile: ctx.chatFile,
                    statusPayload,
                });
            }
            // Start countdown timer for the remotely started heartbeat
            if (window.HeartbeatCountdown && typeof window.HeartbeatCountdown.start === 'function') {
                window.HeartbeatCountdown.start();
            }
        }
        return result;
    }
    if (normalizedMode === 'heartbeat') {
        return startHeartbeatMode(normalizedMode, options);
    }
    if (String(window.interactionMode || '').trim() === 'heartbeat') {
        return stopHeartbeatMode(normalizedMode, options);
    }
    return commitMode(normalizedMode, {
        ...options,
        ideStatePayload: buildIdeStatePayload(normalizedMode, getActiveHeartbeatContext(options), options),
    });
}

// toolsfirst S5 fix-1: a chat switch re-applies the person's SAVED pick (the shown mode
// may be the chat's followed AI mode, which is never saved), and as a page sync it is not
// the person's pick: no /set-mode, no person-change counter move.
function savedPickForSync() {
    let saved = '';
    try { saved = localStorage.getItem('hyperrelay_interaction_mode') || ''; } catch (_) { /* private mode */ }
    return getFallbackNonHeartbeatMode(saved || window.interactionMode);
}

async function syncHeartbeatModeForCurrentChat(options = {}) {
    const context = getActiveHeartbeatContext(options);
    if (!context.agentId) {
        clearHeartbeatChatIndicator(context.chatFile);
        const fallbackMode = savedPickForSync();
        await commitMode(fallbackMode, {
            ...options,
            skipHeartbeatLifecycle: true,
            suppressToast: true,
            pageSync: true,
        });
        return fallbackMode;
    }

    const statusPayload = await loadHeartbeatStatus(context.agentId, context.chatFile);
    await refreshHeartbeatChatIndicators({
        agentId: context.agentId,
        chatFile: context.chatFile,
        statusPayload,
    });
    const nextMode = statusPayload.session ? 'heartbeat' : savedPickForSync();
    await commitMode(nextMode, {
        ...options,
        skipHeartbeatLifecycle: true,
        suppressToast: true,
        pageSync: true,
    });
    return nextMode;
}

window.refreshHeartbeatChatIndicators = refreshHeartbeatChatIndicators;
window.syncHeartbeatModeForCurrentChat = syncHeartbeatModeForCurrentChat;
window.HeartbeatModeController = {
    handleModeChange,
    getHeartbeatStateForChat,
    refreshIndicators: refreshHeartbeatChatIndicators,
    syncCurrentChat: syncHeartbeatModeForCurrentChat,
};

export {
    clearHeartbeatChatIndicator,
    getHeartbeatStateForChat,
    handleModeChange,
    refreshHeartbeatChatIndicators,
    syncHeartbeatModeForCurrentChat,
};
