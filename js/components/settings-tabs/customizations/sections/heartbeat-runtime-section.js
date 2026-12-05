import {
    clearElement,
    createElement,
    getActiveAgentContext,
    parseJsonResponse,
    saveAiConfig,
    showNotification,
} from '../customizations-shared.js';
import {
    createFieldLabel,
} from '../customizations-ui-kit.js';
import {
    ensureHeartbeatConfig,
    normalizeHeartbeatConfigForRequest,
} from './heartbeat-runtime-config.js';
import {
    buildHeartbeatPlannerActiveHoursCard,
    buildHeartbeatPlannerContextCard,
    buildHeartbeatPlannerModelOverrideCard,
    buildHeartbeatPlannerProactivityCard,
    readHeartbeatPlannerControlsIntoConfig,
} from './heartbeat-runtime-planner-controls.js';
import {
    normalizeHeartbeatBeatEntries,
    renderHeartbeatBeatDebugPane,
} from '../../../heartbeat/index.js';

function getHeartbeatContainer() {
    return document.getElementById('customizations-section-content');
}

async function syncHeartbeatModeBinding(agentId, chatFile) {
    if (typeof window.setInteractionMode !== 'function') {
        return;
    }
    const committed = await window.setInteractionMode('heartbeat', {
        skipHeartbeatLifecycle: true,
        suppressToast: true,
        ideStatePayload: { mode: 'heartbeat', chat: chatFile, agent: agentId },
    });
    if (!committed) {
        throw new Error('Heartbeat mode binding failed');
    }
}

async function loadHeartbeatStatus() {
    const { agentId, chatFile } = getActiveAgentContext();
    if (!agentId) {
        return { session: null, tasks: [], ledger: [], beats: [], missingAgent: true, chatFile };
    }
    const url = `/api/heartbeat/status?agent_id=${encodeURIComponent(agentId)}&chat_file=${encodeURIComponent(chatFile)}`;
    const response = await fetch(url);
    const payload = await parseJsonResponse(response);
    if (!response.ok || payload.ok === false) {
        throw new Error(payload.message || payload.error || 'Failed to load Heartbeat status');
    }
    return payload;
}

function createStatusBadge(text, tone) {
    return createElement('span', {
        className: `rounded-full px-2 py-0.5 text-[10px] font-semibold ${tone}`,
        text,
    });
}

function getRuntimeBadge(runtimeState) {
    if (runtimeState === 'running') {
        return createStatusBadge('RUNNING', 'bg-emerald-600/20 text-emerald-200');
    }
    if (runtimeState === 'paused') {
        return createStatusBadge('PAUSED', 'bg-amber-600/20 text-amber-200');
    }
    return createStatusBadge('IDLE', 'bg-slate-800 text-gray-300');
}

