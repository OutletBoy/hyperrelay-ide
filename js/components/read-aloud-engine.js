/*
 * localvoice -- which engine speaks a read: the device voice or the PC voice.
 *
 * The read-aloud player (read-aloud.js) and its queue ask this module for
 * the engine instead of reaching for window.speechSynthesis, so one read is
 * spoken by one engine from its first part to its last. The choice is made
 * when a read (or the "Hear a sample" preview) begins, from
 * window.PcVoice.activeEngine() -- the person's pick in Settings > Speech,
 * or, with no pick, the PC voice once it is set up on this device (plan D1
 * amended). If the PC voice was wanted and cannot read, the device voice
 * reads and the row says why -- on every read that falls back. A part the
 * PC voice failed on hands only THIS read to the device voice: the next
 * read tries the PC voice again (the server restarts its engine on ask).
 *
 * applyDefaults() is the player's old applyUtteranceDefaults (moved here
 * verbatim for the device voice, so read-aloud.js stays under its size
 * limit): rate, pitch, volume and the saved device voice, read at utterance
 * creation (readaloud Decision 7). For the PC voice it adds the PC voice id.
 *
 * With no PcVoice module loaded this is exactly the device voice, as before.
 *
 * Plan: docs/PLANS/ide-phone/2026-09-22-localvoice-a-free-pc-voice-for-desktop-and-phone.md
 */
(function () {
    'use strict';

    var current = 'browser';

    function pc() { return window.PcVoice || null; }

    function deviceSynth() {
        return (window.speechSynthesis && typeof window.speechSynthesis.speak === 'function')
            ? window.speechSynthesis : null;
    }

    function synth() {
        var p = pc();
        if (current === 'pc' && p && !p.isBroken()) return p.synth;
        return deviceSynth() || (p ? p.synth : window.speechSynthesis);
    }

    function deviceAvailable() {
        return !!(deviceSynth() && typeof window.SpeechSynthesisUtterance === 'function');
    }

    function available() {
        var p = pc();
        return deviceAvailable() || !!(p && p.usable() && p.activeEngine() === 'pc');
    }

    /* Decide the engine for a read that is starting. notify(text) paints the
     * row's one-line notice; '' clears it. */
    function begin(notify) {
        var p = pc();
        if (p) {
            p.setNotifier(notify);
            p.clearBroken();
        }
        if (!p || p.activeEngine() !== 'pc') {
            current = 'browser';
            return current;
        }
        var why = p.whyNot();
        if (!why) {
            current = 'pc';
            return current;
        }
        current = 'browser';
        if (typeof notify === 'function' && deviceAvailable()) notify(why);
        return current;
    }

    function utterance(text) {
        if (typeof window.SpeechSynthesisUtterance === 'function') return new window.SpeechSynthesisUtterance(text);
        return { text: text == null ? '' : String(text), rate: 1, pitch: 1, volume: 1, lang: '', voice: null,
            onstart: null, onend: null, onerror: null, onboundary: null };
    }

    function applyDeviceVoice(utterance) {
        var resolved = null;
        var s = (window.ReadAloudSettings && typeof window.ReadAloudSettings.get === 'function')
            ? window.ReadAloudSettings.get()
            : { voiceURI: '' };
        if (window.ReadAloudSettings && typeof window.ReadAloudSettings.resolveVoice === 'function') {
            resolved = window.ReadAloudSettings.resolveVoice(s.voiceURI, s.voiceName);
        } else if (window.ReadAloudSettings) {
            var voice = null;
            if (s.voiceURI && typeof window.ReadAloudSettings.findVoice === 'function') {
                voice = window.ReadAloudSettings.findVoice(s.voiceURI);
            }
            if (!voice && typeof window.ReadAloudSettings.defaultVoice === 'function') {
                voice = window.ReadAloudSettings.defaultVoice();
            }
            resolved = { voice: voice || null, source: voice ? 'saved' : 'none' };
        } else {
            resolved = { voice: null, source: 'none' };
        }
        /* Decision 2 / C1: lang follows the voice; document lang only when none resolves. */
        if (resolved.voice) {
            utterance.voice = resolved.voice;
            utterance.lang = resolved.voice.lang || '';
        } else {
            utterance.voice = null;
            utterance.lang = (document.documentElement && document.documentElement.lang) || 'en';
        }
        utterance._voiceSource = resolved.source;
        return resolved;
    }

    function applyDefaults(utterance) {
        /* Decision 7: read rate/pitch/volume/voice at utterance creation, never cache at mount. */
        var s = (window.ReadAloudSettings && typeof window.ReadAloudSettings.get === 'function')
            ? window.ReadAloudSettings.get()
            : { rate: 1, pitch: 1, volume: 1, voiceURI: '' };
        utterance.rate = s.rate;
        utterance.pitch = s.pitch;
        utterance.volume = s.volume;
        var p = pc();
        if (current === 'pc' && p) utterance.pcVoice = p.voiceId();
        var resolved = applyDeviceVoice(utterance);
        if (window.ReadAloudSettings && typeof window.ReadAloudSettings.recordLastUtterance === 'function') {
            window.ReadAloudSettings.recordLastUtterance({
                rate: utterance.rate,
                pitch: utterance.pitch,
                voice: resolved.voice,
                lang: utterance.lang
            });
        }
    }

    function prefetch(text, rate) {
        var p = pc();
        if (current === 'pc' && p && !p.isBroken()) p.prefetch(text, rate);
    }

    /* A device with no built-in speech can still read with the PC voice, which
     * is only known once the status arrives. When whether anything can speak
     * changes, re-register Play and turn the rows already on screen on or off. */
    var watchingPlay = false;
    function watchPlay(register, offTitle) {
        var p = pc();
        if (!p || watchingPlay) return;
        watchingPlay = true;
        var was = available();
        p.onChange(function () {
            var now = available();
            if (now === was) return;
            was = now;
            register();
            var buttons = (document && document.querySelectorAll)
                ? document.querySelectorAll('.hr-msg-action[data-action="play"]') : [];
            for (var i = 0; i < buttons.length; i++) {
                var b = buttons[i];
                b.disabled = !now;
                if (now) b.removeAttribute('disabled'); else b.setAttribute('disabled', 'true');
                b.setAttribute('title', now ? (b.getAttribute('aria-label') || 'Play') : offTitle);
            }
        });
    }

    window.ReadAloudEngine = {
        watchPlay: watchPlay,
        synth: synth,
        begin: begin,
        current: function () { return current; },
        available: available,
        deviceAvailable: deviceAvailable,
        utterance: utterance,
        applyDefaults: applyDefaults,
        applyDeviceVoice: applyDeviceVoice,
        prefetch: prefetch
    };
})();
