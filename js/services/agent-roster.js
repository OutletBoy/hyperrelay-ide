// js/services/agent-roster.js
// T6.8e: AI Presets, Agent/Role management, Target selector, Prompt version
// Extracted from index.html inline script

// Phase 7: Initialize global agent/role state
window.activeAgentId = window.activeAgentId || null;
window.activeRoleId = window.activeRoleId || 'default';

// Phase 11: AI Model Presets for Smart Agent Creation
const AI_PRESETS = [
    { id: 'gemini_3_1_pro', name: 'Google Gemini 3.1 Pro', provider: 'google', model: 'gemini-3.1-pro-preview', base_url: 'https://generativelanguage.googleapis.com/v1beta', icon: 'fa-gem', color: 'text-blue-400' },
    // argonrow 2026-10-25: Gemini 4 Argon, per ai.google.dev/gemini-api/docs/models/gemini-4-argon
    // (read 2026-10-25). Paid keys only (not on Google's free tier); same bare-id
    // AI Studio route and Vertex probe as 3.1 Pro. Google's allowlist-only
    // security-research build is deliberately not offered.
    { id: 'gemini_4_argon', name: 'Google Gemini 4 Argon', provider: 'google', model: 'gemini-4-argon', base_url: 'https://generativelanguage.googleapis.com/v1beta', icon: 'fa-gem', color: 'text-indigo-400' },
    // Gemini 3 Pro (gemini-3-pro-preview) was removed 2026-09-27: Google shut it down
    // 2026-03-09 (ai.google.dev/gemini-api/docs/deprecations). Gemini 3.1 Pro replaces it.
    // Sprint 12.7 inline addition 2026-05-22: Gemini 3.5 Flash GA stable
    // per ai.google.dev/gemini-api/docs/models/gemini-3.5-flash. Bare model
    // ID routes AI Studio at add-time; the Probe (Sprint 12.8a-Probe) prepends
    // publishers/google/models/ if the user's key validates against Vertex.
    { id: 'gemini_3_5_flash', name: 'Google Gemini 3.5 Flash', provider: 'google', model: 'gemini-3.5-flash', base_url: 'https://generativelanguage.googleapis.com/v1beta', icon: 'fa-bolt', color: 'text-yellow-500' },
    { id: 'gemini_3_flash', name: 'Google Gemini 3 Flash', provider: 'google', model: 'gemini-3-flash-preview', base_url: 'https://generativelanguage.googleapis.com/v1beta', icon: 'fa-bolt', color: 'text-yellow-400' },
    { id: 'claude_opus_46', name: 'Claude Opus 4.6', provider: 'anthropic', model: 'claude-opus-4-6', base_url: 'https://api.anthropic.com/v1', icon: 'fa-cloud', color: 'text-orange-500' },
    { id: 'claude_sonnet_46', name: 'Claude Sonnet 4.6', provider: 'anthropic', model: 'claude-sonnet-4-6', base_url: 'https://api.anthropic.com/v1', icon: 'fa-cloud', color: 'text-orange-400' },
    { id: 'claude_opus_4', name: 'Claude Opus 4.5', provider: 'anthropic', model: 'claude-opus-4-5-20251101', base_url: 'https://api.anthropic.com/v1', icon: 'fa-cloud', color: 'text-orange-300' },
    { id: 'claude_sonnet', name: 'Claude Sonnet 4.5', provider: 'anthropic', model: 'claude-sonnet-4-5-20250929', base_url: 'https://api.anthropic.com/v1', icon: 'fa-cloud', color: 'text-amber-300' },
    { id: 'claude_haiku', name: 'Claude Haiku 4.5', provider: 'anthropic', model: 'claude-haiku-4-5-20251001', base_url: 'https://api.anthropic.com/v1', icon: 'fa-cloud', color: 'text-yellow-300' },
    { id: 'gpt_5', name: 'OpenAI GPT-5.1', provider: 'openai', model: 'gpt-5.1', base_url: 'https://api.openai.com/v1', icon: 'fa-microchip', color: 'text-green-300' },
    { id: 'gpt_5_2', name: 'OpenAI GPT-5.2', provider: 'openai', model: 'gpt-5.2', base_url: 'https://api.openai.com/v1', icon: 'fa-microchip', color: 'text-emerald-300' },
    // Phase 10: XAi Grok Models (Creative Engine)
    // Reasoning levels and thought bubbles come from each model's capability row, not this list
    { id: 'grok_4', name: 'Grok 4 (Full)', provider: 'xai', model: 'grok-4', base_url: 'https://api.x.ai/v1', icon: 'fa-star', color: 'text-yellow-400' },
    { id: 'grok_4_0414', name: 'Grok 4 (0414)', provider: 'xai', model: 'grok-4-0414', base_url: 'https://api.x.ai/v1', icon: 'fa-star', color: 'text-amber-400' },
    { id: 'grok_4_1_reasoning', name: 'Grok 4.1 Fast Reasoning', provider: 'xai', model: 'grok-4-1-fast-reasoning', base_url: 'https://api.x.ai/v1', icon: 'fa-brain', color: 'text-purple-400' },
    { id: 'grok_4_1_fast', name: 'Grok 4.1 Fast', provider: 'xai', model: 'grok-4-1-fast', base_url: 'https://api.x.ai/v1', icon: 'fa-bolt', color: 'text-cyan-400' },
    { id: 'grok_code', name: 'Grok Code Fast', provider: 'xai', model: 'grok-code-fast-1', base_url: 'https://api.x.ai/v1', icon: 'fa-code', color: 'text-blue-400' },
    // Grok 3 Mini (grok-3-mini, and its -beta and -fast builds) was removed 2026-09-27:
    // xAI's model list (docs.x.ai/docs/models) no longer has any grok-3 model.
    // DeepSeek - Cost-effective OpenAI-compatible models
    { id: 'deepseek_v3', name: 'DeepSeek V3.2 Chat', provider: 'deepseek', model: 'deepseek-chat', base_url: 'https://api.deepseek.com', icon: 'fa-comments', color: 'text-blue-500' },
    { id: 'deepseek_r1', name: 'DeepSeek V3.2 Reasoner', provider: 'deepseek', model: 'deepseek-reasoner', base_url: 'https://api.deepseek.com', icon: 'fa-brain', color: 'text-purple-500' },
    // T10: Claude Code SDK — autonomous agent with native file/bash tools (model selected in settings)
    { id: 'claude_code', name: 'Claude Code', provider: 'claude_code', model: 'default', base_url: 'sdk://claude-code', icon: 'fa-terminal', color: 'text-purple-400', badge: 'SDK' }
];
window.AI_PRESETS = AI_PRESETS;

