// js/components/settings-tabs/agent-crud.js
// T6.3d: Add-agent form, preset helpers, saveNewAgent, deleteAgent
// Extracted from index.html (Block C — add agent portion)
//
// SB-5.23 Wave 3a Task 2: capability-driven cognitive-params component
// replaces the gpt5-controls-add and gemini-controls-add HTML branches
// for non-claude_code agents. The legacy gemini thinking_budget input
// (string-match-driven) is superseded by the route-driven dropdown +
// budget input. claude-code-controls-add panel retains its dedicated
// surface (untouched).

import {
    mountCognitiveParams,
    getCognitiveParamsValues,
} from '../cognitive-params.js';
import './agent-claude-code.js';
import './agent-key-sharing.js';
// agent-capabilities-ui.js sets window.updateCapabilitiesUI / updateTempLabel /
// updateThinkingUI -- consumed by the add-flow state machine + the temp slider's
// oninput. Loaded here for those window globals; no named symbol is used now that
// loadPresetData (the former updateCapabilitiesUI caller) is retired (B5-ii-b).
import './agent-capabilities-ui.js';
// Epic B B5-ii-b: the key-first add-flow state machine is the add path (R8).
import {
    renderAddFlow,
    initAddFlow,
    resetAddFlow,
    getAddFlowResolution,
    // B6-a3: the ONE frontend truth for the keyless local classes (defined once in
    // agent-add-flow-local.js, re-exported by the core). The save-path keyless
    // predicate consults this -- never a second local-class list.
    LOCAL_CLASSES,
} from './agent-add-flow.js';

