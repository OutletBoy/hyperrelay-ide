/**
 * StreamState -- per-stream context carrier for sendMessageStreaming callbacks.
 *
 * One StreamState instance is created when a streaming session begins and
 * passed into every callback registered with engineDispatcher.dispatchChatStream.
 * It groups the mutable closure variables that the 23 callback bodies share so
 * they can be extracted into separate handler modules without losing access to
 * shared state.
 *
 * This class is a data carrier only.  It has no methods beyond the constructor
 * and performs no DOM operations, no async work, and no validation.  Mutation
 * is the responsibility of the callback handlers that hold a reference to the
 * instance.
 */

export class StreamState {
    /**
     * @param {object} init
     * @param {string|null}  init.activeBubbleId           - DOM id of the current streaming bubble.
     * @param {Element|null} init.contentDiv               - The .stream-content element inside activeBubbleId.
     * @param {string|null}  init.currentSessionId         - Session id received from onSessionStart (null until then).
     * @param {string}       init.activeAgentName          - Display name of the currently active agent.
     * @param {string}       init.activeAgentId            - Slug/id of the currently active agent.
     * @param {Array}        init.bubbles                  - Array of {bubbleId, agentId, agentName} tracking multi-bubble sessions.
     * @param {string}       init.fullText                 - Accumulated visible text for fallback rendering on onDone.
     * @param {string}       init.rawFullText              - Text with control tags preserved for relay detection.
     * @param {Element|null} init.currentThoughtDiv        - The .thought-body element when a thought bubble is open; null otherwise.
     * @param {object}       init.activeTools              - Map of callId -> {card, argsEl, statusEl, hasStreamed, rebuild?}.
     * @param {boolean}      init.typingIndicatorDismissed - One-shot flag: true after ScrollManager.hideTypingIndicator() fires.
     * @param {object|null}  init.streamRenderer           - The StreamingMarkdownRenderer instance; null until first text arrives.
     * @param {boolean}      init.agenticStopRequested     - True when user has requested an agentic stop during the stream.
     * @param {object|null}  init.statusIndicator          - StatusIndicator UI instance; null if not available.
     */
    constructor(init) {
        /** @type {string|null} */
        this.activeBubbleId = init.activeBubbleId;

        /** @type {Element|null} */
        this.contentDiv = init.contentDiv;

        /** @type {string|null} */
        this.currentSessionId = init.currentSessionId;

        /** @type {string} */
        this.activeAgentName = init.activeAgentName;

        /** @type {string} */
        this.activeAgentId = init.activeAgentId;

        /**
         * Each entry: { bubbleId: string, agentId: string, agentName: string }
         * @type {Array<{bubbleId: string, agentId: string, agentName: string}>}
         */
        this.bubbles = init.bubbles;

        /** @type {string} */
        this.fullText = init.fullText;

        /** @type {string} */
        this.rawFullText = init.rawFullText;

        /** @type {Element|null} */
        this.currentThoughtDiv = init.currentThoughtDiv;

        /**
         * Sprint 12.7 HOTFIX-thinking-markdown: per-thought-bubble Markdown
         * renderer instance.  Mirrors streamRenderer but scoped to the
         * currently-open thought bubble's .thought-body div.  thoughtStart
         * creates it; thoughtUpdate calls appendDelta; thoughtEnd finalizes
         * + destroys.  Null when no thought bubble is active.
         * @type {object|null}
         */
        this.currentThoughtRenderer = init.currentThoughtRenderer || null;

        /**
         * Keyed by callId (string).
         * Each value: { card: Element, argsEl: Element|null, statusEl: Element|null,
         *               hasStreamed: boolean, rebuild?: boolean }
         * @type {object}
         */
        this.activeTools = init.activeTools;

        /** @type {boolean} */
        this.typingIndicatorDismissed = init.typingIndicatorDismissed;

        /** @type {object|null} */
        this.streamRenderer = init.streamRenderer;

        /** @type {boolean} */
        this.agenticStopRequested = init.agenticStopRequested;

        /** @type {object|null} */
        this.statusIndicator = init.statusIndicator;

        /**
         * keypool-c2a: where the current model call began (handlers/key-pool.js
         * checkpoint): { host, nodes, fullText, rawFullText }. A dropped attempt
         * rolls the reply back to it. Null until the stream's first checkpoint.
         * @type {object|null}
         */
        this.keyPoolCheckpoint = init.keyPoolCheckpoint || null;

        /**
         * keypool-c2a: the live "Waiting for a key" line and its countdown
         * timer ({ el, count, deadline, timer }); null when no key is awaited.
         * @type {object|null}
         */
        this.keyPoolWaiting = init.keyPoolWaiting || null;
    }
}
