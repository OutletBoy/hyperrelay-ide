/**
 * Stream Controller -- sendMessageStreaming orchestrator.
 *
 * Owns the full streaming send path: pre-flight guards, user bubble creation,
 * streaming bubble construction, StreamState initialization, 23-callback object
 * assembly, and dispatch to engineDispatcher.dispatchChatStream.
 *
 * Extracted from js/app.js (lines 929-2499) during Sprint 11 Wave 1B.
 * Mechanical extraction only -- no refactoring of logic or variable names.
 */

import { state, actions } from '../../core/state.js';
import { API } from '../../services/api.js';
import { engineDispatcher } from '../../services/engine_dispatcher.js';
import { stopController } from './stop-controller.js';
import { escapeHtml, wrapAtMentions } from '../../core/utils.js';
import { StreamState } from './stream-state.js';
import { updateTokenBudget } from '../../components/token-budget-bar.js';
import { chatModelOverride } from '../../services/rebuild_stream_keypool.js';
import { installContinueReply, refreshContinueCards } from './continue-reply.js';
import {
    heartbeatHandler, errorHandler, handoffHandler, checkpointHandlers,
    textHandler, progressHandlers, thoughtHandlers, webSearchHandlers, stagingFlushHandler,
    approvalHandler, sessionStartHandler, agentDoneHandler, doneHandler,
    agentSwapHandler, toolStartHandler, toolDeltaHandler, toolEndHandler,
    toolResultHandler, userQuestionHandler, refusalHandler, keyPoolHandlers
} from './handlers/index.js';
// phonesend-3: the steer module (classic scripts, window.ChatSteerBubble,
// window.ChatSteerWords and window.ChatSteer); it listens to window.ChatSync,
// which chat-sync.js (a plain script tag) has set up by now.
import '../chatsync/chat-steer-bubble.js';
import '../chatsync/chat-steer-words.js';
import '../chatsync/chat-steer.js';

// ----------------------------------------------------------------
// Module-internal helpers (extracted from closure; NOT exported)
// ----------------------------------------------------------------
/**
 * Create and append a streaming AI message bubble to the chat history container.
 * Returns { bubbleId, contentDiv } for the newly created element.
 *
 * @param {string}  agentLabel  - The agent's id (#target-selector); the header shows its name.
 * @param {Element} chatHistory - The #chat-history container element.
 * @returns {{ bubbleId: string, contentDiv: Element|null }}
 */
function createStreamingBubble(agentLabel, chatHistory) {
    const bubbleId = 'stream-' + Date.now() + '-' + Math.floor(Math.random() * 1000);
    let bubbleEl, contentDiv;

    // Sprint 12.7 HOTFIX-beta2: route LIVE AI streaming bubble through buildTurnShell
    // so the article carries .chat-turn, satisfying hover-tray MutationObserver and
    // restoring copy/regenerate/more affordances on freshly-streamed AI messages.
    // Closes P0 Issue 2 LIVE-path gap (HOTFIX-beta covered history-replay only).
    if (typeof window.buildTurnShell === 'function') {
        // modelname: the agent's name and the model this send runs, from its first frame.
        const who = window.TurnIdentity ? window.TurnIdentity.liveTurnIdentity(agentLabel) : { agentName: agentLabel, model: null };
        const shell = window.buildTurnShell('assistant', who.agentName, null, true, bubbleId, who.model);
        shell.article.id = bubbleId;  // preserve id-based lookups (getElementById)
        contentDiv = document.createElement('div');
        contentDiv.className = 'stream-content';
        shell.body.appendChild(contentDiv);
        chatHistory.appendChild(shell.article);
        bubbleEl = shell.article;
    } else {
        // Defensive fallback: chat-render.js failed to publish buildTurnShell.
        const streamHtml = `
            <div id="${bubbleId}" class="ai-message chat-message ai-msg relative group" data-msg-id="${bubbleId}">
                <div class="text-sm text-gray-300 space-y-2 w-full">
                    <div class="stream-content"></div>
                </div>
            </div>
        `;
        chatHistory.insertAdjacentHTML('beforeend', streamHtml);
        bubbleEl = document.getElementById(bubbleId);
        contentDiv = bubbleEl ? bubbleEl.querySelector('.stream-content') : null;
    }

    if (window.ScrollManager) window.ScrollManager.scrollToBottom(true);
    else chatHistory.scrollTop = chatHistory.scrollHeight;
    return { bubbleId, contentDiv };
}

