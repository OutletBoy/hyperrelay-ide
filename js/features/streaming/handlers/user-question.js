/**
 * Handles user_question events from the rebuild engine SSE stream.
 * Renders an inline question card and clears the sending state so the
 * user can interact with the card.
 */

import { renderQuestionCard } from '../../../components/question-card.js';
import { actions } from '../../../core/state.js';

/**
 * @param {import('../stream-state.js').StreamState} state
 * @param {object} event  - { session_id, questions }
 */
export function userQuestionHandler(state, event) {
    if (!state.contentDiv) return;

    renderQuestionCard(event, state.contentDiv);

    actions.setSending(false);
}
