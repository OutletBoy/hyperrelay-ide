/*
 * readaloud -- Play reads an assistant reply with the device's own voice.
 *
 * The device voice (Web Speech API) or the PC voice (localvoice), one per
 * read, chosen by js/components/read-aloud-engine.js; both look alike here.
 * Zero tokens, no server route, no provider. Registers into the PF-7
 * message-actions row; this file renders no second Play surface.
 * Decision 1: punctuated chunk queue. Decision 2: Idle/Speaking/Paused
 * with native pause() and a cancel-and-remember fallback.
 * Decision 12: resume point is {chunkIndex, charIndex}.
 * readaloud-7: an engine error is a recoverable event, not the end of the
 * read. Everything that decides what happens NEXT after the engine
 * misbehaves -- retry, skip, give up, and the words the user reads when it
 * does -- lives in js/components/read-aloud-queue.js. This file owns the DOM,
 * the settings and the utterances.
 * Read-aloud Stop is action id stop_readaloud; MENU_DEFS "Stop generation"
 * keeps stop.
 *
 * Plan: docs/PLANS/done/ide-phone/2026-09-18-readaloud-a-play-button-reads-the-last-reply-with-the-devices-own-voice.md
 * Plan: docs/PLANS/done/ide-phone/2026-09-19-readaloud-7-the-read-cannot-survive-a-single-engine-error.md
 * Plan: docs/PLANS/done/ide-phone/2026-09-22-readaloud-10-the-wedge-guard-kills-every-read-at-part-three.md
 */
