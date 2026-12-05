// js/components/settings-tabs/memories-learning-editor.js
// T6.3a: Governed Memories (Phase 17) + Continuous Learning (Phase 19) extracted from index.html

// ================================================================
// PHASE 17: GOVERNED MEMORIES EDITOR
// ================================================================

let _p17MemoriesCache = null;
let _p17AuditCache = null;
window._p17ShowAudit = false;

const _p17CategoryMeta = {
    user_preference: { label: 'Preference', icon: '⚙️', color: 'amber' },
    project_fact: { label: 'Project Fact', icon: '📋', color: 'blue' },
    workflow: { label: 'Workflow', icon: '🔄', color: 'emerald' },
    constraint: { label: 'Constraint', icon: '🚫', color: 'red' },
};

async function loadGovernedMemories() {
    try {
        const res = await fetch('/api/memories');
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = await res.json();
        if (data.ok) _p17MemoriesCache = data.memories;
        return _p17MemoriesCache;
    } catch (e) {
        console.error('[Phase 17] Failed to load memories:', e);
        return null;
    }
}

async function loadMemoryAudit() {
    try {
        const res = await fetch('/api/memories/audit');
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = await res.json();
        if (data.ok) _p17AuditCache = data.entries;
        return _p17AuditCache;
    } catch (e) {
        console.error('[Phase 17] Failed to load audit:', e);
        return null;
    }
}

// The container each editor was last drawn into. Settings mounts these
// editors in its own panel, so a refresh goes back there, not to an id.
let _p17Host = null;
let _p19Host = null;
const _LEGACY_HOST_ID = 'customizations-section-content';

function _hostOr(host) {
    if (host && host.isConnected !== false) return host;
    return document.getElementById(_LEGACY_HOST_ID);
}

function _p17Refresh() {
    const host = _hostOr(_p17Host);
    return host ? renderMemoriesEditor(host) : Promise.resolve();
}

function _p19Refresh() {
    const host = _hostOr(_p19Host);
    return host ? renderLearningEditor(host) : Promise.resolve();
}

