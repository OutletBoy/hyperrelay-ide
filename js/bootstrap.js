        const input = document.getElementById('prompt-input');
        const chatHistory = document.getElementById('chat-history');
        const targetSelector = document.getElementById('target-selector');
        let lastUpdated = document.getElementById('last-updated');
        let statusIndicator = null;
        // T6.8e: contextWheel state → js/utils/ui-utilities.js (window.contextWheel)
        let currentHistoryLength = 0;
        let pendingAttachments = [];  // Phase 35: Array for multimodal support (limit 1 for now)
        let lastHistory = [];  // Store history for revert function
        let currentChat = 'default.json';  // Current active chat file
        let availableChats = [];  // List of available chat files
        let isWaitingForAI = false;  // Flag to prevent polling from clearing loading indicator
        // T6.8b bridge: expose for tool-execution.js module access
        Object.defineProperty(window, 'isWaitingForAI', {
            get: () => isWaitingForAI,
            set: (v) => { isWaitingForAI = v; },
            configurable: true
        });
        const isShellMode = !!window.__HYPERRELAY_SHELL__;
        window.pendingAttachments = pendingAttachments;
        window.currentChat = currentChat;
        // PROMPT 5.1: toolContinuationQueue + isToolContinuationStreaming moved to js/components/tool-execution.js (T6.8b)

        // ================================================================
        // T6.8a STUB — Interaction Mode (Chat / Code / Auto)
        // Extracted to: js/services/interaction-mode.js
        // Functions: setInteractionMode, _applyModeVisuals, _isTerminalCommandDangerous
        // IIFE: _initModeSelector (runs on module load)
        // ================================================================
        window.interactionMode = localStorage.getItem('hyperrelay_interaction_mode') || 'code';

        // Phase 24: Initialize ScrollManager for smart auto-scroll
        if (window.ScrollManager) window.ScrollManager.init('#chat-history');

        // Phase 29: Initialize StagingManager (must be AFTER ScrollManager so
        // the bar is placed outside #scroll-manager-wrapper, not inside it)
        if (window.StagingManager) window.StagingManager.init('#chat-history');

        // ================================================================
        // T6.8e STUB: Tool card click delegation + ShortcutManager registrations
        // Extracted to: js/components/shortcut-registrations.js
        // Includes: tool card click delegation IIFE, ShortcutManager.init(),
        //           all keyboard shortcut registrations (general, streaming, tools,
        //           chat input, search, interaction mode cycling, staging accept/reject)
        // ================================================================

        // Phase 26: Initialize ChatSearch
        if (window.ChatSearch) window.ChatSearch.init('#chat-history');

        // Skill Ecosystem: Initialize slash command autocomplete
        if (window.SkillCommands) window.SkillCommands.init('#prompt-input');

        // Phase 27: Initialize ErrorHandler
        if (window.ErrorHandler) window.ErrorHandler.init();

        // PHASE 35 BUG FIX: Prevent Double POST (Duplicate Message Prevention)
        let lastSentContent = '';
        let lastSentTime = 0;

        // Global set to track messages that encountered errors during auto-pilot
        // Used to block relay handoffs until errors are resolved
        if (!window.autoPilotErrorMsgIds) window.autoPilotErrorMsgIds = new Set();

        // Check if a message had errors (used by Relay to prevent handoff clash)
        window.hadAutoPilotErrors = function (msgId) {
            return window.autoPilotErrorMsgIds.has(msgId);
        };


        // T6.8c STUB: Relay state variables -> js/components/relay-orchestrator.js
        // State: includeFileTree, includeActiveFile

        // T6.8e STUB: activeAgentId, activeRoleId → js/services/agent-roster.js (window.*)
        // audioNotificationsEnabled — moved to js/services/audio-notifications.js (T6.8a)

        // ════════════════════════════════════════════════════════════════════
        // T6.8e STUB: Context Wheel → js/utils/ui-utilities.js
        // Functions: initContextWheel, refreshContextWheel (5s trailing debounce)
        // State: contextWheel (window.contextWheel)
        // ════════════════════════════════════════════════════════════════════

        // ================================================================
        // T6.8a STUB — Audio Notifications (Phase 33.3)
        // Extracted to: js/services/audio-notifications.js
        // Functions: playNotificationSound, toggleAudioNotifications
        // State: audioNotificationsEnabled (moved from line 916)
        // ================================================================

        // ================================================================
        // T6.8a STUB — User Rules Preset Management (Phase 4)
        // Extracted to: js/components/user-rules-presets.js
        // Functions: validateNewUserRulesPresetName, validateSelectedUserRulesPresetName,
        //            onUserRulesPresetSelected, refreshUserRulesPresets, loadUserRulesPreset,
        //            saveUserRulesPreset, deleteUserRulesPreset, updateUserRulesPreset
        // State: userRulesPresets
        // ================================================================

        // ================================================================
        // T6.8c STUB: Widget State Manager → js/services/widget-state.js
        // Functions: simpleHash, generateWidgetId, setWidgetState, getWidgetState, clearWidgetState
        // ================================================================

        // ================================================================
        // T6.8e STUB: AI_PRESETS, loadAgentsAndRoles, populateTargetSelector,
        //             setActiveAgent, setActiveRole → js/services/agent-roster.js
        // ================================================================


        // ================================================================
        // T6.8c STUB: Relay Orchestrator (Part 1) -> js/components/relay-orchestrator.js
        // Functions: toggleContextOption, relayEnabled state,
        //            toggleRelay, loadRelaySettings
        // ================================================================

        // ================================================================
        // T6.8e STUB: Prompt Version Toggle (Phase 6)
        // Extracted to: js/services/agent-roster.js
        // Functions: loadPromptVersionSettings, fetchPromptVersionFromServer, setPromptVersion
        // State: promptVersion (window.promptVersion getter/setter)
        // ================================================================

        // T6.8e STUB: streamModeEnabled → js/services/agent-roster.js (window.streamModeEnabled)

        // ================================================================
        // T6.8c STUB: Auto-Pilot Mode -> js/components/auto-pilot.js
        // Functions: toggleAutoPilot, loadAutoPilotSettings, runAutoPilot,
        //            groupEditsByFilePath, executeEditCard, executeSequence,
        //            attemptAutoPilotRetry, executeAutoPilotPatch, executeAutoPilotShell,
        //            executeAutoPilotFile, compileAutoPilotFeedback, addContinueButton,
        //            continueAfterError, displayExecutionFeedback, sendAutoPilotFeedback
        // State: isAutoPilotMode, lastProcessedMsgId, autoPilotResults
        // The 2 s rescue sweep -> js/components/auto-pilot-sweep.js (run below)
        // ================================================================

        // ================================================================
        // T6.8c STUB: Relay Orchestrator (Part 2) -> js/components/relay-orchestrator.js
        // Functions: hadAutoPilotErrors, setAutoPilotResult, checkManualRelayTrigger,
        //            showQueuedAgentToast, processRelayQueue, processMessageForRelay,
        //            executeRelayHandoff
        // State: autoPilotResults, relayTriggeredMsgIds, processedRelays, relayQueue,
        //         isProcessingQueue, currentRelayAbortController, currentRelayReader,
        //         currentRelayAgentId
        // Also includes: PHASE 1.2 activeWrites stub (moved to file-actions.js T6.8b)
        // ================================================================

        // Get active file context for AI
        function getActiveFileContext() {
            if (!includeActiveFile) return null;
            const activeTab = document.getElementById('active-tab-name');
            const fullPath = activeTab?.getAttribute('data-full-path');
            if (!fullPath || !editorInstance) return null;
            return {
                path: fullPath,
                content: editorInstance.getValue()
            };
        }

        // T6.8b bridge: expose for module access (streaming-engine, poll-history, chat-send)
        window.getActiveFileContext = getActiveFileContext;

        // ---- T6.8b STUB: Formatting Pipeline → extracted to js/components/format-pipeline.js ----
        // (formatMessageWithCode, escapeHtmlForDiff, generateArtifactWidget,
        //  formatAIResponseSafe, _linkifyCitationNumbers, formatAIResponse)

        // ---- T6.8b STUB: Tool Execution → extracted to js/components/tool-execution.js ----
        // (createToolWidget, executeToolCall, continueWithToolResults, processNextToolContinuation)

        // ---- T6.8b STUB: Diff Renderer → extracted to js/components/diff-renderer.js ----
        // (renderRawFallback, renderPatchDiff, renderDiff)

        // ---- T6.8b STUB: File Actions → extracted to js/components/file-actions.js ----
        // (undoGranularChange, saveFile, applyPatch)


        // ---- Chat Send Path → extracted to js/components/chat-pane.js (T6.4a) ----
        // (isSending, currentAbortController, currentStreamingBubbleId, currentStreamingAgentId,
        //  currentStreamingAgentName, currentStreamingAgentSlug, currentStreamingContentArray,
        //  setStreamingState, abortAllStreams, handleStreamingComplete, stopGeneration,
        //  pollUntilSessionComplete, updatePinpalsStatus, approveAgentTool, rejectAgentTool,
        //  sendMessage) are now in chat-pane.js with window.* exposure.

        // ---- sendMessageStreaming → extracted to js/components/streaming-engine.js (T6.4b) ----
        // (SSE streaming engine, code accordion, text container helpers — ~1,536 lines)
        // See streaming-engine.js for all T6.4b code.

        // ---- pollHistory → extracted to js/components/poll-history.js (T6.4c) ----
        // ---- loadChatList + switchChat + helpers → extracted to js/components/chat-list.js (T6.4c) ----

        async function openSettings() { await window.settingsModal.open(); }

        function closeSettings() { window.settingsModal.close(); }

        // ================================================================
        // T6.8a STUB — Artifacts Sidebar (Phase 35.2)
        // Extracted to: js/components/artifacts-sidebar.js
        // Functions: toggleArtifactsPanel, closeArtifactsPanel, refreshArtifacts,
        //            renderArtifactListItem, openArtifactFile, renderTaskArtifact,
        //            escapeTaskHtml, toggleTaskCheckbox, openTaskInEditor
        // State: artifactsSidebarOpen
        // ================================================================

        // T6.8e STUB: switchProject → js/utils/ui-utilities.js (window.switchProject)

        // ================================================================

        async function loadSettings() { await window.settingsModal.loadSettings(); }

        // Phase 11: Smart Agent Manager UI
        // Global roles cache for dropdown
        let availableRoles = [];

        // ================================================================
        // PHASE 16: CUSTOMIZATIONS UI STATE
        // ================================================================
        let _cachedAgents = [];
        var customizations = null;
        var customizationsVersion = 1;
        var customizationsStoragePath = '';
        let activeSettingsTab = 'models';
        var activeCustomizationsTab = 'rules';

        async function loadCustomizations() { await window.settingsModal.loadCustomizations(); }

        // saveCustomizationsSection → extracted to js/components/settings-tabs/customizations-tab.js (T6.3a)
        // showNotification → extracted to js/components/settings-tabs/customizations-tab.js (T6.3a)

        function switchSettingsTab(tabId) { window.settingsModal.switchTab(tabId); }

        function switchCustomizationsTab(tabId) {
            activeCustomizationsTab = tabId;
            renderCustomizationsTab();
        }

        // EVERY BRANCH RETURNS ITS RENDER PROMISE (e2-s2a-R2), and the returns are
        // the fix, not tidiness. This function's caller chain is
        // open({tab}) -> switchTab -> here, and the deep-link that opens Settings
        // at one control has to know when the tab has actually PAINTED: it then
        // scrolls the anchored row into view and marks it. While the security
        // branch called its render bare, this function resolved the instant the
        // render STARTED, so the reveal ran against whatever rows were still on
        // screen from the last time -- and the real paint landed ~600ms later,
        // wiped the container, and took the expansion, the scroll and the mark
        // with it. Measured live: the deep-link worked once per page-load and
        // landed the user on a generic Security tab every click after that.
        // Additive: every existing caller ignores the return value and keeps its
        // exact behaviour.
        async function renderActiveSettingsTab() {
            const container = document.getElementById('settings-tab-content');
            if (!container) return;

            // Sync footer visibility (tabs with per-field save controls hide the footer)
            const footer = document.getElementById('settings-modal-footer');
            // e2-s1 T5: 'security' joins the per-field-save tabs -- every control on
            // it writes on change, so a global Save footer would imply an unsaved
            // state that never exists.
            if (footer) footer.style.display = (activeSettingsTab === 'customizations' || activeSettingsTab === 'cost' || activeSettingsTab === 'presets' || activeSettingsTab === 'security') ? 'none' : '';

            if (activeSettingsTab === 'models') {
                // Already chained: the await puts renderAgentList inside this
                // function's own promise. loadApiKeyManagement is synchronous.
                await renderAgentList(_cachedAgents);
                loadApiKeyManagement();
            } else if (activeSettingsTab === 'customizations') {
                return renderCustomizationsTab();
            } else if (activeSettingsTab === 'cost') {
                if (window.renderCostDashboard) return window.renderCostDashboard();
            } else if (activeSettingsTab === 'presets') {
                if (window.renderPresetsTab) return window.renderPresetsTab();
            } else if (activeSettingsTab === 'security') {
                // e2-s1 T5: the sixth tab. Its component owns its own container
                // paint (security-tab.js), like the presets tab above.
                // The RETURN is the deep-link's whole timing contract -- see the
                // header. Pinned by name at
                // tests/sprint_epic_e2/test_e2_s2a_r2_reveal_after_repaint.js 0.6.
                if (window.renderSecurityTab) return window.renderSecurityTab();
            }
        }


        // ---- Phase 16: Customizations Tab Renderer → extracted to js/components/settings-tabs/customizations-tab.js (T6.3a) ----
        // All customization tab functions (renderCustomizationsTab, renderCustomizationsContent, _infoTip,
        // renderRulesEditor, saveRulesSection, renderRagSettings, _ragToggleEnabled, _ragSaveKey, _ragDeleteKey,
        // renderListEditor, addCustomizationItem, removeCustomizationItem, saveListSection)
        // are now in customizations-tab.js with window.* exposure.

        // ---- Phase 17: Governed Memories Editor → extracted to js/components/settings-tabs/memories-learning-editor.js (T6.3a) ----
        // All P17 functions (loadGovernedMemories, loadMemoryAudit, renderMemoriesEditor, p17AddMemory,
        // p17SaveMemoryItem, p17DeleteMemoryItem, p17UndoLast, _p17BuildAuditHtml)
        // are now in memories-learning-editor.js with window.* exposure.

        // ---- Continuous Learning Editor (Phase 19) → extracted to js/components/settings-tabs/memories-learning-editor.js (T6.3a) ----
        // All P19 functions (loadLearningStore, loadLearningAudit, renderLearningEditor, p19AddLearning,
        // p19SaveLearningItem, p19DeleteLearningItem, p19ToggleLearning, p19UndoLast, p19Rollback)
        // are now in memories-learning-editor.js with window.* exposure.

        // ---- SOUL Editor (Phase 18): retired by aimakeup b2. Each model's soul and dreams
        // are edited in the make-up panel (js/components/makeup-panel/); the old Settings
        // rows render a pointer (customizations/sections/identity-dreams-section.js).

        // ---- Phase 20: Roles Editor ----
        // All Roles Editor functions (P20_ROLE_ICONS, P20_ROLE_COLORS, p20BuildIconPicker,
        // p20BuildColorPicker, p20SelectIcon, p20SelectColor, renderRolesEditor,
        // renderRolesViewer, p20ToggleRole, p20DeleteRole, p20CreateRole, p20ViewPrompt,
        // p20SavePrompt, p20EditRole, p20SaveEditRole, p20ToggleAudit) are now in
        // roles-editor.js with window.* exposure.

        // ---- Skills Editor (Phase 45 M13) ----
        // All Skills Editor functions (renderSkillsEditor, _switchSkillsTab, badge helpers,
        // store browsing, quarantine, scan modals, install modal, CRUD forms, parseSkillMd,
        // showAddSkillForm, showImportSkillForm, confirmAddSkill, editSkill, removeSkill,
        // toggleSkillEnabled, _setSkillInjectionMode, saveSkillsSection) are now in
        // skills-editor.js, skills-store.js, skills-quarantine.js, skills-crud.js
        // with window.* exposure.

        // ---- Agent Safety Editor → extracted to js/components/settings-tabs/agent-safety-editor.js (T6.3d) ----
        // All Agent Safety functions (renderAgentSafetyEditor, saveAgentSafetySection,
        // _loadScanSettingsUI, _saveScanSettings, updateMaxTicksUI)
        // are now in agent-safety-editor.js with window.* exposure.

        // ---- Summarizer Editor → extracted to js/components/settings-tabs/summarizer-editor.js (T6.3d) ----
        // All Summarizer functions (renderSummarizerEditor, saveSummarizerSection)
        // are now in summarizer-editor.js with window.* exposure.

        // ---- Settings UI + Agent CRUD + Agent Edit → extracted to settings-ui.js + agent-crud.js + agent-edit.js (T6.3d) ----
        // All Settings UI functions (renderSettingsUI, renderAgentList, updateAgentRole,
        // toggleAgentEnabled, loadApiKeyManagement, deleteApiKeyCascade, switchTarget)
        // are now in settings-ui.js with window.* exposure.
        // All Agent CRUD functions (renderAddAgentView, showAddAgentView, hideAddAgentView,
        // updateTempLabel, updateThinkingUI, updateCapabilitiesUI, loadPresetData,
        // applyExistingKey, applyExistingKeyEdit, previewSlugFromName, saveNewAgent, deleteAgent)
        // are now in agent-crud.js with window.* exposure.
        // All Agent Edit functions (renderEditAgentView, showEditAgentView, hideEditAgentView,
        // saveEditAgent) are now in agent-edit.js with window.* exposure.

        // ================================================================
        // T6.7 STUB — SRE Prompt Manager (dead code removal)
        // Removed: initPromptManager, renderPromptList, loadPromptIntoEditor,
        //          resetPromptEditor, createNewPrompt, saveCurrentPrompt,
        //          deleteCurrentPrompt, selectActivePrompt
        // State vars: currentEditingPrompt, activeSrePrompt
        // Reason: These functions referenced non-existent DOM elements
        //         (prompt-list, prompt-editor, editor-title, etc.).
        //         The live SRE prompt editor is in ContextWheel.js
        //         (openPromptEditorModal method, pem-* prefixed IDs).
        // ================================================================


        async function saveSettings() { await window.settingsModal.save(); }

        // T6.8e STUB: updateTargetSelector → js/services/agent-roster.js (window.updateTargetSelector)

        // T6.8e STUB: @ Reference System - File Autocomplete → js/components/at-autocomplete.js
        // Functions: loadProjectFiles, showSuggestions, hideSuggestions, selectFile, getFileIcon
        // Keyboard: input 'keydown' (autocomplete nav, Enter→send, ArrowUp→edit), input 'input' (auto-expand + @)
        // Globals: window.loadProjectFiles, window.projectFiles

        // Initialize
        statusIndicator = StatusIndicator.init('connection-status');
        // T6.4c: loadChatList is now in an ES6 module — defer until modules have loaded
        document.addEventListener('DOMContentLoaded', function() { loadChatList(); });
        loadAgentsAndRoles();  // Phase 7: Load agent and role dropdowns
        updateTargetSelector();  // Load external AI options
        // T6.8e: loadProjectFiles() auto-called by at-autocomplete.js on init
        // T6.8c FIX: loadAutoPilotSettings + loadRelaySettings moved to app.js (ES6 modules are deferred)
        void fetchPromptVersionFromServer().then(loadPromptVersionSettings);  // Phase 5: Load prompt version toggle state
        void fetchEngineModeFromServer().then(loadEngineModeSettings);  // oneengine-a: one engine, no badge

        // Seed server-side session state with current IDE state (shared state sync on restart)
        (function _seedSessionState() {
            var payload = { mode: window.interactionMode };
            if (window.currentChat) payload.chat = window.currentChat;
            if (typeof window.relayEnabled !== 'undefined') payload.relay = window.relayEnabled;
            fetch('/api/ide/state', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) }).catch(function () { });
        })();

        // T6.4c: pollHistory is now in an ES6 module — defer until modules have loaded
        // This classic script starts the timer before the module graph that
        // publishes window.pollHistory has run; on a slow link the early
        // ticks found no function and threw. A tick before then is skipped.
        if (!isShellMode) {
            const pollWhenReady = function() {
                if (typeof window.pollHistory === 'function') window.pollHistory();
            };
            setInterval(pollWhenReady, 1000);
            document.addEventListener('DOMContentLoaded', pollWhenReady);
        }

        // ================================================================
        // AUTO-PILOT SAFETY SWEEP: re-runs auto-pilot on cards that rendered after its scan.
        // The rules (first load, rescue only, never a stopped answer) live in
        // js/components/auto-pilot-sweep.js; this only runs it every 2 seconds.
        // ================================================================
        setInterval(() => {
            if (window.HRAutoPilotSweep) window.HRAutoPilotSweep.tick();
        }, 2000);

        // ================================================================
        // T6.6 STUB — Editor Pane (Monaco, Views, Saving)
        // Extracted to: js/components/editor-pane.js
        // Functions: normalizeEditorPath, isEditorPathMatch, getOpenMonacoEntry,
        //            syncModifiedBadge, withProgrammaticEditorUpdate,
        //            reloadMonacoEntryFromDisk, pollExternalMonacoFileChanges,
        //            startExternalMonacoSyncLoop, showDiffView, exitDiffView,
        //            saveFileFromWidget, openFileInEditor, refreshUI, saveCurrentFile
        // State vars: editorInstance, currentOpenFile, isDiffViewActive,
        //             isProgrammaticEditorUpdate, openMonacoFileModels, liveEditorSync
        // ================================================================

        // T6.8e: showToast, copyMessage, scanForCleanup, executeCleanup → js/utils/ui-utilities.js

        // T6.8d: Event delegation extracted to js/components/event-delegation.js
        // Handles: Apply Patch, Undo Patch, Run Shell Command (global click delegation)
        // Loaded via ES6 module import in js/app.js

        // ════════════════════════════════════════════════════════════════
        // Sprint 12.7 K4: /compact chip toolbar integration
        // ════════════════════════════════════════════════════════════════
        // Window-bound (NOT module-scoped) per HOTFIX-relaylock-3 (e18ac6a)
        // defense-in-depth: inline onclick= in index.html:327-333 runs in
        // global scope and would not see a top-level `function compact
        // Conversation()` declaration if bootstrap.js is ever loaded as
        // an ES module (or wrapped in an IIFE in a future refactor).
        // Explicit window. assignment survives those loader-shape changes.
        //
        // K4 ships ONLY the toast.  Real summarization pipeline = Sprint 4.
        // See: docs/superpowers/specs/2026-05-22-k4-compact-chip-design.md §3.2.
        window.compactConversation = function () {
            if (typeof window.showToast === 'function') {
                window.showToast('Compaction coming in Sprint 4', 'info');
            }
        };
