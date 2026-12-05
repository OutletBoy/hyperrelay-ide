/**
 * continue-reply.js -- keypool-c2b. Continue on the keys-paused card: carry a
 * paused reply on in the SAME message, with no new user message.
 *
 * Plan: docs/PLANS/ide-seats-in-the-loop/2026-10-28-keypool-c2b-continue-on-the-card.md
 * Guide: docs/Master-Project-Guide/rebuild/frontend/key-pool-card.md
 *
 * WHEN THE BUTTON SHOWS AND WORKS. The card (js/components/key-pool-card.js)
 * draws Continue hidden and disabled; refresh() decides. It shows only on the
 * chat's last message (no `.chat-message` after the card's own), and it is
 * enabled only when the card knows its entry id (from the saved entry, or live
 * from turn_saved), nothing is sending in this page, and no refusal said this
 * reply cannot go on. refresh() runs whenever #chat-history gains or loses a
 * message (a send, another device's message, a history redraw), on turn_saved
 * and when a send starts or ends.
 *
 * WHAT IS SENT. The existing stream request through
 * engineDispatcher.dispatchChatStream: an empty message, `continue_of` (the
 * entry id), `continue_key` when a key was chosen, the agent that wrote the
 * reply (never the composer's), and `model` only when the live card recorded
 * the model the paused send used (from history none is sent and the per-chat
 * override is not read, so the server uses the agent's own model).
 *
 * WHAT IS DRAWN. Nothing changes until the stream begins (the first event of
 * any kind). Then the card leaves and the new text streams after the reply's
 * existing parts, in a block of its own at the card's place
 * (div[data-kpc-continued]): every handler that clears "the reply" (the
 * provider declined, an attempt was dropped) clears only the new part, and the
 * error card lands after it. A refusal (an HTTP answer, the error
 * carries `status`) never began: the card stays and shows the server's
 * sentence; the button re-enables where a retry can work. Any other error
 * draws the error card (no Retry: a retry would not be a Continue) in place of
 * the card; the end redraw brings the card back only if the saved entry still
 * ends on one (the page never puts a card back on its own).
 *
 * THE END. Every end that is not a refusal redraws the chat from the saved
 * entry through the history poller (never a full_content swap, which may hold
 * only the new parts), so a card shows only when the saved entry still ends on
 * one. While the server still holds the reply (the saved entry carries
 * `paused_card`: the claim is not settled, e.g. after a dropped connection)
 * the bubble keeps what it shows and the poller is held for this chat; the
 * entry is read again every SETTLE_MS until it settles (SETTLE_TRIES at most),
 * then the chat is redrawn.
 */

import { state, actions } from '../../core/state.js';
import { API } from '../../services/api.js';
import { engineDispatcher } from '../../services/engine_dispatcher.js';
import { StreamState } from './stream-state.js';
import { keyPoolHandlers } from './handlers/key-pool.js';
import { refusalHandler } from './handlers/refusal.js';
import { pollHistory, resetLastHistoryFingerprint } from '../history-poller.js';

const CARD = '[data-key-pool-card]';
const GENERIC_REFUSAL = 'This reply could not be continued just now. Press Continue to try again, ' +
    'or send your message again.';
/**
 * The refusals a retry can get past: the chat is answering or another Continue
 * runs ("busy", "answering"), the chosen key left the pool (the first one back
 * is offered instead). Every other NAMED reason is final for this reply; an answer with no reason (a server fault,
 * a malformed request) may be retried. tests/test_keypool_chat_ui.py checks
 * each name against the server's.
 * A new server refusal: decide here whether it can be retried (the list is
 * closed: a reason not named here is final on the card).
 */
export const RETRY_REASONS = Object.freeze(['busy', 'answering', 'key_removed']);
export const SETTLE_TRIES = 15;
export const SETTLE_MS = 2000;

let callbacksFor = null;   // the send path's callback surface (stream-controller.js)
let running = null;        // the Continue in flight
let watched = null;        // the #chat-history being observed
let queued = false;

function isElement(n) { return !!n && n.nodeType === 1; }

function messageOf(card) { return card.closest('.chat-message'); }

