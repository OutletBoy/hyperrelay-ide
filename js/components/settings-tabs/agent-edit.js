// js/components/settings-tabs/agent-edit.js
// T6.3d: Edit-agent form, showEditAgentView, saveEditAgent
// Extracted from index.html (Block C — edit agent portion)
//
// SB-5.23 Wave 3a Task 2: non-claude_code agents now mount the
// capability-driven cognitive-params component (replaces the legacy
// generateCortexPanelHtml() injection). The claude_code branch retains
// its dedicated panel below; do not touch it without coordinating with
// the Claude Code SDK integration owners.

import {
    loadAndMountCognitiveParams,
    getCognitiveParamsValues,
} from '../cognitive-params.js';

let editingAgent = null;
window.editingAgent = null;

function renderEditAgentView() {
    let html = '<div id="agent-edit-view" class="hidden space-y-4">';
    html += '<div class="flex items-center justify-between mb-4">';
    html += '<h3 class="text-lg font-bold text-white flex items-center"><i class="fa-solid fa-pen-to-square mr-2 text-blue-400"></i>Edit AI Model</h3>';
    html += '<button onclick="hideEditAgentView()" class="text-gray-400 hover:text-white"><i class="fa-solid fa-times"></i></button>';
    html += '</div>';

    // Screen Name Input
    html += '<div class="space-y-2">';
    html += '<label class="text-sm font-semibold text-gray-300 block">Screen Name</label>';
    html += '<input type="text" id="edit-agent-name" maxlength="60" placeholder="e.g., GPT-4 Architect" class="w-full bg-[#1e1e1e] border border-[#3f3f46] rounded px-4 py-3 text-gray-300 focus:outline-none focus:border-blue-500">';
    html += '</div>';

    // Relay Tag (Slug) Input
    html += '<div class="space-y-2">';
    html += '<label class="text-sm font-semibold text-gray-300 block flex items-center gap-2">';
    html += '<i class="fa-solid fa-at text-cyan-400"></i>Relay Tag (Summon Slug)';
    html += '</label>';
    html += '<div class="flex items-center gap-2">';
    html += '<span class="text-cyan-400 font-mono text-lg">[!</span>';
    html += '<input type="text" id="edit-agent-slug" placeholder="e.g., opus" class="flex-1 bg-[#1e1e1e] border border-cyan-500/30 rounded px-4 py-3 text-cyan-300 font-mono focus:outline-none focus:border-cyan-500" pattern="[a-z0-9]+" title="Lowercase letters and numbers only">';
    html += '<span class="text-cyan-400 font-mono text-lg">]</span>';
    html += '</div>';
    html += '<p class="text-xs text-gray-500"><i class="fa-solid fa-info-circle mr-1"></i>Use this to summon the agent in chat with <code class="text-cyan-400">[!tagname]</code>. Lowercase alphanumeric only.</p>';
    html += '</div>';
    html += window.renderIdentityProfileSelect?.('edit') || '';

    // API Key Input with Key Sharing Option
    html += '<div id="api-key-section-edit" class="space-y-2">';
    html += '<label class="text-sm font-semibold text-gray-300 block">API Key</label>';
    html += '<div id="edit-existing-key-selector" class="hidden mb-2">';
    html += '<select id="edit-use-existing-key" onchange="applyExistingKeyEdit()" class="w-full bg-[#1e1e1e] border border-blue-500/50 rounded px-4 py-2 text-blue-300 text-sm focus:outline-none focus:border-blue-500">';
    html += '<option value="">🔑 Use key from another model (same provider)...</option>';
    html += '</select>';
    html += '</div>';
    html += '<input type="password" id="edit-agent-apikey" placeholder="sk-..." class="w-full bg-[#1e1e1e] border border-[#3f3f46] rounded px-4 py-3 text-gray-300 focus:outline-none focus:border-blue-500">';
    html += '<p class="text-xs text-gray-500"><i class="fa-solid fa-info-circle mr-1"></i>Leave blank to keep existing key, or select a key from another model above</p>';
    html += '</div>';

    // Read-only Info
    html += '<div class="space-y-2 text-xs text-gray-400">';
    html += '<div><span class="font-semibold">Provider:</span> <span id="edit-agent-provider"></span></div>';
    html += '<div><span class="font-semibold">Model:</span> <span id="edit-agent-model"></span></div>';
    html += '</div>';

    // S2c-ii: Temperature control. Previously the save path read #edit-temperature but the
    // input was never rendered (the orphaned read). Render it here; the shared
    // TemperatureControl.updateTemperatureControl drives the max + pin + null-gate from the
    // capability descriptor (temp-wrap-edit is the null-gate container).
    html += '<div id="temp-wrap-edit" class="space-y-2 mb-4">';
    html += '<label class="text-sm font-semibold text-gray-300 block flex items-center justify-between">';
    html += '<span>Temperature (Creativity)</span>';
    html += '<span id="temp-value-edit" class="text-xs text-purple-400">1.0</span>';
    html += '</label>';
    html += '<input type="range" id="edit-temperature" min="0" max="2" step="0.1" value="1.0" class="w-full" oninput="document.getElementById(\'temp-value-edit\').textContent = this.value">';
    html += '</div>';

    // Phase 32: Cognitive Settings Placeholder (will be populated dynamically)
    html += '<div id="edit-cortex-panel"></div>';

    // Action Buttons
    html += '<div class="flex space-x-3 mt-6">';
    html += '<button onclick="hideEditAgentView()" class="flex-1 bg-gray-600 hover:bg-gray-500 text-white font-semibold py-3 rounded-lg transition-all">Cancel</button>';
    html += '<button onclick="saveEditAgent()" class="flex-1 bg-blue-600 hover:bg-blue-500 text-white font-semibold py-3 rounded-lg transition-all shadow-lg">Save Changes</button>';
    html += '</div>';

    html += '</div>';
    return html;
}

