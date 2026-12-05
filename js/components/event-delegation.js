/**
 * Event Delegation — Global Click Handler for Dynamic Buttons
 * Extracted from index.html (T6.8d Module 3)
 * 
 * Handles click events on dynamically-created action buttons:
 * - Apply Patch (from format-pipeline.js / poll-history.js)
 * - Undo Patch (Phase 32 granular undo)
 * 
 * These buttons are created during chat rendering and cannot have
 * direct event bindings, so we use event delegation on document.
 *
 * Shell Run buttons are NOT handled here: every shell widget carries its
 * own inline onclick="runTerminalCommand(encodedCommand, widgetId)"
 * (tool-widget.js, format-pipeline.js). A second, delegated call used to
 * fire on the same click with its arguments swapped -- pollhistmono,
 * 2026-09-25; tests/test_pollhistmono_globals.js pins one call per click.
 * 
 * ES6 modules execute after DOM parsing (deferred), so the
 * addEventListener call fires when the DOM is ready.
 */

// ========== EVENT DELEGATION FOR DYNAMICALLY CREATED BUTTONS ==========
// Set up event delegation for patch buttons (created dynamically in renderHistory)
// Phase 32: Enhanced with proper messageId handling and undo button support
document.addEventListener('click', async function (e) {

    // --- GLOBAL HANDLER: APPLY PATCH ---
    if (e.target.closest('.apply-patch-btn')) {
        const btn = e.target.closest('.apply-patch-btn');
        if (btn.disabled) return; // Don't process if already applied

        const patchCard = btn.closest('.patch-card');
        if (!patchCard) {
            console.error('[PATCH] Could not find parent .patch-card');
            if (typeof showToast === 'function') showToast('Error: Could not find patch data. Please refresh the page.', 'error');
            return;
        }

        // Phase 32: Get Message ID context (Critical for Incremental DOM & Undo)
        const messageId = patchCard.getAttribute('data-message-id') ||
            patchCard.closest('[data-msg-id]')?.getAttribute('data-msg-id') || '';

        // Read data from hidden divs
        const filepath = patchCard.dataset.filepath?.replace(/&quot;/g, '"').replace(/&#39;/g, "'");
        const searchDataEl = patchCard.querySelector('.patch-search-data');
        const replaceDataEl = patchCard.querySelector('.patch-replace-data');

        if (!filepath || !searchDataEl || !replaceDataEl) {
            console.error('[PATCH] Missing patch data:', { filepath, searchDataEl, replaceDataEl });
            if (typeof showToast === 'function') showToast('Error: Patch data is incomplete. Please refresh the page.', 'error');
            return;
        }

        // Decode the URI-encoded content
        const searchBlock = decodeURIComponent(searchDataEl.textContent);
        const replaceBlock = decodeURIComponent(replaceDataEl.textContent);

        console.log('[PATCH] Event delegation triggered for:', filepath, 'msgId:', messageId);

        // Phase 32 FIX: Pass messageId correctly (was missing before!)
        await applyPatch(filepath, searchBlock, replaceBlock, messageId, btn);
        return; // CRITICAL: Prevent further event handling (fixes auto-revert bug)
    }

    // --- GLOBAL HANDLER: UNDO PATCH (Phase 32) ---
    if (e.target.closest('.undo-patch-btn')) {
        const btn = e.target.closest('.undo-patch-btn');
        const filepath = btn.getAttribute('data-filepath');
        // Get message ID from button or traverse up to card/message container
        const messageId = btn.getAttribute('data-message-id') ||
            btn.closest('.patch-card')?.getAttribute('data-message-id') ||
            btn.closest('[data-msg-id]')?.getAttribute('data-msg-id') || '';

        if (filepath && messageId) {
            console.log('[UNDO] Global delegation triggered for:', filepath, 'msgId:', messageId);
            await undoGranularChange(filepath, messageId, btn);
        } else {
            console.error('[UNDO] Missing attributes - filepath:', filepath, 'messageId:', messageId);
        }
        return; // Prevent further event handling
    }
});

console.log('✅ [T6.8d] Event delegation module loaded');
