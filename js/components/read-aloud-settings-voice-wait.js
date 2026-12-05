/*
 * rasettings-split -- waiting for the device's voice list to arrive.
 *
 * Chrome and Android hand back an empty voice list until voiceschanged
 * fires. One shared voiceschanged listener fans out to subscribers; a
 * picker shows 'Loading voices...' and polls until voices arrive or the
 * wait runs out, then paints. Owns S.voicePollMs, S.voicePollMaxMs and
 * S.voiceSchedule (setVoiceWaitConfig lets tests drive the clock).
 *
 * Split out of read-aloud-settings.js by rasettings-split; code moved
 * verbatim. Plan: docs/PLANS/done/ide-phone/2026-09-22-rasettings-split-the-speech-settings-file-is-past-the-ceiling.md
 */
(function () {
    'use strict';

    var P = window.ReadAloudSettingsParts;
    var S = P.state;

    /* Late-bound: these live in sibling read-aloud-settings-*.js modules. */
    var voices = P.imp('voices'),
        clearSelect = P.imp('clearSelect'),
        fillVoiceSelect = P.imp('fillVoiceSelect'),
        refreshDiagnostics = P.imp('refreshDiagnostics'),
        refreshLangNote = P.imp('refreshLangNote');

    var VOICES_POLL_MS = 250;
    var VOICES_POLL_MAX_MS = 3000;
    S.voicePollMs = VOICES_POLL_MS;
    S.voicePollMaxMs = VOICES_POLL_MAX_MS;
    S.voiceSchedule = null;
    var voiceSubscribers = [];
    var sharedVoicesHandler = null;

    function setVoiceWaitConfig(opts) {
        opts = opts || {};
        if (opts.pollMs != null) S.voicePollMs = Number(opts.pollMs) || VOICES_POLL_MS;
        if (opts.maxMs != null) S.voicePollMaxMs = Number(opts.maxMs) || VOICES_POLL_MAX_MS;
        if (Object.prototype.hasOwnProperty.call(opts, 'schedule')) S.voiceSchedule = opts.schedule;
    }

    function ensureSharedVoicesSubscription() {
        if (sharedVoicesHandler) return;
        if (!window.speechSynthesis || typeof window.speechSynthesis.addEventListener !== 'function') return;
        sharedVoicesHandler = function () {
            var copy = voiceSubscribers.slice();
            for (var i = 0; i < copy.length; i++) {
                try { copy[i](); } catch (_err) { /* subscriber */ }
            }
        };
        window.speechSynthesis.addEventListener('voiceschanged', sharedVoicesHandler);
    }

    function subscribeVoices(fn) {
        ensureSharedVoicesSubscription();
        voiceSubscribers.push(fn);
        return function unsubscribe() {
            var idx = voiceSubscribers.indexOf(fn);
            if (idx !== -1) voiceSubscribers.splice(idx, 1);
        };
    }

    function setLoadingVoices(select) {
        clearSelect(select);
        var opt = document.createElement('option');
        opt.disabled = true;
        opt.selected = true;
        opt.textContent = 'Loading voices...';
        select.appendChild(opt);
        select.disabled = true;
    }

    function detachVoicePicker(select) {
        if (!select || typeof select._hrVoicesCleanup !== 'function') return;
        try { select._hrVoicesCleanup(); } catch (_err) { /* already gone */ }
        select._hrVoicesCleanup = null;
    }

    function attachVoiceListWait(select, host) {
        detachVoicePicker(select);
        var list = voices();
        var done = false;
        var pollToken = null;
        var elapsed = 0;
        var unsub = null;

        function paintReady() {
            fillVoiceSelect(select);
            refreshDiagnostics(host);
            refreshLangNote(host);
        }

        function finishWait() {
            if (done) return;
            done = true;
            if (typeof unsub === 'function') {
                try { unsub(); } catch (_u) { /* */ }
            }
            unsub = null;
            if (pollToken != null && typeof S.voiceSchedule !== 'function' && typeof clearInterval === 'function') {
                try { clearInterval(pollToken); } catch (_c) { /* */ }
            }
            pollToken = null;
        }

        function onVoices() {
            if (done) return;
            if (voices().length) {
                finishWait();
                paintReady();
            }
        }

        unsub = subscribeVoices(onVoices);

        if (list.length) {
            paintReady();
            select._hrVoicesCleanup = function () { finishWait(); };
            return;
        }

        setLoadingVoices(select);

        function pollTick() {
            if (done) return;
            elapsed += S.voicePollMs;
            if (voices().length) {
                finishWait();
                paintReady();
                return;
            }
            if (elapsed >= S.voicePollMaxMs) {
                finishWait();
                paintReady();
                return;
            }
            if (typeof S.voiceSchedule === 'function') {
                pollToken = S.voiceSchedule(S.voicePollMs, pollTick);
            }
        }

        if (typeof S.voiceSchedule === 'function') {
            pollToken = S.voiceSchedule(S.voicePollMs, pollTick);
        } else if (typeof setInterval === 'function') {
            pollToken = setInterval(function () {
                elapsed += S.voicePollMs;
                if (voices().length || elapsed >= S.voicePollMaxMs) {
                    finishWait();
                    paintReady();
                }
            }, S.voicePollMs);
        }

        select._hrVoicesCleanup = function () {
            finishWait();
        };
    }

    P.setVoiceWaitConfig = setVoiceWaitConfig; P.subscribeVoices = subscribeVoices; P.setLoadingVoices = setLoadingVoices;
    P.detachVoicePicker = detachVoicePicker; P.attachVoiceListWait = attachVoiceListWait;
})();
