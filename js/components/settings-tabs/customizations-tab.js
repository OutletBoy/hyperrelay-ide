// js/components/settings-tabs/customizations-tab.js
// T6.3a: Customizations tab renderers extracted from index.html
// Includes: core helpers, rules editor, RAG settings, list editor

// ================================================================
// CORE HELPERS (used across all customizations sub-tabs)
// ================================================================

async function saveCustomizationsSection(section, value) {
    try {
        const res = await fetch('/api/customizations', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                section,
                value,
                expected_version: window.customizationsVersion
            })
        });
        if (res.status === 409) {
            showNotification('Data was modified elsewhere. Reloading...', 'warning');
            await window.loadCustomizations();
            window.renderActiveSettingsTab();
            return false;
        }
        if (!res.ok) {
            const err = await res.json();
            showNotification('Save failed: ' + (err.message || 'Unknown error'), 'error');
            return false;
        }
        const data = await res.json();
        window.customizationsVersion = data.new_version;
        // Update local cache
        if (window.customizations) {
            window.customizations.version = data.new_version;
            window.customizations.updated_at = data.updated_at;
            if (window.customizations[section] && typeof value === 'object') {
                Object.assign(window.customizations[section], value);
            }
        }
        showNotification('Saved', 'success');
        return true;
    } catch (err) {
        showNotification('Save error: ' + err.message, 'error');
        return false;
    }
}

function showNotification(message, type) {
    // Lightweight toast notification
    const existing = document.getElementById('p16-toast');
    if (existing) existing.remove();

    const colors = {
        success: 'bg-green-600/90 text-green-100',
        error: 'bg-red-600/90 text-red-100',
        warning: 'bg-amber-600/90 text-amber-100',
    };

    const toast = document.createElement('div');
    toast.id = 'p16-toast';
    toast.className = `fixed top-4 right-4 z-[9999] px-4 py-2 rounded-lg text-sm font-medium shadow-lg transition-opacity duration-300 ${colors[type] || colors.success}`;
    toast.textContent = message;
    document.body.appendChild(toast);
    setTimeout(() => { toast.style.opacity = '0'; setTimeout(() => toast.remove(), 300); }, 2500);
}

// ================================================================
// PHASE 16: CUSTOMIZATIONS TAB RENDERER
// ================================================================

function renderCustomizationsTab() {
    const container = document.getElementById('settings-tab-content');
    if (!container) return;

    if (!window.customizations) {
        container.innerHTML = '<p class="text-gray-400 text-sm py-8 text-center"><i class="fa-solid fa-spinner fa-spin mr-2"></i>Loading customizations...</p>';
        window.loadCustomizations().then(() => {
            if (window.customizations) renderCustomizationsTab();
            else container.innerHTML = '<p class="text-red-400 text-sm py-8 text-center"><i class="fa-solid fa-exclamation-triangle mr-2"></i>Failed to load customizations.</p>';
        });
        return;
    }

    const sections = [
        { id: 'rules', label: 'Rules', icon: 'fa-scroll', color: 'amber' },
        { id: 'workflows', label: 'Workflows', icon: 'fa-diagram-project', color: 'cyan' },
        { id: 'memories', label: 'Memories', icon: 'fa-brain', color: 'purple' },
        { id: 'soul', label: 'Saved notes', icon: 'fa-ghost', color: 'pink' },
        { id: 'dreams', label: 'Dreams', icon: 'fa-cloud-moon', color: 'violet' },
        { id: 'continuous_learning', label: 'Learning', icon: 'fa-graduation-cap', color: 'emerald' },
        { id: 'roles', label: 'Roles', icon: 'fa-masks-theater', color: 'orange' },
        { id: 'skills', label: 'Skills', icon: 'fa-puzzle-piece', color: 'blue' },
        { id: 'mcp', label: 'MCP', icon: 'fa-plug', color: 'indigo' },
        { id: 'rag', label: 'RAG', icon: 'fa-database', color: 'lime' },
        { id: 'agent_safety', label: 'Safety', icon: 'fa-shield-halved', color: 'red' },
        { id: 'summarizer', label: 'Summarizer', icon: 'fa-compress', color: 'teal' },
    ];

    const activeTabClass = 'px-3 py-1.5 text-xs font-semibold rounded-lg transition-all';

    let tabsHtml = '<div class="flex flex-wrap gap-1.5 mb-4">';
    sections.forEach(s => {
        const isActive = window.activeCustomizationsTab === s.id;
        const bg = isActive ? `bg-${s.color}-600/30 text-${s.color}-300 ring-1 ring-${s.color}-500/50` : 'bg-slate-700/50 text-gray-400 hover:text-gray-200 hover:bg-slate-600/50';
        tabsHtml += `<button onclick="switchCustomizationsTab('${s.id}')" class="${activeTabClass} ${bg}"><i class="fa-solid ${s.icon} mr-1"></i>${s.label}</button>`;
    });
    tabsHtml += '</div>';

    // Storage path info
    const pathInfo = window.customizationsStoragePath
        ? `<div class="text-[10px] text-gray-500 mb-3 flex items-center gap-1"><i class="fa-solid fa-hard-drive"></i><code class="bg-black/20 px-1 rounded">${window.customizationsStoragePath}</code><span class="text-gray-600">v${window.customizationsVersion}</span></div>`
        : '';

    container.innerHTML = tabsHtml + pathInfo + '<div id="customizations-section-content"></div>';
    renderCustomizationsContent();
}

