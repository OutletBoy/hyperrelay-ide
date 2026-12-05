/**
 * ChatSteer -- a message sent while an answer is arriving steers that answer.
 *
 * phonesend-3 (docs/PLANS/ide-phone/2026-09-24-phonesend3-type-and-send-while-a-reply-streams.md).
 * The text box never locks. A send while an answer arrives in this chat (from
 * this page or any other page of the chat) is held on the server
 * (POST /api/chatsync/steer) and shows at once as the person's message, with
 * a note saying when the AI reads it and a Cancel button
 * (chat-steer-bubble.js). The server says which, from what the answering
 * model can do: "at its next step, or right after this reply" (it runs tool
 * steps, so it can take the words between two of them) or "right after this
 * reply" (it cannot).
 * An answer the server holds nothing for (Regenerate, Edit or Resume on this
 * page) cannot take them: they wait HERE, shown the same way, and go out as
 * the next message when that answer ends (kept for this tab in
 * sessionStorage, so a reload gives them back to the box). Words that go out
 * as a message of their own never pass through the text box again, so a
 * draft typed meanwhile is never touched.
 *   - the running answer reads it at its next step (chatsync
 *     `steer_delivered`), and the note goes on every page of the chat;
 *   - when the answer ends with it still waiting, a page of the chat claims
 *     it (a token with a lease) and starts the follow-up turn at once. The
 *     page that sent it goes first; any other page steps in after a short
 *     wait; with no page on the chat the server sends it itself
 *     (server/chatsync_steer_followup.py). Every other page removes the
 *     bubble on `steer_claimed` (the follow-up shows the words as its own
 *     message; a claim that comes back draws it again). The follow-up's send
 *     carries the token; a claim nobody sends in time comes back waiting
 *     (`restored: "lease_expired"`) and another page sends it, so the words
 *     are neither lost nor sent twice. A follow-up that could not be sent
 *     gives its claim back (/steer/release);
 *   - Cancel takes it back. The server decides, atomically with delivery: a
 *     Cancel that loses shows it read. The words go back into the text box
 *     of the page that pressed Cancel, above any draft there. Offline, the
 *     bubble says "Not cancelled yet" and keeps trying.
 * A failed send is tried again with the same id (the server keeps one copy);
 * if it never gets through, the words go back into the text box.
 * A page that was away (asleep, offline, reloaded) asks the server what is
 * waiting and what became of each message it shows (reconcile), so no bubble
 * is left saying "waiting" after the fact.
 *
 * Words that cannot go out go back into the box (chat-steer-words.js).
 * Loaded after chat-sync.js, chat-steer-bubble.js and chat-steer-words.js;
 * stream-controller.js
 * calls ChatSteer.send and registers window.HyperRelaySendFollowUp.
 */
