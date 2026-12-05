// js/components/poll-history/render.js
// pollhistmono (2026-09-25): split out of js/components/poll-history.js,
// which stays the entry file every importer uses. Incremental chat-history
// DOM sync: collect stale message nodes (with the live-stream guards), append
// only messages not yet on screen, restore server order, then scroll and
// initialise widgets. renderHistory was one 217-line function; the steps
// below are its original blocks, unchanged, each in its own function.

import { initializeDynamicWidgets, scrollToBottom } from './widgets.js';

// A node the garbage collector must never remove even though its id is not
// in the server's history (live streams, thinking bubbles, stopped bubbles).
function isProtectedFromGc(el, msgId) {
    // Preserve: thinking bubbles, temp messages, tool-continue bubbles, stopped bubbles, and valid messages
    // PROMPT 8 FIX: Protect tool-continue bubbles from GC until Auto-Pilot scans them
    // PHASE 35.1: Protect stopped_ bubbles (user stopped generation mid-stream)
    const isToolContinue = msgId && msgId.startsWith('tool-continue-');
    const isStopped = msgId && msgId.startsWith('stopped_');
    const isExtStream = msgId && msgId.startsWith('ext-stream-');
    // PHASE 5.1 FIX: Protect IDE streaming bubbles from GC.
    // During sendMessageStreaming, the bubble has data-msg-id="streaming"
    // and id="stream-bubble-<ts>". If pollHistory fires before the
    // stream completes, these would be garbage-collected since
    // "streaming" is not in the server's valid message IDs.
    const isIdeStreaming = msgId === 'streaming' || (el.id && el.id.startsWith('stream-bubble-'));
    // T3.3.4 A.8: Protect Orchestra lifecycle bubbles from GC.
    // Supervisor and worker streaming bubbles have data-msg-id like
    // "orchestra-supervisor-<ts>" / "orchestra-worker-<ts>" which are
    // not in the server's valid message IDs.
    const isOrchestraStream = msgId && (msgId.startsWith('orchestra-supervisor-') || msgId.startsWith('orchestra-worker-'));
    // FIX2 (2026-07-20 handoff-stream-liveness): structural GC guard -- any
    // element carrying this marker is ACTIVELY STREAMING and must never be
    // collected, regardless of its id scheme. Set at bubble creation, cleared
    // at finalize (see relay-orchestrator.js's handoff bubble). Future live-bubble
    // sources adopt this marker instead of needing a new allowlist entry here.
    const isLiveStreamMarked = typeof el.hasAttribute === 'function' && el.hasAttribute('data-live-stream');
    // Explicit floor for the Rebuild relay-handoff bubble (relay-orchestrator.js
    // "rebuild-handoff-<ts>-<rand>"): belt-and-suspenders alongside the marker
    // above, and also covers the brief finished-but-not-yet-synced window after
    // the marker is cleared but before the target agent's message is persisted.
    const isRebuildHandoffStream = el.id && el.id.startsWith('rebuild-handoff-');
    const isSpecial = msgId === 'relay-thinking' || (el.id && el.id.startsWith('temp-')) || el.id === 'ai-loading' || isToolContinue || isStopped || isExtStream || isIdeStreaming || isOrchestraStream || isLiveStreamMarked || isRebuildHandoffStream;
    return isSpecial;
}

// Cleanup: Remove stale DOM elements (handles time-travel/reverts).
// Returns how many nodes were removed.
function collectStaleMessages(validIds) {
    const currentMsgs = Array.from(document.querySelectorAll('[data-msg-id]'));
    let removedCount = 0;
    currentMsgs.forEach(el => {
        const msgId = el.dataset.msgId;
        if (!validIds.has(msgId) && !isProtectedFromGc(el, msgId)) {
            el.remove();
            removedCount++;
        }
    });
    if (removedCount > 0) {
        console.log(`[Phase 32] Garbage collected ${removedCount} stale message(s)`);
    }
    return removedCount;
}

// Determine message body content (Hybrid: Content Array vs Legacy String)
function buildMessageBodyHtml(msg, msgId, isUser) {
    let messageBodyHtml = '';

    if (Array.isArray(msg.content) && msg.content.length > 0 && !isUser) {
        // Phase 1.7.2: Use SequentialRenderer for structured content
        messageBodyHtml = SequentialRenderer.render(msg.content, msgId);
    } else {
        // Fallback: Use string content
        const textContent = (typeof msg.message === 'string' ? msg.message : '') ||
            (typeof msg.content === 'string' ? msg.content : '') || '';

        if (isUser) {
            messageBodyHtml = formatMessageWithCode(textContent)
                .replace(/@([\w\-./\\]+\.\w+)/g, '<span class="at-mention-link" data-file="$1">@$1</span>');
        } else {
            messageBodyHtml = formatAIResponseSafe(textContent, msgId);
        }
    }
    return messageBodyHtml;
}