// ----------------------------------------------------------------
// Exported orchestrator
// ----------------------------------------------------------------
/**
 * Send a message via the streaming path.
 *
 * Identical signature to the original sendMessageStreaming in app.js.
 * Recursive retry calls inside this function use window.sendMessageStreaming
 * so that the globally-registered delegation in app.js remains the call site.
 *
 * @param {string|null}  manualText       - Text to send; null reads the prompt input.
 * @param {string|null}  resumeSessionId  - Existing session ID to resume.
 * @param {boolean}      skipUserPersist  - True for Edit/Regenerate paths.
 * @param {object|null}  resend           - opus55bridge-d "Try another model":
 *     { attachments } to send with manualText INSTEAD of reading the composer,
 *     so the person's own draft is neither read nor cleared.
 */
// mentionexpand: one card per note about an @-mentioned file ("HyperRelay did
// not send .env: it may hold secrets."), on the same corner notice surface as
// the safety notes, so it stays until the person dismisses it. The sentence is
// the one the model got. Returns how many cards were shown.
export function showMentionNotes(event) {
    const notes = (event && Array.isArray(event.notes)) ? event.notes : [];
    if (!window.SafetyNotice) return 0;
    let shown = 0;
    notes.forEach((note) => {
        const card = window.SafetyNotice.show({
            feature_id: 'mention_file',
            feature_name: 'A file you mentioned',
            summary: String(note),
            toggleable: false,
            settings_anchor: '',
            floor_text: '',
        });
        if (card) shown += 1;
    });
    return shown;
}
window.showMentionNotes = showMentionNotes;