(function (root) {
    'use strict';

    var Bubble = root.ChatSteerBubble;
    var Words = root.ChatSteerWords;
    var PICTURE_WAITS = 'A picture can be added when this answer ends. Your message is still in the box.';
    var NOT_SENT = 'Could not send it. Your message is back in the box.';
    var ARRIVED_AFTER_ALL = 'That message did reach the AI. It is also back in the box.';
    var FOLLOW_UP_WAITS = 'Could not start the reply to the waiting message. '
        + 'It stays here and goes to the AI with the next message.';
    var FOLLOW_UP_LATER = 'Could not reach the server. The waiting message comes back in a moment.';
    var WORDS_LATER = 'A message in another chat was taken back. '
        + 'Its words go back in the box when you open that chat again.';
    var NOT_SENT_LATER = 'Could not send a message in another chat. '
        + 'Its words go back in the box when you open that chat again.';
    var NOT_READ = 'A waiting message could not be saved to the chat, so the AI has not read it yet. '
        + 'It is still waiting.';
    // How many times words that go out as their own message try again when
    // an answer started meanwhile (they then steer that answer instead).
    var RESTEER_TRIES = 2;
    // Tries for a send, a give-back and a cancel, and the wait before each
    // retry (1 s, then 2 s, 4 s ...; a cancel keeps trying every 10 s after).
    var SEND_TRIES = 4;
    var RELEASE_TRIES = 4;
    var RETRY_WAIT_MS = 1000;
    var CANCEL_WAIT_MAX_MS = 10000;
    // The page that sent the waiting message starts the follow-up at once;
    // another page of the chat waits this long first, in case that page is
    // still here (a phone that slept is not).
    var OTHER_PAGE_WAIT_MS = 1500;
    // How long a page waits for the ending answer to finish here and for the
    // chat's hold to be released before it gives up on the follow-up (the
    // next answer's first step then reads the message instead).
    var FREE_WAIT_MS = 20000;
    var POLL_MS = 150;

    // steer id -> { chat, text, state: 'pending' | 'delivered' | 'claimed',
    //               mode, mine, sending, cancelling, cancelRetry, here }
    // ('here': waiting on this page, the server holds nothing for it)
    var known = {};
    var lastMode = {};
    var followUpBusy = {};
    // The page is going away (reload, close): its own answer ends with it,
    // and words that waited here must stay recorded for the next page, not
    // be sent into a page that is leaving.
    var leaving = false;

    function currentChat() {
        return (typeof window !== 'undefined' && window.currentChat) || 'default.json';
    }

    function sleep(ms) {
        return new Promise(function (resolve) { setTimeout(resolve, ms); });
    }

    // stopall-b: the chat's answer was ended by Stop (here, or on another page): words waiting
    // there stay shown and are not sent on their own (stop-controller.js; until the next answer).
    function stoppedHere(chat) {
        return !!(root.HRStop && root.HRStop.endedByStop(chat));
    }
    // ... and a follow-up that began before a Stop sends nothing after it (its cause is stale).
    function refused(cause) {
        return !!(cause && root.HRStop && root.HRStop.refused(cause));
    }

    function localBusy() {
        return !!root._hyperRelayActiveStreamState;
    }

    function notice(text) {
        if (root.ChatSync && typeof root.ChatSync.showNotice === 'function') root.ChatSync.showNotice(text);
    }

    function postJson(url, body) {
        return fetch(url, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body),
        });
    }

    function getJson(url) {
        return fetch(url).then(function (res) { return res.ok ? res.json() : null; });
    }

    function waitingIn(chat) {
        return Object.keys(known).filter(function (id) {
            return known[id].chat === chat && known[id].state === 'pending' && !known[id].here;
        });
    }

    // -- words that wait on this page ------------------------------------------

    function writeHeld() {
        Words.saveHeld(Object.keys(known).filter(function (id) { return known[id].here; })
            .map(function (id) { return { id: id, chat: known[id].chat, text: known[id].text }; }));
    }

    function holdHere(id) {
        var item = known[id];
        if (!item) return;
        item.here = true;
        item.sending = false;
        item.mode = 'wait';
        writeHeld();
        Bubble.show(id, item);
    }

    function forgetHere(ids) {
        ids.forEach(function (id) { if (known[id]) known[id].here = false; });
        writeHeld();
    }

    // -- drawing ---------------------------------------------------------------

    function draw(id) {
        var item = known[id];
        if (!item || item.chat !== currentChat()) return;
        watchRedraws();
        Bubble.paint(id, item, cancel);
        Bubble.show(id, item);
    }

    function setState(id, state) {
        if (!known[id]) return;
        known[id].state = state;
        if (state !== 'pending') known[id].cancelRetry = false;
        // Handed to a follow-up: that message shows the words, not this bubble.
        // Read, and the history already shows its saved copy: one message, not two.
        if (state === 'claimed' || (state === 'delivered' && Bubble.saved(id))) Bubble.remove(id);
        else Bubble.show(id, known[id]);
    }

    // What the server says became of a message, as the page shows it.
    function settle(id, outcome) {
        var item = known[id];
        if (!item) return;
        if (outcome === 'delivered') setState(id, 'delivered');      // read inside the answer
        else if (outcome === 'claimed') setState(id, 'claimed');     // a follow-up is taking it
        else if (outcome === 'sent' || (outcome === 'cancelled' && !item.cancelling)) forget(id);
    }

    function forget(id) {
        Bubble.remove(id);
        delete known[id];
    }

    // A redraw of the history drops what is not saved yet: paint the waiting
    // messages of this chat again, after everything else.
    function repaintWaiting() {
        Object.keys(known).forEach(function (id) {
            if (known[id].state === 'pending' && !Bubble.find(id)) draw(id);
            else if (known[id].state === 'delivered' && Bubble.saved(id)) Bubble.remove(id);
        });
    }

    function watchRedraws() {
        var history = document.getElementById('chat-history');
        if (!history || typeof MutationObserver !== 'function' || history.__steerWatched) return;
        history.__steerWatched = true;
        new MutationObserver(repaintWaiting).observe(history, { childList: true });
    }

    // -- sending -------------------------------------------------------------

    /**
     * Send *text* to the answer arriving in *chat* now. Resolves to:
     *   'queued' -- held (on the server, or on this page for an answer the
     *               server holds nothing for); the bubble shows it waiting.
     *               If nothing is answering after all, it goes out as the
     *               next message of the chat on its own;
     *   'kept'   -- not sent; the words are in the text box, a notice says why.
     * opts.keepBox: the words already left the text box (do not clear it: the
     * person may have typed a new draft since).
     * opts.noAutoSend: words the person did not type themselves (realauto-b L7:
     * the retry after "Allow once"). When nothing the server holds is answering
     * (409) they are NOT sent as a new message: the bubble goes and the answer
     * is 'kept', so the caller can hand them to the person instead.
     */
    function send(chat, text, opts) {
        opts = opts || {};
        if (opts.hasAttachments) {
            notice(PICTURE_WAITS);
            return Promise.resolve('kept');
        }
        if (!text || !String(text).trim()) return Promise.resolve('kept');
        if (!opts.keepBox && typeof root.clearComposer === 'function') root.clearComposer();
        return hold(chat, text, 0, !!opts.noAutoSend);
    }

    function hold(chat, text, resteers, noAutoSend) {
        var id = root.ChatSync ? root.ChatSync.newActionId() : ('act-' + Date.now());
        known[id] = { chat: chat, text: text, state: 'pending', mode: lastMode[chat] || 'wait',
                      mine: true, sending: true, resteers: resteers, noAutoSend: !!noAutoSend };
        draw(id);
        if (root.ScrollManager) root.ScrollManager.scrollToBottom(true);
        return postSteer(id, 1);
    }

    function postSteer(id, attempt) {
        var item = known[id];
        if (!item) return Promise.resolve('kept');
        return postJson('/api/chatsync/steer', {
            chat: item.chat, message: item.text, action_id: id,
            device_name: root.ChatSync ? root.ChatSync.deviceName() : 'this device',
        }).then(function (res) {
            if (res.ok) {
                return res.json().then(function (body) {
                    item.sending = false;
                    notice('');
                    if (body && body.mode) {
                        item.mode = body.mode;
                        lastMode[item.chat] = body.mode;
                    }
                    if (body && body.held === false) reconcile(item.chat);   // read or handed on already
                    Bubble.show(id, item);
                    return 'queued';
                });
            }
            if (res.status === 409) {
                // Nothing the server holds is answering. This page's own
                // answer (Regenerate, Edit, Resume) reads it when it ends;
                // with nothing answering at all it goes out now -- unless the
                // caller said it must never send itself (opts.noAutoSend).
                if (item.noAutoSend) {
                    forget(id);
                    return 'kept';
                }
                if (localBusy()) holdHere(id);
                else sendNow(item.chat, [id]);
                return 'queued';
            }
            if (res.status === 400) return giveUpSend(id, false);
            throw new Error('steer refused: ' + res.status);
        }).catch(function () {
            if (!known[id] || known[id].cancelling) return 'queued';
            if (attempt < SEND_TRIES) {
                return sleep(RETRY_WAIT_MS * Math.pow(2, attempt - 1)).then(function () {
                    return postSteer(id, attempt + 1);
                });
            }
            return giveUpSend(id, true);
        });
    }

    // The send never got through: the words go back into the text box, and
    // -- in case one try did land and only its answer was lost -- the id is
    // cancelled on the server, so it is never read behind the person's back.
    function giveUpSend(id, maybeLanded) {
        var item = known[id];
        if (!item) return 'kept';
        forget(id);
        Words.giveBack(item.chat, item.text, NOT_SENT, NOT_SENT_LATER);
        if (maybeLanded) {
            cancelOnServer(item.chat, id, 1, function (status) {
                if (status === 'delivered' || status === 'claimed' || status === 'sent') notice(ARRIVED_AFTER_ALL);
            });
        }
        return 'kept';
    }

    function waitLocalIdle() {
        var deadline = Date.now() + FREE_WAIT_MS;
        return (function loop() {
            if (!localBusy() || Date.now() > deadline) return Promise.resolve();
            return sleep(POLL_MS).then(loop);
        })();
    }

    /**
     * The words of *ids* go out now as the next message of *chat*, through the
     * follow-up path, which never reads or clears the text box. If it cannot
     * go out: an answer began meanwhile -> they steer it (a new waiting
     * message; at most RESTEER_TRIES times); otherwise they go back into the
     * box, above any draft, with a notice.
     */
    function sendNow(chat, ids) {
        if (leaving) return;
        var items = ids.map(function (id) { return known[id]; }).filter(Boolean);
        if (!items.length) return;
        var resteers = Math.max.apply(null, items.map(function (i) { return i.resteers || 0; }));
        forgetHere(ids);
        ids.forEach(forget);
        var words = items.map(function (i) { return i.text; }).join('\n\n');
        if (chat !== currentChat() || typeof root.HyperRelaySendFollowUp !== 'function') {
            Words.giveBack(chat, words, NOT_SENT, NOT_SENT_LATER);
            return;
        }
        root.HyperRelaySendFollowUp(words, function onUnsent(reason) {
            if (reason === 'turn_in_flight' && chat === currentChat() && resteers < RESTEER_TRIES) {
                return hold(chat, words, resteers + 1);
            }
            Words.giveBack(chat, words, NOT_SENT, NOT_SENT_LATER);
        });
    }

    // This page's own answer ended: words that waited here go out now (or
    // steer an answer another page started meanwhile).
    function sendHeldHere() {
        var ids = Object.keys(known).filter(function (id) { return known[id].here; });
        if (!ids.length) return;
        waitLocalIdle().then(function () {
            if (localBusy()) return;                 // another answer here: its end sends them
            var byChat = {};
            ids.forEach(function (id) {
                if (known[id] && known[id].here && !stoppedHere(known[id].chat)) (byChat[known[id].chat] = byChat[known[id].chat] || []).push(id);
            });
            Object.keys(byChat).forEach(function (chat) { sendNow(chat, byChat[chat]); });
        });
    }

    // -- cancelling ----------------------------------------------------------

    /** Cancel the waiting message *id* (this page's Cancel button). */
    function cancel(id) {
        var item = known[id];
        if (!item || item.state !== 'pending' || item.cancelling) return Promise.resolve(null);
        if (item.here) {                         // only this page has it
            forgetHere([id]);
            forget(id);
            Words.giveBack(item.chat, item.text, '', WORDS_LATER);
            return Promise.resolve('cancelled');
        }
        item.cancelling = true;
        return new Promise(function (resolve) {
            cancelOnServer(item.chat, id, 1, function (status, words) {
                item.cancelling = false;
                if (status === 'cancelled') {
                    forget(id);
                    Words.giveBack(item.chat, words || item.text, '', WORDS_LATER);
                } else {
                    settle(id, status);                 // the AI got it first
                }
                resolve(status);
            });
        });
    }

    // Keep asking until the server answers; never a silent loss. While it
    // cannot be reached, the bubble says so (not for the quiet give-up cancel).
    function cancelOnServer(chat, id, attempt, done) {
        postJson('/api/chatsync/steer/cancel', { chat: chat, id: id }).then(function (res) {
            if (res.status === 400) return done('refused');
            if (!res.ok) throw new Error('cancel refused: ' + res.status);
            return res.json().then(function (body) {
                if (known[id]) {
                    known[id].cancelRetry = false;
                    Bubble.notCancelled(id, false);
                }
                done(body.status, body.item && body.item.text);
            });
        }).catch(function () {
            var item = known[id];
            if (item && item.state !== 'pending') return done(item.state);
            if (item) {
                item.cancelRetry = true;
                Bubble.notCancelled(id, true);
            }
            var wait = Math.min(RETRY_WAIT_MS * Math.pow(2, attempt - 1), CANCEL_WAIT_MAX_MS);
            waitOrOnline(wait).then(function () { cancelOnServer(chat, id, attempt + 1, done); });
        });
    }

    function waitOrOnline(ms) {
        return new Promise(function (resolve) {
            var timer = setTimeout(finish, ms);
            function finish() {
                clearTimeout(timer);
                if (root.removeEventListener) root.removeEventListener('online', finish);
                resolve();
            }
            if (root.addEventListener) root.addEventListener('online', finish);
        });
    }

    // -- the follow-up turn --------------------------------------------------

    function waitFree(chat) {
        var deadline = Date.now() + FREE_WAIT_MS;
        return (function loop() {
            if (Date.now() > deadline) return Promise.resolve(false);
            if (localBusy()) return sleep(POLL_MS).then(loop);
            return getJson('/api/chatsync/turn?chat=' + encodeURIComponent(chat)).then(function (body) {
                if (body && !body.held) return true;
                return sleep(POLL_MS).then(loop);
            }, function () { return sleep(POLL_MS).then(loop); });
        })();
    }

    function followUp(chat) {
        if (followUpBusy[chat] || stoppedHere(chat)) return;
        var cause = root.HRStop ? root.HRStop.stamp(chat) : null;
        var first = waitingIn(chat).some(function (id) { return known[id].mine; });
        followUpBusy[chat] = true;
        sleep(first ? 0 : OTHER_PAGE_WAIT_MS).then(function () {
            return waitFree(chat);
        }).then(function (free) {
            if (!free || currentChat() !== chat) return null;
            // Read what is true (and show it: a page that missed "read" events
            // must not keep a waiting note on something the AI already has).
            return reconcile(chat);
        }).then(function (body) {
            if (!body || body.held || !(body.pending || []).length || refused(cause)) return null;
            return postJson('/api/chatsync/steer/claim', { chat: chat })
                .then(function (res) { return res.ok ? res.json() : null; });
        }).then(function (claimed) {
            var items = (claimed && claimed.items) || [];
            if (!items.length) return null;
            if (typeof root.HyperRelaySendFollowUp !== 'function' || refused(cause)) return giveBack(chat, claimed.claim, items);
            // This page shows the follow-up as one message of its own.
            items.forEach(function (item) { forget(item.id); });
            var words = items.map(function (item) { return item.text; }).join('\n\n');
            return root.HyperRelaySendFollowUp(words, function onUnsent() {
                return giveBack(chat, claimed.claim, items);
            }, claimed.claim);
        }).catch(function (err) {
            console.warn('[ChatSteer] follow-up failed:', err);
        }).then(function () {
            followUpBusy[chat] = false;
        });
    }

    // The follow-up with this claim did not go out: give the claim back, so
    // the words wait again on every page. Never this page's text box: it may
    // not be the device that wrote them. If the server cannot be reached, the
    // claim's lease runs out there and the words come back by themselves.
    function giveBack(chat, claim, items) {
        items.forEach(function (item) {
            known[item.id] = { chat: chat, text: item.text, state: 'pending', mode: item.mode || 'wait',
                               mine: !!(known[item.id] && known[item.id].mine) };
            draw(item.id);
        });
        return (function attempt(n) {
            return postJson('/api/chatsync/steer/release', { chat: chat, claim: claim }).then(function (res) {
                if (!res.ok) throw new Error('release refused: ' + res.status);
                return res.json();
            }).then(function (body) {
                if (body && (body.ids || []).length) notice(FOLLOW_UP_WAITS);
                else reconcile(chat);                  // sent or back already: ask what is true
            }).catch(function () {
                if (n < RELEASE_TRIES) return sleep(RETRY_WAIT_MS * n).then(function () { return attempt(n + 1); });
                notice(FOLLOW_UP_LATER);
            });
        })(1);
    }

    // -- what the other pages of the chat say ---------------------------------

    function onEvent(event) {
        if (!event || !event.chat_id) return;
        var chat = event.chat_id;
        var payload = event.payload || {};
        var kind = event.type;
        if (kind === 'steer_queued' && payload.id) {
            if (payload.mode) lastMode[chat] = payload.mode;
            var had = known[payload.id];
            if (!had || payload.restored) {
                known[payload.id] = { chat: chat, text: payload.text || (had && had.text) || '',
                                      state: 'pending', mode: payload.mode || 'wait', mine: !!(had && had.mine) };
            } else if (payload.mode) {
                had.mode = payload.mode;
                had.sending = false;              // the server has it; its reply may come later
            }
            draw(payload.id);
            // A page that claimed these went away: another page sends them.
            if (payload.restored === 'lease_expired' && chat === currentChat()
                && !(root.ChatSync && root.ChatSync.isTurnInFlight())) followUp(chat);
        } else if (kind === 'steer_delivered' || kind === 'steer_claimed') {
            var state = kind === 'steer_delivered' ? 'delivered' : 'claimed';
            (payload.ids || []).forEach(function (id) { setState(id, state); });
        } else if (kind === 'steer_cancelled' && payload.id) {
            if (known[payload.id] && !known[payload.id].cancelling) forget(payload.id);
        } else if (kind === 'steer_not_read' && chat === currentChat()) {
            notice(NOT_READ);
        } else if (kind === 'turn_started' && root.HRStop) {
            root.HRStop.clearStopped(chat);             // a new answer: words wait for its end
        } else if (kind === 'turn_ended') {
            if (payload.reason === 'stopped' && root.HRStop) root.HRStop.markStopped(chat);
            if (chat === currentChat() && waitingIn(chat).length) followUp(chat);
        }
    }

    // This page's own answer in *chat* has ended (done, error or Stop). The
    // page needs no broadcast to know it: messages still waiting there start
    // the follow-up, as on turn_ended (a lost turn_ended loses nothing).
    function ownAnswerEnded(chat) {
        sendHeldHere();
        if (!chat || chat !== currentChat()) return;
        if (waitingIn(chat).length) followUp(chat);
    }

    /**
     * Ask the server what is waiting in *chat* and what became of every
     * message this page shows there; make the page agree. Run when a chat
     * opens and whenever the page may have missed events (it woke, came back
     * online, or its event feed reconnected). Starts the follow-up when
     * something waits and nothing is answering.
     */
    function reconcile(chat) {
        if (!chat || typeof fetch !== 'function') return Promise.resolve(null);
        return getJson('/api/chatsync/steer?chat=' + encodeURIComponent(chat)).then(function (body) {
            if (!body || currentChat() !== chat) return body;
            var waiting = {};
            (body.pending || []).forEach(function (item) {
                waiting[item.id] = true;
                var had = known[item.id];
                known[item.id] = { chat: chat, text: item.text, state: 'pending', mode: item.mode || 'wait',
                                   mine: !!(had && had.mine), cancelling: had && had.cancelling,
                                   cancelRetry: had && had.cancelRetry };
                draw(item.id);
            });
            var outcomes = body.outcomes || {};
            Object.keys(known).forEach(function (id) {
                var item = known[id];
                if (item.chat !== chat || waiting[id] || item.sending || item.here) return;
                var outcome = outcomes[id];
                if (item.state === 'claimed') {
                    if (outcome !== 'claimed') settle(id, outcome || 'sent');
                    return;
                }
                if (item.state !== 'pending') return;
                if (outcome) settle(id, outcome);
                else if (item.mine) { item.sending = true; postSteer(id, 1); }   // it never arrived
                else forget(id);
            });
            if (!body.held && (body.pending || []).length) followUp(chat);
            return body;
        }).catch(function () { return null; });
    }

    var ChatSteer = {
        MARKS: Bubble.MARKS,
        PENDING_MARK: Bubble.MARKS.steer,
        send: send,
        cancel: cancel,
        readWaiting: reconcile,
        reconcile: reconcile,
        onEvent: onEvent,
        ownAnswerEnded: ownAnswerEnded,
    };

    if (root.ChatSync && typeof root.ChatSync.listen === 'function') root.ChatSync.listen(onEvent);
    if (typeof document !== 'undefined' && document.addEventListener) {
        document.addEventListener('hyperrelay:chat-changed', function (e) {
            var chat = (e && e.detail && e.detail.chat) || currentChat();
            Object.keys(known).forEach(function (id) {
                if (known[id].chat !== chat) Bubble.remove(id);
            });
            Words.waitingFor(chat);
            reconcile(chat);
        });
        // The page may have missed events: ask what is true now.
        var again = function () { reconcile(currentChat()); };
        document.addEventListener('hyperrelay:stream-reconnected', again);
        document.addEventListener('visibilitychange', function () {
            if (document.visibilityState === 'visible') again();
        });
        if (root.addEventListener) {
            root.addEventListener('online', again);
            // beforeunload comes first, before the page's own answer is cut
            // off; if the leave is called off, the page is still here a
            // moment later and goes on as before.
            root.addEventListener('beforeunload', function () {
                leaving = true;
                setTimeout(function () { leaving = false; }, 1000);
            });
            root.addEventListener('pagehide', function () { leaving = true; });
            root.addEventListener('pageshow', function () { leaving = false; });
        }
    }

    root.ChatSteer = ChatSteer;
}(typeof window !== 'undefined' ? window : globalThis));