async function renderMemoriesEditor(container) {
    if (!container) return;
    _p17Host = container;
    const memories = await loadGovernedMemories();
    if (!memories) {
        container.innerHTML = '<p class="text-red-400 text-sm">Failed to load memories. Check server connection.</p>';
        return;
    }
    const items = memories.items || [];
    const version = memories.version || 1;

    let itemsHtml = '';
    items.forEach((item, idx) => {
        const cat = _p17CategoryMeta[item.category] || { label: item.category, icon: '❓', color: 'gray' };
        const text = (item.text || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
        const source = item.created_by === 'ai' ? '<span class="text-[9px] bg-violet-700/50 text-violet-300 px-1.5 py-0.5 rounded">AI</span>' :
            '<span class="text-[9px] bg-slate-600/50 text-gray-300 px-1.5 py-0.5 rounded">User</span>';
        const enabledChecked = item.enabled !== false ? 'checked' : '';
        itemsHtml += `
                    <div class="bg-[#1a1a2e] border border-purple-500/10 rounded-lg p-3 space-y-2 group">
                        <div class="flex items-center gap-2 flex-wrap">
                            <span class="text-[10px] bg-${cat.color}-700/30 text-${cat.color}-300 px-2 py-0.5 rounded-full">${cat.icon} ${cat.label}</span>
                            ${source}
                            <span class="text-[9px] text-gray-500 ml-auto">${item.id || ''}</span>
                        </div>
                        <textarea id="p17-mem-text-${idx}" rows="2"
                            class="w-full bg-[#12121a] border border-purple-500/15 rounded px-2 py-1.5 text-purple-200 text-sm font-mono focus:outline-none focus:border-purple-500 resize-y">${text}</textarea>
                        <div class="flex items-center gap-3">
                            <select id="p17-mem-cat-${idx}" class="bg-[#12121a] border border-purple-500/15 rounded px-2 py-1 text-xs text-gray-300">
                                <option value="user_preference" ${item.category === 'user_preference' ? 'selected' : ''}>⚙️ Preference</option>
                                <option value="project_fact" ${item.category === 'project_fact' ? 'selected' : ''}>📋 Project Fact</option>
                                <option value="workflow" ${item.category === 'workflow' ? 'selected' : ''}>🔄 Workflow</option>
                                <option value="constraint" ${item.category === 'constraint' ? 'selected' : ''}>🚫 Constraint</option>
                            </select>
                            <label class="flex items-center gap-1 text-[10px] text-gray-400">
                                <input type="checkbox" ${enabledChecked} id="p17-mem-enabled-${idx}" class="w-3 h-3"> On
                            </label>
                            <button onclick="p17SaveMemoryItem(${idx})" class="text-[10px] text-purple-400 hover:text-purple-300 transition-colors" title="Save changes">
                                <i class="fa-solid fa-floppy-disk"></i> Save
                            </button>
                            <button onclick="p17DeleteMemoryItem('${item.id}', ${version})" class="text-[10px] text-red-400 hover:text-red-300 opacity-0 group-hover:opacity-100 transition-all" title="Delete">
                                <i class="fa-solid fa-trash-can"></i>
                            </button>
                        </div>
                    </div>`;
    });

    const auditHtml = window._p17ShowAudit ? await _p17BuildAuditHtml() : '';

    container.innerHTML = `
                <div class="space-y-4">
                    <div class="flex items-center justify-between">
                        <h4 class="text-sm font-bold text-purple-300 flex items-center gap-2">
                            <i class="fa-solid fa-brain"></i> Governed Memories` + window._infoTip("Persistent memories the AI can reference across conversations. The AI can propose new memories, but they always require explicit user approval before being saved. Categorize as preferences, project facts, workflows, or constraints.") + `
                            <span class="text-[10px] bg-slate-700 text-gray-400 px-2 py-0.5 rounded-full">${items.length} items · v${version}</span>
                        </h4>
                        <div class="flex items-center gap-2">
                            <button onclick="p17UndoLast()" class="text-[10px] bg-slate-700 hover:bg-slate-600 text-gray-300 px-2 py-1 rounded transition-colors" title="Undo last change">
                                <i class="fa-solid fa-rotate-left"></i> Undo
                            </button>
                            <button onclick="window._p17ShowAudit=!window._p17ShowAudit;window._p17Refresh()" class="text-[10px] bg-slate-700 hover:bg-slate-600 text-gray-300 px-2 py-1 rounded transition-colors">
                                <i class="fa-solid fa-clock-rotate-left"></i> ${window._p17ShowAudit ? 'Hide' : 'Show'} Audit
                            </button>
                        </div>
                    </div>
                    <p class="text-[11px] text-gray-500">AI-proposed memories require approval. User-created memories are saved directly. All changes are audited and reversible.</p>
                    <div class="space-y-2" id="p17-memories-list">
                        ${itemsHtml || '<p class="text-xs text-gray-500 italic py-2">No memories yet. Add one below or ask the AI to remember something.</p>'}
                    </div>
                    <div class="border border-purple-500/20 rounded-lg p-3 space-y-2 bg-[#12121a]">
                        <div class="flex gap-2">
                            <select id="p17-new-category" class="bg-[#1a1a2e] border border-purple-500/20 rounded px-2 py-1.5 text-xs text-gray-300">
                                <option value="user_preference">⚙️ Preference</option>
                                <option value="project_fact">📋 Project Fact</option>
                                <option value="workflow">🔄 Workflow</option>
                                <option value="constraint">🚫 Constraint</option>
                            </select>
                        </div>
                        <div class="flex gap-2">
                            <input type="text" id="p17-new-text" placeholder="Add a new memory..."
                                class="flex-1 bg-[#1a1a2e] border border-purple-500/20 rounded-lg px-3 py-2 text-sm text-gray-200 focus:outline-none focus:border-purple-500"
                                onkeydown="if(event.key==='Enter'){p17AddMemory();event.preventDefault();}">
                            <button onclick="p17AddMemory()" class="bg-purple-600 hover:bg-purple-500 text-white px-3 py-2 rounded-lg text-sm transition-colors">
                                <i class="fa-solid fa-plus"></i>
                            </button>
                        </div>
                    </div>
                    ${auditHtml}
                </div>`;
}

async function _p17BuildAuditHtml() {
    const entries = await loadMemoryAudit();
    if (!entries || entries.length === 0) return '<p class="text-xs text-gray-500 italic mt-2">No audit entries.</p>';
    let rows = '';
    entries.slice(0, 20).forEach(e => {
        const ts = e.ts ? new Date(e.ts).toLocaleString() : '?';
        const actionColor = e.action === 'create' ? 'emerald' : e.action === 'update' ? 'amber' : e.action === 'delete' ? 'red' : 'blue';
        const actorBadge = e.actor === 'ai' ? '🤖' : e.actor === 'system' ? '↩️' : '👤';
        const preview = e.after?.text || e.before?.text || '';
        const shortPreview = preview.length > 60 ? preview.slice(0, 60) + '…' : preview;
        rows += `<tr class="border-b border-gray-800/50">
                    <td class="px-2 py-1 text-[10px] text-gray-500 whitespace-nowrap">${ts}</td>
                    <td class="px-2 py-1 text-[10px]">${actorBadge}</td>
                    <td class="px-2 py-1"><span class="text-[10px] text-${actionColor}-400">${e.action}</span></td>
                    <td class="px-2 py-1 text-[10px] text-gray-400 max-w-[200px] truncate">${shortPreview.replace(/</g, '&lt;')}</td>
                </tr>`;
    });
    return `
                <div class="mt-3 border border-slate-700 rounded-lg overflow-hidden">
                    <div class="bg-slate-800/50 px-3 py-1.5 text-[11px] font-bold text-gray-400"><i class="fa-solid fa-clock-rotate-left mr-1"></i> Audit Log (last 20)</div>
                    <table class="w-full"><tbody>${rows}</tbody></table>
                </div>`;
}

async function p17AddMemory() {
    const textEl = document.getElementById('p17-new-text');
    const catEl = document.getElementById('p17-new-category');
    if (!textEl || !textEl.value.trim()) return;
    try {
        const res = await fetch('/api/memories', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                action: 'create',
                item: { category: catEl?.value || 'user_preference', text: textEl.value.trim(), enabled: true },
                expected_version: _p17MemoriesCache?.version,
            }),
        });
        const data = await res.json();
        if (data.ok) {
            textEl.value = '';
            window.showToast('Memory created', 'success');
            window._p17Refresh();
        } else {
            window.showToast(data.message || data.error || 'Failed', 'error');
            if (data.error === 'version_conflict') window._p17Refresh();
        }
    } catch (e) { window.showToast('Network error: ' + e.message, 'error'); }
}

