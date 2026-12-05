/**
 * ChatSearch — Dual-mode chat search for HyperRelay
 * Phase 26: Chat Search
 *
 * Self-contained IIFE module. Exposes window.ChatSearch.
 * Follows the same pattern as ShortcutManager and ScrollManager.
 *
 * Features:
 *   - In-chat search (Ctrl+F): client-side TreeWalker-based highlighting
 *   - Cross-chat search (Ctrl+Shift+F): server-side search with result navigation
 *   - Match navigation with counter (▲ ▼ "3 of 12")
 *   - Zero-residue cleanup on close (normalize() restores original DOM)
 *   - XSS-safe: all highlighting via DOM API, never innerHTML with user input
 *   - Debounced input for performance
 */
window.ChatSearch = (function () {
    'use strict';

    // ─── Constants ───────────────────────────────────────────────────
    const STYLE_ID = 'chat-search-styles';
    const SEARCH_BAR_ID = 'cs-search-bar';
    const CROSS_PANEL_ID = 'cs-cross-panel';
    const HIGHLIGHT_CLASS = 'cs-highlight';
    const HIGHLIGHT_ACTIVE_CLASS = 'cs-highlight-active';
    const DEBOUNCE_IN_CHAT = 150;   // ms
    const DEBOUNCE_CROSS_CHAT = 300; // ms
    const MIN_QUERY_LENGTH = 2;

    // ─── State ───────────────────────────────────────────────────────
    let _initialized = false;
    let _containerSelector = '#chat-history';
    let _container = null;

    // In-chat search state
    let _inChatOpen = false;
    let _inChatQuery = '';
    let _matches = [];        // Array of <mark> elements
    let _activeIndex = -1;
    let _debounceTimer = null;

    // Cross-chat search state
    let _crossChatOpen = false;
    let _crossDebounceTimer = null;
    let _crossAbortController = null;

    // ─── CSS Injection ───────────────────────────────────────────────
    function _injectStyles() {
        if (document.getElementById(STYLE_ID)) return;

        var style = document.createElement('style');
        style.id = STYLE_ID;
        style.textContent = [
            '/* Phase 26: ChatSearch Styles */',

            // ── In-Chat Search Bar ──
            '#' + SEARCH_BAR_ID + ' {',
            '    position: sticky;',
            '    top: 0;',
            '    left: 0;',
            '    right: 0;',
            '    z-index: 1000;',
            '    display: flex;',
            '    align-items: center;',
            '    gap: 6px;',
            '    padding: 8px 12px;',
            '    background: #1c1c1e;',
            '    border-bottom: 1px solid #3f3f46;',
            '    box-shadow: 0 4px 12px rgba(0,0,0,0.3);',
            '    font-family: "Inter", system-ui, sans-serif;',
            '    animation: cs-slide-down 150ms ease;',
            '}',

            '@keyframes cs-slide-down {',
            '    from { transform: translateY(-100%); opacity: 0; }',
            '    to   { transform: translateY(0);     opacity: 1; }',
            '}',

            '#' + SEARCH_BAR_ID + ' .cs-input {',
            '    flex: 1;',
            '    min-width: 0;',
            '    background: #27272a;',
            '    border: 1px solid #3f3f46;',
            '    border-radius: 6px;',
            '    padding: 6px 10px;',
            '    font-size: 13px;',
            '    color: #e4e4e7;',
            '    outline: none;',
            '    transition: border-color 150ms;',
            '}',
            '#' + SEARCH_BAR_ID + ' .cs-input:focus {',
            '    border-color: #6366f1;',
            '}',
            '#' + SEARCH_BAR_ID + ' .cs-input::placeholder {',
            '    color: #71717a;',
            '}',

            '#' + SEARCH_BAR_ID + ' .cs-counter {',
            '    font-size: 12px;',
            '    color: #a1a1aa;',
            '    white-space: nowrap;',
            '    min-width: 60px;',
            '    text-align: center;',
            '}',

            '#' + SEARCH_BAR_ID + ' .cs-btn {',
            '    background: none;',
            '    border: 1px solid #3f3f46;',
            '    border-radius: 5px;',
            '    color: #a1a1aa;',
            '    cursor: pointer;',
            '    width: 28px;',
            '    height: 28px;',
            '    display: flex;',
            '    align-items: center;',
            '    justify-content: center;',
            '    font-size: 12px;',
            '    transition: background 100ms, color 100ms, border-color 100ms;',
            '    padding: 0;',
            '}',
            '#' + SEARCH_BAR_ID + ' .cs-btn:hover {',
            '    background: #3f3f46;',
            '    color: #e4e4e7;',
            '    border-color: #52525b;',
            '}',
            '#' + SEARCH_BAR_ID + ' .cs-btn:active {',
            '    background: #52525b;',
            '}',
            '#' + SEARCH_BAR_ID + ' .cs-btn[disabled] {',
            '    opacity: 0.4;',
            '    cursor: default;',
            '}',

            // ── Match Highlights ──
            '.' + HIGHLIGHT_CLASS + ' {',
            '    background: rgba(250, 204, 21, 0.35);',
            '    border-radius: 2px;',
            '    padding: 0 1px;',
            '    transition: background 150ms;',
            '}',
            '.' + HIGHLIGHT_ACTIVE_CLASS + ' {',
            '    background: rgba(250, 204, 21, 0.8);',
            '    outline: 2px solid #eab308;',
            '    outline-offset: 0px;',
            '    border-radius: 2px;',
            '}',

            // ── Cross-Chat Search Panel ──
            '#' + CROSS_PANEL_ID + ' {',
            '    position: fixed;',
            '    inset: 0;',
            '    z-index: 99998;',
            '    display: flex;',
            '    align-items: flex-start;',
            '    justify-content: center;',
            '    padding-top: 80px;',
            '    background: rgba(0, 0, 0, 0.6);',
            '    backdrop-filter: blur(4px);',
            '    -webkit-backdrop-filter: blur(4px);',
            '    opacity: 0;',
            '    transition: opacity 150ms ease;',
            '    pointer-events: none;',
            '    font-family: "Inter", system-ui, sans-serif;',
            '}',
            '#' + CROSS_PANEL_ID + '.cs-visible {',
            '    opacity: 1;',
            '    pointer-events: auto;',
            '}',

            '.cs-cross-card {',
            '    background: #1c1c1e;',
            '    border: 1px solid #3f3f46;',
            '    border-radius: 12px;',
            '    width: 580px;',
            '    max-width: 92vw;',
            '    max-height: 70vh;',
            '    display: flex;',
            '    flex-direction: column;',
            '    box-shadow: 0 25px 50px -12px rgba(0, 0, 0, 0.5);',
            '    transform: scale(0.95) translateY(-8px);',
            '    transition: transform 150ms ease;',
            '}',
            '#' + CROSS_PANEL_ID + '.cs-visible .cs-cross-card {',
            '    transform: scale(1) translateY(0);',
            '}',

            '.cs-cross-header {',
            '    display: flex;',
            '    align-items: center;',
            '    gap: 8px;',
            '    padding: 14px 16px 10px;',
            '    border-bottom: 1px solid #27272a;',
            '    flex-shrink: 0;',
            '}',
            '.cs-cross-header .cs-cross-icon {',
            '    color: #a78bfa;',
            '    font-size: 14px;',
            '    flex-shrink: 0;',
            '}',
            '.cs-cross-header input {',
            '    flex: 1;',
            '    min-width: 0;',
            '    background: transparent;',
            '    border: none;',
            '    font-size: 14px;',
            '    color: #e4e4e7;',
            '    outline: none;',
            '}',
            '.cs-cross-header input::placeholder {',
            '    color: #71717a;',
            '}',
            '.cs-cross-close {',
            '    background: none;',
            '    border: none;',
            '    color: #71717a;',
            '    cursor: pointer;',
            '    font-size: 16px;',
            '    padding: 4px 8px;',
            '    border-radius: 6px;',
            '    transition: background 150ms, color 150ms;',
            '    line-height: 1;',
            '}',
            '.cs-cross-close:hover {',
            '    background: #27272a;',
            '    color: #e4e4e7;',
            '}',

            '.cs-cross-body {',
            '    overflow-y: auto;',
            '    flex: 1;',
            '    min-height: 0;',
            '}',

            '.cs-cross-empty {',
            '    padding: 32px 16px;',
            '    text-align: center;',
            '    color: #52525b;',
            '    font-size: 13px;',
            '}',

            '.cs-cross-loading {',
            '    padding: 24px 16px;',
            '    text-align: center;',
            '    color: #71717a;',
            '    font-size: 13px;',
            '}',

            '.cs-result-item {',
            '    padding: 10px 16px;',
            '    border-bottom: 1px solid #27272a;',
            '    cursor: pointer;',
            '    transition: background 100ms;',
            '}',
            '.cs-result-item:last-child {',
            '    border-bottom: none;',
            '}',
            '.cs-result-item:hover {',
            '    background: #27272a;',
            '}',

            '.cs-result-header {',
            '    display: flex;',
            '    align-items: center;',
            '    justify-content: space-between;',
            '    margin-bottom: 4px;',
            '}',
            '.cs-result-chat {',
            '    font-size: 12px;',
            '    font-weight: 600;',
            '    color: #a1a1aa;',
            '    display: flex;',
            '    align-items: center;',
            '    gap: 5px;',
            '}',
            '.cs-result-chat i {',
            '    color: #6366f1;',
            '    font-size: 11px;',
            '}',
            '.cs-result-time {',
            '    font-size: 11px;',
            '    color: #52525b;',
            '}',

            '.cs-result-role {',
            '    display: inline-block;',
            '    font-size: 10px;',
            '    font-weight: 700;',
            '    text-transform: uppercase;',
            '    letter-spacing: 0.5px;',
            '    padding: 1px 5px;',
            '    border-radius: 3px;',
            '    margin-right: 6px;',
            '}',
            '.cs-role-user {',
            '    background: #1e3a5f;',
            '    color: #60a5fa;',
            '}',
            '.cs-role-assistant {',
            '    background: #3b1f6e;',
            '    color: #a78bfa;',
            '}',
            '.cs-role-system {',
            '    background: #3f3f46;',
            '    color: #a1a1aa;',
            '}',

            '.cs-result-snippet {',
            '    font-size: 12px;',
            '    color: #a1a1aa;',
            '    line-height: 1.5;',
            '    overflow: hidden;',
            '    display: -webkit-box;',
            '    -webkit-line-clamp: 2;',
            '    -webkit-box-orient: vertical;',
            '}',
            '.cs-result-snippet mark {',
            '    background: rgba(250, 204, 21, 0.45);',
            '    color: #fef08a;',
            '    border-radius: 2px;',
            '    padding: 0 1px;',
            '}',

            '.cs-cross-footer {',
            '    padding: 8px 16px;',
            '    border-top: 1px solid #27272a;',
            '    font-size: 11px;',
            '    color: #52525b;',
            '    text-align: center;',
            '    flex-shrink: 0;',
            '}',

            // ── Flash animation for navigated message ──
            '@keyframes cs-flash-highlight {',
            '    0%   { box-shadow: inset 0 0 0 2px #eab308; }',
            '    100% { box-shadow: inset 0 0 0 2px transparent; }',
            '}',
            '.cs-flash {',
            '    animation: cs-flash-highlight 1.5s ease-out;',
            '}',

            // ── Scrollbar for cross-chat body ──
            '.cs-cross-body::-webkit-scrollbar {',
            '    width: 6px;',
            '}',
            '.cs-cross-body::-webkit-scrollbar-track {',
            '    background: transparent;',
            '}',
            '.cs-cross-body::-webkit-scrollbar-thumb {',
            '    background: #3f3f46;',
            '    border-radius: 3px;',
            '}'
        ].join('\n');

        document.head.appendChild(style);
    }

    // ─── HTML Escaping ───────────────────────────────────────────────
    function _escapeHtml(str) {
        var div = document.createElement('div');
        div.textContent = str;
        return div.innerHTML;
    }

    // ─── In-Chat Search: Build Bar ───────────────────────────────────

    function _buildSearchBar() {
        var bar = document.createElement('div');
        bar.id = SEARCH_BAR_ID;

        bar.innerHTML = [
            '<input class="cs-input" type="text" placeholder="Search in chat\u2026" spellcheck="false" autocomplete="off" />',
            '<span class="cs-counter">0 of 0</span>',
            '<button class="cs-btn cs-prev" title="Previous match (Shift+Enter)" disabled>',
            '    <i class="fa-solid fa-chevron-up"></i>',
            '</button>',
            '<button class="cs-btn cs-next" title="Next match (Enter)" disabled>',
            '    <i class="fa-solid fa-chevron-down"></i>',
            '</button>',
            '<button class="cs-btn cs-close-btn" title="Close (Escape)">',
            '    <i class="fa-solid fa-xmark"></i>',
            '</button>'
        ].join('');

        // Wire events
        var input = bar.querySelector('.cs-input');
        var prevBtn = bar.querySelector('.cs-prev');
        var nextBtn = bar.querySelector('.cs-next');
        var closeBtn = bar.querySelector('.cs-close-btn');

        input.addEventListener('input', function () {
            _debounceInChatSearch(input.value);
        });

        input.addEventListener('keydown', function (e) {
            if (e.key === 'Enter' && e.shiftKey) {
                e.preventDefault();
                _prevMatch();
            } else if (e.key === 'Enter') {
                e.preventDefault();
                _nextMatch();
            } else if (e.key === 'Escape') {
                e.preventDefault();
                close();
            } else if (e.key === 'g' && e.ctrlKey) {
                e.preventDefault();
                _nextMatch();
            }
            // Stop propagation so chat shortcuts don't fire
            e.stopPropagation();
        });

        prevBtn.addEventListener('click', function () { _prevMatch(); });
        nextBtn.addEventListener('click', function () { _nextMatch(); });
        closeBtn.addEventListener('click', function () { close(); });

        return bar;
    }

    // ─── In-Chat Search: Debounce ────────────────────────────────────

    function _debounceInChatSearch(query) {
        if (_debounceTimer) clearTimeout(_debounceTimer);
        _debounceTimer = setTimeout(function () {
            _executeInChatSearch(query);
        }, DEBOUNCE_IN_CHAT);
    }

    // ─── In-Chat Search: Execute ─────────────────────────────────────

    function _executeInChatSearch(query) {
        // Clear previous highlights
        _removeAllHighlights();
        _matches = [];
        _activeIndex = -1;
        _inChatQuery = query.trim();

        if (!_inChatQuery || _inChatQuery.length < MIN_QUERY_LENGTH) {
            _updateCounter();
            _updateNavButtons();
            return;
        }

        if (!_container) return;

        // Use TreeWalker to find all text nodes in #chat-history
        var queryLower = _inChatQuery.toLowerCase();
        var walker = document.createTreeWalker(
            _container,
            NodeFilter.SHOW_TEXT,
            {
                acceptNode: function (node) {
                    // Skip nodes inside search bar itself
                    if (_isInsideElement(node, SEARCH_BAR_ID)) return NodeFilter.FILTER_REJECT;
                    // Skip script, style, textarea, input, select
                    var parent = node.parentElement;
                    if (!parent) return NodeFilter.FILTER_REJECT;
                    var tag = parent.tagName;
                    if (tag === 'SCRIPT' || tag === 'STYLE' || tag === 'TEXTAREA' ||
                        tag === 'INPUT' || tag === 'SELECT') {
                        return NodeFilter.FILTER_REJECT;
                    }
                    // Skip existing marks (shouldn't exist, but safety)
                    if (parent.classList && parent.classList.contains(HIGHLIGHT_CLASS)) {
                        return NodeFilter.FILTER_REJECT;
                    }
                    return NodeFilter.FILTER_ACCEPT;
                }
            }
        );

        // Collect all text nodes first (modifying DOM during walk is unsafe)
        var textNodes = [];
        var node;
        while ((node = walker.nextNode())) {
            if (node.nodeValue && node.nodeValue.toLowerCase().indexOf(queryLower) !== -1) {
                textNodes.push(node);
            }
        }

        // Now highlight matches in collected text nodes
        for (var i = 0; i < textNodes.length; i++) {
            _highlightInTextNode(textNodes[i], queryLower);
        }

        // Collect all mark elements (in document order)
        _matches = Array.prototype.slice.call(
            _container.querySelectorAll('.' + HIGHLIGHT_CLASS)
        );

        // Activate first match
        if (_matches.length > 0) {
            _activeIndex = 0;
            _activateMatch(0);
        }

        _updateCounter();
        _updateNavButtons();
    }

    // ─── In-Chat Search: Highlight a Text Node ──────────────────────

    function _highlightInTextNode(textNode, queryLower) {
        var text = textNode.nodeValue;
        var textLower = text.toLowerCase();
        var parent = textNode.parentNode;
        if (!parent) return;

        var pos = 0;
        var idx;
        var fragment = document.createDocumentFragment();
        var queryLen = queryLower.length;

        while ((idx = textLower.indexOf(queryLower, pos)) !== -1) {
            // Text before match
            if (idx > pos) {
                fragment.appendChild(document.createTextNode(text.substring(pos, idx)));
            }

            // Match portion — wrap in <mark>
            var mark = document.createElement('mark');
            mark.className = HIGHLIGHT_CLASS;
            mark.textContent = text.substring(idx, idx + queryLen);
            fragment.appendChild(mark);

            pos = idx + queryLen;
        }

        // Remaining text after last match
        if (pos < text.length) {
            fragment.appendChild(document.createTextNode(text.substring(pos)));
        }

        // Replace original text node with fragment
        parent.replaceChild(fragment, textNode);
    }

    // ─── In-Chat Search: Navigation ──────────────────────────────────

    function _nextMatch() {
        if (_matches.length === 0) return;
        _deactivateMatch(_activeIndex);
        _activeIndex = (_activeIndex + 1) % _matches.length;
        _activateMatch(_activeIndex);
        _updateCounter();
    }

    function _prevMatch() {
        if (_matches.length === 0) return;
        _deactivateMatch(_activeIndex);
        _activeIndex = (_activeIndex - 1 + _matches.length) % _matches.length;
        _activateMatch(_activeIndex);
        _updateCounter();
    }

    function _activateMatch(index) {
        if (index < 0 || index >= _matches.length) return;
        var mark = _matches[index];
        mark.classList.add(HIGHLIGHT_ACTIVE_CLASS);
        mark.scrollIntoView({ block: 'center', behavior: 'smooth' });
    }

    function _deactivateMatch(index) {
        if (index < 0 || index >= _matches.length) return;
        _matches[index].classList.remove(HIGHLIGHT_ACTIVE_CLASS);
    }

    // ─── In-Chat Search: Cleanup ─────────────────────────────────────

    function _removeAllHighlights() {
        if (!_container) return;

        var marks = _container.querySelectorAll('.' + HIGHLIGHT_CLASS);
        for (var i = 0; i < marks.length; i++) {
            var mark = marks[i];
            var parent = mark.parentNode;
            if (!parent) continue;

            // Replace <mark> with its text content
            var textNode = document.createTextNode(mark.textContent);
            parent.replaceChild(textNode, mark);
        }

        // Merge adjacent text nodes to restore original DOM structure
        _container.normalize();
    }

    // ─── In-Chat Search: UI Helpers ──────────────────────────────────

    function _updateCounter() {
        var bar = document.getElementById(SEARCH_BAR_ID);
        if (!bar) return;
        var counter = bar.querySelector('.cs-counter');
        if (!counter) return;

        if (_matches.length === 0) {
            counter.textContent = _inChatQuery && _inChatQuery.length >= MIN_QUERY_LENGTH
                ? 'No results'
                : '0 of 0';
            counter.style.color = _inChatQuery && _inChatQuery.length >= MIN_QUERY_LENGTH
                ? '#ef4444'
                : '#a1a1aa';
        } else {
            counter.textContent = (_activeIndex + 1) + ' of ' + _matches.length;
            counter.style.color = '#a1a1aa';
        }
    }

    function _updateNavButtons() {
        var bar = document.getElementById(SEARCH_BAR_ID);
        if (!bar) return;
        var hasMatches = _matches.length > 0;
        bar.querySelector('.cs-prev').disabled = !hasMatches;
        bar.querySelector('.cs-next').disabled = !hasMatches;
    }

    // ─── Helper: Check if node is inside a specific element ──────────

    function _isInsideElement(node, elementId) {
        var el = node.parentElement;
        while (el) {
            if (el.id === elementId) return true;
            el = el.parentElement;
        }
        return false;
    }

    // ─── Cross-Chat Search: Build Panel ──────────────────────────────

    function _buildCrossPanel() {
        var overlay = document.createElement('div');
        overlay.id = CROSS_PANEL_ID;
        overlay.setAttribute('role', 'dialog');
        overlay.setAttribute('aria-label', 'Search across all chats');

        overlay.innerHTML = [
            '<div class="cs-cross-card">',
            '    <div class="cs-cross-header">',
            '        <i class="fa-solid fa-magnifying-glass cs-cross-icon"></i>',
            '        <input type="text" placeholder="Search across all chats\u2026" spellcheck="false" autocomplete="off" />',
            '        <button class="cs-cross-close" title="Close (Escape)">&times;</button>',
            '    </div>',
            '    <div class="cs-cross-body">',
            '        <div class="cs-cross-empty">',
            '            <i class="fa-solid fa-magnifying-glass" style="font-size:24px;color:#3f3f46;margin-bottom:8px;display:block;"></i>',
            '            Type at least 2 characters to search',
            '        </div>',
            '    </div>',
            '    <div class="cs-cross-footer">',
            '        Press <kbd style="background:#27272a;border:1px solid #3f3f46;border-radius:4px;padding:1px 5px;font-size:10px;font-family:monospace;">Esc</kbd> to close',
            '    </div>',
            '</div>'
        ].join('');

        // Wire events
        var input = overlay.querySelector('.cs-cross-header input');
        var closeBtn = overlay.querySelector('.cs-cross-close');

        input.addEventListener('input', function () {
            _debounceCrossChatSearch(input.value);
        });

        input.addEventListener('keydown', function (e) {
            if (e.key === 'Escape') {
                e.preventDefault();
                closeCrossChat();
            }
            // Stop propagation so ShortcutManager doesn't interfere
            e.stopPropagation();
        });

        closeBtn.addEventListener('click', function () {
            closeCrossChat();
        });

        // Click outside card to close
        overlay.addEventListener('click', function (e) {
            if (e.target === overlay) closeCrossChat();
        });

        return overlay;
    }

    // ─── Cross-Chat Search: Debounce ─────────────────────────────────

    function _debounceCrossChatSearch(query) {
        if (_crossDebounceTimer) clearTimeout(_crossDebounceTimer);
        _crossDebounceTimer = setTimeout(function () {
            _executeCrossChatSearch(query.trim());
        }, DEBOUNCE_CROSS_CHAT);
    }

    // ─── Cross-Chat Search: Execute ──────────────────────────────────

    function _executeCrossChatSearch(query) {
        var panel = document.getElementById(CROSS_PANEL_ID);
        if (!panel) return;
        var body = panel.querySelector('.cs-cross-body');
        if (!body) return;

        // Abort any in-flight request
        if (_crossAbortController) {
            _crossAbortController.abort();
            _crossAbortController = null;
        }

        if (!query || query.length < MIN_QUERY_LENGTH) {
            body.innerHTML = '<div class="cs-cross-empty">' +
                '<i class="fa-solid fa-magnifying-glass" style="font-size:24px;color:#3f3f46;margin-bottom:8px;display:block;"></i>' +
                'Type at least 2 characters to search</div>';
            return;
        }

        // Show loading state
        body.innerHTML = '<div class="cs-cross-loading">' +
            '<i class="fa-solid fa-spinner fa-spin" style="margin-right:6px;"></i> Searching\u2026</div>';

        _crossAbortController = new AbortController();

        fetch('/api/chat/search?q=' + encodeURIComponent(query) + '&limit=50', {
            signal: _crossAbortController.signal
        })
        .then(function (res) { return res.json(); })
        .then(function (data) {
            _crossAbortController = null;
            if (!data.ok) {
                body.innerHTML = '<div class="cs-cross-empty">Search failed</div>';
                return;
            }

            if (data.results.length === 0) {
                body.innerHTML = '<div class="cs-cross-empty">' +
                    '<i class="fa-solid fa-circle-xmark" style="font-size:24px;color:#3f3f46;margin-bottom:8px;display:block;"></i>' +
                    'No results for "<strong>' + _escapeHtml(query) + '</strong>"</div>';
                return;
            }

            var html = '';
            for (var i = 0; i < data.results.length; i++) {
                var r = data.results[i];
                html += _buildResultItem(r, query);
            }

            body.innerHTML = html;

            // Wire click handlers on result items
            var items = body.querySelectorAll('.cs-result-item');
            for (var j = 0; j < items.length; j++) {
                (function (item) {
                    item.addEventListener('click', function () {
                        var chatFile = item.getAttribute('data-chat-file');
                        var msgId = item.getAttribute('data-msg-id');
                        _navigateToChatMessage(chatFile, msgId);
                    });
                })(items[j]);
            }

            // Update footer
            var footer = panel.querySelector('.cs-cross-footer');
            if (footer) {
                footer.textContent = data.total + ' result' + (data.total !== 1 ? 's' : '') + ' found';
            }
        })
        .catch(function (err) {
            _crossAbortController = null;
            if (err.name === 'AbortError') return; // Expected on rapid typing
            body.innerHTML = '<div class="cs-cross-empty">Search error: ' + _escapeHtml(err.message) + '</div>';
        });
    }

    // ─── Cross-Chat Search: Build Result Item ────────────────────────

    function _buildResultItem(result, query) {
        // Build highlighted snippet (XSS-safe)
        var snippet = _escapeHtml(result.snippet);
        var queryEscaped = _escapeHtml(query);
        // Case-insensitive highlight of query within escaped snippet
        var snippetHighlighted = _highlightSnippet(snippet, queryEscaped);

        // Chat name (remove .json extension for display)
        var chatName = result.chat_file.replace(/\.json$/i, '');

        // Role badge
        var roleClass = 'cs-role-system';
        var roleLabel = result.role || 'system';
        if (result.role === 'user') {
            roleClass = 'cs-role-user';
            roleLabel = 'You';
        } else if (result.role === 'assistant') {
            roleClass = 'cs-role-assistant';
            roleLabel = 'AI';
        }

        // Timestamp
        var timeStr = '';
        if (result.timestamp) {
            timeStr = _formatRelativeTime(result.timestamp);
        }

        return '<div class="cs-result-item" data-chat-file="' + _escapeHtml(result.chat_file) +
            '" data-msg-id="' + _escapeHtml(result.message_id) + '">' +
            '<div class="cs-result-header">' +
            '<span class="cs-result-chat"><i class="fa-regular fa-file-lines"></i> ' + _escapeHtml(chatName) + '</span>' +
            (timeStr ? '<span class="cs-result-time">' + _escapeHtml(timeStr) + '</span>' : '') +
            '</div>' +
            '<div class="cs-result-snippet">' +
            '<span class="cs-result-role ' + roleClass + '">' + _escapeHtml(roleLabel) + '</span>' +
            snippetHighlighted +
            '</div>' +
            '</div>';
    }

    // ─── Cross-Chat Search: Highlight Snippet ────────────────────────

    function _highlightSnippet(escapedSnippet, escapedQuery) {
        // Case-insensitive replacement, preserving original case
        if (!escapedQuery) return escapedSnippet;
        var lowerSnippet = escapedSnippet.toLowerCase();
        var lowerQuery = escapedQuery.toLowerCase();
        var result = '';
        var pos = 0;
        var idx;

        while ((idx = lowerSnippet.indexOf(lowerQuery, pos)) !== -1) {
            result += escapedSnippet.substring(pos, idx);
            result += '<mark>' + escapedSnippet.substring(idx, idx + escapedQuery.length) + '</mark>';
            pos = idx + escapedQuery.length;
        }
        result += escapedSnippet.substring(pos);
        return result;
    }

    // ─── Cross-Chat Search: Navigate to Result ──────────────────────

    function _navigateToChatMessage(chatFile, msgId) {
        // Close search panel first
        closeCrossChat();

        // switchChat is a global function in index.html
        if (typeof window.switchChat === 'function') {
            // Check if we need to switch chats
            var currentChat = window.currentChat || '';
            if (currentChat === chatFile) {
                // Same chat — just scroll to message
                _scrollToMessage(msgId);
            } else {
                // Different chat — switch then scroll after load
                window.switchChat(chatFile).then(function () {
                    // Small delay to allow DOM to render after pollHistory
                    setTimeout(function () {
                        _scrollToMessage(msgId);
                    }, 500);
                }).catch(function () {
                    // switchChat might not return a promise in all paths
                    setTimeout(function () {
                        _scrollToMessage(msgId);
                    }, 800);
                });
            }
        }
    }

    function _scrollToMessage(msgId) {
        if (!msgId) return;
        var msgEl = document.querySelector('[data-msg-id="' + msgId + '"]');
        if (!msgEl) return;

        msgEl.scrollIntoView({ block: 'center', behavior: 'smooth' });

        // Flash highlight effect
        msgEl.classList.remove('cs-flash');
        // Force reflow to restart animation
        void msgEl.offsetWidth;
        msgEl.classList.add('cs-flash');

        // Remove animation class after it completes
        setTimeout(function () {
            msgEl.classList.remove('cs-flash');
        }, 1600);
    }

    // ─── Time Formatting ─────────────────────────────────────────────

    function _formatRelativeTime(timestamp) {
        if (!timestamp) return '';
        try {
            var date = new Date(timestamp);
            if (isNaN(date.getTime())) return '';

            var now = new Date();
            var diffMs = now - date;
            var diffSec = Math.floor(diffMs / 1000);
            var diffMin = Math.floor(diffSec / 60);
            var diffHr = Math.floor(diffMin / 60);
            var diffDay = Math.floor(diffHr / 24);

            if (diffSec < 60) return 'Just now';
            if (diffMin < 60) return diffMin + 'm ago';
            if (diffHr < 24) return diffHr + 'h ago';
            if (diffDay < 7) return diffDay + 'd ago';

            return date.toLocaleDateString();
        } catch (e) {
            return '';
        }
    }

    // ─── Public API ──────────────────────────────────────────────────

    /**
     * Initialize ChatSearch. Must be called once after DOM is ready.
     * @param {string} containerSelector - CSS selector for chat container (default '#chat-history')
     */
    function init(containerSelector) {
        if (_initialized) return;

        _containerSelector = containerSelector || '#chat-history';
        _container = document.querySelector(_containerSelector);
        if (!_container) {
            console.warn('[ChatSearch] Container not found:', _containerSelector);
            return;
        }

        _injectStyles();
        _initialized = true;
        console.log('[ChatSearch] Initialized (container:', _containerSelector, ')');
    }

    /**
     * Open the in-chat search bar (Ctrl+F).
     */
    function openInChat() {
        if (!_initialized) return;
        if (_crossChatOpen) closeCrossChat();

        if (_inChatOpen) {
            // Already open — just refocus the input
            var existing = document.getElementById(SEARCH_BAR_ID);
            if (existing) {
                var inp = existing.querySelector('.cs-input');
                if (inp) {
                    inp.focus();
                    inp.select();
                }
            }
            return;
        }

        _inChatOpen = true;

        // Build and insert search bar
        var bar = _buildSearchBar();
        if (_container) {
            _container.insertBefore(bar, _container.firstChild);
        }

        // Focus input
        var input = bar.querySelector('.cs-input');
        if (input) {
            input.focus();
        }
    }

    /**
     * Open the cross-chat search panel (Ctrl+Shift+F).
     */
    function openCrossChat() {
        if (!_initialized) return;
        if (_inChatOpen) close();

        if (_crossChatOpen) {
            // Already open — refocus
            var existing = document.getElementById(CROSS_PANEL_ID);
            if (existing) {
                var inp = existing.querySelector('.cs-cross-header input');
                if (inp) {
                    inp.focus();
                    inp.select();
                }
            }
            return;
        }

        _crossChatOpen = true;

        // Remove existing panel if any
        var old = document.getElementById(CROSS_PANEL_ID);
        if (old) old.remove();

        var panel = _buildCrossPanel();
        document.body.appendChild(panel);

        // Trigger animation
        requestAnimationFrame(function () {
            requestAnimationFrame(function () {
                panel.classList.add('cs-visible');
            });
        });

        // Focus input
        var input = panel.querySelector('.cs-cross-header input');
        if (input) {
            setTimeout(function () { input.focus(); }, 50);
        }
    }

    /**
     * Close the in-chat search bar and remove all highlights.
     */
    function close() {
        if (!_inChatOpen) return;
        _inChatOpen = false;
        _inChatQuery = '';
        _activeIndex = -1;

        if (_debounceTimer) {
            clearTimeout(_debounceTimer);
            _debounceTimer = null;
        }

        // Remove highlights
        _removeAllHighlights();
        _matches = [];

        // Remove search bar
        var bar = document.getElementById(SEARCH_BAR_ID);
        if (bar && bar.parentNode) {
            bar.parentNode.removeChild(bar);
        }
    }

    /**
     * Close the cross-chat search panel.
     */
    function closeCrossChat() {
        if (!_crossChatOpen) return;
        _crossChatOpen = false;

        if (_crossDebounceTimer) {
            clearTimeout(_crossDebounceTimer);
            _crossDebounceTimer = null;
        }

        if (_crossAbortController) {
            _crossAbortController.abort();
            _crossAbortController = null;
        }

        var panel = document.getElementById(CROSS_PANEL_ID);
        if (panel) {
            panel.classList.remove('cs-visible');
            setTimeout(function () {
                if (panel.parentNode) panel.remove();
            }, 200);
        }
    }

    /**
     * Check if any search UI is currently open.
     * @returns {boolean}
     */
    function isOpen() {
        return _inChatOpen || _crossChatOpen;
    }

    /**
     * Tear down ChatSearch. Removes all UI, listeners, and styles.
     */
    function destroy() {
        close();
        closeCrossChat();

        _initialized = false;
        _container = null;

        var style = document.getElementById(STYLE_ID);
        if (style) style.remove();

        console.log('[ChatSearch] Destroyed');
    }

    // ─── Expose Public API ───────────────────────────────────────────
    return {
        init:           init,
        openInChat:     openInChat,
        openCrossChat:  openCrossChat,
        close:          close,
        closeCrossChat: closeCrossChat,
        isOpen:         isOpen,
        destroy:        destroy
    };
})();
