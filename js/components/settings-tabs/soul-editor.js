// js/components/settings-tabs/soul-editor.js
// T6.3a: SOUL Editor (Phase 18) extracted from index.html
// aimakeup b2 fix-1: shown in Settings as "Saved notes" (this project's soul.json), under the
// line that says a model's soul moved to Persona (identity-dreams-section.js). A re-render
// after a change draws into the host it was last drawn in.

// ================================================================
// PHASE 18: SOUL EDITOR (Structured Field Editor)
// Reads from /api/soul, writes via POST /api/soul with ops + concurrency control
// ================================================================

let _soulHash = null;
let _soulData = null;
let _soulContainer = null;

// The host the editor was last drawn in, else the Saved notes row on screen now, else the
// Customizations pane; none on the page = nothing to redraw (the next open reads afresh).
function _soulHost() {
    if (_soulContainer && _soulContainer.isConnected) return _soulContainer;
    return document.querySelector('[data-saved-notes-editor]')
        || document.getElementById('customizations-section-content');
}

async function renderSoulEditor(container) {
    _soulContainer = container;
    container.innerHTML = '<div class="flex items-center justify-center py-8"><i class="fa-solid fa-spinner fa-spin text-pink-400 mr-2"></i> Loading saved notes...</div>';
    try {
        const res = await fetch('/api/soul');
        const json = await res.json();
        if (!json.ok) throw new Error(json.error || 'Failed to load soul');
        _soulData = json.soul;
        _soulHash = json.hash;
        _renderSoulFields(container, json.soul);
    } catch (e) {
        container.innerHTML = '<div class="text-red-400 text-sm p-4"><i class="fa-solid fa-exclamation-triangle mr-1"></i> Failed to load SOUL: ' + e.message + '</div>';
    }
}

