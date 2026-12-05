/**
 * HyperRelay Main Entry Point
 * Orchestrates module initialization and binds global event handlers.
 */

import { state, actions } from './core/state.js';
import { API } from './services/api.js';
import { ChatManager } from './features/chat-manager.js';
import { stopController } from './features/streaming/stop-controller.js';
import { escapeHtml } from './core/utils.js';
import { buildTurnShell } from './ui/chat-render.js';
import { WelcomeOverlay } from './components/welcome-overlay.js';
import { SettingsModal } from './components/settings-modal.js';
import './components/settings/settings-catalog.js';
import './components/settings/settings-registry.js';
import './components/settings/settings-surfaces.js';
import './components/settings/settings-tailscale.js';
import { bindCompactionShortcuts } from './components/settings/settings-compaction-shortcut.js';
import './components/settings/settings-search.js';
import './components/settings/settings-row.js';
import './components/settings/settings-undo.js';
import './components/settings/settings-save.js';
import './components/settings/settings-shell.js';
import './components/settings/settings-phone-sheet.js';
import { ModalShell } from './components/modal-shell.js';
import { initTokenBudgetBar } from './components/token-budget-bar.js';
import { initComposerInput } from './components/composer-input.js';
import { initComposerImageDrop } from './components/composer-image-drop.js';
import { initComposerPathLink } from './components/composer-path-link.js';
// T6.3a / T3.3.2: Modular Premium Customizations shell
import './components/settings-tabs/customizations/customizations-shell.js';
import './components/settings-tabs/memories-learning-editor.js';
// aimakeup b2: the project's saved notes keep their editor (shown as "Saved notes" in
// customizations/sections/identity-dreams-section.js); the old Dreams editor is retired.
import './components/settings-tabs/soul-editor.js';
// T6.3b: Roles + Skills editor modules
import './components/settings-tabs/roles-editor.js';
import './components/settings-tabs/skills-editor.js';
import './components/settings-tabs/skills-store.js';
import './components/settings-tabs/skills-quarantine.js';
import './components/settings-tabs/skills-crud.js';
// Shared IDE state mirror (chat, mode, relay, agent) across open windows
import './components/remote-state-sync.js';
// T6.3d: Agent Safety, Summarizer, Settings UI, Agent CRUD, Agent Edit
import './components/settings-tabs/identity-profile-selector.js';
// persona b2: Settings > Agent identity > Where your personas live
import './components/settings-tabs/persona-places-section.js';
import './components/settings-tabs/persona-keep-section.js';
import './components/settings-tabs/agent-safety-editor.js';
import './components/settings-tabs/summarizer-editor.js';
import './components/settings-tabs/settings-ui.js';
import './components/settings-tabs/agent-crud.js';
import './components/settings-tabs/agent-edit.js';
import { mountClaudeCodeToolbar } from './components/claude-code-controls.js';
// T0 Phase B: Cost dashboard tab
import './components/settings-tabs/cost-dashboard.js';
// T6.4a: Chat pane — send path
import './components/chat-pane.js';
import './components/chat-send.js';
// T6.4c: Poll history + Chat list
import './components/heartbeat-pin-ui.js';
import './components/poll-history.js';
import './components/chat-list.js';
import './components/chat-switcher.js';
// T6.5: File Explorer — tree, context menu, CRUD
import './components/file-explorer.js';
// T6.6: Editor Pane — Monaco, views, saving
import './components/editor-pane.js';
// persona b2: a persona's files in the editor, the Files panel's Personas roots, the move notice
import './components/persona-files.js';
import './components/explorer-persona-roots.js';
import './components/persona-move-notice.js';
// T6.8a: State & Basic UI extractions
import './services/interaction-mode.js';
import './components/heartbeat/heartbeat-mode-controller.js';
import './components/heartbeat/heartbeat-countdown.js';
import './services/audio-notifications.js';
import './components/user-rules-presets.js';
import './components/artifacts-sidebar.js';
// T6.8b: Formatting, Tools, Diffs, File Actions
import './components/format-pipeline.js';
import './components/tool-execution.js';
import './components/diff-renderer.js';
import './components/file-actions.js';
// T6.8c: Widget State, Auto-Pilot, Relay Orchestrator
import './services/widget-state.js';
import './components/auto-pilot.js';
import './components/relay-orchestrator.js';
// T6.8d: Event Delegation, External Stream Handler
import './components/tool-card-title.js';   // liveout-a: shell card titles (before the card)
import './components/tool-result-card.js';
// clickopen: a file in the chat opens at its lines or as a diff; grep / glob hits open
import './components/open-file-at.js';
import './components/search-hits-card.js';
import './components/event-delegation.js';
import './components/external-stream-handler.js';
import './components/external-stream-heartbeat.js';
// Reusable file picker modal (used by Autopilot import, Orchestra mission, etc.)
import './components/file-picker-modal.js';
// The Over Time and Autopilot panel shells: built before either owner below runs
import './components/slide-out-panels.js';
// T9.0 Phase B.2: Autopilot Panel
import './components/autopilot-panel.js';
// Orchestra Mode UI (V2 — kept files only)
import './components/orchestra/orchestra-mode-controller.js';
import './components/orchestra/orchestra-panel.js';
import './components/orchestra/overtime-panel.js'; // T3.4: Over Time auto-approve toggle
// Sprint 11 Wave 1B Task 3: Stream controller (full sendMessageStreaming orchestrator)
import * as streamController from './features/streaming/stream-controller.js';
// Sprint 11 Wave 2 Task 1: History poller (pollHistory + fingerprint + status helpers)
import { pollHistory, resetLastHistoryFingerprint, setStatusIndicator } from './features/history-poller.js';
// Sprint 11 Wave 2 Task 2-1: Time travel actions
// Sprint 12 Wave 2 Task 2-5: latest-turn shortcut handler + cascade-header mount
import {
    revertToMessage,
    editMessage,
    regenerateMessage,
    handleLatestTurnRevert,
    mountLatestTurnShortcut,
} from './features/time-travel/index.js';
// Sprint 12 Wave 2 + Sprint 12.5 Wave 2 + Sprint 12.7 C3b/C4b: per-message
// affordance set. MessageActionMenu (kebab) retired in C4b; MessageEditPencil
// retired in C3b. Surviving components: MessageCopyClipboard (both roles) +
// MessageRegenerateTrigger (last-AI only). The orchestrator-owned OG Revert
// primary pill on the last-user host is mounted by attachOgRevertPrimaryPill
// inside js/components/message-affordances.js (not injected here). See that
// file for the position-aware attach matrix.
import { MessageCopyClipboard } from './components/message-copy-clipboard.js';
import { MessageRegenerateTrigger } from './components/message-regenerate-trigger.js';
import { revertService } from './services/revert_service.js';
import { registerMessageAffordances } from './components/message-affordances.js';

