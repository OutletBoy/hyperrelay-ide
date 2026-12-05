// js/components/poll-history/fetch.js
// pollhistmono (2026-09-25): split out of js/components/poll-history.js,
// which stays the entry file every importer uses and publishes pollHistory
// on window. Fetch /api/history, keep lastHistory in step, render only when
// something changed, and drive the typing / connection indicators.

import { unwrapChatEnvelope } from '../../services/chat-envelope-client.js';
import { renderHistory } from './render.js';
import { scrollToBottom } from './widgets.js';

async function pollHistory(force = false) {
    if (isShellMode && window.HyperRelayApp && typeof window.HyperRelayApp.pollHistory === 'function') {
        return await window.HyperRelayApp.pollHistory(force);
    }
    try {
        const response = await fetch(`/api/history?chat=${encodeURIComponent(currentChat)}`);
        if (!response.ok) return;
        const payload = await response.json();
        // Dual-shape (Track-3 S1b): /api/history streams the file verbatim --
        // a legacy bare array OR the wrapped {chat_uuid, messages} envelope.
        // Unwrap ONCE (shared rule: js/services/chat-envelope-client.js);
        // every lastHistory consumer keeps receiving a bare array. This legacy
        // path is default-unreachable (the shell delegates at :6-7) --
        // hardened as defense-in-depth. The uuid is read-only state -- the
        // server owns it (F6b); the client NEVER sends it back.
        const { chat_uuid, messages: history } = unwrapChatEnvelope(payload);
        window.currentChatUuid = chat_uuid;
        lastHistory = history;  // Store for revert function
        window.lastHistory = history;

        // Skip re-rendering if waiting for AI (to preserve loading indicator)
        if (isWaitingForAI && !force) return;

        if (force || history.length !== currentHistoryLength) {
            renderHistory(history);
            currentHistoryLength = history.length;
            scrollToBottom();
        }
        const now = new Date();
        lastUpdated.textContent = 'Last updated: ' + now.toLocaleTimeString();

        // Typing Indicator Logic
        if (statusIndicator && history.length > 0) {
            const lastMsg = history[history.length - 1];
            const sender = lastMsg.sender || lastMsg.author || '';
            const isUserLast = sender === 'User';

            if (isUserLast) {
                // User sent last message -> Agent is thinking
                const target = lastMsg.target || 'windsurf';
                const agentName = target.charAt(0).toUpperCase() + target.slice(1);
                statusIndicator.setThinking(agentName);
            } else {
                // Agent replied -> Clear thinking, show connected.
                statusIndicator.clearThinking();
                // Sprint 12.7 dead-code sweep 2026-05-22: removed the
                // Windsurf-sender external-AI auto-trigger block.  Sender
                // ===  'windsurf' was a property of the pre-clean-room
                // Windsurf-IDE-coupling era; sender is never 'windsurf' on
                // new turns (only real agent ids + 'User'), so the
                // autoTriggerExternalAI() call site is unreachable.  Old
                // chat-history JSON files with sender='windsurf' messages
                // still render fine via the historical-message paths
                // elsewhere in this file -- only the LIVE auto-trigger
                // is retired.
            }
        } else if (statusIndicator) {
            statusIndicator.setConnected();
        }
    } catch (error) {
        console.error('Polling error:', error);
        if (statusIndicator) statusIndicator.setDisconnected(error.message);
        // Also update the connection status element directly
        const connStatus = document.getElementById('connection-status');
        if (connStatus) {
            connStatus.innerHTML = '<i class="ri-error-warning-line mr-1"></i> Disconnected';
            connStatus.classList.remove('text-white');
            connStatus.classList.add('text-red-400');
        }
    }
}

export { pollHistory };