function _infoTip(text) {
    const safe = String(text).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
    return '<span class="info-tip-wrap"><i class="fa-solid fa-circle-info info-tip-icon"></i><span class="info-tip-content">' + safe + '</span></span>';
}

// Info tooltip positioning via event delegation (position: fixed requires viewport coords)
document.addEventListener('mouseenter', function (e) {
    const wrap = e.target.closest('.info-tip-wrap');
    if (!wrap) return;
    const tip = wrap.querySelector('.info-tip-content');
    if (!tip) return;
    const rect = wrap.getBoundingClientRect();
    const tipW = 280;
    tip.style.top = (rect.bottom + 6) + 'px';
    tip.style.left = Math.max(8, Math.min(rect.left, window.innerWidth - tipW - 8)) + 'px';
    tip.style.display = 'block';
}, true);
document.addEventListener('mouseleave', function (e) {
    const wrap = e.target.closest('.info-tip-wrap');
    if (!wrap) return;
    const tip = wrap.querySelector('.info-tip-content');
    if (tip) tip.style.display = 'none';
}, true);

function renderCustomizationsContent() {
    const container = document.getElementById('customizations-section-content');
    if (!container || !window.customizations) return;

    switch (window.activeCustomizationsTab) {
        case 'rules': renderRulesEditor(container); break;
        case 'workflows': renderListEditor(container, 'workflows', 'Workflows', 'fa-diagram-project', 'cyan', 'Step-by-step procedures the AI can reference when performing common tasks. Define repeatable processes like deployment steps, code review checklists, or onboarding flows.'); break;
        case 'memories': window.renderMemoriesEditor(container); break;
        case 'soul': window.renderLegacySoulSection(container); break;   // aimakeup b2: Saved notes + the moved line
        case 'dreams': window.renderIdentityDreamsSection(container); break;
        case 'continuous_learning': window.renderLearningEditor(container); break;
        case 'roles': window.renderRolesViewer(container); break;
        case 'skills': window.renderSkillsEditor(container); break;
        case 'mcp': if (window.McpMarketplace) window.McpMarketplace.render(container); else container.innerHTML = '<p class="text-gray-500 text-sm py-8 text-center">MCP module not loaded.</p>'; break;
        case 'rag': renderRagSettings(container); break;
        case 'agent_safety': window.renderAgentSafetyEditor(container); break;
        case 'summarizer': window.renderSummarizerEditor(container); break;
        default: container.innerHTML = '<p class="text-gray-500 text-sm">Unknown section.</p>';
    }
}

