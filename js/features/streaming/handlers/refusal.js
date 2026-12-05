/**
 * refusal.js -- onRefusal callback (opus55bridge-d, D5).
 *
 * The provider declined. Vendor rule: treat any partial output as incomplete
 * and discard it -- so the half answer of the refused step leaves the bubble,
 * and the plain-words card (js/components/refusal-card.js) takes its place.
 * Tool steps that FINISHED earlier in the same answer stay (their result
 * cards are the anchor): the server kept them too, so the post-stream
 * re-sync from the saved chat draws the same thing.
 *
 * No retry and no model switch happen here; the card's "Try another model"
 * is the person's own action.
 *
 * @param {import('../stream-state.js').StreamState} state
 * @param {object} event  model_refusal payload (message, area, explanation, ...)
 */
export function refusalHandler(state, event) {
    if (!state.typingIndicatorDismissed && window.ScrollManager) {
        window.ScrollManager.hideTypingIndicator();
        state.typingIndicatorDismissed = true;
    }
    // Stop the live renderer WITHOUT finalize: finalize would flush the
    // buffered half answer back into the bubble.
    if (state.streamRenderer) {
        state.streamRenderer.destroy();
        state.streamRenderer = null;
    }
    // Nothing of the refused step may be re-drawn by the finish handler.
    state.fullText = '';
    state.rawFullText = '';

    const host = state.contentDiv;
    if (!host) return;
    const cards = host.querySelectorAll('.trc-card');
    const anchor = cards.length ? cards[cards.length - 1] : null;
    let node = anchor ? anchor.nextSibling : host.firstChild;
    while (node) {
        const next = node.nextSibling;
        host.removeChild(node);
        node = next;
    }
    if (window.RefusalCard) {
        window.RefusalCard.mount(host, event);
    }
    if (window.ScrollManager) window.ScrollManager.onContentAdded();
}
