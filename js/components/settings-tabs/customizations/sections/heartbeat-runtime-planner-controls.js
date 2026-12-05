import {
    applySelectOptions,
    createElement,
    parseJsonResponse,
} from '../customizations-shared.js';
import {
    createFieldLabel,
} from '../customizations-ui-kit.js';
import {
    ensureHeartbeatConfig,
    normalizeHeartbeatPlannerConfig,
} from './heartbeat-runtime-config.js';

const WEEKDAY_OPTIONS = [
    { value: 1, label: 'Mon' },
    { value: 2, label: 'Tue' },
    { value: 3, label: 'Wed' },
    { value: 4, label: 'Thu' },
    { value: 5, label: 'Fri' },
    { value: 6, label: 'Sat' },
    { value: 7, label: 'Sun' },
];

function _getPlannerConfig() {
    return ensureHeartbeatConfig().planner;
}

function _createCard(title, description, children = []) {
    return createElement('div', {
        className: 'rounded-2xl border border-slate-800 bg-black/20 p-4 space-y-4',
    }, [
        createElement('div', { className: 'space-y-1' }, [
            createElement('div', { className: 'text-sm font-semibold text-gray-100', text: title }),
            createElement('p', { className: 'text-xs text-gray-500', text: description }),
        ]),
        ...children,
    ]);
}