async function p17SaveMemoryItem(idx) {
    if (!_p17MemoriesCache?.items?.[idx]) return;
    const item = _p17MemoriesCache.items[idx];
    const textEl = document.getElementById(`p17-mem-text-${idx}`);
    const catEl = document.getElementById(`p17-mem-cat-${idx}`);
    const enabledEl = document.getElementById(`p17-mem-enabled-${idx}`);
    if (!textEl) return;
    try {
        const res = await fetch('/api/memories', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                action: 'update',
                memory_id: item.id,
                item: { text: textEl.value.trim(), category: catEl?.value, enabled: enabledEl?.checked ?? true },
                expected_version: _p17MemoriesCache?.version,
            }),
        });
        const data = await res.json();
        if (data.ok) {
            window.showToast('Memory updated', 'success');
            window._p17Refresh();
        } else {
            window.showToast(data.message || data.error || 'Failed', 'error');
            if (data.error === 'version_conflict') window._p17Refresh();
        }
    } catch (e) { window.showToast('Network error: ' + e.message, 'error'); }
}

async function p17DeleteMemoryItem(memoryId, version) {
    const memory = (_p17MemoriesCache?.items || []).find((m) => m.id === memoryId);
    if (!(await window.SettingsDialog.confirm({
        danger: true,
        eyebrow: 'Undo can bring it back',
        title: 'Delete this memory?',
        message: memory && memory.text ? '"' + memory.text + '"' : '',
        consequence: 'The assistant stops using this memory in new chats. Undo last change, at the top of Memories, brings it back.',
        confirmLabel: 'Delete memory',
        cancelLabel: 'Keep memory'
    }))) return;
    try {
        const res = await fetch('/api/memories', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ action: 'delete', memory_id: memoryId, item: { id: memoryId }, expected_version: version }),
        });
        const data = await res.json();
        if (data.ok) {
            window.showToast('Memory deleted', 'success');
            window._p17Refresh();
        } else { window.showToast(data.message || data.error || 'Failed', 'error'); }
    } catch (e) { window.showToast('Network error: ' + e.message, 'error'); }
}