// Load agents and roles on startup
async function loadAgentsAndRoles() {
    try {
        // Phase 11.1: Only populate target selector (agent/role selectors removed from main UI)
        const agentsRes = await fetch('/api/agents');
        if (agentsRes.ok) {
            const data = await agentsRes.json();
            // Populate target selector with agents
            populateTargetSelector(data.agents);
            // Cache agents globally so switchTarget can resolve provider without
            // requiring the Settings panel to have been opened first.
            window._cachedAgents = data.agents;

            // Restore activeAgentId from server-persisted active_agent_id.
            // Without this, activeAgentId stays null after page load / server
            // restart and Heartbeat mode refuses to start.
            const savedAgentId = data.active_agent_id;
            const sel = document.getElementById('target-selector');
            if (savedAgentId && !window.activeAgentId) {
                window.activeAgentId = savedAgentId;
                if (sel) {
                    // Ensure the option exists before setting
                    const hasOption = Array.from(sel.options).some(o => o.value === savedAgentId);
                    if (hasOption) {
                        sel.value = savedAgentId;
                        console.log('[Relay] Restored activeAgentId from server:', savedAgentId);
                    } else {
                        // Sprint 12.7 HOTFIX-no-model-sentinel: persisted
                        // agent no longer exists in the roster (was deleted
                        // since last session).  Fall back to the explicit
                        // sentinel so the user sees "-- No Model Selected --"
                        // instead of silently defaulting to the windsurf
                        // placeholder.
                        sel.value = '__none__';
                        window.activeAgentId = null;
                        console.warn('[Relay] Persisted active_agent_id', savedAgentId, 'not found in roster (likely deleted). Selector reset to no-model sentinel.');
                    }
                }
                // Notify toolbar on initial load
                const restoredAgent = data.agents.find(a => a.id === savedAgentId) || { id: savedAgentId };
                window.dispatchEvent(new CustomEvent('activeAgentChanged', { detail: restoredAgent }));
            } else if (!savedAgentId && sel) {
                // No active agent persisted server-side (fresh install or
                // last agent was deleted): land on the sentinel explicitly
                // rather than letting the browser default to the first
                // option (windsurf placeholder).
                sel.value = '__none__';
            }
        }
    } catch (error) {
        console.error('Failed to load agents:', error);
    } finally {
        // Sprint 12.7 HOTFIX-roster-ready-gate: bridge sync awaits this
        // before applying any state, preventing the 1.5s flash where
        // a stale bridge_state_snapshot agent was briefly visible while
        // the roster fetch was still in flight.
        _markRosterReady();
    }
}
window.loadAgentsAndRoles = loadAgentsAndRoles;