function renderAddAgentView() {
    let html = '<div id="agent-add-view" class="hidden space-y-4">';
    html += '<div class="flex items-center justify-between mb-4">';
    html += '<h3 class="text-lg font-bold text-white flex items-center"><i class="fa-solid fa-plus-circle mr-2 text-purple-400"></i>Add New AI Model</h3>';
    html += '<button onclick="hideAddAgentView()" class="text-gray-400 hover:text-white"><i class="fa-solid fa-times"></i></button>';
    html += '</div>';

    // Epic B B5-ii-b: the KEY-FIRST add-flow state machine REPLACES the preset
    // dropdown as the add path (R8 Replace). renderAddFlow() renders the API key
    // input + Detect branch + manual branch; the resolved provider+model feed
    // saveNewAgent via getAddFlowResolution(). AI_PRESETS is no longer the primary
    // selector (kept only as icon/color + manual-datalist data in the flow).
    html += renderAddFlow();

    // Identity fields (nickname, relay tag, persona) are GATED behind
    // #agent-add-identity -- revealed by the state machine only at READY, so
    // nothing but the connect step shows until a provider + model resolve.
    html += '<div id="agent-add-identity" class="hidden space-y-4">';

    // Nickname Input
    html += '<div class="space-y-2">';
    html += '<label class="text-sm font-semibold text-gray-300 block">Nickname (Optional)</label>';
    html += '<input type="text" id="agent-nickname" maxlength="60" placeholder="e.g., GPT-4 Architect" class="w-full bg-[#1e1e1e] border border-[#3f3f46] rounded px-4 py-3 text-gray-300 focus:outline-none focus:border-purple-500" oninput="previewSlugFromName()">';
    html += '</div>';

    // Relay Tag (Slug) Input - Auto-generated preview
    html += '<div class="space-y-2">';
    html += '<label class="text-sm font-semibold text-gray-300 block flex items-center gap-2">';
    html += '<i class="fa-solid fa-at text-cyan-400"></i>Relay Tag (Auto-Generated)';
    html += '</label>';
    html += '<div class="flex items-center gap-2">';
    html += '<span class="text-cyan-400 font-mono text-lg">[!</span>';
    html += '<input type="text" id="agent-slug" placeholder="auto" class="flex-1 bg-[#1e1e1e] border border-cyan-500/30 rounded px-4 py-3 text-cyan-300 font-mono focus:outline-none focus:border-cyan-500" pattern="[a-z0-9]+" title="Lowercase letters and numbers only">';
    html += '<span class="text-cyan-400 font-mono text-lg">]</span>';
    html += '</div>';
    html += '<p class="text-xs text-gray-500"><i class="fa-solid fa-info-circle mr-1"></i>Auto-fills from nickname. Edit to customize.</p>';
    html += '</div>';
    html += window.renderIdentityProfileSelect?.('add') || '';
    html += '</div>'; // end #agent-add-identity (gated until READY)

    // Phase 32: Configuration Parameters Section. Epic B B5-ii-b: GATED (hidden)
    // until the state machine reaches READY -- NOTHING adjustable renders before a
    // provider + model resolve (LA verbatim UX). The API key input + key-sharing
    // dropdown moved UP into the add-flow state machine (renderAddFlow), which owns
    // #api-key-section-add / #agent-apikey / #existing-key-selector / #use-existing-key.
    html += '<div id="model-config-section-add" class="hidden border-t border-[#3f3f46] pt-4 mt-4">';
    html += '<h4 class="text-sm font-bold text-gray-300 mb-3"><i class="fa-solid fa-sliders mr-2"></i>Model Configuration</h4>';

    // Temperature Slider (Global). S2c-ii: wrapped in temp-wrap-add so the shared
    // TemperatureControl can null-gate (hide) it for deepseek-reasoner and set the slider
    // max from the preset stub's temperature_max (the server single-source mirror).
    html += '<div id="temp-wrap-add" class="space-y-2 mb-4">';
    html += '<label class="text-sm font-semibold text-gray-300 block flex items-center justify-between">';
    html += '<span>Temperature (Creativity)</span>';
    html += '<span id="temp-value-add" class="text-xs text-purple-400">1.0</span>';
    html += '</label>';
    html += '<input type="range" id="agent-temperature" min="0" max="2" step="0.1" value="1.0" class="w-full" oninput="updateTempLabel(\'add\', this.value)">';
    html += '<div class="flex justify-between text-xs text-gray-500">';
    html += '<span>Precise</span><span>Balanced</span><span>Creative</span>';
    html += '</div>';
    html += '</div>';

    // SB-5.23 Wave 3a Task 2: capability-driven cognitive-params surface.
    // The single mount point below replaces the legacy gpt5-controls-add
    // and gemini-controls-add HTML blocks; it is hidden until the user
    // picks a preset (loadPresetData fetches capabilities then mounts).
    html += '<div id="cognitive-params-add" class="hidden"></div>';


    // B5-iii-b1: the Google Image Model affordance is RETIRED (a never-wired legacy
    // stub -- its updateCapabilitiesUI un-hide is now a null-guarded no-op). Real
    // image generation arrives with the Multimodal Pack (W6); server tolerance stays.

    // Claude Code SDK panel (shown only for claude_code provider)
    html += '<div id="claude-code-controls-add" class="hidden space-y-4 bg-[#1a1a1a] border border-purple-900/50 rounded-lg p-3">';
    html += '<div class="flex items-center justify-between">';
    html += '<h5 class="text-sm font-bold text-purple-400"><i class="fa-solid fa-terminal mr-2"></i>Claude Code SDK</h5>';
    html += '<span id="cc-status-badge-add" class="text-xs px-2 py-0.5 rounded-full bg-gray-700 text-gray-400">--</span>';
    html += '</div>';
    html += '<div id="cc-auth-msg-add" class="text-xs text-gray-400 hidden"></div>';
    html += '<button id="cc-login-btn-add" onclick="initiateClaudeCodeLogin(\'add\')" class="hidden w-full text-xs bg-purple-700 hover:bg-purple-600 text-white px-3 py-2 rounded transition-all"><i class="fa-solid fa-key mr-1"></i>Login with Claude Code</button>';

    // Model section
    html += '<div class="border-t border-[#2a2a2a] pt-3 space-y-3">';
    html += '<p class="text-[10px] text-purple-400 font-semibold uppercase tracking-wider">Model</p>';
    html += '<div class="space-y-1">';
    html += '<label class="text-xs text-gray-400">Active Model</label>';
    html += '<select id="agent-cc-model" class="w-full bg-[#111] border border-purple-900/40 rounded px-2 py-1.5 text-xs text-gray-200 focus:outline-none focus:border-purple-500">';
    html += '<option value="default" selected>Default (recommended) — always current</option>';
    html += '<option value="sonnet">Sonnet · Balanced</option>';
    html += '<option value="opus">Opus · Most capable</option>';
    html += '<option value="haiku">Haiku · Fastest</option>';
    html += '</select>';
    html += '<p class="text-[10px] text-gray-600">CLI aliases resolve to the latest model automatically.</p>';
    html += '</div>';
    html += '<div class="flex items-center justify-between">';
    html += '<div><span class="text-xs text-gray-300">Fast mode</span><p class="text-[10px] text-gray-600">Override to Haiku for speed</p></div>';
    html += '<label class="relative inline-flex items-center cursor-pointer"><input type="checkbox" id="agent-cc-fast-mode" class="sr-only peer" onchange="if(this.checked)document.getElementById(\'agent-cc-model\').value=\'haiku\'"><div class="w-8 h-4 bg-gray-700 peer-checked:bg-purple-600 rounded-full transition-all after:content-[\'\'] after:absolute after:top-0.5 after:left-0.5 after:bg-white after:rounded-full after:h-3 after:w-3 after:transition-all peer-checked:after:translate-x-4"></div></label>';
    html += '</div>';
    html += '</div>';

    // Reasoning section
    html += '<div class="border-t border-[#2a2a2a] pt-3 space-y-3">';
    html += '<p class="text-[10px] text-purple-400 font-semibold uppercase tracking-wider">Reasoning</p>';
    html += '<div class="space-y-1">';
    html += '<label class="text-xs text-gray-400">Effort level</label>';
    html += '<select id="agent-cc-effort" class="w-full bg-[#111] border border-purple-900/40 rounded px-2 py-1.5 text-xs text-gray-200 focus:outline-none focus:border-purple-500">';
    html += '<option value="none" selected>None — no extended thinking</option>';
    html += '<option value="low">Low — light reasoning</option>';
    html += '<option value="medium">Medium — balanced</option>';
    html += '<option value="high">High — deeper analysis</option>';
    html += '<option value="max">Max — maximum depth</option>';
    html += '</select>';
    html += '</div>';
    html += '<div class="flex items-center justify-between">';
    html += '<div><span class="text-xs text-gray-300">Extended thinking</span><p class="text-[10px] text-gray-600">Shows reasoning process</p></div>';
    html += '<label class="relative inline-flex items-center cursor-pointer"><input type="checkbox" id="agent-cc-thinking" class="sr-only peer" onchange="document.getElementById(\'agent-cc-budget-row\').style.display=this.checked?\'\':\'none\'"><div class="w-8 h-4 bg-gray-700 peer-checked:bg-purple-600 rounded-full transition-all after:content-[\'\'] after:absolute after:top-0.5 after:left-0.5 after:bg-white after:rounded-full after:h-3 after:w-3 after:transition-all peer-checked:after:translate-x-4"></div></label>';
    html += '</div>';
    html += '<div id="agent-cc-budget-row" class="space-y-1" style="display:none">';
    html += '<label class="text-xs text-gray-400 flex items-center justify-between"><span>Thinking budget</span><span id="cc-budget-val-add" class="text-purple-300">10k tokens</span></label>';
    html += '<input type="range" id="agent-cc-thinking-budget" min="1000" max="32000" step="1000" value="10000" class="w-full" oninput="document.getElementById(\'cc-budget-val-add\').textContent=Math.round(this.value/1000)+\'k tokens\'">';
    html += '</div>';
    html += '</div>';

    // Session section
    html += '<div class="border-t border-[#2a2a2a] pt-3 space-y-2">';
    html += '<p class="text-[10px] text-purple-400 font-semibold uppercase tracking-wider">Session</p>';
    html += '<div class="space-y-1">';
    html += '<label class="text-xs text-gray-400 flex items-center justify-between"><span>Max turns</span><span id="cc-turns-val-add" class="text-purple-300">20</span></label>';
    html += '<input type="range" id="agent-cc-max-turns" min="5" max="50" step="5" value="20" class="w-full" oninput="document.getElementById(\'cc-turns-val-add\').textContent = this.value">';
    html += '</div>';
    html += '</div>';

    html += '<div class="flex items-center justify-between pt-1">';
    html += '<button onclick="checkClaudeCodeStatus(\'add\')" class="text-xs text-gray-500 hover:text-gray-300 transition-all"><i class="fa-solid fa-rotate-right mr-1"></i>Check auth status</button>';
    html += '<p class="text-[10px] text-gray-600">No API key required</p>';
    html += '</div>';
    html += '</div>'; // End claude-code-controls-add

    html += '</div>'; // End configuration section

    // Action Buttons
    html += '<div class="flex space-x-3 mt-6">';
    html += '<button onclick="hideAddAgentView()" class="flex-1 bg-gray-600 hover:bg-gray-500 text-white font-semibold py-3 rounded-lg transition-all">Cancel</button>';
    // B5-iii-b0: disabled until the add-flow state machine resolves a provider +
    // model (renderState() flips it via getAddFlowResolution() non-null). Starts
    // disabled; the disabled idiom mirrors presets-tab.js's settings-surface buttons.
    html += '<button id="agent-add-save-btn" disabled onclick="saveNewAgent()" class="flex-1 bg-purple-600 hover:bg-purple-500 disabled:opacity-50 disabled:cursor-not-allowed text-white font-semibold py-3 rounded-lg transition-all shadow-lg">Add Model</button>';
    html += '</div>';

    html += '</div>';
    return html;
}