console.log('🚀 HyperRelay Module System Initializing...');

// T6.8c FIX: Init module settings here (after imports) instead of inline script
// Order matters: auto-pilot MUST load before relay (relay checks isAutoPilotMode)
window.loadAutoPilotSettings();
window.loadRelaySettings();

// T6.2: Mount Welcome Overlay component
const welcomeOverlay = new WelcomeOverlay();
welcomeOverlay.mount(document.getElementById('monaco-container').parentElement);
window.welcomeOverlay = welcomeOverlay;
// Sprint 12.7 S7 polish (LA-directed 2026-05-18): if a file is about to be
// restored from localStorage, pre-hide the welcome overlay so the user never
// sees a flash of the default state between page load and the restore
// setTimeout firing. The openFileInEditor restore path will re-hide the
// overlay anyway (no-op when already hidden); this only suppresses the
// initial visible flash.
try {
    if (localStorage.getItem('hr.lastOpenFile')) {
        welcomeOverlay.hide();
    }
} catch (e) {}

// T6.3: Mount Settings Modal component
const settingsModal = new SettingsModal();
window.settingsModal = settingsModal;

// Sprint 12.7 M1: Mount Universal Modal Shell component (spec §3 + §1 -- no
// consumers in M1; C7 in Round 3 will be the first to call window.modalShell.open()).
const modalShell = new ModalShell();
window.modalShell = modalShell;

