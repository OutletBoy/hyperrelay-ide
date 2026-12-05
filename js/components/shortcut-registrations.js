// js/components/shortcut-registrations.js
// T6.8e: Keyboard shortcut registrations + tool card click delegation
// Extracted from index.html inline script

// ── Tool Card Click Delegation ──
// Phase 30.5: Clickable tool cards → open file in editor.
// Uses delegation on chatHistory so handlers survive Virtual DOM Swap (innerHTML replace).
(function initToolCardClickDelegation() {
    const chatHistory = document.getElementById('chat-history');
    if (!chatHistory) return;

    chatHistory.addEventListener('click', function (e) {
        // Only handle clicks inside .tool-card elements
        var toolCard = e.target.closest('.tool-card');
        if (!toolCard) return;
        // Exclude clicks on interactive sub-elements (args, buttons, details/summary)
        if (e.target.closest('.args-container')) return;
        if (e.target.closest('button')) return;
        if (e.target.closest('details')) return;
        if (e.target.closest('summary')) return;

        // Resolve filepath: prefer explicit attr, then adjacent diff widget
        var filepath = toolCard.getAttribute('data-filepath') || '';
        if (!filepath) {
            var sibling = toolCard.nextElementSibling;
            if (sibling && sibling.classList.contains('diff-widget')) {
                filepath = sibling.getAttribute('data-filepath') || '';
            }
        }
        if (filepath && typeof window.openFileInEditor === 'function') {
            window.openFileInEditor(filepath);
        }
    });
})();

// ── ShortcutManager Registrations ──
if (window.ShortcutManager) {
    window.ShortcutManager.init();

    // ── General ──
    window.ShortcutManager.register({
        id: 'new-chat',
        key: 'l',
        modifiers: ['ctrl'],
        description: 'Start a new chat',
        action: function () { if (typeof createNewChat === 'function') createNewChat(); },
        context: 'global',
        category: 'general',
        enabled: true
    });

    window.ShortcutManager.register({
        id: 'focus-input',
        key: '/',
        modifiers: ['ctrl'],
        description: 'Focus chat input',
        action: function () {
            var inp = document.getElementById('prompt-input');
            if (inp) inp.focus();
        },
        context: 'global',
        category: 'general',
        enabled: true
    });

    window.ShortcutManager.register({
        id: 'open-settings',
        key: ',',
        modifiers: ['ctrl'],
        description: 'Open settings (focus search)',
        action: function () {
            if (window.settingsModal && typeof window.settingsModal.open === 'function') {
                window.settingsModal.open({ focus: 'search' });
            }
        },
        context: 'global',
        category: 'general',
        enabled: true
    });

    // ── Streaming ──
    window.ShortcutManager.register({
        id: 'escape-action',
        key: 'Escape',
        modifiers: [],
        description: 'Stop generation / clear input',
        action: function () {
            // Priority 1: Click the actual stop button if visible (ensures response is saved)
            var stopBtn = document.getElementById('stop-btn');
            if (stopBtn && !stopBtn.classList.contains('hidden')) {
                stopBtn.click();
                return;
            }
            // Priority 2: Clear/blur input
            var inp = document.getElementById('prompt-input');
            if (inp && document.activeElement === inp) {
                if (inp.value.trim()) {
                    inp.value = '';
                    inp.style.height = 'auto';
                } else {
                    inp.blur();
                }
            }
        },
        context: 'global',
        category: 'streaming',
        enabled: true
    });

    // ── Tools ──
    window.ShortcutManager.register({
        id: 'toggle-artifacts',
        key: 'A',
        modifiers: ['ctrl', 'shift'],
        description: 'Toggle artifacts panel',
        action: function () { },
        context: 'global',
        category: 'tools',
        enabled: false
    });

    // ── Chat Input (display-only entries for help panel) ──
    window.ShortcutManager.register({
        id: 'help-enter-send',
        key: 'Enter',
        modifiers: [],
        description: 'Send message',
        action: function () { },
        context: 'chat',
        category: 'chat',
        enabled: false,
        hidden: false
    });

    window.ShortcutManager.register({
        id: 'help-shift-enter',
        key: 'Enter',
        modifiers: ['shift'],
        description: 'Insert newline',
        action: function () { },
        context: 'chat',
        category: 'chat',
        enabled: false,
        hidden: false
    });

    window.ShortcutManager.register({
        id: 'help-up-arrow',
        key: 'ArrowUp',
        modifiers: [],
        description: 'Edit last message (empty input)',
        action: function () { },
        context: 'chat',
        category: 'chat',
        enabled: false,
        hidden: false
    });

    window.ShortcutManager.register({
        id: 'help-slash-commands',
        key: '/',
        modifiers: [],
        description: 'Browse & invoke skill slash commands',
        action: function () { },
        context: 'chat',
        category: 'chat',
        enabled: false,
        hidden: false
    });

    // ── Search (Phase 26) ──
    window.ShortcutManager.register({
        id: 'search-in-chat',
        key: 'f',
        modifiers: ['ctrl'],
        description: 'Search in current chat',
        action: function () {
            if (window.ChatSearch) window.ChatSearch.openInChat();
        },
        context: 'global',
        category: 'general',
        enabled: true
    });

    window.ShortcutManager.register({
        id: 'search-all-chats',
        key: 'f',
        modifiers: ['ctrl', 'shift'],
        description: 'Search across all chats',
        action: function () {
            if (window.ChatSearch) window.ChatSearch.openCrossChat();
        },
        context: 'global',
        category: 'general',
        enabled: true
    });

    // ── Interaction Mode Cycling ──
    window.ShortcutManager.register({
        id: 'cycle-interaction-mode',
        key: 'm',
        modifiers: ['ctrl'],
        description: 'Cycle interaction mode (Pure Chat → Web Chat → Codebase Chat → Ask First → Auto-Edit → Full Auto). Heartbeat + Bypass: panel/consent only.',
        action: function () {
            // C2 Slice F1: web_chat + chat join the cycle. heartbeat excluded (B4-α, panel-only);
            // bypass excluded (its consent modal must never be keyboard-bypassed -- F3 safety).
            var order = ['strict_chat', 'web_chat', 'chat', 'code', 'semiauto', 'auto'];
            var idx = order.indexOf(window.interactionMode || 'code');
            var next = order[(idx + 1) % order.length];
            setInteractionMode(next);
        },
        context: 'global',
        category: 'general',
        enabled: true
    });

    // ── Phase 29: Staging Accept/Reject ──
    window.ShortcutManager.register({
        id: 'staging-accept',
        key: 'e',
        modifiers: ['ctrl'],
        description: 'Accept (Confirm) most recent staged file change',
        action: function () {
            // Find last pending staged diff widget and click its Confirm button
            var widgets = document.querySelectorAll('.diff-widget.diff-staged');
            if (widgets.length === 0) return;
            var last = widgets[widgets.length - 1];
            var btn = last.querySelector('.diff-accept-btn:not(:disabled)');
            if (btn) btn.click();
        },
        context: 'global',
        category: 'tools',
        enabled: true
    });

    window.ShortcutManager.register({
        id: 'staging-reject',
        key: 'e',
        modifiers: ['ctrl', 'shift'],
        description: 'Reject (Revert) most recent staged file change',
        action: function () {
            var widgets = document.querySelectorAll('.diff-widget.diff-staged');
            if (widgets.length === 0) return;
            var last = widgets[widgets.length - 1];
            var btn = last.querySelector('.diff-reject-btn:not(:disabled)');
            if (btn) btn.click();
        },
        context: 'global',
        category: 'tools',
        enabled: true
    });

}
