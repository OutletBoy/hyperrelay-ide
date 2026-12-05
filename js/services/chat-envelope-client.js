// js/services/chat-envelope-client.js
// Track-3 S1b: frontend mirror of server/core/chat_envelope.py.
// Every chat-history payload crosses EXACTLY ONE unwrap boundary before any
// consumer sees it; consumers are bare-fed arrays, always. The uuid is
// read-only client state (F6b: the server owns identity; the client NEVER
// sends it back). All four fetch boundaries import this function -- single
// source of truth, zero copies (v2.1: every boundary file is an ES module).
export function unwrapChatEnvelope(payload) {
    const wrapped = !!payload && !Array.isArray(payload) && Array.isArray(payload.messages);
    if (wrapped) {
        return { chat_uuid: payload.chat_uuid || null, messages: payload.messages };
    }
    return { chat_uuid: null, messages: Array.isArray(payload) ? payload : [] };
}