const isShellMode = window.__HYPERRELAY_SHELL__ === true;
let statusIndicator = null;
let stopReconcileTimer = null;

// stopall-b: one of the Stop's steps (js/features/streaming/stop-controller.js). The controller has
// already aborted every fetch of the chat, cancelled its pending hops and told the server -- at
// once, with no delay -- and marked the bubble; this settles this page's own stream state.
function stopAgenticStreaming() {
    // Sprint 11 Wave 1B: also propagate to the active StreamState so stream-controller
    // callbacks (e.g. errorHandler) can observe the stop request via state.agenticStopRequested.
    if (window._hyperRelayActiveStreamState) window._hyperRelayActiveStreamState.agenticStopRequested = true;

    try {
        const chatContainer = document.getElementById('chat-history');
        if (chatContainer) {
            const aiMessages = chatContainer.querySelectorAll('.ai-message');
            for (const msg of aiMessages) {
                const streamingIndicator = msg.querySelector('.streaming-indicator');
                const revertActions = msg.querySelector('.revert-actions');
                if (streamingIndicator) streamingIndicator.classList.add('hidden');
                if (revertActions) revertActions.classList.remove('hidden');
            }
        }
    } catch (e) {
    }

    try {
        actions.setSending(false);
        actions.setStreaming(true);
    } catch (e) {
    }

    try {
        if (typeof window.setStreamingState === 'function') window.setStreamingState(false);
    } catch (e) {
    }

    // Phase 29 Bug Fix: Re-enable reject buttons after stop
    try {
        if (window.StagingManager) window.StagingManager.setStreaming(false);
    } catch (e) {
    }

    // Sprint 12.7 stop-wipes-response fix (LA Option B 2026-05-21):
    // wait for hr:turnSaved DOM event OR a 4-second fallback, whichever
    // fires first. Event-driven path covers normal stream ends; fallback
    // covers the abort path where the SSE socket is already closed when
    // the server tries to write turn_saved (engine_rebuild_stream.py:267
    // catches the second BrokenPipeError; client never receives the event).
    // 4-second fallback is conservative -- typical _persist_assistant_response
    // file I/O completes in ~50-200ms; 4s leaves headroom for large content
    // arrays + slow disks. Without this two-leg sync, pollHistory(true) races
    // ahead of server persistence and history-poller.js:391 innerHTML repaint
    // wipes the partial streamed content from the DOM (data loss).
    function _stopReconcile() {
        if (!stopController.isIdle()) return;   // stopall-b: a new answer started; it settles itself
        const extActive = window._externalStreamHandler && window._externalStreamHandler.isActive();
        if (extActive) {
            console.log('[STOP-RECONCILE] External stream active — skipping pollHistory to avoid nuking bubble');
            try { actions.setStreaming(false); } catch (e) {}
            return;
        }
        try { actions.setStreaming(false); } catch (e) {}
        try { pollHistory(true); } catch (e) {}
    }

    try {
        // Clean up any prior listener / timer from an earlier stop click.
        if (window._stopReconcileTurnSavedListener) {
            document.removeEventListener('hr:turnSaved', window._stopReconcileTurnSavedListener);
            window._stopReconcileTurnSavedListener = null;
        }
        if (stopReconcileTimer) {
            clearTimeout(stopReconcileTimer);
            stopReconcileTimer = null;
        }

        function _finishReconcile() {
            if (window._stopReconcileTurnSavedListener) {
                document.removeEventListener('hr:turnSaved', window._stopReconcileTurnSavedListener);
                window._stopReconcileTurnSavedListener = null;
            }
            if (stopReconcileTimer) {
                clearTimeout(stopReconcileTimer);
                stopReconcileTimer = null;
            }
            _stopReconcile();
        }

        window._stopReconcileTurnSavedListener = _finishReconcile;
        document.addEventListener('hr:turnSaved', window._stopReconcileTurnSavedListener);
        stopReconcileTimer = setTimeout(_finishReconcile, 4000);
    } catch (e) {
    }
}
stopController.onStop(stopAgenticStreaming);