export async function sendMessageStreaming(manualText = null, resumeSessionId = null, skipUserPersist = false, resend = null) {
    console.log('[sendMessageStreaming] ENTERED function. manualText:', manualText, 'resumeSessionId:', resumeSessionId, 'skipUserPersist:', skipUserPersist);

    const input = document.getElementById('user-input') || document.getElementById('prompt-input');
    const text = manualText !== null ? manualText : (typeof window.getComposerText === 'function' ? window.getComposerText().trim() : (input ? (input.textContent || '').trim() : ''));
    const target = document.getElementById('target-selector')?.value || 'windsurf';
    const chatHistory = document.getElementById('chat-history');
    const sendCause = stopController.stampClick(state.currentChat);   // stopall-e-fix: a later Stop ends this send

    console.log('[sendMessageStreaming] Variables: text=', text ? text.substring(0, 20) : 'empty', 'target=', target, 'chatHistory=', !!chatHistory);

    let attachmentsSnapshot = [];
    let contentParts = [];
    if (resend && !resumeSessionId && !skipUserPersist) {
        attachmentsSnapshot = Array.isArray(resend.attachments) ? resend.attachments : [];
    } else if (!resumeSessionId && !skipUserPersist) {
        if (typeof window.getComposerContentParts === 'function') {
            contentParts = await window.getComposerContentParts();
            attachmentsSnapshot = contentParts.filter(p => p.type === 'image');
        } else if (typeof window.getImageAttachments === 'function') {
            attachmentsSnapshot = await window.getImageAttachments();
        } else {
            const stateAttachments = Array.isArray(state.pendingAttachments) ? state.pendingAttachments : [];
            const legacyAttachments = Array.isArray(window.pendingAttachments) ? window.pendingAttachments : [];
            attachmentsSnapshot = stateAttachments.length > 0 ? [...stateAttachments] : [...legacyAttachments];
        }
    }

    if (!text && !resumeSessionId && attachmentsSnapshot.length === 0) {
        console.log('[sendMessageStreaming] EARLY RETURN: no text and no resumeSessionId');
        return;
    }

    // Sprint 12.7 HOTFIX-no-model-sentinel: refuse to send when the
    // selector is on the "-- No Model Selected --" sentinel.  Mirrors
    // the same guard in chat-send.js sendMessage(); both entry points
    // need to reject the sentinel so no in-flight request lands at a
    // non-existent target.  Resumes (resumeSessionId) bypass this
    // because they continue an existing session whose agent_id was
    // already validated at original-send time.
    if (target === '__none__' && !resumeSessionId) {
        console.log('[sendMessageStreaming] EARLY RETURN: no-model sentinel selected');
        giveBackFollowUp(resend, 'no_model');
        if (typeof window.showToast === 'function') {
            window.showToast('No model selected — pick an agent from the dropdown to send a message.', 'error');
        }
        return;
    }
    const displayText = text || (attachmentsSnapshot.length > 0 ? '[Attachment]' : '');

    // phonesend-3: a send while an answer arrives in this chat steers it
    // (chat-steer.js). If nothing is answering after all, chat-steer.js sends
    // the words on as the next message itself (a follow-up, below), never
    // through the text box again, so a draft typed meanwhile is kept.
    if (!resumeSessionId && !skipUserPersist && !resend && text && answerArriving()) {
        await window.ChatSteer.send(state.currentChat, text, {
            hasAttachments: attachmentsSnapshot.length > 0,
        });
        return;
    }
    // The follow-up turn that carries words the answer never read starts on
    // its own, from the page that claimed them.
    if (resend && resend.followUp) {
        actions.setSending(false);
    }

    if (resumeSessionId) {
        console.log('[sendMessageStreaming] Resuming - forcing isSending=false');
        actions.setSending(false);
    }

    if (skipUserPersist) {
        actions.setSending(false);
    }

    if (state.isSending) {
        if (actions.isSendingStuck()) {
            console.warn('[sendMessageStreaming] isSending stuck for >30s -- force-clearing to recover UI');
            engineDispatcher.abort();
            actions.setSending(false);
            actions.setStreaming(false);
            if (typeof window.setStreamingState === 'function') window.setStreamingState(false);
        } else {
            console.log('[sendMessageStreaming] EARLY RETURN: state.isSending is still true!');
            // Words of a follow-up go back (chat-steer.js decides where).
            giveBackFollowUp(resend, 'busy');
            return;
        }
    }

    // phonesend PS-2: the action id of the chat hold THIS page took, if any;
    // the stream's finally hands it to the chat-sync safety net.
    let ownTurnActionId = null;
    if (!resumeSessionId && !skipUserPersist) {
        console.log('[sendMessageStreaming] New message path - creating user bubble');
        const userMsgId = 'msg-' + Date.now();

        // Sprint 12.7 HOTFIX-beta2: route LIVE user-send through buildTurnShell so
        // the article carries .chat-turn for hover-tray MutationObserver. .msg-body
        // wrapper preserves the 5 descendant queriers (MCC, revert_service,
        // edit-message, external-stream-handler, internal). applyUserBubbleCollapse
        // honors the 6-line capsule design.
        if (typeof window.buildTurnShell === 'function') {
            const shell = window.buildTurnShell('user', null, null, false, userMsgId);
            const bodyWrapper = document.createElement('div');
            bodyWrapper.className = 'text-sm text-gray-200 leading-relaxed msg-body';
            if (contentParts.length > 0) {
                for (const part of contentParts) {
                    if (part.type === 'image' && part.data) {
                        const img = document.createElement('img');
                        img.src = part.data;
                        img.alt = part.filename || 'attached image';
                        img.style.cssText = 'max-width:100%;max-height:300px;border-radius:8px;margin-bottom:8px;';
                        bodyWrapper.appendChild(img);
                    } else if (part.type === 'text' && part.text) {
                        bodyWrapper.insertAdjacentHTML('beforeend', wrapAtMentions(escapeHtml(part.text).replace(/\n/g, '<br>')));
                    }
                }
            } else {
                bodyWrapper.insertAdjacentHTML('beforeend', wrapAtMentions(escapeHtml(displayText).replace(/\n/g, '<br>')));
            }
            shell.body.appendChild(bodyWrapper);
            chatHistory.appendChild(shell.article);
            if (typeof window.applyUserBubbleCollapse === 'function') {
                window.applyUserBubbleCollapse(shell.article);
            }
        } else {
            let inlineHtml = '';
            if (contentParts.length > 0) {
                for (const part of contentParts) {
                    if (part.type === 'image' && part.data) {
                        inlineHtml += `<img src="${part.data}" alt="${escapeHtml(part.filename || 'attached image')}" style="max-width:100%;max-height:300px;border-radius:8px;margin-bottom:8px;">`;
                    } else if (part.type === 'text' && part.text) {
                        inlineHtml += wrapAtMentions(escapeHtml(part.text).replace(/\n/g, '<br>'));
                    }
                }
            } else {
                inlineHtml = wrapAtMentions(escapeHtml(displayText).replace(/\n/g, '<br>'));
            }
            const userHtml = `
                <div class="chat-message user-msg relative group" data-msg-id="${userMsgId}">
                    <div class="text-sm text-gray-200 leading-relaxed msg-body">
                        ${inlineHtml}
                    </div>
                </div>
            `;
            chatHistory.insertAdjacentHTML('beforeend', userHtml);
        }
        if (window.ScrollManager) window.ScrollManager.scrollToBottom(true);
        else chatHistory.scrollTop = chatHistory.scrollHeight;

        actions.setSending(true);
        if (input && !resend) {
            if (typeof window.clearComposer === 'function') { window.clearComposer(); } else { input.textContent = ''; }
            input.style.height = '';
        }

        const actionId = (typeof window !== 'undefined' && window.ChatSync)
            ? window.ChatSync.newActionId()
            : ('act-' + Date.now());
        if (typeof window !== 'undefined' && window.ChatSync && window.ChatSync.forChat) {
            window.ChatSync.forChat(state.currentChat).optimistic(actionId, {
                role: 'user',
                content: displayText,
            });
        }
        try {
            const sendResp = await API.sendMessage({
                message: displayText,
                target: target,
                chat: state.currentChat,
                attachments: attachmentsSnapshot,
                content_parts: contentParts.length > 0 ? contentParts : undefined,
                action_id: actionId,
                device_name: (typeof window !== 'undefined' && window.ChatSync)
                    ? window.ChatSync.deviceName()
                    : 'this device',
                // phonesend-3: a follow-up names the claim on its words; the
                // server refuses it if that claim ran out (sent elsewhere).
                steer_claim: (resend && resend.steerClaim) || undefined,
            }, null, sendCause);
            ownTurnActionId = actionId;
            // The send went through: a notice about an earlier answer is done.
            if (window.ChatSync && typeof window.ChatSync.showNotice === 'function') {
                window.ChatSync.showNotice('');
            }
            if (attachmentsSnapshot.length > 0 && !resend) {
                actions.clearAttachments();
                if (typeof window.clearImageAttachments === 'function') {
                    window.clearImageAttachments();
                }
            }
            if (sendResp && sendResp.message_id) {
                const bubbleEl = document.querySelector(`[data-msg-id="${userMsgId}"]`);
                if (bubbleEl) bubbleEl.setAttribute('data-msg-id', sendResp.message_id);
            }
        } catch (e) {
            if (stopController.isStop(e)) { endStoppedSend(e, resend, text, actionId); return; }
                if (e && (e.turnInFlight || e.keepDraft)) {
                console.warn('[sendMessageStreaming] ' + (e.keepDraft ? 'refused' : 'turn_in_flight') + ' -- keeping draft');
                const msgEl = document.querySelector(`[data-msg-id="${userMsgId}"]`);
                if (msgEl) msgEl.remove();
                if (window.ChatSync && window.ChatSync.forChat) {
                    const view = window.ChatSync.forChat(state.currentChat);
                    if (view.pending) delete view.pending[actionId];
                    view.messages = (view.messages || []).filter(function (m) {
                        return !m || m.content !== displayText || m.id;
                    });
                }
                actions.setSending(false);
                // phonesend-3: an answer started here between the check above
                // and this send -- steer it instead (words only; a picture
                // waits in the text box for the next message).
                // The words already left the text box: keep it as it is now.
                if (e.turnInFlight && !e.keepDraft && !resend && text
                    && attachmentsSnapshot.length === 0 && window.ChatSteer) {
                    await window.ChatSteer.send(state.currentChat, text, { keepBox: true });
                    return;
                }
                if (giveBackFollowUp(resend, e.turnInFlight ? 'turn_in_flight' : 'refused')) return;
                if (typeof window.setComposerText === 'function') {
                    window.setComposerText(displayText);
                } else if (input) {
                    input.textContent = displayText;
                }
                if (window.ChatSync && typeof window.ChatSync.showNotice === 'function') {
                    window.ChatSync.showNotice(
                        (e.body && e.body.message) ||
                        'This chat is already answering. Your draft is still here.'
                    );
                }
                actions.setSending(false);
                return;
            }
            console.error('Failed to save user message:', e);
            const msgEl = document.querySelector(`[data-msg-id="${userMsgId}"]`);
            if (msgEl) msgEl.remove();

            actions.setSending(false);
            if (window.statusIndicator) window.statusIndicator.setDisconnected(e.message);
            // A follow-up's words go back to the server as waiting messages
            // (no retry card: its retry would send them a second time).
            if (giveBackFollowUp(resend, 'failed')) return;

            if (window.ErrorHandler && chatHistory) {
                const classified = window.ErrorHandler.classifyError(e, null, 'sendMessageStreaming');
                const capturedText = displayText;
                window.ErrorHandler.renderErrorCard(classified, function () {
                    return window.sendMessageStreaming(capturedText);
                }, chatHistory);
            } else {
                if (typeof window.showToast === 'function') window.showToast('Failed to send message: ' + e.message, 'error');
            }
            return;
        }
    } else {
        console.log(`[sendMessageStreaming] ${skipUserPersist ? 'Edit/Regen' : 'Resume'} path - setting isSending=true`);
        actions.setSending(true);
    }

    if (typeof window.refreshContextWheel === 'function') window.refreshContextWheel(true);

    actions.setStreaming(true);
    if (typeof window.setStreamingState === 'function') window.setStreamingState(true);
    if (window.StagingManager) window.StagingManager.setStreaming(true);

    console.log('[sendMessageStreaming] Creating streaming bubble...');

    const bubbles = [];
    let streamRenderer = null;

    const initialBubble = createStreamingBubble(target, chatHistory);
    bubbles.push({ bubbleId: initialBubble.bubbleId, agentId: target, agentName: target });

    if (window.StreamingMarkdownRenderer && initialBubble.contentDiv) {
        streamRenderer = window.StreamingMarkdownRenderer.create(initialBubble.contentDiv);
    }

    const streamState = new StreamState({
        activeBubbleId: initialBubble.bubbleId,
        contentDiv: initialBubble.contentDiv,
        currentSessionId: resumeSessionId || null,
        activeAgentName: target,
        activeAgentId: target,
        bubbles,
        fullText: '',
        rawFullText: '',
        currentThoughtDiv: null,
        activeTools: {},
        typingIndicatorDismissed: false,
        streamRenderer,
        agenticStopRequested: false,
        statusIndicator: typeof window.statusIndicator !== 'undefined' ? window.statusIndicator : null,
    });

    // Expose active stream state so the stop-button handler in app.js can
    // set agenticStopRequested on it when the user clicks stop.
    window._hyperRelayActiveStreamState = streamState;
    // keypool-c2a: the first model call starts here (a dropped attempt rolls back to it).
    keyPoolHandlers.checkpoint(streamState);
    // keypool-c2b: a card this send draws records the model it went with, for `target` only; every Continue disables.
    keyPoolHandlers.recordModel(streamState, target, chatModelOverride({ chat: state.currentChat, agent_id: target }));
    refreshContinueCards();

    if (window.ScrollManager) window.ScrollManager.showTypingIndicator();

    try {
        console.log(`[Frontend] Streaming message to ${target} (Session: ${resumeSessionId}, Chat: ${state.currentChat})`);
        console.log('[Frontend] attachmentsSnapshot:', attachmentsSnapshot.length, 'images,',
            attachmentsSnapshot.map(a => ({ type: a.type, mime: a.mime, dataLen: (a.data || '').length })));

        await engineDispatcher.dispatchChatStream(
            displayText,
            attachmentsSnapshot,
            {
                chat: state.currentChat || 'default.json',
                agent_id: target,
                includeTree: true,
                activeFile: typeof window.getActiveFileContext === 'function' ? window.getActiveFileContext() : null,
                session_id: resumeSessionId,
                relayEnabled: typeof window.getRelayEnabledSnapshot === 'function' ? window.getRelayEnabledSnapshot() : false,
                interaction_mode: window.interactionMode || 'code',
                // toolsfirst S5 fix-1: the person-change counter; the server reads its move.
                mode_change: typeof window.modeChangeMark === 'function' ? window.modeChangeMark() : undefined,
                content_parts: contentParts.length > 0 ? contentParts : undefined,
                // phonesend PS-2: the hold this turn took on /api/send. Only the
                // stream carrying it keeps that hold fresh and releases it;
                // Regenerate / Edit / Resume take no hold and send none.
                action_id: ownTurnActionId || undefined,
            },
            streamCallbacks(streamState, { text, attachmentsSnapshot })
        );
    } catch (e) {
        console.error('Frontend Agent Error:', e);
        if (streamState.streamRenderer) {
            streamState.streamRenderer.finalize();
            streamState.streamRenderer.destroy();
            streamState.streamRenderer = null;
        }
        if (window.ErrorHandler && streamState.contentDiv) {
            const classified = window.ErrorHandler.classifyError(e, null, 'streaming');
            const capturedSessionId = streamState.currentSessionId;
            window.ErrorHandler.renderErrorCard(classified, function () {
                return window.sendMessageStreaming(null, capturedSessionId);
            }, streamState.contentDiv);
        } else if (streamState.contentDiv) {
            streamState.contentDiv.innerHTML += `<div class="text-red-500 mt-2">Fatal Error: ${e.message}</div>`;
        }
        actions.setSending(false);
        actions.setStreaming(false);
        if (typeof window.setStreamingState === 'function') window.setStreamingState(false);
        if (window.StagingManager) window.StagingManager.setStreaming(false);
        window.activeAgenticSessionId = null;
        if (streamState.statusIndicator) streamState.statusIndicator.setDisconnected(e.message);
    } finally {
        // keypool-c2a: end, abort and error alike -- the waiting line and its timer go.
        keyPoolHandlers.teardown(streamState);
        window._hyperRelayActiveStreamState = null;
        refreshContinueCards();   // keypool-c2b: the send ended
        if (ownTurnActionId && window.ChatSync && typeof window.ChatSync.ownStreamEnded === 'function') {
            window.ChatSync.ownStreamEnded(state.currentChat, ownTurnActionId);
        }
        // phonesend-3: this page saw its own answer end; words it never read
        // start the follow-up even if the chat's turn_ended broadcast is lost.
        if (window.ChatSteer && typeof window.ChatSteer.ownAnswerEnded === 'function') {
            window.ChatSteer.ownAnswerEnded(state.currentChat);
        }
    }
}