// Populate target selector with agents from roster.
//
// Sprint 12.7 HOTFIX-no-model-sentinel (LA verbatim 2026-05-22:
// "i think we should make a 'no model selceted' so user doesnt get
// confused, if model switches they may not notice and belive there
// using another model untell its to late.").
//
// The selector now starts with a "__none__" sentinel option that
// gets selected programmatically when (a) the persisted active
// agent was deleted, (b) the roster is empty, or (c) any other
// stale-agent recovery path needs an explicit empty state instead
// of silently defaulting to "windsurf" placeholder.  Users see
// "-- No Model Selected --" and know they need to pick a real
// agent before sending.
const NO_AGENT_SENTINEL = '__none__';
window.__hyperRelayNoAgentSentinel = NO_AGENT_SENTINEL;

// Sprint 12.7 HOTFIX-roster-ready-gate (LA-reported 2026-05-22 flash bug:
// "upon refresh/server restart the no model selcted is replaced with
// gemini 3 pro for about 1.5 seconds befor correctly showing no model
// selected").  Root cause: remote-state-sync's _handleSnapshotEvent
// can fire BEFORE the roster fetch completes -- the snapshot carries
// the stale persisted agent which gets applied to the (still mostly
// empty) selector, briefly displaying the wrong model before the
// proper roster repair lands.
//
// Fix: expose a "roster ready" promise that resolves when EITHER
// populateTargetSelector or updateTargetSelector first completes
// (i.e., the dropdown is populated with real agent options).  Bridge
// sync awaits this before applying any state.  Safety timeout (5s)
// guarantees bridge sync never hangs indefinitely if both roster
// fetches fail.
let _rosterReadyResolve = null;
let _rosterReadyTimeout = null;
const _rosterReadyPromise = new Promise(resolve => {
    _rosterReadyResolve = resolve;
    _rosterReadyTimeout = setTimeout(() => {
        if (_rosterReadyResolve) {
            console.warn('[Relay] Roster-ready timeout (5s) -- bridge sync proceeding without roster gate.');
            _rosterReadyResolve();
            _rosterReadyResolve = null;
        }
    }, 5000);
});
window.__hyperRelayRosterReady = _rosterReadyPromise;

function _markRosterReady() {
    if (_rosterReadyResolve) {
        if (_rosterReadyTimeout) {
            clearTimeout(_rosterReadyTimeout);
            _rosterReadyTimeout = null;
        }
        _rosterReadyResolve();
        _rosterReadyResolve = null;
    }
}

