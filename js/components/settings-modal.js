// js/components/settings-modal.js
// T6.3: Settings logic extracted from index.html

export class SettingsModal {
    constructor() {
        this._el = document.getElementById('settings-modal');
    }

    async open(opts) {
        document.getElementById('settings-modal').classList.remove('hidden');
        await Promise.all([this.loadSettings(), this.loadCustomizations()]);
        // settingssave D3: rows paint the stored value, so load the other
        // stores (overseer, timeouts) before the first paint, fresh each open.
        if (window.SettingsSave && typeof window.SettingsSave.primeStores === 'function') {
            try { await window.SettingsSave.primeStores({ force: true }); } catch (_e) { /* rows keep defaults */ }
        }
        var root = document.getElementById('settings-shell-root')
            || document.getElementById('settings-content');
        var mountFn = window.SettingsShell && window.SettingsShell.mount;
        if (root && typeof mountFn === 'function') {
            mountFn(root, opts || {});
            if (opts && opts.focus === 'search') {
                var search = document.getElementById('settings-search');
                if (search && search.focus) search.focus();
            }
        }
        if (opts && typeof opts.tab === 'string') {
            await this.switchTab(opts.tab);
        }
    }

    close() {
        document.getElementById('settings-modal').classList.add('hidden');
    }

    async loadSettings() {
        try {
            const response = await fetch('/api/config');
            if (response.ok) {
                window.aiConfig = await response.json();
            } else {
                document.getElementById('settings-content').innerHTML = '<p class="text-red-400">Failed to load settings</p>';
            }
        } catch (error) {
            document.getElementById('settings-content').innerHTML = '<p class="text-red-400">Error: ' + error.message + '</p>';
        }
    }

    async loadCustomizations() {
        try {
            const res = await fetch('/api/customizations');
            if (res.ok) {
                const data = await res.json();
                customizations = data.customizations;
                customizationsVersion = customizations?.version || 1;
                customizationsStoragePath = data.storage_path || '';
            } else {
                console.error('[Phase 16] Failed to load customizations:', res.status);
                customizations = null;
            }
        } catch (err) {
            console.error('[Phase 16] Error loading customizations:', err);
            customizations = null;
        }
    }

    switchTab(tabId) {
        activeSettingsTab = tabId;
        // Update tab bar active state
        document.querySelectorAll('[data-settings-tab]').forEach(btn => {
            const isActive = btn.dataset.settingsTab === tabId;
            btn.className = isActive
                ? 'px-4 py-2 text-sm font-semibold border-b-2 border-purple-500 text-purple-300 transition-all'
                : 'px-4 py-2 text-sm font-semibold border-b-2 border-transparent text-gray-400 hover:text-gray-200 transition-all';
        });
        // Hide footer on tabs with per-field save controls
        const footer = document.getElementById('settings-modal-footer');
        if (footer) footer.style.display = (tabId === 'customizations') ? 'none' : '';
        // RETURNED, not discarded (e2-s2a-R2): this is the middle link of the
        // chain open({tab}) awaits. Additive -- every other caller of switchTab
        // ignores the return value and is unaffected.
        return renderActiveSettingsTab();
    }