/**
 * The stream callback surface of one send, bound to its stream state. Shared
 * with Continue (keypool-c2b, continue-reply.js), which passes an empty text:
 * its own onError / onDone / onRefusal replace these.
 *
 * @param {StreamState} streamState
 * @param {{text: string, attachmentsSnapshot: Array}} send  what "Try another model" re-sends
 */
function streamCallbacks(streamState, send) {
    const chat = state.currentChat;   // chatsize-c F1: the chat this send started on
    const text = send.text;
    const attachmentsSnapshot = send.attachmentsSnapshot || [];
    // keypool-c2a: any event but a key_waiting removes the waiting line.
    return keyPoolHandlers.clearWaitingOnEvents(streamState, {
        onHeartbeat: (event) => heartbeatHandler(streamState, event),
        onError: (err) => errorHandler(streamState, err),
        onHandoff: (event) => handoffHandler(streamState, event),
        onCheckpointStart: (event) => checkpointHandlers.start(streamState, event),
        onCheckpointStage: (event) => checkpointHandlers.stage(streamState, event),
        onCheckpointComplete: (event) => checkpointHandlers.complete(streamState, event),
        onText: (chunk) => textHandler(streamState, chunk),
        onProgressStart: (event) => progressHandlers.start(streamState, event),
        onProgress: (chunk) => progressHandlers.update(streamState, chunk),
        onProgressEnd: (event) => progressHandlers.end(streamState, event),
        onThoughtStart: (event) => thoughtHandlers.start(streamState, event),
        onThoughtUpdate: (event) => thoughtHandlers.update(streamState, event),
        onThoughtEnd: (event) => thoughtHandlers.end(streamState, event),
        onWebSearchStart: (event) => webSearchHandlers.start(streamState, event),
        onWebSearchEnd: (event) => webSearchHandlers.end(streamState, event),
        onCitations: (event) => webSearchHandlers.citations(streamState, event),
        onStagingFlush: (event) => stagingFlushHandler(streamState, event),
        onApprovalRequired: (event) => approvalHandler(streamState, event),
        // e2-s2a: the user-only safety note. Routed straight to its own
        // component rather than through streamState, because the notice
        // must NOT become part of the turn's rendered content -- the
        // turn is what gets persisted and read back to the model next
        // turn (design sec-2.3 / census C4). The component owns a host
        // on document.body, which is also what lets the note survive
        // stream finalize.
        onSafetyNotice: (event) => {
            if (window.SafetyNotice) window.SafetyNotice.show(event);
        },
        // opus55bridge D7 + modelsense-floor: what was sent differs from
        // what the person chose (a setting left off, a reasoning level not
        // taken). Shown long enough to read, never part of the turn's
        // content; showNotice sets textContent only.
        onModelNotice: (text) => {
            if (!text) return;
            if (typeof window.showNotice === 'function') {
                window.showNotice(text);
            } else if (typeof window.showToast === 'function') {
                window.showToast(escapeHtml(text), 'info');
            }
        },
        // mentionexpand: what happened to the files the person
        // @-mentioned that the model did not get whole.
        onMentionNotes: (event) => showMentionNotes(event),
        // modelname-b: the server names the answering model in the first frame
        onReplyModel: (event) => window.TurnIdentity?.applyReplyModel(document.getElementById(streamState.activeBubbleId), event),
        onSessionStart: (event) => sessionStartHandler(streamState, event),
        onAgentDone: (event) => agentDoneHandler(streamState, event),
        onDone: (event) => doneHandler(streamState, event),
        onAgentSwap: (event) => agentSwapHandler(streamState, event),
        onToolStart: (event) => toolStartHandler(streamState, event),
        onToolDelta: (event) => toolDeltaHandler(streamState, event),
        onToolEnd: (event) => toolEndHandler(streamState, event),
        // keypool-c2a: the next model call starts after a tool result.
        onToolResult: (event) => {
            toolResultHandler(streamState, event);
            keyPoolHandlers.checkpoint(streamState);
        },
        onUserQuestion: (event) => userQuestionHandler(streamState, event),
        // opus55bridge-d: the provider declined -- drop the half answer,
        // show the plain-words card with "Try another model".
        // The wire event has the words; the re-send data is this send's
        // own text + attachments (the saved card carries the same).
        onRefusal: (event) => refusalHandler(streamState, Object.assign({}, event, {
            resend: { message: text, attachments: attachmentsSnapshot },
        })),
        onContextStats: contextStatsForChat(chat),
        // keypool-c2a: the waiting line, key-change note, seam, dropped attempt, keys-paused card.
        ...keyPoolHandlers.callbacks(streamState),
    });
}
installContinueReply((st, send) => streamCallbacks(st, { text: send.text, attachmentsSnapshot: send.attachments }));

