// js/components/settings-tabs/skills-crud.js
// T6.3b: Skill CRUD forms, import, toggle, save
// Extracted from index.html (Phase 45 M13)

function showAddSkillForm(editIdx) {
    const area = document.getElementById('skill-form-area');
    if (!area) return;
    const isEdit = typeof editIdx === 'number';
    const skill = isEdit ? (window.customizations.skills?.items?.[editIdx] || {}) : {};
    const esc = s => (s || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
    const escAttr = s => (s || '').replace(/"/g, '&quot;');
    const nameVal = escAttr(skill.name);
    const descVal = escAttr(skill.description);
    const instrVal = esc(skill.instructions);
    const tagsVal = escAttr((skill.tags || []).join(', '));
    const toolsVal = escAttr((skill.required_tools || []).join(', '));
    const versionVal = escAttr(skill.version || '1.0');
    const authorVal = escAttr(skill.author);

    area.innerHTML = `
        <div class="bg-slate-800/70 border border-blue-500/30 rounded-lg p-4 space-y-3">
            <h5 class="text-sm font-bold text-blue-300"><i class="fa-solid fa-${isEdit ? 'pen' : 'plus'} mr-1"></i> ${isEdit ? 'Edit' : 'New'} Skill</h5>
            <p class="text-[10px] text-gray-500">Uses the <a href="https://github.com/anthropics/anthropic-cookbook/blob/main/misc/prompt_caching_with_tool_use.ipynb" target="_blank" class="text-blue-500 hover:text-blue-400">AgentSkills / SKILL.md</a> standard format.</p>
            <div class="grid grid-cols-2 gap-3">
                <div>
                    <label class="text-xs text-gray-400 block mb-1">Name <span class="text-red-400">*</span></label>
                    <input type="text" id="skill-form-name" value="${nameVal}" placeholder="e.g. explain-code"
                        class="w-full bg-[#1e1e1e] border border-blue-500/30 rounded px-3 py-2 text-sm text-blue-200 focus:outline-none focus:border-blue-500">
                </div>
                <div>
                    <label class="text-xs text-gray-400 block mb-1">Description</label>
                    <input type="text" id="skill-form-desc" value="${descVal}" placeholder="Short description of what this skill does"
                        class="w-full bg-[#1e1e1e] border border-blue-500/30 rounded px-3 py-2 text-sm text-gray-300 focus:outline-none focus:border-blue-500">
                </div>
            </div>
            <div class="grid grid-cols-2 gap-3">
                <div>
                    <label class="text-xs text-gray-400 block mb-1">Version</label>
                    <input type="text" id="skill-form-version" value="${versionVal}" placeholder="1.0"
                        class="w-full bg-[#1e1e1e] border border-blue-500/30 rounded px-3 py-2 text-sm text-gray-300 focus:outline-none focus:border-blue-500">
                </div>
                <div>
                    <label class="text-xs text-gray-400 block mb-1">Author</label>
                    <input type="text" id="skill-form-author" value="${authorVal}" placeholder="Name or handle"
                        class="w-full bg-[#1e1e1e] border border-blue-500/30 rounded px-3 py-2 text-sm text-gray-300 focus:outline-none focus:border-blue-500">
                </div>
            </div>
            <div class="grid grid-cols-2 gap-3">
                <div>
                    <label class="text-xs text-gray-400 block mb-1">Tags <span class="text-gray-600">(comma-separated)</span></label>
                    <input type="text" id="skill-form-tags" value="${tagsVal}" placeholder="e.g. coding, review, python"
                        class="w-full bg-[#1e1e1e] border border-blue-500/30 rounded px-3 py-2 text-sm text-gray-300 focus:outline-none focus:border-blue-500">
                </div>
                <div>
                    <label class="text-xs text-gray-400 block mb-1">Required Tools <span class="text-gray-600">(comma-separated)</span></label>
                    <input type="text" id="skill-form-tools" value="${toolsVal}" placeholder="e.g. read_file, write_file, web_search"
                        class="w-full bg-[#1e1e1e] border border-blue-500/30 rounded px-3 py-2 text-sm text-gray-300 focus:outline-none focus:border-blue-500">
                </div>
            </div>
            <div>
                <label class="text-xs text-gray-400 block mb-1">Instructions <span class="text-red-400">*</span> <span class="text-gray-600">(the main body of the SKILL.md)</span></label>
                <textarea id="skill-form-instructions" rows="8" placeholder="# Skill Name\n\nInstructions that teach the AI a specific behavior.\n\n## When to use\n- Describe the trigger conditions\n\n## Steps\n1. First step...\n2. Second step..."
                    class="w-full bg-[#1e1e1e] border border-blue-500/30 rounded-lg px-3 py-2 text-sm text-blue-100 font-mono focus:outline-none focus:border-blue-500 resize-y">${instrVal}</textarea>
            </div>
            <div class="flex gap-2 justify-end">
                <button onclick="document.getElementById('skill-form-area').innerHTML=''" class="text-gray-400 hover:text-gray-200 px-3 py-1.5 text-sm rounded transition-colors">Cancel</button>
                <button onclick="confirmAddSkill(${isEdit ? editIdx : -1})" class="bg-blue-600 hover:bg-blue-500 text-white px-4 py-1.5 text-sm rounded-lg transition-colors">
                    ${isEdit ? 'Update' : 'Add'} Skill
                </button>
            </div>
        </div>`;
}

function showImportSkillForm() {
    const area = document.getElementById('skill-form-area');
    if (!area) return;

    area.innerHTML = `
        <div class="bg-slate-800/70 border border-cyan-500/30 rounded-lg p-4 space-y-3">
            <h5 class="text-sm font-bold text-cyan-300"><i class="fa-solid fa-file-import mr-1"></i> Import SKILL.md</h5>
            <p class="text-xs text-gray-400">Paste the contents of a SKILL.md file (with or without YAML frontmatter). Compatible with Claude Code and community SKILL.md format.</p>
            <textarea id="skill-import-raw" rows="8" placeholder="---\nname: explain-code\ndescription: Explains code with diagrams\n---\nWhen explaining code, always include:\n1. Start with an analogy..."
                class="w-full bg-[#1e1e1e] border border-cyan-500/30 rounded-lg px-3 py-2 text-sm text-cyan-100 font-mono focus:outline-none focus:border-cyan-500 resize-y"></textarea>
            <div id="skill-import-preview" class="hidden bg-black/30 rounded-lg p-3 text-xs space-y-1"></div>
            <div class="flex gap-2 justify-end">
                <button onclick="document.getElementById('skill-form-area').innerHTML=''" class="text-gray-400 hover:text-gray-200 px-3 py-1.5 text-sm rounded transition-colors">Cancel</button>
                <button onclick="previewImportSkill()" class="bg-slate-600 hover:bg-slate-500 text-white px-4 py-1.5 text-sm rounded-lg transition-colors">
                    <i class="fa-solid fa-eye mr-1"></i> Preview
                </button>
                <button onclick="confirmImportSkill()" class="bg-cyan-600 hover:bg-cyan-500 text-white px-4 py-1.5 text-sm rounded-lg transition-colors">
                    <i class="fa-solid fa-file-import mr-1"></i> Import
                </button>
            </div>
        </div>`;
}

function parseSkillMd(raw) {
    const trimmed = raw.trim();
    let name = '', description = '', instructions = '';

    const fmMatch = trimmed.match(/^---\s*\n([\s\S]*?)\n---\s*\n?([\s\S]*)$/);
    if (fmMatch) {
        const frontmatter = fmMatch[1];
        instructions = fmMatch[2].trim();

        frontmatter.split('\n').forEach(line => {
            const kv = line.match(/^\s*(\w[\w-]*)\s*:\s*(.+)\s*$/);
            if (kv) {
                const key = kv[1].toLowerCase().replace(/-/g, '_');
                const val = kv[2].trim().replace(/^["']|["']$/g, '');
                if (key === 'name') name = val;
                else if (key === 'description') description = val;
            }
        });
    } else {
        instructions = trimmed;
        const heading = trimmed.match(/^#\s+(.+)/m);
        if (heading) name = heading[1].trim();
    }

    return { name, description, instructions };
}

function previewImportSkill() {
    const raw = document.getElementById('skill-import-raw')?.value || '';
    if (!raw.trim()) { window.showNotification('Paste SKILL.md content first', 'warning'); return; }

    const parsed = parseSkillMd(raw);
    const preview = document.getElementById('skill-import-preview');
    if (!preview) return;

    const esc = s => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
    preview.innerHTML = `
        <div class="text-cyan-300 font-semibold">Name: <span class="text-white">${esc(parsed.name || '(none)')}</span></div>
        <div class="text-cyan-300 font-semibold">Description: <span class="text-gray-300">${esc(parsed.description || '(none)')}</span></div>
        <div class="text-cyan-300 font-semibold mt-1">Instructions:</div>
        <pre class="text-gray-300 whitespace-pre-wrap text-[11px] mt-1 max-h-32 overflow-y-auto">${esc(parsed.instructions.substring(0, 500))}${parsed.instructions.length > 500 ? '...' : ''}</pre>`;
    preview.classList.remove('hidden');
}

function confirmImportSkill() {
    const raw = document.getElementById('skill-import-raw')?.value || '';
    if (!raw.trim()) { window.showNotification('Paste SKILL.md content first', 'warning'); return; }

    const parsed = parseSkillMd(raw);
    if (!parsed.name) {
        parsed.name = 'imported-skill-' + Date.now().toString(36);
    }

    if (!window.customizations.skills) window.customizations.skills = { enabled: true, items: [] };
    if (!window.customizations.skills.items) window.customizations.skills.items = [];

    window.customizations.skills.items.push({
        id: 'skill-' + Date.now().toString(36) + '-' + Math.random().toString(36).substring(2, 6),
        name: parsed.name,
        description: parsed.description,
        instructions: parsed.instructions,
        enabled: true,
        source: 'imported',
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
    });

    window.showNotification('Skill imported: ' + parsed.name, 'success');
    window.renderCustomizationsContent();
}

function confirmAddSkill(editIdx) {
    const name = document.getElementById('skill-form-name')?.value?.trim() || '';
    const desc = document.getElementById('skill-form-desc')?.value?.trim() || '';
    const instructions = document.getElementById('skill-form-instructions')?.value?.trim() || '';
    const version = document.getElementById('skill-form-version')?.value?.trim() || '1.0';
    const author = document.getElementById('skill-form-author')?.value?.trim() || '';
    const tagsRaw = document.getElementById('skill-form-tags')?.value?.trim() || '';
    const toolsRaw = document.getElementById('skill-form-tools')?.value?.trim() || '';
    const tags = tagsRaw ? tagsRaw.split(',').map(t => t.trim()).filter(Boolean) : [];
    const required_tools = toolsRaw ? toolsRaw.split(',').map(t => t.trim()).filter(Boolean) : [];

    if (!name) { window.showNotification('Skill name is required', 'error'); return; }
    if (!instructions) { window.showNotification('Skill instructions are required', 'error'); return; }

    if (!window.customizations.skills) window.customizations.skills = { enabled: true, items: [] };
    if (!window.customizations.skills.items) window.customizations.skills.items = [];

    const now = new Date().toISOString();

    if (editIdx >= 0 && editIdx < window.customizations.skills.items.length) {
        const existing = window.customizations.skills.items[editIdx];
        existing.name = name;
        existing.description = desc;
        existing.instructions = instructions;
        existing.version = version;
        existing.author = author;
        existing.tags = tags;
        existing.required_tools = required_tools;
        existing.updated_at = now;
    } else {
        window.customizations.skills.items.push({
            id: 'skill-' + Date.now().toString(36) + '-' + Math.random().toString(36).substring(2, 6),
            name: name,
            description: desc,
            instructions: instructions,
            version: version,
            author: author,
            tags: tags,
            required_tools: required_tools,
            enabled: true,
            source: 'user',
            created_at: now,
            updated_at: now,
        });
    }

    window.renderCustomizationsContent();
}

function editSkill(idx) { showAddSkillForm(idx); }

async function removeSkill(idx) {
    if (!window.customizations.skills?.items) return;
    const skill = window.customizations.skills.items[idx];
    if (!(await window.SettingsDialog.confirm({
        danger: true,
        title: 'Delete the "' + (skill?.name || 'Unnamed') + '" skill?',
        consequence: 'The skill and its instructions leave your skills list.',
        confirmLabel: 'Delete skill',
        cancelLabel: 'Keep skill'
    }))) return;
    window.customizations.skills.items.splice(idx, 1);
    window.renderCustomizationsContent();
}

function toggleSkillEnabled(idx, checked) {
    if (!window.customizations.skills?.items?.[idx]) return;
    window.customizations.skills.items[idx].enabled = checked;
    window.renderCustomizationsContent();
}

// H2 Fix: Set injection mode for a skill via API
async function _setSkillInjectionMode(skillId, mode) {
    try {
        const res = await fetch('/api/skills/injection-mode', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ skill_id: skillId, mode: mode }),
        });
        const data = await res.json();
        if (data.ok) {
            window.showNotification(`Injection mode set to "${mode}" for skill`, 'success');
        } else {
            window.showNotification(data.error || 'Failed to set injection mode', 'error');
        }
    } catch (e) {
        console.error('[Skills] Failed to set injection mode:', e);
        window.showNotification('Failed to set injection mode: ' + e.message, 'error');
    }
}

async function saveSkillsSection() {
    const skills = window.customizations.skills || { enabled: true, items: [] };
    const enabled = document.getElementById('cust-skills-enabled')?.checked ?? true;
    const ok = await window.saveCustomizationsSection('skills', { enabled, items: skills.items || [] });
    if (ok && window.customizations) {
        window.customizations.skills.enabled = enabled;
    }
}

// ================================================================
// WINDOW EXPOSURE
// ================================================================
window.showAddSkillForm = showAddSkillForm;
window.showImportSkillForm = showImportSkillForm;
window.parseSkillMd = parseSkillMd;
window.previewImportSkill = previewImportSkill;
window.confirmImportSkill = confirmImportSkill;
window.confirmAddSkill = confirmAddSkill;
window.editSkill = editSkill;
window.removeSkill = removeSkill;
window.toggleSkillEnabled = toggleSkillEnabled;
window._setSkillInjectionMode = _setSkillInjectionMode;
window.saveSkillsSection = saveSkillsSection;

// ================================================================
// EXPORTS
// ================================================================
export {
    showAddSkillForm,
    showImportSkillForm,
    parseSkillMd,
    confirmAddSkill,
    editSkill,
    removeSkill,
    toggleSkillEnabled,
    saveSkillsSection,
};
