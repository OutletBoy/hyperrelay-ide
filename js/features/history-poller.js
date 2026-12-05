// ANTI-MONOLITH: EXEMPT -- pollHistory is inherently complex multi-concern
// history-reconciliation orchestration (HTTP poll + fingerprint dedupe + DOM
// diff + control-tag stripping + accordion preservation + connection status).
// Decomposition would require architectural refactor outside Wave 2 scope.
// Authorized by LA 2026-05-08 per CLAUDE.md §9 inherent-complexity exemption.

/**
 * history-poller.js
 * Sprint 11 Wave 2 Task 1 extraction.
 *
 * Owns the pollHistory loop: fetches chat history from the API on each tick,
 * diffs against the last-seen fingerprint, and swaps the chat-history DOM when
 * the payload has changed. Companion helpers that are exclusively consumed by
 * pollHistory are co-located here.
 *
 * Callers that need to reset the fingerprint (e.g. after a revert, edit, or
 * regenerate) call resetLastHistoryFingerprint(). The StatusIndicator reference
 * is injected by the app bootstrap via setStatusIndicator(si) after the UI
 * component mounts.
 */

import { state } from '../core/state.js';
import { API } from '../services/api.js';
import { ChatRenderer, turnIdentityHtml, modelOf } from '../ui/chat-render.js';
import { escapeHtml, wrapAtMentions } from '../core/utils.js';
import { joinNoteSplits } from './history-join.js';

// Module-level state shared between pollHistory and its callers in app.js.
// Task 2-2-2 wires the exports below into the app bootstrap.
let lastHistoryFingerprint = null;
let statusIndicator = null;
let _atMentionClickBound = false;

/**
 * Inject the StatusIndicator instance after it is mounted.
 * Called once by the app bootstrap (Task 2-2-2).
 * @param {object} si - StatusIndicator instance with setConnected/setDisconnected/setReconnecting.
 */
export function setStatusIndicator(si) {
    statusIndicator = si;
}

/**
 * Reset the fingerprint so the next pollHistory call forces a full DOM re-render.
 * Called by revertToMessage, editMessage, regenerateMessage, and refreshChat in app.js.
 */
export function resetLastHistoryFingerprint() {
    lastHistoryFingerprint = null;
}

// ---------------------------------------------------------------------------
// Private helpers -- exclusively used by pollHistory below.
// ---------------------------------------------------------------------------