function populateTargetSelector(agents) {
    const selector = document.getElementById('target-selector');
    // Filter out summarizer agents — they are dedicated background agents, not for chat
    const chatAgents = agents.filter(a => !a.is_summarizer);
    console.log('[Relay] Populating target selector with', chatAgents.length, 'chat agents (filtered', agents.length - chatAgents.length, 'summarizer):', chatAgents.map(a => a.name));
    // Sprint 12.7 HOTFIX-preserve-selection-across-rebuild (LA-reported
    // 2026-05-22): when this function is called outside the boot path
    // (e.g. after Add Agent in Settings refreshes the roster), the
    // current selection must survive the rebuild.  Capture BEFORE the
    // innerHTML reset; restore AFTER all options are appended, but only
    // if the prior value still exists in the new option set.  If it
    // doesn't (e.g. the active agent was just deleted), we leave the
    // selector on the sentinel (the default first option after reset).
    // Boot-path safety: at first call, selector.value is "__none__"
    // (initial HTML seed); preserving that is a no-op and the
    // active_agent_id restoration logic in loadAgentsAndRoles still
    // runs after this returns.
    const prevValue = selector.value;
    // Sprint 12.7 HOTFIX-remove-placeholder-targets (LA-directed 2026-05-22:
    // "i want to remove windsurf and antigravity from the list they are
    // no longer needed").  Dropdown now contains: sentinel + real
    // agents only.  Legacy references to 'windsurf' / 'antigravity'
    // in other files (chat-send.js isExternalAI checks, poll-history
    // historical-message rendering, mode controllers, StatusIndicator
    // styles) are kept as harmless dead code -- target-selector.value
    // can never resolve to those values anymore, so those branches
    // simply never fire on new turns.  Old chat-history JSON files
    // with target=windsurf entries still render correctly via the
    // historical-message code paths.
    selector.innerHTML = '<option value="' + NO_AGENT_SENTINEL + '">— No Model Selected —</option>';

    chatAgents.forEach(agent => {
        const option = document.createElement('option');
        option.value = agent.id;
        option.textContent = `🤖 ${agent.name}`;
        selector.appendChild(option);
        console.log('[Relay] Added to dropdown:', agent.name, '(' + agent.id + ')');
    });

    // Restore prior selection if still present in the new option set.
    // This fixes the LA-reported regression where adding a new agent
    // (without re-clicking the original selection) silently dropped the
    // dropdown to "-- No Model Selected --".
    if (prevValue) {
        const stillPresent = Array.from(selector.options).some(o => o.value === prevValue);
        if (stillPresent) {
            selector.value = prevValue;
            console.log('[Relay] Preserved selection across rebuild:', prevValue);
        } else {
            console.log('[Relay] Prior selection', prevValue, 'no longer in roster -- selector falls back to sentinel.');
        }
    }

    _markRosterReady();
}
window.populateTargetSelector = populateTargetSelector;

// Set active agent
async function setActiveAgent(agentId) {
    if (!agentId) return;
    // Guard: Reject summarizer agents — they are dedicated background agents
    const isSummarizer = (window._cachedAgents || []).some(a => a.id === agentId && a.is_summarizer);
    if (isSummarizer) {
        console.warn('[Relay] BLOCKED: Cannot set summarizer agent as active:', agentId);
        if (typeof window.showToast === 'function') window.showToast('🚫 Summarizer agents cannot be used for chat', 'error');
        return;
    }
    try {
        const res = await fetch('/api/agents/active', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ agent_id: agentId })
        });
        if (res.ok) {
            window.activeAgentId = agentId;
            // Persist to server-side session state (shared state sync across windows)
            fetch('/api/ide/state', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ agent: agentId }) }).catch(function () { });
            if (typeof window.showToast === 'function') window.showToast('🤖 Agent switched', 'success');
            // Notify toolbar components (e.g. claude-code-controls)
            const agent = (window._cachedAgents || []).find(a => a.id === agentId) || { id: agentId };
            window.dispatchEvent(new CustomEvent('activeAgentChanged', { detail: agent }));
        } else if (res.status === 403) {
            // Server-side guard caught a summarizer agent
            const errData = await res.json().catch(() => ({}));
            if (typeof window.showToast === 'function') window.showToast(`🚫 ${errData.error || 'Agent cannot be used for chat'}`, 'error');
        }
    } catch (error) {
        console.error('Failed to set agent:', error);
        if (typeof window.showToast === 'function') window.showToast('Failed to switch agent', 'error');
    }
}
window.setActiveAgent = setActiveAgent;