/** The card is on the chat's last message: no message after its own. */
function onLastMessage(card) {
    const msg = messageOf(card);
    if (!msg) return false;
    for (let n = msg.nextSibling; n; n = n.nextSibling) {
        if (isElement(n) && n.matches('.chat-message')) return false;
    }
    return true;
}

function busy() {
    return !!running || !!state.isSending || !!state.isStreaming || !!window._hyperRelayActiveStreamState
        || (!!state.continueHold && state.continueHold === state.currentChat);
}

function parts(card) {
    return {
        actions: card.querySelector('[data-kpc-actions]'),
        button: card.querySelector('[data-kpc-continue]'),
        choice: card.querySelector('[data-kpc-key-choice]'),
        status: card.querySelector('[data-kpc-status]'),
        hint: card.querySelector('.kpc-hint'),
    };
}

function hints() {
    const h = window.KeyPoolCard && window.KeyPoolCard.hints;
    return h || { plain: '', continuable: '' };
}

function refreshCard(card) {
    const p = parts(card);
    if (!p.button || !p.actions) return;           // a reply that left the chat has no Continue
    const last = onLastMessage(card);
    p.actions.hidden = !last;
    const h = hints();
    if (p.hint && h.plain) p.hint.textContent = last ? h.continuable : h.plain;
    const can = last && !!card.getAttribute('data-entry-id') && !card.hasAttribute('data-kpc-final') && !busy();
    p.button.disabled = !can;
    if (p.choice) p.choice.disabled = !can;
}

/** Re-decide every card's Continue (cheap: one pass over the cards on the page). */
export function refreshContinueCards() {
    watch();
    document.querySelectorAll(CARD).forEach(refreshCard);
}

function schedule() {
    if (queued) return;
    queued = true;
    Promise.resolve().then(() => { queued = false; refreshContinueCards(); });
}

/** A message added to or removed from #chat-history (childList only, no subtree). */
function watch() {
    const chat = document.getElementById('chat-history');
    if (!chat || chat === watched || typeof MutationObserver !== 'function') return;
    watched = chat;
    new MutationObserver(schedule).observe(chat, { childList: true });
}

function say(p, words) { if (p.status) p.status.textContent = words; }

function composerAgent() {
    const sel = document.getElementById('target-selector');
    return sel && sel.value ? sel.value : '';
}

function refusalWords(err) {
    const m = err && err.body && typeof err.body.message === 'string' ? err.body.message.trim() : '';
    return m || GENERIC_REFUSAL;
}

/** A refused Continue: the server's sentence on the card; the button as the reason allows. */
function showRefusal(card, err) {
    const p = parts(card);
    if (p.button) p.button.textContent = 'Continue';
    say(p, refusalWords(err));
    if (err.status === 404) {                        // the reply left the chat: no button
        if (p.actions) p.actions.remove();
        if (p.hint && hints().plain) p.hint.textContent = hints().plain;
        return;
    }
    const retry = !err.reason || RETRY_REASONS.includes(err.reason);
    if (!retry) card.setAttribute('data-kpc-final', '');
    if (err.reason === 'key_removed' && p.choice && p.choice.value) {
        const chosen = p.choice.value;
        p.choice.querySelectorAll('option').forEach((o) => { if (o.getAttribute('value') === chosen) o.remove(); });
        p.choice.value = '';                        // "First key back", as the server's sentence offers
    }
    refreshCard(card);
}

function stopRenderer(st) {
    if (!st.streamRenderer) return;
    st.streamRenderer.finalize();
    st.streamRenderer.destroy();
    st.streamRenderer = null;
}

/** An error that is not a refusal: the error card, with no Retry (it would not be a Continue). */
function showFailure(st, err) {
    stopRenderer(st);
    if (window.ErrorHandler && st.contentDiv) {
        const classified = window.ErrorHandler.classifyError(err, null, 'streaming');
        window.ErrorHandler.renderErrorCard(classified, null, st.contentDiv);
    }
    if (st.statusIndicator) st.statusIndicator.setDisconnected(err && err.message);
}

