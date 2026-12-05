const DEFAULT_HEARTBEAT_PLANNER_ACTIVE_HOURS = {
    enabled: false,
    timezone: 'system_local',
    allowed_weekdays: [1, 2, 3, 4, 5],
    start_local_time: '09:00',
    end_local_time: '18:00',
};

const DEFAULT_HEARTBEAT_PLANNER_MODEL_OVERRIDE = {
    mode: 'inherit',
    override_agent_id: '',
};

const DEFAULT_HEARTBEAT_PLANNER_PROACTIVITY = {
    enabled: true,
};

const DEFAULT_HEARTBEAT_PLANNER = {
    context_mode: 'light',
    context_health: {
        threshold_percent: 80,
    },
    active_hours: {
        ...DEFAULT_HEARTBEAT_PLANNER_ACTIVE_HOURS,
    },
    model_override: {
        ...DEFAULT_HEARTBEAT_PLANNER_MODEL_OVERRIDE,
    },
    proactivity: {
        ...DEFAULT_HEARTBEAT_PLANNER_PROACTIVITY,
    },
};

function normalizeHeartbeatPlannerProactivityConfig(heartbeat) {
    const planner = heartbeat?.planner && typeof heartbeat.planner === 'object' ? heartbeat.planner : {};
    const raw = planner.proactivity && typeof planner.proactivity === 'object' ? planner.proactivity : {};
    return {
        enabled: raw.enabled === undefined ? true : !!raw.enabled,
    };
}

function normalizeHeartbeatPlannerConfig(heartbeat) {
    const planner = heartbeat?.planner && typeof heartbeat.planner === 'object' ? heartbeat.planner : {};
    const rawContextMode = String(planner.context_mode || DEFAULT_HEARTBEAT_PLANNER.context_mode).trim().toLowerCase();
    const contextMode = rawContextMode === 'full' ? 'full' : DEFAULT_HEARTBEAT_PLANNER.context_mode;

    const rawContextHealth = planner.context_health && typeof planner.context_health === 'object'
        ? planner.context_health
        : {};
    const thresholdPercent = Math.max(
        1,
        Math.min(100, parseInt(rawContextHealth.threshold_percent ?? planner.context_health_threshold_percent ?? DEFAULT_HEARTBEAT_PLANNER.context_health.threshold_percent, 10) || DEFAULT_HEARTBEAT_PLANNER.context_health.threshold_percent),
    );

    const rawActiveHours = planner.active_hours && typeof planner.active_hours === 'object'
        ? planner.active_hours
        : {};
    const allowedWeekdays = Array.isArray(rawActiveHours.allowed_weekdays)
        ? rawActiveHours.allowed_weekdays
            .map((item) => parseInt(item, 10))
            .filter((item, index, values) => Number.isInteger(item) && item >= 1 && item <= 7 && values.indexOf(item) === index)
        : [];
    const activeHours = {
        enabled: !!rawActiveHours.enabled,
        timezone: String(rawActiveHours.timezone || DEFAULT_HEARTBEAT_PLANNER.active_hours.timezone).trim() || DEFAULT_HEARTBEAT_PLANNER.active_hours.timezone,
        allowed_weekdays: allowedWeekdays.length ? allowedWeekdays : [...DEFAULT_HEARTBEAT_PLANNER_ACTIVE_HOURS.allowed_weekdays],
        start_local_time: String(rawActiveHours.start_local_time || DEFAULT_HEARTBEAT_PLANNER.active_hours.start_local_time).trim() || DEFAULT_HEARTBEAT_PLANNER.active_hours.start_local_time,
        end_local_time: String(rawActiveHours.end_local_time || DEFAULT_HEARTBEAT_PLANNER.active_hours.end_local_time).trim() || DEFAULT_HEARTBEAT_PLANNER.active_hours.end_local_time,
    };

    const rawModelOverride = planner.model_override && typeof planner.model_override === 'object'
        ? planner.model_override
        : {};
    const rawOverrideMode = String(rawModelOverride.mode || DEFAULT_HEARTBEAT_PLANNER.model_override.mode).trim().toLowerCase();
    const modelOverride = {
        mode: rawOverrideMode === 'agent_override' ? 'agent_override' : DEFAULT_HEARTBEAT_PLANNER.model_override.mode,
        override_agent_id: String(rawModelOverride.override_agent_id || DEFAULT_HEARTBEAT_PLANNER.model_override.override_agent_id).trim(),
    };

    return {
        context_mode: contextMode,
        context_health: {
            threshold_percent: thresholdPercent,
        },
        active_hours: activeHours,
        model_override: modelOverride,
        proactivity: normalizeHeartbeatPlannerProactivityConfig(heartbeat),
    };
}

function ensureHeartbeatConfig() {
    if (!window.aiConfig || typeof window.aiConfig !== 'object') {
        window.aiConfig = {};
    }
    if (!window.aiConfig.heartbeat || typeof window.aiConfig.heartbeat !== 'object') {
        window.aiConfig.heartbeat = {};
    }

    const heartbeat = window.aiConfig.heartbeat;
    if (heartbeat.enabled === undefined) {
        heartbeat.enabled = true;
    }
    if (!Number.isFinite(Number(heartbeat.interval_minutes))) {
        heartbeat.interval_minutes = 15;
    }
    if (heartbeat.task_dispatch_enabled === undefined) {
        heartbeat.task_dispatch_enabled = true;
    }

    heartbeat.planner = normalizeHeartbeatPlannerConfig(heartbeat);
    heartbeat.planner.proactivity = heartbeat.planner.proactivity && typeof heartbeat.planner.proactivity === 'object'
        ? heartbeat.planner.proactivity
        : { ...DEFAULT_HEARTBEAT_PLANNER_PROACTIVITY };

    return heartbeat;
}

function normalizeHeartbeatConfigForRequest() {
    const heartbeat = ensureHeartbeatConfig();
    heartbeat.planner = normalizeHeartbeatPlannerConfig(heartbeat);
    return {
        enabled: !!heartbeat.enabled,
        interval_minutes: Math.max(1, parseInt(heartbeat.interval_minutes, 10) || 15),
        task_dispatch_enabled: !!heartbeat.task_dispatch_enabled,
        planner: normalizeHeartbeatPlannerConfig(heartbeat),
    };
}

export {
    ensureHeartbeatConfig,
    normalizeHeartbeatConfigForRequest,
    normalizeHeartbeatPlannerConfig,
    normalizeHeartbeatPlannerProactivityConfig,
};
