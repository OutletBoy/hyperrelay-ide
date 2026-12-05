// ================================================================
// T6.8b — Diff Renderer (Patch + File diffs)
// Extracted from index.html lines 4331–4587
// ================================================================

// 2a. HELPER: Render Raw Fallback when diff preview fails
function renderRawFallback(container, encodedSearch, encodedReplace, errorMsg) {
    if (!container) return;

    // Helper to safely unescape logic
    const safeUnescape = (str) => {
        try { return decodeURIComponent(str); } catch (e) { return str; }
    };

    // Basic escape for HTML display
    const escapeHtml = (str) => str.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');

    container.innerHTML = `
        <div class="p-2 bg-red-900/20 border-l-2 border-red-500 text-xs text-red-300 mb-2">
            ⚠️ Diff Unavailable: ${escapeHtml(errorMsg || 'Unknown Error')} (Showing Raw)
        </div>
        <div class="mb-2">
            <span class="text-red-400 font-bold text-xs">- SEARCH</span>
            <pre class="bg-black/30 p-2 text-xs text-gray-400 font-mono overflow-x-auto select-all">${escapeHtml(safeUnescape(encodedSearch))}</pre>
        </div>
        <div>
            <span class="text-green-400 font-bold text-xs">+ REPLACE</span>
            <pre class="bg-black/30 p-2 text-xs text-gray-300 font-mono overflow-x-auto select-all">${escapeHtml(safeUnescape(encodedReplace))}</pre>
        </div>
    `;
}

// 2b. Render Patch Diff (Asynchronous) - For <patch> tags
async function renderPatchDiff(elementId, encodedFilepath, encodedSearch, encodedReplace) {
    const container = document.getElementById(elementId);
    if (!container) {
        console.error('[Patch Diff] Container not found:', elementId);
        return;
    }

    console.log('[Patch Diff] Starting render for:', decodeURIComponent(encodedFilepath));

    // 1. SAFETY TIMER: Force Fail-Over after 3 seconds if stuck loading
    const safeTimer = setTimeout(() => {
        console.warn('[Patch Diff] TIMEOUT triggered for container:', elementId);
        if (container.querySelector('.fa-spinner')) {
            console.warn('[Patch Diff] Applying fallback due to timeout');
            renderRawFallback(container, encodedSearch, encodedReplace, 'Preview Timed Out (3s)');
        }
    }, 3000);

    try {
        const filepath = decodeURIComponent(encodedFilepath);
        const searchBlock = decodeURIComponent(encodedSearch);
        const replaceBlock = decodeURIComponent(encodedReplace);

        if (typeof Diff === 'undefined') throw new Error("Diff Library missing");

        // 2. Fetch File Content
        const response = await fetch(`/api/files/read?path=${encodeURIComponent(filepath)}&t=${Date.now()}`);

        // HANDLE 404 (New Files) -> Treat as empty file
        let originalContent = "";
        if (response.ok) {
            const data = await response.json();
            originalContent = data.content || "";
        } else if (response.status !== 404) {
            throw new Error(`File Read Failed: ${response.status}`);
        }

        // 3. Apply Simualted Patch in Memory
        const simulatedNewContent = originalContent.replace(searchBlock, replaceBlock);

        // 4. Check for Match Failure
        if (simulatedNewContent === originalContent) {
            // Text didn't change, meaning SEARCH block didn't match
            clearTimeout(safeTimer);
            renderRawFallback(container, encodedSearch, encodedReplace, 'Mismatch: Search text not found in file (whitespace mismatch?)');
            return;
        }

        // 5. Compute and Render Visual Diff
        const diff = Diff.diffLines(originalContent, simulatedNewContent);
        const CONTEXT_LINES = 4;
        let html = '<div class="text-xs text-gray-400 mb-2"><i class="fa-solid fa-code-compare"></i> Context Diff:</div>';

        let lineObjArray = [];
        diff.forEach(part => {
            if (!part.value) return;
            const lines = part.value.split('\n');
            if (lines[lines.length - 1] === '') lines.pop();

            lines.forEach(line => {
                lineObjArray.push({
                    content: line,
                    type: part.added ? 'added' : part.removed ? 'removed' : 'same'
                });
            });
        });

        // Logic to show context logic here (simplified for stability)
        let lastIdx = -1;

        // Render Loop
        lineObjArray.forEach((line, idx) => {
            const isChange = line.type !== 'same';
            let show = isChange;

            // Show neighbors context
            if (!show) {
                for (let i = idx - CONTEXT_LINES; i <= idx + CONTEXT_LINES; i++) {
                    if (lineObjArray[i] && lineObjArray[i].type !== 'same') {
                        show = true;
                        break;
                    }
                }
            }

            if (show) {
                if (lastIdx !== -1 && idx > lastIdx + 1) {
                    html += `<div class="bg-[#18181b] text-gray-600 text-[10px] py-1 px-2 italic select-none">... skipping ...</div>`;
                }

                const bg = line.type === 'added' ? 'bg-green-900/20 text-green-200' :
                    line.type === 'removed' ? 'bg-red-900/20 text-red-300 line-through opacity-70' :
                        'text-gray-500';
                const prefix = line.type === 'added' ? '+' : line.type === 'removed' ? '-' : ' ';

                html += `<div class="${bg} px-2 py-0.5 font-mono whitespace-pre-wrap break-all leading-tight">${prefix} ${window.escapeHtmlForDiff(line.content)}</div>`;
                lastIdx = idx;
            }
        });

        // Final Render
        container.innerHTML = html;

    } catch (err) {
        console.error("[Diff Error]", err);
        renderRawFallback(container, encodedSearch, encodedReplace, err.message);
    } finally {
        // CRITICAL: Kill the timer so it doesn't overwrite us later
        clearTimeout(safeTimer);
    }
}

