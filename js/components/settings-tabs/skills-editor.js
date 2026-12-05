// js/components/settings-tabs/skills-editor.js
// T6.3b: Skills Editor main — state, badges, renderer, tab switcher
// Extracted from index.html (Phase 45 M13 Enhanced + Feature C)

// ---- State variables (shared via window) ----
window._skillsActiveTab = 'my-skills';
window._skillsStoreData = [];
window._skillsQuarantineData = [];
window._skillsStorePage = 1;
window._skillsStoreTotal = 0;
window._skillsStoreQuery = '';
window._skillsStoreLoaded = false;
window._skillsStoreDebounce = null;
window._STORE_PAGE_SIZE = 20;

// ---- Badge helpers ----
function _skillScanBadge(verdict) {
    if (!verdict) return '<span class="text-[8px] bg-slate-600/50 text-gray-400 px-1 py-0.5 rounded" title="Not scanned">&#9898; UNSCANNED</span>';
    if (verdict === 'clean') return '<span class="text-[8px] bg-emerald-700/50 text-emerald-300 px-1 py-0.5 rounded" title="Scan: Clean">&#128994; CLEAN</span>';
    if (verdict === 'warnings') return '<span class="text-[8px] bg-yellow-700/50 text-yellow-300 px-1 py-0.5 rounded" title="Scan: Warnings">&#128993; WARNINGS</span>';
    if (verdict === 'blocked') return '<span class="text-[8px] bg-red-700/50 text-red-300 px-1 py-0.5 rounded" title="Scan: Blocked">&#128308; BLOCKED</span>';
    return '';
}

function _llmVerdictBadge(llmReview) {
    if (!llmReview || !llmReview.verdict) return '';
    var v = llmReview.verdict.toUpperCase();
    if (v === 'SAFE') return '<span class="text-[8px] bg-emerald-600/40 text-emerald-300 px-1.5 py-0.5 rounded-full font-medium" title="LLM: Safe"><i class="fa-solid fa-check-circle text-[7px] mr-0.5"></i>SAFE</span>';
    if (v === 'SUSPICIOUS') return '<span class="text-[8px] bg-amber-600/40 text-amber-300 px-1.5 py-0.5 rounded-full font-medium" title="LLM: Suspicious"><i class="fa-solid fa-exclamation-triangle text-[7px] mr-0.5"></i>SUSPICIOUS</span>';
    if (v === 'MALICIOUS') return '<span class="text-[8px] bg-red-600/40 text-red-300 px-1.5 py-0.5 rounded-full font-medium" title="LLM: Malicious"><i class="fa-solid fa-skull-crossbones text-[7px] mr-0.5"></i>MALICIOUS</span>';
    return '';
}