function buildHeartbeatStatusCard(statusPayload) {
    const session = statusPayload?.session || null;
    const tasks = Array.isArray(statusPayload?.tasks) ? statusPayload.tasks : [];
    const ledger = Array.isArray(statusPayload?.ledger) ? statusPayload.ledger : [];
    const beats = normalizeHeartbeatBeatEntries(statusPayload?.beats);
    const { agentId, chatFile } = getActiveAgentContext();
    const card = createElement('div', {
        className: 'rounded-2xl border border-slate-800 bg-slate-950/80 p-4 space-y-4',
    });
    card.appendChild(createElement('div', { className: 'flex flex-wrap items-start justify-between gap-3' }, [
        createElement('div', { className: 'space-y-1' }, [
            createElement('div', { className: 'flex items-center gap-2 flex-wrap' }, [
                createElement('h4', { className: 'text-sm font-bold text-rose-300', text: 'Active Runtime Status' }),
                getRuntimeBadge(session?.runtime_state || 'idle'),
            ]),
            createElement('div', {
                className: 'text-xs text-gray-400',
                text: agentId ? `Agent ${agentId} · Chat ${chatFile}` : 'Pick an active agent to inspect a live Heartbeat session.',
            }),
        ]),
        createElement('div', { className: 'flex flex-wrap gap-2' }, [
            buildHeartbeatActionButton('Refresh', 'fa-rotate', renderHeartbeatRuntimeSection, 'secondary'),
            buildHeartbeatActionButton('Start', 'fa-play', startHeartbeatRuntime, 'primary', !agentId),
            buildHeartbeatActionButton('Stop', 'fa-stop', () => stopHeartbeatRuntime(false), 'warning', !agentId),
            buildHeartbeatActionButton('Force Stop', 'fa-skull-crossbones', () => stopHeartbeatRuntime(true), 'danger', !agentId),
        ]),
    ]));

    if (!agentId) {
        card.appendChild(createElement('div', {
            className: 'rounded-xl border border-slate-800 bg-black/20 px-4 py-6 text-sm text-gray-500 text-center',
            text: 'Heartbeat status is scoped to the currently active agent and chat.',
        }));
        return card;
    }

    card.appendChild(createElement('div', { className: 'grid grid-cols-2 xl:grid-cols-5 gap-3' }, [
        buildMetricCard('Session', session?.session_id ? session.session_id.slice(0, 12) : 'None'),
        buildMetricCard('Active Task', session?.active_task_id || 'None'),
        buildMetricCard('Queued Tasks', String(tasks.length)),
        buildMetricCard('Ledger Entries', String(ledger.length)),
        buildMetricCard('Planner Beats', String(beats.length)),
    ]));

    card.appendChild(createElement('div', { className: 'grid grid-cols-1 md:grid-cols-2 gap-3' }, [
        buildDetailBlock('Session Details', [
            ['Relay Policy', session?.relay_policy || 'free_chain'],
            ['Paused Reason', session?.paused_reason || '—'],
            ['Last Error', session?.last_error || '—'],
            ['Updated At', session?.updated_at || '—'],
        ]),
        buildDetailBlock('Runtime Config', [
            ['Interval Minutes', String(session?.config?.interval_minutes || ensureHeartbeatConfig().interval_minutes)],
            ['Dispatch Enabled', String(session?.config?.task_dispatch_enabled ?? ensureHeartbeatConfig().task_dispatch_enabled)],
            ['Chat File', session?.config?.chat_file || chatFile],
            ['Owner Agent', session?.config?.owner_agent_id || session?.owner_agent_id || '—'],
        ]),
    ]));

    card.appendChild(renderHeartbeatBeatDebugPane({ ...statusPayload, beats }, { title: 'Beat Inspector' }));

    return card;
}

function buildMetricCard(label, value) {
    return createElement('div', {
        className: 'rounded-xl border border-slate-800 bg-black/20 p-3 text-center space-y-1',
    }, [
        createElement('div', { className: 'text-lg font-bold text-rose-200 break-words', text: value }),
        createElement('div', { className: 'text-[10px] uppercase tracking-wide text-gray-500', text: label }),
    ]);
}

function buildDetailBlock(title, rows) {
    return createElement('div', {
        className: 'rounded-xl border border-slate-800 bg-black/20 p-3 space-y-2',
    }, [
        createElement('div', { className: 'text-xs font-semibold uppercase tracking-wide text-gray-400', text: title }),
        ...rows.map(([label, value]) => createElement('div', {
            className: 'flex items-start justify-between gap-3 text-xs',
        }, [
            createElement('span', { className: 'text-gray-500', text: label }),
            createElement('span', { className: 'text-right text-gray-300 break-all', text: value }),
        ])),
    ]);
}

function buildHeartbeatActionButton(label, iconClass, onClick, variant = 'secondary', disabled = false) {
    const variants = {
        secondary: 'border border-slate-700 bg-slate-900/70 text-gray-300 hover:border-rose-500/30 hover:text-white',
        primary: 'bg-rose-600 text-white hover:bg-rose-500',
        warning: 'border border-amber-500/30 bg-amber-600/10 text-amber-200 hover:bg-amber-600/20',
        danger: 'bg-red-600 text-white hover:bg-red-500',
    };
    return createElement('button', {
        className: `rounded-lg px-3 py-2 text-xs font-semibold transition-colors ${variants[variant] || variants.secondary} ${disabled ? 'opacity-50 cursor-not-allowed' : ''}`,
        attrs: { type: 'button', ...(disabled ? { disabled: 'disabled' } : {}) },
        on: disabled ? {} : { click: async () => { await onClick(); } },
    }, [createElement('i', { className: `fa-solid ${iconClass} mr-2` }), label]);
}

