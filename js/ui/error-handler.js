/**
 * ErrorHandler — Production-grade error recovery & retry UX for HyperRelay
 * Phase 27: Error Recovery & Retry UX
 *
 * Self-contained IIFE module. Exposes window.ErrorHandler.
 * Follows the same pattern as ShortcutManager, ScrollManager, ChatSearch.
 *
 * Features:
 *   - Error classification (transient / persistent / fatal)
 *   - Auto-retry with exponential backoff via withRetry()
 *   - Inline error cards in chat with Retry + Dismiss buttons
 *   - Rate-limited retry buttons (2s cooldown)
 *   - XSS-safe: all rendering via DOM API, never innerHTML with user input
 *   - Zero-residue: dismissError() cleanly removes cards
 *
 * Invariants:
 *   A — No silent failures: every error produces visible feedback
 *   B — No destructive auto-retry: never auto-retry writes, reverts, approvals
 *   C — Preserve partial content: error cards append, never replace
 *   D — Rate-limit manual retry: 2s cooldown on retry button
 *   E — No DOM leaks: cards removable, retry success removes card
 *   F — Zero regressions
 *   G — Backward compatible: all calls guarded with if (window.ErrorHandler)
 */
window.ErrorHandler = (function () {
    'use strict';

    // ─── Constants ───────────────────────────────────────────────────
    var STYLE_ID = 'error-handler-styles';
    var CARD_PREFIX = 'eh-card-';
    var RETRY_COOLDOWN_MS = 2000;
    var _initialized = false;
    var _idCounter = 0;

    // ─── Error Codes ─────────────────────────────────────────────────
    var ERROR_CODES = {
        NETWORK_TIMEOUT: 'NETWORK_TIMEOUT',
        RATE_LIMIT: 'RATE_LIMIT',
        SERVER_ERROR: 'SERVER_ERROR',
        CLIENT_ERROR: 'CLIENT_ERROR',
        STREAM_DISCONNECT: 'STREAM_DISCONNECT',
        PARSE_ERROR: 'PARSE_ERROR',
        UNKNOWN: 'UNKNOWN'
    };

    // ─── User-facing messages by code ────────────────────────────────
    var ERROR_MESSAGES = {
        NETWORK_TIMEOUT: 'Network connection failed. Please check your connection.',
        RATE_LIMIT: 'Rate limited by the API provider. Retrying shortly\u2026',
        SERVER_ERROR: 'Server encountered an error. Retrying\u2026',
        CLIENT_ERROR: 'Request was rejected by the server.',
        STREAM_DISCONNECT: 'Connection lost during response generation.',
        PARSE_ERROR: 'Received an invalid response from the server.',
        UNKNOWN: 'An unexpected error occurred.'
    };

    // ─── Backoff schedules (ms) ──────────────────────────────────────
    var BACKOFF = {
        NETWORK_TIMEOUT: [0, 1000, 3000],
        RATE_LIMIT: [2000, 5000, 10000],
        SERVER_ERROR: [1000, 3000],
        DEFAULT: [0, 1000, 3000]
    };

    // ─── CSS Injection ───────────────────────────────────────────────
    function _injectStyles() {
        if (document.getElementById(STYLE_ID)) return;

        var style = document.createElement('style');
        style.id = STYLE_ID;
        style.textContent = [
            '/* Phase 27: ErrorHandler Styles */',

            // ── Error Card ──
            '.eh-error-card {',
            '    position: relative;',
            '    margin: 8px 0;',
            '    padding: 12px 14px;',
            '    background: #1c1c1e;',
            '    border: 1px solid #3f3f46;',
            '    border-radius: 8px;',
            '    font-family: "Inter", system-ui, sans-serif;',
            '    animation: eh-slide-in 200ms ease;',
            '}',

            '.eh-error-card.eh-severity-transient {',
            '    border-left: 3px solid #eab308;',
            '}',
            '.eh-error-card.eh-severity-persistent {',
            '    border-left: 3px solid #ef4444;',
            '}',
            '.eh-error-card.eh-severity-fatal {',
            '    border-left: 3px solid #dc2626;',
            '    background: #1a0a0a;',
            '}',

            '@keyframes eh-slide-in {',
            '    from { opacity: 0; transform: translateY(8px); }',
            '    to   { opacity: 1; transform: translateY(0); }',
            '}',

            // ── Card Header ──
            '.eh-card-header {',
            '    display: flex;',
            '    align-items: center;',
            '    gap: 8px;',
            '    margin-bottom: 4px;',
            '}',
            '.eh-card-header .eh-icon {',
            '    flex-shrink: 0;',
            '}',
            '.eh-card-header .eh-icon-transient {',
            '    color: #eab308;',
            '}',
            '.eh-card-header .eh-icon-persistent {',
            '    color: #ef4444;',
            '}',
            '.eh-card-header .eh-icon-fatal {',
            '    color: #dc2626;',
            '}',
            '.eh-card-title {',
            '    font-size: 13px;',
            '    font-weight: 600;',
            '    color: #fca5a5;',
            '}',
            '.eh-severity-transient .eh-card-title {',
            '    color: #fde68a;',
            '}',

            // ── Card Body ──
            '.eh-card-message {',
            '    font-size: 12px;',
            '    color: #a1a1aa;',
            '    line-height: 1.5;',
            '    margin-bottom: 8px;',
            '}',

            '.eh-card-detail {',
            '    font-size: 11px;',
            '    color: #52525b;',
            '    font-family: "JetBrains Mono", "Fira Code", monospace;',
            '    margin-bottom: 8px;',
            '    word-break: break-all;',
            '}',

            // ── Card Actions ──
            '.eh-card-actions {',
            '    display: flex;',
            '    align-items: center;',
            '    gap: 8px;',
            '}',

            '.eh-retry-btn {',
            '    display: inline-flex;',
            '    align-items: center;',
            '    gap: 5px;',
            '    padding: 5px 12px;',
            '    font-size: 12px;',
            '    font-weight: 500;',
            '    color: #fbbf24;',
            '    background: rgba(234, 179, 8, 0.1);',
            '    border: 1px solid rgba(234, 179, 8, 0.3);',
            '    border-radius: 6px;',
            '    cursor: pointer;',
            '    transition: background 150ms, border-color 150ms;',
            '    white-space: nowrap;',
            '}',
            '.eh-retry-btn:hover:not([disabled]) {',
            '    background: rgba(234, 179, 8, 0.2);',
            '    border-color: rgba(234, 179, 8, 0.5);',
            '}',
            '.eh-retry-btn[disabled] {',
            '    opacity: 0.5;',
            '    cursor: not-allowed;',
            '}',
            '.eh-retry-btn .eh-spinner {',
            '    display: none;',
            '}',
            '.eh-retry-btn.eh-retrying .eh-spinner {',
            '    display: inline;',
            '}',
            '.eh-retry-btn.eh-retrying .eh-retry-icon {',
            '    display: none;',
            '}',

            '.eh-dismiss-btn {',
            '    display: inline-flex;',
            '    align-items: center;',
            '    gap: 4px;',
            '    padding: 5px 10px;',
            '    font-size: 12px;',
            '    color: #71717a;',
            '    background: transparent;',
            '    border: 1px solid #3f3f46;',
            '    border-radius: 6px;',
            '    cursor: pointer;',
            '    transition: background 150ms, color 150ms;',
            '    white-space: nowrap;',
            '}',
            '.eh-dismiss-btn:hover {',
            '    background: #27272a;',
            '    color: #a1a1aa;',
            '}',

            // ── Auto-retry indicator ──
            '.eh-auto-retry-msg {',
            '    font-size: 11px;',
            '    color: #71717a;',
            '    margin-left: auto;',
            '    display: flex;',
            '    align-items: center;',
            '    gap: 4px;',
            '}'
        ].join('\n');

        document.head.appendChild(style);
    }

    // ─── Error Classification ────────────────────────────────────────

    /**
     * Classify an error into a structured object for consistent handling.
     * @param {Error|string} error - The error object or message
     * @param {number|null} httpStatus - HTTP status code if available
     * @param {string} operation - The operation that failed (e.g. 'sendMessage')
     * @returns {object} ClassifiedError
     */
    function classifyError(error, httpStatus, operation) {
        var errorMsg = '';
        if (error instanceof Error) {
            errorMsg = error.message || '';
        } else if (typeof error === 'string') {
            errorMsg = error;
        } else if (error && typeof error.message === 'string') {
            errorMsg = error.message;
        }

        var severity = 'persistent';
        var code = ERROR_CODES.UNKNOWN;
        var retryable = false;
        var maxAttempts = 0;

        // AbortError — user-cancelled, not an actual error
        if (error && (error.name === 'AbortError' || errorMsg.indexOf('AbortError') !== -1)) {
            return {
                id: _generateErrorId(),
                severity: 'transient',
                code: 'ABORT',
                message: 'Operation cancelled.',
                detail: '',
                retryable: false,
                operation: operation || 'unknown',
                httpStatus: null,
                maxAttempts: 0,
                backoff: []
            };
        }

        // Network errors (TypeError: Failed to fetch, timeouts)
        if (!httpStatus && (
            errorMsg.indexOf('Failed to fetch') !== -1 ||
            errorMsg.indexOf('NetworkError') !== -1 ||
            errorMsg.indexOf('network') !== -1 ||
            errorMsg.indexOf('timeout') !== -1 ||
            errorMsg.indexOf('ECONNREFUSED') !== -1 ||
            errorMsg.indexOf('ERR_CONNECTION') !== -1 ||
            (error instanceof TypeError && errorMsg.indexOf('fetch') !== -1)
        )) {
            severity = 'transient';
            code = ERROR_CODES.NETWORK_TIMEOUT;
            retryable = true;
            maxAttempts = 3;
        }
        // HTTP 429 Rate Limit
        else if (httpStatus === 429) {
            severity = 'transient';
            code = ERROR_CODES.RATE_LIMIT;
            retryable = true;
            maxAttempts = 3;
        }
        // HTTP 5xx Server Error
        else if (httpStatus >= 500 && httpStatus <= 599) {
            severity = 'transient';
            code = ERROR_CODES.SERVER_ERROR;
            retryable = true;
            maxAttempts = 2;
        }
        // HTTP 4xx Client Error (not 429)
        else if (httpStatus >= 400 && httpStatus <= 499) {
            severity = 'persistent';
            code = ERROR_CODES.CLIENT_ERROR;
            retryable = false;
            maxAttempts = 0;
        }
        // Stream disconnect patterns
        else if (
            errorMsg.indexOf('stream') !== -1 ||
            errorMsg.indexOf('SSE') !== -1 ||
            errorMsg.indexOf('EventSource') !== -1 ||
            errorMsg.indexOf('incomplete') !== -1 ||
            errorMsg.indexOf('disconnect') !== -1
        ) {
            severity = 'transient';
            code = ERROR_CODES.STREAM_DISCONNECT;
            retryable = true;
            maxAttempts = 1;
        }
        // JSON parse errors
        else if (
            errorMsg.indexOf('JSON') !== -1 ||
            errorMsg.indexOf('parse') !== -1 ||
            errorMsg.indexOf('Unexpected token') !== -1 ||
            error instanceof SyntaxError
        ) {
            severity = 'persistent';
            code = ERROR_CODES.PARSE_ERROR;
            retryable = false;
            maxAttempts = 0;
        }
        // Fallback for errors with HTTP status info embedded
        else if (errorMsg.match(/\b[45]\d{2}\b/)) {
            var extracted = parseInt(errorMsg.match(/\b([45]\d{2})\b/)[1], 10);
            if (extracted >= 500) {
                severity = 'transient';
                code = ERROR_CODES.SERVER_ERROR;
                retryable = true;
                maxAttempts = 2;
            } else if (extracted === 429) {
                severity = 'transient';
                code = ERROR_CODES.RATE_LIMIT;
                retryable = true;
                maxAttempts = 3;
            } else {
                severity = 'persistent';
                code = ERROR_CODES.CLIENT_ERROR;
                retryable = false;
            }
        }

        var backoff = BACKOFF[code] || BACKOFF.DEFAULT;

        return {
            id: _generateErrorId(),
            severity: severity,
            code: code,
            message: ERROR_MESSAGES[code] || ERROR_MESSAGES.UNKNOWN,
            detail: errorMsg,
            retryable: retryable,
            operation: operation || 'unknown',
            httpStatus: httpStatus || null,
            maxAttempts: maxAttempts,
            backoff: backoff.slice(0, maxAttempts)
        };
    }

    // ─── Retry Wrapper ───────────────────────────────────────────────

    /**
     * Execute an async function with automatic retry and exponential backoff.
     * @param {Function} asyncFn - Async function to execute. Receives (attempt) as arg.
     * @param {object} options
     * @param {number} [options.maxAttempts=3] - Maximum number of attempts
     * @param {number[]} [options.backoffMs=[0,1000,3000]] - Delay per attempt (ms)
     * @param {Function} [options.retryOn] - (error, attempt) => boolean predicate
     * @param {Function} [options.onRetry] - (attempt, maxAttempts, error) => void callback
     * @param {Function} [options.onExhausted] - (lastError, attempts) => void callback
     * @param {string} [options.operation] - Operation name for classification
     * @returns {Promise<*>} Result of asyncFn on success
     * @throws Last error if all attempts exhausted
     */
    function withRetry(asyncFn, options) {
        options = options || {};
        var maxAttempts = options.maxAttempts || 3;
        var backoffMs = options.backoffMs || [0, 1000, 3000];
        var retryOn = options.retryOn || null;
        var onRetry = options.onRetry || null;
        var onExhausted = options.onExhausted || null;
        var operation = options.operation || 'unknown';

        var attempt = 0;

        function tryOnce() {
            attempt++;
            return asyncFn(attempt).catch(function (error) {
                // Check if we should retry
                var shouldRetry = attempt < maxAttempts;

                if (retryOn) {
                    shouldRetry = shouldRetry && retryOn(error, attempt);
                } else {
                    // Default: only retry transient errors
                    var classified = classifyError(error, null, operation);
                    shouldRetry = shouldRetry && classified.retryable;
                }

                if (!shouldRetry) {
                    if (onExhausted) onExhausted(error, attempt);
                    throw error;
                }

                // Calculate delay
                var delay = backoffMs[attempt - 1] || backoffMs[backoffMs.length - 1] || 1000;

                if (onRetry) {
                    onRetry(attempt, maxAttempts, error);
                }

                return new Promise(function (resolve) {
                    setTimeout(resolve, delay);
                }).then(tryOnce);
            });
        }

        return tryOnce();
    }

    // ─── Error Card Rendering ────────────────────────────────────────

    /**
     * Render an inline error card and append it to the given container.
     * @param {object} classifiedError - Result of classifyError()
     * @param {Function|null} retryFn - Function to call on retry click (null = no retry button)
     * @param {HTMLElement} containerEl - DOM element to append the card to
     * @returns {HTMLElement} The created card element
     */
    function renderErrorCard(classifiedError, retryFn, containerEl) {
        if (!containerEl) return null;

        // Remove any existing error card in this container (prevent accumulation)
        var existingCards = containerEl.querySelectorAll('.eh-error-card');
        for (var i = 0; i < existingCards.length; i++) {
            existingCards[i].remove();
        }

        var card = document.createElement('div');
        card.className = 'eh-error-card eh-severity-' + classifiedError.severity;
        card.id = CARD_PREFIX + classifiedError.id;
        card.setAttribute('role', 'alert');
        card.setAttribute('aria-live', 'assertive');

        // ── Icon ──
        var iconClass = 'fa-solid ';
        if (classifiedError.severity === 'transient') {
            iconClass += 'fa-circle-exclamation eh-icon eh-icon-transient';
        } else if (classifiedError.severity === 'fatal') {
            iconClass += 'fa-skull-crossbones eh-icon eh-icon-fatal';
        } else {
            iconClass += 'fa-triangle-exclamation eh-icon eh-icon-persistent';
        }

        // ── Title text ──
        var titleText = 'Error';
        if (classifiedError.code === 'NETWORK_TIMEOUT') titleText = 'Connection Failed';
        else if (classifiedError.code === 'RATE_LIMIT') titleText = 'Rate Limited';
        else if (classifiedError.code === 'SERVER_ERROR') titleText = 'Server Error';
        else if (classifiedError.code === 'CLIENT_ERROR') titleText = 'Request Failed';
        else if (classifiedError.code === 'STREAM_DISCONNECT') titleText = 'Streaming Failed';
        else if (classifiedError.code === 'PARSE_ERROR') titleText = 'Invalid Response';

        // ── Header ──
        var header = document.createElement('div');
        header.className = 'eh-card-header';

        var icon = document.createElement('i');
        icon.className = iconClass;
        header.appendChild(icon);

        var title = document.createElement('span');
        title.className = 'eh-card-title';
        title.textContent = titleText;
        header.appendChild(title);

        card.appendChild(header);

        // ── Message ──
        var message = document.createElement('div');
        message.className = 'eh-card-message';
        message.textContent = classifiedError.message;
        card.appendChild(message);

        // ── Technical detail (if different from user message) ──
        if (classifiedError.detail && classifiedError.detail !== classifiedError.message) {
            var detail = document.createElement('div');
            detail.className = 'eh-card-detail';
            detail.textContent = classifiedError.detail;
            card.appendChild(detail);
        }

        // ── Actions ──
        var actions = document.createElement('div');
        actions.className = 'eh-card-actions';

        // Retry button (only if retryable and retryFn provided)
        if (classifiedError.retryable && typeof retryFn === 'function') {
            var retryBtn = document.createElement('button');
            retryBtn.className = 'eh-retry-btn';
            retryBtn.innerHTML =
                '<i class="fa-solid fa-spinner fa-spin eh-spinner"></i>' +
                '<i class="fa-solid fa-rotate-right eh-retry-icon"></i>' +
                '<span class="eh-retry-text">Retry</span>';

            var errorId = classifiedError.id;
            var isRetrying = false;

            retryBtn.addEventListener('click', function () {
                if (isRetrying || retryBtn.disabled) return;

                isRetrying = true;
                retryBtn.classList.add('eh-retrying');
                retryBtn.disabled = true;
                var textSpan = retryBtn.querySelector('.eh-retry-text');
                if (textSpan) textSpan.textContent = 'Retrying\u2026';

                try {
                    var result = retryFn();
                    // If retryFn returns a promise, wait for it
                    if (result && typeof result.then === 'function') {
                        result.then(function () {
                            // Success — remove error card
                            dismissError(errorId);
                        }).catch(function () {
                            // Retry failed — reset button after cooldown
                            setTimeout(function () {
                                isRetrying = false;
                                retryBtn.classList.remove('eh-retrying');
                                retryBtn.disabled = false;
                                if (textSpan) textSpan.textContent = 'Retry';
                            }, RETRY_COOLDOWN_MS);
                        });
                    } else {
                        // Non-promise — re-enable after cooldown
                        setTimeout(function () {
                            isRetrying = false;
                            retryBtn.classList.remove('eh-retrying');
                            retryBtn.disabled = false;
                            if (textSpan) textSpan.textContent = 'Retry';
                        }, RETRY_COOLDOWN_MS);
                    }
                } catch (e) {
                    setTimeout(function () {
                        isRetrying = false;
                        retryBtn.classList.remove('eh-retrying');
                        retryBtn.disabled = false;
                        if (textSpan) textSpan.textContent = 'Retry';
                    }, RETRY_COOLDOWN_MS);
                }
            });

            actions.appendChild(retryBtn);
        }

        // Dismiss button (always present)
        var dismissBtn = document.createElement('button');
        dismissBtn.className = 'eh-dismiss-btn';
        dismissBtn.textContent = 'Dismiss';
        var dismissId = classifiedError.id;
        dismissBtn.addEventListener('click', function () {
            dismissError(dismissId);
        });
        actions.appendChild(dismissBtn);

        card.appendChild(actions);

        // Append to container
        containerEl.appendChild(card);

        return card;
    }

    // ─── Dismiss Error Card ──────────────────────────────────────────

    /**
     * Remove an error card from the DOM by its error ID.
     * @param {string} errorId - The error ID (from ClassifiedError.id)
     */
    function dismissError(errorId) {
        var card = document.getElementById(CARD_PREFIX + errorId);
        if (card && card.parentNode) {
            card.style.opacity = '0';
            card.style.transform = 'translateY(-4px)';
            card.style.transition = 'opacity 150ms, transform 150ms';
            setTimeout(function () {
                if (card.parentNode) card.parentNode.removeChild(card);
            }, 160);
        }
    }

    // ─── Convenience: Render + Auto-retry ────────────────────────────

    /**
     * Handle an error with full lifecycle: classify → render card → wire retry.
     * This is the primary entry point for most error handling scenarios.
     *
     * @param {Error} error - The error
     * @param {number|null} httpStatus - HTTP status code
     * @param {string} operation - Operation name
     * @param {Function|null} retryFn - Retry function
     * @param {HTMLElement} containerEl - Container for the error card
     * @returns {object} The ClassifiedError object
     */
    function handleError(error, httpStatus, operation, retryFn, containerEl) {
        var classified = classifyError(error, httpStatus, operation);

        // Log for debugging
        console.error('[ErrorHandler]', classified.code, '|', classified.severity,
            '| operation:', operation, '| detail:', classified.detail);

        // Render inline card if container provided
        if (containerEl) {
            renderErrorCard(classified, retryFn, containerEl);
        }

        return classified;
    }

    // ─── ID Generation ───────────────────────────────────────────────

    function _generateErrorId() {
        _idCounter++;
        return Date.now().toString(36) + '-' + _idCounter.toString(36);
    }

    // ─── Public API ──────────────────────────────────────────────────

    /**
     * Initialize ErrorHandler. Injects styles.
     */
    function init() {
        if (_initialized) return;
        _injectStyles();
        _initialized = true;
        console.log('[ErrorHandler] Initialized');
    }

    /**
     * Tear down ErrorHandler. Removes styles and all error cards.
     */
    function destroy() {
        _initialized = false;
        var style = document.getElementById(STYLE_ID);
        if (style) style.remove();

        // Remove all error cards
        var cards = document.querySelectorAll('.eh-error-card');
        for (var i = 0; i < cards.length; i++) {
            cards[i].remove();
        }
        console.log('[ErrorHandler] Destroyed');
    }

    // ─── Expose ──────────────────────────────────────────────────────
    return {
        init: init,
        destroy: destroy,
        classifyError: classifyError,
        withRetry: withRetry,
        renderErrorCard: renderErrorCard,
        dismissError: dismissError,
        handleError: handleError,
        ERROR_CODES: ERROR_CODES
    };
})();
