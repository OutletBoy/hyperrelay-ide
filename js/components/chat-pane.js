// js/components/chat-pane.js
// T6.4a: Chat send path extracted from index.html
// Covers: state vars, setStreamingState, abortAllStreams, handleStreamingComplete,
//         stopGeneration, pollUntilSessionComplete, updatePinpalsStatus,
//         approveAgentTool, rejectAgentTool, sendMessage
// stopall-b: Stop is js/features/streaming/stop-controller.js; stopGeneration only calls it.

import { stopController } from '../features/streaming/stop-controller.js';

// ---- State variables (exposed on window for cross-module access) ----
window.isSending = false;  // Prevent duplicate sends
window.currentAbortController = null;  // For canceling ongoing requests
window.currentStreamingBubbleId = null;  // PHASE 35 BUG FIX: Track current streaming bubble
window.currentStreamingAgentId = null;  // PHASE 35 BUG FIX: Track current streaming agent

// PHASE 35.7 (B6 FIX): Module-level tracking for proper partial save
window.currentStreamingAgentName = null;  // Display name (e.g., "Claude Sonnet 4.5")
window.currentStreamingAgentSlug = null;  // Slug/ID (e.g., "claude-sonnet")
window.currentStreamingContentArray = [];  // Structured content array for partial saves

let pageStreaming = false;   // the last setStreamingState() flag: this page's own stream

/**
 * PHASE 35.6: Toggle between send/stop button visibility
 * @param {boolean} isStreaming - true to show stop button, false to show send button
 */
function setStreamingState(isStreaming) {
    pageStreaming = !!isStreaming;
    paintStop();
}

function paintStop() {
    const sendBtn = document.getElementById('send-btn');
    const stopBtn = document.getElementById('stop-btn');
    const input = document.getElementById('prompt-input');

    // phonesend-3: Send and the text box stay usable while an answer
    // arrives (a send then steers it). Stop shows beside Send until the
    // chat's answer has ended on the server (chatsync turn_ended), not just
    // this page's own stream -- and (stopall-e) while the page has any AI
    // work of the chat running (a tool continuation, a shell report).
    const answering = pageStreaming || !stopController.isIdle()
        || !!(window.ChatSync && window.ChatSync.isTurnInFlight && window.ChatSync.isTurnInFlight());
    if (sendBtn) {
        sendBtn.classList.remove('hidden');
        sendBtn.disabled = false;
    }
    if (input) input.disabled = false;
    if (stopBtn) stopBtn.classList.toggle('hidden', !answering);
    if (!answering) stopController.releaseButton();   // the next answer gets a fresh Stop
}

/**
 * PHASE 35.7 Bug C: Unified Abort Function
 * Aborts ALL active streaming controllers and resets UI state.
 * Single source of truth for abort logic - used by stopGeneration, switchChat, createChat.
 * @param {Object} options - Configuration options
 * @param {boolean} options.silent - If true, don't show toast notification (default: false)
 * @param {string} options.source - Caller identifier for logging (default: 'ABORT')
 * @returns {boolean} - True if any streams were aborted
 */
function abortAllStreams(options = {}) {
    const { silent = false, source = 'ABORT' } = options;
    let abortedAny = false;

    // Kill external stream handler (broker EventSource) — idempotent, no-ops if
    // no active bubble. This ensures chat switches, mode switches, and stop all
    // tear down the streaming bubble and drop subsequent broker events.
    if (window._externalStreamHandler && typeof window._externalStreamHandler.forceFinalize === 'function') {
        window._externalStreamHandler.forceFinalize();
    }

    // Abort main streaming controller
    if (window.currentAbortController) {
        console.log(`[${source}] Aborting main stream`);
        window.currentAbortController.abort();
        window.currentAbortController = null;
        abortedAny = true;
    }

    // Reset all streaming state flags
    setStreamingState(false);
    window.isWaitingForAI = false;
    window.isSending = false;

    // Clear tracking variables
    window.currentStreamingBubbleId = null;
    window.currentStreamingAgentId = null;

    // Remove any lingering loading indicators
    const loadingEl = document.getElementById('ai-loading');
    if (loadingEl) loadingEl.remove();

    // Dismiss "AI is thinking..." typing indicator (managed by ScrollManager,
    // separate from #ai-loading). Shown on stream start, normally dismissed on
    // first text chunk — but if abort fires before any text arrives, it persists.
    if (window.ScrollManager && typeof window.ScrollManager.hideTypingIndicator === 'function') {
        window.ScrollManager.hideTypingIndicator();
    }

    return abortedAny;
}

