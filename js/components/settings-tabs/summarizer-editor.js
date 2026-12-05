// js/components/settings-tabs/summarizer-editor.js
// T6.3d: renderSummarizerEditor + saveSummarizerSection
// Extracted from index.html (Summarizer / SRE Agent Editor block)

async function renderSummarizerEditor(container) {
    const summarizer = aiConfig?.summarizer || {};
    const isEnabled = !!summarizer.enabled;

    // Find the agent assigned the summarizer role from cached agents
    let summarizerAgent = null;
    try {
        const res = await fetch('/api/agents?include_disabled=true');
        if (res.ok) {
            const data = await res.json();
            const agents = data.agents || [];
            summarizerAgent = agents.find(a => a.is_summarizer === true);
        }
    } catch (e) { /* silent */ }

    const assignedModel = summarizerAgent ? summarizerAgent.model : null;
    const assignedName = summarizerAgent ? summarizerAgent.name : null;
    const hasKey = summarizerAgent ? !!summarizerAgent.api_key : false;

    // Build status display for the assigned model
    let assignedHtml;
    if (summarizerAgent) {
        const keyStatus = hasKey
            ? '<span class="text-green-400 text-[10px]"><i class="fa-solid fa-check-circle mr-0.5"></i>Key set</span>'
            : '<span class="text-red-400 text-[10px]"><i class="fa-solid fa-triangle-exclamation mr-0.5"></i>No API key</span>';
        assignedHtml = `
            <div class="flex items-center justify-between bg-teal-900/30 border border-teal-600/30 rounded-lg px-3 py-2.5">
                <div>
                    <div class="text-sm font-semibold text-gray-200">Assigned Model</div>
                    <div class="text-xs text-gray-500">The LLM powering the summarization engine.</div>
                </div>
                <div class="text-right">
                    <div class="text-sm font-mono text-teal-200">${assignedName}</div>
                    <div class="text-[10px] text-gray-400">${assignedModel}</div>
                    <div class="mt-0.5">${keyStatus}</div>
                </div>
            </div>`;
    } else {
        assignedHtml = `
            <div class="bg-amber-900/20 border border-amber-600/30 rounded-lg px-3 py-2.5">
                <div class="flex items-start gap-2">
                    <i class="fa-solid fa-triangle-exclamation text-amber-400 mt-0.5 text-xs"></i>
                    <div class="text-xs text-amber-300/80">
                        <span class="font-semibold">No Summarizer Assigned:</span> Go to the <strong>Models</strong> tab and assign the
                        <span class="bg-teal-600/40 text-teal-200 px-1 py-0.5 rounded text-[10px] font-bold">SUMMARIZER</span>
                        role to one of the configured models. That model and its API key power the summarization engine.
                    </div>
                </div>
            </div>`;
    }

    container.innerHTML = `
        <div class="space-y-4">
            <div class="flex items-center justify-between">
                <h4 class="text-sm font-bold text-teal-300 flex items-center gap-2">
                    <i class="fa-solid fa-compress"></i> Summarizer (SRE Agent)` + _infoTip("The Summarizer agent creates checkpoint summaries of long conversations to preserve context. Assign the Summarizer role to a model on the Models tab.") + `
                </h4>
            </div>
            <p class="text-xs text-gray-400">The Summarizer agent creates checkpoint summaries of long conversations. Assign the <strong>Summarizer</strong> role to a model on the Models tab to configure which LLM and API key are used.</p>

            <div class="space-y-3 bg-black/20 border border-teal-600/20 rounded-lg p-4">
                <div class="flex items-center justify-between">
                    <div>
                        <div class="text-sm font-semibold text-gray-200">Enable Summarizer</div>
                        <div class="text-xs text-gray-500">Automatically create checkpoints during long conversations.</div>
                    </div>
                    <label class="relative inline-flex items-center cursor-pointer">
                        <input type="checkbox" id="summarizer-enabled" ${isEnabled ? 'checked' : ''} class="sr-only peer">
                        <div class="w-11 h-6 bg-gray-600 peer-focus:outline-none peer-focus:ring-2 peer-focus:ring-teal-500 rounded-full peer peer-checked:after:translate-x-full peer-checked:after:border-white after:content-[''] after:absolute after:top-[2px] after:left-[2px] after:bg-white after:border-gray-300 after:border after:rounded-full after:h-5 after:w-5 after:transition-all peer-checked:bg-teal-600"></div>
                    </label>
                </div>
                ${assignedHtml}
                <div class="bg-teal-900/20 border border-teal-600/20 rounded-lg px-3 py-2">
                    <div class="flex items-start gap-2">
                        <i class="fa-solid fa-circle-info text-teal-400 mt-0.5 text-xs"></i>
                        <div class="text-xs text-teal-300/80">
                            <span class="font-semibold">How it works:</span> The summarizer uses the model and API key from the agent with the
                            <span class="bg-teal-600/40 text-teal-200 px-1 py-0.5 rounded text-[10px] font-bold">SUMMARIZER</span>
                            role on the <strong>Models</strong> tab. Change the assignment there to switch models.
                        </div>
                    </div>
                </div>
            </div>

            <div class="flex justify-end">
                <button onclick="saveSummarizerSection()" class="bg-teal-600 hover:bg-teal-500 text-white px-4 py-2 rounded-lg text-sm font-medium transition-colors flex items-center gap-2">
                    <i class="fa-solid fa-save"></i> Save Summarizer
                </button>
            </div>
        </div>
    `;
}

async function saveSummarizerSection() {
    if (!aiConfig) { showNotification('Config not loaded', 'error'); return; }
    if (!aiConfig.summarizer) aiConfig.summarizer = {};

    const enabledEl = document.getElementById('summarizer-enabled');
    if (enabledEl) aiConfig.summarizer.enabled = !!enabledEl.checked;

    try {
        const response = await fetch('/api/config', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(aiConfig)
        });
        if (response.ok) {
            showNotification('Summarizer settings saved', 'success');
        } else {
            // permsafe-B R2: a refused save says why (window.hrSaveRefusal).
            showNotification(await window.hrSaveRefusal(response,
                'Failed to save Summarizer settings'), 'error');
        }
    } catch (error) {
        showNotification('Error: ' + error.message, 'error');
    }
}

// ================================================================
// WINDOW EXPOSURE
// ================================================================
window.renderSummarizerEditor = renderSummarizerEditor;
window.saveSummarizerSection = saveSummarizerSection;

// ================================================================
// EXPORTS
// ================================================================
export {
    renderSummarizerEditor,
    saveSummarizerSection,
};
