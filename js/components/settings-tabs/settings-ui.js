// js/components/settings-tabs/settings-ui.js
// T6.3d: renderSettingsUI + renderAgentList + agent list actions + API key management
// Extracted from index.html (Settings UI block)
import './tool-ceiling.js';  // window._loadToolCeiling / _saveToolCeiling

async function renderSettingsUI() {
    try {
        // Include disabled agents in settings view so user can re-enable them
        const response = await fetch('/api/agents?include_disabled=true');
        if (!response.ok) {
            document.getElementById('settings-content').innerHTML = '<p class="text-red-400">Failed to load agents</p>';
            return;
        }
        const data = await response.json();
        _cachedAgents = data.agents || [];
        window.setIdentityProfileOptions?.(data.identity_profiles || []);

        // PF-3: the desktop shell owns nav. This function still fills the roster
        // surface and keeps #settings-tab-content for deep-link tests that extract
        // renderActiveSettingsTab from bootstrap.js.
        const host = document.getElementById('settings-content');
        if (host && !host.querySelector('.hr-settings-panel')) {
            if (!document.getElementById('settings-tab-content')) {
                host.innerHTML = '<div id="settings-tab-content"></div>';
            }
        }
        if (typeof renderActiveSettingsTab === 'function') {
            renderActiveSettingsTab();
        }
    } catch (error) {
        document.getElementById('settings-content').innerHTML = '<p class="text-red-400">Error: ' + error.message + '</p>';
    }
}

// persona-c2b fix1: the role options after the Auto / Summarizer sentinels -- No role, then the
// catalogue (GET /api/roles `library`, the same list as Settings > Roles), and a pick in no list
// kept as "<id> (not found)", never shown as another role. Names come from files (a cloned
// project's too), so every value is escaped. llm-controls-section.js builds the same list.
function roleListOptions(roles, current) {
    const esc = v => String(v == null ? '' : v).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    const opt = (v, t, on) => `<option value="${esc(v)}"${on ? ' selected' : ''}>${esc(t)}</option>`;
    const cur = current === 'raw_mode' ? 'default' : current;
    let out = opt('default', 'No role', cur === 'default');
    roles.forEach(role => { out += opt(role.id, role.name || role.id, role.id === cur); });
    if (cur && cur !== 'default' && !roles.some(role => role.id === cur)) out += opt(cur, cur + ' (not found)', true);
    return out;
}

