// js/components/auto-blocked-indicator.js
// realauto-b (B2, B3, K2, K4-K7, K11, ADR-177) -- the "Blocked N" chip and
// "Recently blocked" panel for auto mode.
//
// Design:
//   * Chip beside #active-grants-root showing "Blocked N" in auto mode ONLY
//     (hidden at 0 and hidden outside auto mode).
//   * Panel anchored via window.HRViewportAnchor (unhidden BEFORE positioning),
//     shows a loading state on open, and re-fetches GET /api/engine-rebuild/auto/blocked
//     dropping any stale reply for an older refresh or another chat (K7).
//   * "Allow once and retry" guards against double taps via _inFlight (K5),
//     POSTs /api/engine-rebuild/auto/blocked/approve with this page's token
//     header (re-fetching and retrying once on a 403 token miss after a server
//     restart, K11), and uses the fixed retry sentence from HRAutoModeCopy (K2)
//     without quoting any model-written action text.
//   * Running turn: steers via window.ChatSteer.send(chat, sentence,
//     {keepBox:true, noAutoSend:true}); a kept / failed steer -- a 409 included --
//     falls back to the composer and never goes out as a new message (K6, L7).
//   * The answer stays in its chat: if the chat changed since the tap, only the
//     status line is set; the busy check reads the tapped chat (L8).
//   * The chip counts pending rows only; the loading state sits in a fixed slot
//     in the panel header so rows never shift (L9).
//   * Idle chat (or steer fallback): appends to the composer via window.setComposerText
//     keeping any existing draft (K4) and never auto-sends.
//   * Status `allowed` shows "Allowed once -- waiting for the AI to try again"
//     with no button (K5); `used` shows "Allowed once (used)" with no button.
//   * All untrusted strings rendered with textContent only (never innerHTML).
(function () {
    'use strict';

    var LIST_ENDPOINT = '/api/engine-rebuild/auto/blocked';
    var APPROVE_ENDPOINT = '/api/engine-rebuild/auto/blocked/approve';
    var TOKEN_HEADER = 'X-HR-Auto-Approve-Token';
    var PAGE_REQUEST_HEADER = 'X-HR-Page-Request';

    var _chip = null;
    var _panel = null;
    var _open = false;
    var _untrack = null;
    var _items = [];
    var _loading = false;
    var _loadError = false;
    var _statusMsg = '';
    var _statusIsError = false;
    var _approveToken = '';
    var _blockPrefix = '';
    var _pausePrefix = '';
    var _refreshTimer = null;
    var _refreshSeq = 0;
    var _inFlight = Object.create(null);
    var ASK_AGAIN = 'Allowed once -- ask the AI to try again';
    var OTHER_CHAT = 'Allowed once in the chat you tapped -- ask the AI there to try again.';

    function _chatId() {
        try {
            return (window.currentChat && String(window.currentChat).trim()) || 'default.json';
        } catch (_) {
            return 'default.json';
        }
    }

    function _sessionId() {
        var si = window.HRSessionIdentity;
        return (si && typeof si.resolve === 'function') ? si.resolve() : '';
    }

    function _agentId() {
        try {
            return (window.activeAgentId && String(window.activeAgentId).trim()) || '';
        } catch (_) {
            return '';
        }
    }

    function _isAutoMode() {
        var m = '';
        try { m = window.interactionMode || ''; } catch (_) {}
        if (!m) {
            try { m = localStorage.getItem('hyperrelay_interaction_mode') || ''; } catch (_) {}
        }
        return String(m).trim().toLowerCase() === 'auto';
    }

    // L8: busy for the TAPPED chat; the page-wide signals count only while it is shown.
    function _isTurnRunning(chat) {
        if (window.ChatSync && typeof window.ChatSync.isBusy === 'function') {
            try { if (window.ChatSync.isBusy(chat)) return true; } catch (_) {}
        }
        if (chat !== _chatId()) return false;
        if (window._hyperRelayActiveStreamState) return true;
        var stopBtn = document.getElementById('stop-btn');
        if (stopBtn && !stopBtn.classList.contains('hidden') && !stopBtn.hidden) return true;
        return false;
    }

    // K2/L9: the words live in HRAutoModeCopy only; no second copy here.
    function _retrySentence() {
        var amc = window.HRAutoModeCopy;
        return (amc && typeof amc.RETRY_SENTENCE === 'string') ? amc.RETRY_SENTENCE : '';
    }

    function _pendingCount() {
        return _items.filter(function (item) {
            return !item.status || item.status === 'pending';
        }).length;
    }

    function _categoryText(raw) {
        var amc = window.HRAutoModeCopy;
        if (amc && typeof amc.categoryLabel === 'function') {
            return amc.categoryLabel(raw);
        }
        return String(raw || '');
    }

    function _formatTime(ts) {
        if (typeof ts !== 'number' || !isFinite(ts) || ts <= 0) return '';
        var d = new Date(ts * 1000);
        var hh = String(d.getHours()).padStart(2, '0');
        var mm = String(d.getMinutes()).padStart(2, '0');
        var ss = String(d.getSeconds()).padStart(2, '0');
        return hh + ':' + mm + ':' + ss;
    }

    function _setStatus(msg, isError) {
        _statusMsg = msg || '';
        _statusIsError = !!isError;
        if (_open) _renderPanel();
    }

    function _ensureChip() {
        if (_chip) return _chip;
        var root = document.getElementById('auto-blocked-root');
        if (!root) return null;
        _chip = document.createElement('button');
        _chip.type = 'button';
        _chip.id = 'auto-blocked-chip';
        _chip.className = 'abi-chip';
        _chip.setAttribute('aria-haspopup', 'dialog');
        _chip.setAttribute('aria-expanded', 'false');
        _chip.setAttribute('aria-label', 'Blocked actions: 0');
        _chip.title = 'Recently blocked actions in Auto mode -- click to review or allow once';
        _chip.hidden = true;

        var icon = document.createElement('i');
        icon.className = 'fa-solid fa-hand';
        icon.setAttribute('aria-hidden', 'true');

        var label = document.createElement('span');
        label.className = 'abi-label';
        label.textContent = 'Blocked';

        var count = document.createElement('span');
        count.className = 'abi-count';
        count.textContent = '0';

        _chip.appendChild(icon);
        _chip.appendChild(label);
        _chip.appendChild(count);
        _chip.addEventListener('click', _toggle);
        root.appendChild(_chip);
        return _chip;
    }

    function _ensurePanel() {
        if (_panel) return _panel;
        _panel = document.createElement('div');
        _panel.id = 'auto-blocked-panel';
        _panel.className = 'abi-panel';
        _panel.setAttribute('role', 'dialog');
        _panel.setAttribute('aria-label', 'Recently blocked actions');
        _panel.hidden = true;
        document.body.appendChild(_panel);
        return _panel;
    }

    function _updateChip() {
        var chip = _ensureChip();
        if (!chip) return;
        var inAuto = _isAutoMode();
        var n = _pendingCount();
        var countEl = chip.querySelector('.abi-count');
        if (countEl) countEl.textContent = String(n);
        chip.setAttribute('aria-label', 'Blocked actions: ' + n);
        // Auto-only visibility check: hidden at 0 and hidden outside auto mode.
        chip.hidden = !inAuto || n === 0;
        if (chip.hidden && _open) _close();
    }

    function _buildRow(item) {
        var row = document.createElement('div');
        row.className = 'abi-row';
        row.setAttribute('data-abi-row', item.id || '');
        row.setAttribute('data-abi-row-status', item.status || 'pending');

        var top = document.createElement('div');
        top.className = 'abi-row-top';

        var toolEl = document.createElement('span');
        toolEl.className = 'abi-tool';
        toolEl.textContent = item.tool || 'tool';
        top.appendChild(toolEl);

        if (item.category) {
            var catEl = document.createElement('span');
            catEl.className = 'abi-cat';
            catEl.setAttribute('data-abi-category', String(item.category));
            catEl.textContent = _categoryText(item.category);
            top.appendChild(catEl);
        }

        var timeText = _formatTime(item.time);
        if (timeText) {
            var timeEl = document.createElement('span');
            timeEl.className = 'abi-time';
            timeEl.textContent = timeText;
            top.appendChild(timeEl);
        }
        row.appendChild(top);

        var actionEl = document.createElement('pre');
        actionEl.className = 'abi-action';
        actionEl.textContent = item.action_text || '';
        row.appendChild(actionEl);

        var reasonEl = document.createElement('p');
        reasonEl.className = 'abi-reason';
        reasonEl.textContent = item.reason || '';
        row.appendChild(reasonEl);

        var foot = document.createElement('div');
        foot.className = 'abi-row-foot';

        if (item.status === 'used') {
            var usedPill = document.createElement('span');
            usedPill.className = 'abi-state-pill';
            usedPill.setAttribute('data-abi-state', 'used');
            usedPill.textContent = 'Allowed once (used)';
            foot.appendChild(usedPill);
        } else if (item.status === 'allowed') {
            var allowedPill = document.createElement('span');
            allowedPill.className = 'abi-state-pill abi-state-allowed';
            allowedPill.setAttribute('data-abi-state', 'allowed');
            allowedPill.textContent = 'Allowed once -- waiting for the AI to try again';
            foot.appendChild(allowedPill);
        } else {
            var btn = document.createElement('button');
            btn.type = 'button';
            btn.className = 'abi-allow-btn';
            btn.setAttribute('data-abi-allow', item.id || '');
            btn.textContent = 'Allow once and retry';
            if (item.id && _inFlight[item.id]) btn.disabled = true;
            btn.addEventListener('click', function () {
                _allowOnceAndRetry(item, btn);
            });
            foot.appendChild(btn);
        }

        row.appendChild(foot);
        return row;
    }

    function _renderPanel() {
        var panel = _ensurePanel();
        panel.textContent = '';

        var head = document.createElement('div');
        head.className = 'abi-head';
        var headText = document.createElement('div');
        headText.className = 'abi-head-text';
        var titleRow = document.createElement('div');
        titleRow.className = 'abi-title-row';
        var title = document.createElement('h3');
        title.className = 'abi-title';
        title.textContent = 'Recently blocked';
        titleRow.appendChild(title);
        // L9: one fixed slot; it shows or hides, it never moves the rows below.
        var loadSlot = document.createElement('span');
        loadSlot.className = 'abi-loading-slot';
        loadSlot.setAttribute('data-abi-loading', _loading ? '1' : '0');
        loadSlot.setAttribute('role', 'status');
        var spin = document.createElement('i');
        spin.className = 'fa-solid fa-circle-notch fa-spin';
        spin.setAttribute('aria-hidden', 'true');
        var loadTxt = document.createElement('span');
        loadTxt.textContent = 'Loading';
        loadSlot.appendChild(spin);
        loadSlot.appendChild(loadTxt);
        titleRow.appendChild(loadSlot);
        headText.appendChild(titleRow);
        var sub = document.createElement('p');
        sub.className = 'abi-subtitle';
        sub.textContent = 'Allowing once lets the AI retry that exact action.';
        headText.appendChild(sub);

        var closeBtn = document.createElement('button');
        closeBtn.type = 'button';
        closeBtn.className = 'abi-close';
        closeBtn.setAttribute('aria-label', 'Close blocked actions');
        var closeIcon = document.createElement('i');
        closeIcon.className = 'fa-solid fa-xmark';
        closeIcon.setAttribute('aria-hidden', 'true');
        closeBtn.appendChild(closeIcon);
        closeBtn.addEventListener('click', _close);

        head.appendChild(headText);
        head.appendChild(closeBtn);
        panel.appendChild(head);

        var status = document.createElement('div');
        status.className = 'abi-status' + (_statusIsError ? ' abi-status-error' : '');
        status.setAttribute('role', 'status');
        status.setAttribute('aria-live', 'polite');
        status.setAttribute('data-abi-status', '1');
        status.textContent = _statusMsg;
        status.hidden = !_statusMsg;
        panel.appendChild(status);

        var body = document.createElement('div');
        body.className = 'abi-body';

        if (_loadError && !_loading) {
            var errBox = document.createElement('div');
            errBox.className = 'abi-error-box';
            var errMsg = document.createElement('p');
            errMsg.className = 'abi-error-msg';
            errMsg.textContent = 'Blocked actions could not load.';
            var retryBtn = document.createElement('button');
            retryBtn.type = 'button';
            retryBtn.className = 'abi-retry-load';
            retryBtn.setAttribute('data-abi-retry-load', '1');
            retryBtn.textContent = 'Try again';
            retryBtn.addEventListener('click', function () { refresh(); });
            errBox.appendChild(errMsg);
            errBox.appendChild(retryBtn);
            body.appendChild(errBox);
            panel.appendChild(body);
            return;
        }

        body.setAttribute('aria-busy', _loading ? 'true' : 'false');
        if (_loading && !_items.length) {
            panel.appendChild(body);
            return;
        }

        if (!_items.length) {
            var empty = document.createElement('div');
            empty.className = 'abi-empty';
            empty.textContent = 'Nothing blocked in this chat.';
            body.appendChild(empty);
            panel.appendChild(body);
            return;
        }

        _items.forEach(function (item) {
            body.appendChild(_buildRow(item));
        });
        panel.appendChild(body);
    }

    function _anchor() {
        var a = window.HRViewportAnchor;
        return (a && typeof a.attach === 'function') ? a : null;
    }

    function _open_() {
        var panel = _ensurePanel();
        _loading = true;
        _renderPanel();
        panel.hidden = false;
        var chip = _ensureChip();
        if (_anchor() && chip) _untrack = _anchor().attach(chip, panel);
        _open = true;
        if (_chip) _chip.setAttribute('aria-expanded', 'true');
        document.addEventListener('mousedown', _onDocMouseDown, true);
        document.addEventListener('keydown', _onKeydown, true);
        // Fresh fetch on open (never rely on a cached list).
        refresh();
    }

    function _close() {
        if (_panel) _panel.hidden = true;
        _open = false;
        if (_chip) _chip.setAttribute('aria-expanded', 'false');
        if (_untrack) {
            _untrack();
            _untrack = null;
        }
        document.removeEventListener('mousedown', _onDocMouseDown, true);
        document.removeEventListener('keydown', _onKeydown, true);
    }

    function _toggle() {
        if (_open) _close();
        else _open_();
    }

    function _onDocMouseDown(e) {
        if (!_open) return;
        if (_panel && _panel.contains(e.target)) return;
        if (_chip && _chip.contains(e.target)) return;
        _close();
    }

    function _onKeydown(e) {
        if (_open && e.key === 'Escape') {
            e.preventDefault();
            _close();
        }
    }

    function _readComposerText() {
        if (typeof window.getComposerText === 'function') {
            try { return String(window.getComposerText() || ''); } catch (_) {}
        }
        var box = document.getElementById('prompt-input');
        return box ? String(box.textContent || '') : '';
    }

    function _appendToComposer(sentence) {
        var existing = _readComposerText();
        var trimmed = existing.trim();
        if (trimmed && trimmed.indexOf(sentence) !== -1) {
            return true;
        }
        var nextText = trimmed ? (existing.replace(/\s+$/, '') + '\n' + sentence) : sentence;
        if (typeof window.setComposerText === 'function') {
            try {
                window.setComposerText(nextText);
                var el = document.getElementById('prompt-input');
                if (el && typeof el.focus === 'function') el.focus();
                return true;
            } catch (_) { /* fall through */ }
        }
        var box = document.getElementById('prompt-input');
        if (!box) return false;
        box.textContent = nextText;
        try {
            box.dispatchEvent(new Event('input', { bubbles: true }));
            box.focus();
        } catch (_) {}
        return true;
    }

    function _sendRetrySteer(chat, sentence) {
        if (!window.ChatSteer || typeof window.ChatSteer.send !== 'function') {
            return Promise.resolve('kept');
        }
        try {
            return Promise.resolve(window.ChatSteer.send(chat, sentence, { keepBox: true, noAutoSend: true }))
                .then(function (outcome) {
                    if (outcome === 'queued' || outcome === true) return 'queued';
                    return 'kept';
                })
                .catch(function () {
                    return 'kept';
                });
        } catch (_) {
            return Promise.resolve('kept');
        }
    }

    function _postApproveOnce(chat, item) {
        var hdrs = { 'Content-Type': 'application/json' };
        if (_approveToken) hdrs[TOKEN_HEADER] = _approveToken;
        return fetch(APPROVE_ENDPOINT, {
            method: 'POST',
            headers: hdrs,
            body: JSON.stringify({
                chat: chat,
                id: item.id,
                session_id: _sessionId(),
                agent_id: _agentId()
            })
        }).then(function (res) {
            return res.json().catch(function () { return {}; }).then(function (body) {
                return { ok: !!(res && res.ok), status: res ? res.status : 0, body: body };
            });
        });
    }

    function _allowOnceAndRetry(item, btn) {
        var key = (item && item.id) ? String(item.id) : '';
        if (key && _inFlight[key]) return Promise.resolve(null);
        if (key) _inFlight[key] = true;
        if (btn) btn.disabled = true;
        var chat = _chatId();

        function _clearFlight() {
            if (key) delete _inFlight[key];
        }

        return _postApproveOnce(chat, item).then(function (result) {
            // K11: a 403 token miss after a server restart re-reads the list once and retries once.
            if (!result.ok && result.status === 403
                && result.body && result.body.error === 'browser_token_required') {
                return refresh().then(function () {
                    return _postApproveOnce(chat, item);
                });
            }
            return result;
        }).then(function (result) {
            if (!result.ok) {
                var errTxt = (result.body && (result.body.message || result.body.error))
                    || 'Could not allow that action. Try again.';
                _clearFlight();
                _setStatus(errTxt, true);
                if (btn) btn.disabled = false;
                return refresh();
            }

            // K2: fixed sentence from HRAutoModeCopy -- never quotes model-written action text.
            var sentence = _retrySentence();

            // L8: the chat changed since the tap -- the answer stays in its chat.
            if (chat !== _chatId() || !sentence) {
                _clearFlight();
                _setStatus(chat !== _chatId() ? OTHER_CHAT : ASK_AGAIN, false);
                return refresh();
            }

            if (_isTurnRunning(chat)) {
                return _sendRetrySteer(chat, sentence).then(function (outcome) {
                    _clearFlight();
                    if (outcome === 'queued') {
                        _setStatus('Allowed once -- asked the AI to try again.', false);
                    } else if (chat !== _chatId()) {
                        _setStatus(OTHER_CHAT, false);
                    } else {
                        _appendToComposer(sentence);
                        _setStatus(ASK_AGAIN, false);
                    }
                    return refresh();
                });
            }

            _clearFlight();
            _appendToComposer(sentence);
            _setStatus('Allowed once -- placed in the message box for you to send.', false);
            return refresh();
        }).catch(function () {
            _clearFlight();
            _setStatus('Could not allow that action. Try again.', true);
            if (btn) btn.disabled = false;
        });
    }

    function _publishMeta() {
        window.HRAutoBlockedMeta = {
            blockPrefix: _blockPrefix,
            pausePrefix: _pausePrefix
        };
    }

    function refresh() {
        var seq = ++_refreshSeq;
        var reqChat = _chatId();
        var qs = 'chat=' + encodeURIComponent(reqChat);
        var sid = _sessionId();
        var aid = _agentId();
        if (sid) qs += '&session_id=' + encodeURIComponent(sid);
        if (aid) qs += '&agent_id=' + encodeURIComponent(aid);

        _loading = true;
        if (_open) _renderPanel();

        var hdrs = {};
        hdrs[PAGE_REQUEST_HEADER] = '1';

        return fetch(LIST_ENDPOINT + '?' + qs, {
            method: 'GET',
            cache: 'no-store',
            headers: hdrs
        })
            .then(function (res) {
                if (!res || !res.ok) throw new Error('HTTP ' + (res ? res.status : 0));
                return res.json();
            })
            .then(function (data) {
                // L9: the page-wide token and prefixes are kept from ANY reply, before
                // the stale check (a 403 retry must not fail on a dropped reply).
                if (data && typeof data.approve_token === 'string' && data.approve_token) {
                    _approveToken = data.approve_token;
                }
                if (data && typeof data.block_prefix === 'string' && data.block_prefix) {
                    _blockPrefix = data.block_prefix;
                }
                if (data && typeof data.pause_prefix === 'string' && data.pause_prefix) {
                    _pausePrefix = data.pause_prefix;
                }
                _publishMeta();
                // K7: drop the list from an older refresh or another chat.
                if (seq !== _refreshSeq || reqChat !== _chatId()) return null;
                _loading = false;
                _loadError = false;
                _items = (data && Array.isArray(data.blocked)) ? data.blocked : [];
                _updateChip();
                if (_open) _renderPanel();
                return data;
            })
            .catch(function () {
                if (seq !== _refreshSeq || reqChat !== _chatId()) return null;
                _loading = false;
                _loadError = true;
                if (_open) _renderPanel();
                return null;
            });
    }

    function _scheduleRefresh() {
        if (_refreshTimer) return;
        _refreshTimer = setTimeout(function () {
            _refreshTimer = null;
            refresh();
        }, 40);
    }

    function onToolResult(content) {
        if (!_blockPrefix) return;
        var text = typeof content === 'string' ? content : '';
        if (text && text.indexOf(_blockPrefix) !== -1) {
            _scheduleRefresh();
        }
    }

    function _watchToolResults() {
        if (window.ToolResultCardRenderer
            && typeof window.ToolResultCardRenderer.resolveToolResultCard === 'function'
            && !window.ToolResultCardRenderer.__abiWrapped) {
            var orig = window.ToolResultCardRenderer.resolveToolResultCard;
            window.ToolResultCardRenderer.resolveToolResultCard = function (container, opts) {
                if (opts && opts.content) onToolResult(opts.content);
                return orig.apply(this, arguments);
            };
            window.ToolResultCardRenderer.__abiWrapped = true;
        }
        var history = document.getElementById('chat-history');
        if (history && typeof MutationObserver === 'function' && !history.__abiWatched) {
            history.__abiWatched = true;
            new MutationObserver(function (muts) {
                if (!_blockPrefix) return;
                for (var i = 0; i < muts.length; i++) {
                    var added = muts[i].addedNodes;
                    for (var j = 0; j < added.length; j++) {
                        var node = added[j];
                        var txt = node && node.textContent;
                        if (txt && txt.indexOf(_blockPrefix) !== -1) {
                            _scheduleRefresh();
                            return;
                        }
                    }
                }
            }).observe(history, { childList: true, subtree: true });
        }
    }

    function _onChatChanged() {
        ++_refreshSeq;
        _items = [];
        _statusMsg = '';
        _statusIsError = false;
        _loadError = false;
        _loading = false;
        _inFlight = Object.create(null);
        if (_open) _close();
        _updateChip();
        refresh();
    }

    function _init() {
        _ensureChip();
        _publishMeta();
        _watchToolResults();
        refresh();
        try {
            document.addEventListener('hyperrelay:chat-changed', _onChatChanged);
            document.addEventListener('hyperrelay:interaction-mode-committed', function () {
                if (_isAutoMode()) refresh();
                else _updateChip();
            });
        } catch (_) {}
    }

    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', _init);
    else _init();

    window.AutoBlockedIndicator = {
        refresh: refresh,
        open: _open_,
        close: _close,
        onToolResult: onToolResult
    };
})();