(function () {
    'use strict';

    var UNAVAILABLE_TITLE = 'Read aloud is not available in this browser.';
    var INCLUDE_KEY = 'hr.readAloud.includeThinking';
    var STOP_READALOUD = 'stop_readaloud';

    var pausedByHide = false;
    var currentTurn = null;
    var currentBtn = null;
    var currentUtterance = null;
    var queue = [];
    var currentIndex = 0;
    var resumeCharIndex = 0;
    var spokenOffset = 0;
    var boundarySeen = false;
    var chunkStartedAt = 0;
    var pauseTimer = null;
    var mode = 'idle';
    var pauseStrategy = 'native';
    var previewActive = false;
    var previewUtterance = null;
    var queueState = null;

    function queueApi() {
        return window.ReadAloudQueue || null;
    }

    function qState() {
        var api = queueApi();
        if (!api) return null;
        if (!queueState) queueState = api.createState();
        return queueState;
    }

    function defaultNow() {
        return Date.now();
    }
    var nowFn = defaultNow;

    function setNow(fn) {
        nowFn = typeof fn === 'function' ? fn : defaultNow;
    }

    function defaultPauseScheduler(ms, fn) {
        return setTimeout(fn, ms);
    }
    var pauseScheduler = defaultPauseScheduler;

    function setPauseScheduler(fn) {
        pauseScheduler = typeof fn === 'function' ? fn : defaultPauseScheduler;
    }

    function defaultPauseStrategy() {
        try {
            var ua = (window.navigator && window.navigator.userAgent) || '';
            if (/Android/i.test(ua) && /Chrome/i.test(ua) && !/Edg/i.test(ua)) return 'fallback';
        } catch (_err) { /* no UA */ }
        return 'native';
    }

    function setPauseStrategy(name) {
        pauseStrategy = name === 'fallback' ? 'fallback' : 'native';
    }

    function clearPauseTimer() {
        if (pauseTimer != null && typeof clearTimeout === 'function') {
            try { clearTimeout(pauseTimer); } catch (_err) { /* test scheduler ids */ }
        }
        pauseTimer = null;
    }

    function engineApi() { return window.ReadAloudEngine || null; }

    /* The engine speaking this read: the device voice or the PC voice. */
    function synth() { var e = engineApi(); return e ? e.synth() : window.speechSynthesis; }

    function newUtterance(text) {
        var e = engineApi();
        return e ? e.utterance(text) : new window.SpeechSynthesisUtterance(text);
    }

    function isAvailable() {
        var e = engineApi();
        if (e) return e.available();
        return !!(window.speechSynthesis && typeof window.speechSynthesis.speak === 'function'
            && typeof window.SpeechSynthesisUtterance === 'function');
    }

    function beginEngine(turn) {
        var e = engineApi();
        if (e) e.begin(function (text) { if (text) notice(rowFor(turn), text); else clearNotice(turn); });
    }

    function includeThinking() {
        if (window.ReadAloudSettings && typeof window.ReadAloudSettings.get === 'function') {
            return !!window.ReadAloudSettings.get().includeThinking;
        }
        try {
            var stored = window.localStorage && localStorage.getItem(INCLUDE_KEY);
            return stored === 'true' || stored === '1';
        } catch (_err) {
            return false;
        }
    }

    function includeTools() {
        if (window.ReadAloudSettings && typeof window.ReadAloudSettings.get === 'function') {
            return !!window.ReadAloudSettings.get().includeTools;
        }
        return false;
    }

    function splitApi() {
        return window.ReadAloudSplit || null;
    }

    function chunksForTurn(turn) {
        var api = splitApi();
        if (!api || typeof api.chunksForTurn !== 'function') return [];
        return api.chunksForTurn(turn, {
            includeThinking: includeThinking(),
            includeTools: includeTools()
        });
    }

    function spokenTextFor(turn) {
        return chunksForTurn(turn).map(function (c) { return c.text; }).join(' ');
    }

    function setIncludeThinking(on) {
        if (window.ReadAloudSettings && typeof window.ReadAloudSettings.set === 'function') {
            window.ReadAloudSettings.set({ includeThinking: !!on });
        } else {
            try {
                if (window.localStorage) localStorage.setItem(INCLUDE_KEY, on ? 'true' : 'false');
            } catch (_err) { /* private mode */ }
        }
        var box = document.getElementById('hr-readaloud-include-thinking');
        if (box) box.checked = !!on;
    }

    function mountSettings() {
        if (window.ReadAloudSettings && typeof window.ReadAloudSettings.mountSettings === 'function') {
            window.ReadAloudSettings.mountSettings();
            return;
        }
    }

    function mountModelSheet() {
        if (window.ReadAloudSettings && typeof window.ReadAloudSettings.mountModelSheet === 'function') {
            window.ReadAloudSettings.mountModelSheet();
        }
    }

    function watchSettings() {
        if (window.ReadAloudSettings && typeof window.ReadAloudSettings.watchSettings === 'function') {
            window.ReadAloudSettings.watchSettings();
            window.ReadAloudSettings.watchModelSheet();
        }
    }

    function onVisibilityChange() {
        if (!isAvailable()) return;
        var hidden = !!(document.hidden || document.visibilityState === 'hidden');
        if (hidden) {
            if (mode === 'speaking' && synth().speaking && !synth().paused
                && typeof synth().pause === 'function') {
                synth().pause();
                pausedByHide = true;
            }
            return;
        }
        if (pausedByHide && typeof synth().resume === 'function') {
            synth().resume();
        }
        pausedByHide = false;
    }

    function playbackState(turn) {
        if (!turn || currentTurn !== turn || mode === 'idle') return 'idle';
        return mode;
    }

    function isSpeaking(turn) {
        return playbackState(turn) === 'speaking';
    }

    function announce(row, text) {
        var api = queueApi();
        if (api) api.announce(row, text);
    }

    function notice(row, text) {
        var api = queueApi();
        if (api) api.showNotice(row, text);
    }

    function clearNotice(turn) {
        var api = queueApi();
        if (api) api.clearNotice(rowFor(turn));
    }

    function rowFor(turn) {
        return turn && turn.querySelector ? turn.querySelector('.hr-msg-actions') : null;
    }

    function controlsApi() {
        return window.ReadAloudControls || null;
    }

    function syncCluster(turn) {
        var c = controlsApi();
        if (c) c.syncCluster(turn);
    }

    function setButtonPlay(btn) {
        var c = controlsApi();
        if (c) c.setButtonPlay(btn);
    }

    function applyUtteranceDefaults(utterance) {
        /* Decision 7 lives in read-aloud-engine.js (localvoice moved it there). */
        var e = engineApi();
        if (e) e.applyDefaults(utterance);
    }

    function logTo(method, a, b) {
        /* readaloud-9 D4: the device log observes the read; nothing it does can reach it. */
        try {
            var log = window.ReadAloudLog;
            if (log && typeof log[method] === 'function') log[method](a, b);
        } catch (_err) { /* observe only */ }
    }

    function speakUtterance(utterance) {
        var api = queueApi();
        if (!isAvailable() || !utterance || !api) return;
        logTo('observe', utterance, utterance === currentUtterance
            ? { index: currentIndex, total: queue.length, from: spokenOffset } : { preview: true });
        api.speak(utterance, function () {
            return currentUtterance === utterance || previewUtterance === utterance;
        });
    }

    function clearPreviewState() {
        previewActive = false;
        previewUtterance = null;
        quiet();
    }

    function resetWedged() {
        /* Clear our own state BEFORE cancelling: cancel() raises canceled on
         * the utterance, and a read we have already dropped must not be
         * resurrected by its own teardown. */
        var prev = currentTurn;
        if (prev) logTo('endRead', 'wedge-reset');
        clearCurrent();
        clearPreviewState();
        if (prev) clearNotice(prev);
        if (isAvailable() && synth().cancel) synth().cancel();
        if (prev) syncCluster(prev);
    }

    function ensureUnwedged(opts) {
        /* Decision 6: mismatch => cancel, reset, proceed; paused-on-hide is no wedge. */
        var api = queueApi();
        if (!isAvailable() || !api) return false;
        return api.ensureUnwedged(qState(), {
            engineSpeaking: function () { return !!synth().speaking; },
            hasUtterance: function () { return !!(currentUtterance || previewUtterance); },
            moduleSpeaking: function () { return (mode === 'speaking' && !pausedByHide) || previewActive; },
            now: function () { return nowFn(); }
        }, resetWedged, opts);
    }

    function quiet(stop) { var api = queueApi(); if (api) api.quiet(qState(), stop); }

    function cancelPendingSpeech() {
        resetWedged();
    }

    function preview() {
        /* Decision 5: stop pending first; one utterance; own state; mutually exclusive with reply. */
        if (!isAvailable()) return;
        ensureUnwedged();
        cancelPendingSpeech();
        beginEngine(null);
        var sentence = (window.ReadAloudSettings && window.ReadAloudSettings.PREVIEW_SENTENCE)
            || 'This is how the current voice will sound.';
        var utterance = newUtterance(sentence);
        applyUtteranceDefaults(utterance);
        previewActive = true;
        previewUtterance = utterance;
        utterance.onend = function () {
            if (previewUtterance !== utterance) return;
            clearPreviewState();
        };
        utterance.onerror = function () {
            if (previewUtterance !== utterance) return;
            clearPreviewState();
        };
        ensureUnwedged({ handoff: true });
        speakUtterance(utterance);
    }

    function recordResumePoint() {
        var api = queueApi();
        if (boundarySeen || !api) return;
        var chunk = queue[currentIndex];
        resumeCharIndex = api.estimateResumeChar({
            fullLen: chunk && chunk.text ? chunk.text.length : 0,
            localLen: currentUtterance && currentUtterance.text
                ? currentUtterance.text.length
                : null,
            elapsedMs: nowFn() - chunkStartedAt,
            rate: (currentUtterance && currentUtterance.rate) || 1,
            spokenOffset: spokenOffset
        });
    }

    function chunkErrorActions(utterance) {
        /* The queue module decides; this turn's state does the moving. */
        return {
            live: function () {
                return !!currentTurn && currentUtterance === utterance && mode === 'speaking';
            },
            retry: function () { speakFrom(currentIndex, resumeCharIndex); },
            advance: function (next) { speakFrom(next); },
            skipped: function (text) { notice(rowFor(currentTurn), text); },
            giveUp: function (text) { endEarly(text); }
        };
    }

    function speakFrom(index, fromChar) {
        clearPauseTimer();
        if (!currentTurn || index >= queue.length) {
            finishPlayback();
            return;
        }
        if (fromChar == null || fromChar < 0) fromChar = 0;
        currentIndex = index;
        var chunk = queue[index];
        var fullText = chunk.text || '';
        spokenOffset = fromChar;
        resumeCharIndex = fromChar;
        boundarySeen = false;
        var text = fromChar > 0 ? fullText.slice(fromChar) : fullText;
        var utterance = newUtterance(text);
        applyUtteranceDefaults(utterance);
        utterance.onstart = function () {
            if (currentUtterance !== utterance) return;
            chunkStartedAt = nowFn();
            quiet();
            if (mode === 'speaking') return;
            mode = 'speaking';
            if (currentTurn) syncCluster(currentTurn);
            announce(rowFor(currentTurn), 'Reading aloud.');
        };
        utterance.onboundary = function (ev) {
            if (currentUtterance !== utterance) return;
            if (!ev || typeof ev.charIndex !== 'number') return;
            boundarySeen = true;
            var next = spokenOffset + ev.charIndex;
            if (next < 0) next = 0;
            if (next > fullText.length) next = fullText.length;
            resumeCharIndex = next;
        };
        utterance.onend = function () {
            var api = queueApi();
            if (currentUtterance !== utterance || mode !== 'speaking' || !api) return;
            quiet(true);
            var next = currentIndex + 1;
            if (next >= queue.length) {
                api.confirmEngineIdleThen(function () {
                    if (currentUtterance === utterance && mode === 'speaking') finishPlayback();
                });
                return;
            }
            pauseTimer = api.scheduleChunk(chunk.pauseAfterMs || 0, pauseScheduler, function () {
                pauseTimer = null;
                if (currentTurn && currentUtterance === utterance && mode === 'speaking') {
                    speakFrom(next);
                }
            });
        };
        utterance.onerror = function (ev) {
            /* readaloud-7: one engine error no longer ends the read. */
            var api = queueApi();
            if (currentUtterance !== utterance) return;
            if (!api) return;
            quiet(true);
            api.onChunkError(qState(), {
                error: (ev && ev.error) || '',
                mode: mode,
                index: currentIndex,
                total: queue.length
            }, chunkErrorActions(utterance));
        };
        currentUtterance = utterance;
        chunkStartedAt = nowFn();
        /* readaloud-10 D1: the hand-off never starts the silence clock; the watch does. */
        ensureUnwedged({ handoff: true, watch: function () { return currentUtterance === utterance; } });
        speakUtterance(utterance);
        /* localvoice: the PC makes the next part while this one plays (asked second, made second). */
        if (queue[index + 1] && engineApi()) engineApi().prefetch(queue[index + 1].text, utterance.rate);
    }

    function clearCurrent() {
        clearPauseTimer();
        currentTurn = null;
        currentBtn = null;
        currentUtterance = null;
        queue = [];
        currentIndex = 0;
        resumeCharIndex = 0;
        spokenOffset = 0;
        boundarySeen = false;
        chunkStartedAt = 0;
        pausedByHide = false;
        mode = 'idle';
    }

    function stopPlayback() {
        var btn = currentBtn;
        var turn = currentTurn;
        var row = rowFor(turn) || (btn && btn.closest ? btn.closest('.hr-msg-actions') : null);
        if (turn) logTo('record', 'stop', { index: currentIndex });
        logTo('endRead', 'user-stop');
        clearCurrent();
        if (isAvailable() && synth().cancel) synth().cancel();
        if (turn) syncCluster(turn);
        else setButtonPlay(btn);
        /* A deliberate stop is not a failure: no "Still reading" left behind. */
        var api = queueApi();
        if (api) api.clearNotice(row);
        announce(row, 'Stopped reading.');
    }

    function finishPlayback() {
        var api = queueApi();
        var btn = currentBtn;
        var turn = currentTurn;
        var row = rowFor(turn) || (btn && btn.closest ? btn.closest('.hr-msg-actions') : null);
        var total = queue.length;
        var skipped = (api && queueState) ? queueState.skipped.slice() : [];
        logTo('endRead', 'finished', { skipped: skipped.length });
        clearCurrent();
        if (turn) syncCluster(turn);
        else setButtonPlay(btn);
        /* Decision 4: a read that lost a part says so; a clean read does not. */
        var short = api ? api.incompleteMessage(skipped, total) : '';
        if (short) notice(row, short);
        else announce(row, 'Finished reading.');
    }

    function endEarly(text) {
        /* Decision 4: the read gave up mid-reply. That must not look like
         * ending normally, so the row says where it stopped. */
        var btn = currentBtn;
        var turn = currentTurn;
        var row = rowFor(turn) || (btn && btn.closest ? btn.closest('.hr-msg-actions') : null);
        logTo('endRead', 'gave-up');
        clearCurrent();
        if (isAvailable() && synth().cancel) synth().cancel();
        if (turn) syncCluster(turn);
        else setButtonPlay(btn);
        notice(row, text);
    }

    function onPauseClick(turn) {
        if (!turn || currentTurn !== turn || mode !== 'speaking') return;
        logTo('record', 'pause', { index: currentIndex, strategy: pauseStrategy });
        clearPauseTimer();
        recordResumePoint();
        mode = 'paused';
        if (pauseStrategy === 'fallback' && !synth().nativePause) {
            currentUtterance = null;
            if (synth().cancel) synth().cancel();
            syncCluster(turn);
            announce(rowFor(turn), 'Paused.');
            return;
        }
        if (synth().pause) synth().pause();
        syncCluster(turn);
        announce(rowFor(turn), 'Paused.');
    }

    function resumePlayback(turn, btn) {
        if (!turn || currentTurn !== turn || mode !== 'paused') return;
        logTo('record', 'resume', { index: currentIndex, charIndex: resumeCharIndex });
        mode = 'speaking';
        if (btn) currentBtn = btn;
        if (pauseStrategy === 'fallback' && !synth().nativePause) {
            speakFrom(currentIndex, resumeCharIndex);
            syncCluster(turn);
            announce(rowFor(turn), 'Reading aloud.');
            return;
        }
        if (synth().paused && typeof synth().resume === 'function') {
            synth().resume();
        } else if (!synth().speaking) {
            speakFrom(currentIndex, resumeCharIndex);
        }
        syncCluster(turn);
        announce(rowFor(turn), 'Reading aloud.');
    }

    function onStopClick(turn) {
        if (currentTurn === turn) stopPlayback();
    }

    function startQueue(turn, btn) {
        queue = chunksForTurn(turn);
        logTo('beginRead', queue.length);
        if (!queue.length) return;
        /* A new read starts with a clean retry ledger and a clean row. */
        if (qState()) queueState.reset();
        clearNotice(turn);
        beginEngine(turn);
        currentTurn = turn;
        currentBtn = btn;
        mode = 'idle';
        currentIndex = 0;
        resumeCharIndex = 0;
        spokenOffset = 0;
        boundarySeen = false;
        var go = function () { if (currentTurn === turn && !currentUtterance) speakFrom(0); };
        if (queueApi()) queueApi().whenVoicesReady(go); else go();
    }

    function onPlayClick(turn, btn) {
        if (!isAvailable()) return;
        ensureUnwedged();
        if (previewActive) {
            clearPreviewState();
            if (synth().cancel) synth().cancel();
        }
        if (!btn && turn && turn.querySelector) {
            var row = turn.querySelector('.hr-msg-actions');
            btn = row && row.querySelector('[data-action="play"]');
        }
        if (currentTurn === turn && mode === 'paused') {
            resumePlayback(turn, btn);
            return;
        }
        if (currentTurn === turn && mode === 'speaking') {
            if (synth().speaking && currentUtterance) return;
            logTo('endRead', 'stuck-restart');
            var stuck = currentTurn;
            clearCurrent();
            if (synth().cancel) synth().cancel();
            if (stuck) syncCluster(stuck);
        }
        if (currentTurn) {
            var prev = currentTurn;
            logTo('record', 'switch-reply', { index: currentIndex });
            logTo('endRead', 'switch-reply');
            currentUtterance = null;
            clearPauseTimer();
            queue = [];
            currentTurn = null;
            currentBtn = null;
            mode = 'idle';
            if (synth().cancel) synth().cancel();
            clearNotice(prev);
            syncCluster(prev);
        }
        startQueue(turn, btn);
        if (!queue.length) {
            announce(rowFor(turn) || (btn && btn.closest ? btn.closest('.hr-msg-actions') : null),
                'Nothing to read aloud.');
        }
    }

    function register() {
        if (!window.MessageActions || typeof window.MessageActions.registerAction !== 'function') return;
        var available = isAvailable();
        window.MessageActions.registerAction('play', {
            label: 'Play',
            action: 'play',
            icon: 'play',
            kind: 'read',
            roles: ['assistant'],
            disabled: !available,
            disabledTitle: UNAVAILABLE_TITLE,
            handler: onPlayClick
        });
        if (engineApi() && engineApi().watchPlay) engineApi().watchPlay(register, UNAVAILABLE_TITLE);
        window.MessageActions.registerAction('pause', {
            label: 'Pause',
            action: 'pause',
            icon: 'pause',
            kind: 'read',
            roles: ['assistant'],
            handler: onPauseClick
        });
        window.MessageActions.registerAction(STOP_READALOUD, {
            label: 'Stop',
            action: STOP_READALOUD,
            icon: 'stop',
            kind: 'read',
            roles: ['assistant'],
            handler: onStopClick
        });
        var c = controlsApi();
        if (c) c.wrapSurfaces();
    }

    function boot() {
        pauseStrategy = defaultPauseStrategy();
        var c = controlsApi();
        if (c) {
            c.attach({
                playbackState: playbackState,
                rowFor: rowFor,
                onPause: onPauseClick,
                onStop: onStopClick
            });
        }
        register();
        watchSettings();
        if (document.addEventListener) {
            document.addEventListener('visibilitychange', onVisibilityChange);
        }
    }

    window.ReadAloud = {
        isAvailable: isAvailable,
        spokenTextFor: spokenTextFor,
        chunksForTurn: chunksForTurn,
        includeThinking: includeThinking,
        setIncludeThinking: setIncludeThinking,
        mountSettings: mountSettings,
        mountModelSheet: mountModelSheet,
        includeTools: includeTools,
        preview: preview,
        isPreviewing: function () { return !!previewActive; },
        ensureUnwedged: ensureUnwedged,
        isSpeaking: isSpeaking,
        playbackState: playbackState,
        queueIndex: function () { return currentIndex; },
        resumePoint: function () {
            return { chunkIndex: currentIndex, charIndex: resumeCharIndex };
        },
        boot: boot,
        play: onPlayClick,
        pause: onPauseClick,
        stop: stopPlayback,
        setPauseScheduler: setPauseScheduler,
        setPauseStrategy: setPauseStrategy,
        setNow: setNow,
        INCLUDE_KEY: INCLUDE_KEY,
        UNAVAILABLE_TITLE: UNAVAILABLE_TITLE
    };

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', boot);
    } else {
        boot();
    }
})();