// TODO: EXTRACT -- renderAgentList exceeds the ~120-line sec-9 limit (pre-existing); decompose into card/section builders before the next feature lands here.
async function renderAgentList(agents) {
    // Load roles first
    try {
        const rolesRes = await fetch('/api/roles');
        if (rolesRes.ok) {
            const data = await rolesRes.json();
            availableRoles = Array.isArray(data.library) ? data.library : [];   // persona-c2b fix1: the catalogue
        }
    } catch (error) {
        console.error('Failed to load roles:', error);
    }

    let html = '<div id=\"agent-list-view\" class=\"space-y-4\">';

    // Phase 6: Prompt Version A/B Testing (server-persisted)
    html += `
        <div class="bg-purple-900/20 border border-purple-600/30 rounded-lg p-3 mb-4">
            <div class="flex items-center justify-between gap-3">
                <div>
                    <div class="text-sm font-semibold text-purple-200 flex items-center">
                        <i class="fa-solid fa-flask mr-2"></i> Prompt Version
                        <span class="ml-2 text-[10px] bg-purple-600/40 text-purple-100 px-2 py-0.5 rounded-full">A/B TEST</span>
                    </div>
                    <div class="text-xs text-gray-400 mt-1">Select system prompt build mode. Persisted in config.</div>
                </div>
                <select id="prompt-version-select" onchange="setPromptVersion(this.value)" class="bg-[#1e1e1e] border border-purple-600/50 rounded px-3 py-2 text-sm text-purple-200 focus:outline-none focus:border-purple-500 transition-all cursor-pointer">
                    <option value="v1">Legacy (v1)</option>
                    <option value="v1_slim">Slim (v1_slim)</option>
                    <option value="v2">Compiled (v2)</option>
                </select>
            </div>
        </div>
    `;

    html += '<h3 class=\"text-lg font-bold text-white mb-4 flex items-center\"><i class=\"fa-solid fa-robot mr-2 text-purple-400\"></i>AI Models</h3>';

    // Render each agent as a glassmorphism card
    agents.forEach(agent => {
        const iconClass = agent.icon || 'fa-robot';
        const colorClass = agent.color || 'text-gray-400';
        const agentRoleId = agent.role_id || 'default';
        const identityProfileLabel = window.getIdentityProfileLabel?.(agent.identity_profile_id) || agent.identity_profile_id || 'Shared Default';
        const isEnabled = agent.enabled !== false; // Default to enabled
        const disabledClass = isEnabled ? '' : 'opacity-50';
        const disabledBorder = isEnabled ? 'border-slate-600/50 hover:border-purple-500/50' : 'border-red-600/30';
        const isSummarizer = agent.is_summarizer === true;

        // Phase 15: Check if agent has dynamic role selection enabled
        const isAutoRole = !isSummarizer && agent.parameters?.role_selection_mode === 'auto';

        // Build role dropdown options (Summarizer is a functional designation, not a personality)
        let roleOptions = `<option value="__auto__" ${isAutoRole ? 'selected' : ''}>🎭 Auto (Dynamic)</option>`;
        roleOptions += `<option value="__summarizer__" ${isSummarizer ? 'selected' : ''}>📝 Summarizer</option>`;
        roleOptions += roleListOptions(availableRoles, (isAutoRole || isSummarizer) ? null : agentRoleId);

        html += `
            <div class="bg-slate-700/50 backdrop-blur-md rounded-xl p-4 border ${disabledBorder} shadow-lg transition-all ${disabledClass}">
                <div class="flex items-center justify-between mb-3">
                    <div class="flex items-center space-x-3">
                        <i class="fa-solid ${iconClass} ${colorClass} text-xl"></i>
                        <span class="${colorClass} font-bold text-lg">${agent.name}</span>
                        ${isSummarizer ? '<span class="text-[10px] bg-teal-600/50 text-teal-200 px-2 py-0.5 rounded-full ml-2">SUMMARIZER</span>' : ''}
                        ${!isEnabled ? '<span class="text-[10px] bg-red-600/50 text-red-200 px-2 py-0.5 rounded-full ml-2">DISABLED</span>' : ''}
                        <span data-model-retired-badge="${agent.id}" class="hidden text-[10px] bg-amber-600/40 text-amber-200 px-2 py-0.5 rounded-full ml-2 cursor-pointer" title="This model isn't in the provider's current listing. Absence is a signal, not proof — it still sends fine. Pick a replacement from the Model selector below."><i class="fa-solid fa-triangle-exclamation mr-0.5"></i>possibly retired</span>
                    </div>
                    <div class="flex items-center space-x-2">
                        <!-- Enable/Disable Toggle -->
                        <label class="relative inline-flex items-center cursor-pointer" title="${isEnabled ? 'Disable agent (hide from roster)' : 'Enable agent'}">
                            <input type="checkbox" ${isEnabled ? 'checked' : ''} onchange="toggleAgentEnabled('${agent.id}', this.checked)" class="sr-only peer">
                            <div class="w-9 h-5 bg-gray-600 peer-focus:outline-none peer-focus:ring-2 peer-focus:ring-green-500 rounded-full peer peer-checked:after:translate-x-full peer-checked:after:border-white after:content-[''] after:absolute after:top-[2px] after:left-[2px] after:bg-white after:border-gray-300 after:border after:rounded-full after:h-4 after:w-4 after:transition-all peer-checked:bg-green-600"></div>
                        </label>
                        <button id="edit-agent-${agent.id}" onclick="showEditAgentView('${agent.id}')" class="text-blue-400 hover:text-blue-300 px-2 py-1 rounded hover:bg-blue-900/20 transition-all" title="Edit Model">
                            <i class="fa-solid fa-pen-to-square"></i>
                        </button>
                        <button id="delete-agent-${agent.id}" onclick="deleteAgent('${agent.id}')" class="text-red-400 hover:text-red-300 px-2 py-1 rounded hover:bg-red-900/20 transition-all" title="Delete Model">
                            <i class="fa-solid fa-trash"></i>
                        </button>
                    </div>
                </div>
                <div class="space-y-2">
                    <div class="text-xs text-gray-400">
                        <div><span class="font-semibold">Provider:</span> ${agent.provider}</div>
                        <div><span class="font-semibold">API Key:</span> <code class="bg-black/30 px-1 py-0.5 rounded">${agent.api_key || 'Not set'}</code></div>
                        <div><span class="font-semibold">Identity Profile:</span> ${identityProfileLabel}</div>
                    </div>
                    <div class="pt-2 border-t border-slate-600">
                        <label class="text-xs font-semibold text-blue-400 flex items-center mb-1">
                            <i class="fa-solid fa-robot mr-1"></i> Model
                        </label>
                        <select onchange="updateAgentModel('${agent.id}', this.value)"
                                data-agent-model-select="${agent.id}"
                                class="w-full bg-[#1e1e1e] border border-blue-600/50 rounded-lg px-3 py-2 text-sm text-blue-300 focus:outline-none focus:border-blue-500 transition-all">
                            <option value="${agent.model}" selected>${agent.model}</option>
                        </select>
                    </div>
                    <div class="pt-2 border-t border-slate-600">
                        <label class="text-xs font-semibold text-amber-400 flex items-center mb-1">
                            <i class="fa-solid fa-masks-theater mr-1"></i> Personality Role
                        </label>
                        <select onchange="updateAgentRole('${agent.id}', this.value)" 
                                class="w-full bg-[#1e1e1e] border border-amber-600/50 rounded-lg px-3 py-2 text-sm text-amber-300 focus:outline-none focus:border-amber-500 transition-all">
                            ${roleOptions}
                        </select>
                    </div>
                </div>
            </div>
        `;
    });
    // Add New Model Button (Large, prominent)
    html += `
        <button onclick="showAddAgentView()" class="w-full bg-gradient-to-r from-purple-600 to-purple-500 hover:from-purple-500 hover:to-purple-400 text-white font-bold py-4 rounded-xl transition-all shadow-lg hover:shadow-purple-500/50 flex items-center justify-center space-x-2 text-lg">
            <i class="fa-solid fa-plus-circle"></i>
            <span>Add Another AI Model</span>
        </button>
    `;

    // API Key Management Section
    html += `
        <div class="mt-8 border-t border-slate-700 pt-6">
            <h3 class="text-lg font-bold text-white mb-2 flex items-center">
                <i class="fa-solid fa-key mr-2 text-amber-400"></i> API Keys
            </h3>
            <p class="text-xs text-gray-500 mb-3">Manage API keys shared across configured models. Deleting a key removes it from every model that uses it.</p>
            <div id="api-key-management-list" class="space-y-2">
                <div class="flex items-center justify-center py-3 text-gray-500 text-sm"><i class="fa-solid fa-spinner fa-spin mr-2"></i>Loading keys...</div>
            </div>
        </div>
    `;

    // Phase 33.3: Audio Notification Toggle
    const audioEnabled = localStorage.getItem('audioNotificationsEnabled') !== 'false';

    html += `
        <div class="mt-8 border-t border-slate-700 pt-6">
            <h3 class="text-lg font-bold text-white mb-2 flex items-center">
                <i class="fa-solid fa-wand-magic-sparkles mr-2 text-purple-400"></i> Tools
            </h3>
            <div class="space-y-3">
                <div class="flex items-center justify-between bg-black/20 border border-slate-700 rounded-lg p-3">
                    <div>
                        <div class="text-sm font-semibold text-gray-200">Enable Terminal Tool</div>
                        <div class="text-xs text-gray-500">Expose <code class="bg-black/30 px-1 py-0.5 rounded">run_terminal</code> to agents. Keep OFF unless needed.</div>
                    </div>
                    <input type="checkbox" id="tools-terminal-enabled" class="w-4 h-4">
                </div>
            </div>
        </div>

        <div class="mt-8 border-t border-slate-700 pt-6">
            <h3 class="text-lg font-bold text-white mb-2 flex items-center">
                <i class="fa-solid fa-volume-high mr-2 text-blue-400"></i> Audio Notifications
            </h3>
            <div class="flex items-center space-x-3 mb-4">
                <label class="relative inline-flex items-center cursor-pointer">
                    <input type="checkbox" id="audio-toggle" class="sr-only peer" ${audioEnabled ? 'checked' : ''} onchange="toggleAudioNotifications(this.checked)">
                    <div class="w-11 h-6 bg-gray-600 peer-focus:outline-none peer-focus:ring-2 peer-focus:ring-blue-500 rounded-full peer peer-checked:after:translate-x-full peer-checked:after:border-white after:content-[''] after:absolute after:top-[2px] after:left-[2px] after:bg-white after:border-gray-300 after:border after:rounded-full after:h-5 after:w-5 after:transition-all peer-checked:bg-blue-600"></div>
                </label>
                <div class="flex-1">
                    <span class="text-sm font-semibold text-gray-200">Sound on AI Response</span>
                    <p class="text-xs text-gray-400">Play a pleasant chime when AI finishes responding</p>
                </div>
                <button onclick="playNotificationSound()" class="text-xs bg-blue-600 hover:bg-blue-500 text-white px-3 py-1 rounded transition-all" title="Test sound">
                    <i class="fa-solid fa-play"></i> Test
                </button>
            </div>
        </div>
    `;

    // S2.5-b Slice A: Web Search delegate (substitute for web-incapable models)
    html += `
        <div class="mt-8 border-t border-slate-700 pt-6">
            <h3 class="text-lg font-bold text-white mb-2 flex items-center">
                <i class="fa-solid fa-magnifying-glass mr-2 text-cyan-400"></i> Web Search
            </h3>
            <p class="text-xs text-gray-500 mb-3">Web-incapable models (e.g. DeepSeek) can run web searches through a chosen web-capable agent. The delegate runs the search; the active model re-synthesizes the results. Off by default; capable models always search directly.</p>
            <label for="web-search-delegate-select" class="text-sm font-semibold text-gray-300 block mb-2">Search delegate for incapable models</label>
            <select id="web-search-delegate-select" class="w-full bg-[#1e1e1e] border border-[#3f3f46] rounded px-4 py-3 text-gray-300 focus:outline-none focus:border-purple-500"></select>
        </div>
    `;

    // ADR-057 / e2-s1 T5: the guardrail-overseer controls MOVED to Settings ->
    // Security, which is now the one home for every safety control. What stays here
    // is a one-line pointer, not a second copy of the widget: two live mounts of the
    // same control would be a real defect (each paints from its own fetch, so the
    // pair can disagree about the state of a safety setting on screen at once).
    html += `
        <div class="mt-8 border-t border-slate-700 pt-6">
            <h3 class="text-lg font-bold text-white mb-2 flex items-center">
                <i class="fa-solid fa-user-shield mr-2 text-emerald-400"></i> Guardrail Overseer
            </h3>
            <p class="text-xs text-gray-500 mb-3" data-a3-relocation-pointer>These controls now live in the <button type="button" class="text-purple-300 underline hover:text-purple-200" onclick="switchSettingsTab('security')">Security</button> tab, alongside the rest of your safety settings.</p>
        </div>
    `;

    // Tool Ceiling Section
    html += `
        <div class="mt-8 border-t border-slate-700 pt-6">
            <h3 class="text-lg font-bold text-white mb-2 flex items-center">
                <i class="fa-solid fa-shield-halved mr-2 text-orange-400"></i> Tool Dispatch Ceiling
            </h3>
            <p class="text-xs text-gray-500 mb-3">Limit the number of tool calls the AI can make per message. Prevents runaway tool sequences. Disable for unlimited tool use.</p>
            <div class="flex items-center justify-between bg-black/20 border border-slate-700 rounded-lg p-3 mb-3">
                <div>
                    <div class="text-sm font-semibold text-gray-200">Enable Tool Ceiling</div>
                    <div class="text-xs text-gray-500">When OFF, the AI can use unlimited tools per message.</div>
                </div>
                <input type="checkbox" id="tool-ceiling-enabled" class="w-4 h-4" onchange="window._saveToolCeiling()">
            </div>
            <div id="tool-ceiling-slider-wrap" class="flex items-center gap-3 bg-black/20 border border-slate-700 rounded-lg p-3" style="display:none">
                <label class="text-sm text-gray-300 whitespace-nowrap">Max tools:</label>
                <input type="range" id="tool-ceiling-value" min="10" max="200" step="5" value="50" class="flex-1" oninput="document.getElementById('tool-ceiling-display').textContent=this.value" onchange="window._saveToolCeiling()">
                <span id="tool-ceiling-display" class="text-sm font-mono text-gray-200 w-8 text-right">50</span>
            </div>
        </div>
    `;

    // Timeouts. Every ceiling that can cut work off, adjustable or removable.
    html += `
        <div class="mt-8 border-t border-slate-700 pt-6">
            <h3 class="text-lg font-bold text-white mb-2 flex items-center">
                <i class="fa-solid fa-hourglass-half mr-2 text-sky-400"></i> Timeouts
            </h3>
            <p class="text-xs text-gray-500 mb-3">How long each kind of work is allowed to take before HyperRelay stops it. Raise a limit if real work is being cut off partway, or remove it entirely. Your values persist across restarts. Timeouts not listed here are short internal checks for whether a service is reachable; raising those would only make failures slower to report.</p>
            <div id="tool-timeouts-mount"></div>
        </div>
    `;

    // Storage & Cleanup Section
    html += `
        <div class="mt-8 border-t border-slate-700 pt-6">
            <h3 class="text-lg font-bold text-white mb-2 flex items-center">
                <i class="fa fa-broom mr-2 text-amber-400"></i> Storage & Cleanup
            </h3>
            <p class="text-sm text-gray-400 mb-4">Scan for stale storage: orphaned checkpoints from deleted chats, and old per-chat revert backups (copies of messages you previously reverted away) beyond the retention window.</p>
            
            <div id="cleanup-stats" class="mb-3 text-sm text-yellow-400 hidden"></div>
            <div id="sidecar-stats" class="mb-3 text-sm text-yellow-400 hidden"></div>
            
            <div class="flex flex-wrap gap-3">
                <button onclick="scanForCleanup()" class="bg-slate-700 hover:bg-slate-600 text-white px-4 py-2 rounded-lg transition-all">
                    <i class="fa fa-search"></i> Scan for Orphans
                </button>
                <button id="btn-exec-cleanup" onclick="executeCleanup()" class="bg-red-600 hover:bg-red-500 text-white px-4 py-2 rounded-lg transition-all hidden">
                    <i class="fa fa-trash"></i> Delete Orphans
                </button>
                <button id="btn-exec-sidecar-cleanup" onclick="executeSidecarCleanup()" class="bg-red-600 hover:bg-red-500 text-white px-4 py-2 rounded-lg transition-all hidden">
                    <i class="fa fa-trash"></i> Delete Old Revert Backups
                </button>
            </div>
        </div>
    `;

    html += '</div>';

    // Hidden Add Agent View
    html += renderAddAgentView();

    // Hidden Edit Agent View
    html += renderEditAgentView();

    // Phase 16: Target sub-container instead of root settings-content
    const tabContent = document.getElementById('settings-tab-content');
    if (tabContent) {
        tabContent.innerHTML = html;
    } else {
        document.getElementById('settings-content').innerHTML = html;
    }

    // Phase 5: Set prompt version dropdown to current value
    const promptVersionEl = document.getElementById('prompt-version-select');
    if (promptVersionEl) promptVersionEl.value = promptVersion;

    // Load tool ceiling state from config
    if (typeof window._loadToolCeiling === 'function') window._loadToolCeiling();

    const terminalEnabledEl = document.getElementById('tools-terminal-enabled');
    if (terminalEnabledEl) terminalEnabledEl.checked = !!(aiConfig && aiConfig.tools && aiConfig.tools.terminal_enabled);

    // S2.5-b Slice A: populate the web-search delegate dropdown. Fire-and-forget
    // async (Off + capable agents appear once the GET resolves). Re-runs on every
    // renderSettingsUI (roster updates) -> fresh select element, one change-listener
    // bound per render (the old element + listener are discarded with the old DOM).
    if (window.WebSearchDelegateSettings) {
        const _wsdSel = document.getElementById('web-search-delegate-select');
        if (_wsdSel) new window.WebSearchDelegateSettings().render(_wsdSel);
    }

    // ADR-057: mount the thin A3 guardrail-overseer settings widget (enable toggle +
    // reviewer picker + honest reviewed/unreviewed status). Fire-and-forget async.
    if (window.ToolTimeoutSettings) {
        const _toMount = document.getElementById('tool-timeouts-mount');
        if (_toMount) new window.ToolTimeoutSettings().render(_toMount);
    }

    // e2-s1 T5: the A3 widget's mount moved to the Security tab, which owns its own
    // mount call. Nothing to do here -- and deliberately nothing left behind: a
    // getElementById that can no longer match is dead code that reads as live wiring.

    // B5-iii-b1: populate each agent card's DURABLE model switcher from the shared
    // model-pick-source (live -> catalog -> current), current model selected.
    // Fire-and-forget; the seed <option> shows the current model until the list lands.
    _populateAgentCardModelSelects(agents);
}

