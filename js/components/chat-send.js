// js/components/chat-send.js
// T6.4a: Chat send functions extracted from index.html
// Covers: approveAgentTool, rejectAgentTool, sendMessage
//
// oneengine-a: there is one engine. The approval card these two answer
// (approval-card.js) belonged to the old engine's turns, whose approve route
// is removed -- the new engine's approvals are rebuild-approval-card.js. A
// card left on screen says so in plain words instead of posting anywhere.
// The legacy send that lived here (a two-step post to the old V1 route) is
// gone: every send is the page's one send, on the new engine.
import { oldEngineRemovedWords } from '../services/engine_dispatcher.js';

function sayOldEngineRemoved(sessionId) {
    const card = document.querySelector('.approval-card[data-session-id="' + sessionId + '"]');
    if (card) {
        card.querySelectorAll('button').forEach((btn) => {
            btn.disabled = true;
            btn.classList.add('opacity-50', 'cursor-not-allowed');
        });
        const line = document.createElement('div');
        line.className = 'mt-2 text-xs text-amber-300 px-4 pb-2';
        line.textContent = oldEngineRemovedWords();
        card.appendChild(line);
    }
    if (typeof window.showToast === 'function') window.showToast(oldEngineRemovedWords(), 'error');
}

async function approveAgentTool(sessionId) {
    sayOldEngineRemoved(sessionId);
}

async function rejectAgentTool(sessionId) {
    sayOldEngineRemoved(sessionId);
}

async function sendMessage() {
    if (window.HyperRelayApp && typeof window.HyperRelayApp.sendMessage === 'function') {
        return await window.HyperRelayApp.sendMessage();
    }
    if (typeof window.sendMessageStreaming === 'function') {
        return await window.sendMessageStreaming();
    }
    if (typeof window.showToast === 'function') window.showToast(oldEngineRemovedWords(), 'error');
    return undefined;
}

// ================================================================
// WINDOW EXPOSURE
// ================================================================
window.approveAgentTool = approveAgentTool;
window.rejectAgentTool = rejectAgentTool;
window.sendMessage = sendMessage;

// ================================================================
// EXPORTS
// ================================================================
export {
    approveAgentTool,
    rejectAgentTool,
    sendMessage,
};
