/**
 * ShortcutManager — Centralized keyboard shortcut system for HyperRelay
 * Phase 25: Keyboard Shortcuts & Accessibility
 *
 * Self-contained IIFE module. Exposes window.ShortcutManager.
 * Follows the same pattern as ScrollManager and DiffViewer.
 *
 * Features:
 *   - Central shortcut registry with context-aware dispatching
 *   - OS-aware display (⌘ on macOS, Ctrl on Windows/Linux)
 *   - Modal suppression (shortcuts disabled when modals are open)
 *   - Built-in help panel with grouped shortcuts and <kbd> badges
 *   - ? key toggles help panel when no input is focused
 *   - Graceful degradation (existing handlers remain untouched)
 */
window.ShortcutManager = (function () {
    'use strict';

    // ─── Constants ───────────────────────────────────────────────────
    const _isMac = typeof navigator !== 'undefined' &&
        /Mac|iPod|iPhone|iPad/.test(navigator.platform);

    const STYLE_ID = 'shortcut-manager-styles';
    const HELP_PANEL_ID = 'shortcut-help-panel';

    // Category display order and labels for the help panel
    const CATEGORY_ORDER = [
        { key: 'general',   label: 'General' },
        { key: 'chat',      label: 'Chat Input' },
        { key: 'streaming', label: 'Streaming' },
        { key: 'tools',     label: 'Tools' }
    ];

    // ─── State ───────────────────────────────────────────────────────
    /** @type {Map<string, ShortcutDefinition>} */
    let _shortcuts = new Map();
    let _initialized = false;
    let _helpVisible = false;
    let _previouslyFocused = null; // For restoring focus after help panel closes

    // ─── Types (JSDoc) ──────────────────────────────────────────────
    /**
     * @typedef {Object} ShortcutDefinition
     * @property {string}   id          - Unique identifier
     * @property {string}   key         - Key value (e.g., 'l', 'Enter', 'Escape', '/')
     * @property {string[]} modifiers   - Modifier keys: 'ctrl', 'shift', 'alt', 'meta'
     * @property {string}   description - Human-readable description
     * @property {Function} action      - Callback to execute
     * @property {string}   context     - 'global' | 'chat' | 'editor' | 'modal'
     * @property {string}   category    - 'general' | 'chat' | 'streaming' | 'tools'
     * @property {boolean}  enabled     - Whether the shortcut is active
     * @property {boolean}  [hidden]    - If true, excluded from help panel
     */

    // ─── CSS Injection ──────────────────────────────────────────────
    function _injectStyles() {
        if (document.getElementById(STYLE_ID)) return;

        const style = document.createElement('style');
        style.id = STYLE_ID;
        style.textContent = `
            /* ShortcutManager — Help Panel Overlay */
            #${HELP_PANEL_ID} {
                position: fixed;
                inset: 0;
                z-index: 99999;
                display: flex;
                align-items: center;
                justify-content: center;
                background: rgba(0, 0, 0, 0.6);
                backdrop-filter: blur(4px);
                -webkit-backdrop-filter: blur(4px);
                opacity: 0;
                transition: opacity 150ms ease;
                pointer-events: none;
            }
            #${HELP_PANEL_ID}.sm-visible {
                opacity: 1;
                pointer-events: auto;
            }

            /* Card */
            .sm-help-card {
                background: #1c1c1e;
                border: 1px solid #3f3f46;
                border-radius: 12px;
                width: 520px;
                max-width: 92vw;
                max-height: 80vh;
                overflow-y: auto;
                box-shadow: 0 25px 50px -12px rgba(0, 0, 0, 0.5);
                transform: scale(0.95);
                transition: transform 150ms ease;
            }
            #${HELP_PANEL_ID}.sm-visible .sm-help-card {
                transform: scale(1);
            }

            /* Header */
            .sm-help-header {
                display: flex;
                align-items: center;
                justify-content: space-between;
                padding: 16px 20px 12px;
                border-bottom: 1px solid #27272a;
            }
            .sm-help-title {
                font-size: 15px;
                font-weight: 600;
                color: #e4e4e7;
                display: flex;
                align-items: center;
                gap: 8px;
            }
            .sm-help-close {
                background: none;
                border: none;
                color: #71717a;
                cursor: pointer;
                font-size: 18px;
                padding: 4px 8px;
                border-radius: 6px;
                transition: background 150ms, color 150ms;
                line-height: 1;
            }
            .sm-help-close:hover {
                background: #27272a;
                color: #e4e4e7;
            }

            /* Body */
            .sm-help-body {
                padding: 12px 20px 20px;
            }

            /* Category Group */
            .sm-category {
                margin-bottom: 16px;
            }
            .sm-category:last-child {
                margin-bottom: 0;
            }
            .sm-category-label {
                font-size: 10px;
                font-weight: 700;
                text-transform: uppercase;
                letter-spacing: 1.2px;
                color: #71717a;
                margin-bottom: 8px;
                padding-left: 2px;
            }

            /* Shortcut Row */
            .sm-shortcut-row {
                display: flex;
                align-items: center;
                justify-content: space-between;
                padding: 6px 8px;
                border-radius: 6px;
                transition: background 100ms;
            }
            .sm-shortcut-row:hover {
                background: #27272a;
            }
            .sm-shortcut-keys {
                display: flex;
                align-items: center;
                gap: 4px;
                flex-shrink: 0;
            }
            .sm-shortcut-desc {
                font-size: 13px;
                color: #a1a1aa;
                text-align: right;
                margin-left: 16px;
            }

            /* Keyboard Badge */
            .sm-kbd {
                display: inline-flex;
                align-items: center;
                justify-content: center;
                min-width: 24px;
                height: 24px;
                padding: 0 6px;
                background: #27272a;
                border: 1px solid #3f3f46;
                border-bottom-width: 2px;
                border-radius: 5px;
                font-family: 'SF Mono', 'Cascadia Code', 'JetBrains Mono', 'Fira Code', monospace;
                font-size: 11px;
                font-weight: 500;
                color: #d4d4d8;
                line-height: 1;
                white-space: nowrap;
            }
            .sm-kbd-plus {
                color: #52525b;
                font-size: 10px;
                margin: 0 1px;
                user-select: none;
            }

            /* Footer */
            .sm-help-footer {
                padding: 10px 20px;
                border-top: 1px solid #27272a;
                text-align: center;
                font-size: 11px;
                color: #52525b;
            }

            /* Scrollbar */
            .sm-help-card::-webkit-scrollbar {
                width: 6px;
            }
            .sm-help-card::-webkit-scrollbar-track {
                background: transparent;
            }
            .sm-help-card::-webkit-scrollbar-thumb {
                background: #3f3f46;
                border-radius: 3px;
            }
        `;
        document.head.appendChild(style);
    }

    // ─── OS-Aware Formatting ────────────────────────────────────────

    /**
     * Format a single modifier for display.
     * @param {string} mod - 'ctrl', 'shift', 'alt', 'meta'
     * @returns {string}
     */
    function _formatModifier(mod) {
        const lower = mod.toLowerCase();
        if (_isMac) {
            switch (lower) {
                case 'ctrl':  return '⌘';
                case 'meta':  return '⌘';
                case 'shift': return '⇧';
                case 'alt':   return '⌥';
                default:      return mod;
            }
        }
        switch (lower) {
            case 'ctrl':  return 'Ctrl';
            case 'meta':  return 'Win';
            case 'shift': return 'Shift';
            case 'alt':   return 'Alt';
            default:      return mod;
        }
    }

    /**
     * Format a key for display.
     * @param {string} key
     * @returns {string}
     */
    function _formatKey(key) {
        const map = {
            'Enter':     '↵ Enter',
            'Escape':    'Esc',
            'ArrowUp':   '↑',
            'ArrowDown': '↓',
            'ArrowLeft': '←',
            'ArrowRight':'→',
            ' ':         'Space',
            'Backspace': '⌫',
            'Delete':    'Del',
            'Tab':       'Tab',
            '?':         '?',
            '/':         '/'
        };
        return map[key] || key.toUpperCase();
    }

    /**
     * Build the display string for a shortcut (used in help panel).
     * Returns an array of parts: { type: 'mod'|'key'|'plus', text }
     * @param {ShortcutDefinition} def
     * @returns {{ type: string, text: string }[]}
     */
    function _formatShortcutParts(def) {
        const parts = [];
        const mods = def.modifiers || [];

        // Sort modifiers: ctrl → shift → alt
        const sortOrder = { ctrl: 0, meta: 0, shift: 1, alt: 2 };
        const sorted = [...mods].sort((a, b) =>
            (sortOrder[a.toLowerCase()] ?? 3) - (sortOrder[b.toLowerCase()] ?? 3)
        );

        sorted.forEach((mod, i) => {
            if (i > 0) parts.push({ type: 'plus', text: '+' });
            parts.push({ type: 'mod', text: _formatModifier(mod) });
        });

        if (sorted.length > 0) parts.push({ type: 'plus', text: '+' });
        parts.push({ type: 'key', text: _formatKey(def.key) });

        return parts;
    }

    /**
     * Public API: format a shortcut as a plain string (e.g. "Ctrl+L").
     * @param {ShortcutDefinition} def
     * @returns {string}
     */
    function formatShortcut(def) {
        return _formatShortcutParts(def)
            .filter(p => p.type !== 'plus')
            .map(p => p.text)
            .join('+');
    }

    // ─── Detection Helpers ──────────────────────────────────────────

    /**
     * Check if any modal/overlay/dialog is currently open.
     * @returns {boolean}
     */
    function _isModalOpen() {
        if (_helpVisible) return true;   // the help panel itself counts as a modal
        if (document.querySelector('dialog[open]')) return true;   // a native <dialog> too (argonglobal-b)

        // Common modal/overlay patterns used in HyperRelay
        const selectors = [
            '[role="dialog"]',
            '.modal-overlay',
            '.fixed.inset-0[style*="z-index"]',
            '#confirm-overlay',
            '#shortcut-help-panel.sm-visible'
        ];

        for (const sel of selectors) {
            try {
                const el = document.querySelector(sel);
                if (el && el.offsetParent !== null) return true;
            } catch (_) { /* invalid selector, skip */ }
        }

        return false;
    }

    /**
     * Check if the currently focused element is a text input.
     * @returns {boolean}
     */
    function _isInputFocused() {
        const el = document.activeElement;
        if (!el) return false;

        const tag = el.tagName;
        if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return true;
        if (el.isContentEditable) return true;

        return false;
    }

    // ─── Event Matching ─────────────────────────────────────────────

    /**
     * Check if a keyboard event matches a shortcut definition.
     * @param {ShortcutDefinition} def
     * @param {KeyboardEvent} event
     * @returns {boolean}
     */
    function _matchesEvent(def, event) {
        // Key match (case-insensitive for letters)
        const eventKey = event.key;
        const defKey = def.key;

        if (eventKey.toLowerCase() !== defKey.toLowerCase() && eventKey !== defKey) {
            return false;
        }

        // Modifier matching
        const mods = (def.modifiers || []).map(m => m.toLowerCase());
        const wantCtrl  = mods.includes('ctrl') || mods.includes('meta');
        const wantShift = mods.includes('shift');
        const wantAlt   = mods.includes('alt');

        // On Mac, treat metaKey as ctrl equivalent
        const hasCtrl = _isMac ? (event.metaKey || event.ctrlKey) : event.ctrlKey;

        if (wantCtrl  !== hasCtrl)       return false;
        if (wantShift !== event.shiftKey) return false;
        if (wantAlt   !== event.altKey)   return false;

        // Ensure no extra modifiers are pressed
        if (!wantCtrl && (_isMac ? event.metaKey : false)) return false;

        return true;
    }

    // ─── Central Dispatcher ─────────────────────────────────────────

    /**
     * Main keydown handler on document. Dispatches to registered shortcuts.
     * @param {KeyboardEvent} event
     */
    function _handleKeydown(event) {
        // If a previous handler already consumed this event, skip
        if (event.defaultPrevented) return;

        // Special: ? key to toggle help (only when not in an input)
        if (event.key === '?' && !_isInputFocused()) {
            event.preventDefault();
            if (_helpVisible) {
                hideHelp();
            } else {
                showHelp();
            }
            return;
        }

        // If help panel is visible, only allow Escape to close it
        if (_helpVisible) {
            if (event.key === 'Escape') {
                event.preventDefault();
                hideHelp();
            }
            return;
        }

        // Modal suppression: when a modal is open, only allow Escape for modal context
        const modalOpen = _isModalOpen();

        // Iterate registered shortcuts and find a match
        for (const [, def] of _shortcuts) {
            if (!def.enabled) continue;
            if (!_matchesEvent(def, event)) continue;

            // Context checks
            if (modalOpen && def.context !== 'modal') continue;

            if (def.context === 'chat') {
                // Chat context: only fire when prompt-input is focused
                const input = document.getElementById('prompt-input');
                if (!input || document.activeElement !== input) continue;
            }

            // Guard: bare single-character global shortcuts must not steal
            // keystrokes from text inputs (e.g. '/' for slash commands).
            // Special keys like Escape/Enter (key.length > 1) are unaffected.
            if (def.context === 'global'
                && (!def.modifiers || def.modifiers.length === 0)
                && def.key.length === 1
                && _isInputFocused()) {
                continue;
            }

            // Execute the action
            event.preventDefault();
            try {
                def.action();
            } catch (err) {
                console.error('[ShortcutManager] Error executing shortcut', def.id, err);
            }
            return; // First match wins
        }
    }

    // ─── Help Panel ─────────────────────────────────────────────────

    /**
     * Build and return the help panel DOM element.
     * @returns {HTMLElement}
     */
    function _buildHelpPanel() {
        const overlay = document.createElement('div');
        overlay.id = HELP_PANEL_ID;
        overlay.setAttribute('role', 'dialog');
        overlay.setAttribute('aria-label', 'Keyboard shortcuts');

        // Group shortcuts by category
        const grouped = {};
        for (const [, def] of _shortcuts) {
            if (def.hidden) continue;
            const cat = def.category || 'general';
            if (!grouped[cat]) grouped[cat] = [];
            grouped[cat].push(def);
        }

        // Build HTML
        let bodyHtml = '';
        for (const { key, label } of CATEGORY_ORDER) {
            const items = grouped[key];
            if (!items || items.length === 0) continue;

            let rowsHtml = '';
            for (const def of items) {
                const parts = _formatShortcutParts(def);
                const keysHtml = parts.map(p => {
                    if (p.type === 'plus') return `<span class="sm-kbd-plus">${p.text}</span>`;
                    return `<kbd class="sm-kbd">${p.text}</kbd>`;
                }).join('');

                rowsHtml += `
                    <div class="sm-shortcut-row">
                        <div class="sm-shortcut-keys">${keysHtml}</div>
                        <div class="sm-shortcut-desc">${_escapeHtml(def.description)}</div>
                    </div>`;
            }

            bodyHtml += `
                <div class="sm-category">
                    <div class="sm-category-label">${_escapeHtml(label)}</div>
                    ${rowsHtml}
                </div>`;
        }

        const modKey = _isMac ? '⌘' : 'Ctrl';

        overlay.innerHTML = `
            <div class="sm-help-card">
                <div class="sm-help-header">
                    <div class="sm-help-title">
                        <i class="fa-regular fa-keyboard" style="color:#a78bfa;"></i>
                        Keyboard Shortcuts
                    </div>
                    <button class="sm-help-close" aria-label="Close" title="Close">&times;</button>
                </div>
                <div class="sm-help-body">
                    ${bodyHtml}
                </div>
                <div class="sm-help-footer">
                    Press <kbd class="sm-kbd" style="font-size:10px;">?</kbd> or
                    <kbd class="sm-kbd" style="font-size:10px;">Esc</kbd> to close
                </div>
            </div>`;

        // Close button
        overlay.querySelector('.sm-help-close').addEventListener('click', hideHelp);

        // Click outside card to close
        overlay.addEventListener('click', (e) => {
            if (e.target === overlay) hideHelp();
        });

        return overlay;
    }

    /**
     * Escape HTML to prevent XSS in help panel.
     * @param {string} str
     * @returns {string}
     */
    function _escapeHtml(str) {
        const div = document.createElement('div');
        div.textContent = str;
        return div.innerHTML;
    }

    /**
     * Show the keyboard shortcuts help panel.
     */
    function showHelp() {
        if (_helpVisible) return;

        _previouslyFocused = document.activeElement;
        _helpVisible = true;

        // Remove existing panel if any, then rebuild (reflects current registry)
        let existing = document.getElementById(HELP_PANEL_ID);
        if (existing) existing.remove();

        const panel = _buildHelpPanel();
        document.body.appendChild(panel);

        // Trigger animation
        requestAnimationFrame(() => {
            requestAnimationFrame(() => {
                panel.classList.add('sm-visible');
            });
        });

        // Focus the close button for accessibility
        const closeBtn = panel.querySelector('.sm-help-close');
        if (closeBtn) closeBtn.focus();
    }

    /**
     * Hide the keyboard shortcuts help panel.
     */
    function hideHelp() {
        if (!_helpVisible) return;
        _helpVisible = false;

        const panel = document.getElementById(HELP_PANEL_ID);
        if (panel) {
            panel.classList.remove('sm-visible');
            // Remove after transition
            setTimeout(() => {
                if (panel.parentNode) panel.remove();
            }, 200);
        }

        // Restore focus
        if (_previouslyFocused && typeof _previouslyFocused.focus === 'function') {
            _previouslyFocused.focus();
            _previouslyFocused = null;
        }
    }

    // ─── Public API ─────────────────────────────────────────────────

    /**
     * Initialize the ShortcutManager. Attaches the global keydown listener.
     */
    function init() {
        if (_initialized) return;

        _injectStyles();
        document.addEventListener('keydown', _handleKeydown, false);
        _initialized = true;
        console.log('[ShortcutManager] Initialized (OS:', _isMac ? 'macOS' : 'Windows/Linux', ')');
    }

    /**
     * Tear down ShortcutManager. Removes listener and clears registry.
     */
    function destroy() {
        if (!_initialized) return;

        document.removeEventListener('keydown', _handleKeydown, false);
        _shortcuts.clear();
        _initialized = false;
        _helpVisible = false;

        const panel = document.getElementById(HELP_PANEL_ID);
        if (panel) panel.remove();

        const style = document.getElementById(STYLE_ID);
        if (style) style.remove();

        console.log('[ShortcutManager] Destroyed');
    }

    /**
     * Register a keyboard shortcut.
     * @param {ShortcutDefinition} def
     */
    function register(def) {
        if (!def || !def.id || !def.key) {
            console.warn('[ShortcutManager] Invalid shortcut definition:', def);
            return;
        }
        _shortcuts.set(def.id, {
            id: def.id,
            key: def.key,
            modifiers: def.modifiers || [],
            description: def.description || '',
            action: def.action || (() => {}),
            context: def.context || 'global',
            category: def.category || 'general',
            enabled: def.enabled !== false,
            hidden: def.hidden || false
        });
    }

    /**
     * Unregister a shortcut by id.
     * @param {string} id
     */
    function unregister(id) {
        _shortcuts.delete(id);
    }

    /**
     * Get all registered shortcuts (for external inspection).
     * @returns {ShortcutDefinition[]}
     */
    function getAll() {
        return Array.from(_shortcuts.values());
    }

    /**
     * Check if the current platform is macOS.
     * @returns {boolean}
     */
    function isMac() {
        return _isMac;
    }

    /**
     * Check if help panel is currently visible.
     * @returns {boolean}
     */
    function isHelpVisible() {
        return _helpVisible;
    }

    // ─── Expose Public API ──────────────────────────────────────────
    return {
        init:            init,
        destroy:         destroy,
        register:        register,
        unregister:      unregister,
        getAll:          getAll,
        showHelp:        showHelp,
        hideHelp:        hideHelp,
        isHelpVisible:   isHelpVisible,
        formatShortcut:  formatShortcut,
        isMac:           isMac
    };
})();