// B5-iii-b1: fill each agent card's model <select> from the SAME resolution the
// in-chat dropdown uses (ModelPickSource.resolveModels) so both tiers agree; the
// current model is always present + pre-selected; on failure the seed <option> survives.
async function _populateAgentCardModelSelects(agents) {
    if (!window.ModelPickSource) return;
    const byId = {};
    (agents || []).forEach(function (a) { byId[a.id] = a; });
    document.querySelectorAll('[data-agent-model-select]').forEach(async function (sel) {
        const agent = byId[sel.getAttribute('data-agent-model-select')];
        if (!agent) return;
        try {
            const resolved = await window.ModelPickSource.resolveModels(agent);
            sel.innerHTML = '';
            window.ModelPickSource.appendModelOptions(sel, resolved.models);
            const has = Array.from(sel.options).some(function (o) { return o.value === agent.model; });
            if (has) sel.value = agent.model;
            // Sec-15: reveal the possibly-retired badge when the refresh flagged the
            // current model absent; one-click re-pick focuses this switcher. WARN,
            // never swap -- the badge only signals, it never auto-changes the model.
            const badge = document.querySelector('[data-model-retired-badge="' + agent.id + '"]');
            window.ModelPickSource.toggleRetiredBadge(badge, resolved.possiblyRetired);
            if (badge && resolved.possiblyRetired) badge.onclick = function () { sel.focus(); };
        } catch (e) { /* keep the seed option showing the current model */ }
    });
}