function showAddAgentView() {
    document.getElementById('agent-list-view').style.display = 'none';
    document.getElementById('agent-add-view').style.display = 'block';
    // Hide global Save/Close buttons to avoid confusion
    const footer = document.getElementById('settings-modal-footer');
    if (footer) footer.style.display = 'none';
    window.refreshIdentityProfileSelect?.('add');
    // Epic B B5-ii-b: wire + reset the key-first add-flow state machine. Idempotent
    // -- it attaches its listeners once and resets to IDLE/detect on every open.
    initAddFlow();
}

function hideAddAgentView() {
    document.getElementById('agent-list-view').style.display = 'block';
    document.getElementById('agent-add-view').style.display = 'none';
    // Restore global Save/Close buttons
    const footer = document.getElementById('settings-modal-footer');
    if (footer) footer.style.display = 'flex';
    // Epic B B5-ii-b: reset the state machine (clears the key + flow inputs, hides
    // the gated identity/config regions, returns to IDLE/detect). The old
    // #preset-selector clear is gone -- the element no longer exists.
    resetAddFlow();
    // Clear the identity fields the flow does not own.
    const nickEl = document.getElementById('agent-nickname');
    if (nickEl) nickEl.value = '';
    const slugEl = document.getElementById('agent-slug');
    if (slugEl) slugEl.value = '';
}

