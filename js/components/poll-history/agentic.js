// js/components/poll-history/agentic.js
// pollhistmono (2026-09-25): split out of js/components/poll-history.js,
// which stays the entry file every importer uses and publishes these on
// window. Human-in-the-loop actions a chat message offers: run a shell
// command (inline onclick="runTerminalCommand(encodedCommand, widgetId)"
// from tool-widget.js / format-pipeline.js, and auto-pilot.js with
// skipConfirm), delete a file, upload a pending image. runTerminalCommand
// was one 213-line function; its steps below are its original blocks,
// unchanged, each in its own function.

import { pollHistory } from './fetch.js';
import { stopController } from '../../features/streaming/stop-controller.js';
import { askNewEngine } from '../../services/engine_dispatcher.js';

// Image drag and drop lives in composer-image-drop.js (dropoverlay, 2026-09-22):
// the chat box is the only drop target; other drags pass through untouched.

async function uploadImage() {
    if (!pendingImage) return null;
    try {
        const response = await fetch('/api/upload_image', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ image: pendingImage.dataUrl, filename: pendingImage.filename })
        });
        if (response.ok) return await response.json();
        const error = await response.json();
        if (typeof showToast === 'function') showToast('Image upload failed: ' + (error.error || 'Unknown error'), 'error');
        return null;
    } catch (error) {
        if (typeof showToast === 'function') showToast('Image upload failed: ' + error.message, 'error');
        return null;
    }
}

// ========== AGENTIC COMMAND FUNCTIONS ==========

// STEP 3: INSTANT UI UPDATE - Show Re-Run button immediately
async function paintShellResult(btn, outputDiv, isSuccess, encodedCommand, widgetId) {
    const buttonContainer = btn.parentElement;
    if (isSuccess) {
        // Success state
        outputDiv.classList.add('text-green-400');
        buttonContainer.innerHTML = `<div class="flex items-center gap-2">
                <button class="shell-run-btn text-xs bg-gray-600 text-white px-3 py-1 rounded" disabled>
                    <i class="fa-solid fa-check"></i> Executed
                </button>
                <button class="text-xs bg-blue-600 hover:bg-blue-500 text-white px-2 py-1 rounded transition-all"
                        onclick="runTerminalCommand('${encodedCommand}', '${widgetId}')"
                        title="Run again">
                    <i class="fa-solid fa-rotate-right"></i>
                </button>
            </div>`;

        // Refresh file tree after successful shell execution
        await window.loadFileTree();
    } else {
        // Failed state
        outputDiv.classList.add('text-red-400');
        buttonContainer.innerHTML = `<div class="flex items-center gap-2">
                <button class="shell-run-btn text-xs bg-red-600 text-white px-3 py-1 rounded" disabled>
                    <i class="fa-solid fa-xmark"></i> Failed
                </button>
                <button class="text-xs bg-blue-600 hover:bg-blue-500 text-white px-2 py-1 rounded transition-all"
                        onclick="runTerminalCommand('${encodedCommand}', '${widgetId}')"
                        title="Run again">
                    <i class="fa-solid fa-rotate-right"></i>
                </button>
            </div>`;
    }
}

// Build comprehensive report of ALL commands
function buildTerminalReport(allShells) {
    let successCount = 0;
    let failCount = 0;
    let commandReports = [];

    allShells.forEach((shell, index) => {
        const shellId = shell.getAttribute('data-shell-id');
        const shellState = getWidgetState(shellId);
        const cmdDiv = shell.querySelector('.terminal-command');
        const cmdText = cmdDiv ? cmdDiv.textContent.replace('$ ', '') : 'unknown';
        const outputDiv = shell.querySelector('.terminal-output');
        const outputText = outputDiv ? outputDiv.textContent : '';

        const isFailed = shellState?.state === 'failed';
        if (isFailed) {
            failCount++;
            commandReports.push(`**Command ${index + 1}: FAILED** ❌
\`${cmdText}\`

Output:
\`\`\`
${outputText.substring(0, 1000)}
\`\`\``);
        } else {
            successCount++;
            commandReports.push(`**Command ${index + 1}: SUCCESS** ✅
\`${cmdText}\`

Output:
\`\`\`
${outputText.substring(0, 1000)}
\`\`\``);
        }
    });
    return { successCount, failCount, commandReports };
}