// B5-iii-b1: the settings card model switcher writes the DURABLE default_model
// (the roster `model` field, spec Sec 8) via the SAME agent-update route
// agent-edit.js uses. It NEVER touches the per-(chat, agent) override map -- that
// is the in-chat dropdown's independent tier. Mirrors updateAgentRole's guard + emit.
async function updateAgentModel(agentId, model) {
    if (!agentId || !model) return;
    if (isSending || isWaitingForAI) {
        showToast('⚠️ Cannot change the model while a response is streaming', 'warning');
        await renderSettingsUI();  // reset the select to its persisted value
        return;
    }
    try {
        const response = await fetch('/api/agents/manage', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ action: 'update', agent_id: agentId, agent: { model: model } })
        });
        if (response.ok) {
            // Refresh the global roster cache so the in-chat dropdown's "Default:"
            // reflects the new durable model; notify other surfaces (e.g. an open hub).
            document.dispatchEvent(new CustomEvent('hyperrelay:roster-updated',
                { detail: { agentId: agentId, source: 'settings' } }));
            await loadAgentsAndRoles();
            showToast('🤖 Default model updated', 'success');
        } else {
            const data = await response.json().catch(() => ({}));
            if (typeof showToast === 'function') showToast('Failed to update model: ' + (data.error || data.message || 'Unknown error'), 'error');
        }
    } catch (error) {
        if (typeof showToast === 'function') showToast('Error: ' + error.message, 'error');
    }
}