async function p17UndoLast() {
    if (!(await window.SettingsDialog.confirm({
        title: 'Undo the last memory change?',
        message: 'The most recent add, edit or delete in Memories is reversed.',
        confirmLabel: 'Undo change'
    }))) return;
    try {
        const res = await fetch('/api/memories/undo', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({}),
        });
        const data = await res.json();
        if (data.ok) {
            window.showToast(`Undo: ${data.message}`, 'success');
            window._p17Refresh();
        } else { window.showToast(data.message || data.error || 'Undo failed', 'error'); }
    } catch (e) { window.showToast('Network error: ' + e.message, 'error'); }
}

// ================================================================
// PHASE 19: CONTINUOUS LEARNING EDITOR
// ================================================================

let _p19LearningCache = null;
let _p19AuditCache = null;
window._p19ShowAudit = false;

async function loadLearningStore() {
    try {
        const res = await fetch('/api/learning');
        if (!res.ok) throw new Error('HTTP ' + res.status);
        const data = await res.json();
        if (data.ok) _p19LearningCache = data.learning;
        return _p19LearningCache;
    } catch (e) {
        console.error('[Phase 19] Failed to load learning store:', e);
        return null;
    }
}

async function loadLearningAudit() {
    try {
        const res = await fetch('/api/learning/audit');
        if (!res.ok) throw new Error('HTTP ' + res.status);
        const data = await res.json();
        if (data.ok) _p19AuditCache = data.entries;
        return _p19AuditCache;
    } catch (e) {
        console.error('[Phase 19] Failed to load learning audit:', e);
        return null;
    }
}