function _renderSoulFields(container, soul) {
    const project = soul.project || {};
    const facts = soul.facts || [];
    const prefs = soul.preferences || {};
    const rules = soul.do_not_repeat || [];
    const esc = (s) => String(s || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');

    const factsHtml = facts.map((f, idx) =>
        '<div class="flex items-center gap-2 group py-0.5 pr-2">' +
        '<span class="flex-1 text-sm text-gray-300 bg-black/20 rounded px-2 py-1 min-w-0" id="soul-fact-' + idx + '">' + esc(f) + '</span>' +
        '<div class="flex items-center gap-1.5 shrink-0 opacity-0 group-hover:opacity-100 transition-opacity">' +
        '<button onclick="soulEditFact(' + idx + ')" class="text-blue-400 hover:text-blue-300 text-xs" title="Edit"><i class="fa-solid fa-pen-to-square"></i></button>' +
        '<button onclick="soulRemoveItem(\'facts\',this)" data-val="' + esc(f) + '" class="text-red-400 hover:text-red-300 text-xs" title="Remove"><i class="fa-solid fa-xmark"></i></button>' +
        '</div></div>'
    ).join('');

    const prefsHtml = Object.entries(prefs).map(([k, v], idx) =>
        '<div class="flex items-center gap-2 group py-0.5 pr-2">' +
        '<span class="text-sm text-cyan-300 font-medium shrink-0">' + esc(k) + ':</span>' +
        '<span class="flex-1 text-sm text-gray-300 min-w-0" id="soul-pref-val-' + idx + '" data-key="' + esc(k) + '">' + esc(v) + '</span>' +
        '<div class="flex items-center gap-1.5 shrink-0 opacity-0 group-hover:opacity-100 transition-opacity">' +
        '<button onclick="soulEditPreference(' + idx + ')" class="text-blue-400 hover:text-blue-300 text-xs" title="Edit value"><i class="fa-solid fa-pen-to-square"></i></button>' +
        '<button onclick="soulRemoveItem(\'preferences\',this)" data-val="' + esc(k) + '" class="text-red-400 hover:text-red-300 text-xs" title="Remove"><i class="fa-solid fa-xmark"></i></button>' +
        '</div></div>'
    ).join('');

    const rulesHtml = rules.map((r, idx) =>
        '<div class="flex items-center gap-2 group py-0.5 pr-2">' +
        '<span class="flex-1 text-sm text-gray-300 bg-black/20 rounded px-2 py-1 min-w-0" id="soul-rule-' + idx + '">' + esc(r) + '</span>' +
        '<div class="flex items-center gap-1.5 shrink-0 opacity-0 group-hover:opacity-100 transition-opacity">' +
        '<button onclick="soulEditRule(' + idx + ')" class="text-blue-400 hover:text-blue-300 text-xs" title="Edit"><i class="fa-solid fa-pen-to-square"></i></button>' +
        '<button onclick="soulRemoveItem(\'do_not_repeat\',this)" data-val="' + esc(r) + '" class="text-red-400 hover:text-red-300 text-xs" title="Remove"><i class="fa-solid fa-xmark"></i></button>' +
        '</div></div>'
    ).join('');

    const tipSoul = window._infoTip("The SOUL is the project's identity file. It tells the AI what the project is \u2014 its name, type, language, key facts, and behavioral constraints. Changes are audited with before/after snapshots and fully reversible. AI-initiated edits always require user approval.");
    const tipProjectInfo = window._infoTip("Basic identity fields that tell the AI what project it's working on. Auto-populated on first run, editable anytime.");
    const tipFacts = window._infoTip("Known facts about this project the AI should always be aware of. Examples: 'Uses PostgreSQL', 'Deployed on AWS', 'Team prefers functional style'.");
    const tipPrefs = window._infoTip('Key-value pairs defining project preferences the AI should respect. Examples: indent_style → tabs, test_framework → pytest, error_handling → explicit.');
    const tipAvoidRules = window._infoTip("Behaviors the AI should avoid for this project. Different from the main Rules tab (which are high-priority instructions). These are project-identity constraints stored in the SOUL file. Examples: 'Don't suggest jQuery', 'Avoid class-based components'.");

    container.innerHTML = `
                <div class="space-y-5">
                    <div class="flex items-center justify-between">
                        <h4 class="text-sm font-bold text-pink-300 flex items-center gap-2"><i class="fa-solid fa-ghost"></i> Saved notes (this project)` + tipSoul + `
                            <span class="text-xs text-gray-600" title="Concurrency hash">hash: ${(_soulHash || '').substring(0, 8)}...</span>
                        </h4>
                        <div class="flex items-center gap-3">
                            <button onclick="soulShowAudit()" class="text-xs text-gray-400 hover:text-pink-300 transition-colors flex items-center gap-1" title="View audit log"><i class="fa-solid fa-clock-rotate-left"></i> History</button>
                        </div>
                    </div>
                    <p class="text-xs text-gray-400">The project's identity. Changes are audited and reversible. AI edits require user approval.</p>
                    <div class="bg-slate-800/50 border border-pink-600/20 rounded-lg p-4 space-y-3">
                        <h5 class="text-xs font-bold text-pink-400 uppercase tracking-wider flex items-center">Project Info` + tipProjectInfo + `
                        </h5>
                        <div class="grid grid-cols-2 gap-3">
                            <div><label class="text-xs text-gray-400 mb-1 block">Name</label><input type="text" id="soul-project-name" value="${esc(project.name)}" class="w-full bg-[#1e1e1e] border border-pink-500/20 rounded px-3 py-1.5 text-sm text-pink-200 focus:outline-none focus:border-pink-500 transition-all"></div>
                            <div><label class="text-xs text-gray-400 mb-1 block">Type</label><input type="text" id="soul-project-type" value="${esc(project.type)}" class="w-full bg-[#1e1e1e] border border-pink-500/20 rounded px-3 py-1.5 text-sm text-pink-200 focus:outline-none focus:border-pink-500 transition-all"></div>
                            <div><label class="text-xs text-gray-400 mb-1 block">Primary Language</label><input type="text" id="soul-project-lang" value="${esc(project.primary_language)}" class="w-full bg-[#1e1e1e] border border-pink-500/20 rounded px-3 py-1.5 text-sm text-pink-200 focus:outline-none focus:border-pink-500 transition-all"></div>
                            <div><label class="text-xs text-gray-400 mb-1 block">Version</label><input type="text" id="soul-version" value="${esc(soul.version)}" disabled class="w-full bg-[#1e1e1e] border border-gray-700/30 rounded px-3 py-1.5 text-sm text-gray-500 cursor-not-allowed"></div>
                        </div>
                    </div>
                    <div class="bg-slate-800/50 border border-cyan-600/20 rounded-lg p-4 space-y-2">
                        <h5 class="text-xs font-bold text-cyan-400 uppercase tracking-wider flex items-center justify-between"><span class="flex items-center">Facts` + tipFacts + `</span> <span class="text-gray-500 font-normal">${facts.length} items</span></h5>
                        <div class="space-y-1 max-h-40 overflow-y-auto pr-1">${factsHtml || '<span class="text-xs text-gray-500 italic">No facts yet</span>'}</div>
                        <div class="flex gap-2 mt-2"><input type="text" id="soul-new-fact" placeholder="Add a new fact..." class="flex-1 bg-[#1e1e1e] border border-cyan-500/20 rounded-lg px-3 py-2 text-sm text-cyan-200 focus:outline-none focus:border-cyan-500 transition-all" onkeydown="if(event.key==='Enter')soulAddFact()"><button onclick="soulAddFact()" class="bg-cyan-700 hover:bg-cyan-600 text-white px-3 py-2 rounded-lg text-sm font-medium transition-colors"><i class="fa-solid fa-plus"></i> Add</button></div>
                    </div>
                    <div class="bg-slate-800/50 border border-green-600/20 rounded-lg p-4 space-y-2">
                        <h5 class="text-xs font-bold text-green-400 uppercase tracking-wider flex items-center justify-between"><span class="flex items-center">Preferences` + tipPrefs + `</span> <span class="text-gray-500 font-normal">${Object.keys(prefs).length} items</span></h5>
                        <div class="space-y-1 max-h-40 overflow-y-auto pr-1">${prefsHtml || '<span class="text-xs text-gray-500 italic">No preferences yet</span>'}</div>
                        <div class="flex gap-2 mt-2"><input type="text" id="soul-new-pref-key" placeholder="Key" class="w-1/3 bg-[#1e1e1e] border border-green-500/20 rounded px-3 py-2 text-sm text-green-200 focus:outline-none focus:border-green-500 transition-all"><input type="text" id="soul-new-pref-val" placeholder="Value" class="flex-1 bg-[#1e1e1e] border border-green-500/20 rounded px-3 py-2 text-sm text-green-200 focus:outline-none focus:border-green-500 transition-all" onkeydown="if(event.key==='Enter')soulAddPreference()"><button onclick="soulAddPreference()" class="bg-green-700 hover:bg-green-600 text-white px-3 py-2 rounded-lg text-sm font-medium transition-colors"><i class="fa-solid fa-plus"></i> Add</button></div>
                    </div>
                    <div class="bg-slate-800/50 border border-amber-600/20 rounded-lg p-4 space-y-2">
                        <h5 class="text-xs font-bold text-amber-400 uppercase tracking-wider flex items-center justify-between"><span class="flex items-center">Avoidance Rules` + tipAvoidRules + `</span> <span class="text-gray-500 font-normal">${rules.length} items</span></h5>
                        <div class="space-y-1 max-h-40 overflow-y-auto pr-1">${rulesHtml || '<span class="text-xs text-gray-500 italic">No avoidance rules yet</span>'}</div>
                        <div class="flex gap-2 mt-2"><input type="text" id="soul-new-rule" placeholder="Add something the AI should avoid..." class="flex-1 bg-[#1e1e1e] border border-amber-500/20 rounded-lg px-3 py-2 text-sm text-amber-200 focus:outline-none focus:border-amber-500 transition-all" onkeydown="if(event.key==='Enter')soulAddRule()"><button onclick="soulAddRule()" class="bg-amber-700 hover:bg-amber-600 text-white px-3 py-2 rounded-lg text-sm font-medium transition-colors"><i class="fa-solid fa-plus"></i> Add</button></div>
                    </div>
                    <div id="soul-status" class="text-xs text-green-400 hidden"></div>
                    <div class="flex justify-end gap-2"><button onclick="saveSoulSection()" class="bg-pink-600 hover:bg-pink-500 text-white px-4 py-2 rounded-lg text-sm font-medium transition-colors flex items-center gap-2"><i class="fa-solid fa-save"></i> Save Project Fields</button></div>
                    <div id="soul-audit-panel" class="hidden bg-slate-900/80 border border-pink-600/20 rounded-lg p-4 space-y-2">
                        <div class="flex items-center justify-between"><h5 class="text-xs font-bold text-pink-400 uppercase tracking-wider"><i class="fa-solid fa-clock-rotate-left mr-1"></i> Audit History</h5><button onclick="document.getElementById('soul-audit-panel').classList.add('hidden')" class="text-gray-500 hover:text-gray-300 text-xs"><i class="fa-solid fa-xmark"></i></button></div>
                        <div id="soul-audit-entries" class="space-y-1 max-h-60 overflow-y-auto text-xs"></div>
                    </div>
                </div>
            `;
}

async function _soulPostOps(ops) {
    try {
        const res = await fetch('/api/soul', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ actor: 'user', expected_hash: _soulHash, ops }),
        });
        const json = await res.json();
        if (res.status === 409) {
            window.showToast('Conflict: SOUL was modified elsewhere. Reloading...', 'warning');
            const c = _soulHost();
            if (c) renderSoulEditor(c);
            return false;
        }
        if (res.status === 403) { window.showToast(json.message || 'Forbidden', 'error'); return false; }
        if (!json.ok) { window.showToast(json.message || json.error || 'Save failed', 'error'); return false; }
        _soulHash = json.hash;
        return true;
    } catch (e) { window.showToast('Network error: ' + e.message, 'error'); return false; }
}

