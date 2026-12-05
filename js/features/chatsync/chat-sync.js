/**
 * ChatSync -- optimistic reconcile and per-chat event apply.
 *
 * One view per open chat. The sender renders immediately keyed by a
 * client-generated action id, then adopts the server's event for that
 * same id so two windows converge byte for byte.
 */
(function (root) {
    'use strict';

    function ChatSyncView() {
        this.messages = [];
        this.pending = {};
        this.lastSeq = 0;
        this._seen = {};
    }

    ChatSyncView.prototype.optimistic = function (actionId, message) {
        if (!actionId) {
            throw new Error('action_id is required');
        }
        var slot = Object.assign({}, message);
        this.pending[String(actionId)] = slot;
        this.messages.push(slot);
    };

    // Returns true when the event was applied, false when it was seen before.
    ChatSyncView.prototype.apply = function (event) {
        if (!event) return false;
        var seq = Number(event.seq || 0);
        if (seq && this._seen[seq]) return false;
        var kind = event.type;
        var payload = event.payload || {};
        var actionId = event.action_id;
        if (kind === 'message_added') {
            var msg = Object.assign({}, payload.message || {});
            if (actionId && this.pending[actionId]) {
                var slot = this.pending[actionId];
                Object.keys(slot).forEach(function (key) { delete slot[key]; });
                Object.assign(slot, msg);
                delete this.pending[actionId];
            } else {
                this.messages.push(msg);
            }
        } else if (kind === 'message_chunk_streamed') {
            var mid = payload.message_id;
            var chunk = payload.chunk || '';
            var existing = null;
            for (var i = 0; i < this.messages.length; i++) {
                if (this.messages[i].id === mid) { existing = this.messages[i]; break; }
            }
            if (existing) {
                existing.content = (existing.content || '') + chunk;
            } else {
                this.messages.push({ id: mid, role: 'assistant', content: chunk });
            }
        } else if (kind === 'revert_applied') {
            var fromIdx = Number(payload.truncate_from);
            if (Number.isFinite(fromIdx) && fromIdx >= 0) {
                this.messages = this.messages.slice(0, fromIdx);
            }
        } else if (kind === 'message_deleted') {
            var delId = payload.message_id;
            if (typeof delId === 'string' && delId) {
                this.messages = this.messages.filter(function (m) { return m.id !== delId; });
            }
        }
        if (seq) {
            this._seen[seq] = true;
            if (seq > this.lastSeq) this.lastSeq = seq;
        }
        return true;
    };

    ChatSyncView.prototype.needsCatchup = function (incomingSeq) {
        return Number(incomingSeq) > this.lastSeq + 1;
    };

    // phonesend PS-2. When THIS page's own answer has ended, the server
    // broadcasts turn_ended right after the stream closes; it normally lands
    // in well under a second. If it has not come after OWN_END_GRACE_MS the
    // broadcast was lost (the phone locked, the wifi switched), so the page
    // stops waiting and says so. 5 s is many times a slow phone round trip
    // and still short enough that nobody is left at a dead composer.
    var OWN_END_GRACE_MS = 5000;
    // A page that loaded while the chat was already answering asks again this
    // often, in case it misses that answer's turn_ended as well.
    var HOLD_RECHECK_MS = 5000;
    var STOPPED_ARRIVING = 'The answer stopped arriving. You can send again.';

    var views = {};
    var listeners = [];

    // phonesend-3: every event this page takes in, live or filled in after a
    // gap, reaches each listener once, in the chat's order.
    function tell(event) {
        for (var i = 0; i < listeners.length; i++) {
            try { listeners[i](event); } catch (err) { console.warn('[ChatSync] listener:', err); }
        }
    }

    var ChatSync = {
        View: ChatSyncView,
        OWN_END_GRACE_MS: OWN_END_GRACE_MS,
        _turnActionId: null,
        _holdWatch: null,
        /**
         * This page's own answer has ended (every way: done, error, Stop,
         * dropped). If the lock is still this page's own turn after the grace
         * wait, turn_ended was lost: unlock and say so. A lock taken since by
         * another page's turn carries another action id and is left alone.
         * The notice shows only while the page is still on that chat.
         */
        ownStreamEnded: function (chatId, actionId) {
            if (!actionId) return;
            setTimeout(function () {
                if (!ChatSync._turnInFlight || ChatSync._turnActionId !== actionId) return;
                endTurnHere();
                var here = currentChat();
                if (here !== (chatId || 'default.json')) {
                    // The person has moved to another chat: the lock was only
                    // this dropped answer's, so it goes, but the notice is
                    // about a chat that is not on screen and is not shown.
                    // This chat's own hold, if any, is read again at once.
                    ChatSync.readHold(here);
                    return;
                }
                paintNotice(STOPPED_ARRIVING);
            }, OWN_END_GRACE_MS);
        },
        /**
         * Ask the server whether an answer is arriving in this chat now. A page
         * that loaded mid-answer missed turn_started; this shows the lock and
         * who is answering, and keeps asking until the answer is over.
         */
        readHold: function (chatId) {
            if (!chatId || typeof fetch !== 'function') return Promise.resolve(null);
            return fetch('/api/chatsync/turn?chat=' + encodeURIComponent(chatId))
                .then(function (res) { return res.ok ? res.json() : null; })
                .then(function (body) {
                    if (!body || currentChat() !== chatId) return body;
                    if (body.held) {
                        if (!ChatSync._turnInFlight) {
                            ChatSync._turnInFlight = true;
                            ChatSync._turnActionId = null;
                            paintBadge(body.device_name || 'another window');
                            setComposerLocked(true);
                        }
                        if (ChatSync._holdWatch === null || ChatSync._holdWatch === chatId) {
                            ChatSync._holdWatch = chatId;
                            setTimeout(function () {
                                if (ChatSync._holdWatch === chatId) ChatSync.readHold(chatId);
                            }, HOLD_RECHECK_MS);
                        }
                    } else if (ChatSync._holdWatch === chatId) {
                        ChatSync._holdWatch = null;
                        endTurnHere();
                    }
                    return body;
                })
                .catch(function () { return null; });
        },
        forChat: function (chatId) {
            var key = chatId || 'default.json';
            if (!views[key]) views[key] = new ChatSyncView();
            return views[key];
        },
        resetForTests: function () { views = {}; },
        _turnInFlight: false,
        isTurnInFlight: function () { return !!ChatSync._turnInFlight; },
        setTurnInFlight: function (locked) {
            ChatSync._turnInFlight = !!locked;
            setComposerLocked(!!locked);
        },
        deviceName: function () {
            try {
                return localStorage.getItem('hr-device-name') || 'this device';
            } catch (err) {
                return 'this device';
            }
        },
        newActionId: function () {
            if (typeof crypto !== 'undefined' && crypto.randomUUID) {
                return crypto.randomUUID();
            }
            return 'act-' + Date.now() + '-' + Math.random().toString(16).slice(2);
        },
        /**
         * phonesend-3: *fn(event)* hears every event this page takes in --
         * live, or filled in by a catch-up after a gap -- once each, in the
         * chat's order, after it is painted.
         */
        listen: function (fn) {
            if (typeof fn === 'function') listeners.push(fn);
        },
        applyEvent: function (event) {
            if (!event || !event.chat_id) return;
            var view = ChatSync.forChat(event.chat_id);
            if (view.needsCatchup(event.seq) && typeof fetch === 'function') {
                // The events missed before this one, then this one, in order.
                return ChatSync.catchUp(event.chat_id, Number(event.seq)).then(function () {
                    take(view, event);          // seen already when the fetch had it
                });
            }
            take(view, event);
        },
        /**
         * Fetch and take in every event of *chatId* this page has not seen
         * (it woke, came back online, or its event feed reconnected). A page
         * that has seen none yet takes the log into its view QUIETLY: those
         * events are older than the page, whose chat, hold and waiting
         * messages were read when it opened (readHold, the steer module), so
         * they are neither painted nor told (only those before *upTo*, the
         * event that showed the gap, which its caller takes in). Resolves true
         * when the fetch answered.
         */
        catchUp: function (chatId, upTo) {
            var view = ChatSync.forChat(chatId);
            if (!chatId || typeof fetch !== 'function') return Promise.resolve(false);
            var quiet = !view.lastSeq;
            return fetch('/api/chatsync/events?chat=' + encodeURIComponent(chatId) + '&after=' + view.lastSeq)
                .then(function (res) { return res.json(); })
                .then(function (body) {
                    var events = (body && body.events) || [];
                    for (var i = 0; i < events.length; i++) {
                        var missed = Object.assign({ chat_id: chatId }, events[i]);
                        if (!quiet) take(view, missed);
                        else if (!upTo || Number(missed.seq || 0) < upTo) view.apply(missed);
                    }
                    return true;
                })
                .catch(function () { return false; });
        },
        showNotice: function (text) {
            paintNotice(text);
        }
    };

    function currentChat() {
        return (typeof window !== 'undefined' && window.currentChat) || 'default.json';
    }

    // Apply *event* to its view; if it is new, paint it and tell listeners.
    function take(view, event) {
        if (!view.apply(event)) return;
        paintFromEvent(event);
        tell(event);
    }

    function endTurnHere() {
        ChatSync._turnInFlight = false;
        ChatSync._turnActionId = null;
        paintBadge('');
        setComposerLocked(false);
    }

    function paintNotice(text) {
        if (typeof document === 'undefined') return;
        ensureChrome();
        var notice = document.getElementById('hr-chatsync-notice');
        if (!notice) return;
        notice.textContent = text || '';
        notice.hidden = !text;
    }

    // phonesend-3: an answer arriving never locks the text box or Send on any
    // page of the chat -- a send then steers the answer (chat-steer.js). The
    // name stays for its callers; it only shows Stop while the answer runs.
    function setComposerLocked(locked) {
        if (typeof document === 'undefined') return;
        if (typeof window.setStreamingState === 'function' && locked) {
            window.setStreamingState(true);
        } else if (typeof window.setStreamingState === 'function' && !locked) {
            window.setStreamingState(false);
        }
    }

    function paintBadge(deviceName) {
        if (typeof document === 'undefined') return;
        ensureChrome();
        var badge = document.getElementById('hr-chatsync-badge');
        if (!badge) return;
        if (deviceName) {
            badge.textContent = 'streaming from ' + deviceName;
            badge.hidden = false;
        } else {
            badge.textContent = '';
            badge.hidden = true;
        }
    }

    function ensureChrome() {
        if (typeof document === 'undefined') return;
        var composer = document.querySelector('.composer');
        if (!composer) return;
        if (!document.getElementById('hr-chatsync-badge')) {
            var badge = document.createElement('div');
            badge.id = 'hr-chatsync-badge';
            badge.setAttribute('role', 'status');
            badge.hidden = true;
            composer.insertBefore(badge, composer.firstChild);
        }
        if (!document.getElementById('hr-chatsync-notice')) {
            var notice = document.createElement('div');
            notice.id = 'hr-chatsync-notice';
            notice.setAttribute('role', 'status');
            notice.hidden = true;
            var badgeEl = document.getElementById('hr-chatsync-badge');
            if (badgeEl && badgeEl.nextSibling) {
                composer.insertBefore(notice, badgeEl.nextSibling);
            } else {
                composer.insertBefore(notice, composer.firstChild);
            }
        }
    }

    function paintFromEvent(event) {
        if (!event) return;
        var kind = event.type;
        if (kind === 'turn_started') {
            ChatSync._turnActionId = event.action_id || null;
            paintNotice('');
        }
        if (kind === 'turn_started' || kind === 'message_chunk_streamed') {
            ChatSync._turnInFlight = true;
            paintBadge(event.device_name || (event.payload && event.payload.device_name) || 'another window');
            setComposerLocked(true);
        }
        if (kind === 'turn_ended') {
            ChatSync._holdWatch = null;
            endTurnHere();
        }
        // toolsfirst S5: the AI entered or left plan mode; the selector follows,
        // without posting the mode anywhere (interaction-mode.js followServerMode).
        if (kind === 'mode_changed' && typeof window.followServerMode === 'function') {
            window.followServerMode(event.payload && event.payload.mode, event.chat_id);
        }
        // turn_rejected paints nothing since phonesend-3: the refused page
        // sends the words to the running answer instead (chat-steer.js).
        if ((kind === 'revert_applied' || kind === 'message_deleted' || kind === 'fork_applied')
            && typeof window.pollHistory === 'function') {
            window.pollHistory(true);
        }
        if (kind === 'message_chunk_streamed' && typeof document !== 'undefined') {
            var history = document.getElementById('chat-history');
            if (!history) return;
            var payload = event.payload || {};
            var mid = payload.message_id || 'stream';
            var node = document.querySelector('[data-chatsync-stream="' + mid + '"]');
            if (!node) {
                node = document.createElement('div');
                node.className = 'chat-message ai-msg chatsync-stream';
                node.setAttribute('data-chatsync-stream', mid);
                history.appendChild(node);
            }
            node.textContent = (node.textContent || '') + (payload.chunk || '');
            // Follow the other device's stream like our own: at the bottom the
            // view follows; scrolled up, it stays and the badge shows.
            if (window.ScrollManager) window.ScrollManager.onContentAdded();
        }
    }


    // Every chat change (the first one on page load included) reads the new
    // chat's hold; a lock read for the chat being left goes with it.
    if (typeof document !== 'undefined' && document.addEventListener) {
        document.addEventListener('hyperrelay:chat-changed', function (e) {
            var chat = (e && e.detail && e.detail.chat) || currentChat();
            if (ChatSync._holdWatch && ChatSync._holdWatch !== chat) {
                ChatSync._holdWatch = null;
                endTurnHere();
            }
            ChatSync.readHold(chat);
        });
        // phonesend-3 (G1): a page that may have missed events -- it woke,
        // came back online, or its event feed reconnected -- takes in what
        // it missed and reads the chat's hold again, so no badge or waiting
        // mark is left stale.
        var again = function () {
            var chat = currentChat();
            ChatSync.catchUp(chat);
            ChatSync.readHold(chat);
        };
        document.addEventListener('hyperrelay:stream-reconnected', again);
        document.addEventListener('visibilitychange', function () {
            if (document.visibilityState === 'visible') again();
        });
        if (typeof window !== 'undefined' && window.addEventListener) window.addEventListener('online', again);
    }

    root.ChatSync = ChatSync;
}(typeof window !== 'undefined' ? window : globalThis));
