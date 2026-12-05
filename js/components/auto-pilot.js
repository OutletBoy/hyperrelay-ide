// ==========================================
// T6.8c: AUTO-PILOT MODE
// Extracted from index.html inline script
// Phase 18: Scans AI responses for actionable cards and executes them
// ==========================================
import { stopController } from '../features/streaming/stop-controller.js';
import { askNewEngine } from '../services/engine_dispatcher.js';
import './auto-pilot-sweep.js';   // the 2 s rescue sweep bootstrap.js runs (stopall-e-fix)
const halted = (cause) => stopController.refused(cause);   // stopall-b: the flow was stopped since it began

// ========================================
// State Variables (moved from index.html)
// ========================================
let isAutoPilotMode = (window.interactionMode === 'auto' || window.interactionMode === 'semiauto');
let lastProcessedMsgId = null;  // Watermark: last message ID that Auto-Pilot processed
const autoPilotResults = new Map();  // Per-message Auto-Pilot results for relay check

// ========================================
// Reactive State Exposures (Object.defineProperty)
// Module owns these — replaces inline bridges
// ========================================
Object.defineProperty(window, 'isAutoPilotMode', {
    get: () => isAutoPilotMode,
    set: (v) => { isAutoPilotMode = v; },
    configurable: true
});

// ========================================
// Functions
// ========================================

// Toggle Auto-Pilot Mode — delegates to Interaction Mode selector
function toggleAutoPilot() {
    if (isAutoPilotMode) {
        window.setInteractionMode('code');
    } else {
        window.setInteractionMode('auto');
    }
}

// Load Auto-Pilot setting — now synced from Interaction Mode (no separate localStorage key)
function loadAutoPilotSettings() {
    isAutoPilotMode = (window.interactionMode === 'auto' || window.interactionMode === 'semiauto');
}

// Auto-Pilot Orchestrator - Scans ONLY the specified message for actionable cards
// PROMPT 1 FIX: Now idempotent - safe to call multiple times for late-rendered widgets
// MAIN AUTO-PILOT ENTRY POINT
async function runAutoPilot(msgId, cause = stopController.stamp()) {
    console.log("[HYPER-RELAY] 🚀 Auto-Pilot v5.0.3 Loaded (Explicit Status Returns)");

    // Check global switch
    if (!isAutoPilotMode) {
        console.log('[AUTO-PILOT] ⏸️ Auto-Pilot is OFF');
        return;
    }

    if (!msgId) {
        console.log('[AUTO-PILOT] ⚠️ No message ID provided, skipping');
        return;
    }

    // Per-message sets: in flight (no double run on re-render), errors (they hold relay handoffs),
    // retry counts (PHASE 4.9.2: at most 2 per message, no endless loop).
    if (!window.autoPilotInFlightMsgIds) window.autoPilotInFlightMsgIds = new Set();
    if (!window.autoPilotErrorMsgIds) window.autoPilotErrorMsgIds = new Set();
    if (!window.autoPilotRetryCounts) window.autoPilotRetryCounts = new Map();

    // PROMPT 8.1: In-flight guard - prevent concurrent execution for same msgId
    if (window.autoPilotInFlightMsgIds.has(msgId)) {
        console.log(`[AUTO-PILOT] ⏳ Already in-flight for ${msgId}, skipping duplicate call`);
        return;
    }
    window.autoPilotInFlightMsgIds.add(msgId);

    try {
        if (!window.processedMsgIds) window.processedMsgIds = new Set();
        const wasProcessedBefore = window.processedMsgIds.has(msgId);

        console.log(`[AUTO-PILOT] 🎯 Scanning message ${msgId} for actionable cards...${wasProcessedBefore ? ' (rescue sweep)' : ''}`);

        // Wait for DOM to fully render the message
        await new Promise(resolve => setTimeout(resolve, 500));
        if (halted(cause)) return;   // stopall-b: Stop pressed while it waited

        // Find the specific message container
        const msgDiv = document.querySelector(`[data-msg-id="${msgId}"]`);
        if (!msgDiv) {
            console.log(`[AUTO-PILOT] ⚠️ Message ${msgId} not found in DOM`);
            return;
        }

        // Select cards ONLY inside this specific message (not executed, not failed)
        const patchCards = msgDiv.querySelectorAll('.patch-card:not([data-auto-executed]):not([data-failed])');
        const shellCards = msgDiv.querySelectorAll('[data-shell-id]:not([data-auto-executed])');
        const fileCards = msgDiv.querySelectorAll('.file-block:not([data-auto-executed]), .file-widget:not([data-auto-executed])');
        const toolCards = msgDiv.querySelectorAll('.tool-widget:not([data-auto-executed])');

        console.log(`[AUTO-PILOT] Found ${patchCards.length} patches, ${shellCards.length} shells, ${fileCards.length} files, ${toolCards.length} tools in message ${msgId}`);

        // Collect actionable cards into a single sequence
        // Semi-Auto mode: only patch/file cards (code edits); skip shells & tools (customizations)
        // Auto mode: all card types
        const isSemiAuto = (window.interactionMode === 'semiauto');
        const allCards = [
            ...(isSemiAuto ? [] : Array.from(toolCards).map(card => ({ type: 'tool', card }))),
            ...Array.from(patchCards).map(card => ({ type: 'patch', card })),
            ...Array.from(fileCards).map(card => ({ type: 'file', card })),
            ...(isSemiAuto ? [] : Array.from(shellCards).map(card => ({ type: 'shell', card })))
        ];

        if (isSemiAuto && (shellCards.length > 0 || toolCards.length > 0)) {
            console.log(`[AUTO-PILOT] \u{1F501} Semi-Auto: skipped ${shellCards.length} shell(s) and ${toolCards.length} tool(s) \u2014 manual approval required`);
        }

        // PROMPT 1 FIX: Idempotent guard - only skip if BOTH processed before AND no pending work
        if (allCards.length === 0) {
            if (wasProcessedBefore) {
                console.log(`[AUTO-PILOT] ✅ Rescue sweep complete - no pending actions for ${msgId}`);
            } else {
                console.log('[AUTO-PILOT] ✅ No actions to execute in this message');
                // Phase 31: Even with no actions, check for relay tags (only on first pass)
                await window.processMessageForRelay(msgDiv, msgId, cause);
            }
            // Mark as processed (idempotent - safe to add again)
            window.processedMsgIds.add(msgId);
            return;
        }

        // If we reach here with pending cards, execute them (even on rescue sweeps)
        if (wasProcessedBefore) {
            console.log(`[AUTO-PILOT] 🔄 Rescue run: executing ${allCards.length} late-rendered widget(s)`);
        }

        // Execute sequentially to prevent race conditions
        // Phase 31: Pass msgId for relay orchestration
        await executeSequence(allCards, msgId, msgDiv, cause);

        // Update watermark: mark this message as processed
        lastProcessedMsgId = msgId;
        window.processedMsgIds.add(msgId);
    } finally {
        // PROMPT 8.1: Always release the in-flight guard
        window.autoPilotInFlightMsgIds.delete(msgId);
        console.log(`[AUTO-PILOT] 🔓 Released in-flight lock for ${msgId}`);
    }
}