async function saveSoulSection() {
    const name = document.getElementById('soul-project-name')?.value?.trim();
    const type = document.getElementById('soul-project-type')?.value?.trim();
    const lang = document.getElementById('soul-project-lang')?.value?.trim();
    const ops = [];
    if (name !== undefined) ops.push({ type: 'set_field', field: 'project.name', value: name });
    if (type !== undefined) ops.push({ type: 'set_field', field: 'project.type', value: type });
    if (lang !== undefined) ops.push({ type: 'set_field', field: 'project.primary_language', value: lang });
    if (ops.length === 0) return;
    const ok = await _soulPostOps(ops);
    if (ok) {
        const s = document.getElementById('soul-status');
        if (s) { s.textContent = 'Saved successfully'; s.classList.remove('hidden'); setTimeout(() => s.classList.add('hidden'), 3000); }
        window.showToast('SOUL updated', 'success');
    }
}

async function soulAddFact() {
    const input = document.getElementById('soul-new-fact');
    const val = input?.value?.trim();
    if (!val) return;
    const ok = await _soulPostOps([{ type: 'add_fact', value: val }]);
    if (ok) { input.value = ''; const c = _soulHost(); if (c) renderSoulEditor(c); }
}

async function soulAddPreference() {
    const ki = document.getElementById('soul-new-pref-key');
    const vi = document.getElementById('soul-new-pref-val');
    const key = ki?.value?.trim(), val = vi?.value?.trim();
    if (!key || !val) return;
    const ok = await _soulPostOps([{ type: 'add_preference', key, value: val }]);
    if (ok) { ki.value = ''; vi.value = ''; const c = _soulHost(); if (c) renderSoulEditor(c); }
}