/**
 * PHASE 35.7 Bug D: Unified Completion Handler
 * Handles ALL streaming completion scenarios with guaranteed cleanup.
 * @param {Object} options - Configuration options
 * @param {boolean} options.wasAborted - If true, stream was aborted by user (default: false)
 * @param {boolean} options.hasContent - If true, meaningful content was received (default: true)
 * @param {boolean} options.playChime - If true, play notification sound (default: true)
 * @param {string} options.source - Caller identifier for logging (default: 'COMPLETE')
 */
function handleStreamingComplete(options = {}) {
    const {
        wasAborted = false,
        hasContent = true,
        playChime = true,
        source = 'COMPLETE'
    } = options;

    console.log(`[${source}] Stream complete - wasAborted: ${wasAborted}, hasContent: ${hasContent}`);

    // Always reset state (guaranteed cleanup)
    setStreamingState(false);
    window.isWaitingForAI = false;
    window.isSending = false;
    window.currentAbortController = null;

    // Clear tracking
    window.currentStreamingBubbleId = null;
    window.currentStreamingAgentId = null;

    // Play notification if appropriate
    if (playChime && hasContent && !wasAborted && audioNotificationsEnabled) {
        playNotificationSound();
    }

    // Refresh history to ensure UI is in sync
    pollHistory(true);

    // Refresh context wheel if available
    if (window.contextWheel) {
        window.contextWheel.refresh(currentChat);
    }
}

/**
 * The Stop button (and Esc, the hover tray, the kebab, the keys card). stopall-b: one call -- every
 * stream, hop, relay step and outside stream of the chat ends at once, from any page (the server is
 * told by chat id). Resolves { ok } once the server has heard (the keys card reads it).
 */
function stopGeneration() {
    console.log('[STOP] User requested stop');
    return stopController.stopAll().done;
}

// A Stop also tears down this page's own stream state (the outside bubble, the old non-stream send).
stopController.onStop(() => abortAllStreams({ source: 'STOP' }));
// stopall-e: Stop (and Esc, which follows the button) shows while any AI work of the open chat runs.
stopController.onBusy(() => paintStop());

async function pollUntilSessionComplete(sessionId, agentId) {
    // Poll repeatedly until session state is IDLE or new messages appear
    // Backend tool execution + LLM call can take 10-30+ seconds
    console.log('[AGENT] 🔄 Starting poll loop for session:', sessionId);
    const startTime = Date.now();
    const maxWaitMs = 120000; // 2 minute max wait
    const pollInterval = 1500; // Poll every 1.5 seconds
    let lastMessageCount = lastHistory ? lastHistory.length : 0;

    // Show a loading indicator
    const approvalEl = document.querySelector('.approval-card[data-session-id="' + sessionId + '"]');
    let statusLine = approvalEl ? approvalEl.querySelector('.text-amber-300') : null;
    let dotCount = 0;

    while (Date.now() - startTime < maxWaitMs) {
        await new Promise(resolve => setTimeout(resolve, pollInterval));

        // Update visual feedback
        dotCount = (dotCount + 1) % 4;
        if (statusLine) {
            statusLine.textContent = 'Executing tool' + '.'.repeat(dotCount + 1);
        }

        // Poll history
        await pollHistory(true);

        // Check if new messages appeared
        const currentMessageCount = lastHistory ? lastHistory.length : 0;
        if (currentMessageCount > lastMessageCount) {
            console.log('[AGENT] ✅ New message detected! Poll complete.');
            showToast('✅ Tool execution complete', 'success');
            playNotificationSound();

            // Trigger Auto-Pilot on the new message
            if (lastHistory && lastHistory.length > 0) {
                const lastMsg = lastHistory[lastHistory.length - 1];
                const lastMsgId = lastMsg.id || `legacy_${lastHistory.length - 1}`;
                console.log('[AUTO-PILOT] Triggering for tool result message:', lastMsgId);
                stopController.later(() => runAutoPilot(lastMsgId), 200);   // stopall-b: a Stop cancels it
            }
            return;
        }

        // Also check session status
        try {
            const statusResp = await fetch('/api/agent/v1/status?session_id=' + sessionId);
            if (statusResp.ok) {
                const status = await statusResp.json();
                console.log('[AGENT] Session status:', status.state);
                if (status.state === 'IDLE') {
                    console.log('[AGENT] ✅ Session is IDLE. Doing final poll.');
                    await pollHistory(true);
                    showToast('✅ Tool execution complete', 'success');
                    playNotificationSound();
                    return;
                }
            }
        } catch (e) {
            console.warn('[AGENT] Status check failed:', e);
        }
    }

    console.warn('[AGENT] ⏰ Poll timeout after', maxWaitMs, 'ms');
    showToast('⚠️ Tool execution may still be running', 'warning');
    await pollHistory(true);
}