async function updateAgentRole(agentId, roleId) {
    // Block role changes during active streaming to prevent race conditions
    if (isSending || isWaitingForAI) {
        showToast('⚠️ Cannot change roles while a response is streaming', 'warning');
        // Reset the dropdown to its previous value
        await renderSettingsUI();
        return;
    }
    try {
        // If assigning summarizer and this agent is currently active in chat, auto-deselect it
        if (roleId === '__summarizer__' && activeAgentId === agentId) {
            // Find another agent to switch to
            const otherAgent = (_cachedAgents || []).find(a => a.id !== agentId && !a.is_summarizer && a.enabled !== false);
            if (otherAgent) {
                await setActiveAgent(otherAgent.id);
                showToast(`🔄 Switched active chat agent to ${otherAgent.name} — summarizer cannot be used for chat`, 'info');
            }
        }

        const response = await fetch('/api/agents/manage', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ action: 'update_role', agent_id: agentId, role_id: roleId, origin: 'ide' })
        });

        if (response.ok) {
            // S2b dual-sync (§4.7.5 card->hub fix): notify other surfaces (e.g. an open
            // Mode Control Hub) to repaint from canonical roster. source:'settings' so the
            // hub repaints while the settings-modal listener skips its own echo. Mirrors the
            // agent-edit.js emit-on-save; updateAgentRole previously emitted nothing, so a
            // Settings agent-card role switch left an open hub stale. Placed at the top of
            // the success block so it also covers the __summarizer__ early-return path.
            document.dispatchEvent(new CustomEvent('hyperrelay:roster-updated',
                { detail: { agentId: agentId, source: 'settings' } }));
            if (roleId === '__auto__') {
                showToast('🎭 Dynamic Role Selection enabled — role adapts per request', 'success');
            } else if (roleId === '__summarizer__') {
                showToast('📝 Summarizer assigned — this model is now dedicated to checkpoint summaries and cannot be used for chat', 'success');
                // Refresh the full agent list so badges update across all cards
                await renderSettingsUI();
                await loadAgentsAndRoles();
                return;
            } else {
                showToast('🎭 Role updated', 'success');
            }
        } else {
            if (typeof showToast === 'function') showToast('Failed to update role', 'error');
        }
    } catch (error) {
        if (typeof showToast === 'function') showToast('Error: ' + error.message, 'error');
    }
}

