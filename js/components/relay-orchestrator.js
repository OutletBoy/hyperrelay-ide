// ==========================================
// T6.8c: RELAY ORCHESTRATOR
// Extracted from index.html inline script
// Phase 17/31/32: AI-to-AI relay system, context toggles, auto-trigger
// ==========================================

import { actions as _stateActions } from '../core/state.js';
import { rebuildStreamClient } from '../services/rebuild_stream_client.js';
import { keyPoolHandlers } from '../features/streaming/handlers/key-pool.js';
import { stopController } from '../features/streaming/stop-controller.js';

// ========================================
// State Variables (moved from index.html)
// ========================================

// Smart Context Injection - Toggles for sharing context with external AIs.
// Sprint 12.7 HOTFIX-context-toggle-persist (LA verbatim 2026-05-22:
// "all options within the chat window should remain as they were upon
// refresh or server restart/crash"): read initial values from
// localStorage; default to true only when the key is null (fresh
// install).  Survives refresh via localStorage; survives server restart
// via session_state.json (POST /api/ide/state on toggle below).
function _readBoolLS(key, fallback) {
    try {
        const v = localStorage.getItem(key);
        if (v === null) return fallback;
        return v === 'true';
    } catch (_e) {
        return fallback;
    }
}
let includeFileTree = _readBoolLS('includeFileTree', true);   // Share project structure
let includeActiveFile = _readBoolLS('includeActiveFile', true); // Share currently open file

// Phase 17: Relay toggle
let relayEnabled = true;  // Enabled by default

let currentRelayAgentId = null;  // PHASE 4.8.24: Track active relay agent for tool continuations

// ========================================
// Reactive State Exposures (Object.defineProperty)
// ========================================
Object.defineProperty(window, 'includeFileTree', {
    get: () => includeFileTree,
    set: (v) => { includeFileTree = v; },
    configurable: true
});

Object.defineProperty(window, 'includeActiveFile', {
    get: () => includeActiveFile,
    set: (v) => { includeActiveFile = v; },
    configurable: true
});

Object.defineProperty(window, 'relayEnabled', {
    get: () => relayEnabled,
    set: (v) => { relayEnabled = v; },
    configurable: true
});

// T6.8b bridge: expose for tool-execution.js module access
Object.defineProperty(window, 'currentRelayAgentId', {
    get: () => currentRelayAgentId,
    set: (v) => { currentRelayAgentId = v; },
    configurable: true
});

// ========================================
// Functions
// ========================================

// Toggle context sharing options.  Persists to localStorage (refresh
// survival) and POSTs to /api/ide/state (server-restart survival via
// session_state.json mirror in server/engine/control_plane.py).
function toggleContextOption(option) {
    if (option === 'tree') {
        includeFileTree = !includeFileTree;
        const btn = document.getElementById('toggle-tree');
        btn.className = includeFileTree
            ? 'bg-green-600 text-white text-xs px-2 py-1 rounded transition-all flex items-center space-x-1'
            : 'bg-gray-600 text-gray-300 text-xs px-2 py-1 rounded transition-all flex items-center space-x-1';
        window.showToast(includeFileTree ? '📂 File tree enabled' : '📂 File tree disabled', 'success');
        try { localStorage.setItem('includeFileTree', includeFileTree ? 'true' : 'false'); } catch (_e) { /* non-fatal */ }
        fetch('/api/ide/state', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ include_file_tree: includeFileTree }) }).catch(function () { });
    } else if (option === 'file') {
        includeActiveFile = !includeActiveFile;
        const btn = document.getElementById('toggle-file');
        btn.className = includeActiveFile
            ? 'bg-green-600 text-white text-xs px-2 py-1 rounded transition-all flex items-center space-x-1'
            : 'bg-gray-600 text-gray-300 text-xs px-2 py-1 rounded transition-all flex items-center space-x-1';
        window.showToast(includeActiveFile ? ' Active file enabled' : ' Active file disabled', 'success');
        try { localStorage.setItem('includeActiveFile', includeActiveFile ? 'true' : 'false'); } catch (_e) { /* non-fatal */ }
        fetch('/api/ide/state', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ include_active_file: includeActiveFile }) }).catch(function () { });
    }
}