// Phase 1.8: Pinpals Liveness Indicator
function updatePinpalsStatus(state, details = "") {
    const statusEl = document.getElementById('ai-status-indicator');
    if (!statusEl) return;

    // Map state to verb
    const verbs = {
        'thought_start': 'Thinking...',
        'thought_delta': 'Thinking...',
        'text_delta': 'Gliding...',
        'tool_start': 'Working...',
        'tool_delta': 'Working...',
        'approval_required': 'Waiting for Approval...',
        'hand_off': 'Whisper...',
        'done': 'Delivered.',
        'error': 'Connection Interrupted.'
    };

    const dotClasses = {
        'thought_start': 'thinking',
        'thought_delta': 'thinking',
        'text_delta': 'gliding',
        'tool_start': 'working',
        'tool_delta': 'working',
        'approval_required': 'working',
        'hand_off': 'whisper',
        'done': 'done',
        'error': 'working' // Fail gracefully to netural
    };

    const verb = verbs[state] || 'Standby';
    const dotClass = dotClasses[state] || '';

    // Update DOM with simple fade
    statusEl.style.opacity = '0';
    setTimeout(() => {
        statusEl.innerHTML = `
            <span class="status-dot ${dotClass}"></span>
            <span class="status-text">${verb} ${details ? `(${details})` : ''}</span>
        `;
        statusEl.style.opacity = '1';
    }, 150);
}

// ================================================================
// Sprint 12.7 K2: File-Eye Chip State Sync
// ================================================================
// Mirrors window.includeActiveFile onto the #toggle-file chip's visual + a11y
// state (icon swap fa-eye <-> fa-eye-slash, aria-pressed, data-empty, label
// text, title/aria-label, sr-only aria-live announcement). The existing
// onclick="toggleContextOption('file')" path (relay-orchestrator.js) flips
// window.includeActiveFile synchronously and -- as legacy behavior -- rewrites
// chip.className with a Tailwind-only class string. The sync runs in the next
// microtask (setTimeout 0) to restore the K1 `chip chip-eye` class after the
// click. This preserves the existing call path without modifying relay-
// orchestrator.js (out of K2 declared territory).
function _syncFileChipVisual() {
    const chip = document.getElementById('toggle-file');
    if (!chip) return;
    const include = !!window.includeActiveFile;
    const hasOpenFile = !!(window.editorInstance &&
                          document.getElementById('active-tab-name')?.getAttribute('data-full-path'));

    // Restore K1 chip primitive class wiped by legacy toggleContextOption path.
    chip.className = 'chip chip-eye';
    chip.setAttribute('aria-pressed', String(include));
    chip.setAttribute('data-empty', String(!hasOpenFile));

    const icon = chip.querySelector('i');
    if (icon) {
        icon.className = include ? 'fa-regular fa-eye' : 'fa-regular fa-eye-slash';
    }

    const label = chip.querySelector('.chip-eye-label');
    if (label) {
        const activeName = document.getElementById('active-tab-name')?.textContent || 'no file';
        label.textContent = hasOpenFile ? activeName : 'no file';
    }

    chip.title = include
        ? 'Active file context included (click to exclude)'
        : 'Active file context excluded (click to include)';
    chip.setAttribute('aria-label', chip.title);

    _announceFileChip(include);
}

let _fileChipAnnouncer = null;
function _announceFileChip(include) {
    if (!_fileChipAnnouncer) {
        _fileChipAnnouncer = document.createElement('span');
        _fileChipAnnouncer.setAttribute('aria-live', 'polite');
        _fileChipAnnouncer.style.cssText = 'position:absolute;width:1px;height:1px;margin:-1px;clip:rect(0 0 0 0);overflow:hidden';
        document.body.appendChild(_fileChipAnnouncer);
    }
    _fileChipAnnouncer.textContent = include ? 'Active file context included.' : 'Active file context excluded.';
}

document.addEventListener('DOMContentLoaded', function () {
    const chip = document.getElementById('toggle-file');
    if (chip) {
        chip.addEventListener('click', function () {
            // toggleContextOption flips state synchronously; defer sync to next microtask
            setTimeout(_syncFileChipVisual, 0);
        });
    }
    _syncFileChipVisual();
});

document.addEventListener('hr:activeFileChanged', _syncFileChipVisual);

// ================================================================
// WINDOW EXPOSURE
// ================================================================
window.setStreamingState = setStreamingState;
window.abortAllStreams = abortAllStreams;
window.handleStreamingComplete = handleStreamingComplete;
window.stopGeneration = stopGeneration;
window.pollUntilSessionComplete = pollUntilSessionComplete;
window.updatePinpalsStatus = updatePinpalsStatus;
window._syncFileChipVisual = _syncFileChipVisual;

// ================================================================
// EXPORTS
// ================================================================
export {
    setStreamingState,
    abortAllStreams,
    handleStreamingComplete,
    stopGeneration,
    pollUntilSessionComplete,
    updatePinpalsStatus,
};
