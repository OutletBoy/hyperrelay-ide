/**
 * Engine Dispatcher -- the one seam between the chat-send callers
 * (stream-controller.js, continue-reply.js) and the engine.
 *
 * oneengine-a: there is one engine. Every send -- whatever window.engineMode
 * or a stored setting from an older version says -- runs on the new engine
 * through RebuildStreamClient ('/api/engine-rebuild/chat'), stamped
 * engine_mode 'rebuild'. The old engine's client and its routes are gone
 * from the page; the server refuses them in plain words
 * (server/routes/one_engine.py). tests/test_oneengine_ui.js holds the guard.
 *
 * Any future chat caller MUST go through dispatchChatStream().
 * Guide: docs/Master-Project-Guide/rebuild/backend/chat-io.md (One engine)
 */

import { rebuildStreamClient } from './rebuild_stream_client.js';
import { stopController } from '../features/streaming/stop-controller.js';

const ONE_ENGINE = 'rebuild';

class EngineDispatcher {
    /**
     * Dispatch a user-initiated chat send on the new engine.
     * (message, attachments, options, callbacks), as RebuildStreamClient.sendMessage.
     *
     * @param {string} message
     * @param {Array}  attachments
     * @param {object} options   -- payload extras (agent_id, session_id, continue_of, etc.)
     * @param {object} callbacks -- the stream callbacks
     * @returns {Promise<void>}
     */
    async dispatchChatStream(message, attachments = [], options = {}, callbacks = {}) {
        stopController.clearStopped(options.chat);   // stopall-b: the person started a new answer
        const stampedOptions = { ...options, engine_mode: ONE_ENGINE };

        // C2 Slice E2b go-live: the backend owns approval per the session's
        // interaction mode (AXIS-2 via mode_state); no auto-approve stamp here.
        return rebuildStreamClient.sendMessage(message, attachments, stampedOptions, callbacks);
    }

    /** Abort the active stream. */
    abort() {
        try { rebuildStreamClient.abort(); } catch (_) { /* not active */ }
    }
}

export const engineDispatcher = new EngineDispatcher();

/** The plain words for a flow that still asked for the old engine (engine-mode.js sets them). */
export function oldEngineRemovedWords() {
    return (typeof window !== 'undefined' && window.OLD_ENGINE_REMOVED)
        || 'The old engine is removed; this chat runs on the new engine. Reload the page and send your message again.';
}

/** askNewEngine's words when the page's send is not there yet (the chat is still loading). */
export const CHAT_STILL_LOADING = 'Could not send: the chat is still loading. Reload the page.';

/**
 * Ask the new engine to answer *text* as the person's next message in this chat -- the twin of the
 * old flows that posted a follow-up to the legacy send routes (auto-pilot's "send the errors",
 * a terminal report, a tool result). It goes through the page's own send (sendMessageStreaming), so
 * the message shows, is saved, and is answered like one the person typed. A *cause* a Stop has moved
 * past is refused: nothing is sent. A Stop pressed while the answer runs also returns 'stopped', so the
 * caller never says "the AI is analyzing" over a stopped answer and gives its button back.
 * Returns 'sent', 'stopped' or 'unavailable' (the page's send is not there yet: CHAT_STILL_LOADING is shown).
 */
export async function askNewEngine(text, cause = null) {
    if (cause && stopController.refused(cause)) return 'stopped';
    const send = typeof window !== 'undefined' ? window.sendMessageStreaming : null;
    if (typeof send !== 'function') {
        if (typeof window !== 'undefined' && typeof window.showToast === 'function') {
            window.showToast(CHAT_STILL_LOADING, 'error');
        }
        return 'unavailable';
    }
    await send(text);
    if (cause && stopController.refused(cause)) return 'stopped';
    return 'sent';
}