async function renderLearningEditor(container) {
    if (!container) return;
    _p19Host = container;
    var scrollParent = document.getElementById('settings-content');
    var savedScroll = scrollParent ? scrollParent.scrollTop : 0;
    container.innerHTML = '<div class="flex items-center justify-center py-8"><i class="fa-solid fa-spinner fa-spin text-emerald-400 mr-2"></i> Loading Learning Store...</div>';
    const learning = await loadLearningStore();
    if (!learning) {
        container.innerHTML = '<p class="text-red-400 text-sm">Failed to load learning store. Check server connection.</p>';
        return;
    }
    const items = learning.items || [];
    const version = learning.version || 1;
    let itemsHtml = '';
    items.forEach(function (item, idx) {
        var title = (item.title || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
        var text = (item.text || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
        var tagBadges = (item.tags || []).map(function (t) { return '<span class="text-[9px] bg-emerald-700/30 text-emerald-300 px-1.5 py-0.5 rounded">' + t + '</span>'; }).join(' ');
        var source = item.source === 'ai' ? '<span class="text-[9px] bg-violet-700/50 text-violet-300 px-1.5 py-0.5 rounded">AI</span>' : '<span class="text-[9px] bg-slate-600/50 text-gray-300 px-1.5 py-0.5 rounded">User</span>';
        var isEnabled = item.enabled !== false;
        var enabledChecked = isEnabled ? 'checked' : '';
        var cardOpacity = isEnabled ? '' : ' opacity-50';
        var cardBorder = isEnabled ? 'border-emerald-500/10' : 'border-gray-700/30';
        var disabledBadge = isEnabled ? '' : ' <span class="text-[9px] bg-gray-700/60 text-gray-400 px-1.5 py-0.5 rounded">DISABLED — not injected</span>';
        itemsHtml += '<div class="bg-[#1a1a2e] border ' + cardBorder + ' rounded-lg p-3 space-y-2 group' + cardOpacity + '">'
            + '<div class="flex items-center gap-2 flex-wrap">' + source + disabledBadge + ' <span class="font-semibold text-emerald-200 text-xs">' + title + '</span><span class="text-[9px] text-gray-500 ml-auto">' + (item.id || '') + '</span></div>'
            + '<div class="flex gap-1 flex-wrap">' + (tagBadges || '<span class="text-[9px] text-gray-600 italic">no tags</span>') + '</div>'
            + '<input id="p19-title-' + idx + '" value="' + title + '" class="w-full bg-[#12121a] border border-emerald-500/15 rounded px-2 py-1 text-emerald-200 text-xs focus:outline-none focus:border-emerald-500" placeholder="Title">'
            + '<textarea id="p19-text-' + idx + '" rows="2" class="w-full bg-[#12121a] border border-emerald-500/15 rounded px-2 py-1.5 text-emerald-100 text-sm font-mono focus:outline-none focus:border-emerald-500 resize-y">' + text + '</textarea>'
            + '<input id="p19-tags-' + idx + '" value="' + (item.tags || []).join(', ') + '" class="w-full bg-[#12121a] border border-emerald-500/15 rounded px-2 py-1 text-gray-300 text-[10px] focus:outline-none focus:border-emerald-500" placeholder="Tags (comma-separated)">'
            + '<div class="flex items-center gap-3">'
            + '<label class="flex items-center gap-1 text-[10px] text-gray-400"><input type="checkbox" ' + enabledChecked + ' id="p19-enabled-' + idx + '" onchange="p19ToggleLearning(' + idx + ')" class="w-3 h-3"> Enabled</label>'
            + '<button onclick="p19SaveLearningItem(' + idx + ')" class="text-[10px] text-emerald-400 hover:text-emerald-300 transition-colors" title="Save changes"><i class="fa-solid fa-floppy-disk"></i> Save</button>'
            + '<button onclick="p19DeleteLearningItem(\'' + item.id + '\', ' + version + ')" class="text-[10px] text-red-400 hover:text-red-300 opacity-0 group-hover:opacity-100 transition-all" title="Delete"><i class="fa-solid fa-trash-can"></i></button>'
            + '</div></div>';
    });
    var auditHtml = window._p19ShowAudit ? await _p19BuildAuditHtml() : '';
    container.innerHTML = '<div class="space-y-4">'
        + '<div class="flex items-center justify-between">'
        + '<h4 class="text-sm font-bold text-emerald-300 flex items-center gap-2"><i class="fa-solid fa-graduation-cap"></i> Continuous Learning' + window._infoTip('Curated reference material the AI draws from over time. Tips, patterns, and pitfalls injected as low-priority background knowledge. The AI can propose new items via the learning_write tool, but they always require explicit user approval.') + ' <span class="text-[10px] bg-slate-700 text-gray-400 px-2 py-0.5 rounded-full">' + items.length + ' items &middot; v' + version + '</span></h4>'
        + '<div class="flex items-center gap-2">'
        + '<button onclick="p19UndoLast()" class="text-[10px] bg-slate-700 hover:bg-slate-600 text-gray-300 px-2 py-1 rounded transition-colors" title="Undo last change"><i class="fa-solid fa-rotate-left"></i> Undo</button>'
        + '<button onclick="window._p19ShowAudit=!window._p19ShowAudit;window._p19Refresh()" class="text-[10px] bg-slate-700 hover:bg-slate-600 text-gray-300 px-2 py-1 rounded transition-colors"><i class="fa-solid fa-clock-rotate-left"></i> ' + (window._p19ShowAudit ? 'Hide' : 'Show') + ' Audit</button>'
        + '</div></div>'
        + '<p class="text-[11px] text-gray-500">Reference knowledge base. AI proposals require approval. All changes are audited and reversible.</p>'
        + '<div class="space-y-2" id="p19-learning-list">' + (itemsHtml || '<p class="text-xs text-gray-500 italic py-2">No learning items yet. Add one below or ask the AI to learn something.</p>') + '</div>'
        + '<div class="border border-emerald-500/20 rounded-lg p-3 space-y-2 bg-[#12121a]">'
        + '<div class="text-[11px] text-emerald-300 font-semibold flex items-center gap-1"><i class="fa-solid fa-plus-circle"></i> Add New Learning Item</div>'
        + '<div class="flex items-center gap-1 text-[10px] text-gray-400">Title' + window._infoTip('A short, descriptive name for this learning item. Think of it as a headline the AI can quickly scan. Example: \"Python: always use pathlib for cross-platform paths\"') + '</div>'
        + '<input type="text" id="p19-new-title" placeholder="Title (e.g. Python: pathlib pitfalls)" class="w-full bg-[#1a1a2e] border border-emerald-500/20 rounded-lg px-3 py-1.5 text-sm text-gray-200 focus:outline-none focus:border-emerald-500">'
        + '<div class="flex items-center gap-1 text-[10px] text-gray-400">Content' + window._infoTip('The actual knowledge or lesson. Be specific — this text is injected into the AI\'s system prompt as background reference. Include concrete examples, pitfalls, or preferred patterns.') + '</div>'
        + '<textarea id="p19-new-text" rows="2" placeholder="What was learned..." class="w-full bg-[#1a1a2e] border border-emerald-500/20 rounded-lg px-3 py-1.5 text-sm text-gray-200 focus:outline-none focus:border-emerald-500 resize-y"></textarea>'
        + '<div class="flex items-center gap-1 text-[10px] text-gray-400">Tags' + window._infoTip('Optional labels to categorize this item (e.g. python, testing, security). Lowercase, comma-separated. Helps organize and filter the knowledge base.') + '</div>'
        + '<div class="flex gap-2"><input type="text" id="p19-new-tags" placeholder="Tags (comma-separated)" class="flex-1 bg-[#1a1a2e] border border-emerald-500/20 rounded px-3 py-1.5 text-xs text-gray-300 focus:outline-none focus:border-emerald-500">'
        + '<button onclick="p19AddLearning()" class="bg-emerald-600 hover:bg-emerald-500 text-white px-3 py-1.5 rounded-lg text-sm transition-colors"><i class="fa-solid fa-plus"></i> Add</button></div></div>'
        + auditHtml + '</div>';
    if (scrollParent) scrollParent.scrollTop = savedScroll;
}

async function _p19BuildAuditHtml() {
    var entries = await loadLearningAudit();
    if (!entries || entries.length === 0) return '<p class="text-xs text-gray-500 italic mt-2">No audit entries.</p>';
    var rows = '';
    entries.slice(0, 20).forEach(function (e) {
        var ts = e.ts ? new Date(e.ts).toLocaleString() : '?';
        var actionColor = e.action === 'create' ? 'emerald' : e.action === 'update' ? 'amber' : e.action === 'delete' ? 'red' : 'blue';
        var actorBadge = e.actor === 'ai' ? '🤖' : e.actor === 'system' ? '↩️' : '👤';
        var preview = (e.after && e.after.title) || (e.before && e.before.title) || e.item_id || '';
        var shortPreview = preview.length > 60 ? preview.slice(0, 60) + '...' : preview;
        rows += '<tr class="border-b border-gray-800/50"><td class="px-2 py-1 text-[10px] text-gray-500 whitespace-nowrap">' + ts + '</td><td class="px-2 py-1 text-[10px]">' + actorBadge + '</td><td class="px-2 py-1"><span class="text-[10px] text-' + actionColor + '-400">' + e.action + '</span></td><td class="px-2 py-1 text-[10px] text-gray-400 max-w-[200px] truncate">' + shortPreview.replace(/</g, '&lt;') + '</td><td class="px-2 py-1"><button onclick="p19Rollback(\'' + e.ts + '\')" class="text-[9px] text-blue-400 hover:text-blue-300" title="Rollback"><i class="fa-solid fa-rotate-left"></i></button></td></tr>';
    });
    return '<div class="mt-3 border border-slate-700 rounded-lg overflow-hidden"><div class="bg-slate-800/50 px-3 py-1.5 text-[11px] font-bold text-gray-400"><i class="fa-solid fa-clock-rotate-left mr-1"></i> Audit Log (last 20)</div><table class="w-full"><tbody>' + rows + '</tbody></table></div>';
}

async function p19AddLearning() {
    var titleEl = document.getElementById('p19-new-title');
    var textEl = document.getElementById('p19-new-text');
    var tagsEl = document.getElementById('p19-new-tags');
    if (!titleEl || !titleEl.value.trim() || !textEl || !textEl.value.trim()) { window.showToast('Title and text are required', 'error'); return; }
    var tags = (tagsEl ? tagsEl.value : '').split(',').map(function (t) { return t.trim().toLowerCase(); }).filter(function (t) { return t; });
    try {
        var res = await fetch('/api/learning', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ actor: 'user', expected_version: _p19LearningCache ? _p19LearningCache.version : undefined, op: { type: 'create', item: { title: titleEl.value.trim(), text: textEl.value.trim(), tags: tags } } }) });
        var data = await res.json();
        if (data.ok) { titleEl.value = ''; textEl.value = ''; if (tagsEl) tagsEl.value = ''; window.showToast('Learning item created', 'success'); window._p19Refresh(); }
        else { window.showToast(data.message || data.error || 'Failed', 'error'); if (data.error === 'version_conflict') window._p19Refresh(); }
    } catch (e) { window.showToast('Network error: ' + e.message, 'error'); }
}