// ================================================================
// PHASE 34: PARALLEL AUTO-PILOT HELPERS
// ================================================================

// Groups edits by file path - same file = sequential, different files = parallel
function groupEditsByFilePath(editCards) {
    const groups = new Map(); // filepath -> array of cards

    for (const item of editCards) {
        const filepath = item.card.getAttribute('data-filepath') || 'unknown';
        if (!groups.has(filepath)) {
            groups.set(filepath, []);
        }
        groups.get(filepath).push(item);
    }

    return Array.from(groups.values());
}

// Execute a single edit card (patch or file)
async function executeEditCard(type, card, button, msgId) {
    card.setAttribute('data-auto-executed', 'true');

    try {
        if (type === 'patch') {
            if (button && !button.disabled) {
                console.log(`[AUTO-PILOT] 🔧 Applying patch: ${card.getAttribute('data-filepath')}`);
                return await executeAutoPilotPatch(card, button, msgId);
            }
        } else if (type === 'file') {
            if (button && !button.disabled) {
                console.log(`[AUTO-PILOT] 💾 Saving file: ${card.getAttribute('data-filepath')}`);
                return await executeAutoPilotFile(card, button, msgId);
            }
        }
        return null;
    } catch (executionError) {
        console.error(`[AUTO-PILOT] ❌ Edit failed for ${type}:`, executionError);
        return {
            type: type,
            status: 'error',
            error: `Unexpected error: ${executionError.message}`,
            filepath: card.getAttribute('data-filepath') || 'unknown'
        };
    }
}

