/**
 * HyperRelay Core State Management
 * Central store for application state to replace global variables.
 */

// Core App State
export const state = {
    // Chat & Messaging
    currentChat: 'default.json',
    isWaitingForAI: false,
    isSending: false,
    _sendingTimestamp: 0,
    isStreaming: false,  // PHASE 9.8: Dedicated flag to pause pollHistory during SSE streams
    currentAbortController: null,

    // Feature Toggles
    interactionMode: 'code',  // 'strict_chat', 'chat', 'code', 'semiauto', 'auto'
    relayEnabled: false,

    // Environment
    activeTerminalCwd: '', // Set on init
    projectRoot: '',       // Set on init

    // Editor State
    editorInstance: null,
    currentOpenFile: null,

    // Collections
    files: [],
    agents: [],
    roles: [],
    pendingAttachments: [],
    projectFiles: [], // For @ autocomplete

    // UI State
    isFirstLoad: true,
    activeExplorerPath: '',

    // Config
    aiConfig: null
};

// State Modifiers (Setters)
export const actions = {
    setChat(chatName) {
        state.currentChat = chatName;
        // Sync to window global so index.html functions (refreshContextWheel, etc.)
        // see the updated chat name immediately
        window.currentChat = chatName;
        // B5-iii-a M5: the shell-mode chat path mutates currentChat HERE, so the
        // per-(chat,agent) model dropdown must reflect here too (the chat-list
        // _setCurrentChat choke point covers the legacy path).
        if (typeof window._reflectChatModelForActiveAgent === 'function') {
            try { window._reflectChatModelForActiveAgent(); } catch (e) { /* swallow */ }
        }
        // Window-race 4a completeness (CQ CRITICAL, 2026-07-26): the chat-changed
        // announcement must fire from BOTH writers for the same reason the reflect
        // call above does -- shell mode is the DEFAULT (index.html:699) and routes
        // create / rename / delete / boot-restore through here, never through
        // chat-list's _setCurrentChat. Wiring only that one left the reload case --
        // the very repro 4a exists to fix -- still showing a false zero on the
        // grants chip. The two writers do not nest; each announces its own change.
        try {
            document.dispatchEvent(new CustomEvent('hyperrelay:chat-changed', {
                detail: { chat: chatName },
            }));
        } catch (e) { /* swallow -- a chat switch must never fail on a notification */ }
    },

    setWaiting(isWaiting) {
        state.isWaitingForAI = isWaiting;
    },

    setSending(isSending) {
        state.isSending = isSending;
        if (isSending) {
            state._sendingTimestamp = Date.now();
        }
    },

    isSendingStuck(thresholdMs = 30000) {
        return state.isSending && (Date.now() - state._sendingTimestamp) > thresholdMs;
    },

    // PHASE 9.8: Control flag for pausing pollHistory during SSE streams
    setStreaming(isStreaming) {
        state.isStreaming = isStreaming;
        // Prominent debug logging (matches backend debug_logger style)
        const timestamp = new Date().toISOString().slice(11, 23);
        const emoji = isStreaming ? '🔒' : '🔓';
        const action = isStreaming ? 'STREAM_LOCK' : 'STREAM_UNLOCK';
        console.log(`═══════════════════════════════════════════════════════════════`);
        console.log(`${emoji} [${timestamp}] [FRONTEND] ${action}`);
        console.log(`   pollHistory: ${isStreaming ? 'PAUSED' : 'RESUMED'}`);
        console.log(`═══════════════════════════════════════════════════════════════`);
        // Reactively disable/enable the chat refresh button
        const refreshBtn = document.getElementById('chat-refresh-btn');
        if (refreshBtn) {
            refreshBtn.disabled = isStreaming;
            refreshBtn.classList.toggle('opacity-30', isStreaming);
            refreshBtn.classList.toggle('cursor-not-allowed', isStreaming);
            refreshBtn.title = isStreaming ? 'Refresh disabled while AI is responding' : 'Refresh Chat';
        }
    },

    setInteractionMode(mode) {
        state.interactionMode = mode;
        // Actual persistence handled by setInteractionMode() in index.html
    },

    setFiles(files) {
        state.files = files;
    },

    setProjectFiles(files) {
        state.projectFiles = files;
    },

    setEditorInstance(instance) {
        state.editorInstance = instance;
    },

    setCurrentOpenFile(file) {
        state.currentOpenFile = file;
    },

    setConfig(config) {
        state.aiConfig = config;
    },

    addAttachment(file) {
        state.pendingAttachments.push(file);
    },

    clearAttachments() {
        state.pendingAttachments = [];
    }
};