/**
 * chatsize-c F1: the size meter draws a context frame only while the chat that
 * sent it is the chat on screen, so a stream from a chat the person left never
 * draws over the new one. No chat yet counts as the default chat, as the send.
 */
export function contextStatsForChat(chat) {
    const sent = chat || 'default.json';
    return (event) => {
        if ((state.currentChat || 'default.json') === sent) updateTokenBudget(event);
    };
}

/**
 * phonesend-3: is an answer arriving in this chat now, from this page or any
 * other page of the chat? Then a send steers it (chat-steer.js).
 */
function answerArriving() {
    if (typeof window === 'undefined' || !window.ChatSteer) return false;
    if (state.isSending || state.isStreaming || window._hyperRelayActiveStreamState) return true;
    return !!(window.ChatSync && window.ChatSync.isTurnInFlight());
}

/**
 * phonesend-3: a follow-up turn that did not go out hands its words back
 * through `resend.onUnsent(reason)` -- 'turn_in_flight' (an answer started
 * meanwhile), 'refused', 'failed', 'busy' or 'no_model'. chat-steer.js
 * decides where they go: claimed words back on the server as waiting
 * messages; words of this page steer the new answer or go back into the box
 * above any draft. This function never touches the text box itself.
 * Returns true when `resend` is a follow-up.
 */