// Execute cards with PARALLEL FILE EDITS + SEQUENTIAL SHELL COMMANDS
// Priority: 1) Patches/Files (parallel), 2) Tools (read created files), 3) Shell commands (sequential)
// Phase 31: Added msgId and msgDiv for relay orchestration
// Phase 34: Added parallel execution for file edits
// Phase 34.1: Added tool execution (read_file, etc.)
// GPT5.2 FIX: Reordered - file edits BEFORE tools so read_file can read newly created files
async function executeSequence(cards, msgId = null, msgDiv = null, cause = stopController.stamp()) {
    let results = [];

    // ================================================================
    // Split cards by type for ordered execution
    // ================================================================
    const toolCards = cards.filter(c => c.type === 'tool');
    const editCards = cards.filter(c => c.type === 'patch' || c.type === 'file');
    const shellCards = cards.filter(c => c.type === 'shell');

    console.log(`[AUTO-PILOT] 📋 Execution plan: ${editCards.length} edits, ${toolCards.length} tools, ${shellCards.length} shells`);

    // ================================================================
    // STEP 1: Execute file edits FIRST - PARALLEL for different files
    // GPT5.2 FIX: Files created BEFORE tools so read_file works on new files
    // ================================================================
    if (editCards.length > 0) {
        const fileGroups = groupEditsByFilePath(editCards);
        console.log(`[AUTO-PILOT] 🚀 [STEP 1/4] Executing ${editCards.length} edits in ${fileGroups.length} sequential group(s)...`);

        // PHASE 5.0.2: SEQUENTIAL ACTION QUEUE (No Parallelism)
        // Strictly execute one file group at a time to prevent server race conditions.
        // Fail-Fast: If any action fails, STOP immediately to allow Auto-Retry to catch the error.

        executionLoop:
        for (const group of fileGroups) {
            // Sequential within group (same file)
            for (const { type, card } of group) {
                if (halted(cause)) break executionLoop;   // stopall-b
                const button = type === 'patch'
                    ? card.querySelector('.apply-patch-btn')
                    : card.querySelector('.save-btn, .save-file-btn');

                // Execute action
                const result = await executeEditCard(type, card, button, msgId);

                if (result) {
                    results.push(result);

                    // FAIL-FAST CHECK
                    if (result.status === 'error') {
                        console.warn(`[AUTO-PILOT] 🛑 Action failed: ${result.filepath}. Halting execution for retry.`);
                        break executionLoop; // Stop all further actions
                    }
                }
            }
        }

        console.log(`[AUTO-PILOT] ✅ [STEP 1/4] Edits complete or halted (${results.length} processed)`);

        console.log(`[AUTO-PILOT] ✅ [STEP 1/4] All edits complete (${results.length} results)`);
    }

    // ================================================================
    // STEP 2: Execute tools (read_file, etc.) - PROMPT 8.2: Batched continuation
    // ================================================================
    const toolResultsForContinuation = [];

    if (toolCards.length > 0) {
        // Brief delay to ensure filesystem sync for tools
        if (editCards.length > 0) {
            await new Promise(resolve => setTimeout(resolve, 200));
        }
        console.log(`[AUTO-PILOT] 📖 [STEP 2/4] Executing ${toolCards.length} tool(s)...`);

        for (const { card } of toolCards) {
            if (halted(cause)) break;   // stopall-b
            card.setAttribute('data-auto-executed', 'true');

            try {
                const toolId = card.getAttribute('data-tool-id');
                const toolCode = card.getAttribute('data-tool-code');
                const toolPath = card.getAttribute('data-tool-path');

                if (toolId && toolCode && toolPath) {
                    console.log(`[AUTO-PILOT] 📖 Executing tool: ${toolCode} (${toolPath})`);
                    // PROMPT 8.2: Pass skipContinuation=true to prevent individual continuations
                    await window.executeToolCall(toolId, toolCode, encodeURIComponent(toolPath), true, cause);
                    results.push({ type: 'tool', status: 'success', toolCode, filepath: toolPath });

                    // PROMPT 8.2: Collect the tool output for batched continuation
                    // PROMPT 8.3: Also collect error outputs (span) so AI knows about 404s
                    const widget = document.querySelector(`[data-tool-id="${toolId}"]`);
                    const successEl = widget?.querySelector('.tool-output pre');
                    const errorEl = widget?.querySelector('.tool-output span.text-red-400');
                    if (successEl) {
                        toolResultsForContinuation.push({
                            toolType: toolCode,
                            query: toolPath,
                            content: successEl.textContent || ''
                        });
                    } else if (errorEl) {
                        // Include error so AI knows file doesn't exist
                        toolResultsForContinuation.push({
                            toolType: toolCode,
                            query: toolPath,
                            content: `[ERROR] ${errorEl.textContent || 'Unknown error'}`
                        });
                    }
                }
            } catch (toolError) {
                console.error(`[AUTO-PILOT] ❌ Tool failed:`, toolError);
                results.push({ type: 'tool', status: 'error', error: toolError.message, filepath: card.getAttribute('data-tool-path') || 'unknown' });
            }
        }
        console.log(`[AUTO-PILOT] ✅ [STEP 2/4] All tools complete`);

        // PROMPT 8.2: Send ONE batched continuation with ALL tool results
        if (toolResultsForContinuation.length > 0 && !halted(cause)) {
            console.log(`[AUTO-PILOT] 📦 Sending batched continuation with ${toolResultsForContinuation.length} tool result(s)`);
            const batchedResults = toolResultsForContinuation.map(r =>
                `[${r.toolType}] ${r.query}\n${'─'.repeat(40)}\n${r.content}`
            ).join('\n\n');
            // Send as single continuation - prevents AI from re-requesting already-read files
            window.continueWithToolResults('batch', `${toolResultsForContinuation.length} tools`, batchedResults, cause);
        }
    }

    // ================================================================
    // STEP 3: Filesystem sync delay (CRITICAL for "Create & Run" reliability)
    // ================================================================
    if (editCards.length > 0 && shellCards.length > 0) {
        console.log('[AUTO-PILOT] ⏳ [STEP 3/4] Waiting 500ms for filesystem sync...');
        await new Promise(resolve => setTimeout(resolve, 500));
        console.log('[AUTO-PILOT] ✅ Filesystem sync complete, proceeding to shell commands');
    }

    // ================================================================
    // STEP 4: Execute shell commands AFTER files are guaranteed saved
    // ================================================================
    for (const { type, card } of shellCards) {
        if (halted(cause)) break;   // stopall-b
        card.setAttribute('data-auto-executed', 'true');

        try {
            const button = card.querySelector('button[onclick^="runTerminalCommand"]');
            if (button && !button.disabled) {
                console.log('[AUTO-PILOT] 💻 [STEP 4/4] Auto-running shell command...');
                const result = await executeAutoPilotShell(button, cause);
                results.push(result);
            }
        } catch (executionError) {
            console.error(`[AUTO-PILOT] ❌ Shell failed:`, executionError);
            results.push({
                type: 'shell',
                status: 'error',
                command: 'unknown',
                error: `Unexpected error: ${executionError.message}`,
                filepath: 'shell'
            });
        }
    }

    // Send feedback to AI after all actions complete
    let hasErrors = false;
    if (results.length > 0) {
        try {
            const feedbackData = compileAutoPilotFeedback(results);
            hasErrors = feedbackData.hasErrors;
            // Phase 30: Pass full feedbackData so displayExecutionFeedback can show accurate colors
            // Get the agent that created this message for error routing
            let sourceAgent = null;
            if (msgId && window.lastHistory && window.lastHistory.length > 0) {
                const msg = window.lastHistory.find(m => m.id === msgId);
                sourceAgent = msg ? msg.target : null;
            }
            await sendAutoPilotFeedback(feedbackData.feedback, feedbackData.hasErrors, feedbackData.errorDetails, feedbackData, sourceAgent);

            // Phase 31: Store result for relay check
            if (msgId) {
                setAutoPilotResult(msgId, hasErrors, results);
            }
        } catch (feedbackError) {
            console.error('[AUTO-PILOT] Failed to send feedback to AI:', feedbackError);
        }
    } else {
        console.log('[AUTO-PILOT] ✅ All actions completed (no results)');
    }

    // ================================================================
    // PHASE 31: RELAY ORCHESTRATION
    // BUG-8 EVOLUTION: Always check for relay tags, even with errors.
    // Error context is injected into the handoff message so the next
    // LLM knows exactly which tools succeeded and which failed.
    // ================================================================
    if (msgDiv && msgId) {
        let retryInitiated = false;
        if (hasErrors) {
            window.autoPilotErrorMsgIds.add(msgId);
            // PHASE 4.9.2: Attempt Auto-Retry on failure first
            retryInitiated = await attemptAutoPilotRetry(msgId, results, cause);
        }
        // Only check relay if retry was NOT initiated
        // (retry produces a new AI response with its own relay check)
        if (!retryInitiated) {
            console.log('[AUTO-PILOT] 🔔 Checking for relay tags...');
            await window.processMessageForRelay(msgDiv, msgId, cause);   // the queue refuses it if stopped
        }
    }
}