// Epic B B5-ii-b: loadPresetData (the preset -> preview -> mount -> key-sharing
// driver) is RETIRED. The key-first add-flow state machine (agent-add-flow.js)
// owns detect -> list -> resolve -> render + key-sharing now; the preset object is
// no longer the add path (R8 Replace).
//
// providerVisual derives an agent icon + color from the RESOLVED provider+model
// (the icon/color the preset object used to supply). It prefers a known preset's
// visuals when the resolved model matches one (so existing models look identical
// to before), else a provider-keyed default covering the six cloud providers +
// Vertex + the keyless claude_code SDK.
function providerVisual(provider, model) {
    const presets = window.AI_PRESETS || [];
    const match = presets.find(p => p.provider === provider && p.model === model);
    if (match && match.icon && match.color) {
        return { icon: match.icon, color: match.color };
    }
    const MAP = {
        anthropic: { icon: 'fa-cloud', color: 'text-orange-400' },
        openai: { icon: 'fa-microchip', color: 'text-green-300' },
        google: { icon: 'fa-gem', color: 'text-blue-400' },
        vertex: { icon: 'fa-gem', color: 'text-blue-300' },
        xai: { icon: 'fa-star', color: 'text-yellow-400' },
        deepseek: { icon: 'fa-brain', color: 'text-purple-500' },
        claude_code: { icon: 'fa-terminal', color: 'text-purple-400' },
    };
    return MAP[provider] || { icon: 'fa-robot', color: 'text-gray-300' };
}

// Dynamic Relay Tag System: Auto-generate slug preview from nickname
function previewSlugFromName() {
    const nickname = document.getElementById('agent-nickname')?.value || '';
    const slugInput = document.getElementById('agent-slug');
    if (!slugInput) return;

    let slug = nickname.toLowerCase()
        .replace(/[^a-z0-9]/g, '')
        .substring(0, 12);

    slugInput.value = slug || '';
    slugInput.placeholder = slug ? slug : 'auto';
}