function toggleRelay() {
    relayEnabled = !relayEnabled;
    const btn = document.getElementById('toggle-relay');
    btn.className = relayEnabled
        ? 'bg-amber-600 text-white text-xs px-2 py-1 rounded transition-all flex items-center space-x-1'
        : 'bg-gray-600 text-gray-300 text-xs px-2 py-1 rounded transition-all flex items-center space-x-1';
    window.showToast(relayEnabled ? ' Relay enabled - AIs can summon each other' : ' Relay disabled - AIs cannot summon each other', 'success');

    // Save to localStorage
    localStorage.setItem('relayEnabled', relayEnabled ? 'true' : 'false');

    // HOTFIX 2026-05-22 (relay-agent-echo): record the current target-selector
    // value as the expected agent echo BEFORE posting to the server.  The
    // server's set_relay_state broadcasts a bridge_state_delta carrying its
    // snapshot of {chat, mode, relay, agent}; if its agent has drifted from
    // the IDE's selector, the remote-state-sync._applyRemoteState would
    // re-apply the server's stale agent to the selector and silently swap
    // the user's model.  Recording the current selector value as a self-write
    // suppresses that re-apply for the 3000ms _selfWriteWindow.
    try {
        if (typeof window.__hrRecordSelfAgentWrite === 'function') {
            const sel = document.getElementById('target-selector');
            const currentAgent = sel ? sel.value : '';
            if (currentAgent) window.__hrRecordSelfAgentWrite(currentAgent);
        }
    } catch (_err) { /* non-fatal */ }

    // Phase 29 Bug Fix: Push live relay state to backend (stops mid-chain handoffs)
    fetch('/api/relay/state', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled: relayEnabled })
    }).catch(function (err) { console.warn('[Relay State] Failed to sync:', err); });
    // Persist to server-side session state (shared state sync across windows)
    fetch('/api/ide/state', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ relay: relayEnabled }) }).catch(function () { });
}

// Phase 17: Load relay toggle state from localStorage on startup
function loadRelaySettings() {
    const saved = localStorage.getItem('relayEnabled');
    if (saved !== null) {
        relayEnabled = saved === 'true';
        const btn = document.getElementById('toggle-relay');
        if (btn) {
            btn.className = relayEnabled
                ? 'bg-amber-600 text-white text-xs px-2 py-1 rounded transition-all flex items-center space-x-1'
                : 'bg-gray-600 text-gray-300 text-xs px-2 py-1 rounded transition-all flex items-center space-x-1';
        }
    }

    // Sprint 12.7 HOTFIX-context-toggle-visual-on-boot (LA-reported
    // regression 2026-05-22): localStorage already round-trips the
    // includeFileTree / includeActiveFile values into the module vars
    // at declaration time (lines 24-25), but the toggle buttons stayed
    // visually green on page load even when the persisted value was
    // false.  Sync the button class to match the actual var state here
    // so the visual state matches the persisted state on first render.
    const treeBtn = document.getElementById('toggle-tree');
    if (treeBtn) {
        treeBtn.className = includeFileTree
            ? 'bg-green-600 text-white text-xs px-2 py-1 rounded transition-all flex items-center space-x-1'
            : 'bg-gray-600 text-gray-300 text-xs px-2 py-1 rounded transition-all flex items-center space-x-1';
    }
    const fileBtn = document.getElementById('toggle-file');
    if (fileBtn) {
        fileBtn.className = includeActiveFile
            ? 'bg-green-600 text-white text-xs px-2 py-1 rounded transition-all flex items-center space-x-1'
            : 'bg-gray-600 text-gray-300 text-xs px-2 py-1 rounded transition-all flex items-center space-x-1';
    }
}