// ---- Rules Editor ----
function renderRulesEditor(container) {
    const rules = window.customizations.rules || { enabled: true, text: '' };
    const escaped = (rules.text || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
    const tipRules = _infoTip("Your own instructions, read by the assistant before every reply. Use them for how you want it to work in this project: coding style, how answers look, things to avoid. They come before everything else except the safety rules.");
    const rulesAiBadge = rules.last_modified_by === 'ai' ? '<span class="text-[9px] bg-violet-700/50 text-violet-300 px-1.5 py-0.5 rounded">Last modified by AI</span>' : '';

    container.innerHTML = `
        <div class="space-y-4">
            <div class="flex items-center justify-between">
                <h4 class="text-sm font-bold text-amber-300 flex items-center gap-2">
                    <i class="fa-solid fa-scroll"></i> Rules` + tipRules + `
                    <span class="text-[10px] bg-amber-600/30 text-amber-200 px-2 py-0.5 rounded-full">HIGHEST PRIORITY</span>
                    ${rulesAiBadge}
                </h4>
                <label class="flex items-center gap-2 text-xs text-gray-400">
                    <span>Enabled</span>
                    <input type="checkbox" id="cust-rules-enabled" ${rules.enabled ? 'checked' : ''} class="w-4 h-4">
                </label>
            </div>
            <p class="text-xs text-gray-400">The assistant reads these before every reply, ahead of its other instructions. They apply to the project you have open.</p>
            <textarea id="cust-rules-text" rows="8" placeholder="Example: Always respond in bullet points. Never use emojis unless asked..."
                class="w-full bg-[#1e1e1e] border border-amber-500/30 rounded-lg px-4 py-3 text-amber-200 focus:outline-none focus:border-amber-500 transition-all resize-y font-mono text-sm">${escaped}</textarea>
            <div class="flex items-center justify-between">
                <span class="text-[10px] text-gray-500" id="cust-rules-charcount">${(rules.text || '').length} / 20,000</span>
                <button onclick="saveRulesSection()" class="bg-amber-600 hover:bg-amber-500 text-white px-4 py-2 rounded-lg text-sm font-medium transition-colors flex items-center gap-2">
                    <i class="fa-solid fa-save"></i> Save Rules
                </button>
            </div>
        </div>
    `;

    const textarea = document.getElementById('cust-rules-text');
    const charcount = document.getElementById('cust-rules-charcount');
    if (textarea && charcount) {
        textarea.addEventListener('input', () => {
            charcount.textContent = textarea.value.length + ' / 20,000';
            charcount.className = textarea.value.length > 20000 ? 'text-[10px] text-red-400' : 'text-[10px] text-gray-500';
        });
    }
}

async function saveRulesSection() {
    const text = document.getElementById('cust-rules-text')?.value || '';
    const enabled = document.getElementById('cust-rules-enabled')?.checked ?? true;
    if (text.length > 20000) {
        showNotification('Rules text exceeds 20,000 character limit', 'error');
        return;
    }
    const ok = await saveCustomizationsSection('rules', { enabled, text });
    if (ok && window.customizations) {
        window.customizations.rules = { enabled, text };
    }
}

// ---- RAG Settings (T1.0 §3C) ----
async function renderRagSettings(container) {
    container.innerHTML = '<div class="flex items-center justify-center py-12"><i class="fa-solid fa-spinner fa-spin text-lime-400 text-lg mr-2"></i><span class="text-gray-400 text-sm">Loading RAG status\u2026</span></div>';

    let status;
    try {
        const res = await fetch('/api/rag/status');
        status = await res.json();
    } catch (e) {
        container.innerHTML = '<p class="text-red-400 text-sm py-8 text-center"><i class="fa-solid fa-exclamation-triangle mr-2"></i>Failed to load RAG status: ' + e.message + '</p>';
        return;
    }

    const statusMap = {
        ready:        { label: 'Ready',            color: 'text-emerald-400', dot: 'bg-emerald-400', desc: 'RAG engine is operational and indexing.' },
        no_key:       { label: 'No API Key',       color: 'text-amber-400',   dot: 'bg-amber-400',   desc: 'Provide an OpenAI API key to enable embeddings.' },
        disabled:     { label: 'Disabled',         color: 'text-gray-500',    dot: 'bg-gray-500',    desc: 'RAG is disabled. Enable it to use code search.' },
        deps_missing: { label: 'Deps Missing',     color: 'text-red-400',     dot: 'bg-red-400',     desc: 'Required Python packages not installed (openai, numpy).' },
        error:        { label: 'Error',            color: 'text-red-400',     dot: 'bg-red-400',     desc: 'RAG engine encountered an error.' },
    };
    const s = statusMap[status.status] || statusMap.error;
    const isEnabled = status.enabled !== false;
    const hasKey = !!status.has_key;

    const tipRag = _infoTip("RAG (Retrieval-Augmented Generation) indexes the project's files into a vector database, enabling the AI to search and reference relevant code context. Requires an OpenAI API key for embeddings.");

    container.innerHTML = `
        <div class="space-y-5">
            <div class="flex items-center justify-between">
                <h4 class="text-sm font-bold text-lime-300 flex items-center gap-2">
                    <i class="fa-solid fa-database"></i> RAG Engine ${tipRag}
                </h4>
                <label class="flex items-center gap-2 text-xs text-gray-400 cursor-pointer select-none">
                    <span>Enabled</span>
                    <input type="checkbox" id="rag-enabled-toggle" ${isEnabled ? 'checked' : ''}
                        onchange="window._ragToggleEnabled(this.checked)"
                        class="w-4 h-4 rounded border-gray-600 bg-slate-700 text-lime-500 focus:ring-lime-500/30 cursor-pointer">
                </label>
            </div>

            <!-- Status Card -->
            <div class="bg-slate-800/60 border border-slate-700/50 rounded-lg p-4">
                <div class="flex items-center gap-3 mb-3">
                    <span class="w-2.5 h-2.5 rounded-full ${s.dot} ${status.status === 'ready' ? 'animate-pulse' : ''}"></span>
                    <span class="text-sm font-semibold ${s.color}">${s.label}</span>
                </div>
                <p class="text-xs text-gray-400 mb-3">${s.desc}</p>
                <div class="grid grid-cols-3 gap-3">
                    <div class="bg-black/20 rounded-md p-2 text-center">
                        <div class="text-lg font-bold text-lime-300">${status.indexed_files || 0}</div>
                        <div class="text-[10px] text-gray-500">Indexed Files</div>
                    </div>
                    <div class="bg-black/20 rounded-md p-2 text-center">
                        <div class="text-lg font-bold text-lime-300">${status.vector_count || 0}</div>
                        <div class="text-[10px] text-gray-500">Vectors</div>
                    </div>
                    <div class="bg-black/20 rounded-md p-2 text-center">
                        <div class="text-[11px] font-mono font-bold text-lime-300 mt-1">${status.model || 'N/A'}</div>
                        <div class="text-[10px] text-gray-500">Model</div>
                    </div>
                </div>
            </div>

            <!-- API Key Section -->
            <div class="bg-slate-800/60 border border-slate-700/50 rounded-lg p-4">
                <h5 class="text-xs font-semibold text-gray-300 mb-2 flex items-center gap-2">
                    <i class="fa-solid fa-key text-amber-400"></i> OpenAI API Key
                    ${hasKey ? '<span class="text-[9px] bg-emerald-600/30 text-emerald-300 px-1.5 py-0.5 rounded">Set</span>' : '<span class="text-[9px] bg-red-600/30 text-red-300 px-1.5 py-0.5 rounded">Not Set</span>'}
                </h5>
                <p class="text-[11px] text-gray-500 mb-3">Used exclusively for generating text embeddings. This key is stored locally in config.json and never transmitted externally beyond OpenAI\u2019s embedding API.</p>
                <div class="flex gap-2">
                    <input type="password" id="rag-api-key-input" placeholder="${hasKey ? '\u2022\u2022\u2022\u2022\u2022\u2022\u2022\u2022 (key set \u2014 enter new to replace)' : 'sk-\u2026'}"
                        class="flex-1 px-3 py-1.5 text-xs bg-slate-900 border border-slate-600/50 rounded-md text-gray-200 placeholder-gray-600 focus:outline-none focus:border-lime-500/50 focus:ring-1 focus:ring-lime-500/30 transition-all font-mono">
                    <button onclick="this.previousElementSibling.type = this.previousElementSibling.type === 'password' ? 'text' : 'password'"
                        class="px-2.5 py-1.5 text-xs bg-slate-700/50 text-gray-400 border border-slate-600/30 rounded-md hover:bg-slate-600/50 transition-colors"
                        title="Toggle visibility"><i class="fa-solid fa-eye"></i></button>
                </div>
                <div class="flex items-center gap-2 mt-3">
                    <button onclick="window._ragSaveKey()" id="rag-save-key-btn"
                        class="px-4 py-1.5 text-xs font-medium bg-lime-600/30 text-lime-300 border border-lime-500/30 rounded-md hover:bg-lime-600/50 transition-all">
                        <i class="fa-solid fa-save mr-1"></i>${hasKey ? 'Update Key' : 'Save Key'}
                    </button>
                    ${hasKey ? '<button onclick="window._ragDeleteKey()" id="rag-delete-key-btn" class="px-4 py-1.5 text-xs font-medium bg-red-600/20 text-red-300 border border-red-500/30 rounded-md hover:bg-red-600/40 transition-all"><i class="fa-solid fa-trash mr-1"></i>Delete Key</button>' : ''}
                </div>
            </div>
        </div>`;
}

window._ragToggleEnabled = async function(enabled) {
    try {
        const res = await fetch('/api/rag/config', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ enabled }),
        });
        const data = await res.json();
        if (data.ok) {
            showNotification('RAG ' + (enabled ? 'enabled' : 'disabled'), 'success');
        } else {
            showNotification('Failed: ' + (data.error || 'Unknown'), 'error');
            const cb = document.getElementById('rag-enabled-toggle');
            if (cb) cb.checked = !enabled;
        }
    } catch (e) {
        showNotification('Network error: ' + e.message, 'error');
        const cb = document.getElementById('rag-enabled-toggle');
        if (cb) cb.checked = !enabled;
    }
};