// Build attachment HTML
function buildAttachmentHtml(msg) {
    let attachmentHtml = '';
    if (msg.attachments && msg.attachments.length > 0) {
        msg.attachments.forEach(att => {
            if (att.type === 'image') {
                if (att.note) {
                    const filename = att.filename || 'image.png';
                    attachmentHtml += `<div class="mt-2 px-3 py-2 bg-red-900/30 border border-red-700 rounded flex items-center gap-2 text-xs">
                        <i class="fa-solid fa-exclamation-triangle text-red-400 text-lg"></i>
                        <div class="flex flex-col">
                            <span class="text-red-300 font-medium">${filename}</span>
                            <span class="text-red-400 text-xs">${att.note}</span>
                        </div>
                    </div>`;
                    return;
                }
                if (att.path) {
                    let imagePath = att.path;
                    if (imagePath.match(/^[A-Za-z]:\\/)) {
                        const match = imagePath.match(/relay[\\/]attachments[\\/](.+)$/);
                        if (match) imagePath = `relay/attachments/${match[1]}`;
                    }
                    imagePath = imagePath.replace(/\\/g, '/');
                    attachmentHtml += `<div class="mt-2">
                        <img src="${imagePath}" alt="${att.filename || 'Image'}"
                             class="max-w-xs max-h-60 rounded-lg border border-slate-600 shadow-md cursor-pointer hover:opacity-90 transition"
                             onclick="window.open(this.src, '_blank')"
                             onerror="this.onerror=null; try { const p=this.parentElement; if(!p) return; p.innerHTML='<div class=\\'text-xs text-red-400\\'>❌ Image not found</div>'; } catch(e) {}" />
                    </div>`;
                } else {
                    const filename = att.filename || 'image.png';
                    const sizeKB = att.size ? Math.round(att.size / 1024) : '?';
                    attachmentHtml += `<div class="mt-2 px-3 py-2 bg-gray-800/50 border border-gray-700 rounded flex items-center gap-2 text-xs text-gray-400">
                        <i class="fa-solid fa-image text-blue-400 text-lg"></i>
                        <div class="flex flex-col">
                            <span class="text-gray-300 font-medium">${filename}</span>
                            <span class="text-gray-500">${sizeKB} KB • ${att.mime || 'image/png'}</span>
                            <span class="text-red-400 text-xs">⚠️ Path missing</span>
                        </div>
                    </div>`;
                }
            }
        });
    }
    return attachmentHtml;
}

// Sprint 12.7 HOTFIX-beta: route historical replays through buildTurnShell
// so the .chat-turn class triggers hover-tray's MutationObserver. Restores
// revert/fork/copy access on past messages (Issue 2). Content nests inside
// .chat-body via the .msg-body wrapper preserved verbatim from the legacy
// markup -- 5 descendant queriers continue to resolve (MCC line 118,
// revert_service.js:198/:474, edit-message.js:40, external-stream-handler.js:299).
// Returns the inserted message node.
function insertMessageNode(msgId, isUser, senderName, messageBodyHtml, attachmentHtml, model = null) {
    let insertedMessageNode;
    if (typeof window.buildTurnShell === 'function') {
        const role = isUser ? 'user' : 'assistant';
        const providerLabel = isUser ? null : senderName;
        // modelname: an assistant turn's rail names the model that wrote it.
        const shell = window.buildTurnShell(role, providerLabel, null, false, msgId, isUser ? null : model);
        const bodyWrapper = document.createElement('div');
        bodyWrapper.className = isUser
            ? 'text-sm text-gray-200 leading-relaxed break-words msg-body'
            : 'text-sm text-gray-300 leading-relaxed break-words msg-body';
        bodyWrapper.innerHTML = messageBodyHtml + attachmentHtml;
        shell.body.appendChild(bodyWrapper);
        chatHistory.appendChild(shell.article);
        if (isUser && typeof window.applyUserBubbleCollapse === 'function') {
            window.applyUserBubbleCollapse(shell.article);
        }
        insertedMessageNode = shell.article;
    } else {
        // Defensive fallback: chat-render.js failed to publish buildTurnShell.
        // Emit legacy markup so the conversation still renders rather than crashing.
        let html;
        if (isUser) {
            html = '<div class="chat-message user-msg relative group" data-msg-id="' + msgId + '">' +
                '<div class="text-sm text-gray-200 leading-relaxed break-words msg-body">' +
                messageBodyHtml + attachmentHtml +
                '</div></div>';
        } else {
            html = '<div class="ai-message chat-message ai-msg relative group" data-msg-id="' + msgId + '">' +
                '<div class="text-sm text-gray-300 leading-relaxed break-words msg-body">' +
                messageBodyHtml + attachmentHtml +
                '</div></div>';
        }
        chatHistory.insertAdjacentHTML('beforeend', html);
        insertedMessageNode = document.querySelector(`[data-msg-id="${msgId}"]`);
    }
    return insertedMessageNode;
}

