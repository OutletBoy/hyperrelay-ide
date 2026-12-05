/*
 * readaloud-7 -- the chunk queue's survival layer.
 *
 * A chat read is a queue of chunks, each spoken as its own utterance. The
 * engine is unreliable: it raises errors mid-queue, it drops a speak() issued
 * in the same turn as an end event, and its events lie about whether it is
 * still speaking. Everything that decides what the read does NEXT after the
 * engine misbehaves lives here; js/components/read-aloud.js owns the DOM, the
 * settings and the utterances themselves.
 *
 * Measured before this module existed (plan Finding 1): one error on chunk 2
 * of 6 ended every read -- network / synthesis-failed / audio-busy tore the
 * queue down, interrupted / canceled stalled with the button still showing
 * "speaking" over a silent engine.
 *
 * Decision 1: an engine error is a recoverable event. The engine's own
 *   speaking/pending flags are truth; an event alone never decides the UI.
 * Decision 2: a failing chunk is retried MAX_RETRIES times, then skipped.
 * Decision 3: no path may leave the UI speaking while the engine is idle.
 * Decision 4: a read that ends early says so, in the row, in plain words.
 * Decision 5 (NOT in scope, see CONFIRM_IDLE_BETWEEN_CHUNKS): confirming real
 *   engine idle between EVERY pair of chunks waits for a device log.
 *
 * readaloud-10 (from the first device log): the wedge guard's silence clock
 *   measures ENGINE silence, not time since a hand-off -- the hand-off check
 *   never starts it, start and end events clear it, and watchPart polls it
 *   while a part is in flight. whenVoicesReady holds the first read after a
 *   page load until the voice list exists, so the first words carry the
 *   saved voice.
 *
 * Plan: docs/PLANS/done/ide-phone/2026-09-19-readaloud-7-the-read-cannot-survive-a-single-engine-error.md
 * Plan: docs/PLANS/done/ide-phone/2026-09-22-readaloud-10-the-wedge-guard-kills-every-read-at-part-three.md
 */