// Set active role
async function setActiveRole(roleId) {
    if (!roleId) return;
    try {
        const res = await fetch('/api/roles/active', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ role_id: roleId })
        });
        if (res.ok) {
            window.activeRoleId = roleId;
            if (typeof window.showToast === 'function') window.showToast('🎭 Role switched', 'success');
        }
    } catch (error) {
        console.error('Failed to set role:', error);
        if (typeof window.showToast === 'function') window.showToast('Failed to switch role', 'error');
    }
}
window.setActiveRole = setActiveRole;

// Update target selector with enabled external AI providers AND agents
async function updateTargetSelector() {
    try {
        const targetSelector = document.getElementById('target-selector');
        // Fetch both config and agents
        const [configRes, agentsRes] = await Promise.all([
            fetch('/api/config'),
            fetch('/api/agents')
        ]);

        const config = configRes.ok ? await configRes.json() : null;
        const agentsData = agentsRes.ok ? await agentsRes.json() : { agents: [] };

        // Sprint 12.7 HOTFIX-no-model-sentinel-v2 + remove-placeholder-
        // targets: seed the same minimal skeleton (sentinel only) before
        // appending real agents.  Windsurf + antigravity placeholders
        // retired per LA directive 2026-05-22.
        targetSelector.innerHTML = '<option value="' + NO_AGENT_SENTINEL + '">— No Model Selected —</option>';

        // Add agents from roster — filter out summarizer agents (dedicated background agents)
        const chatAgents = agentsData.agents.filter(a => !a.is_summarizer);
        chatAgents.forEach(agent => {
            const option = document.createElement('option');
            option.value = agent.id;
            option.textContent = `🤖 ${agent.name}`;
            targetSelector.appendChild(option);
        });

        console.log('[Relay] Target selector updated with', chatAgents.length, 'chat agents (filtered', agentsData.agents.length - chatAgents.length, 'summarizer)');

        // Restore activeAgentId and dropdown selection from server-persisted
        // active_agent_id. Without this, after page load / server restart the
        // dropdown resets to "windsurf" and activeAgentId stays null, preventing
        // Heartbeat mode from starting.
        const savedAgent = agentsData.active_agent_id;
        if (savedAgent && !window.activeAgentId) {
            const hasOption = chatAgents.some(a => a.id === savedAgent);
            if (hasOption) {
                window.activeAgentId = savedAgent;
                targetSelector.value = savedAgent;
                console.log('[Relay] Restored activeAgentId from server (updateTargetSelector):', savedAgent);
            } else {
                // Persisted agent was deleted -- land on sentinel.
                targetSelector.value = NO_AGENT_SENTINEL;
                window.activeAgentId = null;
                console.warn('[Relay] updateTargetSelector: persisted active_agent_id', savedAgent, 'not in roster -- selector reset to no-model sentinel.');
            }
        } else if (window.activeAgentId) {
            // activeAgentId was already set (e.g. by loadAgentsAndRoles) —
            // just ensure the dropdown matches.
            const hasOption = Array.from(targetSelector.options).some(o => o.value === window.activeAgentId);
            if (hasOption) {
                targetSelector.value = window.activeAgentId;
            } else {
                // activeAgentId was set but the agent no longer exists in the
                // roster (e.g., user deleted it).  Land on sentinel + clear
                // activeAgentId so subsequent send attempts surface the
                // "No model selected" toast instead of silently sending to
                // a non-existent agent.
                targetSelector.value = NO_AGENT_SENTINEL;
                window.activeAgentId = null;
                console.warn('[Relay] updateTargetSelector: activeAgentId', (window.activeAgentId || ''), 'no longer in roster -- selector reset to no-model sentinel.');
            }
        } else {
            // No saved agent + no in-memory activeAgentId -> sentinel.
            targetSelector.value = NO_AGENT_SENTINEL;
        }
    } catch (error) {
        console.error('Failed to update target selector:', error);
    } finally {
        // Sprint 12.7 HOTFIX-roster-ready-gate: mark roster ready
        // regardless of success/failure so bridge sync can proceed.
        _markRosterReady();
    }
}
window.updateTargetSelector = updateTargetSelector;

