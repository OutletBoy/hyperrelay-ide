// js/components/settings-tabs/agent-safety-editor.js
// T6.3d: renderAgentSafetyEditor + saveAgentSafetySection + Skill Scan Settings + updateMaxTicksUI
// Extracted from index.html (Agent Safety Editor block)

function renderAgentSafetyEditor(container) {
    const ff = aiConfig?.feature_flags || {};
    const maxTicksEnabled = !!ff.agentic_max_ticks_enabled;
    const maxTicksOverride = !!ff.agentic_max_ticks_user_override;
    const maxTicksValue = ff.agentic_max_ticks || 25;
    const valueDisabled = !(maxTicksEnabled && maxTicksOverride);

    container.innerHTML = `
        <div class="space-y-4">
            <div class="flex items-center justify-between">
                <h4 class="text-sm font-bold text-red-300 flex items-center gap-2">
                    <i class="fa-solid fa-shield-halved"></i> Agent Safety` + _infoTip("Safety guardrails for agentic loop execution. Control max iterations, override limits, and prevent runaway agent behavior. Saved to the main config.") + `
                </h4>
            </div>
            <p class="text-xs text-gray-400">Control safety guardrails for agentic loop execution. These settings are saved to the main config.</p>

            <div class="space-y-3 bg-black/20 border border-red-600/20 rounded-lg p-4">
                <div class="flex items-center justify-between">
                    <div>
                        <div class="text-sm font-semibold text-gray-200">Agentic Max Ticks</div>
                        <div class="text-xs text-gray-500">Enable a hard limit on how many loop iterations the agent can perform.</div>
                    </div>
                    <input type="checkbox" id="ff-agentic-max-ticks-enabled" ${maxTicksEnabled ? 'checked' : ''} class="w-4 h-4" onchange="updateMaxTicksUI()">
                </div>
                <div class="flex items-center justify-between">
                    <div>
                        <div class="text-sm font-semibold text-gray-200">User Override</div>
                        <div class="text-xs text-gray-500">Allow the value below to override the server default.</div>
                    </div>
                    <input type="checkbox" id="ff-agentic-max-ticks-override" ${maxTicksOverride ? 'checked' : ''} class="w-4 h-4" onchange="updateMaxTicksUI()">
                </div>
                <div class="flex items-center justify-between">
                    <div>
                        <div class="text-sm font-semibold text-gray-200">Max Ticks Value</div>
                        <div class="text-xs text-gray-500">Maximum number of agentic loop iterations (1\u2013200).</div>
                    </div>
                    <input type="number" id="ff-agentic-max-ticks-value" value="${maxTicksValue}" min="1" max="200"
                        class="w-20 bg-[#1e1e1e] border border-red-500/30 rounded px-2 py-1 text-sm text-gray-200 focus:outline-none focus:border-red-500 ${valueDisabled ? 'opacity-50' : ''}"
                        ${valueDisabled ? 'disabled' : ''}>
                </div>
            </div>

            <div class="flex justify-end">
                <button onclick="saveAgentSafetySection()" class="bg-red-600 hover:bg-red-500 text-white px-4 py-2 rounded-lg text-sm font-medium transition-colors flex items-center gap-2">
                    <i class="fa-solid fa-save"></i> Save Safety
                </button>
            </div>

            <!-- ── Skill Scanning (LLM Review) ────────────────── -->
            <div class="mt-6 pt-5 border-t border-gray-700/50">
                <div class="flex items-center justify-between mb-2">
                    <h4 class="text-sm font-bold text-amber-300 flex items-center gap-2">
                        <i class="fa-solid fa-microscope"></i> Skill Scanning` + _infoTip("When enabled, every skill is reviewed by an LLM before activation. The LLM labels each skill as Safe, Suspicious, or Malicious with a short reason and summary. Always-on by default.") + `
                    </h4>
                </div>
                <p class="text-xs text-gray-400 mb-3">Configure LLM-powered security review for downloaded and imported skills.</p>

                <div id="scan-settings-panel" class="space-y-3 bg-black/20 border border-amber-600/20 rounded-lg p-4">
                    <div class="flex items-center justify-center py-3">
                        <i class="fa-solid fa-spinner fa-spin text-gray-500 text-xs mr-2"></i>
                        <span class="text-xs text-gray-500">Loading scan settings...</span>
                    </div>
                </div>
            </div>
        </div>
    `;
    // Load scan settings asynchronously after DOM renders
    _loadScanSettingsUI();
}