// ================================================================
// oneengine-a: the page's own [!slug] text scan is gone. It handed the next
// turn to the old engine (its relay trigger route, which the server now
// refuses -- server/routes/one_engine.py). The new engine reads [!slug]
// itself (server/engine_rebuild/handoff_dispatcher.py) and sends a handoff
// frame, which handleRebuildHandoff below turns into the next agent's turn;
// a page scan as well would start that turn a second time. The two entry
// points stay, as no-ops, for their callers (auto-pilot.js, file-actions.js,
// editor-pane.js).
// ================================================================
async function checkManualRelayTrigger(_messageId) {
    return undefined;
}

async function processMessageForRelay(_msgDiv, _messageId, _cause) {
    return undefined;
}

// ================================================================
// REBUILD ENGINE HANDOFF BRIDGE (Sprint 2 Slice 2)
// Consumes HandoffEvent frames emitted by the rebuild SSE stream.
// Slice 3 owns wiring this into the full rebuild-engine flow path.
// The existing pre-scan path (processMessageForRelay) is UNTOUCHED.
// ================================================================

/**
 * Process a HandoffEvent from the rebuild engine stream.
 *
 * Blocked events are logged and discarded; unblocked events are translated
 * into the target agent's turn on the new engine (_runRebuildHandoffFollowup).
 *
 * @param {object} context  - Binding context: { msgDiv, messageId, textContent }
 * @param {object} event    - HandoffEvent payload from rebuild_stream_client.js
 */
function handleRebuildHandoff(context, event) {
    if (!event) return;

    // Relay toggle gate: when the user has disabled relay in this chat,
    // the server-side dispatcher still admits the hop (because the Rebuild
    // loop doesn't know about the UI toggle), so we defensively reject the
    // event here before the follow-up POST fires.  Matches the existing
    // relayEnabled guards in processMessageForRelay / checkManualRelayTrigger.
    if (typeof window !== 'undefined' && window.relayEnabled === false) {
        console.log('[Relay-Rebuild] relay disabled by user -- dropping handoff event for', event.target_slug || '(no target)');
        try {
            if (typeof window.appendRelayChipToDom === 'function') {
                window.appendRelayChipToDom({
                    action: 'blocked',
                    fromAgent: event.source_slug || 'agent',
                    toAgent: event.target_slug || 'unknown',
                    relayTag: event.target_slug ? `[!${event.target_slug}]` : null,
                    reason: 'relay_disabled',
                });
            }
        } catch (_chipErr) { /* non-fatal */ }
        return;
    }

    if (event.blocked) {
        console.warn(
            '[Relay-Rebuild] dispatcher refused handoff:',
            event.block_reason || '(no reason given)',
            '| source:', event.source_slug, '-> target:', event.target_slug
        );
        try {
            if (typeof window.appendRelayChipToDom === 'function') {
                window.appendRelayChipToDom({
                    action: 'blocked',
                    fromAgent: event.source_slug || 'agent',
                    toAgent: event.target_slug || 'unknown',
                    relayTag: event.target_slug ? `[!${event.target_slug}]` : null,
                    reason: event.block_reason || 'blocked',
                });
            }
        } catch (_chipErr) { /* non-fatal */ }
        return;
    }

    const targetSlug = event.target_slug || '';
    const targetAgentId = event.target_agent_id || '';
    if (!targetSlug || !targetAgentId) {
        console.warn('[Relay-Rebuild] handoff missing target fields, skipping:', event);
        return;
    }

    const chainDisplay = Array.isArray(event.chain) && event.chain.length
        ? event.chain.join(' -> ')
        : targetSlug;
    console.log(`[Relay-Rebuild] ${event.source_slug || 'agent'} -> ${targetSlug} (chain: ${chainDisplay})`);

    // Visual badge: the Rebuild dispatcher has already committed the
    // admission server-side (session.metadata mutated during the source
    // stream).  The follow-up POST below drives the target agent's turn --
    // no admission re-run, no Stable trigger endpoint.
    try {
        if (typeof window.appendRelayChipToDom === 'function') {
            window.appendRelayChipToDom({
                action: 'executed',
                fromAgent: event.source_slug || 'agent',
                toAgent: targetSlug,
                relayTag: `[!${targetSlug}]`,
            });
        }
    } catch (_chipErr) {
        console.warn('[Relay-Rebuild] chip render failed (non-fatal):', _chipErr);
    }

    // Defer the follow-up POST until after:
    //   1. the source stream's turn_complete -> onDone releases state.isStreaming
    //   2. the server's _persist_assistant_response writes the source's reply
    //      to chat.json (happens in handle_stream after run_sse_loop returns,
    //      but before the HTTP response body fully closes).
    // A short delay avoids racing the target stream against disk persistence
    // for the source turn it will reload as history.
    stopController.later(() => {   // stopall-b: a Stop before it fires means the hop never starts
        _runRebuildHandoffFollowup(targetAgentId, targetSlug, event);
    }, 120);
}