function getRelayEnabledSnapshot() {
    try {
        const saved = localStorage.getItem('relayEnabled');
        if (saved === null) return true;
        return saved === 'true';
    } catch (e) {
        return true;
    }
}
window.getRelayEnabledSnapshot = getRelayEnabledSnapshot;

function getShowControlTagsSnapshot() {
    try {
        const saved = localStorage.getItem('showControlTags');
        if (saved === null) return false;
        return saved === 'true';
    } catch (e) {
        return false;
    }
}
window.getShowControlTagsSnapshot = getShowControlTagsSnapshot;

function ensureShowControlTagsToggleInjected() {
    const settingsContent = document.getElementById('settings-content');
    if (!settingsContent) return;

    if (settingsContent.querySelector('[data-hyperrelay-show-control-tags="1"]')) return;

    const wrapper = document.createElement('div');
    wrapper.setAttribute('data-hyperrelay-show-control-tags', '1');
    wrapper.className = 'bg-cyan-900/10 border border-cyan-500/20 rounded-lg p-3 mb-4';

    const checked = getShowControlTagsSnapshot();
    wrapper.innerHTML = `
        <div class="flex items-center justify-between gap-3">
            <div>
                <div class="text-sm font-semibold text-cyan-200 flex items-center">
                    <i class="fa-solid fa-bug mr-2"></i> Control Tags (Debug)
                </div>
                <div class="text-xs text-gray-400 mt-1">Show raw relay tags like <code class="bg-black/30 px-1 py-0.5 rounded">[!opus]</code> in the UI.</div>
            </div>
            <label class="relative inline-flex items-center cursor-pointer">
                <input type="checkbox" class="sr-only peer" ${checked ? 'checked' : ''}>
                <div class="w-9 h-5 bg-gray-600 peer-focus:outline-none peer-focus:ring-2 peer-focus:ring-cyan-500 rounded-full peer peer-checked:after:translate-x-full peer-checked:after:border-white after:content-[''] after:absolute after:top-[2px] after:left-[2px] after:bg-white after:border-gray-300 after:border after:rounded-full after:h-4 after:w-4 after:transition-all peer-checked:bg-cyan-600"></div>
            </label>
        </div>
    `;

    settingsContent.insertBefore(wrapper, settingsContent.firstChild);

    const input = wrapper.querySelector('input[type="checkbox"]');
    if (input) {
        input.addEventListener('change', () => {
            try {
                localStorage.setItem('showControlTags', input.checked ? 'true' : 'false');
            } catch (e) {
            }
            pollHistory(true);
        });
    }
}

function appendRelayChipToDom({ action, fromAgent, toAgent, relayTag }) {
    const chatContainer = document.getElementById('chat-history');
    if (!chatContainer) return;

    const showControlTags = getShowControlTagsSnapshot();
    const tag = (showControlTags && relayTag) ? ` ${escapeHtml(relayTag)}` : '';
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

    const chipHtml = `
        <div class="my-1 px-4">
            <div class="inline-flex items-center px-2 py-0.5 rounded border text-[10px] ${pillClass}">
                <span class="font-medium">${label}:</span>
                <span class="ml-1">${escapeHtml(fromAgent || 'Relay')}</span>
                <span class="mx-1 text-gray-600">→</span>
                <span>${escapeHtml(toAgent || 'unknown')}</span>${tag}
            </div>
        </div>
    `;

    chatContainer.insertAdjacentHTML('beforeend', chipHtml);
}