async function soulAddRule() {
    const input = document.getElementById('soul-new-rule');
    const val = input?.value?.trim();
    if (!val) return;
    const ok = await _soulPostOps([{ type: 'add_rule', value: val }]);
    if (ok) { input.value = ''; const c = _soulHost(); if (c) renderSoulEditor(c); }
}

async function soulRemoveItem(section, btnEl) {
    const value = btnEl?.getAttribute('data-val');
    if (!value) return;
    let opType;
    if (section === 'facts') opType = 'remove_fact';
    else if (section === 'do_not_repeat') opType = 'remove_rule';
    else if (section === 'preferences') opType = 'remove_preference';
    else return;
    const op = opType === 'remove_preference' ? { type: opType, key: value } : { type: opType, value };
    const ok = await _soulPostOps([op]);
    if (ok) { const c = _soulHost(); if (c) renderSoulEditor(c); }
}

function soulEditFact(idx) {
    const el = document.getElementById('soul-fact-' + idx);
    if (!el) return;
    const oldVal = el.textContent;
    const input = document.createElement('input');
    input.type = 'text';
    input.value = oldVal;
    input.className = 'flex-1 bg-[#1e1e1e] border border-cyan-500/40 rounded px-2 py-1 text-sm text-cyan-200 focus:outline-none focus:border-cyan-500';
    const save = async () => {
        const newVal = input.value.trim();
        if (newVal && newVal !== oldVal) {
            const ok = await _soulPostOps([{ type: 'remove_fact', value: oldVal }, { type: 'add_fact', value: newVal }]);
            if (ok) { const c = _soulHost(); if (c) renderSoulEditor(c); return; }
        }
        const c = _soulHost(); if (c) renderSoulEditor(c);
    };
    input.onkeydown = (e) => { if (e.key === 'Enter') { e.preventDefault(); save(); } else if (e.key === 'Escape') { const c = _soulHost(); if (c) renderSoulEditor(c); } };
    input.onblur = () => { const c = _soulHost(); if (c) renderSoulEditor(c); };
    el.replaceWith(input);
    input.focus();
    input.select();
}