async function showEditAgentView(agentId) {
    // Fetch agent data (include disabled so we can edit them too)
    try {
        const response = await fetch('/api/agents?include_disabled=true');
        if (!response.ok) {
            if (typeof showToast === 'function') showToast('Failed to load agent data', 'error');
            return;
        }
        const data = await response.json();
        const agent = data.agents.find(a => a.id === agentId);

        if (!agent) {
            if (typeof showToast === 'function') showToast('Agent not found', 'error');
            return;
        }

        editingAgent = agent;
        window.editingAgent = agent;

        // Show edit view
        document.getElementById('agent-list-view').style.display = 'none';
        document.getElementById('agent-add-view').style.display = 'none';
        document.getElementById('agent-edit-view').style.display = 'block';
        // Hide global Save/Close buttons to avoid confusion
        const footer = document.getElementById('settings-modal-footer');
        if (footer) footer.style.display = 'none';

        // Populate fields
        document.getElementById('edit-agent-name').value = agent.name;
        document.getElementById('edit-agent-slug').value = agent.slug || '';  // Relay Tag
        document.getElementById('edit-agent-apikey').value = '';  // Don't show existing key
        document.getElementById('edit-agent-provider').textContent = agent.provider;
        document.getElementById('edit-agent-model').textContent = agent.model;
        window.refreshIdentityProfileSelect?.('edit', agent.identity_profile_id || 'shared-default');

        // Key Sharing: Populate dropdown with other agents from the same provider
        const keySelector = document.getElementById('edit-existing-key-selector');
        const keyDropdown = document.getElementById('edit-use-existing-key');
        if (keySelector && keyDropdown) {
            const sameProviderAgents = data.agents.filter(a =>
                a.provider === agent.provider && a.api_key && a.id !== agent.id
            );
            if (sameProviderAgents.length > 0) {
                keyDropdown.innerHTML = '<option value="">🔑 Use key from another model (same provider)...</option>';
                sameProviderAgents.forEach(a => {
                    // B5-iii-b1 (security, mirrors iii-b0 agent-add-flow.js): the visible
                    // label shows only a masked …last-4 tail of the (server-redacted) key,
                    // never the raw preview (a key < 8 chars masks entirely). The option
                    // VALUE (a.id) + applyExistingKeyEdit are UNCHANGED -- only the LABEL masks.
                    const rawKey = a.api_key || '';
                    const masked = rawKey.length >= 8 ? '…' + rawKey.slice(-4) : '…';
                    keyDropdown.innerHTML += `<option value="${a.id}">🤖 ${a.name} (${masked})</option>`;
                });
                keySelector.classList.remove('hidden');
            } else {
                keySelector.classList.add('hidden');
            }
        }

        // Phase 32: Inject Cognitive Settings Panel dynamically
        const cortexPanel = document.getElementById('edit-cortex-panel');
        if (cortexPanel) {
            if (agent.provider === 'claude_code') {
                // Claude Code gets its own panel — no API key, no standard cortex controls
                const params = agent.parameters || {};
                const maxTurns = params.claude_code_max_turns || 20;
                const curModel  = params.claude_code_model  || 'default';
                const curEffort = params.claude_code_effort || 'none';
                const curThink  = params.claude_code_thinking ? 'checked' : '';
                const curBudget = params.claude_code_thinking_budget || 10000;

                // Model aliases — the CLI binary resolves these to current model IDs
                // automatically, so adding new Anthropic models requires no code change.
                const modelOptions = [
                    { value: 'default', label: 'Default (recommended)',    sub: 'Always the recommended model' },
                    { value: 'sonnet',  label: 'Sonnet  · Balanced',       sub: 'Latest Sonnet — fast & capable' },
                    { value: 'opus',    label: 'Opus  · Most capable',     sub: 'Latest Opus — deepest reasoning' },
                    { value: 'haiku',   label: 'Haiku  · Fastest',         sub: 'Latest Haiku — lowest latency' },
                ].map(o => `<option value="${o.value}" ${curModel===o.value?'selected':''}>${o.label}</option>`).join('');

                cortexPanel.innerHTML = `
                  <div class="space-y-4 bg-[#1a1a1a] border border-purple-900/50 rounded-lg p-3 mt-2">
                    <div class="flex items-center justify-between">
                      <h5 class="text-sm font-bold text-purple-400"><i class="fa-solid fa-terminal mr-2"></i>Claude Code SDK</h5>
                      <span id="cc-status-badge-edit" class="text-xs px-2 py-0.5 rounded-full bg-gray-700 text-gray-400">--</span>
                    </div>
                    <div id="cc-auth-msg-edit" class="text-xs text-gray-400 hidden"></div>
                    <button id="cc-login-btn-edit" onclick="initiateClaudeCodeLogin('edit')" class="hidden w-full text-xs bg-purple-700 hover:bg-purple-600 text-white px-3 py-2 rounded transition-all">
                      <i class="fa-solid fa-key mr-1"></i>Login with Claude Code
                    </button>

                    <div class="border-t border-[#2a2a2a] pt-3 space-y-3">
                      <p class="text-[10px] text-purple-400 font-semibold uppercase tracking-wider">Model</p>

                      <div class="space-y-1">
                        <label class="text-xs text-gray-400">Active Model</label>
                        <select id="edit-cc-model" class="w-full bg-[#111] border border-purple-900/40 rounded px-2 py-1.5 text-xs text-gray-200 focus:outline-none focus:border-purple-500">
                          ${modelOptions}
                        </select>
                        <p class="text-[10px] text-gray-600">CLI aliases resolve to the latest model automatically — no hardcoded IDs.</p>
                      </div>

                      <div class="flex items-center justify-between">
                        <div>
                          <span class="text-xs text-gray-300">Fast mode</span>
                          <p class="text-[10px] text-gray-600">Override to Haiku for speed</p>
                        </div>
                        <label class="relative inline-flex items-center cursor-pointer">
                          <input type="checkbox" id="edit-cc-fast-mode" class="sr-only peer" ${params.claude_code_fast_mode?'checked':''} onchange="
                            if(this.checked) document.getElementById('edit-cc-model').value='haiku';
                          ">
                          <div class="w-8 h-4 bg-gray-700 peer-checked:bg-purple-600 rounded-full transition-all after:content-[''] after:absolute after:top-0.5 after:left-0.5 after:bg-white after:rounded-full after:h-3 after:w-3 after:transition-all peer-checked:after:translate-x-4"></div>
                        </label>
                      </div>
                    </div>

                    <div class="border-t border-[#2a2a2a] pt-3 space-y-3">
                      <p class="text-[10px] text-purple-400 font-semibold uppercase tracking-wider">Reasoning</p>

                      <div class="space-y-1">
                        <label class="text-xs text-gray-400 flex items-center justify-between">
                          <span>Effort level</span>
                          <span class="text-[10px] text-gray-600">Controls thinking depth</span>
                        </label>
                        <select id="edit-cc-effort" class="w-full bg-[#111] border border-purple-900/40 rounded px-2 py-1.5 text-xs text-gray-200 focus:outline-none focus:border-purple-500">
                          <option value="none"   ${curEffort==='none'  ?'selected':''}>None  — no extended thinking</option>
                          <option value="low"    ${curEffort==='low'   ?'selected':''}>Low   — light reasoning</option>
                          <option value="medium" ${curEffort==='medium'?'selected':''}>Medium — balanced (default)</option>
                          <option value="high"   ${curEffort==='high'  ?'selected':''}>High  — deeper analysis</option>
                          <option value="max"    ${curEffort==='max'   ?'selected':''}>Max   — maximum depth</option>
                        </select>
                      </div>

                      <div class="flex items-center justify-between">
                        <div>
                          <span class="text-xs text-gray-300">Extended thinking</span>
                          <p class="text-[10px] text-gray-600">Shows reasoning process</p>
                        </div>
                        <label class="relative inline-flex items-center cursor-pointer">
                          <input type="checkbox" id="edit-cc-thinking" class="sr-only peer" ${curThink} onchange="
                            document.getElementById('edit-cc-budget-row').style.display = this.checked ? '' : 'none';
                          ">
                          <div class="w-8 h-4 bg-gray-700 peer-checked:bg-purple-600 rounded-full transition-all after:content-[''] after:absolute after:top-0.5 after:left-0.5 after:bg-white after:rounded-full after:h-3 after:w-3 after:transition-all peer-checked:after:translate-x-4"></div>
                        </label>
                      </div>

                      <div id="edit-cc-budget-row" class="space-y-1" style="display:${curThink?'':'none'}">
                        <label class="text-xs text-gray-400 flex items-center justify-between">
                          <span>Thinking budget</span>
                          <span id="cc-budget-val-edit" class="text-purple-300">${(curBudget/1000).toFixed(0)}k tokens</span>
                        </label>
                        <input type="range" id="edit-cc-thinking-budget" min="1000" max="32000" step="1000" value="${curBudget}" class="w-full"
                          oninput="document.getElementById('cc-budget-val-edit').textContent = Math.round(this.value/1000)+'k tokens'">
                      </div>
                    </div>

                    <div class="border-t border-[#2a2a2a] pt-3 space-y-2">
                      <p class="text-[10px] text-purple-400 font-semibold uppercase tracking-wider">Session</p>
                      <div class="space-y-1">
                        <label class="text-xs text-gray-400 flex items-center justify-between">
                          <span>Max turns</span>
                          <span id="cc-turns-val-edit" class="text-purple-300">${maxTurns}</span>
                        </label>
                        <input type="range" id="edit-cc-max-turns" min="5" max="50" step="5" value="${maxTurns}" class="w-full"
                          oninput="document.getElementById('cc-turns-val-edit').textContent = this.value">
                      </div>
                    </div>

                    <div class="flex items-center justify-between pt-1">
                      <button onclick="checkClaudeCodeStatus('edit')" class="text-xs text-gray-500 hover:text-gray-300 transition-all">
                        <i class="fa-solid fa-rotate-right mr-1"></i>Check auth status
                      </button>
                      <p class="text-[10px] text-gray-600">No API key required</p>
                    </div>
                  </div>`;

                // Hide API key section for claude_code agents
                const apiKeySection = document.getElementById('api-key-section-edit');
                if (apiKeySection) apiKeySection.style.display = 'none';

                setTimeout(() => checkClaudeCodeStatus('edit'), 50);
            } else {
                // SB-5.23 Wave 3a Task 2: capability-driven cognitive params.
                // Replaces generateCortexPanelHtml() string-match heuristic
                // with a route-driven mount that consumes
                // /api/engine-rebuild/agent-capabilities/{agent_id}.
                const params = agent.parameters || {};
                const seedValues = {
                    effort: params.reasoning_effort,
                    thinking_budget: params.thinking_budget,
                    extended_thinking_enabled: params.extended_thinking_enabled,
                    thinking_level: params.thinking_level,
                };
                loadAndMountCognitiveParams(cortexPanel, agent.id, seedValues)
                    .catch((err) => console.error('[CognitiveParams][edit] mount failed:', err));

                // S2c-ii: drive the form's temperature control from the SAME capability
                // descriptor (single source). wireTemperatureControl delegates off the stable
                // #edit-cortex-panel mount, so the live re-pin works even though the cognitive
                // ext-thinking checkbox mounts asynchronously above.
                fetch('/api/engine-rebuild/agent-capabilities/' + encodeURIComponent(agent.id))
                    .then(function (r) { return r.ok ? r.json() : null; })
                    .then(function (cap) {
                        if (!cap) return;
                        const p = agent.parameters || {};
                        if (window.TemperatureControl) {
                            window.TemperatureControl.updateTemperatureControl('edit', cap, p);
                            window.TemperatureControl.wireTemperatureControl('edit',
                                function () { return cap; },
                                function () { return (editingAgent && editingAgent.parameters) || p; });
                        }
                    }).catch(function () {});

                // Restore API key section visibility
                const apiKeySection = document.getElementById('api-key-section-edit');
                if (apiKeySection) apiKeySection.style.display = '';
            }
        }
    } catch (error) {
        if (typeof showToast === 'function') showToast('Error loading agent: ' + error.message, 'error');
    }
}