async function saveNewAgent() {
    // Epic B B5-ii-b: provider/model/detection come from the add-flow state
    // machine's RESOLUTION (detected or manually entered), not a preset object.
    const resolution = getAddFlowResolution();
    if (!resolution || !resolution.provider || !resolution.model) {
        if (typeof showToast === 'function') showToast('Enter an API key and select a model first', 'warning');
        return;
    }
    const provider = resolution.provider;
    const model = resolution.model;
    const detection = resolution.detection || {};

    const isClaudeCode = provider === 'claude_code';
    // B6-a3: local classes (ollama/lmstudio/openai_compat) are KEYLESS like
    // claude_code -- the a1 wire made every gate provider-class-conditional (spec
    // Sec 5 "one keyless rule, EVERY gate"; this client-side writer is one of them).
    const isKeyless = isClaudeCode || LOCAL_CLASSES.has(provider);
    const apiKey = isKeyless ? '' : document.getElementById('agent-apikey').value.trim();
    // settingslift S4: a saved key chosen from the dropdown is copied by the server.
    const keyFromAgent = isKeyless ? '' : (window.sharedKeySource?.('agent-apikey') || '');
    if (!isKeyless && !apiKey && !keyFromAgent) {
        if (typeof showToast === 'function') showToast('An API key is required', 'warning');
        return;
    }

    const nickname = document.getElementById('agent-nickname').value.trim() || model;
    const identityProfileId = window.getSelectedIdentityProfileId?.('add') || 'shared-default';

    // Build cognitive parameters
    const tempValue = document.getElementById('agent-temperature')?.value;
    const parameters = {};
    if (tempValue !== undefined && tempValue !== null && tempValue !== '') {
        parameters.temperature = parseFloat(tempValue);
    }

    // SB-5.23 Wave 3a Task 2: cognitive params now flow through the
    // capability-driven component. The legacy gpt5/gemini string-match
    // branches were retired here; the new component owns reasoning_effort,
    // thinking_budget, extended_thinking_enabled, and thinking_config.
    const cognitiveMount = document.getElementById('cognitive-params-add');
    if (cognitiveMount && provider !== 'claude_code') {
        const cogValues = getCognitiveParamsValues(cognitiveMount);
        if (cogValues.effort) parameters.reasoning_effort = cogValues.effort;
        if (cogValues.thinking_budget != null) parameters.thinking_budget = cogValues.thinking_budget;
        if (cogValues.extended_thinking_enabled !== undefined) {
            parameters.extended_thinking_enabled = cogValues.extended_thinking_enabled;
        }
        if (cogValues.thinking_level) parameters.thinking_level = cogValues.thinking_level;
    }

    // B5-iii-b1: the Google image-model read is RETIRED with its (never-wired)
    // control -- a new agent no longer persists that legacy param. Server-side
    // tolerance of any previously-stored value is untouched.

    // Claude Code SDK parameters
    if (isClaudeCode) {
        const maxTurnsEl = document.getElementById('agent-cc-max-turns');
        parameters.claude_code_max_turns = maxTurnsEl ? parseInt(maxTurnsEl.value, 10) : 20;

        const modelEl = document.getElementById('agent-cc-model');
        if (modelEl) parameters.claude_code_model = modelEl.value;

        const effortEl = document.getElementById('agent-cc-effort');
        if (effortEl) {
            const v = effortEl.value;
            parameters.claude_code_effort = (v === 'none') ? null : v;
        }

        const thinkEl = document.getElementById('agent-cc-thinking');
        if (thinkEl) {
            parameters.claude_code_thinking = thinkEl.checked;
            if (thinkEl.checked) {
                const budgetEl = document.getElementById('agent-cc-thinking-budget');
                if (budgetEl) parameters.claude_code_thinking_budget = parseInt(budgetEl.value, 10);
            }
        }

        const fastEl = document.getElementById('agent-cc-fast-mode');
        if (fastEl) parameters.claude_code_fast_mode = fastEl.checked;
    }

    // Generate a unique id from the resolved provider+model (slugified) + a random
    // suffix -- the preset id is gone (R8). e.g. "openai-gpt-5-1-a7c2".
    const idBase = `${provider}-${model}`.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/(^-+|-+$)/g, '');
    const agentId = (idBase || 'agent') + '-' + Math.random().toString(36).substr(2, 4);

    // Get slug from input (if user customized it) - backend will auto-generate if empty
    const slugInput = document.getElementById('agent-slug')?.value.trim().toLowerCase() || '';

    // icon/color the preset object used to supply, now provider-derived.
    const visual = providerVisual(provider, model);

    const agentData = {
        id: agentId,
        name: nickname,
        slug: slugInput || undefined,  // Backend auto-generates if not provided
        provider: provider,
        model: model,
        api_key: apiKey,
        api_key_from_agent: keyFromAgent || undefined,
        identity_profile_id: identityProfileId,
        // B6-a3: forward the resolution's base_url. Local classes carry the probed
        // endpoint here (the a1 keyless wire threads it); cloud resolutions carry no
        // base_url -> '' (byte-identical to before). Google's probe below still sets
        // a Vertex base_url on surface upgrade.
        base_url: resolution.base_url || '',
        icon: visual.icon,
        color: visual.color,
        enabled: true,
        parameters: parameters,
        // B2 field; the B5-i write-time validator bounds it ({} for the
        // manual / claude_code branches, a {provider, statuses, timestamp} blob
        // for the detect branch).
        detection: detection,
    };

    // Sprint 12.8a-Probe: zero-token endpoint auto-detect for Google provider only.
    // Other providers (anthropic, openai, xai, deepseek) skip the probe (no
    // dual-surface routing for them).
    if (agentData.provider === 'google') {
        let probeResult;
        try {
            const probeResp = await fetch('/api/agents/probe-key', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    api_key: agentData.api_key,
                    from_agent_id: agentData.api_key_from_agent,
                    model: agentData.model,
                }),
            });
            if (!probeResp.ok) {
                throw new Error(`Probe HTTP ${probeResp.status}`);
            }
            probeResult = await probeResp.json();
        } catch (err) {
            showToast('Endpoint detection failed: ' + err.message, 'error');
            return;
        }

        if (probeResult.recommended === 'none') {
            showToast(probeResult.error, 'error');
            return;
        }

        // Override the preset's bare model_id with the probe-resolved variant
        // and update base_url to match the detected surface. The agent record
        // now reflects the actual endpoint it will hit at chat time.
        agentData.model = probeResult.resolved_model;
        agentData.base_url = probeResult.resolved_base_url;

        const endpointLabel = probeResult.recommended === 'vertex'
            ? 'Vertex AI'
            : 'AI Studio';
        showToast(`Detected endpoint: ${endpointLabel}`, 'info');
    }

    // Key hygiene (smoke B5-ii-b, SE28-class): never log the plaintext api_key.
    // Redact it before the debug log (spec Sec 9.3 -- keys transit only as the
    // request body to the server, never to the console).
    const _agentDataForLog = { ...agentData, api_key: agentData.api_key ? '[REDACTED]' : '' };
    console.log('[Agent Manager] Sending add request:', JSON.stringify(_agentDataForLog, null, 2));

    try {
        const response = await fetch('/api/agents/manage', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ action: 'add', agent: agentData })
        });

        const responseData = await response.json();
        console.log('[Agent Manager] 📥 Response:', response.status, responseData);

        if (response.ok && responseData.status === 'success') {
            showToast(`✅ ${nickname} added successfully!`, 'success');
            console.log('[Agent Manager] ✅ Agent saved, refreshing UI...');
            hideAddAgentView();
            await renderSettingsUI(); // Refresh the list
            await loadAgentsAndRoles(); // Refresh dropdowns
            console.log('[Agent Manager] ✅ UI refreshed');
        } else {
            const errorMsg = responseData.error || responseData.message || 'Unknown error';
            showToast(`❌ ${errorMsg}`, 'error');
            console.error('[Agent Manager] ❌ Add failed:', errorMsg);
        }
    } catch (error) {
        console.error('[Agent Manager] ❌ Network error:', error);
        showToast(`❌ Network error: ${error.message}`, 'error');
    }
}

async function deleteAgent(agentId) { await window.settingsModal.deleteAgent(agentId); }

// ================================================================
// WINDOW EXPOSURE
// ================================================================
window.renderAddAgentView = renderAddAgentView;
window.showAddAgentView = showAddAgentView;
window.hideAddAgentView = hideAddAgentView;
window.previewSlugFromName = previewSlugFromName;
window.saveNewAgent = saveNewAgent;
window.deleteAgent = deleteAgent;

// ================================================================
// EXPORTS
// ================================================================
export {
    renderAddAgentView,
    showAddAgentView,
    hideAddAgentView,
    saveNewAgent,
    deleteAgent,
};