// PHASE 4.9.2: Auto-Retry Logic for Failed Patches
async function attemptAutoPilotRetry(msgId, results, cause = stopController.stamp()) {
    if (halted(cause)) return false;   // 1. stopall-b: stopped since the flow began; then max retries
    const currentRetries = window.autoPilotRetryCounts.get(msgId) || 0;
    if (currentRetries >= 2) {
        console.warn(`[AUTO-PILOT] 🛑 Max retries (2) reached for ${msgId}. Stopping.`);
        window.showToast('❌ Auto-Fix failed after 2 attempts. Please fix manually.', 'error');
        return false;
    }

    // 2. Identify the failure (prioritize patches)
    const failedItem = results.find(r => r.status === 'error' && r.type === 'patch');
    if (!failedItem) {
        console.log('[AUTO-PILOT] No retryable patch errors found.');
        return false;
    }

    console.log(`[AUTO-PILOT] 🔄 Initiating Auto-Retry #${currentRetries + 1} for ${failedItem.filepath}...`);
    window.autoPilotRetryCounts.set(msgId, currentRetries + 1);

    // 3. Fetch ACTUAL file content
    let fileContent = "";
    try {
        const response = await fetch(`/api/files/read?path=${encodeURIComponent(failedItem.filepath)}`);
        if (response.ok) {
            const data = await response.json();
            fileContent = data.content;
        } else {
            fileContent = "(Could not read file content)";
        }
    } catch (e) {
        fileContent = `(Read error: ${e.message})`;
    }

    // 4. Construct System Prompt
    const systemMsg = `[SYSTEM ALERT: PATCH FAILED]
The patch for "${failedItem.filepath}" failed.
Likely cause: The search block did not match the file content exactly.

HERE IS THE ACTUAL CURRENT CONTENT OF ${failedItem.filepath}:
\`\`\`
${fileContent}
\`\`\`

TASK:
1. Analyze the content above.
2. Generate a NEW corrected patch.
3. Ensure the <search> block matches the content above EXACTLY (including whitespace).`;

    // 5. Send message (simulate user input to trigger AI)
    window.showToast(`🔄 Auto-Fixing ${failedItem.filepath}...`, 'info');

    // Wait a moment for UI to settle
    await new Promise(r => setTimeout(r, 1000));

    // The live page has no #user-input, so this retry never sends there (its cause does not reach the send; stopall-b-fix2)
    const textarea = document.getElementById('user-input');
    if (textarea && !halted(cause)) {   // stopall-b: a Stop in the wait sends nothing
        const originalValue = textarea.value;
        textarea.value = systemMsg;
        await window.sendMessage(); // Triggers AI response
        textarea.value = originalValue; // Restore user draft if any
        return true; // Retry initiated — new message will have its own relay check
    }
    return false; // No retry initiated
}

