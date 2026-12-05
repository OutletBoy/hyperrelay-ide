// ========================================
// T6.8c: Widget State Manager
// Extracted from index.html inline script
// Phase 28/29: Fixes UI Amnesia - preserves button states across chat re-renders
// ========================================

/**
 * Phase 29: Simple hash function for deterministic IDs
 * Creates consistent hash from string content
 */
function simpleHash(str) {
    let hash = 0;
    for (let i = 0; i < str.length; i++) {
        const char = str.charCodeAt(i);
        hash = ((hash << 5) - hash) + char;
        hash = hash & hash; // Convert to 32-bit integer
    }
    return Math.abs(hash).toString(36);
}

/**
 * Generate a unique ID for widget state tracking
 * Phase 29: For shell commands, uses deterministic hash of command content
 * Format: {type}_{messageId}_{identifier}
 * Examples:
 *   - patch_msg123_styles.css
 *   - file_msg456_index.html
 *   - shell_msg789_h3x9a2 (hash of command)
 */
function generateWidgetId(type, messageId, identifier) {
    // Phase 29: For shell commands, use hash for deterministic ID
    if (type === 'shell') {
        const hash = simpleHash(String(identifier));
        return `${type}_${messageId}_${hash}`;
    }

    // For other types, sanitize identifier
    const sanitized = String(identifier).replace(/[^a-zA-Z0-9._-]/g, '_').substring(0, 100);
    return `${type}_${messageId}_${sanitized}`;
}

/**
 * Store widget state in localStorage
 * Phase 29: Extended to store output text for terminal commands
 * States: 'applied', 'reverted', 'executed', 'failed'
 */
function setWidgetState(uniqueId, state, output = null) {
    try {
        let states = JSON.parse(localStorage.getItem('widget_states') || '{}');
        states[uniqueId] = {
            state: state,
            timestamp: Date.now(),
            output: output // Phase 29: Store command output
        };
        localStorage.setItem('widget_states', JSON.stringify(states));
        console.log(`[Phase 28/29] State saved: ${uniqueId} = ${state}${output ? ' (with output)' : ''}`);
    } catch (e) {
        console.warn('[Phase 28] Failed to save widget state:', e);
    }
}

/**
 * Retrieve widget state from localStorage
 * Phase 29: Returns full state object including output
 * Returns: { state: string, output: string, timestamp: number } | undefined
 */
function getWidgetState(uniqueId) {
    try {
        let states = JSON.parse(localStorage.getItem('widget_states') || '{}');
        return states[uniqueId];
    } catch (e) {
        console.warn('[Phase 28] Failed to retrieve widget state:', e);
        return undefined;
    }
}

/**
 * Clear widget state (used when undoing)
 */
function clearWidgetState(uniqueId) {
    try {
        let states = JSON.parse(localStorage.getItem('widget_states') || '{}');
        delete states[uniqueId];
        localStorage.setItem('widget_states', JSON.stringify(states));
        console.log(`[Phase 28] State cleared: ${uniqueId}`);
    } catch (e) {
        console.warn('[Phase 28] Failed to clear widget state:', e);
    }
}

// ========================================
// B5-iii-a / modeldefaults-b: per-(chat, agent) in-chat model override seam
// ----------------------------------------------------------------
// The server-backed store lives in js/services/chat-model-choice.js (B2).
// widget-state.js preserves the four exported/global names and delegates to
// window.ChatModelChoice so every existing caller keeps working unchanged.
// ========================================
window._chatActiveModels = window._chatActiveModels || {};

function saveChatActiveModels() {
    if (window.ChatModelChoice && typeof window.saveChatActiveModels === 'function'
        && window.saveChatActiveModels !== saveChatActiveModels) {
        return window.saveChatActiveModels();
    }
}

function loadChatActiveModels() {
    if (window.ChatModelChoice && typeof window.ChatModelChoice.loadChat === 'function') {
        window.ChatModelChoice.loadChat(window.currentChat || 'default.json');
    }
    return window._chatActiveModels;
}

function setChatActiveModel(chat, agentId, modelId, opts) {
    if (window.ChatModelChoice && typeof window.ChatModelChoice.setChoice === 'function') {
        return window.ChatModelChoice.setChoice(chat, agentId, modelId, opts);
    }
    if (!chat || !agentId) return;
    const map = window._chatActiveModels || (window._chatActiveModels = {});
    if (!map[chat]) map[chat] = {};
    if (modelId) {
        map[chat][agentId] = modelId;
    } else {
        delete map[chat][agentId];
        if (Object.keys(map[chat]).length === 0) delete map[chat];
    }
}

function getChatActiveModel(chat, agentId) {
    if (window.ChatModelChoice && typeof window.ChatModelChoice.getChoice === 'function') {
        return window.ChatModelChoice.getChoice(chat, agentId);
    }
    if (!chat || !agentId) return undefined;
    const map = window._chatActiveModels || {};
    return map[chat] ? map[chat][agentId] : undefined;
}

window.saveChatActiveModels = saveChatActiveModels;
window.loadChatActiveModels = loadChatActiveModels;
window.setChatActiveModel = setChatActiveModel;
window.getChatActiveModel = getChatActiveModel;

// ========================================
// Window Exposures (for cross-module access)
// ========================================
window.simpleHash = simpleHash;
window.generateWidgetId = generateWidgetId;
window.setWidgetState = setWidgetState;
window.getWidgetState = getWidgetState;
window.clearWidgetState = clearWidgetState;

// ========================================
// ES6 Exports
// ========================================
export {
    simpleHash,
    generateWidgetId,
    setWidgetState,
    getWidgetState,
    clearWidgetState,
    setChatActiveModel,
    getChatActiveModel,
    loadChatActiveModels,
    saveChatActiveModels
};