    async deleteAgent(agentId) {
        const agent = (window.aiConfig && Array.isArray(window.aiConfig.agents))
            ? window.aiConfig.agents.find((a) => a.id === agentId) : null;
        const label = agent && (agent.name || agent.model) ? '"' + (agent.name || agent.model) + '"' : 'this model';
        if (!(await window.SettingsDialog.confirm({
            danger: true,
            title: 'Delete ' + label + '?',
            consequence: 'It leaves your model list and cannot be chosen in chats. To use it again, you add it again.',
            confirmLabel: 'Delete model',
            cancelLabel: 'Keep model'
        }))) return;

        try {
            const response = await fetch('/api/agents/manage', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ action: 'delete', agent_id: agentId })
            });

            if (response.ok) {
                showToast('🗑️ Agent deleted', 'success');
                await renderSettingsUI(); // Refresh the list
                await loadAgentsAndRoles(); // Refresh target selector
                console.log('[Agent Manager] Deleted agent');
            } else {
                if (typeof showToast === 'function') showToast('Failed to delete agent', 'error');
            }
        } catch (error) {
            if (typeof showToast === 'function') showToast('Error: ' + error.message, 'error');
        }
    }

    async save() {
        if (!aiConfig) return;

        // Save tools settings
        if (!aiConfig.tools) aiConfig.tools = {};
        aiConfig.tools.terminal_enabled = document.getElementById('tools-terminal-enabled')?.checked || false;

        // Save feature flags (Agent Safety)
        if (!aiConfig.feature_flags) aiConfig.feature_flags = {};
        const maxTicksEnabledEl = document.getElementById('ff-agentic-max-ticks-enabled');
        const maxTicksOverrideEl = document.getElementById('ff-agentic-max-ticks-override');
        const maxTicksValueEl = document.getElementById('ff-agentic-max-ticks-value');
        if (maxTicksEnabledEl) aiConfig.feature_flags.agentic_max_ticks_enabled = !!maxTicksEnabledEl.checked;
        if (maxTicksOverrideEl) aiConfig.feature_flags.agentic_max_ticks_user_override = !!maxTicksOverrideEl.checked;
        if (maxTicksValueEl) {
            const parsed = parseInt(maxTicksValueEl.value, 10);
            if (!Number.isNaN(parsed) && parsed > 0) {
                aiConfig.feature_flags.agentic_max_ticks = parsed;
            }
        }

        // Phase 9.3.2: Save Summarizer (SRE Agent) settings — only if elements are in DOM
        const summarizerEnabledEl = document.getElementById('summarizer-enabled');
        const summarizerModelEl = document.getElementById('summarizer-model');
        if (summarizerEnabledEl || summarizerModelEl) {
            if (!aiConfig.summarizer) aiConfig.summarizer = {};
            if (summarizerEnabledEl) aiConfig.summarizer.enabled = !!summarizerEnabledEl.checked;
            if (summarizerModelEl) aiConfig.summarizer.model = summarizerModelEl.value || 'gemini-3-flash-preview';
        }

        // Save provider settings
        if (aiConfig.external_ai && aiConfig.external_ai.providers) {
            const providers = aiConfig.external_ai.providers;
            for (const key of Object.keys(providers)) {
                const enabledEl = document.getElementById('enabled-' + key);
                const apiKeyEl = document.getElementById('apikey-' + key);
                const modelEl = document.getElementById('model-' + key);
                if (enabledEl) providers[key].enabled = enabledEl.checked;
                if (apiKeyEl) providers[key].api_key = apiKeyEl.value;
                if (modelEl) providers[key].model = modelEl.value;
            }
        }

        try {
            const response = await fetch('/api/config', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(aiConfig)
            });
            if (response.ok) {
                if (typeof showToast === 'function') showToast('Settings saved successfully!', 'success');
                closeSettings();
                updateTargetSelector();  // Update dropdown with new providers
            } else {
                // permsafe-B R2: a refused save says why (window.hrSaveRefusal).
                const said = await window.hrSaveRefusal(response, 'Failed to save settings');
                if (typeof showToast === 'function') showToast(said, 'error');
            }
        } catch (error) {
            if (typeof showToast === 'function') showToast('Error saving settings: ' + error.message, 'error');
        }
    }
}

// Sprint 12.7 S1: keep the settings modal in sync with Mode Control Hub per-LLM
// writes. Single source of truth (roster.json) -- repaint from roster on a hub-side
// roster change, but ONLY while the modal is open (guard against wasted renders).
// Skip our OWN source ('settings'): agent-edit already calls renderSettingsUI() on
// its save, so re-rendering again here would be a redundant double-render. ADR-005
// territory. Registered once at module init (not per-open) to avoid stacking listeners.
document.addEventListener('hyperrelay:roster-updated', function (e) {
    if (e && e.detail && e.detail.source === 'settings') return;
    var modalEl = document.getElementById('settings-modal');
    if (modalEl && !modalEl.classList.contains('hidden') && typeof window.renderSettingsUI === 'function') {
        window.renderSettingsUI();
    }
});