// Toggle agent enabled/disabled status
async function toggleAgentEnabled(agentId, enabled) {
    try {
        const response = await fetch('/api/agents/manage', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ action: 'update', agent_id: agentId, agent: { enabled: enabled } })
        });

        if (response.ok) {
            const status = enabled ? '✅ Agent enabled' : '🚫 Agent disabled (hidden from roster)';
            showToast(status, enabled ? 'success' : 'info');
            await renderSettingsUI(); // Refresh the list with new state
            await loadAgentsAndRoles(); // Refresh target selector (will exclude disabled)
        } else {
            const data = await response.json();
            if (typeof showToast === 'function') showToast('Failed to update agent: ' + (data.message || 'Unknown error'), 'error');
        }
    } catch (error) {
        if (typeof showToast === 'function') showToast('Error: ' + error.message, 'error');
    }
}

// ========== API KEY MANAGEMENT ==========

function loadApiKeyManagement() {
    const container = document.getElementById('api-key-management-list');
    if (!container) return;

    // Build key groups from _cachedAgents (already loaded by renderSettingsUI)
    const keyMap = {};
    (_cachedAgents || []).forEach(agent => {
        const redacted = agent.api_key;
        if (!redacted || redacted === 'Not set') return;
        if (!keyMap[redacted]) {
            keyMap[redacted] = { provider: agent.provider || 'unknown', agents: [] };
        }
        keyMap[redacted].agents.push({ name: agent.name, model: agent.model, id: agent.id });
    });

    const keys = Object.entries(keyMap);
    if (keys.length === 0) {
        container.innerHTML = '<div class="text-gray-500 text-sm text-center py-3">No API keys configured yet.</div>';
        return;
    }

    const providerColors = {
        google: 'bg-blue-600/30 text-blue-300',
        openai: 'bg-green-600/30 text-green-300',
        anthropic: 'bg-orange-600/30 text-orange-300',
        deepseek: 'bg-cyan-600/30 text-cyan-300',
        xai: 'bg-purple-600/30 text-purple-300',
        unknown: 'bg-gray-600/30 text-gray-300',
    };

    let html = '';
    keys.forEach(([redactedKey, info]) => {
        const colorCls = providerColors[info.provider] || providerColors.unknown;
        const agentList = info.agents.map(a => {
            return `<span class="bg-slate-600/50 px-1.5 py-0.5 rounded text-[10px] inline-flex items-center gap-1">${a.name}<span class="text-gray-500 ml-0.5">(${a.model})</span></span>`;
        }).join(' ');
        const safeKey = redactedKey.replace(/'/g, "\\'");
        html += `
            <div class="flex items-center justify-between bg-black/20 border border-slate-700 rounded-lg px-3 py-2.5">
                <div class="flex-1 min-w-0">
                    <div class="flex items-center space-x-2 mb-1">
                        <span class="text-sm text-amber-300 font-semibold flex items-center gap-1.5"><i class="fa-solid fa-lock text-amber-500 text-xs"></i> SECRET KEY</span>
                        <span class="text-[10px] ${colorCls} px-1.5 py-0.5 rounded-full font-semibold uppercase">${info.provider}</span>
                    </div>
                    <div class="flex items-center flex-wrap gap-1.5 text-gray-400 mt-1">
                        <span class="text-[10px] mr-0.5"><i class="fa-solid fa-robot text-[9px] mr-0.5"></i> Models using this key:</span>${agentList}
                    </div>
                </div>
                <button onclick="deleteApiKeyCascade('${safeKey}', ${info.agents.length})"
                        class="ml-3 text-red-400 hover:text-red-300 hover:bg-red-900/20 px-2 py-1.5 rounded transition-all flex-shrink-0"
                        title="Delete this key from all models">
                    <i class="fa-solid fa-trash-can"></i>
                </button>
            </div>`;
    });
    container.innerHTML = html;
}

async function deleteApiKeyCascade(keyPreview, agentCount) {
    const noun = agentCount === 1 ? '1 model' : `${agentCount} models`;
    // TODO: EXTRACT (file is over the soft limit; S3 swaps the browser confirm only)
    if (!(await window.SettingsDialog.confirm({
        danger: true,
        title: `Delete this key from ${noun}?`,
        consequence: `The key field is cleared on every model that uses it (${noun}). They stop working until you add a new key.`,
        confirmLabel: 'Delete key',
        cancelLabel: 'Keep key'
    }))) return;
    try {
        const res = await fetch('/api/agents/delete-key', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ key_preview: keyPreview })
        });
        const data = await res.json();
        if (res.ok && data.success) {
            showToast(`🗑️ ${data.message}`, 'success');
            await renderSettingsUI();
            await loadAgentsAndRoles();
        } else {
            showToast(data.error || data.message || 'Delete failed', 'error');
        }
    } catch (err) {
        showToast('Error: ' + err.message, 'error');
    }
}

