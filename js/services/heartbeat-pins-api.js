import { unwrapChatEnvelope } from './chat-envelope-client.js';

function parseJsonPayload(rawText) {
    if (!rawText) {
        return {};
    }
    try {
        return JSON.parse(rawText);
    } catch (_) {
        return { ok: false, error: rawText, message: rawText };
    }
}

async function requestJson(url, options) {
    const response = await fetch(url, options);
    const payload = parseJsonPayload(await response.text());
    return { response, payload };
}

function normalizeChatFile(chatFile) {
    return String(chatFile || 'default.json').trim() || 'default.json';
}

function getHeartbeatPinSourceKey(chatFile, messageId) {
    return `${normalizeChatFile(chatFile)}::${String(messageId || '').trim()}`;
}

async function listHeartbeatPins({ chatFile, includeArchived = false } = {}) {
    const activeChatFile = normalizeChatFile(chatFile);
    const url = `/api/heartbeat/pins?chat_file=${encodeURIComponent(activeChatFile)}&include_archived=${includeArchived ? '1' : '0'}`;
    const { response, payload } = await requestJson(url);
    if (!response.ok || payload.ok === false) {
        throw new Error(payload.message || payload.error || 'Failed to load Heartbeat pins');
    }
    return payload;
}

async function extractHeartbeatPin({ agentId, chatFile, messageId }) {
    const { response, payload } = await requestJson('/api/heartbeat/pins/extract', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
            agent_id: String(agentId || '').trim(),
            chat_file: normalizeChatFile(chatFile),
            message_id: String(messageId || '').trim(),
        }),
    });
    if (!response.ok || payload.ok === false) {
        throw new Error(payload.message || payload.error || 'Failed to extract Heartbeat pin');
    }
    return payload;
}

async function updateHeartbeatPin({ pinId, label, instructionText, enabled, scope }) {
    const requestBody = { pin_id: String(pinId || '').trim() };
    if (label !== undefined) requestBody.label = label;
    if (instructionText !== undefined) requestBody.instruction_text = instructionText;
    if (enabled !== undefined) requestBody.enabled = enabled;
    if (scope !== undefined) requestBody.scope = scope;
    const { response, payload } = await requestJson('/api/heartbeat/pins/update', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(requestBody),
    });
    if (!response.ok || payload.ok === false) {
        throw new Error(payload.message || payload.error || 'Failed to update Heartbeat pin');
    }
    return payload;
}

async function archiveHeartbeatPin(pinId) {
    const { response, payload } = await requestJson('/api/heartbeat/pins/archive', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ pin_id: String(pinId || '').trim() }),
    });
    if (!response.ok || payload.ok === false) {
        throw new Error(payload.message || payload.error || 'Failed to archive Heartbeat pin');
    }
    return payload;
}

function sortPinsForDisplay(pins = []) {
    return [...pins].sort((left, right) => {
        const archivedDelta = Number(Boolean(left?.archived_at)) - Number(Boolean(right?.archived_at));
        if (archivedDelta !== 0) return archivedDelta;
        const updatedLeft = String(left?.updated_at || left?.created_at || '');
        const updatedRight = String(right?.updated_at || right?.created_at || '');
        return updatedRight.localeCompare(updatedLeft);
    });
}

async function buildHeartbeatPinSourceIndex(pins = []) {
    const groupedMessageIds = new Map();
    pins.forEach((pin) => {
        const chatFile = normalizeChatFile(pin?.source_chat_file);
        const messageId = String(pin?.source_message_id || '').trim();
        if (!messageId) {
            return;
        }
        if (!groupedMessageIds.has(chatFile)) {
            groupedMessageIds.set(chatFile, new Set());
        }
        groupedMessageIds.get(chatFile).add(messageId);
    });

    const sourceIndex = {};
    await Promise.all([...groupedMessageIds.entries()].map(async ([chatFile, messageIds]) => {
        let history = [];
        let error = '';
        try {
            const response = await fetch(`/api/history?chat=${encodeURIComponent(chatFile)}`);
            if (!response.ok) {
                throw new Error(`Failed to load ${chatFile} (${response.status})`);
            }
            const payload = await response.json();
            history = unwrapChatEnvelope(payload).messages;
        } catch (err) {
            error = err?.message || 'Unknown history lookup error';
        }
        const availableIds = new Set(
            history
                .map((message) => String(message?.id || '').trim())
                .filter(Boolean)
        );
        messageIds.forEach((messageId) => {
            const key = getHeartbeatPinSourceKey(chatFile, messageId);
            sourceIndex[key] = {
                chat_file: chatFile,
                message_id: messageId,
                exists: !error && availableIds.has(messageId),
                error,
            };
        });
    }));
    return sourceIndex;
}

export {
    archiveHeartbeatPin,
    buildHeartbeatPinSourceIndex,
    extractHeartbeatPin,
    getHeartbeatPinSourceKey,
    listHeartbeatPins,
    sortPinsForDisplay,
    updateHeartbeatPin,
};