window._ragSaveKey = async function() {
    const input = document.getElementById('rag-api-key-input');
    const key = (input && input.value || '').trim();
    if (!key) { showNotification('Enter an API key first', 'warning'); return; }
    if (!key.startsWith('sk-')) { showNotification('OpenAI API keys start with sk-', 'warning'); return; }

    const btn = document.getElementById('rag-save-key-btn');
    if (btn) { btn.disabled = true; btn.innerHTML = '<i class="fa-solid fa-spinner fa-spin mr-1"></i>Saving\u2026'; }

    try {
        const res = await fetch('/api/rag/config', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ openai_api_key: key }),
        });
        const data = await res.json();
        if (data.ok) {
            showNotification('API key saved', 'success');
            if (input) input.value = '';
            const container = document.getElementById('customizations-section-content');
            if (container) renderRagSettings(container);
        } else {
            showNotification('Failed: ' + (data.error || 'Unknown'), 'error');
            if (btn) { btn.disabled = false; btn.innerHTML = '<i class="fa-solid fa-save mr-1"></i>Save Key'; }
        }
    } catch (e) {
        showNotification('Network error: ' + e.message, 'error');
        if (btn) { btn.disabled = false; btn.innerHTML = '<i class="fa-solid fa-save mr-1"></i>Save Key'; }
    }
};

