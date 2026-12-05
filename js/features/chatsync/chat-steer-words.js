/**
 * ChatSteerWords -- where the words of a message go when they cannot go out.
 *
 * phonesend-3 (docs/PLANS/ide-phone/2026-09-24-phonesend3-type-and-send-while-a-reply-streams.md).
 * Words taken back (a Cancel, a send that never got through) go into the
 * text box -- but only while their own chat is open: words written for one
 * chat are never put in another chat's box. Otherwise they wait (in
 * localStorage, so a reload keeps them) and go into the box when their chat
 * opens again. The box itself is only ever changed through its own function
 * (prependComposerText, via chat-steer-bubble.js), so a draft there stays.
 *
 * It also keeps, for this tab only (sessionStorage), the words that wait on
 * this page for an answer the server holds nothing for (chat-steer.js,
 * "here"): if the page closes or reloads, that answer is gone, and the words
 * go back into the box when their chat opens, with a notice.
 *
 * Loaded before chat-steer.js (both imported by stream-controller.js).
 */
(function (root) {
    'use strict';

    // Words given back while another chat is open.
    var WORDS_KEY = 'hr.steerWordsBack';
    // Words that wait on this page (this tab only).
    var HELD_KEY = 'hr.steerHeldHere';
    var BACK_AFTER_RELOAD = 'A message that was waiting on this page is back in the box.';

    var backAfterReload = {};

    function currentChat() {
        return (typeof window !== 'undefined' && window.currentChat) || 'default.json';
    }

    function notice(text) {
        if (root.ChatSync && typeof root.ChatSync.showNotice === 'function') root.ChatSync.showNotice(text);
    }

    function wordsBack(words) {
        return !!(root.ChatSteerBubble && root.ChatSteerBubble.wordsBack(words));
    }

    function readLater() {
        try { return JSON.parse(root.localStorage.getItem(WORDS_KEY) || '{}') || {}; }
        catch (err) { return {}; }
    }

    function writeLater(later) {
        try {
            if (Object.keys(later).length) root.localStorage.setItem(WORDS_KEY, JSON.stringify(later));
            else root.localStorage.removeItem(WORDS_KEY);
        } catch (err) { /* no storage: the words still wait until this page closes */ }
    }

    function keepForLater(chat, words) {
        var later = readLater();
        (later[chat] = later[chat] || []).push(words);
        writeLater(later);
    }

    /** *words* of *chat* back into the box now, or when *chat* opens again. */
    function giveBack(chat, words, noticeHere, noticeLater) {
        if (!words) return;
        if (chat === currentChat() && wordsBack(words)) {
            if (noticeHere) notice(noticeHere);
            return;
        }
        keepForLater(chat, words);
        notice(noticeLater);
    }

    /**
     * *chat* opened: the words that waited for it go into the box. Words the
     * box cannot take yet (it is still being set up) keep waiting. Returns
     * true when nothing waits for *chat* any more.
     */
    function waitingFor(chat) {
        var later = readLater();
        var words = later[chat];
        if (!words) return true;
        var left = words.filter(function (w) { return !wordsBack(w); });
        if (left.length) later[chat] = left;
        else delete later[chat];
        writeLater(later);
        if (left.length === words.length) return false;
        if (backAfterReload[chat]) notice(BACK_AFTER_RELOAD);
        delete backAfterReload[chat];
        return !left.length;
    }

    // A page that loads with words waiting for its chat: the chat was opened
    // before this script ran (or before the box was ready), so give them back
    // once the box is there.
    function waitingAtLoad() {
        if (!Object.keys(readLater()).length) return;
        var deadline = Date.now() + 60000;
        (function tryNow() {
            var chat = typeof window !== 'undefined' && window.currentChat;
            var ready = chat && typeof root.prependComposerText === 'function'
                && root.ChatSync && typeof root.ChatSync.showNotice === 'function';
            if (ready && waitingFor(chat)) return;
            if (Date.now() < deadline) setTimeout(tryNow, 250);
        })();
    }

    function heldStore() {
        try { return root.sessionStorage || null; } catch (err) { return null; }
    }

    /** Record the words waiting on this page: [{id, chat, text}]. */
    function saveHeld(held) {
        var store = heldStore();
        if (!store) return;
        try {
            if (held.length) store.setItem(HELD_KEY, JSON.stringify(held));
            else store.removeItem(HELD_KEY);
        } catch (err) { /* no storage: they still wait until this page closes */ }
    }

    // A page of this tab closed (or reloaded) while words waited on it.
    function heldBeforeReload() {
        var store = heldStore();
        var held = [];
        try { held = JSON.parse((store && store.getItem(HELD_KEY)) || '[]') || []; } catch (err) { held = []; }
        if (!Array.isArray(held) || !held.length) return;
        held.forEach(function (h) {
            if (!h || !h.text || !h.chat) return;
            keepForLater(h.chat, h.text);
            backAfterReload[h.chat] = true;
        });
        try { store.removeItem(HELD_KEY); } catch (err) { /* nothing to clear */ }
    }

    heldBeforeReload();
    waitingAtLoad();

    root.ChatSteerWords = {
        BACK_AFTER_RELOAD: BACK_AFTER_RELOAD,
        giveBack: giveBack,
        waitingFor: waitingFor,
        saveHeld: saveHeld,
    };
}(typeof window !== 'undefined' ? window : globalThis));
