import {
    _infoTip,
    escapeCustomizationHtml,
    saveCustomizationsSection,
    showNotification,
} from '../customizations-shared.js';

/* opts.noEnabledToggle (settingslift S6): Settings draws "Use project rules"
 * as its own switch row, so the panel leaves its Enabled box out -- a second
 * box holding a stale value would undo that switch on the next Save. */
function renderRulesEditor(container, opts) {
    const rules = window.customizations?.rules || { enabled: true, text: '' };
    const enabledBox = opts && opts.noEnabledToggle ? '' : `
                <label class="flex items-center gap-2 text-xs text-gray-400">
                    <span>Enabled</span>
                    <input type="checkbox" id="cust-rules-enabled" ${rules.enabled ? 'checked' : ''} class="w-4 h-4">
                </label>`;
    const tipRules = _infoTip('Your own instructions, read by the assistant before every reply. Use them for how you want it to work in this project: coding style, how answers look, things to avoid. They come before everything else except the safety rules.');
    const rulesAiBadge = rules.last_modified_by === 'ai'
        ? '<span class="text-[9px] bg-zinc-700 text-zinc-200 px-1.5 py-0.5 rounded">Last modified by AI</span>'
        : '';

    container.innerHTML = `
        <div class="space-y-4">
            <div class="flex items-center justify-between">
                <h4 class="text-sm font-bold text-gray-200 flex items-center gap-2">
                    <i class="fa-solid fa-scroll"></i> Rules${tipRules}
                    <span class="text-[10px] bg-zinc-700 text-zinc-200 px-2 py-0.5 rounded-full">HIGHEST PRIORITY</span>
                    ${rulesAiBadge}
                </h4>${enabledBox}
            </div>
            <p class="text-xs text-gray-400">The assistant reads these before every reply, ahead of its other instructions. They apply to the project you have open.</p>
            <textarea id="cust-rules-text" rows="8" placeholder="Example: Always respond in bullet points. Never use emojis unless asked..."
                class="w-full bg-[#1e1e1e] border border-zinc-600 rounded-lg px-4 py-3 text-gray-200 focus:outline-none focus:border-zinc-400 transition-all resize-y font-mono text-sm">${escapeCustomizationHtml(rules.text || '')}</textarea>
            <div class="flex items-center justify-between">
                <span class="text-[10px] text-gray-500" id="cust-rules-charcount">${(rules.text || '').length} / 20,000</span>
                <button onclick="saveRulesSection()" class="bg-zinc-700 hover:bg-zinc-600 text-white px-4 py-2 rounded-lg text-sm font-medium transition-colors flex items-center gap-2">
                    <i class="fa-solid fa-save"></i> Save Rules
                </button>
            </div>
        </div>
    `;

    const textarea = document.getElementById('cust-rules-text');
    const charcount = document.getElementById('cust-rules-charcount');
    if (textarea && charcount) {
        textarea.addEventListener('input', () => {
            charcount.textContent = `${textarea.value.length} / 20,000`;
            charcount.className = textarea.value.length > 20000 ? 'text-[10px] text-rose-400' : 'text-[10px] text-gray-500';
        });
    }
}

async function saveRulesSection() {
    const text = document.getElementById('cust-rules-text')?.value || '';
    // With no Enabled box on screen, the switch row's saved value stands.
    const enabled = document.getElementById('cust-rules-enabled')?.checked
        ?? (window.customizations?.rules?.enabled ?? true);
    if (text.length > 20000) {
        showNotification('Rules text exceeds 20,000 character limit', 'error');
        return;
    }
    const ok = await saveCustomizationsSection('rules', { enabled, text });
    if (ok && window.customizations) {
        window.customizations.rules = { enabled, text };
    }
}

function renderWorkflowsSection(container, opts) {
    renderListEditor(
        container,
        'workflows',
        'Workflows',
        'fa-diagram-project',
        'cyan',
        'Step-by-step procedures the AI can reference when performing common tasks. Define repeatable processes like deployment steps, code review checklists, or onboarding flows.',
        opts,
    );
}

function renderRolesSection(container) {
    if (typeof window.renderRolesViewer === 'function') {
        window.renderRolesViewer(container);
        return;
    }
    container.innerHTML = '<p class="text-gray-500 text-sm py-8 text-center">Roles module not loaded.</p>';
}

/* Where each list editor was last drawn, so Add and Remove repaint THAT
 * panel (settingslift S6: inside Settings there is no customizations shell
 * for renderCustomizationsContent to repaint). `color` is kept in the
 * signature for callers; the panel uses the neutral settings palette. */
const listHosts = {};

function repaintList(sectionId) {
    const entry = listHosts[sectionId];
    if (entry && entry.container && entry.container.isConnected) {
        renderListEditor(...entry.args);
        return;
    }
    window.renderCustomizationsContent?.();
}