// Execute patch in auto-pilot mode
async function executeAutoPilotPatch(card, button, messageId) {
    // STEP 1: Parse arguments from the patch card
    const filepath = card.getAttribute('data-filepath');
    const searchData = card.querySelector('.patch-search-data').textContent;
    const replaceData = card.querySelector('.patch-replace-data').textContent;

    if (!filepath || !searchData || !replaceData) {
        return { type: 'patch', status: 'error', filepath: filepath || 'unknown', error: 'Missing patch data' };
    }

    console.log("[AUTO-PILOT] Delegating patch application to manual handler...");

    // STEP 2: Execute via manual handler
    // Now applyPatch returns { success, message, ... } so we don't need side-channel state checks
    try {
        const result = await window.applyPatch(filepath, searchData, replaceData, messageId, button, true);

        if (result && result.success) {
            return { type: 'patch', status: 'success', filepath: filepath };
        } else {
            card.setAttribute('data-failed', 'true');
            return {
                type: 'patch',
                status: 'error',
                filepath: filepath,
                error: result?.message || 'Patch failed (unknown reason)'
            };
        }
    } catch (error) {
        card.setAttribute('data-failed', 'true');
        return { type: 'patch', status: 'error', filepath: filepath, error: error.message };
    }
}

// Execute shell command in auto-pilot mode
async function executeAutoPilotShell(button, cause = stopController.stamp()) {
    // STEP 1: Parse arguments from the button's onclick attribute
    const onclickAttr = button.getAttribute('onclick');
    const matches = onclickAttr.match(/runTerminalCommand\('([^']+)',\s*'([^']+)'\)/);

    if (!matches) {
        return { type: 'shell', status: 'error', command: 'unknown', error: 'Could not parse command' };
    }

    const encodedCmd = matches[1];
    const widgetId = matches[2];
    const cmd = decodeURIComponent(encodedCmd);

    console.log("[AUTO-PILOT] Delegating shell execution to manual handler...");

    // STEP 2: Execute via manual handler (with confirm bypass)
    // Note: runTerminalCommand is async. We wait for it.
    await window.runTerminalCommand(encodedCmd, widgetId, true, cause);  // skipConfirm; stopall-e: the report carries the cause

    // STEP 3: Check result via state manager
    // Since runTerminalCommand saves state to localStorage, check that to know if it worked.
    const stateObj = window.getWidgetState(widgetId);

    if (stateObj && stateObj.state === 'executed') {
        return {
            type: 'shell',
            status: 'success',
            command: cmd,
            output: stateObj.output ? stateObj.output.substring(0, 500) : ''
        };
    } else {
        return {
            type: 'shell',
            status: 'error',
            command: cmd,
            error: stateObj?.output ? stateObj.output.substring(0, 500) : "Command reported failure state"
        };
    }
}