async function switchTarget(value) {
    // Sprint 12.7 HOTFIX-no-model-server-sync (LA-prescribed 2026-05-22
    // post-2dd890e regression): when user explicitly picks the "-- No
    // Model Selected --" sentinel, mirror it to the server by POSTing
    // agent_id="" to /api/agents/active.  Server-side set_active_agent
    // treats empty agent_id as "clear active agent" -- writes null to
    // roster.json active_agent_id + "" to session_state.json agent
    // field.  Without this sync, the server would keep restoring the
    // prior real agent on every refresh because roster.json still says
    // it's active.  Pairs with 2dd890e (snapshot-strips-agent): the
    // snapshot path no longer carries the stale agent (kills the
    // flash), and this server-write keeps both stores in sync going
    // forward.
    if (value === '__none__') {
        console.log('[Relay] No model selected -- syncing clear state to server.');
        if (typeof window !== 'undefined') {
            window.activeAgentId = null;
        }
        // POST agent_id="" to /api/agents/active so server clears
        // roster.json + session_state.json.  Both endpoints fire-and-
        // forget; server failure is non-fatal (frontend visual state
        // is still correct, the gap is only on next reload).
        fetch('/api/agents/active', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ agent_id: '' })
        }).catch(function () { });
        fetch('/api/ide/state', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ agent: '' })
        }).catch(function () { });
        if (typeof refreshContextWheel === 'function') refreshContextWheel(true);
        return;
    }

    // Sprint 12.7 HOTFIX-agent-persistence (LA-reported 2026-05-22):
    // _cachedAgents (module-local) is only populated when renderSettingsUI
    // runs (user opens Settings modal).  If user never opens Settings,
    // _cachedAgents stays [] and the isRosterAgent check below returns
    // false -- so setActiveAgent is NEVER called.  Server-side roster.json
    // + session_state.json never update.  Next refresh/restart reads the
    // stale persisted value and the model reverts.
    //
    // window._cachedAgents is populated at boot by agent-roster.js
    // loadAgentsAndRoles (line 56) so it's always available.  Prefer
    // it; fall back to module-local _cachedAgents only when the global
    // isn't ready yet (e.g., bootstrap race).
    const agentsList = (typeof window !== 'undefined' && Array.isArray(window._cachedAgents) && window._cachedAgents.length)
        ? window._cachedAgents
        : (_cachedAgents || []);

    // Guard: Reject summarizer agents — they are dedicated background agents, never for chat
    const isSummarizer = agentsList.some(a => a.id === value && a.is_summarizer);
    if (isSummarizer) {
        console.warn('[Relay] BLOCKED: Cannot select summarizer agent for chat:', value);
        showToast('🚫 Summarizer agents cannot be used for chat — they are dedicated to background summarization', 'error');
        // Revert dropdown to previous active agent
        const sel = document.getElementById('target-selector');
        if (sel && activeAgentId) sel.value = activeAgentId;
        return;
    }
    console.log('[Relay] Switched to:', value);

    // Mirror desktop LLM switches into canonical backend state so every other
    // open IDE window gets the same agent state transition as other control paths.
    const isRosterAgent = agentsList.some(a => a.id === value && !a.is_summarizer);
    if (isRosterAgent) {
        await setActiveAgent(value);
    } else {
        console.log('[Relay] WARN: value', value, 'not found in cached agents -- skipping setActiveAgent. agentsList length=', agentsList.length);
    }

    // T1.6 RC2b: Refresh Context Wheel — different models have different token limits
    if (typeof refreshContextWheel === 'function') refreshContextWheel(true);
}

// ================================================================
// WINDOW EXPOSURE
// ================================================================
window.renderSettingsUI = renderSettingsUI;
window.renderAgentList = renderAgentList;
window.updateAgentModel = updateAgentModel;
window.updateAgentRole = updateAgentRole;
window.toggleAgentEnabled = toggleAgentEnabled;
window.loadApiKeyManagement = loadApiKeyManagement;
window.deleteApiKeyCascade = deleteApiKeyCascade;
window.switchTarget = switchTarget;

// Auto-load when models tab renders
var _origRenderAgentList = renderAgentList;

// ================================================================
// EXPORTS
// ================================================================
export {
    renderSettingsUI,
    renderAgentList,
    updateAgentModel,
    updateAgentRole,
    toggleAgentEnabled,
    loadApiKeyManagement,
    switchTarget,
};