/** The provider declined mid-Continue: its card, without "Try another model" (not a Continue). */
function showDeclined(st, event) {
    refusalHandler(st, Object.assign({}, event, { resend: null }));
    const host = st.contentDiv;
    if (!host) return;
    host.querySelectorAll('[data-refusal-try], [data-refusal-picker]').forEach((n) => n.remove());
}

function sendingState(on) {
    actions.setSending(on);
    actions.setStreaming(on);
    if (typeof window.setStreamingState === 'function') window.setStreamingState(on);
    if (window.StagingManager) window.StagingManager.setStreaming(on);
    if (!on) window.activeAgenticSessionId = null;
}

function releaseHold(chat) {
    if (state.continueHold === chat) state.continueHold = null;
}

/**
 * A new answer is on its way in this page: the poller's own "not while
 * streaming" guard, plus the page-wide flag the relay hop and tool runs set.
 */
function answerInFlight() {
    return !!state.isSending || !!state.isStreaming || !!state.isWaitingForAI || window.isWaitingForAI === true;
}

/**
 * A send started while the redraw waited: never force a redraw over the answer
 * the person is watching. The hold is dropped and the ordinary poller, which
 * waits for that answer to end, draws the chat as saved.
 */
function yieldToPoller(chat) {
    releaseHold(chat);
    resetLastHistoryFingerprint();
    refreshContinueCards();
    return 'yielded';
}

/**
 * Redraw the chat from the saved entry (the history poller's own redraw). The
 * entry not settled yet: keep what the bubble shows, hold the poller for this
 * chat and read again later. A chat switch or no answer from the server: the
 * poller's next redraw draws the chat as saved. A send in flight (checked
 * before the read and after it): yieldToPoller.
 */
export async function redrawFromSaved(chat, entryId, tries = 0) {
    if (answerInFlight()) return yieldToPoller(chat);
    let history = null;
    if (state.currentChat === chat) {
        try { history = await API.getChatHistory(chat, 1, { failSilently: false }); } catch (_e) { history = null; }
    }
    if (!Array.isArray(history) || state.currentChat !== chat) {
        releaseHold(chat);
        refreshContinueCards();
        return 'left';
    }
    if (answerInFlight()) return yieldToPoller(chat);
    const entry = history.find((e) => e && e.id === entryId);
    if (entry && entry.paused_card && typeof entry.paused_card === 'object' && tries < SETTLE_TRIES) {
        state.continueHold = chat;
        refreshContinueCards();                    // no Continue while the server holds the reply
        setTimeout(() => { redrawFromSaved(chat, entryId, tries + 1); }, SETTLE_MS);
        return 'held';
    }
    releaseHold(chat);
    resetLastHistoryFingerprint();
    await pollHistory(true);
    refreshContinueCards();
    return 'drawn';
}

function continueOptions(card, p, entryId) {
    const opts = {
        chat: state.currentChat || 'default.json',
        agent_id: card.getAttribute('data-agent-id') || composerAgent(),
        continue_of: entryId,
        includeTree: true,
        activeFile: typeof window.getActiveFileContext === 'function' ? window.getActiveFileContext() : null,
        relayEnabled: typeof window.getRelayEnabledSnapshot === 'function' ? window.getRelayEnabledSnapshot() : false,
        interaction_mode: window.interactionMode || 'code',
        // toolsfirst S5 fix-1: the person-change counter; the server reads its move.
        mode_change: typeof window.modeChangeMark === 'function' ? window.modeChangeMark() : undefined,
    };
    if (p.choice && p.choice.value) opts.continue_key = p.choice.value;
    const model = card.getAttribute('data-model');
    if (model) opts.model = model;
    return opts;
}

/** The stream's callbacks: the send path's own, the first event of any kind begins the Continue. */
function continueCallbacks(st, outcome, begin) {
    const base = callbacksFor
        ? callbacksFor(st, { text: '', attachments: [] })
        : keyPoolHandlers.clearWaitingOnEvents(st, keyPoolHandlers.callbacks(st));
    const cbs = {};
    Object.keys(base).forEach((name) => {
        const fn = base[name];
        cbs[name] = typeof fn !== 'function' ? fn : function (...args) { begin(); return fn.apply(this, args); };
    });
    cbs.onError = (err) => {
        if (!outcome.begun && err && typeof err.status === 'number') { outcome.refusal = err; return; }
        outcome.failed = err || new Error('stream error');
        begin();                                  // a failure before any event: the card leaves too
        showFailure(st, outcome.failed);
    };
    cbs.onDone = () => {};                        // the end is handled once, after the stream returns
    cbs.onRefusal = (event) => { begin(); showDeclined(st, event); };
    return cbs;
}