window._ragDeleteKey = async function() {
    if (!(await window.SettingsDialog.confirm({
        danger: true,
        title: 'Delete the knowledge search key?',
        message: 'This is the OpenAI key that project knowledge search (RAG) uses.',
        consequence: 'Indexing and knowledge search stop working until you add a new key.',
        confirmLabel: 'Delete key',
        cancelLabel: 'Keep key'
    }))) return;

    const btn = document.getElementById('rag-delete-key-btn');
    if (btn) { btn.disabled = true; btn.innerHTML = '<i class="fa-solid fa-spinner fa-spin mr-1"></i>Deleting\u2026'; }

    try {
        const res = await fetch('/api/rag/delete-key', { method: 'POST' });
        const data = await res.json();
        if (data.ok) {
            showNotification('API key deleted', 'success');
            const container = document.getElementById('customizations-section-content');
            if (container) renderRagSettings(container);
        } else {
            showNotification('Failed: ' + (data.error || 'Unknown'), 'error');
            if (btn) { btn.disabled = false; btn.innerHTML = '<i class="fa-solid fa-trash mr-1"></i>Delete Key'; }
        }
    } catch (e) {
        showNotification('Network error: ' + e.message, 'error');
        if (btn) { btn.disabled = false; btn.innerHTML = '<i class="fa-solid fa-trash mr-1"></i>Delete Key'; }
    }
};