async function p19SaveLearningItem(idx) {
    if (!_p19LearningCache || !_p19LearningCache.items || !_p19LearningCache.items[idx]) return;
    var item = _p19LearningCache.items[idx];
    var titleEl = document.getElementById('p19-title-' + idx);
    var textEl = document.getElementById('p19-text-' + idx);
    var tagsEl = document.getElementById('p19-tags-' + idx);
    if (!titleEl || !textEl) return;
    var tags = (tagsEl ? tagsEl.value : '').split(',').map(function (t) { return t.trim().toLowerCase(); }).filter(function (t) { return t; });
    try {
        var res = await fetch('/api/learning', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ actor: 'user', expected_version: _p19LearningCache.version, op: { type: 'update', id: item.id, patch: { title: titleEl.value.trim(), text: textEl.value.trim(), tags: tags } } }) });
        var data = await res.json();
        if (data.ok) { window.showToast('Learning item updated', 'success'); window._p19Refresh(); }
        else { window.showToast(data.message || data.error || 'Failed', 'error'); if (data.error === 'version_conflict') window._p19Refresh(); }
    } catch (e) { window.showToast('Network error: ' + e.message, 'error'); }
}

async function p19DeleteLearningItem(itemId, version) {
    var lesson = ((_p19LearningCache && _p19LearningCache.items) || []).find(function (l) { return l.id === itemId; });
    if (!(await window.SettingsDialog.confirm({
        danger: true,
        eyebrow: 'Undo can bring it back',
        title: 'Delete this learning item?',
        message: lesson && (lesson.title || lesson.text) ? '"' + (lesson.title || lesson.text) + '"' : '',
        consequence: 'The assistant stops using this lesson in new chats. Undo last change, at the top of Learning, brings it back.',
        confirmLabel: 'Delete item',
        cancelLabel: 'Keep item'
    }))) return;
    try {
        var res = await fetch('/api/learning', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ actor: 'user', expected_version: version, op: { type: 'delete', id: itemId } }) });
        var data = await res.json();
        if (data.ok) { window.showToast('Learning item deleted', 'success'); window._p19Refresh(); }
        else { window.showToast(data.message || data.error || 'Failed', 'error'); }
    } catch (e) { window.showToast('Network error: ' + e.message, 'error'); }
}