async function saveAgentSafetySection() {
    if (!aiConfig) { showNotification('Config not loaded', 'error'); return; }
    if (!aiConfig.feature_flags) aiConfig.feature_flags = {};

    const enabledEl = document.getElementById('ff-agentic-max-ticks-enabled');
    const overrideEl = document.getElementById('ff-agentic-max-ticks-override');
    const valueEl = document.getElementById('ff-agentic-max-ticks-value');

    if (enabledEl) aiConfig.feature_flags.agentic_max_ticks_enabled = !!enabledEl.checked;
    if (overrideEl) aiConfig.feature_flags.agentic_max_ticks_user_override = !!overrideEl.checked;
    if (valueEl) {
        const parsed = parseInt(valueEl.value, 10);
        if (!Number.isNaN(parsed) && parsed > 0) {
            aiConfig.feature_flags.agentic_max_ticks = parsed;
        }
    }

    try {
        const response = await fetch('/api/config', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(aiConfig)
        });
        if (response.ok) {
            showNotification('Agent Safety settings saved', 'success');
        } else {
            // permsafe-B R2: a refused save says why (window.hrSaveRefusal).
            showNotification(await window.hrSaveRefusal(response,
                'Failed to save Agent Safety settings'), 'error');
        }
    } catch (error) {
        showNotification('Error: ' + error.message, 'error');
    }
}

// ---- Skill Scan Settings UI ----
async function _loadScanSettingsUI() {
    const panel = document.getElementById('scan-settings-panel');
    if (!panel) return;
    try {
        const resp = await fetch('/api/skills/scan-settings');
        const data = await resp.json();
        if (!data.ok) throw new Error(data.error || 'Failed to load');

        const s = data.settings;
        const providers = data.available_providers || [];
        const activeProvider = data.active_provider || null;
        const llmOn = s.stage3_llm_review_enabled !== false;
        const selectedPid = s.scan_provider_id || '';

        // T1.01: Provider icon helper
        function _providerIcon(provider) {
            var icons = { google: '\uD83E\uDDE0', anthropic: '\uD83E\uDDD1', openai: '\uD83D\uDFE2', xai: '\uD83D\uDFE3', deepseek: '\uD83D\uDD35' };
            return icons[(provider || '').toLowerCase()] || '\uD83E\uDD16';
        }
        function _esc(str) { return String(str || '').replace(/</g, '&lt;').replace(/>/g, '&gt;'); }

        // T1.01: Build optgroup-separated dropdown
        var rosterProviders = providers.filter(function (p) { return p.source === 'roster'; });
        var legacyProviders = providers.filter(function (p) { return p.source !== 'roster'; });

        let providerOptions = '<option value="">(Auto \u2014 first available)</option>';

        if (rosterProviders.length > 0) {
            providerOptions += '<optgroup label="Configured Models">';
            rosterProviders.forEach(function (p) {
                var sel = p.id === selectedPid ? 'selected' : '';
                providerOptions += '<option value="' + p.id + '" ' + sel + '>'
                    + _providerIcon(p.provider) + ' ' + _esc(p.display_name) + ' (' + _esc(p.model || '?') + ')'
                    + '</option>';
            });
            providerOptions += '</optgroup>';
        }

        if (legacyProviders.length > 0) {
            providerOptions += '<optgroup label="Legacy Providers">';
            legacyProviders.forEach(function (p) {
                var sel = p.id === selectedPid ? 'selected' : '';
                providerOptions += '<option value="' + p.id + '" ' + sel + '>'
                    + _esc(p.display_name) + ' (' + _esc(p.model || '?') + ')'
                    + '</option>';
            });
            providerOptions += '</optgroup>';
        }

        // T1.01: Stale provider warning
        var staleWarning = '';
        if (selectedPid && !providers.some(function (p) { return p.id === selectedPid; })) {
            staleWarning = '<div class="text-[10px] text-red-400/90 flex items-center gap-1 mt-1">'
                + '<i class="fa-solid fa-circle-xmark"></i> Selected provider <b>' + _esc(selectedPid) + '</b> is no longer available \u2014 select a new one or use Auto.'
                + '</div>';
        }

        // T1.01: Active provider status line
        var statusLine = '';
        if (providers.length === 0) {
            statusLine = '<div class="text-[11px] text-red-400/90 flex items-center gap-1.5 bg-red-500/10 border border-red-500/20 rounded-lg px-3 py-2">'
                + '<i class="fa-solid fa-circle-xmark"></i> No LLM configured \u2014 add a model in the <b>Models</b> tab to enable skill scanning.'
                + '</div>';
        } else if (activeProvider) {
            var isAuto = !selectedPid || selectedPid !== activeProvider.id;
            var label = isAuto ? 'Auto-selected' : 'Using';
            statusLine = '<div class="text-[11px] text-emerald-400/90 flex items-center gap-1.5 bg-emerald-500/10 border border-emerald-500/20 rounded-lg px-3 py-2">'
                + '<i class="fa-solid fa-circle-check"></i> ' + label + ': <b>' + _esc(activeProvider.display_name) + '</b>'
                + ' <span class="text-gray-500">(' + _esc(activeProvider.model || '?') + ')</span>'
                + ' \u2014 Key set'
                + '</div>';
        }

        panel.innerHTML = ''
            + '<div class="flex items-center justify-between">'
            + '<div>'
            + '<div class="text-sm font-semibold text-gray-200">LLM Review</div>'
            + '<div class="text-xs text-gray-500">Run an LLM adversarial review on every skill scan. Labels skills as Safe, Suspicious, or Malicious.</div>'
            + '</div>'
            + '<label class="relative inline-flex items-center cursor-pointer">'
            + '<input type="checkbox" id="scan-llm-enabled" ' + (llmOn ? 'checked' : '') + ' class="sr-only peer">'
            + '<div class="w-11 h-6 bg-gray-600 peer-focus:outline-none peer-focus:ring-2 peer-focus:ring-amber-500 rounded-full peer peer-checked:after:translate-x-full peer-checked:after:border-white after:content-[\'\'] after:absolute after:top-[2px] after:left-[2px] after:bg-white after:border-gray-300 after:border after:rounded-full after:h-5 after:w-5 after:transition-all peer-checked:bg-amber-600"></div>'
            + '</label>'
            + '</div>'
            + '<div class="flex items-center justify-between">'
            + '<div>'
            + '<div class="text-sm font-semibold text-gray-200">Scan Provider</div>'
            + '<div class="text-xs text-gray-500">Which LLM performs the security review.</div>'
            + '</div>'
            + '<select id="scan-provider-select" class="bg-[#1e1e1e] border border-amber-500/30 rounded px-3 py-1.5 text-sm text-amber-200 focus:outline-none focus:border-amber-500 max-w-[220px]">'
            + providerOptions
            + '</select>'
            + '</div>'
            + staleWarning
            + statusLine
            + '<div class="flex justify-end pt-1">'
            + '<button onclick="_saveScanSettings()" class="bg-amber-600 hover:bg-amber-500 text-white px-4 py-2 rounded-lg text-sm font-medium transition-colors flex items-center gap-2">'
            + '<i class="fa-solid fa-save"></i> Save Scan Settings'
            + '</button>'
            + '</div>';
    } catch (e) {
        panel.innerHTML = '<p class="text-xs text-red-400 text-center py-2"><i class="fa-solid fa-exclamation-triangle mr-1"></i>' + (e.message || 'Failed to load scan settings') + '</p>';
    }
}