function renderListEditor(container, sectionId, title, icon, color, tipText, opts) {
    listHosts[sectionId] = { container, args: [container, sectionId, title, icon, color, tipText, opts] };
    const section = window.customizations?.[sectionId] || { enabled: true, items: [] };
    const items = Array.isArray(section.items) ? section.items : [];
    const enabledBox = opts && opts.noEnabledToggle ? '' : `
                <label class="flex items-center gap-2 text-xs text-gray-400">
                    <span>Enabled</span>
                    <input type="checkbox" id="cust-${sectionId}-enabled" ${section.enabled ? 'checked' : ''} class="w-4 h-4">
                </label>`;

    const itemsHtml = items.map((item, idx) => {
        const text = escapeCustomizationHtml(typeof item === 'string' ? item : (item.text || item.name || JSON.stringify(item)));
        const itemSource = typeof item === 'object' && item?.source === 'ai'
            ? '<span class="text-[9px] bg-zinc-700 text-zinc-200 px-1.5 py-0.5 rounded shrink-0">AI</span>'
            : '';
        return `
            <div class="flex items-start gap-2 group">
                ${itemSource}
                <textarea id="cust-item-${sectionId}-${idx}" rows="2"
                    aria-label="${title} item ${idx + 1}"
                    class="flex-1 bg-[#1e1e1e] border border-zinc-600 rounded-lg px-3 py-2 text-gray-200 text-sm font-mono focus:outline-none focus:border-zinc-400 resize-y">${text}</textarea>
                <button onclick="removeCustomizationItem('${sectionId}', ${idx})" class="text-rose-400 hover:text-rose-300 mt-1 opacity-60 group-hover:opacity-100 focus:opacity-100 transition-opacity" title="Remove" aria-label="Remove ${title.toLowerCase()} item ${idx + 1}">
                    <i class="fa-solid fa-trash-can text-xs"></i>
                </button>
            </div>
        `;
    }).join('');

    container.innerHTML = `
        <div class="space-y-4">
            <div class="flex items-center justify-between">
                <h4 class="text-sm font-bold text-gray-200 flex items-center gap-2">
                    <i class="fa-solid ${icon}"></i> ${title}${tipText ? _infoTip(tipText) : ''}
                    <span class="text-[10px] bg-slate-700 text-gray-400 px-2 py-0.5 rounded-full">${items.length} items</span>
                </h4>${enabledBox}
            </div>
            <div class="space-y-2" id="cust-${sectionId}-list">
                ${itemsHtml || '<p class="text-xs text-gray-500 italic py-2">No items yet. Add one below.</p>'}
            </div>
            <div class="flex gap-2">
                <input type="text" id="cust-${sectionId}-new" placeholder="Add new item..."
                    aria-label="New ${title.toLowerCase()} item"
                    class="flex-1 bg-[#1e1e1e] border border-zinc-600 rounded-lg px-3 py-2 text-sm text-gray-200 focus:outline-none focus:border-zinc-400"
                    onkeydown="if(event.key==='Enter'){addCustomizationItem('${sectionId}');event.preventDefault();}">
                <button onclick="addCustomizationItem('${sectionId}')" aria-label="Add ${title.toLowerCase()} item" class="bg-zinc-700 hover:bg-zinc-600 text-white px-3 py-2 rounded-lg text-sm transition-colors">
                    <i class="fa-solid fa-plus"></i>
                </button>
            </div>
            <div class="flex justify-end">
                <button onclick="saveListSection('${sectionId}')" class="bg-zinc-700 hover:bg-zinc-600 text-white px-4 py-2 rounded-lg text-sm font-medium transition-colors flex items-center gap-2">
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
    if (!Array.isArray(window.customizations[sectionId].items)) window.customizations[sectionId].items = [];
    window.customizations[sectionId].items.push({ text: input.value.trim() });
    input.value = '';
    repaintList(sectionId);
}

function removeCustomizationItem(sectionId, idx) {
    if (!Array.isArray(window.customizations?.[sectionId]?.items)) return;
    window.customizations[sectionId].items.splice(idx, 1);
    repaintList(sectionId);
}

async function saveListSection(sectionId) {
    const section = window.customizations?.[sectionId];
    if (!section) return;
    const enabled = document.getElementById(`cust-${sectionId}-enabled`)?.checked
        ?? (section.enabled ?? true);
    const items = [];
    let idx = 0;
    while (true) {
        const el = document.getElementById(`cust-item-${sectionId}-${idx}`);
        if (!el) break;
        const value = el.value.trim();
        if (value) items.push({ text: value });
        idx += 1;
    }
    const ok = await saveCustomizationsSection(sectionId, { enabled, items });
    if (ok && window.customizations) {
        window.customizations[sectionId] = { enabled, items };
        repaintList(sectionId);
    }
}

window.renderRulesEditor = renderRulesEditor;
window.saveRulesSection = saveRulesSection;
window.renderListEditor = renderListEditor;
window.renderWorkflowsSection = renderWorkflowsSection;
window.addCustomizationItem = addCustomizationItem;
window.removeCustomizationItem = removeCustomizationItem;
window.saveListSection = saveListSection;

export {
    addCustomizationItem,
    removeCustomizationItem,
    renderListEditor,
    renderRolesSection,
    renderRulesEditor,
    renderWorkflowsSection,
    saveListSection,
    saveRulesSection,
};