// Append-Only Logic for one message. Returns true when a NEW node was added.
function appendMessageIfNew(msg, index) {
    if (msg && msg.role === 'ide_event') return false;
    if (msg && msg.role === 'fork_provenance') return false;
    if (window.MessageActions && typeof window.MessageActions.shouldRenderAsTurn === 'function'
        && msg && msg.role && !window.MessageActions.shouldRenderAsTurn(msg.role)) {
        return false;
    }
    const msgId = msg.id || `legacy_${index}`;
    const sender = msg.sender || msg.author || 'Unknown';

    // SKIP if message already exists in DOM
    const existingMessageNode = document.querySelector(`[data-msg-id="${msgId}"]`);
    if (existingMessageNode) {
        window.HeartbeatPinUI?.syncMessageNode?.(existingMessageNode, msg, msgId);
        return false;
    }

    // --- BEGIN MESSAGE HTML CONSTRUCTION (Phase 1.7.2: Hybrid) ---
    const isUser = sender === 'User';
    const messageBodyHtml = buildMessageBodyHtml(msg, msgId, isUser);
    const senderName = isUser ? 'User' : sender;
    const attachmentHtml = buildAttachmentHtml(msg);
    const model = window.TurnIdentity ? window.TurnIdentity.modelOf(msg) : null;
    const insertedMessageNode = insertMessageNode(msgId, isUser, senderName, messageBodyHtml, attachmentHtml, model);
    window.HeartbeatPinUI?.syncMessageNode?.(insertedMessageNode, msg, msgId);
    // --- END MESSAGE HTML CONSTRUCTION ---
    return true;
}

// CRITICAL FIX: Re-order DOM elements to match server history order
// Messages can arrive out of order during streaming/relay handoffs
function reorderToServerOrder(history) {
    const chatContainer = document.getElementById('chat-history');
    const msgElements = Array.from(chatContainer.querySelectorAll('[data-msg-id]'));

    // Build index map from server history (source of truth)
    const orderMap = new Map();
    history.forEach((msg, idx) => {
        const msgId = msg.id || `legacy_${idx}`;
        orderMap.set(msgId, idx);
    });

    // Sort DOM elements by their server index
    msgElements.sort((a, b) => {
        const idxA = orderMap.get(a.dataset.msgId) ?? 9999;
        const idxB = orderMap.get(b.dataset.msgId) ?? 9999;
        return idxA - idxB;
    });

    // Re-append in correct order (moves existing elements)
    msgElements.forEach(el => chatContainer.appendChild(el));
}

// ========== PHASE 32: INCREMENTAL DOM RENDERING ==========
// No longer nukes chatHistory.innerHTML - only appends NEW messages
function renderHistory(history) {
    // 1. Build set of valid message IDs from server history
    const validIds = new Set(history.map((msg, index) => msg.id || `legacy_${index}`));

    // 2. Cleanup: Remove stale DOM elements (handles time-travel/reverts)
    const removedCount = collectStaleMessages(validIds);

    // 3. Append-Only Logic - only add NEW messages
    let newNodesCount = 0;
    history.forEach((msg, index) => {
        if (appendMessageIfNew(msg, index)) newNodesCount++;
    });

    // 4. Post-render operations (only if DOM changed)
    if (newNodesCount > 0 || removedCount > 0) {
        console.log(`[Phase 32] Incremental update: +${newNodesCount} added, -${removedCount} removed`);

        reorderToServerOrder(history);

        scrollToBottom('auto');

        // Initialize widgets for new elements only (idempotent)
        setTimeout(() => initializeDynamicWidgets(), 50);
    }
}

export {
    renderHistory,
    isProtectedFromGc,
    collectStaleMessages,
    buildMessageBodyHtml,
    buildAttachmentHtml,
    insertMessageNode,
    appendMessageIfNew,
    reorderToServerOrder,
};