function syncLegacyGlobals() {
    window.currentChat = state.currentChat;
    window.pendingAttachments = state.pendingAttachments;
}

if (isShellMode) {
    const originalSetChat = actions.setChat;
    actions.setChat = (chatName) => {
        originalSetChat(chatName);
        syncLegacyGlobals();
    };

    const originalAddAttachment = actions.addAttachment;
    actions.addAttachment = (file) => {
        originalAddAttachment(file);
        syncLegacyGlobals();
    };

    const originalClearAttachments = actions.clearAttachments;
    actions.clearAttachments = () => {
        originalClearAttachments();
        syncLegacyGlobals();
        if (typeof window.clearImageAttachments === 'function') {
            window.clearImageAttachments();
        }
    };

    if (typeof window.currentChat === 'string' && window.currentChat.trim()) {
        actions.setChat(window.currentChat);
    } else {
        syncLegacyGlobals();
    }

    if (Array.isArray(window.pendingAttachments) && window.pendingAttachments.length > 0) {
        actions.clearAttachments();
        window.pendingAttachments.forEach((att) => actions.addAttachment(att));
    }
}

// ================================================================
// CONTROLLER LOGIC
// ================================================================

// Hotfix-10 (Defect C): per-path staleness walk for file-diff cards.
//
// The backend's revert_last operation is path+session keyed and pops the
// LATEST FileEditRecord for the (session, path) tuple. The chat history
// can show multiple .fdc-root cards on the same path; clicking Revert on
// any but the latest would silently revert the latest's edit.
//
// This walk runs in DOM order over every .fdc-root[data-fdc-path] under
// rootEl, builds path -> latest-element via last-write-wins (DOM order is
// chronological for chat history), and sets data-fdc-stale="true" on every
// card EXCEPT the latest per path. The matching CSS rule in
// file-diff-card.css desaturates the revert button + sets cursor:not-allowed;
// applyRevertAction's commit guard short-circuits programmatic activation.
//
// Cards already in data-fdc-state="reverted" are SKIPPED by the latest-tracker
// because their edit has been undone -- the next-most-recent card on that
// path is then the active edit on disk and the walk correctly resolves it
// as latest.
//
// The walk is idempotent: re-running it on the same DOM produces the same
// attribute distribution. Safe to call on every render pass + every
// post-revert update.
function applyDiffCardStaleness(rootEl) {
    if (!rootEl || typeof rootEl.querySelectorAll !== 'function') return;
    const cards = rootEl.querySelectorAll('.fdc-root[data-fdc-path]');
    const latestByPath = new Map();
    cards.forEach((card) => {
        // Skip reverted cards when computing the "latest" per path so a
        // reverted card does not stale-flag a still-valid older card.
        if (card.getAttribute('data-fdc-state') === 'reverted') return;
        const p = card.getAttribute('data-fdc-path') || '';
        if (!p) return;
        latestByPath.set(p, card);  // DOM order = chronological; last-write-wins
    });
    cards.forEach((card) => {
        const p = card.getAttribute('data-fdc-path') || '';
        if (!p) {
            card.removeAttribute('data-fdc-stale');
            return;
        }
        if (latestByPath.get(p) === card) {
            card.removeAttribute('data-fdc-stale');
        } else {
            card.setAttribute('data-fdc-stale', 'true');
        }
    });
}

// Expose globally so file-diff-card.js can call back after a successful
// revert clears its footer (the just-reverted card no longer counts toward
// the latest-per-path computation, so siblings may transition active <-> stale).
if (typeof window !== 'undefined') {
    window.applyDiffCardStaleness = applyDiffCardStaleness;
}

