/**
 * HyperRelay API Service
 * Centralizes all HTTP communication with the Python server.
 */

import { unwrapChatEnvelope } from './chat-envelope-client.js';
import { stopController } from '../features/streaming/stop-controller.js';

const API_BASE = '/api';

/** A send a Stop ended: an AbortError (stopController.isStop), saved when the server already had it. */
function stoppedSend(saved) {
    return Object.assign(new Error('The send was stopped.'), { name: 'AbortError', stopped: true, saved });
}

export const API = {
    // === CHAT & MESSAGING ===

    async getChatHistory(chatName, retries = 3, options = {}) {
        const { failSilently = true } = options || {};
        let lastError = null;
        for (let i = 0; i < retries; i++) {
            try {
                const response = await fetch(`${API_BASE}/history?chat=${encodeURIComponent(chatName)}&_t=${Date.now()}`, {
                    headers: { 'Cache-Control': 'no-cache, no-store, must-revalidate', 'Pragma': 'no-cache' }
                });

                if (!response.ok) {
                    // Start 500 errors or others
                    lastError = new Error(`Failed to fetch history: ${response.status}`);
                    if (i === retries - 1) {
                        if (!failSilently) throw lastError;
                        return [];
                    }
                    await new Promise(r => setTimeout(r, 200 * (i + 1)));
                    continue;
                }

                const text = await response.text();
                try {
                    const { chat_uuid, messages } = unwrapChatEnvelope(JSON.parse(text));
                    // Every current getChatHistory consumer fetches the ACTIVE chat
                    // (history-poller.js:178 + :733) -- the uuid IS the active chat's
                    // identity. Revisit this side effect if a non-active-chat consumer
                    // ever appears.
                    window.currentChatUuid = chat_uuid;
                    return messages;
                } catch (e) {
                    console.warn(`[API] Malformed JSON in getChatHistory (attempt ${i + 1}/${retries}):`, e);
                    lastError = e;
                    if (i === retries - 1) {
                        if (!failSilently) throw e;
                        return []; // Return empty array on final failure to prevent crash
                    }
                    await new Promise(r => setTimeout(r, 200 * (i + 1)));
                    continue;
                }
            } catch (err) {
                console.warn(`[API] Network error in getChatHistory (attempt ${i + 1}/${retries}):`, err);
                lastError = err;
                if (i === retries - 1) {
                    if (!failSilently) throw err;
                    return []; // Fail safe
                }
                await new Promise(r => setTimeout(r, 200 * (i + 1)));
            }
        }

        if (!failSilently && lastError) throw lastError;
        return [];
    },

    async listChats() {
        const response = await fetch(`${API_BASE}/chats`);
        if (!response.ok) throw new Error('Failed to fetch chats');
        return response.json();
    },

    async createChat(name) {
        const response = await fetch(`${API_BASE}/chats`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ name })
        });
        if (!response.ok) {
            const err = await response.json();
            throw new Error(err.error || 'Failed to create chat');
        }
        return response.json();
    },

    /**
     * Save the person's message: the first step of a send that then asks the AI, so it goes through
     * the Stop door (stopall-e fix round 1). *cause*: the click's stamp (default: stamped now). A Stop
     * rejects it with a Stop error (stopController.isStop): `saved` true when the server had already
     * answered (the words are saved), false when it may not have them.
     */
    async sendMessage(payload, signal = null, cause = stopController.stampClick(payload && payload.chat)) {
        // payload: { message, target, chat, attachments }
        const settled = stopController.stopSettled();   // fix2: the server hears a Stop before this send
        if (settled) await settled;
        // fix2: a Stop during the save names this send, so the server ends its hold (or refuses it).
        const actionId = payload && payload.action_id ? String(payload.action_id) : '';
        const response = await stopController.aiFetch(`${API_BASE}/send`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
            signal: signal || undefined
        }, actionId ? { cause, ids: { action_id: actionId }, turn: true } : { cause });
        if (stopController.isStop(response)) throw stoppedSend(false);
        if (!response.ok) {
            let body = {};
            try { body = await response.json(); } catch (e) { body = {}; }
            if (body.error === 'send_stopped') throw stoppedSend(false);   // the server heard the Stop first
            const err = new Error(body.error || body.message || 'Failed to send message');
            err.status = response.status;
            err.body = body;
            if (response.status === 409 || body.error === 'turn_in_flight') {
                err.turnInFlight = true;
            }
            throw err;
        }
        const saved = await response.json();
        if (stopController.refused(cause)) throw stoppedSend(true);   // Stop pressed while the answer was read
        return saved;
    },

    // === FILES & PROJECT ===

    async listFiles() {
        const response = await fetch(`${API_BASE}/files/list`);
        if (!response.ok) throw new Error('Failed to list files');
        return response.json();
    },

    async readFile(path) {
        const response = await fetch(`${API_BASE}/files/read?path=${encodeURIComponent(path)}`);
        if (!response.ok) throw new Error('Failed to read file');
        return response.json();
    },

    // Stamped with this page's project root, like every page write (phonefolder):
    // a page opened under another project is refused, never written into this one.
    async writeFile(path, content, messageId = null) {
        const response = await (window.hrProjectFetch || fetch)(`${API_BASE}/files/write`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ filename: path, content, message_id: messageId })
        });
        if (!response.ok) {
            const err = await response.json();
            throw new Error(err.error || 'Failed to write file');
        }
        return response.json();
    },

    // === AGENTS & CONFIG ===

    async getConfig() {
        const response = await fetch(`${API_BASE}/config`);
        if (!response.ok) throw new Error('Failed to fetch config');
        return response.json();
    },

    async getAgents() {
        const response = await fetch(`${API_BASE}/agents`);
        if (!response.ok) throw new Error('Failed to fetch agents');
        return response.json();
    },

    async getRoles() {
        const response = await fetch(`${API_BASE}/roles`);
        if (!response.ok) throw new Error('Failed to fetch roles');
        return response.json();
    }
};
