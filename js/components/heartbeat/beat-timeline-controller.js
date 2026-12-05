import { buildHeartbeatBeatMarkerId, buildHeartbeatBeatMarkerNode } from './beat-marker-renderer.js';

function getHeartbeatBeatTimelineContainer() {
    const chatHistory = document.getElementById('chat-history');
    if (!chatHistory) {
        return null;
    }
    let container = document.getElementById('heartbeat-beat-timeline');
    if (!container) {
        container = document.createElement('div');
        container.id = 'heartbeat-beat-timeline';
        container.className = 'space-y-2 my-3';
        chatHistory.appendChild(container);
    }
    return container;
}

function upsertHeartbeatBeatMarker(payload = {}) {
    if (String(payload.heartbeat_timeline_visibility || '').trim() !== 'marker') {
        return null;
    }
    const container = getHeartbeatBeatTimelineContainer();
    if (!container) {
        return null;
    }
    const markerId = buildHeartbeatBeatMarkerId(payload);
    const nextNode = buildHeartbeatBeatMarkerNode(payload);
    const existing = document.getElementById(markerId);
    if (existing && existing.parentElement === container) {
        existing.replaceWith(nextNode);
    } else {
        container.appendChild(nextNode);
    }
    // A beat arriving follows a person at the bottom and never pulls a
    // reader down (chatscroll).
    if (window.ScrollManager && typeof window.ScrollManager.onContentAdded === 'function') {
        window.ScrollManager.onContentAdded();
    } else {
        const chatHistory = document.getElementById('chat-history');
        if (chatHistory) {
            chatHistory.scrollTop = chatHistory.scrollHeight;
        }
    }
    return nextNode;
}

function syncHeartbeatBeatTimeline(beats = []) {
    const normalized = Array.isArray(beats) ? beats.slice().reverse() : [];
    normalized.forEach((beat) => {
        upsertHeartbeatBeatMarker({
            ...beat,
            stream_source: 'heartbeat',
            heartbeat_chat_file: beat.heartbeat_chat_file || beat.chat_file || '',
            heartbeat_beat_id: beat.heartbeat_beat_id || beat.beat_id || '',
            heartbeat_beat_number: beat.heartbeat_beat_number || beat.beat_number || 0,
            heartbeat_timeline_visibility: 'marker',
        });
    });
}

export {
    syncHeartbeatBeatTimeline,
    upsertHeartbeatBeatMarker,
};