function giveBackFollowUp(resend, reason) {
    if (!resend || !resend.followUp) return false;
    if (typeof resend.onUnsent === 'function') resend.onUnsent(reason);
    return true;
}

/**
 * stopall-e-fix: the person pressed Stop while their message was being saved. A stopped send is not
 * a failed one: no error card, and the bubble with their words stays. Words the server may not have
 * (the save did not answer) go back into an empty box, so nothing typed is lost; words it saved are
 * not, so they are never sent twice. A follow-up's words go back the way chat-steer.js decides.
 * fix2: nothing stays live for it -- an unsaved send's optimistic ChatSync row goes (a saved one waits
 * for the server's), and the lock this send's own turn_started put on the chat comes off now.
 */
function endStoppedSend(e, resend, text, actionId) {
    console.log('[sendMessageStreaming] stopped while the message was being saved');
    actions.setSending(false);
    const sync = window.ChatSync;
    if (sync && actionId) {
        const view = typeof sync.forChat === 'function' ? sync.forChat(state.currentChat) : null;
        const row = view && view.pending ? view.pending[actionId] : null;
        if (row && e.saved !== true) {
            delete view.pending[actionId];
            view.messages = (view.messages || []).filter((m) => m !== row);
        }
        if (sync._turnActionId === actionId && typeof sync.setTurnInFlight === 'function') sync.setTurnInFlight(false);
    }
    if (giveBackFollowUp(resend, 'stopped') || resend || e.saved === true || !text) return;
    const box = typeof window.getComposerText === 'function' ? window.getComposerText() : '';
    if (String(box || '').trim()) return;                                // never over a new draft
    if (typeof window.setComposerText === 'function') window.setComposerText(text);
}

// The follow-up turn chat-steer.js starts for words an answer ended without
// reading. Registered here because the window.sendMessageStreaming wrapper in
// app.js passes only three arguments.
if (typeof window !== 'undefined') {
    window.HyperRelaySendFollowUp = function (words, onUnsent, steerClaim) {
        return sendMessageStreaming(words, null, false,
            { attachments: [], followUp: true, onUnsent, steerClaim });
    };
}
