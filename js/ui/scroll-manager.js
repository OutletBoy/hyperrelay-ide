/**
 * Phase 24: Smart Auto-Scroll + Loading States
 *
 * Production-grade scroll behavior manager for the chat panel.
 * Respects user scroll position — never force-scrolls when the user has
 * scrolled up to read previous messages. Shows a "↓ New messages" badge
 * when content arrives while scrolled up, and provides loading skeletons
 * and a typing indicator for polished UX.
 *
 * Follows the established IIFE pattern (CodeActions, DiffViewer).
 *
 * Usage:
 *   window.ScrollManager.init('#chat-history');
 *   window.ScrollManager.onContentAdded();   // after any DOM mutation
 *   window.ScrollManager.scrollToBottom(true); // force scroll (user action)
 *   const at = window.ScrollManager.captureReadingPosition(); // before a re-render
 *   window.ScrollManager.restoreReadingPosition(at);          // after it
 *
 * A person at the bottom is also followed through content that grows after
 * its code returned (a ResizeObserver on each thread child).
 */

const ScrollManager = (() => {
    // ─── Constants ───────────────────────────────────────────────────────
    const SCROLL_THRESHOLD = 150;       // px from bottom to consider "at bottom"
    const DEBOUNCE_MS = 100;            // debounce interval for scroll events
    const RESIZE_DEBOUNCE_MS = 150;     // debounce interval for resize events
    const BADGE_ID = 'scroll-new-messages-badge';
    const SKELETON_ID = 'scroll-loading-skeleton';
    const TYPING_ID = 'scroll-typing-indicator';
    const STYLE_ID = 'scroll-manager-styles';

    // ─── State ───────────────────────────────────────────────────────────
    let _container = null;
    let _wrapperEl = null;              // Non-scrolling wrapper for badge positioning
    let _isUserScrolledUp = false;
    let _pendingNewContent = false;
    let _badgeEl = null;
    let _skeletonEl = null;
    let _typingEl = null;
    let _scrollDebounceTimer = null;
    let _resizeDebounceTimer = null;
    let _resizeObserver = null;         // ResizeObserver for container dimension changes
    let _wasAtBottomBeforeResize = null; // Leading-edge capture for resize scroll preservation
    let _contentObserver = null;        // ResizeObserver on each thread child (late growth)
    let _childObserver = null;          // MutationObserver registering children as they arrive
    let _pendingRestore = null;         // reading position to re-apply in the next frame
    let _initialized = false;

    // ─── CSS Injection ───────────────────────────────────────────────────
    function _injectStyles() {
        if (document.getElementById(STYLE_ID)) return;
        const style = document.createElement('style');
        style.id = STYLE_ID;
        style.textContent = `
            @keyframes sm-bounce-gentle {
                0%, 100% { transform: translateX(-50%) translateY(0); }
                50% { transform: translateX(-50%) translateY(-4px); }
            }
            #${BADGE_ID} {
                position: absolute;
                bottom: 12px;
                left: 50%;
                transform: translateX(-50%);
                z-index: 50;
                padding: 6px 16px;
                background: #7c3aed;
                color: #fff;
                font-size: 12px;
                font-weight: 500;
                border-radius: 9999px;
                cursor: pointer;
                box-shadow: 0 4px 12px rgba(124, 58, 237, 0.4);
                transition: background 0.2s, opacity 0.2s, visibility 0.2s;
                animation: sm-bounce-gentle 2s ease-in-out infinite;
                user-select: none;
            }
            #${BADGE_ID}:hover {
                background: #6d28d9;
            }
            #${BADGE_ID}.sm-hidden {
                opacity: 0;
                visibility: hidden;
                pointer-events: none;
            }
            #${SKELETON_ID} {
                padding: 16px;
            }
            #${SKELETON_ID} .sm-skel-row {
                display: flex;
                align-items: flex-start;
                gap: 12px;
                margin-bottom: 16px;
            }
            #${SKELETON_ID} .sm-skel-avatar {
                width: 24px;
                height: 24px;
                border-radius: 4px;
                background: #334155;
                flex-shrink: 0;
            }
            #${SKELETON_ID} .sm-skel-lines {
                flex: 1;
                display: flex;
                flex-direction: column;
                gap: 8px;
            }
            #${SKELETON_ID} .sm-skel-line {
                height: 12px;
                border-radius: 4px;
                background: #334155;
            }
            @keyframes sm-pulse {
                0%, 100% { opacity: 1; }
                50% { opacity: 0.4; }
            }
            #${SKELETON_ID} .sm-pulse {
                animation: sm-pulse 1.5s ease-in-out infinite;
            }
            #${TYPING_ID} {
                padding: 12px 16px;
                display: flex;
                align-items: center;
                gap: 8px;
            }
            #${TYPING_ID} .sm-dot-container {
                display: flex;
                gap: 4px;
            }
            #${TYPING_ID} .sm-dot {
                width: 8px;
                height: 8px;
                background: #a78bfa;
                border-radius: 50%;
                animation: sm-dot-bounce 1.4s ease-in-out infinite;
            }
            #${TYPING_ID} .sm-dot:nth-child(2) { animation-delay: 0.15s; }
            #${TYPING_ID} .sm-dot:nth-child(3) { animation-delay: 0.3s; }
            @keyframes sm-dot-bounce {
                0%, 80%, 100% { transform: translateY(0); }
                40% { transform: translateY(-6px); }
            }
            #${TYPING_ID} .sm-typing-label {
                font-size: 12px;
                color: #6b7280;
            }
        `;
        document.head.appendChild(style);
    }

    // ─── DOM Element Factories ───────────────────────────────────────────

    function _createBadge() {
        const el = document.createElement('div');
        el.id = BADGE_ID;
        el.className = 'sm-hidden';
        el.textContent = '↓ New messages';
        el.addEventListener('click', () => {
            scrollToBottom(true);
        });
        return el;
    }

    function _buildSkeletonHTML() {
        return `
            <div class="sm-skel-row">
                <div class="sm-skel-avatar sm-pulse"></div>
                <div class="sm-skel-lines">
                    <div class="sm-skel-line sm-pulse" style="width:75%"></div>
                    <div class="sm-skel-line sm-pulse" style="width:50%"></div>
                    <div class="sm-skel-line sm-pulse" style="width:85%"></div>
                </div>
            </div>
            <div class="sm-skel-row">
                <div class="sm-skel-avatar sm-pulse"></div>
                <div class="sm-skel-lines">
                    <div class="sm-skel-line sm-pulse" style="width:65%"></div>
                    <div class="sm-skel-line sm-pulse" style="width:80%"></div>
                </div>
            </div>
        `;
    }

    function _buildTypingHTML() {
        return `
            <div class="sm-dot-container">
                <div class="sm-dot"></div>
                <div class="sm-dot"></div>
                <div class="sm-dot"></div>
            </div>
            <span class="sm-typing-label">AI is thinking\u2026</span>
        `;
    }

    // ─── Internal Helpers ────────────────────────────────────────────────

    function _computeIsAtBottom() {
        if (!_container) return true;
        const { scrollTop, scrollHeight, clientHeight } = _container;
        return (scrollHeight - scrollTop - clientHeight) < SCROLL_THRESHOLD;
    }

    function _updateBadgeVisibility() {
        if (!_badgeEl) return;
        if (_pendingNewContent && _isUserScrolledUp) {
            _badgeEl.classList.remove('sm-hidden');
        } else {
            _badgeEl.classList.add('sm-hidden');
            _pendingNewContent = false;
        }
    }

    function _onScroll() {
        if (!_container) return;

        // Immediate: Update scroll position state so onContentAdded() sees
        // fresh state even during rapid streaming chunks. Layout property
        // reads (scrollTop, scrollHeight, clientHeight) are near-zero cost.
        const atBottom = _computeIsAtBottom();
        _isUserScrolledUp = !atBottom;

        // Debounced: Badge visibility and cleanup (avoids rapid DOM toggling)
        clearTimeout(_scrollDebounceTimer);
        _scrollDebounceTimer = setTimeout(() => {
            if (!_container) return;
            if (atBottom && _pendingNewContent) {
                _pendingNewContent = false;
            }
            _updateBadgeVisibility();
        }, DEBOUNCE_MS);
    }

    function _onResize() {
        // Leading-edge capture: save scroll state BEFORE debounced scroll handler can
        // update _isUserScrolledUp due to content reflow from the resize.
        if (_wasAtBottomBeforeResize === null) {
            _wasAtBottomBeforeResize = !_isUserScrolledUp;
        }

        clearTimeout(_resizeDebounceTimer);
        _resizeDebounceTimer = setTimeout(() => {
            if (!_container) return;

            const shouldScrollToBottom = _wasAtBottomBeforeResize;
            _wasAtBottomBeforeResize = null; // Reset for next resize

            if (shouldScrollToBottom) {
                // User was at bottom before resize — keep them there after reflow
                _scrollToBottomInternal();
                _isUserScrolledUp = false;
            } else {
                // User was scrolled up — just re-evaluate state
                const atBottom = _computeIsAtBottom();
                _isUserScrolledUp = !atBottom;
            }
            _updateBadgeVisibility();
        }, RESIZE_DEBOUNCE_MS);
    }

    /**
     * A thread child changed size: keep a person at the bottom there.
     *
     * Content keeps growing after the code that added it has returned -- the
     * per-message action rows mount a moment after a poll re-render, markdown
     * and images settle a frame later -- so a follow done only at the moment
     * of the add lands short of the bottom. ResizeObserver callbacks run after
     * layout and before paint, so the follow is never seen as a jump. A person
     * who has scrolled up is left exactly where they are.
     */
    function _onContentResize() {
        if (!_container) return;
        if (_pendingRestore) {
            const snapshot = _pendingRestore;
            _pendingRestore = null;
            _applyReadingPosition(snapshot);
            return;
        }
        if (_isUserScrolledUp) return;
        const { scrollTop, scrollHeight, clientHeight } = _container;
        if (scrollHeight <= clientHeight) return;
        if (scrollHeight - scrollTop - clientHeight > 1) _jumpToBottom();
    }

    function _observeChild(node) {
        if (_contentObserver && node.nodeType === 1) _contentObserver.observe(node);
    }

    function _onChildListChange(mutations) {
        for (const m of mutations) {
            m.addedNodes.forEach(_observeChild);
            m.removedNodes.forEach((node) => {
                if (_contentObserver && node.nodeType === 1) _contentObserver.unobserve(node);
            });
        }
    }

    // A person's own input ends any pending re-application at once, so a
    // restore can never pull the thread out from under their hand.
    function _cancelPendingRestore() {
        _pendingRestore = null;
    }

    const _INPUT_EVENTS = ['wheel', 'touchstart', 'keydown', 'pointerdown'];

    function _startContentObservers() {
        _INPUT_EVENTS.forEach((type) => {
            _container.addEventListener(type, _cancelPendingRestore, { passive: true });
        });
        if (typeof ResizeObserver === 'undefined' || typeof MutationObserver === 'undefined') return;
        _contentObserver = new ResizeObserver(_onContentResize);
        Array.from(_container.children).forEach(_observeChild);
        _childObserver = new MutationObserver(_onChildListChange);
        _childObserver.observe(_container, { childList: true });
    }

    function _stopContentObservers() {
        if (_container) {
            _INPUT_EVENTS.forEach((type) => {
                _container.removeEventListener(type, _cancelPendingRestore);
            });
        }
        _pendingRestore = null;
        if (_childObserver) _childObserver.disconnect();
        if (_contentObserver) _contentObserver.disconnect();
        _childObserver = null;
        _contentObserver = null;
    }

    // ─── Public API ──────────────────────────────────────────────────────

    /**
     * Initialize the ScrollManager on a chat container.
     * @param {string} containerSelector - CSS selector for the chat container
     */
    function init(containerSelector) {
        if (_initialized) destroy(); // clean re-init

        _container = document.querySelector(containerSelector);
        if (!_container) {
            console.warn('[ScrollManager] Container not found:', containerSelector);
            return;
        }

        _injectStyles();

        // Create a non-scrolling wrapper around the container.
        // The badge is placed in this wrapper so it stays visible at the bottom
        // of the viewport regardless of scroll position inside the container.
        _wrapperEl = document.createElement('div');
        _wrapperEl.id = 'scroll-manager-wrapper';
        _wrapperEl.style.cssText = 'position:relative; flex:1; min-height:0; display:flex; flex-direction:column;';
        _container.parentNode.insertBefore(_wrapperEl, _container);
        _wrapperEl.appendChild(_container);

        // Badge lives in the wrapper (non-scrolling) for correct viewport-relative positioning
        _badgeEl = _createBadge();
        _wrapperEl.appendChild(_badgeEl);

        // Bind scroll listener on the scrollable container
        _container.addEventListener('scroll', _onScroll, { passive: true });

        // ResizeObserver catches ALL dimension changes: window resize, panel drag,
        // sidebar toggle, etc. — unlike window.resize which only fires on window.
        if (typeof ResizeObserver !== 'undefined') {
            _resizeObserver = new ResizeObserver(_onResize);
            _resizeObserver.observe(_container);
        } else {
            // Fallback for environments without ResizeObserver
            window.addEventListener('resize', _onResize, { passive: true });
        }

        _startContentObservers();

        _initialized = true;
    }

    /**
     * Tear down listeners and remove injected DOM elements.
     */
    function destroy() {
        if (_container) {
            _container.removeEventListener('scroll', _onScroll);
        }

        // Disconnect ResizeObserver or fallback window listener
        if (_resizeObserver) {
            _resizeObserver.disconnect();
            _resizeObserver = null;
        } else {
            window.removeEventListener('resize', _onResize);
        }
        _stopContentObservers();

        // Clean up injected DOM elements
        if (_badgeEl && _badgeEl.parentNode) _badgeEl.parentNode.removeChild(_badgeEl);
        if (_skeletonEl && _skeletonEl.parentNode) _skeletonEl.parentNode.removeChild(_skeletonEl);
        if (_typingEl && _typingEl.parentNode) _typingEl.parentNode.removeChild(_typingEl);

        // Unwrap: move container back to its original parent position
        if (_wrapperEl && _wrapperEl.parentNode && _container) {
            _wrapperEl.parentNode.insertBefore(_container, _wrapperEl);
            _wrapperEl.parentNode.removeChild(_wrapperEl);
        }

        clearTimeout(_scrollDebounceTimer);
        clearTimeout(_resizeDebounceTimer);

        _container = null;
        _wrapperEl = null;
        _badgeEl = null;
        _skeletonEl = null;
        _typingEl = null;
        _resizeObserver = null;
        _isUserScrolledUp = false;
        _pendingNewContent = false;
        _wasAtBottomBeforeResize = null;
        _initialized = false;
    }

    /**
     * Notify the ScrollManager that new content was added to the chat.
     * If user is at bottom → auto-scroll. If scrolled up → show badge.
     */
    function onContentAdded() {
        if (!_container || !_initialized) return;

        // Guard: if container has no scrollable overflow, reset stale scroll state.
        // Prevents "New messages" badge on blank/newly-switched chats where
        // _isUserScrolledUp is stale from a previous chat's scroll position.
        if (_container.scrollHeight <= _container.clientHeight) {
            _isUserScrolledUp = false;
            _pendingNewContent = false;
            _updateBadgeVisibility();
            return;
        }

        if (!_isUserScrolledUp) {
            // User is at bottom — auto-scroll to keep them there
            _scrollToBottomInternal();
        } else {
            // User has scrolled up — flag pending content and show badge
            _pendingNewContent = true;
            _updateBadgeVisibility();
        }
    }

    /**
     * Jump straight to the bottom, never animated.
     *
     * The thread is styled `scroll-behavior: smooth` (styles/chat.css), which
     * turns a plain `scrollTop =` into an animation. The animation's own scroll
     * events report positions far from the bottom, _onScroll reads them as the
     * person scrolling up, and every later onContentAdded() shows the badge
     * instead of following: the view stops partway down the thread
     * (chatscroll, 2026-09-24). An inline `auto` for the length of the write
     * makes the jump instant in every browser, and the inline value the
     * element had before is put back.
     */
    function _jumpToBottom() {
        if (_container) _setScrollTopInstant(_container.scrollHeight);
    }

    function _setScrollTopInstant(value) {
        const style = _container.style;
        const previous = style.scrollBehavior;
        style.scrollBehavior = 'auto';
        _container.scrollTop = value;
        style.scrollBehavior = previous;
    }

    /**
     * Record where a scrolled-up person is reading, before the thread is
     * re-rendered: the first message still in view and its offset from the
     * top of the thread. Returns null for a person at the bottom, who is
     * followed instead.
     */
    function captureReadingPosition() {
        if (!_container || !_initialized || !_isUserScrolledUp) return null;
        const viewTop = _container.getBoundingClientRect().top;
        for (const el of _container.children) {
            const id = el.getAttribute('data-msg-id');
            if (!id || id === 'streaming') continue;
            const rect = el.getBoundingClientRect();
            if (rect.bottom > viewTop) {
                return { id, offset: rect.top - viewTop, scrollTop: _container.scrollTop };
            }
        }
        return { id: null, offset: 0, scrollTop: _container.scrollTop };
    }

    /**
     * Put a scrolled-up person back on the message they were reading after a
     * re-render. The raw scrollTop cannot be reused: the fresh thread is
     * shorter until each message's controls mount (a moment later, from
     * their own observers), and the old number clamps to the new bottom,
     * carrying the reader down (chatscroll). So the position is applied now
     * and once more in the coming frame, after those mounts and before
     * paint, from the first ResizeObserver callback. Exactly one frame: no
     * timed re-assert that could fight a person's own scroll.
     */
    function restoreReadingPosition(snapshot) {
        if (!_container || !_initialized || !snapshot) return;
        _applyReadingPosition(snapshot);
        if (!snapshot.id || typeof requestAnimationFrame !== 'function') return;
        _pendingRestore = snapshot;
        requestAnimationFrame(() => requestAnimationFrame(() => {
            if (_pendingRestore === snapshot) _pendingRestore = null;
        }));
    }

    function _applyReadingPosition(snapshot) {
        const viewTop = _container.getBoundingClientRect().top;
        for (const el of _container.children) {
            if (snapshot.id && el.getAttribute('data-msg-id') === snapshot.id) {
                const drift = el.getBoundingClientRect().top - viewTop - snapshot.offset;
                if (Math.abs(drift) >= 1) _setScrollTopInstant(_container.scrollTop + drift);
                return;
            }
        }
        _setScrollTopInstant(snapshot.scrollTop);
    }

    /**
     * Internal scroll-to-bottom with the rAF double-scroll pattern.
     */
    function _scrollToBottomInternal() {
        if (!_container) return;
        _jumpToBottom();
        // Deferred scroll for images/markdown/widgets that resize after paint
        requestAnimationFrame(_jumpToBottom);
    }

    /**
     * Scroll to the bottom of the chat.
     * @param {boolean} [force=false] - If true, scrolls even when user is scrolled up
     *                                   (used for user-initiated actions like sending a message)
     */
    function scrollToBottom(force) {
        if (!_container || !_initialized) return;

        if (force) {
            _isUserScrolledUp = false;
            _pendingNewContent = false;
            _pendingRestore = null;
            _updateBadgeVisibility();
        }

        if (!_isUserScrolledUp || force) {
            _scrollToBottomInternal();
        }
    }

    /**
     * Show a loading skeleton in the chat container.
     */
    function showSkeleton() {
        if (!_container || !_initialized) return;
        hideSkeleton(); // remove any existing skeleton first

        _skeletonEl = document.createElement('div');
        _skeletonEl.id = SKELETON_ID;
        _skeletonEl.innerHTML = _buildSkeletonHTML();
        _container.appendChild(_skeletonEl);
    }

    /**
     * Remove the loading skeleton.
     */
    function hideSkeleton() {
        if (_skeletonEl && _skeletonEl.parentNode) {
            _skeletonEl.parentNode.removeChild(_skeletonEl);
        }
        _skeletonEl = null;
    }

    /**
     * Show a typing indicator ("AI is thinking...") in the chat.
     *
     * RETIRED per Sprint 12.7 HOTFIX-S12.7-alpha (C5 streaming-wave indicator
     * replaces this legacy "AI is thinking" surface). The function is a no-op
     * to preserve the showTypingIndicator/hideTypingIndicator API contract for
     * existing callers without emitting the redundant indicator.
     */
    function showTypingIndicator() {
        return; // no-op; C5 streaming-wave is the canonical streaming indicator
    }

    /**
     * Remove the typing indicator.
     */
    function hideTypingIndicator() {
        if (_typingEl && _typingEl.parentNode) {
            _typingEl.parentNode.removeChild(_typingEl);
        }
        _typingEl = null;
    }

    /**
     * @returns {boolean} true if the user is within SCROLL_THRESHOLD of the bottom
     */
    function isAtBottom() {
        return _computeIsAtBottom();
    }

    /**
     * @returns {boolean} true if the user has manually scrolled away from the bottom
     */
    function isUserScrolledUp() {
        return _isUserScrolledUp;
    }

    // ─── Expose Public API ───────────────────────────────────────────────
    return {
        init,
        destroy,
        onContentAdded,
        scrollToBottom,
        captureReadingPosition,
        restoreReadingPosition,
        showSkeleton,
        hideSkeleton,
        showTypingIndicator,
        hideTypingIndicator,
        isAtBottom,
        isUserScrolledUp,
    };
})();

// Global exposure for both shell (app.js) and legacy (index.html)
window.ScrollManager = ScrollManager;