function soulEditPreference(idx) {
    const el = document.getElementById('soul-pref-val-' + idx);
    if (!el) return;
    const key = el.getAttribute('data-key');
    const oldVal = el.textContent;
    const input = document.createElement('input');
    input.type = 'text';
    input.value = oldVal;
    input.className = 'flex-1 bg-[#1e1e1e] border border-green-500/40 rounded px-2 py-1 text-sm text-green-200 focus:outline-none focus:border-green-500';
    const save = async () => {
        const newVal = input.value.trim();
        if (newVal && newVal !== oldVal) {
            const ok = await _soulPostOps([{ type: 'add_preference', key, value: newVal }]);
            if (ok) { const c = _soulHost(); if (c) renderSoulEditor(c); return; }
        }
        const c = _soulHost(); if (c) renderSoulEditor(c);
    };
    input.onkeydown = (e) => { if (e.key === 'Enter') { e.preventDefault(); save(); } else if (e.key === 'Escape') { const c = _soulHost(); if (c) renderSoulEditor(c); } };
    input.onblur = () => { const c = _soulHost(); if (c) renderSoulEditor(c); };
    el.replaceWith(input);
    input.focus();
    input.select();
}

function soulEditRule(idx) {
    const el = document.getElementById('soul-rule-' + idx);
    if (!el) return;
    const oldVal = el.textContent;
    const input = document.createElement('input');
    input.type = 'text';
    input.value = oldVal;
    input.className = 'flex-1 bg-[#1e1e1e] border border-amber-500/40 rounded px-2 py-1 text-sm text-amber-200 focus:outline-none focus:border-amber-500';
    const save = async () => {
        const newVal = input.value.trim();
        if (newVal && newVal !== oldVal) {
            const ok = await _soulPostOps([{ type: 'remove_rule', value: oldVal }, { type: 'add_rule', value: newVal }]);
            if (ok) { const c = _soulHost(); if (c) renderSoulEditor(c); return; }
        }
        const c = _soulHost(); if (c) renderSoulEditor(c);
    };
    input.onkeydown = (e) => { if (e.key === 'Enter') { e.preventDefault(); save(); } else if (e.key === 'Escape') { const c = _soulHost(); if (c) renderSoulEditor(c); } };
    input.onblur = () => { const c = _soulHost(); if (c) renderSoulEditor(c); };
    el.replaceWith(input);
    input.focus();
    input.select();
}