function composeTerminalReportMessage(successCount, failCount, totalCount, commandReports) {
    const overallStatus = failCount > 0 ? 'MIXED RESULTS' : 'ALL SUCCESS';
    const systemMessage = `[SYSTEM: TERMINAL EXECUTION REPORT]

**Status:** ${overallStatus} (${successCount} succeeded, ${failCount} failed out of ${totalCount} total)

---

${commandReports.join('\n\n---\n\n')}

---

${failCount > 0 ? '⚠️ **Action Required:** Some commands failed. Please analyze the errors above and provide fixes or alternative approaches.' : '✅ **All commands succeeded.** Please analyze the output and continue with the next step.'}`;
    return systemMessage;
}

// Send the report to the chat and ask the AI to answer it. oneengine-a: on the new engine -- the
// report is the next message of the chat (shown, saved, answered), the twin of the old
// /api/send + legacy V1 pair; the new engine runs its own tools, and the sweep hands its answer to
// auto-pilot. stopall-e: a flow stopped since (*cause*) sends nothing.
async function notifyAiOfTerminalReport(systemMessage, target, isSuccess, cause = stopController.stamp()) {
    try {
        const asked = await askNewEngine(systemMessage, cause);
        if (asked === 'sent') showToast(` AI analyzing ${isSuccess ? 'output' : 'error'}...`, 'success');
    } catch (aiErr) {
        if (stopController.isStop(aiErr)) return;   // a Stop is not a failure
        console.error('[Phase 32] AI notification failed:', aiErr);
        showToast(' AI notification failed, but command executed', 'error');
    }
}

// STEP 4: Phase 32 FIX - Only notify AI when ALL commands in message are executed
async function reportWhenAllShellsDone(shellWidget, isSuccess, cause = stopController.stamp()) {
    // Get the message ID from the shell widget
    const messageId = shellWidget.getAttribute('data-message-id');

    if (messageId) {
        // Find the message div
        const msgDiv = document.querySelector(`[data-msg-id="${messageId}"]`);

        if (msgDiv) {
            // Count all shell widgets in this message
            const allShells = msgDiv.querySelectorAll('[data-shell-id]');
            let executedCount = 0;
            let totalCount = allShells.length;

            // Check execution status of each shell
            allShells.forEach(shell => {
                const runBtn = shell.querySelector('.shell-run-btn');
                if (runBtn && runBtn.disabled) {
                    executedCount++;
                }
            });

            console.log(`[Phase 32] Shell commands: ${executedCount}/${totalCount} executed`);

            // Only send AI feedback if ALL commands are executed
            if (executedCount === totalCount) {
                console.log('[Phase 32] All shell commands executed - building comprehensive report...');

                const { successCount, failCount, commandReports } = buildTerminalReport(allShells);

                const target = targetSelector.value;
                const systemMessage = composeTerminalReportMessage(successCount, failCount, totalCount, commandReports);

                await notifyAiOfTerminalReport(systemMessage, target, isSuccess, cause);
            } else {
                console.log(`[Phase 32] Waiting for other commands (${executedCount}/${totalCount})...`);
            }
        }
    }
}