// ─── Sprint 12.7 S7 -- IDE Toolbar Shortcuts ─────────────────────
// Ctrl+B  -> toggle file explorer (delegates to window.IDEToolbar.toggleExplorer).
// Ctrl+\\ -> toggle chat panel (cascade) (delegates to window.IDEToolbar.toggleChat).
// Action closures reference window.IDEToolbar lazily so the registration is safe
// even though ide-toolbar.js loads later in the body's script sequence -- by the
// time the user presses either shortcut DOMContentLoaded has fired and the
// IDEToolbar global is populated. (Universal a11y-first reasoning per
// universal-frontend-design-master Section 6 keyboard parity rule.)
window.ShortcutManager.register({
    id: 'ide-toggle-explorer',
    key: 'b',
    modifiers: ['ctrl'],
    description: 'Toggle file explorer',
    action: function () {
        if (window.IDEToolbar) window.IDEToolbar.toggleExplorer();
    },
    context: 'global',
    category: 'general'
});
window.ShortcutManager.register({
    id: 'ide-toggle-chat-panel',
    key: '\\',
    modifiers: ['ctrl'],
    description: 'Toggle chat panel',
    action: function () {
        if (window.IDEToolbar) window.IDEToolbar.toggleChat();
    },
    context: 'global',
    category: 'general'
});
