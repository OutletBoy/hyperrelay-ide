import { extractHeartbeatPin } from '../services/heartbeat-pins-api.js';

let managerFilter = null;

function getPinRefs(message) {
    if (!message || !Array.isArray(message.heartbeat_pin_refs)) {
        return [];
    }
    return message.heartbeat_pin_refs
        .map((item) => String(item || '').trim())
        .filter(Boolean);
}

function escapeInlineValue(value) {
    return String(value || '').replace(/\\/g, '\\\\').replace(/'/g, "\\'");
}

function normalizeChatFile(chatFile) {
    return String(chatFile || 'default.json').trim() || 'default.json';
}

function notify(message, type = 'success') {
    if (typeof window.showNotification === 'function') {
        window.showNotification(message, type);
        return;
    }
    if (typeof window.showToast === 'function') {
        window.showToast(message, type);
    }
}

function getHistoryMessageRecord(messageId) {
    const normalizedMessageId = String(messageId || '').trim();
    if (!normalizedMessageId) {
        return null;
    }
    try {
        const history = Array.isArray(window.lastHistory) ? window.lastHistory : [];
        if (!history.length) {
            return null;
        }
        return history.find((item) => String(item?.id || '').trim() === normalizedMessageId) || null;
    } catch (_) {
        return null;
    }
}

function setManagerFilter(filter) {
    const messageId = String(filter?.messageId || '').trim();
    const pinIds = Array.isArray(filter?.pinIds)
        ? filter.pinIds.map((item) => String(item || '').trim()).filter(Boolean)
        : [];
    if (!messageId && !pinIds.length) {
        managerFilter = null;
        return null;
    }
    managerFilter = {
        chatFile: normalizeChatFile(filter?.chatFile),
        messageId,
        pinIds,
    };
    return { ...managerFilter };
}

function getManagerFilter() {
    return managerFilter ? { ...managerFilter } : null;
}

function buildBadgeHtml(message) {
    const refs = getPinRefs(message);
    if (!refs.length) {
        return '';
    }
    const messageId = escapeInlineValue(message?.id || '');
    const countSuffix = refs.length > 1 ? ` x${refs.length}` : '';
    return '<button onclick="openHeartbeatPinManagerForMessage(\'' + messageId + '\')" ' +
        'class="inline-flex items-center gap-1 rounded-full border border-amber-500/30 bg-amber-600/10 px-2 py-0.5 text-[10px] font-semibold text-amber-200 hover:bg-amber-600/20 transition-colors" ' +
        'title="Manage Heartbeat pins linked to this message">' +
        '<i class="fa-solid fa-thumbtack"></i><span>📌' + countSuffix + '</span></button>';
}

function buildActionHtml(messageId, message) {
    const normalizedMessageId = String(messageId || '').trim();
    if (!normalizedMessageId) {
        return '';
    }
    const hasPins = getPinRefs(message).length > 0;
    const escapedId = escapeInlineValue(normalizedMessageId);
    if (hasPins) {
        return '<button onclick="openHeartbeatPinManagerForMessage(\'' + escapedId + '\')" class="text-gray-600 hover:text-amber-300 transition-colors" title="Manage Pins">' +
            '<i class="fa-solid fa-thumbtack text-xs"></i></button>';
    }
    return '<button onclick="requestHeartbeatPinFromMessage(\'' + escapedId + '\')" class="text-gray-600 hover:text-amber-300 transition-colors" title="Pin for Heartbeat">' +
        '<i class="fa-solid fa-thumbtack text-xs"></i></button>';
}

function ensureLeftCluster(headerRow, actionsHost) {
    if (!headerRow) {
        return null;
    }
    const existingCluster = headerRow.querySelector('[data-heartbeat-pin-left-cluster="1"]');
    if (existingCluster) {
        return existingCluster;
    }
    const firstChild = headerRow.firstElementChild;
    if (!firstChild || firstChild === actionsHost) {
        const cluster = document.createElement('div');
        cluster.className = 'flex items-center gap-2 min-w-0';
        cluster.setAttribute('data-heartbeat-pin-left-cluster', '1');
        headerRow.insertBefore(cluster, actionsHost || null);
        return cluster;
    }
    if (firstChild.classList && firstChild.classList.contains('flex') && firstChild.classList.contains('items-center')) {
        firstChild.setAttribute('data-heartbeat-pin-left-cluster', '1');
        return firstChild;
    }
    const cluster = document.createElement('div');
    cluster.className = 'flex items-center gap-2 min-w-0';
    cluster.setAttribute('data-heartbeat-pin-left-cluster', '1');
    headerRow.insertBefore(cluster, firstChild);
    cluster.appendChild(firstChild);
    return cluster;
}

function syncMessageNode(messageNode, message, messageId) {
    if (!messageNode) {
        return;
    }
    const headerRow = messageNode.firstElementChild;
    if (!headerRow) {
        return;
    }
    const actionsHost = headerRow.lastElementChild;
    const leftCluster = ensureLeftCluster(headerRow, actionsHost);
    if (!leftCluster) {
        return;
    }
    let badgeHost = leftCluster.querySelector('[data-heartbeat-pin-badge-host="1"]');
    if (!badgeHost) {
        badgeHost = document.createElement('span');
        badgeHost.className = 'flex items-center';
        badgeHost.setAttribute('data-heartbeat-pin-badge-host', '1');
        leftCluster.appendChild(badgeHost);
    }
    badgeHost.innerHTML = buildBadgeHtml(message);
    if (!badgeHost.innerHTML) {
        badgeHost.remove();
    }
    if (!actionsHost || !actionsHost.classList) {
        return;
    }
    let actionHost = actionsHost.querySelector('[data-heartbeat-pin-action-host="1"]');
    if (!actionHost) {
        actionHost = document.createElement('span');
        actionHost.className = 'flex items-center';
        actionHost.setAttribute('data-heartbeat-pin-action-host', '1');
        actionsHost.insertBefore(actionHost, actionsHost.lastElementChild || null);
    }
    actionHost.innerHTML = buildActionHtml(messageId || message?.id, message);
    if (!actionHost.innerHTML) {
        actionHost.remove();
    }
}

function findMessageNode(messageId) {
    const normalizedMessageId = String(messageId || '').trim();
    if (!normalizedMessageId) {
        return null;
    }
    return Array.from(document.querySelectorAll('[data-msg-id]')).find((node) => node.dataset.msgId === normalizedMessageId) || null;
}

function flashMessageNode(messageNode) {
    if (!messageNode || !messageNode.classList) {
        return;
    }
    messageNode.classList.add('ring-2', 'ring-amber-400/60', 'ring-offset-2', 'ring-offset-[#18181b]');
    window.setTimeout(() => {
        messageNode.classList.remove('ring-2', 'ring-amber-400/60', 'ring-offset-2', 'ring-offset-[#18181b]');
    }, 2200);
}

async function requestPinFromMessage(messageId) {
    const agentId = String(window.activeAgentId || '').trim();
    const chatFile = normalizeChatFile(window.currentChat);
    const normalizedMessageId = String(messageId || '').trim();
    if (!agentId) {
        notify('Select an active agent before pinning for Heartbeat.', 'warning');
        return;
    }
    if (!normalizedMessageId) {
        notify('Missing message id for Heartbeat pin extraction.', 'error');
        return;
    }
    try {
        const payload = await extractHeartbeatPin({
            agentId,
            chatFile,
            messageId: normalizedMessageId,
        });
        if (payload.status === 'pin') {
            notify(payload.created ? 'Pinned for Heartbeat' : 'Message already maps to an existing Heartbeat pin', 'success');
            if (typeof window.pollHistory === 'function') {
                await window.pollHistory(true);
            }
            return;
        }
        notify(payload.reason || 'This message is not pinnable for Heartbeat.', 'info');
    } catch (error) {
        notify(`Heartbeat pin extraction failed: ${error.message}`, 'error');
    }
}

async function openHeartbeatPinManager(filter = null) {
    if (filter) {
        setManagerFilter(filter);
    } else {
        setManagerFilter(null);
    }
    if (window.settingsModal?.open) {
        await window.settingsModal.open();
    }
    if (window.settingsModal?.switchTab) {
        window.settingsModal.switchTab('customizations');
    }
    if (typeof window.switchCustomizationsTab === 'function') {
        await window.switchCustomizationsTab('heartbeat_pins');
    }
}

async function openHeartbeatPinManagerForMessage(messageId) {
    const normalizedMessageId = String(messageId || '').trim();
    const historyMessage = getHistoryMessageRecord(normalizedMessageId);
    await openHeartbeatPinManager({
        chatFile: normalizeChatFile(window.currentChat),
        messageId: normalizedMessageId,
        pinIds: getPinRefs(historyMessage),
    });
}

async function openHeartbeatPinSourceMessage(chatFile, messageId) {
    const normalizedChatFile = normalizeChatFile(chatFile);
    const normalizedMessageId = String(messageId || '').trim();
    if (!normalizedMessageId) {
        notify('This pin no longer has a source message reference.', 'warning');
        return;
    }
    if (normalizedChatFile !== normalizeChatFile(window.currentChat) && typeof window.switchChat === 'function') {
        await window.switchChat(normalizedChatFile);
    } else if (typeof window.pollHistory === 'function') {
        await window.pollHistory(true);
    }
    const messageNode = findMessageNode(normalizedMessageId);
    if (!messageNode) {
        notify(`Source message ${normalizedMessageId} is no longer present in ${normalizedChatFile}.`, 'warning');
        return;
    }
    messageNode.scrollIntoView({ behavior: 'smooth', block: 'center' });
    flashMessageNode(messageNode);
}

window.requestHeartbeatPinFromMessage = requestPinFromMessage;
window.openHeartbeatPinManagerForMessage = openHeartbeatPinManagerForMessage;
window.HeartbeatPinUI = {
    buildActionHtml,
    buildBadgeHtml,
    getManagerFilter,
    openHeartbeatPinManager,
    openHeartbeatPinSourceMessage,
    requestPinFromMessage,
    setManagerFilter,
    syncMessageNode,
};