// 2c. Fetch original file and calculate Diff (Asynchronous) - For <file> tags
async function renderDiff(elementId, filepath, encodedNewContent) {
    const container = document.getElementById(elementId);
    if (!container) {
        console.warn(`[renderDiff] Container not found: ${elementId}`);
        return;
    }

    let newContent;
    try {
        newContent = decodeURIComponent(encodedNewContent);
    } catch (e) {
        console.error('[renderDiff] Failed to decode content:', e);
        container.innerHTML = `<div class="text-red-400 p-2"><i class="fa-solid fa-exclamation-triangle mr-2"></i>Decoding Error</div>`;
        return;
    }

    // Check if Diff library is loaded
    if (typeof Diff === 'undefined') {
        console.error('Diff library not loaded! Showing raw content instead.');
        container.innerHTML = `<div class="diff-line diff-added" style="white-space: pre-wrap;">${window.escapeHtmlForDiff(newContent)}</div>`;
        return;
    }

    let oldContent = "";
    let fetchFailed = false;

    try {
        // Fetch the CURRENT content from the server
        const response = await fetch(`/api/files/read?path=${encodeURIComponent(filepath)}&t=${Date.now()}`);

        if (response.ok) {
            const data = await response.json();
            oldContent = data.content || "";
        } else if (response.status === 404) {
            // File doesn't exist - this is OK for new files
            console.log(`[renderDiff] File not found (new file): ${filepath}`);
            oldContent = ""; // Show full file as "added"
        } else {
            // Other error (403, 500, etc.)
            fetchFailed = true;
            console.warn(`[renderDiff] Fetch failed (${response.status}): ${filepath}`);
        }
    } catch (e) {
        fetchFailed = true;
        console.warn('[renderDiff] Network error fetching original file:', e);
    }

    // STEP 2: Calculate Diff (wrapped in try/catch)
    let html = '';
    try {
        if (fetchFailed) {
            // Fallback: Show raw content if fetch failed
            console.warn(`[renderDiff] Falling back to raw view for ${filepath}`);
            html = `<div class="text-amber-400 p-2 mb-2">
                <i class="fa-solid fa-exclamation-triangle mr-2"></i>Could not load original file. Showing new content only.
            </div>`;
            const lines = newContent.split('\n');
            lines.forEach(line => {
                html += `<div class="diff-line diff-added">+ ${window.escapeHtmlForDiff(line)}</div>`;
            });
        } else {
            // Normal diff calculation
            const diff = Diff.diffLines(oldContent, newContent);

            diff.forEach((part) => {
                const colorClass = part.added ? 'diff-added' :
                    part.removed ? 'diff-removed' : 'diff-unchanged';

                if (part.value) {
                    const lines = part.value.split('\n');
                    if (lines[lines.length - 1] === '') lines.pop();

                    lines.forEach(line => {
                        const prefix = part.added ? '+ ' : part.removed ? '- ' : '  ';
                        html += `<div class="diff-line ${colorClass}">${prefix}${window.escapeHtmlForDiff(line)}</div>`;
                    });
                }
            });

            // If no diff (identical files), show message and disable save button
            if (html === '') {
                html = '<div class="diff-line diff-unchanged" style="color: #22c55e;"><i class="fa-solid fa-check mr-2"></i>Already Applied - File matches this suggestion</div>';

                const fileBlock = container.closest('.file-block');
                if (fileBlock) {
                    const saveBtn = fileBlock.querySelector('.save-btn');
                    if (saveBtn) {
                        saveBtn.innerHTML = '<i class="fa-solid fa-check"></i> Applied';
                        saveBtn.disabled = true;
                        saveBtn.style.background = '#444';
                        saveBtn.style.cursor = 'default';
                    }
                }
            }
        }
    } catch (e) {
        // CRITICAL FALLBACK: If diff calculation crashes, show raw content
        console.error('[renderDiff] Diff calculation failed, falling back to raw view:', e);
        html = `<div class="text-red-400 p-2 mb-2">
            <i class="fa-solid fa-exclamation-triangle mr-2"></i>Diff rendering failed. Showing raw content.
        </div>`;
        const lines = newContent.split('\n');
        lines.forEach(line => {
            html += `<div class="diff-line diff-added">+ ${window.escapeHtmlForDiff(line)}</div>`;
        });
    } finally {
        // ALWAYS update the container, even if errors occurred
        // This ensures the "Loading Diff..." spinner is ALWAYS removed
        if (html) {
            container.innerHTML = html;
        } else {
            container.innerHTML = `<div class="text-gray-400 p-2">No content to display</div>`;
        }
        console.log(`[renderDiff] ✅ Diff rendered for ${filepath}`);
    }
}

// ── Window Exposures ──
window.renderRawFallback = renderRawFallback;
window.renderPatchDiff = renderPatchDiff;
window.renderDiff = renderDiff;

// ── Exports ──
export { renderRawFallback, renderPatchDiff, renderDiff };