function buildRuntimeToggleCard(title, description, id, checked) {
    return createElement('div', {
        className: 'rounded-xl border border-slate-800 bg-black/20 p-3 flex items-center justify-between gap-3',
    }, [
        createElement('div', { className: 'space-y-1 min-w-0' }, [
            createElement('div', { className: 'text-sm font-semibold text-gray-200', text: title }),
            createElement('div', { className: 'text-xs text-gray-500', text: description }),
        ]),
        createElement('input', {
            id,
            type: 'checkbox',
            checked,
            className: 'h-4 w-4 shrink-0 rounded border-gray-600 bg-slate-700 text-rose-500 focus:ring-rose-500/30',
        }),
    ]);
}

async function buildHeartbeatConfigCard(statusPayload) {
    const normalized = normalizeHeartbeatConfigForRequest();
    const card = createElement('div', {
        className: 'rounded-2xl border border-slate-800 bg-slate-950/80 p-4 space-y-4',
    });
    card.appendChild(createElement('div', { className: 'space-y-1' }, [
        createElement('div', { className: 'flex items-center gap-2 flex-wrap' }, [
            createElement('h4', { className: 'text-sm font-bold text-rose-300', text: 'Heartbeat Runtime Settings' }),
            createStatusBadge('Config', 'bg-rose-600/20 text-rose-200'),
        ]),
        createElement('p', {
            className: 'text-xs text-gray-400',
            text: 'These controls persist to /api/config and are used when the runtime starts or resumes.',
        }),
    ]));

    const enabledToggle = buildRuntimeToggleCard(
        'Enable Heartbeat',
        'Allow the autonomous Heartbeat runtime to start for this project.',
        'heartbeat-enabled-toggle',
        normalized.enabled,
    );
    const killSwitchToggle = buildRuntimeToggleCard(
        'Dispatch Kill Switch',
        'When OFF, Heartbeat may stay alive but it must not dispatch queued tasks.',
        'heartbeat-task-dispatch-toggle',
        normalized.task_dispatch_enabled,
    );
    const intervalField = createElement('div', { className: 'space-y-1' }, [
        createFieldLabel('Interval Minutes', 'Controls how frequently Heartbeat wakes up to inspect work for the active chat.'),
        createElement('input', {
            id: 'heartbeat-interval-minutes',
            type: 'number',
            value: String(normalized.interval_minutes),
            className: 'w-full rounded-lg border border-rose-500/20 bg-[#111216] px-3 py-2 text-sm text-gray-200 focus:outline-none focus:border-rose-500',
            attrs: { min: '1', max: '240', step: '1' },
        }),
    ]);

    card.appendChild(createElement('div', { className: 'grid grid-cols-1 md:grid-cols-2 gap-3' }, [enabledToggle, killSwitchToggle]));
    card.appendChild(intervalField);
    card.appendChild(buildHeartbeatPlannerContextCard(statusPayload));
    card.appendChild(buildHeartbeatPlannerActiveHoursCard(statusPayload));
    card.appendChild(await buildHeartbeatPlannerModelOverrideCard(statusPayload));
    card.appendChild(buildHeartbeatPlannerProactivityCard(statusPayload));
    card.appendChild(createElement('div', { className: 'flex flex-wrap items-center justify-between gap-3' }, [
        createElement('div', { className: 'text-xs text-gray-500' }, [
            createElement('span', { text: `Loaded from config. Active chat: ${getActiveAgentContext().chatFile}` }),
        ]),
        createElement('div', { className: 'flex flex-wrap gap-2' }, [
            buildHeartbeatActionButton('Save Runtime Settings', 'fa-save', saveHeartbeatConfig, 'primary'),
            buildHeartbeatActionButton('Reload Status', 'fa-rotate', renderHeartbeatRuntimeSection),
        ]),
    ]));

    if (statusPayload?.session?.config) {
        card.appendChild(createElement('div', {
            className: 'rounded-xl border border-rose-500/20 bg-rose-600/5 px-3 py-2 text-xs text-rose-100',
        }, [
            createElement('i', { className: 'fa-solid fa-circle-info mr-2 text-rose-300' }),
            `Live session interval: ${statusPayload.session.config.interval_minutes} min · dispatch ${statusPayload.session.config.task_dispatch_enabled ? 'enabled' : 'disabled'}`,
        ]));
    }

    return card;
}