function hideEditAgentView() {
    document.getElementById('agent-list-view').style.display = 'block';
    document.getElementById('agent-edit-view').style.display = 'none';
    // Restore global Save/Close buttons
    const footer = document.getElementById('settings-modal-footer');
    if (footer) footer.style.display = 'flex';
    editingAgent = null;
    window.editingAgent = null;
}

async function saveEditAgent() {
    if (!editingAgent) return;
    // Capture the id while editingAgent is guaranteed non-null (the guard above). The
    // post-save hyperrelay:roster-updated dispatch runs AFTER hideEditAgentView() nulls
    // editingAgent (+ two awaits), so reading editingAgent.id there threw "editingAgent is
    // null" (the S1 settings->hub bridge bug, A2). Mirrors the hub's captured-local pattern
    // (js/ui/llm-controls-section.js).
    const savedAgentId = editingAgent.id;

    const name = document.getElementById('edit-agent-name').value.trim();
    const slug = document.getElementById('edit-agent-slug').value.trim().toLowerCase();
    const apiKey = document.getElementById('edit-agent-apikey').value.trim();

    if (!name) {
        if (typeof showToast === 'function') showToast('Please enter a screen name', 'warning');
        return;
    }

    // Validate slug format (lowercase alphanumeric only)
    if (slug && !/^[a-z0-9]+$/.test(slug)) {
        showToast('❌ Relay Tag must be lowercase letters and numbers only', 'error');
        return;
    }
    if (slug && slug.length < 2) {
        showToast('❌ Relay Tag must be at least 2 characters', 'error');
        return;
    }

    // Build update object
    const updates = { name };
    updates.identity_profile_id = window.getSelectedIdentityProfileId?.('edit') || 'shared-default';
    if (slug) {
        updates.slug = slug;  // Include slug in update
    }
    // claude_code agents never use API keys — skip
    if (apiKey && editingAgent.provider !== 'claude_code') {
        updates.api_key = apiKey;
    }

    // FIX (SB-5.23 Task 2 fix): restore form-read paths for the non-cognitive
    // surfaces that the new cognitive-params component does NOT subsume.
    // These reads MUST run BEFORE the cognitive-params merge so the cognitive
    // getter (which writes only reasoning_effort / thinking_budget /
    // extended_thinking_enabled / thinking_config) cannot accidentally
    // clobber the non-cognitive base. Each read is defensive: when the
    // input element is not rendered (some agents may not surface every
    // knob), the value falls back through the persisted record before
    // bottoming out on the historical literal default. This preserves
    // user edits when the input is present and avoids overwriting an
    // existing persisted value with a hardcoded default when it is not.
    const existingParams = (editingAgent.parameters && typeof editingAgent.parameters === 'object')
        ? editingAgent.parameters
        : {};
    const parameters = {};

    const tempEl = document.getElementById('edit-temperature');
    if (tempEl && tempEl.value !== undefined && tempEl.value !== null && tempEl.value !== '') {
        const t = parseFloat(tempEl.value);
        parameters.temperature = isNaN(t) ? (existingParams.temperature ?? 1.0) : t;
    } else {
        parameters.temperature = existingParams.temperature ?? 1.0;
    }

    const maxTokensEl = document.getElementById('edit-max-tokens');
    if (maxTokensEl && maxTokensEl.value !== undefined && maxTokensEl.value !== null && maxTokensEl.value !== '') {
        const mt = parseInt(maxTokensEl.value, 10);
        parameters.max_tokens = isNaN(mt) ? (existingParams.max_tokens ?? 65536) : mt;
    } else {
        parameters.max_tokens = existingParams.max_tokens ?? 65536;
    }

    // Phase 2.1 TTS (OpenAI / GPT-5 family). Only persist when the form
    // surfaces these knobs; otherwise leave them out of `parameters` so the
    // preservation loop below carries forward any persisted value untouched.
    const vocalEnabledEl = document.getElementById('edit-vocal-enabled');
    if (vocalEnabledEl) {
        parameters.vocal_enabled = !!vocalEnabledEl.checked;
        if (parameters.vocal_enabled) {
            const vocalVoiceEl = document.getElementById('edit-vocal-voice');
            if (vocalVoiceEl && vocalVoiceEl.value) {
                parameters.vocal_voice = vocalVoiceEl.value;
            }
        }
    }

    // B5-iii-b1: the Google image-model affordance is RETIRED (a never-wired legacy
    // stub; #edit-google-image-model was never rendered). Any value already stored
    // on an agent survives via the preservation loop below; server-side tolerance
    // is untouched. Real image generation arrives with the Multimodal Pack (W6).

    // SB-5.23 Wave 3a Task 2: cognitive parameters now flow through the
    // capability-driven component (#edit-cortex-panel) for non-claude_code
    // agents. claude_code retains the legacy save flow below. The cognitive
    // getter only writes the cognitive keyset (reasoning_effort,
    // thinking_budget, extended_thinking_enabled, thinking_config), which
    // is disjoint from the non-cognitive base set populated above, so the
    // merge is safe.
    const cortexPanelEl = document.getElementById('edit-cortex-panel');
    const cogValues = (editingAgent.provider !== 'claude_code' && cortexPanelEl)
        ? getCognitiveParamsValues(cortexPanelEl)
        : {};
    if (cogValues.effort) {
        parameters.reasoning_effort = cogValues.effort;
    }
    if (cogValues.thinking_budget != null) {
        parameters.thinking_budget = cogValues.thinking_budget;
    }
    if (cogValues.extended_thinking_enabled !== undefined) {
        parameters.extended_thinking_enabled = cogValues.extended_thinking_enabled;
    }
    if (cogValues.thinking_level) {
        parameters.thinking_level = cogValues.thinking_level;
    }
    // Preserve any legacy values the form does not surface and the new
    // component does not expose. Anything already populated above (the
    // restored non-cognitive form-reads, plus cognitive merge) is left
    // alone; only previously-persisted keys absent from the current write
    // set are carried forward.
    for (const [k, v] of Object.entries(existingParams)) {
        if (parameters[k] === undefined) {
            parameters[k] = v;
        }
    }

    // Claude Code SDK parameters
    if (editingAgent.provider === 'claude_code') {
        const maxTurnsEl = document.getElementById('edit-cc-max-turns');
        if (maxTurnsEl) parameters.claude_code_max_turns = parseInt(maxTurnsEl.value, 10);

        const modelEl  = document.getElementById('edit-cc-model');
        if (modelEl) parameters.claude_code_model = modelEl.value;

        const effortEl = document.getElementById('edit-cc-effort');
        if (effortEl) {
            const v = effortEl.value;
            parameters.claude_code_effort = (v === 'none') ? null : v;
        }

        const thinkEl  = document.getElementById('edit-cc-thinking');
        if (thinkEl) {
            parameters.claude_code_thinking = thinkEl.checked;
            if (thinkEl.checked) {
                const budgetEl = document.getElementById('edit-cc-thinking-budget');
                if (budgetEl) parameters.claude_code_thinking_budget = parseInt(budgetEl.value, 10);
            }
        }

        const fastEl = document.getElementById('edit-cc-fast-mode');
        if (fastEl) parameters.claude_code_fast_mode = fastEl.checked;
    }

    // Phase 15: Preserve role_selection_mode from existing parameters
    // (set by the Personality Role dropdown, not the edit form)
    const existingRSM = editingAgent.parameters?.role_selection_mode;
    if (existingRSM) {
        parameters.role_selection_mode = existingRSM;
    }

    updates.parameters = parameters;

    // SB-5.23 Wave 3a Task 3: removed the legacy Phase 32 debug-logging block.
    // The cognitive surface is now owned by js/components/cognitive-params.js
    // (mounted via loadAndMountCognitiveParams above). cap-parity (2026-05-29)
    // converged the Gemini thinking save path onto `thinking_level`: the
    // forwarder above now writes parameters.thinking_level and the seed reads
    // params.thinking_level, so the per-model Thinking level persists end-to-end.
    // The component manages its own state and exposes getCognitiveParamsValues
    // for callers that need to inspect the live values without console scraping.

    try {
        const response = await fetch('/api/agents/manage', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                action: 'update',
                agent_id: savedAgentId,
                agent: updates
            })
        });

        // settingslift S4: a saved key chosen from the dropdown is copied on the server.
        const keyFromAgent = editingAgent && editingAgent.provider !== 'claude_code'
            ? (window.sharedKeySource?.('edit-agent-apikey') || '') : '';
        if (response.ok && keyFromAgent) {
            const why = await window.shareKeyFromAgent(savedAgentId, keyFromAgent);
            if (why) {
                showToast(`❌ ${why}`, 'error');
                return;
            }
        }
        if (response.ok) {
            showToast(`✅ ${name} updated successfully!`, 'success');
            hideEditAgentView();
            await renderSettingsUI(); // Refresh the list
            await loadAgentsAndRoles(); // Refresh dropdowns
            // Sprint 12.7 S1 (settings->hub): notify the Mode Control Hub (and any
            // roster view) that this agent changed, so the hub repaints from roster
            // when both surfaces are open. The 'settings' source tag lets the
            // settings-modal listener skip its own echo (it already re-rendered above).
            document.dispatchEvent(new CustomEvent('hyperrelay:roster-updated',
                { detail: { agentId: savedAgentId, source: 'settings' } }));
        } else {
            const errorData = await response.json();
            const errorMsg = errorData.error || 'Unknown error';
            if (typeof showToast === 'function') showToast(`❌ ${errorMsg}`, 'error');
            console.error('[Agent Manager] Update failed:', errorMsg);
        }
    } catch (error) {
        if (typeof showToast === 'function') showToast('Error: ' + error.message, 'error');
    }
}

