// js/components/settings-tabs/agent-key-sharing.js
// API-key sharing for the add + edit agent forms (the "use existing key"
// dropdowns). Extracted from agent-crud.js (Option-B decomposition
// 2026-05-30). Consumed via window.* (onchange handlers); no in-code caller.
//
// settingslift S4 (the S4/S5 security ruling): a saved key never reaches the
// browser, so choosing an existing key no longer reads it. The choice is
// remembered on the key input (data-key-from-agent) and the server copies the
// key on save: the add form sends api_key_from_agent (agent-crud.js), the edit
// form asks POST /api/agents/share-key (agent-edit.js). Typing a key in the
// input clears the choice.

function rememberKeySource(dropdownId, inputId) {
    const dropdown = document.getElementById(dropdownId);
    const input = document.getElementById(inputId);
    if (!dropdown || !input) return;
    if (!input.dataset.keySourceBound) {
        input.dataset.keySourceBound = '1';
        input.addEventListener('input', () => {
            if (input.value.trim()) delete input.dataset.keyFromAgent;
        });
    }
    const fromAgent = dropdown.value;
    if (!fromAgent) {
        delete input.dataset.keyFromAgent;
        input.placeholder = 'sk-...';
        return;
    }
    const label = (dropdown.options[dropdown.selectedIndex] || {}).textContent || 'that model';
    input.value = '';
    input.dataset.keyFromAgent = fromAgent;
    input.placeholder = 'Using the saved key from ' + label.trim();
    input.dispatchEvent(new Event('input', { bubbles: true }));
    input.dataset.keyFromAgent = fromAgent;   // the input handler above must not clear it
    if (typeof showToast === 'function') {
        showToast('Using the saved key from ' + label.trim() + '. It is copied when you save.', 'success');
    }
}

/* The agent whose saved key the form chose, or '' when a key was typed or none chosen. */
function sharedKeySource(inputId) {
    const input = document.getElementById(inputId);
    if (!input || input.value.trim()) return '';
    return input.dataset.keyFromAgent || '';
}

function applyExistingKey() {
    rememberKeySource('use-existing-key', 'agent-apikey');
}

function applyExistingKeyEdit() {
    rememberKeySource('edit-use-existing-key', 'edit-agent-apikey');
}

/* Edit form: copy the chosen key into the model on the server. '' on success,
 * else the reason in words. */
async function shareKeyFromAgent(toAgentId, fromAgentId) {
    try {
        const response = await fetch('/api/agents/share-key', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ to_agent_id: toAgentId, from_agent_id: fromAgentId })
        });
        const data = await response.json().catch(() => ({}));
        return response.ok ? '' : (data.error || 'The key was not copied.');
    } catch (err) {
        return 'HyperRelay did not answer. The key was not copied.';
    }
}

window.applyExistingKey = applyExistingKey;
window.applyExistingKeyEdit = applyExistingKeyEdit;
window.sharedKeySource = sharedKeySource;
window.shareKeyFromAgent = shareKeyFromAgent;
// No ES export: all are window-only (onchange-routed and read by agent-crud.js /
// agent-edit.js through window); the barrel loads this module via a bare
// side-effect import.