// Execute file write in auto-pilot mode
async function executeAutoPilotFile(card, button, messageId) {
    try {
        // Note: button.click() will use the messageId from the onclick handler
        // which was set during HTML generation. This is just a pass-through.
        button.click();
        await new Promise(resolve => setTimeout(resolve, 1000));
        return { type: 'file', status: 'success' };
    } catch (error) {
        return { type: 'file', status: 'error', error: error.message };
    }
}

// Compile feedback from all auto-pilot actions
function compileAutoPilotFeedback(results) {
    let feedback = '[SYSTEM: AUTO-PILOT EXECUTION REPORT]\n\n';
    let hasErrors = false;
    let errorDetails = [];
    let successCount = 0;
    let failCount = 0;

    results.forEach((result, index) => {
        if (result.status === 'success') {
            successCount++;
            if (result.type === 'patch') {
                feedback += `✅ PATCH APPLIED: ${result.filepath}\n`;
            } else if (result.type === 'shell') {
                feedback += `✅ COMMAND EXECUTED: ${result.command} (Exit Code: ${result.exitCode || 0})\n`;
                if (result.output) {
                    feedback += `   Output: ${result.output.substring(0, 100)}...\n`;
                }
            } else if (result.type === 'file') {
                feedback += `✅ FILE SAVED: ${result.filepath || 'file'}\n`;
            }
        } else {
            hasErrors = true;
            failCount++;
            if (result.type === 'patch') {
                feedback += `❌ PATCH FAILED: ${result.filepath}\n`;
                feedback += `   Error: ${result.error}\n`;
                errorDetails.push({
                    type: 'patch',
                    file: result.filepath,
                    error: result.error
                });
            } else if (result.type === 'shell') {
                feedback += `❌ COMMAND FAILED: ${result.command} (Exit Code: ${result.exitCode || 1})\n`;
                feedback += `   Error: ${result.error}\n`;
                errorDetails.push({
                    type: 'shell',
                    file: result.command,
                    error: result.error,
                    exitCode: result.exitCode
                });
            } else if (result.type === 'file') {
                feedback += `❌ FILE SAVE FAILED: ${result.filepath || 'unknown'}\n`;
                feedback += `   Error: ${result.error}\n`;
                errorDetails.push({
                    type: 'file',
                    file: result.filepath || 'unknown',
                    error: result.error
                });
            }
        }
    });

    if (hasErrors) {
        feedback += `\n[ACTION REQUIRED] ${failCount} of ${results.length} operations failed. Please analyze the errors and retry with corrections.`;
    } else {
        feedback += `\n[All ${successCount} actions executed successfully. Task complete.]`;
    }

    return { feedback, hasErrors, errorDetails, results, successCount, failCount };
}

// Add Continue button to chat when auto-pilot encounters errors
function addContinueButton(feedback, errorDetails, sourceAgent = null) {
    console.log('[AUTO-PILOT] Adding Continue button for error recovery (target agent:', sourceAgent + ')');

    const chatHistory = document.getElementById('chat-history');

    // Create error summary HTML
    let errorSummary = '<div class="bg-red-900/20 border border-red-700 rounded-lg p-4 my-3">';
    errorSummary += '<div class="flex items-center gap-2 mb-2"><i class="fa-solid fa-triangle-exclamation text-red-400"></i><span class="text-red-300 font-bold">Auto-Pilot Encountered Errors</span></div>';
    errorSummary += '<div class="text-sm text-gray-300 mb-3">';

    errorDetails.forEach(error => {
        errorSummary += `<div class="mb-2">`;
        errorSummary += `<div class="text-red-300">❌ ${error.file}</div>`;
        errorSummary += `<div class="text-gray-400 ml-4 text-xs">${error.error.substring(0, 150)}</div>`;
        errorSummary += `</div>`;
    });

    errorSummary += '</div>';
    const btnId = 'continue-btn-' + Date.now();
    errorSummary += '<button id="' + btnId + '" data-feedback="' + encodeURIComponent(feedback) + '" data-agent="' + (sourceAgent || '') + '" ';
    errorSummary += 'class="w-full bg-amber-600 hover:bg-amber-500 text-white font-bold py-2 px-4 rounded transition-all flex items-center justify-center gap-2">';
    errorSummary += '<i class="fa-solid fa-play"></i> Continue - Ask AI to Fix Errors';
    errorSummary += '</button>';
    errorSummary += '</div>';

    // Insert the error summary into chat
    chatHistory.insertAdjacentHTML('beforeend', errorSummary);
    window.scrollToBottom();

    // Attach event listener to the button
    setTimeout(() => {
        const btn = document.getElementById(btnId);
        if (btn) {
            btn.addEventListener('click', function () {
                const feedback = decodeURIComponent(this.getAttribute('data-feedback'));
                const agent = this.getAttribute('data-agent');
                continueAfterError(feedback, agent, this);
            });
        }
    }, 100);
}

