/**
 * approval-card-shell.js -- the lines a shell call's approval card shows above its
 * command (moved out of rebuild-approval-card.js in toolsfirst S5 fix-1, which keeps
 * that file under the 700-line limit).
 *
 *   "The model says: <label>"   (liveout-a A5) the model's own one-line account of the
 *                               command, beside the whole command, never instead of it
 *   background note             (toolsfirst S5) a call whose input asks for
 *                               run_in_background === true says it keeps running after
 *                               it starts -- a Yes is not a one-shot command
 *
 * Also holds the command card's clock while the person decides (resumed on a Yes in
 * rebuild-approval-card.js). Every line is textContent DOM: the label and the command
 * are model-written. A tool that is not a shell tool (ToolCardTitle.isLabelledTool, the
 * one list of shell tools), a non-boolean run_in_background, or ToolCardTitle absent:
 * no line, and the card is as before.
 *
 * Reached through window.ApprovalCardShell (handlers/approval.js loads this module), so
 * rebuild-approval-card.js stays import-free for the node tests that eval it.
 * Guide: docs/Master-Project-Guide/rebuild/backend/plan-exit.md.
 */

const BACKGROUND_NOTE = 'This command keeps running in the background after it starts.';

function _backgroundNote(toolName, input, doc) {
    const tct = window.ToolCardTitle;
    if (!doc || !tct || typeof tct.isLabelledTool !== 'function' || !tct.isLabelledTool(toolName)) return null;
    if (!input || typeof input !== 'object' || input.run_in_background !== true) return null;
    const el = doc.createElement('div');
    el.className = 'rac-bg-note';
    el.setAttribute('data-testid', 'rac-bg-note');
    el.textContent = BACKGROUND_NOTE;
    return el;
}

/**
 * Put the shell lines directly above *payloadEl* (the card's whole command), in reading
 * order: the model's label, then the background note.
 */
function decorate(payloadEl, toolName, input, toolUseId, doc) {
    if (!payloadEl) return;
    doc = doc || document;
    const tct = window.ToolCardTitle;
    const says = tct?.renderModelSaysEl?.(toolName, input, doc);
    if (says) payloadEl.insertAdjacentElement('beforebegin', says);
    const note = _backgroundNote(toolName, input, doc);
    if (note) payloadEl.insertAdjacentElement('beforebegin', note);
    tct?.holdForApproval?.(doc, toolUseId);
}

const ApprovalCardShell = { decorate, BACKGROUND_NOTE };
if (typeof window !== 'undefined') window.ApprovalCardShell = ApprovalCardShell;

export { ApprovalCardShell };