function stripControlTagsForDisplay(text) {
    if (!text) return text;
    if (typeof text !== 'string') text = String(text);

    // Hide control tags from the user-facing UI unless debug toggle is enabled.
    // Preserve tags inside fenced code blocks and inline code.
    const fencedBlocks = [];
    let result = text.replace(/```[\s\S]*?```/g, (m) => {
        const key = `[[HR_FENCED_${fencedBlocks.length}]]`;
        fencedBlocks.push(m);
        return key;
    });

    const inlineBlocks = [];
    result = result.replace(/`[^`]*`/g, (m) => {
        const key = `[[HR_INLINE_${inlineBlocks.length}]]`;
        inlineBlocks.push(m);
        return key;
    });

    // Remove any [!slug] tokens outside protected code regions.
    result = result.replace(/\s*\[![a-zA-Z0-9_-]+\]\s*/g, ' ');
    result = result.replace(/[\t ]{2,}/g, ' ');
    result = result.replace(/ \n/g, '\n');
    result = result.replace(/\n{3,}/g, '\n\n');

    inlineBlocks.forEach((block, idx) => {
        result = result.replace(`[[HR_INLINE_${idx}]]`, block);
    });
    fencedBlocks.forEach((block, idx) => {
        result = result.replace(`[[HR_FENCED_${idx}]]`, block);
    });

    return result;
}

function stripControlTagsFromContentParts(contentArray) {
    if (!Array.isArray(contentArray)) return contentArray;
    return contentArray.map((part) => {
        if (!part || typeof part !== 'object') return part;
        if (part.type !== 'text') return part;

        const cloned = { ...part };
        if (typeof cloned.text === 'string') cloned.text = stripControlTagsForDisplay(cloned.text);
        if (typeof cloned.content === 'string') cloned.content = stripControlTagsForDisplay(cloned.content);
        return cloned;
    });
}

function snapshotOpenThoughtAccordions(chatContainer) {
    const openKeys = new Set();
    if (!chatContainer) return openKeys;

    const messageEls = chatContainer.querySelectorAll('.chat-message[data-msg-id]');
    messageEls.forEach((msgEl) => {
        const msgId = msgEl.getAttribute('data-msg-id') || '';
        if (!msgId) return;

        const thoughtEls = msgEl.querySelectorAll('details.thought-accordion');
        thoughtEls.forEach((detailsEl, idx) => {
            if (detailsEl && detailsEl.open) openKeys.add(`${msgId}::${idx}`);
        });
    });

    return openKeys;
}

function restoreOpenThoughtAccordions(chatContainer, openKeys) {
    if (!chatContainer || !openKeys || openKeys.size === 0) return;

    const messageEls = chatContainer.querySelectorAll('.chat-message[data-msg-id]');
    messageEls.forEach((msgEl) => {
        const msgId = msgEl.getAttribute('data-msg-id') || '';
        if (!msgId) return;

        const thoughtEls = msgEl.querySelectorAll('details.thought-accordion');
        thoughtEls.forEach((detailsEl, idx) => {
            if (!detailsEl) return;
            if (openKeys.has(`${msgId}::${idx}`)) detailsEl.open = true;
        });
    });
}

function updateConnectionStatusFallback(isConnected, errorMessage = null) {
    const connStatus = document.getElementById('connection-status');
    if (!connStatus) return;

    if (isConnected) {
        connStatus.innerHTML = '<i class="ri-checkbox-circle-line mr-1"></i> Connected';
        connStatus.classList.remove('text-red-400');
        connStatus.classList.add('text-white');
    } else {
        const msg = errorMessage ? `Disconnected: ${errorMessage}` : 'Disconnected';
        connStatus.innerHTML = `<i class="ri-error-warning-line mr-1"></i> ${escapeHtml(msg)}`;
        connStatus.classList.remove('text-white');
        connStatus.classList.add('text-red-400');
    }
}

// ---------------------------------------------------------------------------
// Primary export
// ---------------------------------------------------------------------------

export async function pollHistory(force = false) {
    const hasStatusUi = !!statusIndicator || !!document.getElementById('connection-status');
    // PHASE 9.8: Skip polling when actively streaming to prevent DOM race conditions (and, keypool-c2b, while a Continue waits for its entry to settle: continue-reply.js)
    if (!force && (state.isWaitingForAI || state.isSending || state.isStreaming || state.continueHold === state.currentChat)) {
        if (hasStatusUi) {
            try {
                const response = await fetch('/api/stats', {
                    headers: { 'Cache-Control': 'no-cache, no-store, must-revalidate', 'Pragma': 'no-cache' }
                });
                if (!response.ok) throw new Error(`Failed to fetch stats: ${response.status}`);
                if (statusIndicator) statusIndicator.setConnected();
                else updateConnectionStatusFallback(true);
            } catch (e) {
                if (statusIndicator) statusIndicator.setDisconnected(e.message);
                else updateConnectionStatusFallback(false, e.message);
            }
        }
        return;
    }

    try {
        const history = await API.getChatHistory(
            state.currentChat,
            hasStatusUi ? 1 : 3,
            { failSilently: !hasStatusUi }
        );

        if (statusIndicator) statusIndicator.setConnected();
        else if (hasStatusUi) updateConnectionStatusFallback(true);

        const chatContainer = document.getElementById('chat-history');
        if (!chatContainer) return;

        if (!_atMentionClickBound) {
            chatContainer.addEventListener('click', function (e) {
                var link = e.target.closest('.at-mention-link');
                if (link && link.dataset.file && window.openFileInEditor) {
                    window.openFileInEditor(link.dataset.file);
                }
            });
            _atMentionClickBound = true;
        }

        const showControlTags = (typeof window.getShowControlTagsSnapshot === 'function')
            ? window.getShowControlTagsSnapshot()
            : false;
        const relayTagsByTriggerId = new Map();
        history.forEach(m => {
            if (m && m.role === 'system' && m.system_event === 'relay') {
                const triggerId = m.trigger_message_id || m.triggerMessageId || null;
                const relayTag = m.relay_tag || m.relayTag || null;
                if (!triggerId || !relayTag) return;
                const arr = relayTagsByTriggerId.get(triggerId) || [];
                if (!arr.includes(relayTag)) arr.push(relayTag);
                relayTagsByTriggerId.set(triggerId, arr);
            }
        });

        // toolsfirst S4: an answer split by delivered notes draws as one. TODO: EXTRACT
        const drawn = joinNoteSplits(history);
        let html = '';
        drawn.forEach((msg, msgIndex) => {
            // Sprint 12.6 Slice 9 -- the fork_provenance sentinel (the first
            // message in a fork file's array) carries metadata only, not a
            // user-visible message. Its content array is empty; rendering
            // it as a chat-message would produce a blank AI bubble with no
            // body. The ProvenancePill component reads the sentinel via
            // its refresh() entry point and mounts the visible pill in a
            // dedicated host above #chat-history (spec section 5.2); this
            // branch keeps the sentinel out of the chat-message stream.
            if (msg && msg.role === 'fork_provenance') return;

            // Sprint 12.6 Phase C hotfix 2026-05-14 -- filter ide_event
            // rows from the visible chat stream. They're persisted by
            // server/engine_rebuild/ide_event_persister.py with
            // role="ide_event" + ide_event_type in {"regenerate",
            // "og_revert", "rewind", "fork_and_rewind"}; the persistence
            // serves pill-reload + audit purposes but the rows are NOT
            // intended to appear as chat messages. Slice 12b will add
            // event-type-specific dispatch handlers to mount the
            // persistent pills (OG Revert / fork-rewind warning) from
            // these rows. Until then this filter keeps them invisible.
            if (msg && msg.role === 'ide_event') return;

            // Sprint 12.7 Failure-Persistence -- role='error' entries are
            // persisted by server/routes/chat_history_writer._persist_error_entry
            // when the streaming pipeline catches an upstream provider
            // failure (HTTP 4xx/5xx, network error, etc.). The standard
            // bubble-render path would emit an empty AI bubble for them
            // (no content field, no message string); instead we emit a
            // placeholder anchor inline and the post-swap walk below
            // mounts the .eh-error-card via window.ErrorHandler.
            // Survives pollHistory innerHTML rebuilds (root cause this
            // slice addresses -- prior to it, the immediate-render error
            // card was wiped 500ms later by the post-error pollHistory).
            // LA verbatim 2026-05-22: "user visual ONLY"; the backend
            // chat_history_loader filters role='error' from LLM context.
            if (msg && msg.role === 'error') {
                const errAnchorId = msg.id || ('legacy_err_' + msgIndex);
                html += '<div class="eh-error-anchor" data-error-anchor="' +
                    escapeHtml(errAnchorId) + '"></div>';
                return;
            }

            if (msg && msg.role === 'system' && msg.system_event === 'relay') {
                const action = msg.relay_action || '';
                const fromAgent = msg.from_agent || msg.fromAgent || 'Relay';
                const toSlug = msg.to_slug || msg.toSlug || '';
                const toAgent = msg.to_agent || msg.toAgent || toSlug || '';
                const tag = (showControlTags && msg.relay_tag) ? ` ${escapeHtml(msg.relay_tag)}` : '';
                const label = action === 'blocked'
                    ? 'Relay blocked'
                    : (action === 'executed'
                        ? 'Relay handoff'
                        : (action === 'requested' ? 'Relay requested' : 'Relay'));
                const pillClass = action === 'blocked'
                    ? 'bg-red-900/30 border-red-600/30 text-red-200'
                    : (action === 'requested'
                        ? 'bg-amber-900/20 border-amber-500/30 text-amber-200'
                        : 'bg-cyan-900/20 border-cyan-500/30 text-cyan-200');

                html += `
                    <div class="my-1 px-4">
                        <div class="inline-flex items-center px-2 py-0.5 rounded border text-[10px] ${pillClass}">
                            <span class="font-medium">${label}:</span>
                            <span class="ml-1">${escapeHtml(fromAgent)}</span>
                            <span class="mx-1 text-gray-600">→</span>
                            <span>${escapeHtml(toAgent || toSlug || 'unknown')}</span>${tag}
                        </div>
                    </div>
                `;
                return;
            }

            const isUser = msg.sender === 'User' || msg.role === 'user';
            const msgClass = isUser ? 'user-msg' : 'ai-msg';
            const senderName = isUser
                ? 'You'
                : (msg.sender || msg.author || msg.agent_name || msg.agentName || msg.agent || msg.agent_id || msg.agentId || 'AI');

            let content;
            if (isUser && msg.content_parts && Array.isArray(msg.content_parts) && msg.content_parts.length > 0) {
                content = msg.content_parts.map(cp => {
                    if (cp.type === 'image' && cp.path) {
                        const imgPath = cp.path.startsWith('/') ? cp.path : '/' + cp.path;
                        return `<div style="margin-bottom:8px"><img src="${imgPath}" style="max-width:100%;max-height:300px;border-radius:8px;" alt="${escapeHtml(cp.filename || 'Attachment')}"></div>`;
                    } else if (cp.type === 'text') {
                        return wrapAtMentions(escapeHtml(cp.text || '').replace(/\n/g, '<br>'));
                    }
                    return '';
                }).join('');
            } else if (isUser) {
                content = wrapAtMentions(escapeHtml(msg.message).replace(/\n/g, '<br>'));
            } else if (msg.content && Array.isArray(msg.content) && window.SequentialRenderer) {
                // Phase 1.7.2: Hybrid Persistence (Structured Rendering)
                let partsForRender = showControlTags ? msg.content : stripControlTagsFromContentParts(msg.content);
                // Rebuild engine tool_use/tool_result parts are remounted as .trc-card
                // elements post-DOM-swap (below); filter here to prevent duplicate Stable-style cards.
                if (window.engineMode === 'rebuild' && window.ToolResultCardRenderer) {
                    // Hotfix-10a: transform tool_use/tool_result parts into
                    // placeholder anchors so SequentialRenderer preserves their
                    // position in the rendered HTML. The post-DOM-swap remount
                    // loop below locates each anchor by data-rebuild-tool-anchor
                    // attribute and replaces it with the real tool-result-card,
                    // preserving content_parts array order across reload.
                    partsForRender = partsForRender.flatMap(p => {
                        if (p && (p.type === 'tool_use' || p.type === 'tool')) {
                            return p.id
                                ? [{ type: '__rebuild_tool_anchor', tool_use_id: p.id }]
                                : [];  // missing id: drop; remount cannot target it anyway
                        }
                        if (p && p.type === 'tool_result') {
                            return [];  // merged into the anchor at remount time; no separate render
                        }
                        return [p];
                    });
                }
                content = window.SequentialRenderer.render(partsForRender, msg.id, msg);   // keypool-c2b: the entry (Continue)
            } else {
                // Fallback: Legacy Text Parsing
                const msgText = showControlTags ? msg.message : stripControlTagsForDisplay(msg.message);
                content = ChatRenderer.formatAIResponseSafe(msgText, msg.id);
            }

            let controlTagsHtml = '';
            if (!isUser && showControlTags && msg.id) {
                const tags = relayTagsByTriggerId.get(msg.id) || [];
                if (tags.length > 0) {
                    controlTagsHtml = `
                        <div class="mt-2 text-[11px] font-mono text-cyan-300/90">
                            ${tags.map(t => `<span class=\"px-2 py-0.5 rounded bg-cyan-900/20 border border-cyan-500/20\">${escapeHtml(t)}</span>`).join(' ')}
                        </div>
                    `;
                }
            }

            if (msg.attachments && msg.attachments.length > 0 && !(msg.content_parts && msg.content_parts.length > 0)) {
                const attachHtml = msg.attachments.map(att => {
                    if (att.type === 'image') {
                        const imgPath = att.path.startsWith('/') ? att.path : '/' + att.path;
                        return `<div style="margin-bottom:8px"><img src="${imgPath}" style="max-width:100%;max-height:300px;border-radius:8px;" alt="${escapeHtml(att.filename || 'Attachment')}"></div>`;
                    }
                    return '';
                }).join('');
                content = attachHtml + content;
            }

            // Sprint 12.7 HOTFIX-beta3: emit .chat-turn article markup matching
            // window.buildTurnShell output, so the hover-tray MutationObserver
            // mounts copy/regenerate/more affordances after every poll-driven
            // innerHTML swap. Closes the bug where HOTFIX-beta/beta2 wins were
            // overwritten on the next history poll tick (root cause of buttons
            // disappearing after stream completion). HYBRID compat preserved:
            // article retains .chat-message + .user-msg|.ai-msg classes and
            // data-msg-id; .msg-body wrapper preserves the 5 descendant queriers
            // (MCC, revert_service, edit-message, external-stream-handler,
            // internal); .text-sm.text-gray-200 preserved on body wrapper for
            // the post-swap remount query at the Hotfix-10a anchor walk below.
            // Sprint 12.7 HOTFIX-iota: non-empty fallback for data-msg-id when
            // a chat-file row lacks msg.id (legacy/imported chats predating
            // the _persist_assistant_response uuid stamping at
            // stream_persistence.py:88). Mirrors poll-history.js:112 pattern.
            // Without this, an empty data-msg-id reaches the DOM and the
            // HOTFIX-eta ai_message_id capture silently falls back to
            // DOM-filtered index binding (re-activating the user-msg deletion
            // bug HOTFIX-eta closed). The legacy_<idx> sentinel is non-empty
            // so the backend's _resolve_index_by_message_id returns None and
            // surfaces "ai_message_id_not_found" loudly instead of silent
            // index drift.
            const safeMsgId = msg.id || ('legacy_' + msgIndex);
            if (isUser) {
                html += `
                <article class="chat-turn chat-message user-msg" data-role="user" data-msg-id="${safeMsgId}">
                    <div class="chat-rail">
                        <span class="dot"></span>
                        <span class="role">user</span>
                    </div>
                    <div class="chat-body">
                        <div class="text-sm text-gray-200 leading-relaxed msg-body">
                            ${content}
                        </div>
                    </div>
                </article>
                `;
            } else {
                html += `
                <article class="chat-turn chat-message ai-msg" data-role="assistant" data-msg-id="${safeMsgId}">
                    <div class="chat-rail">
                        <span class="dot"></span>${turnIdentityHtml(senderName, modelOf(msg))}
                    </div>
                    <div class="chat-body">
                        <div class="text-sm text-gray-200 leading-relaxed msg-body">
                            ${content}
                            ${controlTagsHtml}
                        </div>
                    </div>
                </article>
                `;
            }
        });

        const openThoughtKeys = snapshotOpenThoughtAccordions(chatContainer);

        // Build a stable fingerprint from the history DATA (not rendered HTML).
        // Widget factories use Date.now()/Math.random() for IDs, making rendered
        // HTML non-deterministic. Comparing HTML caused innerHTML replacement every
        // poll cycle (1s), which is the root cause of the flicker.
        // CRITICAL: Include content array length for structured messages -- m.message
        // is undefined for array-content messages, so (m.message||'').length is always 0,
        // which caused stale fingerprints when content parts changed (e.g. after approval).
        const fingerprint = history.length + ':' + (showControlTags ? '1' : '0') + ':' +
            history.map(m => {
                const msgLen = (m.message || '').length;
                const contentLen = Array.isArray(m.content) ? m.content.length : 0;
                return (m.id || '') + ':' + msgLen + ':' + contentLen + ':' + (m.sender || m.role || '');
            }).join('|');

        // Phase 24: Always hide skeleton after a successful fetch,
        // even if the fingerprint hasn't changed (e.g. switching between
        // two empty chats). Idempotent -- no-op if no skeleton exists.
        if (window.ScrollManager) window.ScrollManager.hideSkeleton();

        if (lastHistoryFingerprint !== fingerprint) {
            lastHistoryFingerprint = fingerprint;

            // Preserve scroll position across innerHTML swap. A scrolled-up
            // reader is held on the message they were reading (the swapped
            // thread is shorter until each message's controls mount, so the raw
            // scrollTop would clamp them to the bottom; chatscroll).
            const prevScrollTop = chatContainer.scrollTop;
            const readingPosition = window.ScrollManager
                ? window.ScrollManager.captureReadingPosition() : null;

            // FIX3 (2026-07-20 handoff-stream-liveness): detach any actively-
            // streaming client-side bubble (a Rebuild relay-handoff target's
            // reply -- relay-orchestrator.js marks it data-live-stream="1" at
            // creation and clears it at finalize) BEFORE the wholesale
            // innerHTML rebuild below, and re-append it after. This module
            // rebuilds #chat-history purely from the server-persisted
            // `history` array (fetched above); a handoff bubble's message
            // does not exist in server history until its stream finishes, so
            // without this preservation step the swap silently discards the
            // live node -- not via .remove()/.removeChild() (nothing to
            // catch), just never re-included in the replacement string. The
            // target's onText/onDone callbacks then keep writing into a
            // detached node and the chat looks dead until the next
            // reconciliation renders the finished reply whole.
            // Fingerprint interaction: `fingerprint` (computed above from the
            // `history` array's own data) never reads the DOM, so a preserved
            // live node has zero effect on it either way -- the diff
            // short-circuit at the top of this block is unperturbed, and a
            // preserved node cannot itself trigger a rebuild loop.
            // Marker-only, NOT an id-prefix floor (live-confirm finding,
            // this round): an unconditional `[id^="rebuild-handoff-"]` match
            // protects a bubble forever, even long after its stream (and the
            // data-live-stream marker) has finished -- in a multi-hop relay
            // chain this accumulates unbounded ghost nodes at the container's
            // tail. Those nodes carry the same `.chat-message.ai-msg` classes
            // as real turns, and js/components/message-affordances.js's
            // computeLastIndices() (still live, wired via js/app.js) scans
            // ALL `.chat-message`/`.ai-msg` elements -- not just `.chat-turn`
            // -- to find "the last AI message" for its own regenerate/copy
            // mounting. A trailing ghost node becomes that "last" element
            // instead of the real last turn, misplacing the regenerate
            // affordance and starving later real turns of their tray.
            // data-live-stream is scoped exactly to the live-streaming
            // window (set at bubble creation, cleared the instant the stream
            // finalizes in relay-orchestrator.js's onDone/onError), which is
            // exactly the window this fix needs to cover -- so dropping the
            // id-prefix floor closes the accumulation without reopening the
            // original bug.
            const liveStreamNodes = Array.from(
                chatContainer.querySelectorAll('[data-live-stream]')
            );
            liveStreamNodes.forEach((node) => {
                if (node.parentNode) node.parentNode.removeChild(node);
            });

            // Strip unsupported Permissions Policy feature names from iframe allow
            // attributes to prevent Firefox "Feature Policy: Skipping unsupported
            // feature name" console spam from embedded YouTube iframes.
            const _sanitized = html.replace(
                /(<iframe[^>]*\s)allow="[^"]*"/gi,
                (match, prefix) => {
                    const allowVal = match.match(/allow="([^"]*)"/)?.[1] || '';
                    const supported = allowVal.split(';').map(s => s.trim()).filter(s =>
                        s && !/^(accelerometer|gyroscope|picture-in-picture|encrypted-media)$/.test(s)
                    );
                    return supported.length ? `${prefix}allow="${supported.join('; ')}"` : prefix.trimEnd();
                }
            );
            chatContainer.innerHTML = _sanitized;

            // FIX3: re-append the detached live-stream node(s) at the end of
            // the freshly-swapped container. End-of-container matches how
            // relay-orchestrator.js originally inserts the bubble
            // (insertAdjacentHTML('beforeend', ...) on #chat-history), so this
            // preserves the same visual chronological position it already had.
            liveStreamNodes.forEach((node) => chatContainer.appendChild(node));

            // K7: re-inject .chat-empty after innerHTML swap. The CSS :has(.chat-turn)
            // rule hides it when messages are present; it must exist in the DOM for
            // the empty-state to appear when the chat has zero messages.
            if (!chatContainer.querySelector('.chat-empty')) {
                chatContainer.insertAdjacentHTML('afterbegin',
                    '<div class="chat-empty"><div class="chat-empty-inner">'
                    + '<svg class="art" viewBox="0 0 80 80" aria-hidden="true">'
                    + '<rect x="10" y="18" width="60" height="44" rx="6" />'
                    + '<path d="M24 34h32M24 42h24M24 50h16" />'
                    + '<circle cx="56" cy="50" r="3" />'
                    + '</svg>'
                    + '<p class="title">No messages yet.</p>'
                    + '<p class="anchor">The conversation will appear here.</p>'
                    + '<div class="hint"><kbd>?</kbd> shortcuts</div>'
                    + '</div></div>'
                );
            }

            // Sprint 12.7 HOTFIX-beta3: post-swap walk to apply 6-line collapse on
            // user articles. The MutationObserver in hover-tray.js auto-mounts
            // the tray on every fresh .chat-turn, but applyUserBubbleCollapse
            // is not observer-driven -- it has to be invoked per article. The
            // existing global font/resize/splitter listeners in chat-render.js
            // walk pre-existing turns; this explicit walk handles the freshly
            // swapped-in turns from the innerHTML repaint.
            if (typeof window.applyUserBubbleCollapse === 'function') {
                chatContainer.querySelectorAll('.chat-turn[data-role="user"]').forEach(window.applyUserBubbleCollapse);
            }

            // Rebuild engine: remount .trc-card elements for history messages with tool use.
            // SequentialRenderer renders Stable-style cards; Rebuild turns use ToolResultCardRenderer
            // instead (tool_use/tool_result parts were filtered above to prevent duplication).
            if (window.engineMode === 'rebuild' && window.ToolResultCardRenderer) {
                drawn.forEach(msg => {
                    if (!msg || !msg.id || msg.role === 'user' || msg.sender === 'User') return;
                    if (!Array.isArray(msg.content) || !msg.content.length) return;
                    const msgEl = chatContainer.querySelector('[data-msg-id="' + msg.id + '"]');
                    if (!msgEl) return;
                    const contentContainer = msgEl.querySelector('.text-sm.text-gray-200');
                    if (!contentContainer) return;
                    const toolUseMap = {};
                    msg.content.forEach(part => {
                        if (part.type === 'tool_use' && part.id) {
                            toolUseMap[part.id] = { name: part.name || 'tool', input: part.input || {}, result: null, isError: false };
                        } else if (part.type === 'tool_result' && part.tool_use_id) {
                            const entry = toolUseMap[part.tool_use_id];
                            if (entry) { entry.result = part.content; entry.isError = part.is_error === true; }
                        }
                    });
                    Object.entries(toolUseMap).forEach(([toolUseId, info]) => {
                        // Hotfix-10a: locate the placeholder anchor SequentialRenderer
                        // emitted at this tool's array position and replace it with
                        // the mounted card -- preserving content_parts ordering.
                        const anchor = contentContainer.querySelector(
                            `[data-rebuild-tool-anchor="${CSS.escape(toolUseId)}"]`
                        );
                        if (!anchor || !anchor.parentNode) {
                            // Missing anchor: do NOT fall back to blind append. A missing
                            // anchor indicates a data-shape divergence worth surfacing
                            // rather than silently producing the legacy clumping bug.
                            if (typeof console !== 'undefined' && console.warn) {
                                console.warn('[Hotfix-10a] Rebuild tool anchor missing for', toolUseId);
                            }
                            return;
                        }
                        const card = window.ToolResultCardRenderer.mountToolResultCard(anchor.parentNode, {
                            toolUseId, toolName: info.name, toolInput: info.input,
                        });
                        if (card && anchor.parentNode) {
                            // mountToolResultCard appends the card to the parent's end;
                            // replaceChild moves it from there to the anchor's slot.
                            anchor.parentNode.replaceChild(card, anchor);
                        } else {
                            // mountToolResultCard returned no element; remove the orphan
                            // anchor so the DOM is not polluted with empty placeholders.
                            anchor.parentNode.removeChild(anchor);
                        }
                        if (info.result != null) {
                            window.ToolResultCardRenderer.resolveToolResultCard(contentContainer, {
                                toolUseId, content: info.result, isError: info.isError,
                            });
                        }
                    });
                });
            }

            // Post-render: enhance role_write tool results with styled cards
            if (window.RoleCardEnhancer) {
                chatContainer.querySelectorAll('.trc-card').forEach(function (card) {
                    window.RoleCardEnhancer.enhanceRoleCard(card);
                });
            }

            // Sprint 12.7 Failure-Persistence -- post-swap walk to mount
            // .eh-error-card elements at the placeholder anchors emitted
            // above for role='error' chat entries. The innerHTML swap
            // wipes any DOM elements the streaming-error-handler's
            // immediate-render path may have placed in chatContainer,
            // so this walk reconstructs them from the persisted JSON.
            // Each anchor is replaced by the rendered card, preserving
            // the entry's chronological position in the chat stream.
            if (window.ErrorHandler && typeof window.ErrorHandler.renderErrorCard === 'function') {
                history.forEach(msg => {
                    if (!msg || msg.role !== 'error') return;
                    const errAnchorId = msg.id || '';
                    if (!errAnchorId) return;
                    const anchor = chatContainer.querySelector(
                        '.eh-error-anchor[data-error-anchor="' + CSS.escape(errAnchorId) + '"]'
                    );
                    if (!anchor || !anchor.parentNode) return;
                    // Reconstruct the classified-error shape that
                    // renderErrorCard expects. The backend persisted
                    // error_payload in the entry per the
                    // js/ui/error-handler.js:228 classifyError schema;
                    // pass it through with a stable id derived from the
                    // chat-entry id so dedup-by-id (CARD_PREFIX + id)
                    // works when the immediate-render path and the
                    // poll-render path both mount the same error.
                    const payload = msg.error_payload || {};
                    const classified = {
                        id: errAnchorId,
                        code: payload.code || 'UNKNOWN',
                        severity: payload.severity || 'persistent',
                        message: payload.message || msg.message || 'Unknown error',
                        detail: payload.detail || payload.message || '',
                        retryable: payload.retryable === true,
                        operation: payload.operation || 'stream',
                        httpStatus: payload.status != null ? payload.status : null,
                        maxAttempts: 0,
                        backoff: []
                    };
                    // Render into the anchor's parent so post-mount
                    // positioning matches the placeholder slot, then
                    // remove the anchor itself.
                    const parent = anchor.parentNode;
                    const card = window.ErrorHandler.renderErrorCard(
                        classified, null, parent
                    );
                    // renderErrorCard appends to the container's end;
                    // move it to the anchor's slot so chronological
                    // position is preserved.
                    if (card && card.parentNode === parent) {
                        parent.insertBefore(card, anchor);
                    }
                    parent.removeChild(anchor);

                    // Sprint 12.7 Failure-Persistence -- dismiss-on-disk
                    // wiring. The existing renderErrorCard dismiss button
                    // only removes the card from the DOM; without backing
                    // it with a backend delete, the entry survives in
                    // chat-history JSON and the NEXT pollHistory tick
                    // re-mounts the card (LA-reported 2026-05-22 after
                    // the initial persistence hotfix-omega landed).
                    //
                    // Strategy: clone the dismiss button to strip the
                    // original (DOM-only) click listener, then attach a
                    // wrapper that posts /api/chat/dismiss-error FIRST
                    // and removes the DOM only after the backend
                    // confirms the entry is gone. This eliminates the
                    // race where pollHistory could re-fetch the chat
                    // (still containing the error entry) between the
                    // immediate fade-out and the backend write.
                    const dismissBtn = card && card.querySelector('.eh-dismiss-btn');
                    if (dismissBtn) {
                        const fresh = dismissBtn.cloneNode(true);
                        dismissBtn.parentNode.replaceChild(fresh, dismissBtn);
                        const dismissMsgId = errAnchorId;
                        fresh.addEventListener('click', async function () {
                            fresh.disabled = true;
                            try {
                                await fetch('/api/chat/dismiss-error', {
                                    method: 'POST',
                                    headers: { 'Content-Type': 'application/json' },
                                    body: JSON.stringify({
                                        chat: state.currentChat,
                                        msg_id: dismissMsgId,
                                    }),
                                });
                            } catch (e) {
                                // Backend dismiss failed; surface in console
                                // but proceed with the DOM removal so the
                                // user is not stuck with an undismissable
                                // card. The entry remains on disk until a
                                // subsequent successful dismiss.
                                if (typeof console !== 'undefined' && console.warn) {
                                    console.warn(
                                        '[Failure-Persistence] dismiss-error POST failed:',
                                        e
                                    );
                                }
                            }
                            if (card && card.parentNode) {
                                card.style.opacity = '0';
                                card.style.transform = 'translateY(-4px)';
                                card.style.transition = 'opacity 150ms, transform 150ms';
                                setTimeout(function () {
                                    if (card.parentNode) {
                                        card.parentNode.removeChild(card);
                                    }
                                }, 160);
                            }
                            // Reset the fingerprint so the next pollHistory
                            // tick unconditionally rebuilds; the backend
                            // now has one fewer entry, the fingerprint
                            // changes, the swap fires, this walk runs
                            // again, and the deleted entry is no longer in
                            // the history payload so no anchor is emitted.
                            lastHistoryFingerprint = null;
                        });
                    }
                });
            }

            // Hotfix-10 (Defect C): per-path staleness walk.
            //
            // The backend's revert_last operation pops the LATEST FileEditRecord
            // for a (session_id, path) tuple. If the chat history shows two
            // edits on the same path, clicking Revert on the OLDER card would
            // silently revert the NEWER edit's effect (LIFO/UI-affordance
            // mismatch). This walk runs in DOM order over every .fdc-root that
            // carries a data-fdc-path, builds path -> latest-element via
            // last-write-wins, and flags every non-latest card with
            // data-fdc-stale="true" so the matching CSS rule disables the
            // revert affordance + the click guard in file-diff-card.js
            // short-circuits programmatic activation. Cards already in
            // data-fdc-state="reverted" are skipped by the latest-tracker
            // because their edit has been undone -- the next-most-recent card
            // on that path is then the active edit on disk and reverts to
            // active state.
            if (typeof window.applyDiffCardStaleness === 'function') {
                window.applyDiffCardStaleness(chatContainer);
            }

            restoreOpenThoughtAccordions(chatContainer, openThoughtKeys);

            if (state.isFirstLoad) {
                // First load: scroll to bottom so user sees latest messages
                if (window.ScrollManager) window.ScrollManager.scrollToBottom(true);
                else chatContainer.scrollTop = chatContainer.scrollHeight;
                state.isFirstLoad = false;
            } else {
                // Subsequent updates: a reader stays on their message, a
                // person at the bottom follows, and the badge logic runs.
                if (window.ScrollManager) {
                    window.ScrollManager.restoreReadingPosition(readingPosition);
                    window.ScrollManager.onContentAdded();
                } else {
                    chatContainer.scrollTop = prevScrollTop;
                }
            }

            // Phase 21: Inject Copy/Apply action bars on code blocks
            if (window.CodeActions) window.CodeActions.injectAll(chatContainer);

            // Phase 22: Bind diff viewer Accept/Reject actions
            if (window.DiffViewer) window.DiffViewer.bindDiffActions(chatContainer);

            // Refresh Context Wheel when pollHistory detects new messages
            // (e.g. user messages + AI replies sent from another window).
            // Streams started in this window already refresh via onDelta/onDone
            // handlers, but messages from elsewhere bypass those code paths.
            // Uses debounced call (5s cooldown) to avoid excessive API calls.
            if (typeof window.refreshContextWheel === 'function') window.refreshContextWheel();
        }

    } catch (error) {
        console.error('Poll failed:', error);

        // Phase 27 M5: Auto-retry with exponential backoff + reconnecting indicator
        if (window.ErrorHandler) {
            const classified = window.ErrorHandler.classifyError(error, null, 'pollHistory');
            if (classified.retryable) {
                try {
                    await window.ErrorHandler.withRetry(
                        async () => {
                            const h = await API.getChatHistory(state.currentChat, 1, { failSilently: true });
                            if (statusIndicator) statusIndicator.setConnected();
                            else if (hasStatusUi) updateConnectionStatusFallback(true);
                            return h;
                        },
                        {
                            maxRetries: 3,
                            onRetry: (attempt, max) => {
                                if (statusIndicator) statusIndicator.setReconnecting(attempt, max);
                            }
                        }
                    );
                    return; // Retry succeeded, exit
                } catch (_retryErr) {
                    // All retries exhausted -- fall through to disconnected
                    console.error('Poll retry exhausted:', _retryErr);
                }
            }
        }

        if (statusIndicator) statusIndicator.setDisconnected(error.message);
        else if (hasStatusUi) updateConnectionStatusFallback(false, error.message);
    }
}
