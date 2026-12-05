import { StreamState } from '../stream-state.js';

/**
 * heartbeatHandler -- connection keep-alive signal.
 * Intentionally a no-op; heartbeats must not trigger DOM updates.
 * @param {StreamState} state
 */
export function heartbeatHandler(state) {
    // Phase 8.2: Ignore heartbeats to prevent UI flicker
    // Connection is alive.
}