async function soulShowAudit() {
    const panel = document.getElementById('soul-audit-panel');
    const el = document.getElementById('soul-audit-entries');
    if (!panel || !el) return;
    panel.classList.remove('hidden');
    el.innerHTML = '<div class="text-gray-500"><i class="fa-solid fa-spinner fa-spin mr-1"></i> Loading...</div>';
    try {
        const res = await fetch('/api/soul/audit');
        const json = await res.json();
        if (!json.ok || !json.entries?.length) { el.innerHTML = '<div class="text-gray-500 italic">No audit entries yet.</div>'; return; }
        el.innerHTML = json.entries.map(e => {
            const ts = new Date(e.ts).toLocaleString();
            const badge = e.actor === 'ai' ? '<span class="bg-purple-700/50 text-purple-300 px-1 rounded">AI</span>' : e.actor === 'user' ? '<span class="bg-blue-700/50 text-blue-300 px-1 rounded">User</span>' : '<span class="bg-gray-700/50 text-gray-300 px-1 rounded">System</span>';
            const act = (e.action || '').length > 60 ? e.action.substring(0, 60) + '...' : (e.action || 'unknown');
            const isRb = e.action === 'rollback';
            return '<div class="flex items-center gap-2 py-1 border-b border-gray-800/50"><span class="text-gray-500 w-36 shrink-0">' + ts + '</span>' + badge + '<span class="flex-1 text-gray-300 truncate">' + act + '</span>' + (!isRb ? '<button onclick="soulRollback(\'' + e.ts + '\')" class="text-amber-400 hover:text-amber-300 shrink-0" title="Rollback"><i class="fa-solid fa-rotate-left"></i></button>' : '<span class="text-gray-600 italic">rollback</span>') + '</div>';
        }).join('');
    } catch (e) { el.innerHTML = '<div class="text-red-400">Failed: ' + e.message + '</div>'; }
}

async function soulRollback(auditTs) {
    if (!(await window.SettingsDialog.confirm({
        danger: true,
        eyebrow: 'Rolls back later changes',
        title: 'Roll SOUL back to before this change?',
        consequence: 'SOUL goes back to how it was before this change. Changes made after it are undone.',
        confirmLabel: 'Roll back',
        cancelLabel: 'Keep current'
    }))) return;
    try {
        const res = await fetch('/api/soul/rollback', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ audit_ts: auditTs }) });
        const json = await res.json();
        if (!json.ok) { window.showToast('Rollback failed: ' + (json.message || json.error), 'error'); return; }
        _soulHash = json.hash;
        window.showToast('SOUL rolled back successfully', 'success');
        const c = _soulHost();
        if (c) renderSoulEditor(c);
    } catch (e) { window.showToast('Rollback error: ' + e.message, 'error'); }
}

// ================================================================
// WINDOW EXPOSURE — functions called from onclick handlers
// ================================================================
window.renderSoulEditor = renderSoulEditor;
window.saveSoulSection = saveSoulSection;
window.soulAddFact = soulAddFact;
window.soulAddPreference = soulAddPreference;
window.soulAddRule = soulAddRule;
window.soulRemoveItem = soulRemoveItem;
window.soulEditFact = soulEditFact;
window.soulEditPreference = soulEditPreference;
window.soulEditRule = soulEditRule;
window.soulShowAudit = soulShowAudit;
window.soulRollback = soulRollback;

// ================================================================
// EXPORTS
// ================================================================
export {
    renderSoulEditor,
    saveSoulSection,
    soulAddFact,
    soulAddPreference,
    soulAddRule,
    soulRemoveItem,
    soulEditFact,
    soulEditPreference,
    soulEditRule,
    soulShowAudit,
    soulRollback,
};
