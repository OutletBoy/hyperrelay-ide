/*
 * Sprint 12.7 Phase 1 -- S7 Floating IDE Toolbar
 * DESIGN-SPEC.md Section 17
 * NET-NEW: chat-hide + explorer-hide toggles + keyboard shortcuts (Ctrl+B / Ctrl+\)
 *
 * State machine (universal-frontend-design-master Section 7):
 *   - Two binary states per toggle button: aria-pressed="false" (panel visible, default)
 *     and aria-pressed="true" (panel hidden). Click flips; keyboard shortcut flips
 *     identical state. No intermediate / error states.
 * Persistence: localStorage keys hr.explorerHidden / hr.chatHidden survive reload.
 * Cascade auto-bump: when explorer hides, --cascade-w grows by 140px so the freed
 * room is reclaimed by the chat panel; un-hide shrinks by the same delta with a
 * min floor of 320px. The new width is persisted via hr.cascadeW so S8's splitter
 * restore agrees with the toolbar's bump on reload.
 */
(function () {
    'use strict';

    const STORAGE_KEYS = {
        explorerHidden: 'hr.explorerHidden',
        chatHidden: 'hr.chatHidden',
    };

    function _ide() {
        return document.body;
    }

    function _isExplorerHidden() {
        return _ide().classList.contains('no-explorer');
    }

    function _isChatHidden() {
        return _ide().classList.contains('no-chat');
    }

    function _applyCascadeBump(hidden) {
        // Sprint 12.7 S8 polish 3 (LA-directed 2026-05-19): no-op. The
        // sub-plan's symmetric +140 / -140 cascade auto-resize on explorer
        // toggle was retired entirely per LA UX preference. The cascade
        // panel keeps its current width regardless of explorer hide/unhide
        // state; the editor's 1fr slot flexes to absorb the explorer's
        // 240px when it hides and yields it back when it returns. Manually
        // resized cascade widths persist across hide/unhide cycles without
        // surprise.
        //
        // Function is retained (rather than deleted) because toggleExplorer
        // still calls it; nuking the call site would touch more lines than
        // the no-op stub. Future cleanup could remove both the function and
        // its caller. Kept the localStorage hr.cascadeW write removed since
        // we no longer modify --cascade-w here.
    }

    function toggleExplorer() {
        const ide = _ide();
        const willHide = !ide.classList.contains('no-explorer');
        ide.classList.toggle('no-explorer');
        _applyCascadeBump(willHide);
        try {
            localStorage.setItem(STORAGE_KEYS.explorerHidden, willHide ? '1' : '0');
        } catch (e) {}
        _syncButtonState();
    }

    function toggleChat() {
        const ide = _ide();
        const willHide = !ide.classList.contains('no-chat');
        ide.classList.toggle('no-chat');
        try {
            localStorage.setItem(STORAGE_KEYS.chatHidden, willHide ? '1' : '0');
        } catch (e) {}
        _syncButtonState();
    }

    function _syncButtonState() {
        const expBtn = document.getElementById('ide-tb-hide-explorer');
        const chatBtn = document.getElementById('ide-tb-hide-chat');
        if (expBtn) {
            const hidden = _isExplorerHidden();
            expBtn.setAttribute('aria-pressed', String(hidden));
            expBtn.title = hidden ? 'Show file explorer' : 'Hide file explorer';
            expBtn.setAttribute('aria-label', expBtn.title);
        }
        if (chatBtn) {
            const hidden = _isChatHidden();
            chatBtn.setAttribute('aria-pressed', String(hidden));
            chatBtn.title = hidden ? 'Show chat panel' : 'Hide chat panel';
            chatBtn.setAttribute('aria-label', chatBtn.title);
        }
        // Sprint 12.7 S8 polish (LA-directed 2026-05-19): the activity-rail
        // Explorer button is now a hide/unhide toggle for the file explorer
        // (VS Code precedent). Its aria-pressed mirrors the panel state same
        // as the floating toolbar's hide-explorer button. The .rail-btn.active
        // class continues to indicate "Explorer is the selected view" --
        // independent semantic from panel visibility.
        const railExpBtn = document.querySelector('.rail-btn[aria-label="Explorer"]');
        if (railExpBtn) {
            const hidden = _isExplorerHidden();
            railExpBtn.setAttribute('aria-pressed', String(hidden));
            railExpBtn.title = hidden ? 'Show file explorer' : 'Hide file explorer';
        }
    }

    function _restoreFromStorage() {
        try {
            if (localStorage.getItem(STORAGE_KEYS.explorerHidden) === '1') {
                _ide().classList.add('no-explorer');
            }
            if (localStorage.getItem(STORAGE_KEYS.chatHidden) === '1') {
                _ide().classList.add('no-chat');
            }
        } catch (e) {}
        _syncButtonState();
    }

    function _render() {
        const mount = document.getElementById('ide-toolbar');
        if (!mount) return;
        mount.innerHTML = `
            <button id="ide-tb-hide-explorer" class="ide-tb-btn"
                    type="button"
                    title="Hide file explorer"
                    aria-label="Hide file explorer"
                    aria-pressed="false">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"
                     stroke-linecap="round" stroke-linejoin="round">
                    <rect x="3" y="4" width="18" height="16" rx="2"/>
                    <line x1="9" y1="4" x2="9" y2="20"/>
                    <line x1="3" y1="4" x2="9" y2="4" stroke-width="3"/>
                    <line x1="3" y1="20" x2="9" y2="20" stroke-width="3"/>
                </svg>
            </button>
            <button id="ide-tb-hide-chat" class="ide-tb-btn"
                    type="button"
                    title="Hide chat panel"
                    aria-label="Hide chat panel"
                    aria-pressed="false">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"
                     stroke-linecap="round" stroke-linejoin="round">
                    <rect x="3" y="4" width="18" height="16" rx="2"/>
                    <line x1="15" y1="4" x2="15" y2="20"/>
                    <line x1="15" y1="4" x2="21" y2="4" stroke-width="3"/>
                    <line x1="15" y1="20" x2="21" y2="20" stroke-width="3"/>
                </svg>
            </button>
            <div class="ide-tb-divider"></div>
            <button id="ide-tb-settings" class="ide-tb-btn"
                    type="button"
                    title="Settings"
                    aria-label="Open settings"
                    onclick="if(typeof openSettings==='function'){openSettings()}">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"
                     stroke-linecap="round" stroke-linejoin="round">
                    <circle cx="12" cy="12" r="3"/>
                    <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/>
                </svg>
            </button>
        `;
        const expBtn = document.getElementById('ide-tb-hide-explorer');
        const chatBtn = document.getElementById('ide-tb-hide-chat');
        if (expBtn) expBtn.addEventListener('click', toggleExplorer);
        if (chatBtn) chatBtn.addEventListener('click', toggleChat);
        _syncButtonState();
    }

    // Expose for shortcut-manager integration (Ctrl+B and Ctrl+\ closures reference these lazily).
    window.IDEToolbar = {
        toggleExplorer: toggleExplorer,
        toggleChat: toggleChat,
    };

    document.addEventListener('DOMContentLoaded', function () {
        _render();
        _restoreFromStorage();
    });
})();
