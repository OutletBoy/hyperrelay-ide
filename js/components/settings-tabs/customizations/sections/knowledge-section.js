import {
    _infoTip,
    parseJsonResponse,
    showNotification,
} from '../customizations-shared.js';

function renderMemoriesSection(container) {
    if (typeof window.renderMemoriesEditor === 'function') {
        window.renderMemoriesEditor(container);
        return;
    }
    container.innerHTML = '<p class="text-gray-500 text-sm py-8 text-center">Memories module not loaded.</p>';
}

function renderLearningSection(container) {
    if (typeof window.renderLearningEditor === 'function') {
        window.renderLearningEditor(container);
        return;
    }
    container.innerHTML = '<p class="text-gray-500 text-sm py-8 text-center">Learning module not loaded.</p>';
}

function renderSkillsSection(container) {
    if (typeof window.renderSkillsEditor === 'function') {
        window.renderSkillsEditor(container);
        return;
    }
    container.innerHTML = '<p class="text-gray-500 text-sm py-8 text-center">Skills module not loaded.</p>';
}

function renderMcpSection(container) {
    if (window.McpMarketplace) {
        window.McpMarketplace.render(container);
        return;
    }
    container.innerHTML = '<p class="text-gray-500 text-sm py-8 text-center">MCP module not loaded.</p>';
}

async function renderRagSection(container) {
    container.innerHTML = '<div class="flex items-center justify-center py-12"><i class="fa-solid fa-spinner fa-spin text-lime-400 text-lg mr-2"></i><span class="text-gray-400 text-sm">Loading RAG status...</span></div>';

    let status;
    try {
        const response = await fetch('/api/rag/status');
        status = await parseJsonResponse(response);
    } catch (error) {
        container.innerHTML = '<p class="text-red-400 text-sm py-8 text-center"><i class="fa-solid fa-exclamation-triangle mr-2"></i>Failed to load RAG status: ' + error.message + '</p>';
        return;
    }

    const statusMap = {
        ready: { label: 'Ready', color: 'text-emerald-400', dot: 'bg-emerald-400', desc: 'RAG engine is operational and indexing.' },
        no_key: { label: 'No API Key', color: 'text-amber-400', dot: 'bg-amber-400', desc: 'Provide an OpenAI API key to enable embeddings.' },
        disabled: { label: 'Disabled', color: 'text-gray-500', dot: 'bg-gray-500', desc: 'RAG is disabled. Enable it to use code search.' },
        deps_missing: { label: 'Deps Missing', color: 'text-red-400', dot: 'bg-red-400', desc: 'Required Python packages not installed (openai, numpy).' },
        error: { label: 'Error', color: 'text-red-400', dot: 'bg-red-400', desc: 'RAG engine encountered an error.' },
    };
    const meta = statusMap[status.status] || statusMap.error;
    const isEnabled = status.enabled !== false;
    const hasKey = !!status.has_key;
    const tipRag = _infoTip('RAG indexes project files into a vector database so the AI can retrieve relevant code context. It needs an OpenAI embedding key and stores the setting in the main config.');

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
            <div class="bg-slate-800/60 border border-slate-700/50 rounded-lg p-4">
                <div class="flex items-center gap-3 mb-3">
                    <span class="w-2.5 h-2.5 rounded-full ${meta.dot} ${status.status === 'ready' ? 'animate-pulse' : ''}"></span>
                    <span class="text-sm font-semibold ${meta.color}">${meta.label}</span>
                </div>
                <p class="text-xs text-gray-400 mb-3">${meta.desc}</p>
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
            <div class="bg-slate-800/60 border border-slate-700/50 rounded-lg p-4">
                <h5 class="text-xs font-semibold text-gray-300 mb-2 flex items-center gap-2">
                    <i class="fa-solid fa-key text-amber-400"></i> OpenAI API Key
                    ${hasKey ? '<span class="text-[9px] bg-emerald-600/30 text-emerald-300 px-1.5 py-0.5 rounded">Set</span>' : '<span class="text-[9px] bg-red-600/30 text-red-300 px-1.5 py-0.5 rounded">Not Set</span>'}
                </h5>
                <p class="text-[11px] text-gray-500 mb-3">Used only for embeddings. Stored locally in config.json and sent only to OpenAI’s embeddings API.</p>
                <div class="flex gap-2">
                    <input type="password" id="rag-api-key-input" placeholder="${hasKey ? '•••••••• (key set — enter new to replace)' : 'sk-...'}"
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
        </div>
    `;
}

window._ragToggleEnabled = async function(enabled) {
    try {
        const response = await fetch('/api/rag/config', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ enabled }),
        });
        const payload = await parseJsonResponse(response);
        if (payload.ok) {
            showNotification('RAG ' + (enabled ? 'enabled' : 'disabled'), 'success');
            return;
        }
        showNotification('Failed: ' + (payload.error || 'Unknown'), 'error');
        const checkbox = document.getElementById('rag-enabled-toggle');
        if (checkbox) checkbox.checked = !enabled;
    } catch (error) {
        showNotification('Network error: ' + error.message, 'error');
        const checkbox = document.getElementById('rag-enabled-toggle');
        if (checkbox) checkbox.checked = !enabled;
    }
};

window._ragSaveKey = async function() {
    const input = document.getElementById('rag-api-key-input');
    const key = (input?.value || '').trim();
    if (!key) {
        showNotification('Enter an API key first', 'warning');
        return;
    }
    if (!key.startsWith('sk-')) {
        showNotification('OpenAI API keys start with sk-', 'warning');
        return;
    }

    const button = document.getElementById('rag-save-key-btn');
    if (button) {
        button.disabled = true;
        button.innerHTML = '<i class="fa-solid fa-spinner fa-spin mr-1"></i>Saving...';
    }

    try {
        const response = await fetch('/api/rag/config', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ openai_api_key: key }),
        });
        const payload = await parseJsonResponse(response);
        if (payload.ok) {
            showNotification('API key saved', 'success');
            if (input) input.value = '';
            const container = document.getElementById('customizations-section-content');
            if (container) renderRagSection(container);
            return;
        }
        showNotification('Failed: ' + (payload.error || 'Unknown'), 'error');
    } catch (error) {
        showNotification('Network error: ' + error.message, 'error');
    } finally {
        if (button) {
            button.disabled = false;
            button.innerHTML = '<i class="fa-solid fa-save mr-1"></i>Save Key';
        }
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

    const button = document.getElementById('rag-delete-key-btn');
    if (button) {
        button.disabled = true;
        button.innerHTML = '<i class="fa-solid fa-spinner fa-spin mr-1"></i>Deleting...';
    }

    try {
        const response = await fetch('/api/rag/delete-key', { method: 'POST' });
        const payload = await parseJsonResponse(response);
        if (payload.ok) {
            showNotification('API key deleted', 'success');
            const container = document.getElementById('customizations-section-content');
            if (container) renderRagSection(container);
            return;
        }
        showNotification('Failed: ' + (payload.error || 'Unknown'), 'error');
    } catch (error) {
        showNotification('Network error: ' + error.message, 'error');
    } finally {
        if (button) {
            button.disabled = false;
            button.innerHTML = '<i class="fa-solid fa-trash mr-1"></i>Delete Key';
        }
    }
};

window.renderRagSettings = renderRagSection;

export {
    renderLearningSection,
    renderMcpSection,
    renderMemoriesSection,
    renderRagSection,
    renderSkillsSection,
};