async function sendMessage() {
    // ROUTING: Check target first to determine send method
    const targetSelector = document.getElementById('target-selector');
    const target = targetSelector?.value || 'windsurf';

    // If external agent (e.g. Gemini, GPT) OR Antigravity, delegate to Unified Streaming handler
    // Phase 4.3: All agentic traffic now flows through sendMessageStreaming (AgentService)
    if (target !== 'windsurf') {
        console.log(`[Router] Delegating to sendMessageStreaming for target: ${target}`);
        return await sendMessageStreaming();
    }

    const input = document.getElementById('user-input') || document.getElementById('prompt-input');
    const text = input ? input.value.trim() : '';

    if (!text && state.pendingAttachments.length === 0) return;

    // === OPTIMISTIC UI UPDATE (Legacy/Standard Send) ===
    // Immediately render user message to DOM to avoid pollHistory race conditions
    const chatHistory = document.getElementById('chat-history');

    // Create User Message (Sprint 12.7 C1: chat-turn block layout)
    const userMsgId = 'msg-' + Date.now();
    const { article: userArticle, body: userBody } = buildTurnShell('user', null, null, false, userMsgId);
    const userMsgBody = document.createElement('div');
    userMsgBody.className = 'msg-body';
    userMsgBody.innerHTML = escapeHtml(text).replace(/\n/g, '<br>');
    userBody.appendChild(userMsgBody);
    chatHistory.appendChild(userArticle);
    // Sprint 12.7 C2 integration: trigger applyUserBubbleCollapse so long
    // pasted prompts auto-collapse on fresh send. Without this, the wrap
    // only fires on fonts.ready / window.resize / hr:splitterDragEnd.
    if (window.applyUserBubbleCollapse) window.applyUserBubbleCollapse(userArticle);
    // Phase 24: User just sent — always force-scroll to bottom
    if (window.ScrollManager) window.ScrollManager.scrollToBottom(true);
    else chatHistory.scrollTop = chatHistory.scrollHeight;
    // === END OPTIMISTIC UI ===

    actions.setSending(true);
    if (input) input.value = '';

    try {
        await API.sendMessage({
            message: text || '[Attachment]',
            target: document.getElementById('target-selector')?.value || 'windsurf',
            chat: state.currentChat,
            attachments: state.pendingAttachments
        });
        actions.clearAttachments();

        // T1.6 Bug 11: Refresh context wheel immediately after user message is persisted
        if (typeof window.refreshContextWheel === 'function') window.refreshContextWheel(true);
    } catch (error) {
        // stopall-e-fix: a Stop while saving is no failure -- no error card; unsaved words return to an empty box.
        if (stopController.isStop(error)) { if (!error.saved && input && !input.value) input.value = text; return; }
        console.error('Send failed:', error);

        // Remove the optimistic message on failure
        const msgEl = document.querySelector(`[data-msg-id="${userMsgId}"]`);
        if (msgEl) msgEl.remove();

        // Phase 27: Inline error card with retry
        const chatContainer = document.getElementById('chat-history');
        if (window.ErrorHandler && chatContainer) {
            const classified = window.ErrorHandler.classifyError(error, null, 'sendMessage');
            const capturedText = text;
            window.ErrorHandler.renderErrorCard(classified, function () {
                return sendMessage(capturedText);
            }, chatContainer);
        } else {
            if (typeof window.showToast === 'function') window.showToast('Failed to send message', 'error');
        }
    } finally {
        actions.setSending(false);
        // Force a poll to ensure state consistency (safe now that isSending is false)
        pollHistory();
    }
}

async function sendMessageStreaming(manualText = null, resumeSessionId = null, skipUserPersist = false) {
    return streamController.sendMessageStreaming(manualText, resumeSessionId, skipUserPersist);
}

// ================================================================
// GLOBAL EXPORTS
// ================================================================