function _buildCheckboxCard({ id, title, description, checked }) {
    return createElement('label', {
        className: 'rounded-xl border border-slate-800 bg-slate-950/70 p-3 flex items-center justify-between gap-3 cursor-pointer',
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

function _buildStatusRows(rows = []) {
    return createElement('div', {
        className: 'rounded-xl border border-slate-800 bg-slate-950/70 p-3 space-y-2',
    }, rows.map(([label, value]) => createElement('div', {
        className: 'flex items-start justify-between gap-3 text-xs',
    }, [
        createElement('span', { className: 'text-gray-500', text: label }),
        createElement('span', { className: 'text-right text-gray-300 break-all', text: value }),
    ])));
}

function _buildRadioOption({ id, name, label, description, checked }) {
    return createElement('label', {
        className: checked
            ? 'rounded-xl border border-rose-500/40 bg-rose-600/10 p-3 space-y-2 cursor-pointer'
            : 'rounded-xl border border-slate-800 bg-slate-950/70 p-3 space-y-2 cursor-pointer',
    }, [
        createElement('div', { className: 'flex items-start justify-between gap-3' }, [
            createElement('div', { className: 'space-y-1 min-w-0' }, [
                createElement('div', { className: 'text-sm font-semibold text-gray-200', text: label }),
                createElement('div', { className: 'text-xs text-gray-500', text: description }),
            ]),
            createElement('input', {
                id,
                type: 'radio',
                value: id.endsWith('full') ? 'full' : 'light',
                checked,
                className: 'mt-1 h-4 w-4 shrink-0 border-gray-600 bg-slate-700 text-rose-500 focus:ring-rose-500/30',
                attrs: { name },
            }),
        ]),
    ]);
}

function _buildWeekdayChip(option, checked) {
    return createElement('label', {
        className: checked
            ? 'rounded-lg border border-rose-500/40 bg-rose-600/10 px-3 py-2 text-xs font-semibold text-rose-200 cursor-pointer'
            : 'rounded-lg border border-slate-700 bg-slate-950/70 px-3 py-2 text-xs font-semibold text-gray-300 cursor-pointer',
    }, [
        createElement('input', {
            id: `heartbeat-planner-active-hours-weekday-${option.value}`,
            type: 'checkbox',
            checked,
            className: 'sr-only',
            attrs: { 'data-weekday': String(option.value) },
        }),
        option.label,
    ]);
}

function _sessionPlannerStatus(statusPayload) {
    return statusPayload?.session || null;
}

function buildHeartbeatPlannerContextCard(statusPayload) {
    const planner = _getPlannerConfig();
    const session = _sessionPlannerStatus(statusPayload);
    return _createCard(
        'Planner Context Mode',
        'Choose whether planner beats use a bounded recent-history view or the full tiered chat history. Both bypass active-file and tree context.',
        [
            createElement('div', { className: 'grid grid-cols-1 md:grid-cols-2 gap-3' }, [
                _buildRadioOption({
                    id: 'heartbeat-planner-context-mode-light',
                    name: 'heartbeat-planner-context-mode',
                    label: 'Light',
                    description: 'Use the bounded recent planner history window for lower cost beats.',
                    checked: planner.context_mode === 'light',
                }),
                _buildRadioOption({
                    id: 'heartbeat-planner-context-mode-full',
                    name: 'heartbeat-planner-context-mode',
                    label: 'Full',
                    description: 'Use the normal tiered Heartbeat chat history when richer continuity is worth the cost.',
                    checked: planner.context_mode === 'full',
                }),
            ]),
            _buildStatusRows([
                ['Saved Mode', planner.context_mode || 'light'],
                ['Live Effective Mode', session?.planner_last_context_mode || '—'],
                ['Live History Profile', session?.planner_last_history_profile || '—'],
            ]),
        ],
    );
}

function buildHeartbeatPlannerActiveHoursCard(statusPayload) {
    const planner = _getPlannerConfig();
    const session = _sessionPlannerStatus(statusPayload);
    const activeHours = planner.active_hours || {};
    return _createCard(
        'Planner Active Hours',
        'Gate planner beats to an allowed local-time window. Overnight windows are supported by the backend gate.',
        [
            _buildCheckboxCard({
                id: 'heartbeat-planner-active-hours-enabled',
                title: 'Enable Active Hours',
                description: 'When OFF, planner beats may run at any time. When ON, planner beats must respect the selected weekdays and time range.',
                checked: !!activeHours.enabled,
            }),
            createElement('div', { className: 'space-y-2' }, [
                createFieldLabel('Allowed Weekdays', 'Planner beats may run only on the selected weekdays when the active-hours gate is enabled.'),
                createElement('div', { className: 'flex flex-wrap gap-2' }, WEEKDAY_OPTIONS.map((option) => _buildWeekdayChip(option, (activeHours.allowed_weekdays || []).includes(option.value)))),
            ]),
            createElement('div', { className: 'grid grid-cols-1 md:grid-cols-3 gap-3' }, [
                createElement('div', { className: 'space-y-1' }, [
                    createFieldLabel('Start Time', 'Local time when planner beats may begin running.'),
                    createElement('input', {
                        id: 'heartbeat-planner-active-hours-start',
                        type: 'time',
                        value: String(activeHours.start_local_time || '09:00'),
                        className: 'w-full rounded-lg border border-rose-500/20 bg-[#111216] px-3 py-2 text-sm text-gray-200 focus:outline-none focus:border-rose-500',
                    }),
                ]),
                createElement('div', { className: 'space-y-1' }, [
                    createFieldLabel('End Time', 'Local time when planner beats stop running.'),
                    createElement('input', {
                        id: 'heartbeat-planner-active-hours-end',
                        type: 'time',
                        value: String(activeHours.end_local_time || '18:00'),
                        className: 'w-full rounded-lg border border-rose-500/20 bg-[#111216] px-3 py-2 text-sm text-gray-200 focus:outline-none focus:border-rose-500',
                    }),
                ]),
                createElement('div', { className: 'space-y-1' }, [
                    createFieldLabel('Timezone', 'Slice 04 resolves planner active hours against the local server timezone.'),
                    createElement('input', {
                        id: 'heartbeat-planner-active-hours-timezone',
                        type: 'text',
                        value: 'System Local Time',
                        className: 'w-full rounded-lg border border-slate-800 bg-slate-950/70 px-3 py-2 text-sm text-gray-400',
                        attrs: { readonly: 'readonly' },
                    }),
                ]),
            ]),
            _buildStatusRows([
                ['Saved Window', `${activeHours.start_local_time || '09:00'} → ${activeHours.end_local_time || '18:00'}`],
                ['Saved Weekdays', (activeHours.allowed_weekdays || []).join(', ') || '1, 2, 3, 4, 5'],
                ['Last Skip Reason', session?.planner_last_skip_reason || '—'],
                ['Next Eligible Window', session?.planner_next_window_start_at || '—'],
            ]),
        ],
    );
}

async function loadPlannerOverrideAgents() {
    const response = await fetch('/api/agents');
    const payload = await parseJsonResponse(response);
    if (!response.ok || !Array.isArray(payload?.agents)) {
        return [];
    }
    return payload.agents
        .filter((agent) => agent && typeof agent === 'object' && String(agent.id || '').trim())
        .map((agent) => ({
            id: String(agent.id || '').trim(),
            name: String(agent.name || agent.id || '').trim() || String(agent.id || '').trim(),
            provider: String(agent.provider || '').trim(),
            model: String(agent.model || '').trim(),
        }));
}

async function buildHeartbeatPlannerModelOverrideCard(statusPayload) {
    const planner = _getPlannerConfig();
    const session = _sessionPlannerStatus(statusPayload);
    const modelOverride = planner.model_override || {};
    const agents = await loadPlannerOverrideAgents();
    const modeSelect = createElement('select', {
        id: 'heartbeat-planner-model-override-mode',
        className: 'w-full rounded-lg border border-rose-500/20 bg-[#111216] px-3 py-2 text-sm text-gray-200 focus:outline-none focus:border-rose-500',
    });
    applySelectOptions(modeSelect, [
        { value: 'inherit', label: 'Inherit owner model' },
        { value: 'agent_override', label: 'Use donor agent' },
    ], modelOverride.mode || 'inherit');

    const agentSelect = createElement('select', {
        id: 'heartbeat-planner-model-override-agent-id',
        className: 'w-full rounded-lg border border-rose-500/20 bg-[#111216] px-3 py-2 text-sm text-gray-200 focus:outline-none focus:border-rose-500',
    });
    applySelectOptions(agentSelect, [
        { value: '', label: 'Select donor agent' },
        ...agents.map((agent) => ({
            value: agent.id,
            label: `${agent.name} (${agent.id})${agent.provider || agent.model ? ` · ${[agent.provider, agent.model].filter(Boolean).join(' / ')}` : ''}`,
        })),
    ], modelOverride.override_agent_id || '');
    if ((modelOverride.mode || 'inherit') !== 'agent_override') {
        agentSelect.disabled = true;
    }
    modeSelect.addEventListener('change', () => {
        agentSelect.disabled = modeSelect.value !== 'agent_override';
    });

    return _createCard(
        'Planner Model Override',
        'Planner beats can clone the owner agent identity while borrowing transport/model fields from a donor agent. This affects planner beats only.',
        [
            createElement('div', { className: 'grid grid-cols-1 md:grid-cols-2 gap-3' }, [
                createElement('div', { className: 'space-y-1' }, [
                    createFieldLabel('Override Mode', 'Choose whether planner beats inherit the owner model or borrow transport/model fields from a donor agent.'),
                    modeSelect,
                ]),
                createElement('div', { className: 'space-y-1' }, [
                    createFieldLabel('Donor Agent', 'Donor options come from /api/agents. Invalid override selections will be rejected by the planner runtime rather than silently inherited.'),
                    agentSelect,
                ]),
            ]),
            _buildStatusRows([
                ['Saved Mode', modelOverride.mode || 'inherit'],
                ['Saved Donor Agent', modelOverride.override_agent_id || '—'],
                ['Live Effective Model Source', session?.planner_last_model_source || '—'],
                ['Live Effective Model', [session?.planner_last_model_provider || '', session?.planner_last_model_name || ''].filter(Boolean).join(' / ') || '—'],
            ]),
        ],
    );
}

function buildHeartbeatPlannerProactivityCard(statusPayload) {
    const planner = _getPlannerConfig();
    const session = _sessionPlannerStatus(statusPayload);
    const proactivity = planner.proactivity || {};
    const dreamsApplied = session?.planner_last_dreams_applied;
    return _createCard(
        'Planner Dream Proactivity',
        'Control whether planner beats may use Shared Dreams as an advisory strategic input. When OFF, planner beats explicitly suppress Dreams for that request only.',
        [
            _buildCheckboxCard({
                id: 'heartbeat-planner-proactivity-enabled',
                title: 'Enable Dream-Driven Proactivity',
                description: 'Planner-only kill switch. Normal foreground V2 chats may still use Shared Dreams when this is OFF.',
                checked: proactivity.enabled !== false,
            }),
            _buildStatusRows([
                ['Saved Setting', proactivity.enabled === false ? 'Disabled' : 'Enabled'],
                ['Live Effective Setting', session?.planner_last_proactivity_enabled === false ? 'Disabled' : (session?.planner_last_proactivity_enabled === true ? 'Enabled' : '—')],
                ['Last Dreams Mode', session?.planner_last_dreams_mode || '—'],
                ['Last Dreams Applied', dreamsApplied === true ? 'Yes' : (dreamsApplied === false ? 'No' : '—')],
                ['Last Dreams Source Hash', session?.planner_last_dreams_source_hash || '—'],
                ['Last Dreams Focus', session?.planner_last_dreams_focus_summary || '—'],
            ]),
        ],
    );
}

function readHeartbeatPlannerControlsIntoConfig() {
    const heartbeat = ensureHeartbeatConfig();
    const currentPlanner = normalizeHeartbeatPlannerConfig(heartbeat);
    const lightRadio = document.getElementById('heartbeat-planner-context-mode-light');
    const activeHoursEnabled = document.getElementById('heartbeat-planner-active-hours-enabled');
    const startField = document.getElementById('heartbeat-planner-active-hours-start');
    const endField = document.getElementById('heartbeat-planner-active-hours-end');
    const overrideMode = document.getElementById('heartbeat-planner-model-override-mode');
    const overrideAgent = document.getElementById('heartbeat-planner-model-override-agent-id');
    const proactivityEnabled = document.getElementById('heartbeat-planner-proactivity-enabled');

    const allowedWeekdays = WEEKDAY_OPTIONS
        .map((option) => option.value)
        .filter((value) => !!document.getElementById(`heartbeat-planner-active-hours-weekday-${value}`)?.checked);

    heartbeat.planner = {
        context_mode: lightRadio?.checked ? 'light' : 'full',
        context_health: {
            threshold_percent: parseInt(currentPlanner.context_health?.threshold_percent ?? 80, 10) || 80,
        },
        active_hours: {
            enabled: !!activeHoursEnabled?.checked,
            timezone: 'system_local',
            allowed_weekdays: allowedWeekdays.length ? allowedWeekdays : [...(currentPlanner.active_hours?.allowed_weekdays || [1, 2, 3, 4, 5])],
            start_local_time: String(startField?.value || currentPlanner.active_hours?.start_local_time || '09:00').trim() || '09:00',
            end_local_time: String(endField?.value || currentPlanner.active_hours?.end_local_time || '18:00').trim() || '18:00',
        },
        model_override: {
            mode: String(overrideMode?.value || currentPlanner.model_override?.mode || 'inherit').trim() || 'inherit',
            override_agent_id: String(overrideAgent?.value || '').trim(),
        },
        proactivity: {
            enabled: proactivityEnabled?.checked === undefined
                ? currentPlanner.proactivity?.enabled !== false
                : !!proactivityEnabled.checked,
        },
    };
    heartbeat.planner = normalizeHeartbeatPlannerConfig(heartbeat);
    return heartbeat.planner;
}

export {
    buildHeartbeatPlannerActiveHoursCard,
    buildHeartbeatPlannerContextCard,
    buildHeartbeatPlannerModelOverrideCard,
    buildHeartbeatPlannerProactivityCard,
    loadPlannerOverrideAgents,
    readHeartbeatPlannerControlsIntoConfig,
};