// Handle Continue button click - send feedback to AI for error correction
// stopall-e: the click starts a flow (its stamp, taken now); the send and the AI call go through the
// page's one door, so a Stop between them ends it, and the person gets the button back.
async function continueAfterError(feedback, sourceAgent, buttonElement) {
    // Use the agent that created the failed message, NOT the current dropdown selection
    const targetSelector = document.getElementById('target-selector');
    const target = sourceAgent || targetSelector.value;
    const isExternalAI = target !== 'windsurf' && target !== 'antigravity';
    const cause = stopController.stampClick();
    const label = buttonElement.innerHTML;
    const giveBack = () => { buttonElement.disabled = false; buttonElement.innerHTML = label; };

    console.log('[AUTO-PILOT] User requested AI error correction - targeting:', target);

    // Hide the Continue button
    buttonElement.disabled = true;
    buttonElement.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> Sending to AI...';

    try {
        if (isExternalAI) {
            // oneengine-a: an AI agent answers on the new engine -- the feedback is the person's next
            // message (shown, saved, answered), the twin of the old /api/send + legacy V1 pair.
            const asked = await askNewEngine(feedback, cause);
            if (asked === 'stopped') return giveBack();
            if (asked === 'sent') window.showToast('✅ AI is analyzing errors and will retry', 'success');
            else giveBack();
            return;
        }
        // An IDE relay target (Windsurf / Antigravity) reads the chat itself: the feedback is posted only.
        const sent = await stopController.aiFetch('/api/send', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ message: feedback, target: target, chat: window.currentChat })
        }, { cause });
        if (stopController.isStop(sent)) return giveBack();
        window.pollHistory();
        return window.showToast('✅ Feedback sent to AI', 'success');
    } catch (error) {
        if (stopController.isStop(error)) return giveBack();   // a Stop is not a failure
        console.error('[AUTO-PILOT] Error correction failed:', error);
        window.showToast('❌ Failed to send feedback', 'error');
    }
}