/**
 * Fire the follow-up rebuild stream for the target agent.
 *
 * Builds a dedicated streaming bubble, re-engages the poll-history lock,
 * and consumes the SSE stream directly through rebuildStreamClient
 * (/api/engine-rebuild/chat) -- the one network contract, the one engine.
 *
 * Chained handoffs (A->B->C) compose naturally: the target's onHandoff
 * callback recurses into handleRebuildHandoff, which schedules its own
 * deferred follow-up.
 */
async function _runRebuildHandoffFollowup(targetAgentId, targetSlug, sourceEvent) {
    // Re-engage the pollHistory lock for the target stream's duration.
    // The source stream's onDone released it when turn_complete arrived.
    try {
        if (_stateActions && typeof _stateActions.setStreaming === 'function') {
            _stateActions.setStreaming(true);
        }
        if (typeof window.setStreamingState === 'function') {
            window.setStreamingState(true);
        }
    } catch (_lockErr) {
        console.warn('[Relay-Rebuild] stream-lock engage failed (non-fatal):', _lockErr);
    }

    const chatHistoryEl = document.getElementById('chat-history');
    if (!chatHistoryEl) {
        console.error('[Relay-Rebuild] chat-history container missing; aborting follow-up');
        _releaseStreamingLock();
        return;
    }

    const bubbleId = 'rebuild-handoff-' + Date.now() + '-' + Math.floor(Math.random() * 1000);
    // FIX2 (2026-07-20 handoff-stream-liveness): data-live-stream marks this
    // bubble as actively streaming so poll-history.js's GC never collects it
    // mid-stream; cleared in onDone/onError below once the target's own
    // stream finalizes.
    //
    // 2026-07-21 handoff-bubble-width-FIX: align the streaming-time bubble to the
    // CANONICAL turn shape (js/ui/chat-render.js buildTurnShell / js/features/
    // history-poller.js shell path) so it streams at the SAME width + horizontal
    // position as the final server-rendered turn that replaces it. ROOT CAUSE of
    // the prior narrow/off-centered live stream: the outer was a bare <div> (no
    // .chat-turn, so it missed .chat-turn's `padding:16px 20px` width container --
    // js/components/chat-turn.css) AND the content wrapper carried `pl-7 w-full`,
    // which tripped the legacy overflow guard
    //   #chat-history .pl-7 { max-width: calc(100% - 28px) }  (styles/chat.css:44)
    // -- capping the body to (W-28) and indenting it 28px while the header sat
    // flush at x=0, so the streamed text rendered NARROWER than, and misaligned
    // with, the final .chat-turn body (which is a symmetric 20px inset). FIX BY
    // CONSTRUCTION: outer is now an <article class="chat-turn ..."
    // data-role="assistant"> and the streamed content lives in a .chat-body
    // wrapper (no pl-7/w-full) -- IDENTICAL width context to the final turn.
    // Retained verbatim: the handoff header (spinner + agent name + badge + time),
    // data-live-stream="1" (poll GC liveness marker), data-msg-id, and the legacy
    // .ai-message/.ai-msg/.chat-message classes (queried by app.js, bootstrap.js,
    // code-actions.js, message-affordances.js -- see grep at fix time). The bottom
    // StreamingWave is still mounted by _mountHandoffWave onto
    // .handoff-stream-content's PARENT (now .chat-body) -- keep-last contract intact.
    const bubbleHtml = `
        <article id="${bubbleId}" class="chat-turn chat-message ai-msg ai-message relative group" data-role="assistant" data-msg-id="${bubbleId}" data-live-stream="1">
            <div class="flex items-center space-x-2 mb-1">
                <div class="w-5 h-5 rounded bg-blue-500 flex items-center justify-center text-[10px] text-white">
                    <i class="fa-solid fa-arrows-rotate animate-spin"></i>
                </div>
                <span class="relay-agent-name text-xs text-blue-400 font-bold">${targetSlug}</span>
                <span class="handoff-badge text-[10px] px-2 py-0.5 bg-cyan-900/50 border border-cyan-500/50 text-cyan-300 rounded-full">
                    <i class="fa-solid fa-right-left mr-1"></i>Handoff via [!${targetSlug}]
                </span>
                <span class="text-[10px] text-gray-600">${new Date().toLocaleTimeString()}</span>
            </div>
            <div class="chat-body">
                <div class="handoff-stream-content text-sm text-gray-200 leading-relaxed space-y-2"></div>
            </div>
        </article>
    `;
    chatHistoryEl.insertAdjacentHTML('beforeend', bubbleHtml);
    if (typeof window.scrollToBottom === 'function') window.scrollToBottom();

    const bubbleEl = document.getElementById(bubbleId);
    const contentDiv = bubbleEl ? bubbleEl.querySelector('.handoff-stream-content') : null;

    // 2026-07-20 handoff-wave-indicator: mount the shared bottom StreamingWave
    // (.streaming-meta) so a relay-handoff turn shows the SAME "AI is working"
    // indicator every primary Rebuild turn shows (js/ui/streaming-renderer.js).
    // Guarded like the primary pipeline (`window.StreamingWave &&`). Destroyed
    // at BOTH finalize sites (onDone + onError) below -- every path that clears
    // data-live-stream also destroys the wave, so no completed OR failed handoff
    // leaves a live indicator. Replaces the removed vestigial header span.
    _mountHandoffWave(bubbleEl);

    let thoughtDiv = null;
    let thoughtStartTime = null;
    let sawText = false;
    let sawError = false;

    // The pool's line, seam, rollback and card on the hop, as on the main stream. The hop's text
    // writer keeps the renderer's flush/resume contract (key-pool.js textSegments): text after a
    // seam, a line or a thought opens a new segment after it; a rollback takes only the dropped
    // attempt's segments. Plan: docs/PLANS/ide-seats-in-the-loop/2026-10-30-keypool-c2c-the-relay-hop-keeps-order.md
    const kp = { contentDiv, fullText: '', rawFullText: '', streamRenderer: null, activeTools: {}, activeAgentId: targetAgentId };
    kp.streamRenderer = keyPoolHandlers.textSegments(kp, 'handoff-text-content');

    const callbacks = {
        onText: (chunk) => {
            if (!chunk || !contentDiv) return;
            sawText = true;
            kp.streamRenderer.write(chunk);
            if (typeof window.scrollToBottom === 'function') window.scrollToBottom();
        },
        onThoughtStart: () => {
            if (!contentDiv) return;
            thoughtStartTime = Date.now();
            const thoughtHtml = `
                <details class="thought-accordion bg-slate-800/50 border border-slate-700 rounded-lg my-2 overflow-hidden animate-pulse" open>
                    <summary class="flex items-center gap-2 px-3 py-2 cursor-pointer hover:bg-slate-700/50 text-xs text-gray-400">
                        <i class="fa-solid fa-brain text-purple-400"></i>
                        <span class="thought-label">Thinking...</span>
                        <span class="thought-duration text-gray-600 ml-auto"></span>
                    </summary>
                    <div class="thought-content px-3 py-2 text-xs text-gray-500 border-t border-slate-700/50 whitespace-pre-wrap max-h-48 overflow-y-auto"></div>
                </details>
            `;
            contentDiv.insertAdjacentHTML('beforeend', thoughtHtml);
            thoughtDiv = contentDiv.lastElementChild;   // the one just added
        },
        onThoughtUpdate: (chunk) => {
            if (!chunk || !thoughtDiv) return;
            const tc = thoughtDiv.querySelector('.thought-content');
            if (tc) {
                tc.textContent += chunk;
                tc.scrollTop = tc.scrollHeight;
            }
        },
        onThoughtEnd: () => {
            if (!thoughtDiv) return;
            const duration = thoughtStartTime
                ? ((Date.now() - thoughtStartTime) / 1000).toFixed(1)
                : '0.0';
            const label = thoughtDiv.querySelector('.thought-label');
            const durSpan = thoughtDiv.querySelector('.thought-duration');
            if (label) label.textContent = `Thought for ${duration}s`;
            if (durSpan) durSpan.textContent = `${duration}s`;
            thoughtDiv.classList.remove('animate-pulse');
            thoughtDiv.removeAttribute('open');
            thoughtDiv = null;
        },
        // A model call starts after each tool result (key-pool.js header), so a drop of the next
        // call rolls back only to here -- the text shown before the tool stays (keypool-c2c fix 2).
        onToolResult: () => keyPoolHandlers.checkpoint(kp),
        onHandoff: (nestedEvent) => {
            // Chain composition: the target's response itself contained a
            // [!slug] tag that the Rebuild dispatcher admitted on the wire.
            // Recurse -- the nested handleRebuildHandoff call will schedule
            // its own deferred follow-up against a fresh bubble.
            handleRebuildHandoff({}, nestedEvent);
        },
        onError: (err) => {
            sawError = true;
            console.error('[Relay-Rebuild] target stream error:', err);
            if (bubbleEl) bubbleEl.removeAttribute('data-live-stream');
            _destroyHandoffWave(bubbleEl);
            if (typeof window.showToast === 'function') {
                const msg = (err && err.message) ? err.message : String(err);
                window.showToast(`Handoff to ${targetSlug} failed: ${msg}`, 'error');
            }
        },
        onDone: () => {
            if (bubbleEl) bubbleEl.removeAttribute('data-live-stream');
            _destroyHandoffWave(bubbleEl);

            _releaseStreamingLock();

            // Reconcile after a short delay to let chat.json persistence land.
            setTimeout(() => {
                if (typeof window.pollHistory === 'function') {
                    try { window.pollHistory(true); } catch (_err) { /* noop */ }
                }
            }, 100);

            if (sawText && !sawError && typeof window.playNotificationSound === 'function') {
                try { window.playNotificationSound(); } catch (_sndErr) { /* noop */ }
            }
        },
    };

    keyPoolHandlers.checkpoint(kp);
    const hop = keyPoolHandlers.clearWaitingOnEvents(kp, Object.assign({}, callbacks, keyPoolHandlers.callbacks(kp)));
    try {
        console.log(`[Relay-Rebuild] POST /api/engine-rebuild/chat agent_id=${targetAgentId} chat=${window.currentChat}`);
        await rebuildStreamClient.sendMessage(
            'Picking up the handoff. Continue the team\'s work based on the conversation above.',
            [],
            {
                agent_id: targetAgentId,
                chat: window.currentChat || 'default.json',
                engine_mode: 'rebuild',
                stream: true,
                relayEnabled: window.relayEnabled !== false,
            },
            hop
        );
    } catch (err) {
        console.error('[Relay-Rebuild] follow-up POST threw:', err);
        if (callbacks.onError) callbacks.onError(err);
        _releaseStreamingLock();
    } finally {
        keyPoolHandlers.teardown(kp);   // every way the hop ends: end, Stop, error
    }
}