// S2c-ii dual-sync (Option A, LA 2026-05-30): when the roster changes (e.g. a hub temp /
// ext-thinking toggle), TARGETED-refresh the open edit panel's temperature control from fresh
// canonical state -- NOT a re-mount (a re-mount would wipe in-progress edits). Caller-side: we
// re-read the agent + descriptor and call the shared updater. Skip our own echo (source 'settings').
document.addEventListener('hyperrelay:roster-updated', function (ev) {
    if (ev && ev.detail && ev.detail.source === 'settings') return;     // our own echo
    if (!editingAgent) return;                                          // edit view not open
    if (!window.TemperatureControl) return; // nothing to refresh
    var id = editingAgent.id;
    fetch('/api/agents').then(function (r) { return r.ok ? r.json() : null; }).then(function (data) {
        var agents = (data && (data.agents || data)) || [];
        var fresh = null;
        for (var i = 0; i < agents.length; i++) { if (agents[i].id === id) { fresh = agents[i]; break; } }
        if (!fresh) return;
        fetch('/api/engine-rebuild/agent-capabilities/' + encodeURIComponent(id))
            .then(function (r) { return r.ok ? r.json() : null; })
            .then(function (cap) {
                if (cap && window.TemperatureControl) window.TemperatureControl.updateTemperatureControl('edit', cap, fresh.parameters || {});
                // also refresh the ext-thinking checkbox display (the CQ "stale checkbox"), by id, no re-mount.
                // The edit view mounts cognitive-params into #edit-cortex-panel (NOT #cognitive-params-edit).
                var ext = document.querySelector('#edit-cortex-panel [data-cog-extended-thinking]');
                if (ext) ext.checked = !!(fresh.parameters && fresh.parameters.extended_thinking_enabled);
            }).catch(function () {});
    }).catch(function () {});
});

// ================================================================
// WINDOW EXPOSURE
// ================================================================
window.renderEditAgentView = renderEditAgentView;
window.showEditAgentView = showEditAgentView;
window.hideEditAgentView = hideEditAgentView;
window.saveEditAgent = saveEditAgent;

// ================================================================
// EXPORTS
// ================================================================
export {
    renderEditAgentView,
    showEditAgentView,
    hideEditAgentView,
    saveEditAgent,
};
