// js/components/settings-tabs/agent-capabilities-ui.js
// Add-view capability surface: the capability/visibility UI helpers (show/hide
// controls, temp label, thinking no-op stub). The former client-side capability
// mirror (the preset->capability descriptor stub) was DELETED in Epic B B5-ii-a:
// the add view now sources its capability descriptor from the server preview
// endpoint (GET /api/engine-rebuild/agent-capabilities/preview), so the server
// is the single capability truth and there is no JS mirror to drift. Extracted
// from agent-crud.js (Option-B decomposition 2026-05-30). updateCapabilitiesUI
// triggers a claude-code status check, so we import that helper here.

import { checkClaudeCodeStatus } from './agent-claude-code.js';

function updateTempLabel(context, value) {
    const labelId = context === 'add' ? 'temp-value-add' : 'temp-value-edit';
    const label = document.getElementById(labelId);
    if (label) {
        const temp = parseFloat(value);
        let desc = 'Balanced';
        if (temp < 0.5) desc = 'Precise';
        else if (temp > 1.5) desc = 'Creative';
        label.textContent = `${temp.toFixed(1)} - ${desc}`;
    }
}

// updateThinkingUI is retained as a no-op stub to preserve the
// renderEditAgentView's onchange="updateThinkingUI('edit')" handler
// reference until the legacy edit cortex panel is fully retired in a
// future task. The new component manages its own visibility.
function updateThinkingUI(_context) {
    // Capability-driven component handles enable/disable internally.
    return;
}

function updateCapabilitiesUI(context, provider, model) {
    const claudeCodeControls = document.getElementById(`claude-code-controls-${context}`);
    const apiKeySection = document.getElementById(`api-key-section-${context}`);
    const cognitiveMount = document.getElementById(`cognitive-params-${context}`);
    const imageModelWrap = document.getElementById(`google-image-model-wrap-${context}`);

    const modelLower = (model || '').toLowerCase();
    const isGoogle = provider === 'google' || modelLower.includes('gemini');
    const isClaudeCode = provider === 'claude_code';

    // Hide/show API key section
    if (apiKeySection) {
        apiKeySection.style.display = isClaudeCode ? 'none' : '';
    }

    if (claudeCodeControls) {
        if (isClaudeCode) {
            claudeCodeControls.classList.remove('hidden');
            checkClaudeCodeStatus(context);
        } else {
            claudeCodeControls.classList.add('hidden');
        }
    }

    // Show the legacy Google image-model selector for Google models only.
    if (imageModelWrap) {
        if (isGoogle && !isClaudeCode) {
            imageModelWrap.classList.remove('hidden');
        } else {
            imageModelWrap.classList.add('hidden');
        }
    }

    // SB-5.23 Wave 3a Task 2: capability-driven mount for non-claude_code.
    // The component is fetched + mounted by loadPresetData (add view) or
    // by showEditAgentView (edit view); this hook only flips visibility.
    if (cognitiveMount) {
        if (isClaudeCode) {
            cognitiveMount.classList.add('hidden');
        } else {
            cognitiveMount.classList.remove('hidden');
        }
    }
}

window.updateTempLabel = updateTempLabel;
window.updateThinkingUI = updateThinkingUI;
window.updateCapabilitiesUI = updateCapabilitiesUI;

export { updateCapabilitiesUI };