function _llmReviewBlock(llmReview) {
    if (!llmReview || !llmReview.verdict) return '';
    var esc = function (s) { return (s || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;'); };
    var html = '<div class="mt-2 pt-2 border-t border-slate-700/40 space-y-1">';
    if (llmReview.summary) {
        html += '<div class="text-[10px] text-gray-300"><i class="fa-solid fa-file-lines text-[8px] text-blue-400 mr-1"></i>' + esc(llmReview.summary) + '</div>';
    }
    if (llmReview.reason) {
        html += '<div class="text-[10px] text-gray-500"><i class="fa-solid fa-comment-dots text-[8px] text-amber-400/60 mr-1"></i>' + esc(llmReview.reason) + '</div>';
    }
    html += '</div>';
    return html;
}

function _skillSourceBadge(source) {
    if (source === 'ai') return '<span class="text-[9px] bg-violet-700/50 text-violet-300 px-1.5 py-0.5 rounded-full">AI</span>';
    if (source === 'imported') return '<span class="text-[9px] bg-cyan-600/30 text-cyan-300 px-1.5 py-0.5 rounded-full">IMPORTED</span>';
    if (source === 'community') return '<span class="text-[9px] bg-green-600/30 text-green-300 px-1.5 py-0.5 rounded-full">COMMUNITY</span>';
    if (source === 'file') return '<span class="text-[9px] bg-indigo-600/30 text-indigo-300 px-1.5 py-0.5 rounded-full">FILE</span>';
    return '<span class="text-[9px] bg-blue-600/30 text-blue-300 px-1.5 py-0.5 rounded-full">USER</span>';
}

function _skillOriginBadge(origin) {
    if (origin === 'file') return '<span class="text-[8px] bg-indigo-800/40 text-indigo-300 px-1 py-0.5 rounded" title="File-based skill package"><i class="fa-solid fa-folder-open text-[7px]"></i> File</span>';
    if (origin === 'bundled') return '<span class="text-[8px] bg-emerald-800/40 text-emerald-300 px-1 py-0.5 rounded" title="Built-in bundled skill"><i class="fa-solid fa-cube text-[7px]"></i> Bundled</span>';
    return '<span class="text-[8px] bg-slate-700/40 text-gray-400 px-1 py-0.5 rounded" title="Inline (customizations.json)"><i class="fa-solid fa-code text-[7px]"></i> Inline</span>';
}

// ---- Main Skills Editor renderer ----
function renderSkillsEditor(container) {
    const skills = window.customizations.skills || { enabled: true, items: [] };
    const inlineItems = skills.items || [];

    let allSkillsForRender = [];
    let skillsFetched = false;

    async function _fetchAndRenderSkills() {
        try {
            const resp = await fetch('/api/skills');
            const data = await resp.json();
            if (data.ok && data.skills) {
                allSkillsForRender = data.skills;
                skillsFetched = true;
            }
        } catch (e) {
            console.warn('[Skills] Failed to fetch unified skills, falling back to inline:', e);
            allSkillsForRender = inlineItems.map((s, i) => ({ ...s, origin: 'inline', _inlineIdx: i }));
            skillsFetched = true;
        }
        const listEl = document.getElementById('skills-list');
        if (listEl) listEl.innerHTML = _buildSkillCards(allSkillsForRender);
        const countEl = document.getElementById('skills-count-badge');
        if (countEl) countEl.textContent = allSkillsForRender.length;
        if (typeof window.SkillCommands !== 'undefined' && window.SkillCommands.refreshStatus) {
            window.SkillCommands.refreshStatus();
        }
    }

    function _buildSkillCards(skillsList) {
        if (!skillsList || skillsList.length === 0) {
            return '<p class="text-xs text-gray-500 text-center py-3">No skills installed yet.</p>';
        }
        let html = '';
        skillsList.forEach((skill) => {
            const name = (skill.name || 'Unnamed').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
            const desc = (skill.description || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
            const isEnabled = skill.enabled !== false;
            const origin = skill.origin || 'inline';
            const reqTools = (skill.required_tools || []);
            const toolChips = reqTools.map(t => `<span class="text-[8px] bg-slate-700 text-gray-300 px-1 py-0.5 rounded">${t}</span>`).join(' ');
            const activation = skill.activation || 'full';
            const activationBadge = activation === 'degraded' ? '<span class="text-[8px] bg-amber-700/50 text-amber-300 px-1 py-0.5 rounded" title="Some tools unavailable">DEGRADED</span>'
                : activation === 'blocked' ? '<span class="text-[8px] bg-red-700/50 text-red-300 px-1 py-0.5 rounded" title="Permissions exceed ceiling">BLOCKED</span>' : '';
            const fileCount = (skill.files || []).length;
            const fileBadge = fileCount > 0 ? `<span class="text-[8px] bg-slate-700 text-gray-400 px-1 py-0.5 rounded" title="${fileCount} bundled files"><i class="fa-solid fa-file text-[7px]"></i> ${fileCount}</span>` : '';

            const inlineIdx = origin === 'inline' ? inlineItems.findIndex(s => s.id === skill.id || s.name === skill.name) : -1;
            const isInline = inlineIdx >= 0;

            let actionButtons = '';
            if (activation === 'degraded' || activation === 'blocked') {
                actionButtons += `<button onclick="_showInstallModal('${skill.id}')" class="bg-amber-600/70 hover:bg-amber-500 text-white px-2 py-1 rounded text-[10px] flex items-center gap-1 transition-colors" title="Install missing dependencies"><i class="fa-solid fa-wrench text-[8px]"></i> Install Deps</button>`;
            }
            actionButtons += `<button onclick="_scanSkill('${skill.id}')" class="text-gray-500 hover:text-blue-300 text-[10px]" title="Scan for security"><i class="fa-solid fa-shield-halved"></i></button>`;
            if (isInline) {
                actionButtons += `<button onclick="_promoteSkillToFile('${skill.id}')" class="text-gray-500 hover:text-indigo-300 text-[10px]" title="Convert to file package"><i class="fa-solid fa-folder-plus"></i></button>`;
            }
            actionButtons += `
                <label class="relative inline-flex items-center cursor-pointer" title="${isEnabled ? 'Disable' : 'Enable'}">
                    <input type="checkbox" ${isEnabled ? 'checked' : ''} onchange="toggleSkillEnabled(${isInline ? inlineIdx : -1}, this.checked, '${skill.id}')" class="sr-only peer">
                    <div class="w-7 h-3.5 bg-gray-600 peer-focus:outline-none rounded-full peer peer-checked:after:translate-x-full peer-checked:after:border-white after:content-[''] after:absolute after:top-[0.5px] after:left-[1px] after:bg-white after:border-gray-300 after:border after:rounded-full after:h-3 after:w-3 after:transition-all peer-checked:bg-blue-600"></div>
                </label>`;
            if (isInline) {
                actionButtons += `<button onclick="editSkill(${inlineIdx})" class="text-blue-400 hover:text-blue-300 text-xs" title="Edit"><i class="fa-solid fa-pen"></i></button>`;
                actionButtons += `<button onclick="removeSkill(${inlineIdx})" class="text-red-400 hover:text-red-300 text-xs" title="Delete"><i class="fa-solid fa-trash-can"></i></button>`;
            }

            const injMode = skill.injection_mode || 'auto';
            const injModeSelect = `<select onchange="_setSkillInjectionMode('${skill.id}', this.value)" 
                class="bg-slate-700 border border-slate-600 text-gray-300 text-[9px] rounded px-1 py-0.5 cursor-pointer focus:outline-none focus:border-blue-500"
                title="Injection mode: how this skill is included in the prompt">
                <option value="auto" ${injMode === 'auto' ? 'selected' : ''}>Auto</option>
                <option value="inline" ${injMode === 'inline' ? 'selected' : ''}>Inline</option>
                <option value="catalog" ${injMode === 'catalog' ? 'selected' : ''}>Catalog</option>
            </select>`;

            html += `
                <div class="bg-slate-800/50 border border-blue-600/20 rounded-lg p-3 ${!isEnabled ? 'opacity-50' : ''}" data-skill-id="${skill.id}">
                    <div class="flex items-center justify-between mb-1">
                        <div class="flex items-center gap-1.5 flex-wrap">
                            <i class="fa-solid fa-puzzle-piece text-blue-400 text-sm"></i>
                            <span class="text-sm font-semibold text-blue-200">${name}</span>
                            ${_skillSourceBadge(skill.source)}
                            ${_skillOriginBadge(origin)}
                            ${activationBadge}
                            ${fileBadge}
                            ${injModeSelect}
                        </div>
                        <div class="flex items-center gap-1.5">
                            ${actionButtons}
                        </div>
                    </div>
                    ${desc ? '<p class="text-[11px] text-gray-400 ml-5 mb-1">' + desc + '</p>' : ''}
                    ${toolChips ? '<div class="flex flex-wrap gap-1 ml-5">' + toolChips + '</div>' : ''}
                </div>`;
        });
        return html;
    }

    _fetchAndRenderSkills();

    const tabs = [
        { id: 'my-skills', label: 'User Skills', icon: 'fa-puzzle-piece', countId: 'skills-count-badge', initCount: '\u2026' },
        { id: 'skill-store', label: 'Skill Store', icon: 'fa-store', countId: null, initCount: null },
        { id: 'quarantine', label: 'Quarantine', icon: 'fa-shield-halved', countId: null, initCount: null },
    ];
    const tabHtml = tabs.map(t => {
        const active = window._skillsActiveTab === t.id;
        const countBadge = t.countId ? `<span id="${t.countId}" class="text-[9px] bg-slate-700 text-gray-400 px-1.5 py-0.5 rounded-full ml-1">${t.initCount}</span>` : '';
        return `<button onclick="_switchSkillsTab('${t.id}')" class="px-3 py-1.5 text-xs rounded-md transition-colors flex items-center gap-1.5 ${active ? 'bg-blue-600/30 text-blue-300 border border-blue-500/30' : 'text-gray-400 hover:text-gray-200 hover:bg-slate-700/30'}">`
            + `<i class="fa-solid ${t.icon} text-[10px]"></i> ${t.label}${countBadge}</button>`;
    }).join('');

    const storeSearchVal = (window._skillsStoreQuery || '').replace(/"/g, '&quot;').replace(/</g, '&lt;');
    const storeHtml = `
        <div class="space-y-3" id="skill-store-content">
            <div class="flex gap-2">
                <div class="relative flex-1">
                    <i class="fa-solid fa-search absolute left-3 top-1/2 -translate-y-1/2 text-gray-500 text-xs pointer-events-none"></i>
                    <input type="text" id="skill-store-search" value="${storeSearchVal}" placeholder="Search community skills..."
                        class="w-full bg-[#1e1e1e] border border-blue-500/20 rounded-lg pl-9 pr-3 py-2 text-sm text-gray-200 focus:outline-none focus:border-blue-500 transition-colors"
                        oninput="_onStoreSearchInput(this.value)">
                </div>
                ${window._skillsStoreQuery ? '<button onclick="_clearStoreSearch()" class="text-gray-400 hover:text-gray-200 px-2 py-2 text-xs" title="Clear search"><i class="fa-solid fa-xmark"></i></button>' : ''}
            </div>
            <div id="skill-store-results" class="space-y-2"></div>
            <div id="skill-store-pagination" class="flex items-center justify-between text-xs text-gray-500"></div>
        </div>`;

    const quarantineHtml = `
        <div class="space-y-3" id="quarantine-content">
            <div id="quarantine-list" class="space-y-2">
                <p class="text-xs text-gray-500 text-center py-4"><i class="fa-solid fa-shield-halved text-lg mb-2 block text-gray-600"></i>No skills in quarantine.<br>Downloaded and imported skills appear here for security review.</p>
            </div>
        </div>`;

    container.innerHTML = `
        <div class="space-y-4">
            <div class="flex items-center justify-between">
                <h4 class="text-sm font-bold text-blue-300 flex items-center gap-2">
                    <i class="fa-solid fa-puzzle-piece"></i> Skills` + window._infoTip("Reusable skill modules (AgentSkills standard). Portable instruction blocks that teach the AI specific behaviors. Author new skills or import from SKILL.md format.") + `
                    <span class="text-[10px] bg-blue-600/30 text-blue-200 px-2 py-0.5 rounded-full">AgentSkills</span>
                </h4>
                <label class="flex items-center gap-2 text-xs text-gray-400">
                    <span>Enabled</span>
                    <input type="checkbox" id="cust-skills-enabled" ${skills.enabled ? 'checked' : ''} class="w-4 h-4">
                </label>
            </div>

            <div class="flex gap-1 bg-slate-800/30 p-1 rounded-lg">
                ${tabHtml}
            </div>

            <div id="skills-tab-my-skills" class="${window._skillsActiveTab === 'my-skills' ? '' : 'hidden'}">
                <div class="space-y-2" id="skills-list"><p class="text-xs text-gray-500 text-center py-3 animate-pulse"><i class="fa-solid fa-spinner fa-spin mr-1"></i>Loading skills\u2026</p></div>
                <div id="skill-form-area" class="mt-3"></div>
                <div class="flex gap-2 mt-3">
                    <button onclick="showAddSkillForm()" class="bg-blue-600 hover:bg-blue-500 text-white px-3 py-2 rounded-lg text-sm transition-colors flex items-center gap-1.5">
                        <i class="fa-solid fa-plus"></i> Add Skill
                    </button>
                    <button onclick="showImportSkillForm()" class="bg-cyan-600 hover:bg-cyan-500 text-white px-3 py-2 rounded-lg text-sm transition-colors flex items-center gap-1.5">
                        <i class="fa-solid fa-file-import"></i> Import SKILL.md
                    </button>
                </div>
                <div class="flex justify-end mt-3">
                    <button onclick="saveSkillsSection()" class="bg-blue-600 hover:bg-blue-500 text-white px-4 py-2 rounded-lg text-sm font-medium transition-colors flex items-center gap-2">
                        <i class="fa-solid fa-save"></i> Save Skills
                    </button>
                </div>
            </div>

            <div id="skills-tab-skill-store" class="${window._skillsActiveTab === 'skill-store' ? '' : 'hidden'}">
                ${storeHtml}
            </div>

            <div id="skills-tab-quarantine" class="${window._skillsActiveTab === 'quarantine' ? '' : 'hidden'}">
                ${quarantineHtml}
            </div>
        </div>
    `;

    if (window._skillsActiveTab === 'quarantine') window._loadQuarantineList();
}

function _switchSkillsTab(tabId) {
    window._skillsActiveTab = tabId;
    ['my-skills', 'skill-store', 'quarantine'].forEach(id => {
        const el = document.getElementById('skills-tab-' + id);
        if (el) el.classList.toggle('hidden', id !== tabId);
    });
    const container = document.querySelector('#cust-section-skills');
    if (container) renderSkillsEditor(container);
    if (tabId === 'skill-store' && !window._skillsStoreLoaded) {
        window._loadSkillStore(window._skillsStorePage);
    }
    if (tabId === 'quarantine') {
        window._loadQuarantineList();
    }
}

// ---- Promote inline skill to file package ----
async function _promoteSkillToFile(skillId) {
    let message = '';
    const done = await window.SettingsDialog.confirm({
        title: 'Turn this skill into a file package?',
        message: 'It moves out of customizations.json into .pinpals/skills/' + skillId + '/SKILL.md in this project.',
        confirmLabel: 'Convert',
        busyLabel: 'Converting...',
        action: async function () {
            const resp = await fetch('/api/skills/promote-to-file', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ skill_id: skillId }) });
            const data = await resp.json();
            if (!data.ok) throw new Error(data.message || data.error || 'The skill was not converted.');
            message = data.message || '';
        }
    });
    if (!done) return;
    if (typeof window.showToast === 'function') window.showToast(message || 'Skill converted', 'success');
    window.loadCustomizations();
}

// ================================================================
// WINDOW EXPOSURE
// ================================================================
window._skillScanBadge = _skillScanBadge;
window._llmVerdictBadge = _llmVerdictBadge;
window._llmReviewBlock = _llmReviewBlock;
window._skillSourceBadge = _skillSourceBadge;
window._skillOriginBadge = _skillOriginBadge;
window.renderSkillsEditor = renderSkillsEditor;
window._switchSkillsTab = _switchSkillsTab;
window._promoteSkillToFile = _promoteSkillToFile;

// ================================================================
// EXPORTS
// ================================================================
export {
    renderSkillsEditor,
    _switchSkillsTab,
    _skillScanBadge,
    _llmVerdictBadge,
    _llmReviewBlock,
    _skillSourceBadge,
    _skillOriginBadge,
    _promoteSkillToFile,
};