function _releaseStreamingLock() {
    try {
        if (_stateActions && typeof _stateActions.setStreaming === 'function') {
            _stateActions.setStreaming(false);
        }
        if (typeof window.setStreamingState === 'function') {
            window.setStreamingState(false);
        }
    } catch (_err) { /* noop */ }
}

/**
 * Mount the shared streaming wave (.streaming-meta) as the LAST child of a
 * Rebuild handoff bubble's content wrapper -- the same "AI is working"
 * indicator the primary Rebuild pipeline shows (js/ui/streaming-renderer.js).
 * Consumes window.StreamingWave; never edits it. Returns the wave element, or
 * null when the component is absent or the bubble structure is missing.
 *
 * Keep-last mechanism (BY CONSTRUCTION -- no MutationObserver re-anchor): the
 * wave is appended to the WRAPPER that holds .handoff-stream-content, NOT into
 * .handoff-stream-content itself. Every streamed block (text segments
 * .handoff-text-content, thought accordions, key-pool lines and the card) is
 * appended INTO .handoff-stream-content; nothing is ever
 * appended straight into the wrapper, so the wave stays the wrapper's -- and
 * thus the bubble's -- visual bottom for the whole stream. (The primary
 * pipeline needs a re-anchor observer only because tool/approval cards append
 * directly into its container; this bubble has no such path.)
 */
