/**
 * External Stream Handler
 * Extracted from index.html (T6.8d Module 1)
 * 
 * Connects to /api/agent/v1/subscribe (Stream Broker) and renders
 * chat streams started outside this window (heartbeat, another IDE
 * window such as the phone) in the IDE in real-time.
 * The IDE sees live streaming regardless of who sent the message.
 * 
 * Converted from IIFE to ES6 module. Top-level state replaces
 * var declarations inside the IIFE closure.
 */
'use strict';
import { actions } from '../core/state.js';
import { renderApprovalCardHtml } from './approval-card.js';
import { buildTurnShell, modelOf } from '../ui/chat-render.js';
import { onBrokerOpen } from './external-stream-reconnect.js';
// ── State ──────────────────────────────────────────────────────
let eventSource = null;
let extBubbleId = null;
let extContentDiv = null;
let extRenderer = null;
let extThoughtDiv = null;
let extFullText = '';
let extStreamSource = '';  // Track stream origin ('heartbeat' | other | '') across events
const RECONNECT_DELAY = 3000;
let lastHandoffTs = 0;  // Dedup guard for handoff/agent_change double-fire
// ── Utilities ──────────────────────────────────────────────────
function isIDEStreaming() {
    const indicators = document.querySelectorAll('.streaming-indicator:not(.hidden)');
    return indicators.length > 0;
}
function escHtml(s) {
    return String(s || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}
function wrapAtMentionsExt(html) {
    return html.replace(/@([\w\-./\\]+\.\w+)/g,
        '<span class="at-mention-link" data-file="$1">@$1</span>');
}
function getBoundHeartbeatChat(data) {
    return (data && (data.heartbeat_chat_file || data.chat_file)) || '';
}
// ── B.2: Supervisor Chat Window bridge ────────────────────────
function _routeToScw(type, data) {
    if (window._supervisorChatBridge && typeof window._supervisorChatBridge.route === 'function') {
        try { window._supervisorChatBridge.route(type, data); } catch (_) { }
    }
}
// ── Connection ─────────────────────────────────────────────────
function connect() {
    if (eventSource) { try { eventSource.close(); } catch (_) { } }
    eventSource = new EventSource('/api/agent/v1/subscribe');
    eventSource.onopen = onBrokerOpen;   // a reopen tells the page to catch up
    eventSource.onerror = function () {
        // EventSource auto-reconnects; just log
        console.warn('📡 [ExtStream] Connection error, auto-reconnecting...');
    };
    // Named SSE event listeners
    const types = [
        'start', 'text_delta', 'delta',
        'thought_start', 'thought_delta', 'thought_end',
        'tool_start', 'tool_delta', 'tool_end', 'tool_result',
        'done', 'error', 'staging_flush',
        'agent_change', 'agent_done', 'handoff',
        'approval_required', 'tool_auto_approved', 'stream_active', 'heartbeat',
        'heartbeat_status', 'heartbeat_task_update', 'heartbeat_session_summary', 'heartbeat_error',
        'bridge_state_snapshot', 'bridge_state_delta', 'bridge_command_ack',
        'autopilot_review_ready', 'autopilot_task_update', 'autopilot_merged', 'autopilot_rejected', 'autopilot_error',
        'orchestra_started', 'orchestra_stopped', 'orchestra_decision', 'orchestra_cycle',
        'orchestra_error', 'orchestra_supervisor_token',
        'orchestra_worker_dispatch', 'orchestra_worker_token', 'orchestra_worker_complete', 'orchestra_worker_interrupted',
        'orchestra_escalation', 'orchestra_escalation_resolved',
        'orchestra_user_message', 'orchestra_supervisor_reply',
        'chatsync', 'roster_order', 'roster_changed'  // TODO: EXTRACT
    ];
    for (let i = 0; i < types.length; i++) {
        (function (type) {
            eventSource.addEventListener(type, function (e) {
                try {
                    const data = JSON.parse(e.data);
                    routeEvent(type, data);
                } catch (_) { }
            });
        })(types[i]);
    }
}
// ── Event Router ───────────────────────────────────────────────
function routeEvent(type, data) {
    const isHeartbeatBeatMarker = !!(data && data.heartbeat_timeline_visibility === 'marker');
    switch (type) {
        case 'start': onStart(data); break;
        case 'text_delta':
        case 'delta': onText(data); break;
        case 'thought_start': onThoughtStart(data); break;
        case 'thought_delta': onThoughtUpdate(data); break;
        case 'thought_end': onThoughtEnd(data); break;
        case 'tool_start': onToolStart(data); break;
        case 'tool_end': onToolEnd(data); break;
        case 'done': onDone(data); break;
        case 'error': onError(data); break;
        case 'staging_flush': onStagingFlush(data); break;
        case 'agent_change':
        case 'handoff':
            // Phase 2A: Track active role for V2 orchestra panel indicator
            if (window._orchestraV2Enabled && window._orchestraSupervisorAgentId) {
                var _isSup = (data.agent_id === window._orchestraSupervisorAgentId
                           || data.agent_name === window._orchestraSupervisorAgentId);
                window._orchestraCurrentRole = _isSup ? 'supervisor' : 'worker';
                window._orchestraCurrentAgentName = data.agent_name || data.agent_id || '';
                // Trigger panel refresh so role indicator updates
                if (typeof window.refreshOrchestraPanel === 'function') {
                    window.refreshOrchestraPanel();
                }
            }
            onHandoff(data);
            break;
        case 'chatsync':
            if (window.ChatSync && typeof window.ChatSync.applyEvent === 'function') {
                window.ChatSync.applyEvent(data);
            }
            break;
        case 'bridge_state_snapshot':
        case 'bridge_state_delta':
        case 'bridge_command_ack':
        case 'roster_order':  // the saved model order: every model list redraws (rosterdrag)
        case 'roster_changed':  // TODO: EXTRACT (modeldefaults-a)
            emitBridgeMirrorEvent(type, data);  // -> document event 'hyperrelay:<type>'
            break;
        case 'agent_done':
            // Per-agent completion chime during handoff chains
            if (typeof window.playNotificationSound === 'function') {
                try { window.playNotificationSound(); } catch (_) { }
            }
            break;
        case 'heartbeat_status':
        case 'heartbeat_task_update':
        case 'heartbeat_session_summary':
        case 'heartbeat_error':
        case 'heartbeat_beat_summary':
            if (type === 'heartbeat_beat_summary' && !isHeartbeatBeatMarker) break;
            emitExternalStreamEvent(type, data);
            break;
        case 'tool_result':
            // PHASE 5.1 FIX: Render inline when external stream is active
            // to keep tool results grouped in the assistant bubble.
            // BUG-13 FIX: When the IDE is streaming (Auto/Code/Semi-Auto),
            // streaming-engine.js handles these events. Do NOT dispatch to
            // external-stream-heartbeat.js or they appear as separate bubbles.
            if (extBubbleId && extContentDiv) {
                onToolResult(data);
            } else if (!window.isSending && !isIDEStreaming()) {
                emitExternalStreamEvent(type, data);
            }
            break;
        case 'approval_required':
            if (extBubbleId && extContentDiv) {
                onApprovalRequired(data);
            } else if (!window.isSending && !isIDEStreaming()) {
                emitExternalStreamEvent(type, data);
            }
            break;
        case 'tool_auto_approved':
            // BUG-15.4 Flaw 2: Render inline audit badge on broker path
            if (extBubbleId && extContentDiv) {
                onToolAutoApproved(data);
            } else if (!window.isSending && !isIDEStreaming()) {
                emitExternalStreamEvent(type, data);
            }
            break;
        case 'autopilot_review_ready':
        case 'autopilot_task_update':
        case 'autopilot_merged':
        case 'autopilot_rejected':
        case 'autopilot_error':
            if (typeof window._handleAutopilotSSE === 'function') {
                window._handleAutopilotSSE(type, data);
            }
            break;
        case 'orchestra_started':
        case 'orchestra_error':
        case 'orchestra_escalation':
        case 'orchestra_escalation_resolved':
        case 'orchestra_user_message':
            // Forward to panel (status refresh) AND worker stream (chat cards — Slice 08 + B.4)
            if (typeof window._handleOrchestraSSE === 'function') {
                window._handleOrchestraSSE(type, data);
            }
            if (window._orchestraWorkerStream && typeof window._orchestraWorkerStream.handleEvent === 'function') {
                window._orchestraWorkerStream.handleEvent(type, data);
            }
            // B.2: Mirror to floating Supervisor Chat Window
            _routeToScw(type, data);
            break;
        case 'orchestra_cycle':
            // Forward to panel (status refresh) always
            if (typeof window._handleOrchestraSSE === 'function') {
                window._handleOrchestraSSE(type, data);
            }
            // V2: Suppress worker stream rendering — supervisor streams in main chat
            if (!window._orchestraV2Enabled) {
                if (window._orchestraWorkerStream && typeof window._orchestraWorkerStream.handleEvent === 'function') {
                    window._orchestraWorkerStream.handleEvent(type, data);
                }
            }
            // B.2: Mirror to floating Supervisor Chat Window
            _routeToScw(type, data);
            break;
        case 'orchestra_supervisor_token':
            // V2: Suppress — supervisor tokens already stream in main chat
            if (!window._orchestraV2Enabled) {
                if (window._orchestraWorkerStream && typeof window._orchestraWorkerStream.handleEvent === 'function') {
                    window._orchestraWorkerStream.handleEvent(type, data);
                }
            }
            // B.2: Stream to floating Supervisor Chat Window
            _routeToScw(type, data);
            break;
        case 'orchestra_decision':
        case 'orchestra_stopped':
            // Forward to both panel (status refresh) and worker stream (lifecycle cards)
            if (typeof window._handleOrchestraSSE === 'function') {
                window._handleOrchestraSSE(type, data);
            }
            if (window._orchestraWorkerStream && typeof window._orchestraWorkerStream.handleEvent === 'function') {
                window._orchestraWorkerStream.handleEvent(type, data);
            }
            // B.2: Mirror to floating Supervisor Chat Window
            _routeToScw(type, data);
            break;
        case 'orchestra_worker_dispatch':
        case 'orchestra_worker_token':
        case 'orchestra_worker_complete':
        case 'orchestra_worker_interrupted':
            // V2: Suppress worker stream cards — workers render in main chat
            if (!window._orchestraV2Enabled) {
                if (window._orchestraWorkerStream && typeof window._orchestraWorkerStream.handleEvent === 'function') {
                    window._orchestraWorkerStream.handleEvent(type, data);
                }
            }
            // Panel status updates (non-token) always forwarded
            if (type !== 'orchestra_worker_token' && typeof window._handleOrchestraSSE === 'function') {
                window._handleOrchestraSSE(type, data);
            }
            // B.2: Mirror to floating Supervisor Chat Window
            _routeToScw(type, data);
            break;
        case 'orchestra_supervisor_reply':
            // B.5 isolation: popup chat handles replies via direct fetch.
            // No broadcast is emitted — this case is kept as a no-op guard.
            break;
        case 'heartbeat':
        case 'stream_active':
        case 'tool_delta':
            break; // Handled by pollHistory reconciliation
    }
}
function emitBridgeMirrorEvent(type, payload) {
    try {
        document.dispatchEvent(new CustomEvent('hyperrelay:' + type, { detail: payload || {} }));
    } catch (_) { }
}
function emitExternalStreamEvent(type, payload) {
    try {
        const boundHeartbeatChat = getBoundHeartbeatChat(payload);
        if (payload && payload.stream_source === 'heartbeat' && boundHeartbeatChat && window.currentChat && boundHeartbeatChat !== window.currentChat) return;
        document.dispatchEvent(new CustomEvent('hyperrelay:external_stream_event', { detail: { type: type, payload: payload || {} } }));
    } catch (_) { }
}
// ── Start: External stream detected ─────────────────────────
function onStart(data) {
    if (data && data.session_id) {
        window.activeAgenticSessionId = data.session_id;
        try { localStorage.setItem('lastAgenticSessionId', data.session_id); } catch (_) { }
    }

    // Skip if IDE already has an active stream or we're already handling one
    if (isIDEStreaming() || extBubbleId) return;

    const userMessage = data.user_message || '';
    const boundHeartbeatChat = getBoundHeartbeatChat(data);
    if (data && data.stream_source === 'heartbeat' && boundHeartbeatChat && window.currentChat && boundHeartbeatChat !== window.currentChat) return;

    const chatHistory = document.getElementById('chat-history');
    if (!chatHistory) return;

    console.log('📡 [ExtStream] External stream detected:', data.agent_name);

    // PHASE 9.8: Lock pollHistory to prevent innerHTML replacement
    // from destroying the streaming bubble we're about to create.
    // setStreamingState toggles buttons; actions.setStreaming locks the poll guard.
    actions.setStreaming(true);

    // NOTE: We intentionally do NOT call pollHistory(true) here.
    // The user message is already persisted to disk via /api/send.
    // Calling pollHistory(true) would start an async fetch whose
    // innerHTML replacement races with the streaming bubble below,
    // destroying it. The onDone reconciliation poll loads everything.
    //
    // Instead, inject a lightweight user-message bubble so the user
    // sees their message immediately. onDone's pollHistory
    // will replace it with the full server-rendered version.
    //
    // DEDUP: pollHistory may have already rendered this user message
    // (race between /api/send persistence and stream start). Check
    // the last user bubble in the DOM — if it matches, skip injection.
    if (userMessage) {
        const existingUserBubbles = chatHistory.querySelectorAll('.user-msg .msg-body');
        const lastUserBody = existingUserBubbles.length > 0
            ? existingUserBubbles[existingUserBubbles.length - 1]
            : null;
        const lastUserText = lastUserBody ? (lastUserBody.textContent || '').trim() : '';
        const needsUserBubble = lastUserText !== userMessage.trim();

        if (needsUserBubble) {
            const userBubbleHtml =
                '<div class="chat-message user-msg" data-ext-temp="1">' +
                '<div class="flex justify-between items-center mb-1">' +
                '<span class="text-xs font-bold text-gray-400">User</span>' +
                '</div>' +
                '<div class="text-sm text-gray-200 leading-relaxed msg-body">' +
                wrapAtMentionsExt(escHtml(userMessage).replace(/\n/g, '<br>')) +
                '</div>' +
                '</div>';
            chatHistory.insertAdjacentHTML('beforeend', userBubbleHtml);
        }
    }

    // ── AI streaming bubble (Sprint 12.7 C1: chat-turn block layout) ──
    extBubbleId = 'ext-stream-' + Date.now();
    const agentName = data.agent_name || 'AI';
    extStreamSource = (data && data.stream_source) || '';
    const sourceLabel = extStreamSource === 'heartbeat' ? 'heartbeat' : 'remote';
    const providerLabel = agentName + ' · ' + sourceLabel;  // modelname: + the model when the event names it
    const { article: streamArticle, body: streamBody } = buildTurnShell(
        'assistant', providerLabel, null, true, extBubbleId, modelOf(data)
    );
    streamArticle.id = extBubbleId;
    const streamContentDiv = document.createElement('div');
    streamContentDiv.className = 'stream-content';
    streamBody.appendChild(streamContentDiv);
    chatHistory.appendChild(streamArticle);

    const bubbleEl = streamArticle;
    extContentDiv = streamContentDiv;
    extFullText = '';
    extThoughtDiv = null;

    // Streaming markdown renderer
    if (window.StreamingMarkdownRenderer && extContentDiv) {
        extRenderer = window.StreamingMarkdownRenderer.create(extContentDiv);
    }

    // Show stop button (actions.setStreaming already called above)
    if (typeof window.setStreamingState === 'function') window.setStreamingState(true);
    lastHandoffTs = 0;  // Reset handoff dedup for this stream

    // A stream from elsewhere (another device or window) follows only a
    // person at the bottom; one reading above gets the badge (chatscroll).
    if (window.ScrollManager) window.ScrollManager.onContentAdded();
    else chatHistory.scrollTop = chatHistory.scrollHeight;

    // Typing indicator
    if (window.ScrollManager) window.ScrollManager.showTypingIndicator();
}

// ── Text delta ──────────────────────────────────────────────
function onText(data) {
    if (!extBubbleId || !extContentDiv) return;

    // DOM resilience: if pollHistory replaced innerHTML, our extContentDiv
    // is detached. Detect this and attempt recovery from the live DOM.
    if (!document.body.contains(extContentDiv)) {
        const liveBubble = document.getElementById(extBubbleId);
        if (liveBubble) {
            extContentDiv = liveBubble.querySelector('.stream-content');
            if (!extContentDiv) return;
        } else {
            return;  // Bubble was destroyed; wait for pollHistory reconciliation
        }
    }

    const chunk = data.chunk || data.text || '';
    if (!chunk) return;

    // Dismiss typing indicator on first text
    if (window.ScrollManager && extFullText === '') {
        window.ScrollManager.hideTypingIndicator();
    }

    extFullText += chunk;

    if (extRenderer) {
        extRenderer.appendDelta(chunk);
    } else {
        const span = document.createElement('span');
        span.textContent = chunk;
        extContentDiv.appendChild(span);
    }
    if (window.ScrollManager) window.ScrollManager.onContentAdded();
}

// ── Thought accordion ───────────────────────────────────────
function onThoughtStart() {
    if (!extBubbleId || !extContentDiv) return;
    if (extRenderer) extRenderer.flush();

    const details = document.createElement('details');
    details.className = 'thought-accordion bg-slate-800/50 border border-slate-700 rounded-lg my-2 overflow-hidden';
    details.open = true;
    details.dataset.thoughtStart = Date.now();
    details.innerHTML =
        '<summary class="flex items-center gap-2 px-3 py-2 cursor-pointer hover:bg-slate-700/50 text-xs text-gray-400">' +
        '<i class="fa-solid fa-brain text-purple-400"></i>' +
        '<span class="thought-label">Thinking...</span>' +
        '<span class="thought-duration text-gray-600 ml-auto"></span>' +
        '<i class="fa-solid fa-chevron-down text-gray-600 transition-transform"></i>' +
        '</summary>' +
        '<div class="thought-body thought-content px-3 py-2 text-xs text-gray-500 border-t border-slate-700/50 whitespace-pre-wrap max-h-48 overflow-y-auto"></div>';
    extContentDiv.appendChild(details);
    details.classList.add('animate-pulse');
    extThoughtDiv = details.querySelector('.thought-body');
    if (extRenderer) extRenderer.resume();
}

function onThoughtUpdate(data) {
    if (!extThoughtDiv) return;
    const chunk = data.chunk || data.text || '';
    if (chunk) extThoughtDiv.textContent += chunk;
    if (window.ScrollManager) window.ScrollManager.onContentAdded();
}

function onThoughtEnd(data) {
    if (!extThoughtDiv) return;
    const details = extThoughtDiv.closest('details');
    if (details) {
        const durationMs = data.duration_ms;
        const duration = durationMs ? (durationMs / 1000).toFixed(1)
            : (details.dataset.thoughtStart
                ? ((Date.now() - parseInt(details.dataset.thoughtStart, 10)) / 1000).toFixed(1)
                : '0');
        const label = details.querySelector('.thought-label');
        const dur = details.querySelector('.thought-duration');
        if (label) label.textContent = 'Thought for ' + duration + 's';
        if (dur) dur.textContent = duration + 's';
        delete details.dataset.thoughtStart;
        details.classList.remove('animate-pulse');
        details.open = false;
    }
    extThoughtDiv = null;
}

// ── Tool cards (simplified) ─────────────────────────────────
function onToolStart(data) {
    if (!extBubbleId || !extContentDiv) return;
    if (extRenderer) extRenderer.flush();

    const toolName = escHtml(data.tool || data.name || 'tool');
    const uxVerb = escHtml(data.ux_verb || 'Running');
    const callId = data.id || ('ext-tool-' + Date.now());

    const html =
        '<div id="' + callId + '" class="tool-card mb-2 border bg-gray-800/50 border-gray-700 rounded p-2">' +
        '<div class="flex items-center gap-2 text-xs text-gray-300">' +
        '<i class="fa-solid fa-cog text-purple-400 fa-spin tool-spinner"></i>' +
        '<span class="font-bold opacity-80">' + uxVerb + '</span>' +
        '<span class="font-mono text-gray-500">' + toolName + '</span>' +
        '</div>' +
        '</div>';
    extContentDiv.insertAdjacentHTML('beforeend', html);
    if (extRenderer) extRenderer.resume();
    if (window.ScrollManager) window.ScrollManager.onContentAdded();
}

function onToolEnd(data) {
    const callId = data.id || data.call_id;
    if (!callId) return;
    const card = document.getElementById(callId);
    if (card) {
        const spinner = card.querySelector('.tool-spinner');
        if (spinner) {
            spinner.classList.remove('fa-spin', 'fa-cog');
            spinner.classList.add('fa-check', 'text-green-400');
        }
    }
}

// ── Tool result (inline rendering) ──────────────────────────
function onToolResult(data) {
    if (!extBubbleId || !extContentDiv) return;
    if (!data) return;

    const callId = String(data.call_id || data.id || '');

    // Staged tool with diff → render DiffViewer widget inline,
    // replacing the small spinner card from onToolStart.
    if (data.diff && data.staged && window.DiffViewer && typeof window.DiffViewer.renderDiffWidget === 'function') {
        if (extRenderer) extRenderer.flush();

        const sessionId = window.activeAgenticSessionId || '';
        const diffHtml = window.DiffViewer.renderDiffWidget(
            data.diff,
            callId,
            sessionId,
            {
                staged: true,
                sessionId: sessionId,
                filepath: data.staged_filepath || data.filepath || (data.diff && data.diff.filepath) || '',
                callId: callId,
            }
        );

        if (diffHtml) {
            // Replace the tool card created by onToolStart
            const toolCard = callId ? document.getElementById(callId) : null;
            if (toolCard && extContentDiv.contains(toolCard)) {
                toolCard.outerHTML = diffHtml;
            } else {
                extContentDiv.insertAdjacentHTML('beforeend', diffHtml);
            }

            // Bind diff actions (accept/reject/undo buttons)
            const bubbleEl = document.getElementById(extBubbleId);
            if (bubbleEl && window.DiffViewer && typeof window.DiffViewer.bindDiffActions === 'function') {
                window.DiffViewer.bindDiffActions(bubbleEl);
            }
        }

        if (extRenderer) extRenderer.resume();
        if (window.ScrollManager) window.ScrollManager.onContentAdded();
        return;
    }

    // Non-staged tool result → just mark the tool card as complete
    if (callId) {
        const card = document.getElementById(callId);
        if (card) {
            const spinner = card.querySelector('.tool-spinner');
            if (spinner) {
                spinner.classList.remove('fa-spin', 'fa-cog');
                spinner.classList.add('fa-check', 'text-green-400');
            }
        }
    }
}

// ── Tool auto-approved badge (inline rendering) ───────────
function onToolAutoApproved(data) {
    if (!extBubbleId || !extContentDiv) return;
    if (!data) return;
    if (extRenderer) extRenderer.flush();

    const toolName = escHtml(data.tool || 'tool');
    const params = data.params || {};
    // Extract meaningful target from params
    let target = params.path || params.file_path || params.file
        || params.directory || params.query || params.title
        || params.key || params.name || '';
    if (!target && params.command) {
        target = String(params.command).length > 60
            ? String(params.command).substring(0, 57) + '...'
            : String(params.command);
    }
    target = escHtml(target);
    const label = target ? toolName + ' \u2192 ' + target : toolName;

    const html =
        '<div class="auto-approved-badge flex items-center gap-1.5 text-xs text-amber-400/80 bg-amber-900/15 border border-amber-700/20 rounded px-2 py-1 my-1 font-mono">' +
        '<i class="fa-solid fa-bolt text-amber-500" style="font-size:10px"></i>' +
        '<span>Auto-approved: <strong>' + label + '</strong></span>' +
        '</div>';
    extContentDiv.insertAdjacentHTML('beforeend', html);

    if (extRenderer) extRenderer.resume();
    if (window.ScrollManager) window.ScrollManager.onContentAdded();
}

// ── Approval required (inline rendering) ────────────────────
function onApprovalRequired(data) {
    if (!extBubbleId || !extContentDiv) return;
    if (extRenderer) extRenderer.flush();

    const sessionId = window.activeAgenticSessionId || '';
    const html = renderApprovalCardHtml({ ...data, session_id: sessionId });
    if (html) {
        extContentDiv.insertAdjacentHTML('beforeend', html);
    }

    if (extRenderer) extRenderer.resume();
    if (window.ScrollManager) window.ScrollManager.onContentAdded();
}

// ── Handoff ─────────────────────────────────────────────────
// Creates a NEW bubble for each agent in a handoff chain so
// responses appear as individual messages with proper thinking
// bubbles — one bubble per agent, as in a stream started in this window.
function onHandoff(data) {
    if (!extBubbleId || !extContentDiv) return;

    // Dedup: both 'handoff' and 'agent_change' events fire for the same
    // handoff. Ignore the second call if it arrives within 500ms.
    const now = Date.now();
    if (now - lastHandoffTs < 500) return;
    lastHandoffTs = now;

    const toAgent = escHtml(data.to_agent || data.agent_name || data.agent_slug || 'Agent');
    const fromAgent = escHtml(data.previous_agent || data.from_agent || 'AI');

    // 1. Finalize the CURRENT bubble (previous agent's response)
    if (extRenderer) {
        extRenderer.finalize();
        extRenderer.destroy();
        extRenderer = null;
    }

    // Remove streaming indicator from old bubble
    const oldBubble = document.getElementById(extBubbleId);
    if (oldBubble) {
        const indicator = oldBubble.querySelector('.streaming-indicator');
        if (indicator) indicator.classList.add('hidden');
    }

    // Reset thought state for clean new agent
    extThoughtDiv = null;

    // 2. Insert a handoff divider in the chat history
    const chatHistory = document.getElementById('chat-history');
    if (!chatHistory) return;

    const dividerHtml =
        '<div class="ext-stream-divider flex items-center justify-center my-2 gap-2">' +
        '<div class="flex-1 h-px bg-blue-500/20"></div>' +
        '<span class="text-[10px] text-blue-400/60 flex items-center gap-1">' +
        '<i class="fa-solid fa-arrow-right-arrow-left"></i> ' + fromAgent + ' \u2192 ' + toAgent +
        '</span>' +
        '<div class="flex-1 h-px bg-blue-500/20"></div>' +
        '</div>';
    chatHistory.insertAdjacentHTML('beforeend', dividerHtml);

    // 3. Create a NEW bubble for the incoming agent
    extBubbleId = 'ext-stream-' + Date.now();
    extFullText = '';
    const streamHtml =
        '<div id="' + extBubbleId + '" class="ai-message chat-message ai-msg relative group" data-msg-id="' + extBubbleId + '">' +
        '<div class="flex items-center justify-between mb-1">' +
        '<div class="flex items-center gap-2">' +
        '<div class="w-5 h-5 rounded bg-purple-500 flex items-center justify-center text-[10px] text-white">' +
        '<i class="fa-solid fa-robot"></i>' +
        '</div>' +
        '<span class="text-xs text-purple-400 font-bold">' + toAgent + '</span>' +
        '<span class="text-[10px] text-gray-600">' + new Date().toLocaleTimeString() + '</span>' +
        '<span class="text-[10px] bg-cyan-600/80 text-white px-1.5 py-0.5 rounded font-bold">' + (extStreamSource === 'heartbeat' ? '\ud83e\udeb4 Heartbeat' : '\ud83d\udcf1 Remote') + '</span>' +
        '<span class="streaming-indicator text-xs text-cyan-400 animate-pulse flex items-center gap-1">\u25cf streaming</span>' +
        '</div>' +
        '</div>' +
        '<div class="text-sm text-gray-300 space-y-2 pl-7 w-full">' +
        '<div class="stream-content"></div>' +
        '</div>' +
        '</div>';
    chatHistory.insertAdjacentHTML('beforeend', streamHtml);

    const bubbleEl = document.getElementById(extBubbleId);
    extContentDiv = bubbleEl ? bubbleEl.querySelector('.stream-content') : null;

    // 4. Create a new streaming renderer for the new bubble
    if (window.StreamingMarkdownRenderer && extContentDiv) {
        extRenderer = window.StreamingMarkdownRenderer.create(extContentDiv);
    }

    // Follow only a person at the bottom (chatscroll), as at stream start.
    if (window.ScrollManager) window.ScrollManager.onContentAdded();
    else chatHistory.scrollTop = chatHistory.scrollHeight;
}

// ── Done: Finalize + reconcile ──────────────────────────────
function onDone(data) {
    if (!extBubbleId) return;
    console.log('📡 [ExtStream] Stream done');

    // Finalize renderer
    if (extRenderer) {
        extRenderer.finalize();
        extRenderer.destroy();
        extRenderer = null;
    }

    // Hide streaming indicator
    const streamEl = document.getElementById(extBubbleId);
    if (streamEl) {
        const indicator = streamEl.querySelector('.streaming-indicator');
        if (indicator) indicator.classList.add('hidden');
    }

    // Resume pollHistory + show send button
    actions.setStreaming(false);
    if (typeof window.setStreamingState === 'function') window.setStreamingState(false);

    // Notification sound
    if (typeof window.playNotificationSound === 'function') {
        try { window.playNotificationSound(); } catch (_) { }
    }

    // Refresh file tree (files may have been created/modified)
    if (typeof window.loadFileTree === 'function') window.loadFileTree();

    // Reconcile with server — pollHistory replaces streaming DOM
    // with the final persisted content for full fidelity
    setTimeout(function () {
        if (typeof window.pollHistory === 'function') window.pollHistory(true);
    }, 100);

    // Reset state
    extBubbleId = null;
    extContentDiv = null;
    extFullText = '';
    extStreamSource = '';
    extThoughtDiv = null;
}

// ── Error ───────────────────────────────────────────────────
function onError(data) {
    if (!extBubbleId || !extContentDiv) return;
    const msg = escHtml(data.message || data.error || 'Unknown error');
    extContentDiv.insertAdjacentHTML('beforeend',
        '<div class="text-red-500 mt-2 text-sm">Error: ' + msg + '</div>');
    onDone(data);
}

// ── Staging flush (auto-accept) ─────────────────────────────
function onStagingFlush(data) {
    // CRITICAL: Cache staging flush data UNCONDITIONALLY before the DOM
    // event dispatch. emitExternalStreamEvent has a Heartbeat chat guard
    // that may filter the event, but the cache MUST be populated so
    // _reconcileWidgetStates can re-apply after pollHistory re-renders.
    const undoMap = (data && data.undo_map) || {};
    const undoMapByCallId = (data && data.undo_map_by_call_id) || {};
    const acceptedRecords = Array.isArray(data && data.accepted_records) ? data.accepted_records : [];

    if (!window._stagingFlushData) window._stagingFlushData = {};
    for (const [key, meta] of Object.entries(undoMap)) {
        window._stagingFlushData[key] = meta;
    }
    if (!window._stagingFlushDataByCallId) window._stagingFlushDataByCallId = {};
    for (const [callId, meta] of Object.entries(undoMapByCallId)) {
        if (callId) window._stagingFlushDataByCallId[callId] = meta;
    }
    if (typeof window._persistStagingFlush === 'function') window._persistStagingFlush();

    // Attempt immediate widget flipping (widgets may already be in DOM)
    if (window.DiffViewer && typeof window.DiffViewer.markAutoAccepted === 'function') {
        const stagedWidgets = document.querySelectorAll('.diff-widget.diff-staged[data-staging-filepath]');
        if (acceptedRecords.length > 0) {
            for (const rec of acceptedRecords) {
                const recFilepath = rec.filepath || '';
                const recCallId = rec.call_id || rec.checkpoint_msg_id || '';
                const recUndoMeta =
                    (recCallId && undoMapByCallId[recCallId]) ||
                    (recFilepath && undoMap[recFilepath]) ||
                    rec || {};
                stagedWidgets.forEach(function (w) {
                    const acceptBtn = w.querySelector('.diff-accept-btn');
                    const rejectBtn = w.querySelector('.diff-reject-btn');
                    const widgetCallId =
                        (acceptBtn && acceptBtn.dataset ? acceptBtn.dataset.callId : '') ||
                        (rejectBtn && rejectBtn.dataset ? rejectBtn.dataset.callId : '');
                    const widgetFilepath = w.getAttribute('data-staging-filepath') || '';
                    if ((recCallId && widgetCallId === recCallId) || (!recCallId && recFilepath && widgetFilepath === recFilepath)) {
                        window.DiffViewer.markAutoAccepted(w, recUndoMeta);
                    }
                });
            }
        }
    }

    // Forward to external-stream-heartbeat ONLY for heartbeat streams.
    // Foreground streams (auto/semiauto/code) also broadcast staging_flush via the
    // broker, but the heartbeat handler must not intercept them — it would show
    // the wrong "in Heartbeat from X" toast and double-accept the widgets.
    if (data && data.stream_source === 'heartbeat') {
        emitExternalStreamEvent('staging_flush', data);
    }

    const count = data.accepted_count || 0;
    if (count > 0 && typeof window.loadFileTree === 'function') {
        window.loadFileTree();
    }
}

// ── Force Finalize (Stop support) ────────────────────────────
// Called by stopGeneration() to immediately kill the active
// external stream bubble. After this, incoming broker events
// are silently dropped because extBubbleId is null.
function forceFinalize() {
    if (!extBubbleId) return;
    console.log('📡 [ExtStream] Force finalize (stop requested)');

    // PATH A (DORMANT, INSUFFICIENT) — manual browser test 2026-04-29 confirmed
    // this fix alone does NOT persist the partial response across refresh; the
    // bug requires additional cancel-path handling at the agent_loop / persister
    // boundary. Full fix routes to Sprint 4 Phase F integration (Path C). This
    // POST is left in place per LA authorization (fire-and-forget; not causing
    // instability) so Phase F can build on top rather than re-derive from scratch.
    if (extFullText && extFullText.trim()) {
        const agentId = window.currentStreamingAgentId || 'AI';
        fetch('/api/save_partial', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                chat: window.currentChat || 'default.json',
                content: extFullText,
                agent_id: agentId,
                agent_name: agentId,
                model: agentId,
            }),
        }).catch(function (err) {
            console.warn('[ExtStream] save_partial failed:', err);
        });
    }

    // Finalize renderer
    if (extRenderer) {
        try { extRenderer.finalize(); } catch (_) { }
        try { extRenderer.destroy(); } catch (_) { }
        extRenderer = null;
    }

    // Hide streaming indicator
    const streamEl = document.getElementById(extBubbleId);
    if (streamEl) {
        const indicator = streamEl.querySelector('.streaming-indicator');
        if (indicator) indicator.classList.add('hidden');
    }

    // Unlock pollHistory + reset UI
    actions.setStreaming(false);
    if (typeof window.setStreamingState === 'function') window.setStreamingState(false);

    // Reset state so subsequent broker events are silently dropped
    extBubbleId = null;
    extContentDiv = null;
    extFullText = '';
    extStreamSource = '';
    extThoughtDiv = null;

    // Reconcile with server after a short delay
    setTimeout(function () {
        if (typeof window.pollHistory === 'function') window.pollHistory(true);
    }, 300);
}

// ── Initialize ──────────────────────────────────────────────
// ES6 modules are deferred — DOM is ready at execution time.
// Use setTimeout to match original 2s delay for broker readiness.
setTimeout(function () { connect(); }, 2000);

// Expose for debugging + stop integration (stopall-b: the Stop reads source + bubble to pick a stop route)
window._externalStreamHandler = { connect, forceFinalize, source: () => extStreamSource, bubble: () => extBubbleId,
    isConnected: () => !!eventSource && eventSource.readyState !== EventSource.CLOSED, isActive: () => !!extBubbleId };

console.log('✅ [T6.8d] External stream handler module loaded');

// ES6 exports for testing
export { connect, routeEvent, isIDEStreaming, RECONNECT_DELAY, forceFinalize };