async function saveHeartbeatConfig() {
    try {
        const heartbeat = ensureHeartbeatConfig();
        heartbeat.enabled = !!document.getElementById('heartbeat-enabled-toggle')?.checked;
        heartbeat.task_dispatch_enabled = !!document.getElementById('heartbeat-task-dispatch-toggle')?.checked;
        heartbeat.interval_minutes = Math.max(1, parseInt(document.getElementById('heartbeat-interval-minutes')?.value || '15', 10) || 15);
        heartbeat.planner = readHeartbeatPlannerControlsIntoConfig();
        await saveAiConfig('Heartbeat runtime settings saved');
        await renderHeartbeatRuntimeSection();
    } catch (error) {
        showNotification(`Heartbeat save failed: ${error.message}`, 'error');
    }
}

async function startHeartbeatRuntime() {
    const { agentId, chatFile } = getActiveAgentContext();
    if (!agentId) {
        showNotification('Select an active agent before starting Heartbeat.', 'warning');
        return;
    }
    try {
        const response = await fetch('/api/heartbeat/start', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                agent_id: agentId,
                chat_file: chatFile,
                config: normalizeHeartbeatConfigForRequest(),
            }),
        });
        const payload = await parseJsonResponse(response);
        if (!response.ok || payload.ok === false) {
            throw new Error(payload.message || payload.error || 'Failed to start Heartbeat');
        }
        try {
            await syncHeartbeatModeBinding(agentId, chatFile);
        } catch (bindingError) {
            showNotification(`Heartbeat started, but mode binding failed: ${bindingError.message}`, 'warning');
        }
        showNotification('Heartbeat runtime started for this chat', 'success');
        await renderHeartbeatRuntimeSection();
    } catch (error) {
        showNotification(`Heartbeat start failed: ${error.message}`, 'error');
    }
}

async function stopHeartbeatRuntime(force = false) {
    const { agentId, chatFile } = getActiveAgentContext();
    if (!agentId) {
        showNotification('Select an active agent before stopping Heartbeat.', 'warning');
        return;
    }
    try {
        const response = await fetch('/api/heartbeat/stop', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ agent_id: agentId, chat_file: chatFile, force }),
        });
        const payload = await parseJsonResponse(response);
        if (!response.ok || payload.ok === false) {
            throw new Error(payload.message || payload.error || 'Failed to stop Heartbeat');
        }
        showNotification(force ? 'Heartbeat runtime force-stopped' : 'Heartbeat runtime stopped', 'success');
        await renderHeartbeatRuntimeSection();
    } catch (error) {
        showNotification(`Heartbeat stop failed: ${error.message}`, 'error');
    }
}

async function renderHeartbeatRuntimeSection(container = getHeartbeatContainer()) {
    if (!container) {
        return;
    }
    clearElement(container);
    container.appendChild(createElement('div', {
        className: 'flex items-center justify-center py-12 text-sm text-gray-400',
    }, [
        createElement('i', { className: 'fa-solid fa-spinner fa-spin mr-2 text-rose-400' }),
        'Loading Heartbeat runtime...',
    ]));
    try {
        ensureHeartbeatConfig();
        const statusPayload = await loadHeartbeatStatus();
        const configCard = await buildHeartbeatConfigCard(statusPayload);
        clearElement(container);
        container.appendChild(createElement('div', { className: 'space-y-4' }, [
            configCard,
            buildHeartbeatStatusCard(statusPayload),
        ]));
    } catch (error) {
        clearElement(container);
        container.appendChild(createElement('div', {
            className: 'rounded-2xl border border-red-500/20 bg-red-600/10 px-4 py-6 text-sm text-red-300',
        }, [
            createElement('i', { className: 'fa-solid fa-triangle-exclamation mr-2' }),
            `Failed to load Heartbeat runtime: ${error.message}`,
        ]));
    }
}

window.renderHeartbeatRuntimeSection = renderHeartbeatRuntimeSection;

export {
    renderHeartbeatRuntimeSection,
};