if (isShellMode) {
    window.pollHistory = pollHistory;
    window.sendMessage = sendMessage;
    window.sendMessageStreaming = sendMessageStreaming;

    // Sprint 11 Wave 2: expose imported time-travel functions for onclick handlers
    // in HTML rendered by history-poller.js (e.g. onclick="window.revertToMessage(...)").
    window.revertToMessage = revertToMessage;
    window.editMessage = editMessage;
    window.regenerateMessage = regenerateMessage;

    window.HyperRelayApp = {
        pollHistory,
        sendMessage,
        sendMessageStreaming,
        loadChatList: () => ChatManager.loadChatList(),
        switchChat: (name) => ChatManager.switchChat(name),
        createChat: (name) => ChatManager.createChat(name),
        renameCurrentChat: () => ChatManager.renameCurrentChat(),
        deleteCurrentChat: () => ChatManager.deleteCurrentChat(),
        revertToMessage,
        editMessage,
        regenerateMessage,
    };
}

// Stream-safe chat refresh with visual feedback
window.refreshChat = async function refreshChat() {
    const btn = document.getElementById('chat-refresh-btn');
    const icon = btn ? btn.querySelector('i') : null;

    // Guard: refuse to fire during active streaming/sending
    if (state.isStreaming || state.isSending || state.isWaitingForAI) {
        if (typeof window.showToast === 'function') {
            window.showToast('Cannot refresh while AI is responding', 'warning');
        }
        return;
    }

    // Visual feedback: spin the icon
    if (icon) {
        icon.classList.add('fa-spin');
    }
    if (btn) btn.disabled = true;

    try {
        // Reset fingerprint so pollHistory unconditionally replaces DOM.
        // Without this, stale fingerprints (e.g. content array changes
        // not reflected in old fingerprint format) prevent re-render.
        resetLastHistoryFingerprint();
        await pollHistory(true);
        if (typeof window.showToast === 'function') {
            window.showToast('Chat refreshed', 'success');
        }
    } catch (e) {
        console.error('[refreshChat] Error:', e);
        if (typeof window.showToast === 'function') {
            window.showToast('Refresh failed: ' + e.message, 'error');
        }
    } finally {
        // Stop spin after a brief minimum duration for visual clarity
        setTimeout(() => {
            if (icon) icon.classList.remove('fa-spin');
            if (btn) btn.disabled = false;
        }, 300);
    }
};

// Expose state for debugging
if (isShellMode) {
    window.HyperRelay = { state, actions, API, ChatManager };

    // CRITICAL: Expose functions for index.html's inline scripts (ES6 modules don't pollute global scope)
    window.sendMessageStreaming = sendMessageStreaming;
}