// ---- List Editor (Workflows, Memories, Continuous Learning) ----
function renderListEditor(container, sectionId, title, icon, color, tipText) {
    const section = window.customizations[sectionId] || { enabled: true, items: [] };
    const items = section.items || [];

    let itemsHtml = '';
    items.forEach((item, idx) => {
        const text = (typeof item === 'string' ? item : (item.text || item.name || JSON.stringify(item)))
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
        const itemSource = (typeof item === 'object' && item.source === 'ai')
            ? '<span class="text-[9px] bg-violet-700/50 text-violet-300 px-1.5 py-0.5 rounded shrink-0">AI</span>'
            : '';
        itemsHtml += `
            <div class="flex items-start gap-2 group">
                ${itemSource}
                <textarea id="cust-item-${sectionId}-${idx}" rows="2"
                    class="flex-1 bg-[#1e1e1e] border border-${color}-500/20 rounded-lg px-3 py-2 text-${color}-200 text-sm font-mono focus:outline-none focus:border-${color}-500 resize-y">${text}</textarea>
                <button onclick="removeCustomizationItem('${sectionId}', ${idx})" class="text-red-400 hover:text-red-300 mt-1 opacity-0 group-hover:opacity-100 transition-opacity" title="Remove">
                    <i class="fa-solid fa-trash-can text-xs"></i>
                </button>
            </div>
        `;
    });

    container.innerHTML = `
        <div class="space-y-4">
            <div class="flex items-center justify-between">
                <h4 class="text-sm font-bold text-${color}-300 flex items-center gap-2">
                    <i class="fa-solid ${icon}"></i> ${title}${tipText ? _infoTip(tipText) : ''}
                    <span class="text-[10px] bg-slate-700 text-gray-400 px-2 py-0.5 rounded-full">${items.length} items</span>
                </h4>
                <label class="flex items-center gap-2 text-xs text-gray-400">
                    <span>Enabled</span>
                    <input type="checkbox" id="cust-${sectionId}-enabled" ${section.enabled ? 'checked' : ''} class="w-4 h-4">
                </label>
            </div>
            <div class="space-y-2" id="cust-${sectionId}-list">
                ${itemsHtml || '<p class="text-xs text-gray-500 italic py-2">No items yet. Add one below.</p>'}
            </div>
            <div class="flex gap-2">
                <input type="text" id="cust-${sectionId}-new" placeholder="Add new item..."
                    class="flex-1 bg-[#1e1e1e] border border-${color}-500/30 rounded-lg px-3 py-2 text-sm text-gray-200 focus:outline-none focus:border-${color}-500"
                    onkeydown="if(event.key==='Enter'){addCustomizationItem('${sectionId}');event.preventDefault();}">
                <button onclick="addCustomizationItem('${sectionId}')" class="bg-${color}-600 hover:bg-${color}-500 text-white px-3 py-2 rounded-lg text-sm transition-colors">
                    <i class="fa-solid fa-plus"></i>
                </button>
            </div>
            <div class="flex justify-end">
                <button onclick="saveListSection('${sectionId}')" class="bg-${color}-600 hover:bg-${color}-500 text-white px-4 py-2 rounded-lg text-sm font-medium transition-colors flex items-center gap-2">
                    <i class="fa-solid fa-save"></i> Save ${title}
                </button>
            </div>
        </div>
    `;
}

function addCustomizationItem(sectionId) {
    const input = document.getElementById(`cust-${sectionId}-new`);
    if (!input || !input.value.trim()) return;
    if (!window.customizations[sectionId]) window.customizations[sectionId] = { enabled: true, items: [] };
    if (!window.customizations[sectionId].items) window.customizations[sectionId].items = [];
    window.customizations[sectionId].items.push({ text: input.value.trim() });
    input.value = '';
    renderCustomizationsContent();
}

function removeCustomizationItem(sectionId, idx) {
    if (!window.customizations[sectionId]?.items) return;
    window.customizations[sectionId].items.splice(idx, 1);
    renderCustomizationsContent();
}

async function saveListSection(sectionId) {
    const section = window.customizations[sectionId];
    if (!section) return;
    const enabled = document.getElementById(`cust-${sectionId}-enabled`)?.checked ?? true;

    // Gather items from textareas (user may have edited inline)
    const items = [];
    let idx = 0;
    while (true) {
        const el = document.getElementById(`cust-item-${sectionId}-${idx}`);
        if (!el) break;
        const val = el.value.trim();
        if (val) items.push({ text: val });
        idx++;
    }

    const ok = await saveCustomizationsSection(sectionId, { enabled, items });
    if (ok && window.customizations) {
        window.customizations[sectionId] = { enabled, items };
        renderCustomizationsContent();
    }
}

// ================================================================
// WINDOW EXPOSURE — functions called from onclick handlers
// ================================================================
window.saveCustomizationsSection = saveCustomizationsSection;
window.showNotification = showNotification;
window.renderCustomizationsTab = renderCustomizationsTab;
window._infoTip = _infoTip;
window.renderCustomizationsContent = renderCustomizationsContent;
window.renderRulesEditor = renderRulesEditor;
window.saveRulesSection = saveRulesSection;
window.renderRagSettings = renderRagSettings;
window.renderListEditor = renderListEditor;
window.addCustomizationItem = addCustomizationItem;
window.removeCustomizationItem = removeCustomizationItem;
window.saveListSection = saveListSection;

// ================================================================
// EXPORTS
// ================================================================
export {
    saveCustomizationsSection,
    showNotification,
    renderCustomizationsTab,
    _infoTip,
    renderCustomizationsContent,
    renderRulesEditor,
    saveRulesSection,
    renderRagSettings,
    renderListEditor,
    addCustomizationItem,
    removeCustomizationItem,
    saveListSection,
};