// Display execution feedback in chat with accurate success/failure colors
function displayExecutionFeedback(feedbackData) {
    const { feedback, hasErrors, results, successCount, failCount } = feedbackData;
    console.log(`[AUTO-PILOT] Displaying report: ${successCount} success, ${failCount} failed`);

    const chatHistory = document.getElementById('chat-history');

    // Determine banner color based on results
    let bannerBg, bannerBorder, bannerIcon, bannerIconColor, bannerText;
    if (hasErrors && successCount === 0) {
        // All failed - Red
        bannerBg = 'bg-red-900/20';
        bannerBorder = 'border-red-700';
        bannerIcon = 'fa-circle-xmark';
        bannerIconColor = 'text-red-400';
        bannerText = 'Auto-Pilot Execution Failed';
    } else if (hasErrors) {
        // Partial success - Orange/Amber
        bannerBg = 'bg-amber-900/20';
        bannerBorder = 'border-amber-700';
        bannerIcon = 'fa-triangle-exclamation';
        bannerIconColor = 'text-amber-400';
        bannerText = `Execution Complete (${failCount} Error${failCount > 1 ? 's' : ''})`;
    } else {
        // All success - Green
        bannerBg = 'bg-emerald-900/20';
        bannerBorder = 'border-emerald-700';
        bannerIcon = 'fa-circle-check';
        bannerIconColor = 'text-emerald-400';
        bannerText = 'Auto-Pilot Execution Complete';
    }

    let html = `<div class="${bannerBg} border ${bannerBorder} rounded-lg p-4 my-3">`;
    html += `<div class="flex items-center gap-2 mb-2"><i class="fa-solid ${bannerIcon} ${bannerIconColor}"></i><span class="${bannerIconColor.replace('text-', 'text-').replace('-400', '-300')} font-bold">${bannerText}</span></div>`;
    html += '<div class="text-sm text-gray-300">';

    // Display each result with appropriate color
    if (results && results.length > 0) {
        results.forEach(result => {
            if (result.status === 'success') {
                if (result.type === 'patch') {
                    html += `<div class="text-emerald-300">✅ PATCH APPLIED: ${result.filepath}</div>`;
                } else if (result.type === 'shell') {
                    html += `<div class="text-emerald-300">✅ COMMAND EXECUTED: ${result.command}</div>`;
                } else if (result.type === 'file') {
                    html += `<div class="text-emerald-300">✅ FILE SAVED: ${result.filepath || 'file'}</div>`;
                }
            } else {
                if (result.type === 'patch') {
                    html += `<div class="text-red-300">❌ PATCH FAILED: ${result.filepath}</div>`;
                    html += `<div class="text-red-400/70 text-xs ml-4">${(result.error || 'Unknown error').substring(0, 100)}</div>`;
                } else if (result.type === 'shell') {
                    html += `<div class="text-red-300">❌ COMMAND FAILED: ${result.command} (Exit Code: ${result.exitCode || 1})</div>`;
                    html += `<div class="text-red-400/70 text-xs ml-4">${(result.error || 'Unknown error').substring(0, 100)}</div>`;
                } else if (result.type === 'file') {
                    html += `<div class="text-red-300">❌ FILE SAVE FAILED: ${result.filepath || 'file'}</div>`;
                    html += `<div class="text-red-400/70 text-xs ml-4">${(result.error || 'Unknown error').substring(0, 100)}</div>`;
                }
            }
        });
    } else {
        // Fallback: parse feedback text (legacy mode)
        const lines = feedback.split('\n');
        lines.forEach(line => {
            if (line.includes('✅ PATCH APPLIED:')) {
                html += `<div class="text-emerald-300">${line}</div>`;
            } else if (line.includes('✅ COMMAND EXECUTED:')) {
                html += `<div class="text-emerald-300">${line}</div>`;
            } else if (line.includes('✅ FILE SAVED')) {
                html += `<div class="text-emerald-300">${line}</div>`;
            } else if (line.includes('❌')) {
                html += `<div class="text-red-300">${line}</div>`;
            }
        });
    }

    html += '</div>';

    // Footer message
    if (hasErrors) {
        html += '<div class="text-xs text-amber-400 mt-2 italic">Some actions failed. Review errors above or ask AI to fix.</div>';
    } else {
        html += '<div class="text-xs text-gray-500 mt-2 italic">All actions completed successfully.</div>';
    }

    html += '</div>';

    chatHistory.insertAdjacentHTML('beforeend', html);
    window.scrollToBottom();
}

// Send auto-pilot feedback - display or send based on success/error
async function sendAutoPilotFeedback(feedback, hasErrors = false, errorDetails = [], feedbackData = null, sourceAgent = null) {

    // Always display the visual execution report
    if (feedbackData) {
        displayExecutionFeedback(feedbackData);
    }

    // If there are errors, also add a Continue button for AI error correction
    if (hasErrors && errorDetails.length > 0) {
        console.log('[AUTO-PILOT] ❌ Errors detected - adding Continue button for agent:', sourceAgent);
        addContinueButton(feedback, errorDetails, sourceAgent);
    } else if (!hasErrors) {
        console.log('[AUTO-PILOT] ✅ All actions succeeded');
        // Note: setAutoPilotResult is called in executeSequence where msgId is available
    }
}

// Check if Auto-Pilot had errors for a message
function hadAutoPilotErrors(msgId) {
    const result = autoPilotResults.get(msgId);
    return result?.hasErrors || false;
}

// Get full Auto-Pilot result for a message (used by relay error-context injection)
function getAutoPilotResult(msgId) {
    return autoPilotResults.get(msgId) || null;
}

// Store Auto-Pilot result for relay check
function setAutoPilotResult(msgId, hasErrors, results) {
    autoPilotResults.set(msgId, { hasErrors, results, timestamp: Date.now() });
}

// ========================================
// Window Exposures (for cross-module access)
// ========================================
window.runAutoPilot = runAutoPilot;
window.toggleAutoPilot = toggleAutoPilot;
window.loadAutoPilotSettings = loadAutoPilotSettings;
window.hadAutoPilotErrors = hadAutoPilotErrors;
window.getAutoPilotResult = getAutoPilotResult;
window.setAutoPilotResult = setAutoPilotResult;

// ========================================
// ES6 Exports
// ========================================
export {
    toggleAutoPilot,
    loadAutoPilotSettings,
    runAutoPilot,
    groupEditsByFilePath,
    executeEditCard,
    executeSequence,
    attemptAutoPilotRetry,
    executeAutoPilotPatch,
    executeAutoPilotShell,
    executeAutoPilotFile,
    compileAutoPilotFeedback,
    addContinueButton,
    continueAfterError,
    displayExecutionFeedback,
    sendAutoPilotFeedback,
    hadAutoPilotErrors,
    getAutoPilotResult,
    setAutoPilotResult
};