async function p19ToggleLearning(idx) {
    if (!_p19LearningCache || !_p19LearningCache.items || !_p19LearningCache.items[idx]) return;
    var item = _p19LearningCache.items[idx];
    var el = document.getElementById('p19-enabled-' + idx);
    if (!el) return;
    try {
        var res = await fetch('/api/learning', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ actor: 'user', expected_version: _p19LearningCache.version, op: { type: 'update', id: item.id, patch: { enabled: el.checked } } }) });
        var data = await res.json();
        if (data.ok) { window.showToast('Learning item ' + (el.checked ? 'enabled' : 'disabled'), 'success'); window._p19Refresh(); }
        else { window.showToast(data.message || data.error || 'Failed', 'error'); }
    } catch (e) { window.showToast('Network error: ' + e.message, 'error'); }
}

async function p19UndoLast() {
    if (!(await window.SettingsDialog.confirm({
        title: 'Undo the last learning change?',
        message: 'The most recent add, edit or delete in Learning is reversed.',
        confirmLabel: 'Undo change'
    }))) return;
    try {
        var res = await fetch('/api/learning/rollback', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({}) });
        var data = await res.json();
        if (data.ok) { window.showToast('Undo: ' + data.message, 'success'); window._p19Refresh(); }
        else { window.showToast(data.message || data.error || 'Undo failed', 'error'); }
    } catch (e) { window.showToast('Network error: ' + e.message, 'error'); }
}

