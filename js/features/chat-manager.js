/**
 * HyperRelay Chat Manager
 * Handles Sidebar logic: List chats, Switch, Create, Rename, Delete.
 */

import { API } from '../services/api.js';
import { state, actions } from '../core/state.js';
// chatsize-c F1: the size meter shows the chat on screen; another chat is "not read yet".
import { updateTokenBudget } from '../components/token-budget-bar.js';

const IDE_STATE_ENDPOINT = '/api/ide/state';

// HOTFIX 2026-05-22 (rho): the S7 restore-on-load hook in loadChatList below
// MUST fire only on the bootstrap call. Subsequent calls from createChat /
// renameCurrentChat / deleteCurrentChat would otherwise revert state.currentChat
// to the stale localStorage value, producing the new-chat -> previous-chat flap
// the user reported on 2026-05-22. HOTFIX-nu fixed the same bug in the legacy
// chat-list.js path, but shell-mode (always-on per index.html:604) delegates
// to ChatManager so THIS is the production code path; chat-list.js was the
// wrong file. See chat-list.js:7 for the matching gate on the legacy path.
let s7RestoreCompleted = false;

function persistIdeState(patch) {
    if (!patch || typeof patch !== 'object') return;
    // HOTFIX 2026-05-22 (upsilon): record the chat name as a self-write
    // BEFORE the POST hits the server. The server's bridge_state_delta
    // broadcast echoes back our write; the suppression window in
    // remote-state-sync.js uses this record to ignore the echo.
    if (typeof patch.chat === 'string' && patch.chat &&
        typeof window.__hrRecordSelfChatWrite === 'function') {
        try { window.__hrRecordSelfChatWrite(patch.chat); } catch (_) { /* noop */ }
    }
    fetch(IDE_STATE_ENDPOINT, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(patch)
    }).catch(() => {});
}