async function _saveScanSettings() {
    const enabledEl = document.getElementById('scan-llm-enabled');
    const providerEl = document.getElementById('scan-provider-select');
    const payload = {};
    if (enabledEl) payload.stage3_llm_review_enabled = !!enabledEl.checked;
    if (providerEl) payload.scan_provider_id = providerEl.value;

    try {
        const resp = await fetch('/api/skills/scan-settings', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
        });
        const data = await resp.json();
        if (data.ok) {
            if (typeof showNotification === 'function') showNotification('Scan settings saved', 'success');
            else if (typeof showToast === 'function') showToast('Scan settings saved', 'success');
        } else {
            showNotification('Failed: ' + (data.error || 'Unknown'), 'error');
        }
    } catch (e) {
        showNotification('Error: ' + e.message, 'error');
    }
}

// From Block C (line 10092) — functionally belongs with Agent Safety
function updateMaxTicksUI() {
    const enabledEl = document.getElementById('ff-agentic-max-ticks-enabled');
    const overrideEl = document.getElementById('ff-agentic-max-ticks-override');
    const valueEl = document.getElementById('ff-agentic-max-ticks-value');
    if (!enabledEl || !overrideEl || !valueEl) return;

    const enabled = !!enabledEl.checked;
    const override = !!overrideEl.checked;
    valueEl.disabled = !(enabled && override);
    valueEl.classList.toggle('opacity-50', valueEl.disabled);
}

// ================================================================
// WINDOW EXPOSURE
// ================================================================
window.renderAgentSafetyEditor = renderAgentSafetyEditor;
window.saveAgentSafetySection = saveAgentSafetySection;
window._loadScanSettingsUI = _loadScanSettingsUI;
window._saveScanSettings = _saveScanSettings;
window.updateMaxTicksUI = updateMaxTicksUI;

// ================================================================
// EXPORTS
// ================================================================
export {
    renderAgentSafetyEditor,
    saveAgentSafetySection,
    updateMaxTicksUI,
};