/**
 * Continue the paused reply this card sits on. Resolves 'refused', 'failed',
 * 'ended' or false (the card cannot be continued now).
 */
export async function startContinue(card) {
    const entryId = card ? card.getAttribute('data-entry-id') || '' : '';
    if (!entryId || busy() || !onLastMessage(card) || card.hasAttribute('data-kpc-final')) return false;
    const p = parts(card);
    if (!p.button) return false;
    const host = card.parentNode;
    const article = messageOf(card);
    const chat = state.currentChat || 'default.json';
    const opts = continueOptions(card, p, entryId);
    running = { card, chat, entryId };
    p.button.disabled = true;
    p.button.textContent = 'Continuing…';
    if (p.choice) p.choice.disabled = true;
    say(p, '');
    sendingState(true);
    if (!article.id) article.id = 'continue-' + entryId;
    const block = document.createElement('div');   // the new part of the reply
    block.className = 'kpc-continued';
    block.setAttribute('data-kpc-continued', '');
    const st = new StreamState({
        activeBubbleId: article.id, contentDiv: block, currentSessionId: null,
        activeAgentName: opts.agent_id, activeAgentId: opts.agent_id,
        bubbles: [{ bubbleId: article.id, agentId: opts.agent_id, agentName: opts.agent_id }],
        fullText: '', rawFullText: '', currentThoughtDiv: null, activeTools: {},
        typingIndicatorDismissed: true, streamRenderer: null, agenticStopRequested: false,
        statusIndicator: typeof window.statusIndicator !== 'undefined' ? window.statusIndicator : null,
    });
    keyPoolHandlers.recordModel(st, opts.agent_id, opts.model);   // a Continue that pauses again: the same model
    window._hyperRelayActiveStreamState = st;
    refreshContinueCards();
    const outcome = { begun: false, refusal: null, failed: null };
    const begin = () => {
        if (outcome.begun) return;
        outcome.begun = true;
        if (card.parentNode === host) { host.insertBefore(block, card); host.removeChild(card); }
        else if (host) host.appendChild(block);
        if (window.StreamingMarkdownRenderer) st.streamRenderer = window.StreamingMarkdownRenderer.create(block);
        keyPoolHandlers.checkpoint(st);
    };
    try {
        await engineDispatcher.dispatchChatStream('', [], opts, continueCallbacks(st, outcome, begin));
    } catch (e) {
        outcome.failed = e;
        begin();
        showFailure(st, e);
    }
    keyPoolHandlers.teardown(st);
    stopRenderer(st);
    if (window._hyperRelayActiveStreamState === st) window._hyperRelayActiveStreamState = null;
    running = null;
    sendingState(false);
    if (outcome.refusal) {
        showRefusal(card, outcome.refusal);
        refreshContinueCards();
        return 'refused';
    }
    refreshContinueCards();
    await redrawFromSaved(chat, entryId);
    return outcome.failed ? 'failed' : 'ended';
}

function onClick(e) {
    const t = e && e.target;
    const btn = t && typeof t.closest === 'function' ? t.closest('[data-kpc-continue]') : null;
    if (!btn || btn.disabled) return;
    const card = btn.closest(CARD);
    if (card) startContinue(card);
}

let installed = false;

/**
 * Wire Continue once: the send path hands in its callback builder
 * (stream-controller.js), so a Continue streams through the same handlers.
 */
export function installContinueReply(builder) {
    if (typeof builder === 'function') callbacksFor = builder;
    if (installed || typeof document === 'undefined') return;
    installed = true;
    document.addEventListener('click', onClick);
    document.addEventListener('hr:turnSaved', schedule);
    document.addEventListener('DOMContentLoaded', schedule);
    schedule();
}