document.addEventListener('DOMContentLoaded', () => {
    if (!isShellMode) return;
    console.log('✅ HyperRelay App Loaded');
    mountClaudeCodeToolbar();
    initTokenBudgetBar();
    bindCompactionShortcuts(document);
    initComposerInput();
    // dropoverlay: an image drops into the chat box, nowhere else.
    initComposerImageDrop(document.querySelector('.composer-input'));
    // droppath: a pasted or typed full path becomes a chip of the real file.
    initComposerPathLink(document.getElementById('prompt-input'));

    // Server-driven project gate: fetch /api/config to check needs_project.
    // If true, show welcome screen and block IDE. Replaces all fragile
    // localStorage-based workspace detection.
    fetch('/api/config').then(function (r) { return r.json(); }).then(function (cfg) {
        if (cfg.needs_project) {
                // Show welcome screen -- fixed overlay with z-index:9999 covers the IDE
            var ws = document.getElementById('welcome-screen');
            if (ws) ws.classList.add('active');
            // Populate recent projects list
            fetch('/api/project/recent').then(function (r) { return r.json(); }).then(function (data) {
                var list = document.getElementById('recent-projects-list');
                if (!list || !Array.isArray(data.recent_projects)) return;
                data.recent_projects.forEach(function (entry) {
                    var item = document.createElement('div');
                    item.className = 'recent-item' + (entry.exists ? '' : ' missing');
                    item.textContent = entry.path;
                    if (entry.exists) {
                        item.addEventListener('click', function () {
                            fetch('/api/project/open', {
                                method: 'POST',
                                headers: { 'Content-Type': 'application/json' },
                                body: JSON.stringify({ path: entry.path }),
                            }).then(function (r) { return r.json(); }).then(function (result) {
                                if (result.status === 'success') window.location.reload();
                            });
                        });
                    }
                    list.appendChild(item);
                });
            }).catch(function () {});
            return; // Stop boot -- IDE is inert
        }

        // One-time localStorage migration: read old keys, POST to ui-state, delete
        var oldFile = localStorage.getItem('hr.lastOpenFile');
        if (oldFile) {
            fetch('/api/project/ui-state', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ lastOpenFile: oldFile }),
            }).then(function () {
                localStorage.removeItem('hr.lastOpenFile');
            }).catch(function () {});
        }
    }).catch(function () {});

    const settingsContent = document.getElementById('settings-content');
    if (settingsContent && window.MutationObserver) {
        const observer = new MutationObserver(() => ensureShowControlTagsToggleInjected());
        observer.observe(settingsContent, { childList: true });
        ensureShowControlTagsToggleInjected();
    }

    if (window.StatusIndicator && typeof window.StatusIndicator.init === 'function') {
        statusIndicator = window.StatusIndicator.init('connection-status');
        // Sprint 11 Wave 2: inject the mounted instance into history-poller.js
        // so pollHistory can call statusIndicator.setConnected/setDisconnected.
        setStatusIndicator(statusIndicator);
    }

    // Sprint 12 Wave 2 Task 2-4 + Sprint 12.5 Wave 2 Slice 2D-2 +
    // Sprint 12.7 C3b/C4b: per-message affordance set. Wire the
    // MutationObserver-driven attachment helper against #chat-history. The
    // helper handles all five render paths and detaches affordances when
    // bubbles leave the DOM. Per-host attach matrix post-C4b: last-user gets
    // MCC + orchestrator-owned OG Revert primary pill; last-AI gets MCC + MRT;
    // historical hosts get MCC only. Lives in ./components/message-affordances.js
    // to preserve the thin app.js orchestrator state from Sprint 11 SEAL.
    const chatHistoryEl = document.getElementById('chat-history');
    if (chatHistoryEl) {
        const affordanceHandle = registerMessageAffordances({
            chatContainer: chatHistoryEl,
            MessageCopyClipboard,
            MessageRegenerateTrigger,
            revertService,
        });
        // Expose for diagnostics + test hooks (non-load-bearing).
        window._userMsgAffordanceHandle = affordanceHandle;

        // Sprint 12 Wave 2 Task 2-5: chat-panel-header latest-turn shortcut.
        // Injects a Variant 3 (Fork and Rewind) trigger button into the
        // existing cascade-header button strip. index.html owns the strip
        // markup but is forbidden territory per Wave 2 Section 3, so the
        // button is created here at boot. Visibility is gated on user-
        // message presence + idle stream state; logic lives in
        // ./features/time-travel/message-action-handlers.js to keep app.js
        // a thin orchestrator per Sprint 11 SEAL.
        const shortcutHandle = mountLatestTurnShortcut({
            chatHistoryEl,
            state,
            handleLatestTurnRevert,
        });
        window._latestTurnShortcutHandle = shortcutHandle;
    }

    // ════════════════════════════════════════════════════════════════
    // GLOBAL: Force ALL external links in chat to open in new tab
    // Uses event delegation — catches links from all rendering paths
    // (marked.js, streaming-renderer, sequential-renderer, etc.)
    // ════════════════════════════════════════════════════════════════
    const chatContainer = document.getElementById('chatMessages');
    if (chatContainer) {
        chatContainer.addEventListener('click', function (e) {
            const link = e.target.closest('a[href]');
            if (!link) return;
            const href = link.getAttribute('href');
            if (!href) return;
            // External links (http/https) → open in new tab
            if (/^https?:\/\//i.test(href)) {
                e.preventDefault();
                e.stopPropagation();
                window.open(href, '_blank', 'noopener,noreferrer');
            }
        });
    }

    // Initialize Chat List
    ChatManager.loadChatList();

    // Start polling
    setInterval(pollHistory, 1000);
    pollHistory();
});
