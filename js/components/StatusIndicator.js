/**
 * StatusIndicator Module
 * Vanilla JS Module pattern for managing connection status UI
 * 
 * Usage:
 *   import StatusIndicator from './js/components/StatusIndicator.js';
 *   const status = StatusIndicator.init('connection-status');
 *   status.setConnected();
 *   status.setDisconnected('Connection lost');
 */

const StatusIndicator = (function() {
    'use strict';

    // Private state
    let _element = null;
    let _state = 'disconnected';
    let _thinkingAgent = null; // agent display name string, or null when not thinking

     const BASE_CLASS_NAME = 'flex items-center';

    // CSS class configurations
    const STYLES = {
        connected: {
            className: 'bg-green-500/10 text-green-400 px-2 py-1 rounded border border-green-500/20',
            text: 'Connected'
        },
        disconnected: {
            className: 'bg-red-500/10 text-red-400 px-2 py-1 rounded border border-red-500/20',
            textPrefix: 'Disconnected'
        },
        connecting: {
            className: 'bg-yellow-500/10 text-yellow-400 px-2 py-1 rounded border border-yellow-500/20',
            text: 'Connecting...'
        },
        reconnecting: {
            className: 'bg-amber-500/10 text-amber-400 px-2 py-1 rounded border border-amber-500/20 animate-pulse',
            textPrefix: 'Reconnecting'
        },
        thinking: {
            // Sprint 12.7 dead-code sweep 2026-05-22: prior 'windsurf' /
            // 'antigravity' per-agent style keys retired -- those values
            // are no longer possible as agentName inputs (dropdown
            // sentinel + real-agent-ids only).  Single default style
            // covers all real-agent thinking states.  setThinking()
            // falls back to this key unconditionally now.
            default: {
                className: 'bg-blue-500/10 text-blue-400 px-2 py-1 rounded border border-blue-500/20 animate-pulse'
            }
        }
    };

    /**
     * Initialize the StatusIndicator with a DOM element
     * @param {string} elementId - The ID of the status element
     * @returns {Object} - The public API
     */
    function init(elementId) {
        _element = document.getElementById(elementId);
        if (!_element) {
            console.error(`StatusIndicator: Element with ID "${elementId}" not found.`);
            return null;
        }
        return publicAPI;
    }

     function renderWithIcon(iconClassName, text) {
         if (!_element) return;
         _element.innerHTML = '';
         const icon = document.createElement('i');
         icon.className = `${iconClassName} mr-1`;
         _element.appendChild(icon);
         _element.appendChild(document.createTextNode(text));
     }

    /**
     * Set status to connected
     */
    function setConnected() {
        if (!_element) return;
        _state = 'connected';
        _element.className = `${BASE_CLASS_NAME} ${STYLES.connected.className}`;
        renderWithIcon('ri-checkbox-circle-line', STYLES.connected.text);
    }

    /**
     * Set status to disconnected with optional error message
     * @param {string} [errorMessage] - Optional error message to display
     */
    function setDisconnected(errorMessage) {
        if (!_element) return;
        _state = 'disconnected';
        _element.className = `${BASE_CLASS_NAME} ${STYLES.disconnected.className}`;
        const text = errorMessage
            ? `${STYLES.disconnected.textPrefix}: ${errorMessage}`
            : STYLES.disconnected.textPrefix;
        renderWithIcon('ri-error-warning-line', text);
    }

    /**
     * Set status to connecting (intermediate state)
     */
    function setConnecting() {
        if (!_element) return;
        _state = 'connecting';
        _element.className = `${BASE_CLASS_NAME} ${STYLES.connecting.className}`;
        renderWithIcon('ri-loader-4-line', STYLES.connecting.text);
    }

    /**
     * Set status to reconnecting with attempt counter (Phase 27)
     * @param {number} attempt - Current retry attempt number
     * @param {number} maxAttempts - Maximum retry attempts
     */
    function setReconnecting(attempt, maxAttempts) {
        if (!_element) return;
        _state = 'reconnecting';
        _element.className = `${BASE_CLASS_NAME} ${STYLES.reconnecting.className}`;
        const text = maxAttempts
            ? `${STYLES.reconnecting.textPrefix} (${attempt}/${maxAttempts})\u2026`
            : `${STYLES.reconnecting.textPrefix}\u2026`;
        renderWithIcon('ri-loader-4-line', text);
    }

    /**
     * Get current connection state
     * @returns {string} - Current state: 'connected', 'disconnected', 'connecting', or 'reconnecting'
     */
    function getState() {
        return _state;
    }

    /**
     * Check if currently connected
     * @returns {boolean}
     */
    function isConnected() {
        return _state === 'connected';
    }

    /**
     * Set status to thinking (agent is processing)
     * @param {string} agentName - The display name of the agent
     */
    function setThinking(agentName) {
        if (!_element) return;
        _thinkingAgent = agentName;
        _state = 'thinking';

        // Sprint 12.7 dead-code sweep 2026-05-22: per-agent style lookup
        // retired; single 'default' style covers all real-agent thinking
        // states (the prior windsurf/antigravity keys are no longer
        // reachable as agentName inputs).
        const style = STYLES.thinking.default;

        _element.className = `${BASE_CLASS_NAME} ${style.className}`;
        _element.innerHTML = `<i class="fa-solid fa-circle-notch fa-spin mr-2"></i>${agentName} is thinking...`;
    }

    /**
     * Clear thinking state and return to connected
     */
    function clearThinking() {
        _thinkingAgent = null;
        setConnected();
    }

    /**
     * Check if an agent is currently thinking
     * @returns {boolean}
     */
    function isThinking() {
        return _state === 'thinking';
    }

    /**
     * Get the name of the currently thinking agent
     * @returns {string|null}
     */
    function getThinkingAgent() {
        return _thinkingAgent;
    }

    // Public API
    const publicAPI = {
        init,
        setConnected,
        setDisconnected,
        setConnecting,
        setReconnecting,
        setThinking,
        clearThinking,
        getState,
        isConnected,
        isThinking,
        getThinkingAgent
    };

    return publicAPI;
})();

// Export for ES6 module usage
if (typeof module !== 'undefined' && module.exports) {
    module.exports = StatusIndicator;
}

if (typeof window !== 'undefined') {
    window.StatusIndicator = StatusIndicator;
}