// Run terminal command (Human-in-the-Loop)
// Phase 29: Updated to save output and trigger AI feedback loop
// stopall-e: *cause* is the flow's stamp -- auto-pilot's, or the person's click
// (taken once they confirm); the report after the command carries it.
async function runTerminalCommand(encodedCommand, widgetId, skipConfirm = false, cause = null) {
    const command = decodeURIComponent(encodedCommand);

    // Find the shell widget by its widgetId
    const shellWidget = document.querySelector(`[data-shell-id="${widgetId}"]`);
    if (!shellWidget) {
        console.error('[Shell] Widget not found:', widgetId);
        return;
    }

    const btn = shellWidget.querySelector('.shell-run-btn');
    const outputDiv = shellWidget.querySelector('.terminal-output');

    // Confirm with user (skip in auto-pilot mode)
    if (!skipConfirm && !confirm(`Run this command?\n\n$ ${command}\n\nThis will execute in the project root.`)) {
        return;
    }
    const flow = cause || stopController.stampClick();

    // UI Loading State
    btn.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> Running...';
    btn.disabled = true;
    outputDiv.classList.remove('hidden');
    outputDiv.innerText = 'Executing...';
    outputDiv.className = outputDiv.className.replace('text-red-400', '').replace('text-green-400', '');

    try {
        // STEP 1: Execute command
        const res = await fetch('/api/terminal', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ command })
        });

        const data = await res.json();
        const output = data.output || 'Command executed with no output.';
        const isSuccess = !(data.status === 'error' || data.status === 'blocked' || data.status === 'timeout');

        outputDiv.innerText = output;
        outputDiv.classList.remove('hidden');

        // STEP 2: Save state with output (both success and failure)
        setWidgetState(widgetId, isSuccess ? 'executed' : 'failed', output);
        console.log(`[Phase 29] Shell state saved: ${widgetId} = ${isSuccess ? 'executed' : 'failed'}`);

        // STEP 3: INSTANT UI UPDATE - Show Re-Run button immediately
        await paintShellResult(btn, outputDiv, isSuccess, encodedCommand, widgetId);

        // STEP 4: Phase 32 FIX - Only notify AI when ALL commands in message are executed
        await reportWhenAllShellsDone(shellWidget, isSuccess, flow);
    } catch (e) {
        outputDiv.innerText = 'Network Error: ' + e.message;
        outputDiv.classList.add('text-red-400');
        btn.innerHTML = '<i class="fa-solid fa-xmark"></i> Error';
    }
}

// Delete file with confirmation (Human-in-the-Loop)
async function deleteFile(btn, filepath) {
    // Confirm with user
    if (!confirm(`⚠️ DELETE FILE\n\nConfirm deletion of:\n${filepath}\n\nIt goes to the Recycle Bin where this computer allows it.`)) return;

    // UI Loading State
    btn.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> Deleting...';
    btn.disabled = true;

    try {
        let res = await (window.hrProjectFetch || fetch)('/api/files/delete', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ path: filepath })
        });

        let data = await res.json();
        console.log('[DELETE] Server response:', data);
        // explorerpro-1: a delete goes to the Recycle Bin; where it cannot, the
        // server deletes nothing and says why, and the person decides.
        if (res.status === 409 && data.can_delete_permanently &&
                confirm(`${data.error}\n\nDelete ${filepath} permanently instead? This cannot be undone.`)) {
            res = await (window.hrProjectFetch || fetch)('/api/files/delete', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ path: filepath, permanent: true }) });
            data = await res.json();
        }

        if (res.ok) {
            btn.innerHTML = '<i class="fa-solid fa-check"></i> Deleted';
            btn.className = btn.className.replace('bg-red-600', 'bg-gray-600');
            showToast(`File deleted: ${filepath}`, 'success');
        } else {
            btn.innerHTML = '<i class="fa-solid fa-xmark"></i> Failed';
            btn.disabled = false;
            showToast(`Delete failed: ${data.error}`, 'error');
        }
    } catch (e) {
        btn.innerHTML = '<i class="fa-solid fa-xmark"></i> Error';
        btn.disabled = false;
        showToast('Network error: ' + e.message, 'error');
    }
}

export {
    uploadImage,
    runTerminalCommand,
    deleteFile,
    paintShellResult,
    buildTerminalReport,
    composeTerminalReportMessage,
    notifyAiOfTerminalReport,
    reportWhenAllShellsDone,
};
