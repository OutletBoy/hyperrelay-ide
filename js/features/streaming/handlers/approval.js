import { actions } from '../../../core/state.js';
import { renderApprovalCard } from '../../../components/rebuild-approval-card.js';
import '../../../components/plan-approval-card.js';   // toolsfirst S5: the plan card
import '../../../components/approval-card-shell.js';  // S5 fix-1: a shell card's lines

/**
 * Handles `approval_request` events from the Rebuild streaming agent (C2 / A2b).
 *
 * Thin by design: AXIS-1 availability and AXIS-2 approval posture are decided on
 * the BACKEND (mode_policy + permission_engine). The frontend's only job is to
 * render the card the backend asked for and let the user resolve it. (The prior
 * version gated auto/semi-auto approval in JS; C2 removed that -- the gating now
 * lives server-side, so this handler no longer inspects the mode.)
 *
 * @param {import('../stream-state.js').StreamState} state
 * @param {object} event -- { session_id, tool_use_id, tool_name, input }
 */
export function approvalHandler(state, event) {
    renderApprovalCard(event, state.contentDiv);
    // The user must click a button; clear the sending lock so the card is usable.
    actions.setSending(false);
}