// Export these so we can bind them globally in app.js
export const ChatManager = {

    async loadChatList() {
        try {
            const data = await API.listChats();
            const chats = data.files || [];
            // Keep the global the ChatSwitcher + provenance pill read off of in
            // sync with this fetch (mirrors chat-list.js's classic loadChatList).
            // Without this, a shell-mode create/rename/delete refreshes the
            // hidden #chat-selector but leaves window.availableChats stale, so the
            // VISIBLE ChatSwitcher list never shows the new chat until a reload.
            window.availableChats = chats;

            const selector = document.getElementById('chat-selector');
            if (!selector) return;

            selector.innerHTML = '';

            chats.forEach(chat => {
                const option = document.createElement('option');
                option.value = chat;
                option.textContent = chat.replace('.json', '');
                if (chat === state.currentChat) option.selected = true;
                selector.appendChild(option);
            });

            // Re-render the modern ChatSwitcher list off the freshened
            // window.availableChats. It otherwise only re-syncs on heartbeat /
            // interaction-mode events, so a newly created chat stays absent from
            // the visible dropdown list until reload (the legacy #chat-selector
            // above is updated but hidden in shell mode).
            if (window.ChatSwitcher && typeof window.ChatSwitcher.sync === 'function') {
                window.ChatSwitcher.sync();
            }
            if (window.PhoneChatStrip && typeof window.PhoneChatStrip.sync === 'function') {
                window.PhoneChatStrip.sync();
            }

            // Sprint 12.7 S7 polish 3 (LA-directed 2026-05-18): restore the
            // last-active chat from localStorage on shell-mode boot.
            // HOTFIX 2026-05-22 (rho): gated to first call only via
            // s7RestoreCompleted. Subsequent calls (from createChat / rename /
            // delete) must NOT re-trigger restore -- those callers have already
            // set state.currentChat intentionally via actions.setChat() and the
            // stale hr.lastChat would revert it (the flap symptom).
            if (!s7RestoreCompleted) {
                s7RestoreCompleted = true;
                try {
                    var savedChat = localStorage.getItem('hr.lastChat');
                    if (savedChat && savedChat !== state.currentChat && chats.includes(savedChat)) {
                        setTimeout(function () {
                            if (window.HyperRelayApp && typeof window.HyperRelayApp.switchChat === 'function') {
                                window.HyperRelayApp.switchChat(savedChat);
                            }
                        }, 0);
                    } else if (savedChat && !chats.includes(savedChat)) {
                        // Stale entry: chat was deleted between sessions.
                        try { localStorage.removeItem('hr.lastChat'); } catch (e) {}
                    }
                } catch (e) {}
            }
        } catch (error) {
            console.error('Failed to load chat list:', error);
        }
    },

    async switchChat(filename) {
        // Sprint 12.7 S7 polish 3 (LA-directed 2026-05-18): persist the active
        // chat for reload restoration via loadChatList's restore hook above.
        // This switchChat is the shell-mode implementation; user-initiated
        // chat switches via the chat-switcher OR legacy dropdown still go
        // through chat-list.js's switchChat first which also calls setItem,
        // BUT this duplicate save ensures persistence even on paths that
        // call ChatManager.switchChat directly (e.g. forkChat hooks).
        try { localStorage.setItem('hr.lastChat', filename); } catch (e) {}

        if (filename === state.currentChat) return;

        actions.setChat(filename);
        updateTokenBudget(null);   // chatsize-c F1: nothing known about this chat yet
        persistIdeState({ chat: filename });

        const chatContainer = document.getElementById('chat-history');
        if (chatContainer) chatContainer.innerHTML = '';

        // Phase 24: Show loading skeleton during chat transition
        if (window.ScrollManager) window.ScrollManager.showSkeleton();

        // Reset fingerprint + force poll to bypass streaming guard and ensure DOM update
        if (typeof window.lastHistoryFingerprint !== 'undefined') window.lastHistoryFingerprint = null;
        if (window.pollHistory) window.pollHistory(true);

        // Refresh the provenance pill against the newly active chat. The live
        // shell switch path lands here but previously never invoked the pill, so
        // a fork chat showed no provenance pill on switch -- nor on boot-restore,
        // which routes through this same switchChat. Mirrors chat-list.js's
        // post-switch refresh; fire-and-forget, a pill failure never reverses the
        // switch (the pill component owns the non-fork no-op path).
        if (typeof window !== 'undefined' && window.ProvenancePill &&
            typeof window.ProvenancePill.refresh === 'function') {
            window.ProvenancePill.refresh(filename, {
                availableChats: Array.isArray(window.availableChats) ? window.availableChats : [],
                onNavigate: function (parentId) {
                    if (typeof window.switchChat === 'function') window.switchChat(parentId);
                },
            }).catch(function () { /* swallow -- pill failure must not reverse the switch */ });
        }

        // Context Wheel refresh is handled by index.html wrapper after local currentChat sync
    },

    async createChat(requestedName) {
        var fromCaller = (typeof requestedName === 'string') ? requestedName.trim() : '';
        const name = fromCaller || prompt('Enter name for new chat:');
        if (!name || !name.trim()) return;

        try {
            const data = await API.createChat(name.trim());

            // 1. Update State
            actions.setChat(data.file);
            updateTokenBudget(null);   // chatsize-c F1
            persistIdeState({ chat: data.file });
            // HOTFIX 2026-05-22 (sigma): persist hr.lastChat so the next page
            // reload (including kill-9 -> restart) restores to this freshly
            // created chat instead of the previously-active one. Without this,
            // localStorage still points at the parent and the bootstrap S7
            // restore lands the user on the wrong chat after refresh.
            try { localStorage.setItem('hr.lastChat', data.file); } catch (e) {}

            // 2. Clear UI
            const chatContainer = document.getElementById('chat-history');
            if (chatContainer) chatContainer.innerHTML = '';

            // Phase 24: Show loading skeleton during chat transition
            if (window.ScrollManager) window.ScrollManager.showSkeleton();

            // 3. Refresh List
            await this.loadChatList();

            // 4. Force Dropdown UI match
            const selector = document.getElementById('chat-selector');
            if (selector) selector.value = state.currentChat;

            // 5. Load (empty) history — force poll to bypass streaming guard
            if (typeof window.lastHistoryFingerprint !== 'undefined') window.lastHistoryFingerprint = null;
            if (window.pollHistory) window.pollHistory(true);

            // 6. Focus Input
            const input = document.getElementById('prompt-input') || document.getElementById('user-input');
            if (input) input.focus();

        } catch (error) {
            if (typeof window.showToast === 'function') window.showToast('Failed to create chat: ' + error.message, 'error');
        }
    },

    async renameCurrentChat() {
        if (state.currentChat === 'default.json') {
            if (typeof window.showToast === 'function') window.showToast('Cannot rename the default chat', 'warning');
            return;
        }

        const currentName = state.currentChat.replace('.json', '');
        const newName = prompt('Enter new name for chat:', currentName);
        if (!newName || !newName.trim() || newName.trim() === currentName) return;

        try {
            // We need to add rename to API service first, using fetch directly here for now if missing
            const response = await fetch('/api/chats/rename', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ oldName: state.currentChat, newName: newName.trim() })
            });

            if (!response.ok) throw new Error('Rename failed');

            const data = await response.json();
            actions.setChat(data.filename);
            persistIdeState({ chat: data.filename });
            // HOTFIX 2026-05-22 (sigma): see createChat above. Same rationale.
            try { localStorage.setItem('hr.lastChat', data.filename); } catch (e) {}
            await this.loadChatList();

        } catch (error) {
            if (typeof window.showToast === 'function') window.showToast('Failed to rename chat: ' + error.message, 'error');
        }
    },

    async deleteCurrentChat() {
        if (state.currentChat === 'default.json') {
            if (typeof window.showToast === 'function') window.showToast('Cannot delete the default chat', 'warning');
            return;
        }

        if (!confirm('Are you sure you want to delete this chat? This cannot be undone.')) return;

        try {
            const response = await fetch('/api/chats/delete', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ name: state.currentChat })
            });

            if (!response.ok) throw new Error('Delete failed');

            actions.setChat('default.json');
            updateTokenBudget(null);   // chatsize-c F1
            persistIdeState({ chat: 'default.json' });
            // HOTFIX 2026-05-22 (sigma): see createChat above. Same rationale.
            try { localStorage.setItem('hr.lastChat', 'default.json'); } catch (e) {}
            await this.loadChatList();
            if (window.pollHistory) window.pollHistory();

        } catch (error) {
            if (typeof window.showToast === 'function') window.showToast('Failed to delete chat: ' + error.message, 'error');
        }
    }
};