function _mountHandoffWave(bubbleEl) {
    if (!bubbleEl || !window.StreamingWave) return null;
    const contentEl = bubbleEl.querySelector('.handoff-stream-content');
    const wrapEl = contentEl ? contentEl.parentNode : null;
    if (!wrapEl) return null;
    const wave = window.StreamingWave.build();
    wrapEl.appendChild(wave);
    return wave;
}

/**
 * Tear down a handoff bubble's streaming wave. Idempotent: a no-op when the
 * component is absent or no wave is mounted. Called at BOTH finalize sites
 * (onDone + onError) -- every path that clears data-live-stream destroys the
 * wave, so a completed OR failed handoff never leaves a live indicator behind.
 */
function _destroyHandoffWave(bubbleEl) {
    if (!bubbleEl || !window.StreamingWave) return;
    const wave = bubbleEl.querySelector('.streaming-meta');
    if (wave) window.StreamingWave.destroy(wave);
}

/**
 * Bind relay context to handleRebuildHandoff, returning a single-argument
 * callback suitable for the rebuild stream client's onHandoff slot.
 *
 * Usage:
 *   callbacks.onHandoff = bindRebuildHandoff({ msgDiv, messageId, textContent });
 *
 * @param {object} context - { msgDiv, messageId, textContent }
 * @returns {function}
 */
function bindRebuildHandoff(context) {
    return (event) => handleRebuildHandoff(context, event);
}

// ========================================
// Window Exposures (for cross-module access)
// ========================================
window.toggleContextOption = toggleContextOption;
window.toggleRelay = toggleRelay;
window.loadRelaySettings = loadRelaySettings;
window.checkManualRelayTrigger = checkManualRelayTrigger;
window.processMessageForRelay = processMessageForRelay;
window.handleRebuildHandoff = handleRebuildHandoff;

// ========================================
// ES6 Exports
// ========================================
export {
    toggleContextOption,
    toggleRelay,
    loadRelaySettings,
    checkManualRelayTrigger,
    processMessageForRelay,
    handleRebuildHandoff,
    bindRebuildHandoff,
};