// ================================================================
// Phase 6: Prompt Version Toggle (A/B Testing Infrastructure)
// Now server-persisted in config.json feature_flags.prompt_version
// ================================================================
let promptVersion = 'v2';  // Runtime cache, actual value loaded from config

// Phase 6: Load prompt version from server config on startup
function loadPromptVersionSettings() {
    // Read from aiConfig (loaded by loadConfig)
    if (window.aiConfig && window.aiConfig.feature_flags && window.aiConfig.feature_flags.prompt_version) {
        const v = window.aiConfig.feature_flags.prompt_version;
        if (v === 'v1' || v === 'v1_slim' || v === 'v2') {
            promptVersion = v;
        }
    }
    // Update dropdown if it exists
    const el = document.getElementById('prompt-version-select');
    if (el) el.value = promptVersion;
}
window.loadPromptVersionSettings = loadPromptVersionSettings;

async function fetchPromptVersionFromServer() {
    try {
        const response = await fetch('/api/config', { cache: 'no-store' });
        if (response.ok) {
            window.aiConfig = await response.json();
            if (window.aiConfig && window.aiConfig.feature_flags && window.aiConfig.feature_flags.prompt_version) {
                const v = window.aiConfig.feature_flags.prompt_version;
                if (v === 'v1' || v === 'v1_slim' || v === 'v2') {
                    promptVersion = v;
                }
            }
        }
    } catch (e) {
    }
}
window.fetchPromptVersionFromServer = fetchPromptVersionFromServer;

// Phase 6: Set prompt version and persist to server config
async function setPromptVersion(value) {
    const v = (value || '').toString().trim();
    if (v !== 'v1' && v !== 'v1_slim' && v !== 'v2') return;

    // Update local cache immediately for responsiveness
    const prevVersion = promptVersion;
    promptVersion = v;

    // Persist to server config
    try {
        if (!window.aiConfig) window.aiConfig = {};
        if (!window.aiConfig.feature_flags) window.aiConfig.feature_flags = {};
        window.aiConfig.feature_flags.prompt_version = v;

        const resp = await fetch('/api/config', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(window.aiConfig)
        });

        if (resp.ok) {
            const labels = { 'v1': 'Legacy (v1)', 'v1_slim': 'Slim (v1_slim)', 'v2': 'Compiled (v2)' };
            if (typeof window.showToast === 'function') window.showToast(` Prompt mode: ${labels[v] || v}`, 'info');
            console.log(`[Phase 6] Prompt version set to: ${v}`);
        } else {
            // permsafe-B R2: not saved -> the cache goes back and the reason is shown.
            promptVersion = prevVersion;
            window.aiConfig.feature_flags.prompt_version = prevVersion;
            const said = await window.hrSaveRefusal(resp, 'Failed to save prompt version');
            if (typeof window.showToast === 'function') window.showToast(said, 'error');
        }
    } catch (err) {
        console.error('[Phase 6] Failed to save prompt version:', err);
        if (typeof window.showToast === 'function') window.showToast('Failed to save prompt version', 'error');
    }
}
window.setPromptVersion = setPromptVersion;

// Expose promptVersion as getter/setter for cross-module access
Object.defineProperty(window, 'promptVersion', {
    get: () => promptVersion,
    set: (v) => { promptVersion = v; },
    configurable: true
});

// Streaming is always enabled (toggle removed — Phase 25 cleanup)
window.streamModeEnabled = true;

// B5-iii-a in-chat model menu moved to js/components/chat-model-menu.js (modeldefaults-b).