(function () {
    'use strict';

    /* Decision 2: two retries on the failing chunk, then move past it. */
    var MAX_RETRIES = 2;

    /* Decision 5's one-line switch. Flipping this to true makes every chunk
     * boundary wait for genuine engine idle instead of a next-tick hand-off.
     * It stays OFF until the device log in the plan's Finding 3 exists. */
    var CONFIRM_IDLE_BETWEEN_CHUNKS = false;

    var IDLE_POLL_MS = 50;
    var IDLE_POLL_TRIES = 40;
    var WEDGE_GRACE_MS = 500;
    var WATCH_MS = 250;
    var VOICE_WAIT_MS = 1000;
    var VOICE_POLL_MS = 100;
    var CHARS_PER_SEC = 15;

    var voicesSettled = false;

    var NOTICE_CLASS = 'hr-readaloud-notice';
    var ROW_NOTICE_CLASS = 'hr-readaloud-has-notice';

    function logRecord(kind, data) {
        /* readaloud-9: the device log sees every decision; it can never change one. */
        try {
            var log = window.ReadAloudLog;
            if (log && typeof log.record === 'function') log.record(kind, data);
        } catch (_err) { /* observe only */ }
    }

    function logDecision(action, reason, ctx) {
        ctx = ctx || {};
        logRecord('decision', { action: action, reason: reason, index: ctx.index, error: ctx.error });
    }

    function engine() {
        /* localvoice: the engine of this read -- the device voice or the PC
         * voice (js/components/read-aloud-engine.js); both have this shape. */
        var chooser = window.ReadAloudEngine;
        var s = chooser ? chooser.synth() : window.speechSynthesis;
        return (s && typeof s.speak === 'function') ? s : null;
    }

    function engineBusy() {
        var s = engine();
        if (!s) return false;
        return !!(s.speaking || s.pending);
    }

    function keepsPlace(error) {
        /* The two names the engine raises when something else took the audio.
         * They no longer decide anything on their own -- the engine flags do --
         * but the distinction is still worth naming. */
        if (!error) return true;
        return error === 'interrupted' || error === 'canceled';
    }

    function laterTick(fn) {
        /* Chromium drops a speak() issued in the same turn as the event that
         * asked for it. Returns false when there is no scheduler at all, so
         * the caller can decide whether a same-turn fallback is better than
         * nothing. */
        if (typeof fn !== 'function') return true;
        if (typeof setTimeout !== 'function') return false;
        setTimeout(fn, 0);
        return true;
    }

    function confirmEngineIdleThen(fn, onStillBusy) {
        /* End events are hints; speaking/pending are truth. If the engine is
         * still going, wait; if it stays busy past the budget, do not flip the
         * UI to Idle -- the button must match the audio. A caller that must
         * not stall forever passes onStillBusy for the budget-spent case. */
        if (typeof fn !== 'function') return;
        function tick(left) {
            if (!engine()) { fn(); return; }
            if (engineBusy()) {
                if (left <= 0) {
                    if (typeof onStillBusy === 'function') onStillBusy();
                    return;
                }
                if (typeof setTimeout === 'function') {
                    setTimeout(function () { tick(left - 1); }, IDLE_POLL_MS);
                }
                return;
            }
            fn();
        }
        tick(IDLE_POLL_TRIES);
    }

    function scheduleChunk(pauseMs, schedule, fn) {
        /* The hand-off between two chunks. Never same-turn as the event. */
        function go() {
            if (CONFIRM_IDLE_BETWEEN_CHUNKS) {
                confirmEngineIdleThen(fn);
                return;
            }
            fn();
        }
        if (pauseMs > 0 && typeof schedule === 'function') return schedule(pauseMs, go);
        if (!laterTick(go)) go();
        return null;
    }

    function speak(utterance, stillOurs) {
        /* Speak now, then re-issue on the next macrotask if this utterance is
         * still ours and the engine never started it. */
        var s = engine();
        if (!s || !utterance) return;
        s.speak(utterance);
        laterTick(function () {
            var live = engine();
            if (!live) return;
            if (typeof stillOurs === 'function' && !stillOurs()) return;
            if (live.speaking || live.pending) return;
            logDecision('respeak', 'the engine never started the utterance', null);
            live.speak(utterance);
        });
    }

    /* ---- the retry ledger ------------------------------------------------ */

    function createState() {
        return {
            attempts: {},
            skipped: [],
            mismatchSince: 0,
            stopWatch: null,
            reset: function () {
                this.attempts = {};
                this.skipped = [];
                this.mismatchSince = 0;
                if (typeof this.stopWatch === 'function') this.stopWatch();
            },
            attemptsFor: function (index) {
                return this.attempts[index] || 0;
            },
            note: function (index) {
                this.attempts[index] = (this.attempts[index] || 0) + 1;
                return this.attempts[index];
            },
            noteSkipped: function (index) {
                this.skipped.push(index);
                return this.skipped.slice();
            }
        };
    }

    /* ---- the messages the user actually reads ---------------------------- */

    function partLabel(index, total) {
        return 'part ' + (index + 1) + ' of ' + total;
    }

    function skippedMessage(index, total) {
        return 'Skipped ' + partLabel(index, total) + ' -- it would not play. Still reading.';
    }

    function stoppedEarlyMessage(index, total) {
        return 'Reading stopped early: ' + partLabel(index, total) + ' would not play.';
    }

    function incompleteMessage(skipped, total) {
        if (!skipped || !skipped.length) return '';
        if (skipped.length === 1) {
            return 'Finished reading, but ' + partLabel(skipped[0], total) + ' would not play.';
        }
        return 'Finished reading, but ' + skipped.length + ' of the ' + total
            + ' parts would not play.';
    }

    /* ---- the row's own voice --------------------------------------------- */

    function announce(row, text) {
        if (!row || !text) return;
        var region = row.querySelector && row.querySelector('.hr-msg-actions-announce');
        if (!region && window.document && document.createElement) {
            region = document.createElement('span');
            region.className = 'hr-msg-actions-announce';
            region.setAttribute('aria-live', 'polite');
            region.setAttribute('aria-atomic', 'true');
            row.appendChild(region);
        }
        if (!region) return;
        region.textContent = '';
        region.textContent = text;
    }

    function showNotice(row, text) {
        /* Decision 4: ending mid-reply must not look like ending normally, so
         * the message is visible in the row, not only in the live region. */
        if (!row || !text) return null;
        var el = row.querySelector && row.querySelector('.' + NOTICE_CLASS);
        if (!el && window.document && document.createElement) {
            el = document.createElement('span');
            el.className = NOTICE_CLASS;
            el.setAttribute('role', 'status');
            row.appendChild(el);
        }
        if (!el) return null;
        el.textContent = text;
        if (row.classList && row.classList.add) row.classList.add(ROW_NOTICE_CLASS);
        announce(row, text);
        return el;
    }

    function clearNotice(row) {
        if (!row || !row.querySelector) return;
        var el = row.querySelector('.' + NOTICE_CLASS);
        if (el && el.remove) el.remove();
        if (row.classList && row.classList.remove) row.classList.remove(ROW_NOTICE_CLASS);
    }

    /* ---- where the read had got to --------------------------------------- */

    function estimateResumeChar(ctx) {
        ctx = ctx || {};
        var fullLen = ctx.fullLen || 0;
        var offset = ctx.spokenOffset || 0;
        var localLen = (ctx.localLen == null) ? Math.max(0, fullLen - offset) : ctx.localLen;
        var elapsed = Math.max(0, ctx.elapsedMs || 0);
        var rate = ctx.rate || 1;
        var estimated = Math.floor((elapsed / 1000) * CHARS_PER_SEC * rate);
        if (estimated > localLen) estimated = localLen;
        var at = offset + estimated;
        if (at > fullLen) at = fullLen;
        return at;
    }

    /* ---- the state machine ----------------------------------------------- */

    function onChunkError(state, ctx, actions) {
        /* Returns the action taken, for the caller's logs and for tests.
         * ctx: { error, mode, index, total }
         * actions: { live, retry, advance, skipped, giveUp } */
        if (!state || !actions || typeof actions.live !== 'function') return 'ignore';

        /* The user paused or stopped: the read stays where the user put it.
         * This is the one arm that keeps decision 1 from resurrecting a read
         * nobody asked for. */
        if (ctx.mode !== 'speaking') {
            logDecision('ignore', 'the player is ' + ctx.mode, ctx);
            return 'ignore';
        }

        /* Decision 1 + 3: the event is not the truth. If the engine is still
         * going, wait for it to be genuinely idle, then decide. If it never
         * goes idle within the budget, decide anyway: a read that waits
         * forever is the stall Finding 1 measured, wearing a different hat. */
        if (engineBusy()) {
            var decideLater = function () {
                if (actions.live()) decideAfterError(state, ctx, actions);
                else logDecision('drop', 'the read ended while waiting for the engine', ctx);
            };
            var budgetSpent = function () {
                logDecision('wait-expired', 'the engine stayed busy past the wait', ctx);
                decideLater();
            };
            logDecision('wait', 'the engine is still busy after the error', ctx);
            confirmEngineIdleThen(decideLater, budgetSpent);
            return 'wait';
        }
        return decideAfterError(state, ctx, actions);
    }

    function decideAfterError(state, ctx, actions) {
        /* Retry the chunk, skip past it, or give up -- engine already idle. */
        var attempt = state.note(ctx.index);
        if (attempt <= MAX_RETRIES) {
            /* Decision 2: same chunk, same place, later tick. */
            logDecision('retry', 'attempt ' + attempt + ' of ' + MAX_RETRIES, ctx);
            var again = function () { if (actions.live()) actions.retry(attempt); };
            if (!laterTick(again)) again();
            return 'retry';
        }

        if (ctx.index + 1 < ctx.total) {
            logDecision('advance', 'the part failed ' + attempt + ' times; skipped', ctx);
            state.noteSkipped(ctx.index);
            if (typeof actions.skipped === 'function') {
                actions.skipped(skippedMessage(ctx.index, ctx.total), ctx.index);
            }
            var next = ctx.index + 1;
            var onwards = function () { if (actions.live()) actions.advance(next); };
            if (!laterTick(onwards)) onwards();
            return 'advance';
        }

        /* Decision 4: nothing left to fall forward to. Say so. */
        logDecision('giveup', 'the last part failed ' + attempt + ' times', ctx);
        if (typeof actions.giveUp === 'function') {
            actions.giveUp(stoppedEarlyMessage(ctx.index, ctx.total), ctx.index);
        }
        return 'giveup';
    }

    /* ---- engine/module mismatch (decision 3, the standing guard) ---------- */

    function ensureUnwedged(state, probe, reset, opts) {
        /* Decision 6 (readaloud-5) restated against engine truth: the engine
         * speaking with nothing of ours in flight, or us claiming to speak over
         * a silent engine for longer than the grace window, is a wedge.
         * opts.handoff (readaloud-10 D1): the call made just before a part is
         * spoken. The engine is silent there BY DESIGN -- the last part ended,
         * the next is not queued yet -- so it clears the silence clock and
         * never starts it. Starting it there is what killed every phone read
         * at part three: the stamp survived the whole next part. opts.watch
         * (the part's is-it-still-ours test) arms watchPart for the part. */
        if (!state || !probe || typeof reset !== 'function') return false;
        var acted = false;
        if (probe.engineSpeaking() && !probe.hasUtterance()) {
            logDecision('wedge-reset', 'the engine was speaking with nothing of ours in flight', null);
            reset();
            state.mismatchSince = 0;
            acted = true;
        }
        if (opts && opts.handoff) {
            state.mismatchSince = 0;
            if (typeof opts.watch === 'function') watchPart(state, probe, reset, opts.watch);
            return acted;
        }
        if (probe.moduleSpeaking() && !probe.engineSpeaking()) {
            if (!state.mismatchSince) state.mismatchSince = probe.now();
            if (probe.now() - state.mismatchSince > WEDGE_GRACE_MS) {
                logDecision('wedge-reset', 'the player claimed to speak over a silent engine for '
                    + (probe.now() - state.mismatchSince) + ' ms', null);
                reset();
                state.mismatchSince = 0;
                acted = true;
            }
        } else {
            state.mismatchSince = 0;
        }
        return acted;
    }

    function quiet(state, stopWatch) {
        /* readaloud-10 D1: an engine start or end event is proof the engine is
         * not wedged; the silence clock starts over. stopWatch also ends the
         * part's watch (the part is over). */
        if (!state) return;
        state.mismatchSince = 0;
        if (stopWatch && typeof state.stopWatch === 'function') state.stopWatch();
    }

    function watchPart(state, probe, reset, isLive) {
        /* readaloud-10 D1: the check that runs AFTER the hand-off. While the
         * part is in flight it looks every WATCH_MS; a player speaking over an
         * engine that stays silent past the grace -- a start that never came,
         * or an engine that stopped with no end event -- is a real wedge. */
        if (!state || typeof setTimeout !== 'function') return;
        quiet(state, true);
        var token = null;
        var stopped = false;
        var mine = function () {
            stopped = true;
            if (token != null && typeof clearTimeout === 'function') {
                try { clearTimeout(token); } catch (_err) { /* test scheduler ids */ }
            }
            token = null;
            if (state.stopWatch === mine) state.stopWatch = null;
        };
        state.stopWatch = mine;
        function tick() {
            token = null;
            if (stopped) return;
            if (typeof isLive === 'function' && !isLive()) { mine(); return; }
            if (ensureUnwedged(state, probe, reset)) { mine(); return; }
            if (!stopped) token = setTimeout(tick, WATCH_MS);
        }
        token = setTimeout(tick, WATCH_MS);
    }

    function whenVoicesReady(done) {
        /* readaloud-10 D3: the phone's first speak after a load went out with
         * voice="" because the voice list was still empty, so the first words
         * of the first read were in the engine's default voice. Wait for the
         * list -- its voiceschanged event, or a poll for engines that never
         * raise it -- for at most VOICE_WAIT_MS; if it never comes, speak
         * anyway with the language set, and say so in the device log. Only
         * the first read after a load ever waits. */
        if (typeof done !== 'function') return;
        var s = engine();
        /* localvoice: the PC voice has its own voices; there is no list to wait for. */
        if (s && s.ownVoices) { done(); return; }
        if (voicesSettled) { done(); return; }
        voicesSettled = true;
        function have() {
            try { return !!(s && typeof s.getVoices === 'function' && (s.getVoices() || []).length); }
            catch (_err) { return false; }
        }
        if (!s || have() || typeof setTimeout !== 'function') { done(); return; }
        var finished = false;
        var waited = 0;
        var token = null;
        function finish(resolved) {
            if (finished) return;
            finished = true;
            if (token != null && typeof clearTimeout === 'function') {
                try { clearTimeout(token); } catch (_err) { /* test scheduler ids */ }
            }
            if (typeof s.removeEventListener === 'function') s.removeEventListener('voiceschanged', onChange);
            if (!resolved) {
                logRecord('voice-unresolved', { waitedMs: waited,
                    reason: 'the voice list never arrived; speaking with the page language' });
            }
            done();
        }
        function onChange() { if (have()) finish(true); }
        function poll() {
            token = null;
            if (have()) { finish(true); return; }
            waited += VOICE_POLL_MS;
            if (waited >= VOICE_WAIT_MS) { finish(false); return; }
            token = setTimeout(poll, VOICE_POLL_MS);
        }
        if (typeof s.addEventListener === 'function') s.addEventListener('voiceschanged', onChange);
        token = setTimeout(poll, VOICE_POLL_MS);
    }

    window.ReadAloudQueue = {
        MAX_RETRIES: MAX_RETRIES,
        CONFIRM_IDLE_BETWEEN_CHUNKS: CONFIRM_IDLE_BETWEEN_CHUNKS,
        WEDGE_GRACE_MS: WEDGE_GRACE_MS,
        WATCH_MS: WATCH_MS,
        VOICE_WAIT_MS: VOICE_WAIT_MS,
        NOTICE_CLASS: NOTICE_CLASS,
        ROW_NOTICE_CLASS: ROW_NOTICE_CLASS,
        engineBusy: engineBusy,
        keepsPlace: keepsPlace,
        laterTick: laterTick,
        confirmEngineIdleThen: confirmEngineIdleThen,
        scheduleChunk: scheduleChunk,
        speak: speak,
        createState: createState,
        onChunkError: onChunkError,
        ensureUnwedged: ensureUnwedged,
        quiet: quiet,
        watchPart: watchPart,
        whenVoicesReady: whenVoicesReady,
        estimateResumeChar: estimateResumeChar,
        announce: announce,
        showNotice: showNotice,
        clearNotice: clearNotice,
        partLabel: partLabel,
        skippedMessage: skippedMessage,
        stoppedEarlyMessage: stoppedEarlyMessage,
        incompleteMessage: incompleteMessage
    };
})();