async function p19Rollback(auditTs) {
    if (!(await window.SettingsDialog.confirm({
        danger: true,
        eyebrow: 'Rolls back later changes',
        title: 'Roll Learning back to before this change?',
        consequence: 'Learning goes back to how it was before this change. Changes made after it are undone.',
        confirmLabel: 'Roll back',
        cancelLabel: 'Keep current'
    }))) return;
    try {
        var res = await fetch('/api/learning/rollback', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ audit_ts: auditTs }) });
        var data = await res.json();
        if (data.ok) { window.showToast('Rolled back: ' + data.message, 'success'); window._p19ShowAudit = true; window._p19Refresh(); }
        else { window.showToast(data.message || data.error || 'Rollback failed', 'error'); }
    } catch (e) { window.showToast('Network error: ' + e.message, 'error'); }
}

// ================================================================
// WINDOW EXPOSURE — functions called from onclick handlers
// ================================================================
window.renderMemoriesEditor = renderMemoriesEditor;
window._p17Refresh = _p17Refresh;
window._p19Refresh = _p19Refresh;
window.p17AddMemory = p17AddMemory;
window.p17SaveMemoryItem = p17SaveMemoryItem;
window.p17DeleteMemoryItem = p17DeleteMemoryItem;
window.p17UndoLast = p17UndoLast;
window.renderLearningEditor = renderLearningEditor;
window.p19AddLearning = p19AddLearning;
window.p19SaveLearningItem = p19SaveLearningItem;
window.p19DeleteLearningItem = p19DeleteLearningItem;
window.p19ToggleLearning = p19ToggleLearning;
window.p19UndoLast = p19UndoLast;
window.p19Rollback = p19Rollback;

// ================================================================
// EXPORTS
// ================================================================
export {
    renderMemoriesEditor,
    p17AddMemory,
    p17SaveMemoryItem,
    p17DeleteMemoryItem,
    p17UndoLast,
    renderLearningEditor,
    p19AddLearning,
    p19SaveLearningItem,
    p19DeleteLearningItem,
    p19ToggleLearning,
    p19UndoLast,
    p19Rollback,
};
