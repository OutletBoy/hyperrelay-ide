/*
 * localvoice -- the PC voice, as the read-aloud player sees it.
 *
 * A free voice (Kokoro-82M) made on this PC by HyperRelay's server and
 * played here as audio, so it sounds the same on the desktop and the phone
 * (plan D3). This module owns:
 *   - the status the server reports (GET /api/localvoice) and the voice list;
 *   - which voice reads (D1 amended): the person's pick in Settings > Speech
 *     always wins; with no pick, the PC voice once every setup step is done
 *     on THIS device, and the device's own voice until then;
 *   - `synth`, a player with the same shape as window.speechSynthesis
 *     (speak / cancel / pause / resume, speaking / pending / paused), so the
 *     read-aloud queue drives it exactly as it drives the device voice;
 *   - the setup guide's "Play a test sentence".
 *
 * Audio is asked for one reply part at a time and the next part is made
 * while this one plays (D8); it lives in memory and is dropped after it
 * plays. If the PC voice fails, that part is read by the device voice and
 * the row says why (D1); the rest of that read stays on the device voice, and
 * the next read tries the PC voice again. A long part is asked for in pieces
 * of at most PIECE_MAX (R1 of the 2026-09-30 review), so no ask waits long.
 *
 * Plan: docs/PLANS/ide-phone/2026-09-22-localvoice-a-free-pc-voice-for-desktop-and-phone.md
 */
(function () {
    'use strict';

    var STATUS_URL = '/api/localvoice';
    var FETCH_TIMEOUT_MS = 150000;   // above the server's own 120 s per sentence
    var SLOW_START_MS = 900;
    var TEST_SENTENCE = 'This is the PC voice. It sounds the same on your phone.';
    var DEFAULT_VOICE = 'af_heart';

    var status = null;
    var voiceList = [];
    var listeners = [];
    var broken = '';

    function emit() {
        listeners.slice().forEach(function (fn) { try { fn(); } catch (_e) { /* one bad listener */ } });
    }

    function onChange(fn) {
        listeners.push(fn);
        return function () {
            var i = listeners.indexOf(fn);
            if (i !== -1) listeners.splice(i, 1);
        };
    }

    function getJson(url) {
        return window.fetch(url, { cache: 'no-store', credentials: 'same-origin' }).then(function (res) {
            if (!res || !res.ok) throw new Error('status ' + (res && res.status));
            return res.json();
        });
    }

    function refresh() {
        if (typeof window.fetch !== 'function') return Promise.resolve(null);
        return getJson(STATUS_URL).then(function (body) {
            status = body || null;
            if (!status || !status.model_downloaded) return [];
            return getJson(STATUS_URL + '/voices').then(function (v) { return (v && v.voices) || []; },
                function () { return []; });
        }).then(function (list) {
            voiceList = Array.isArray(list) ? list : [];
            emit();
            return status;
        }, function () {
            status = null;
            voiceList = [];
            emit();
            return null;
        });
    }

    function settings() {
        return (window.ReadAloudSettings && typeof window.ReadAloudSettings.get === 'function')
            ? window.ReadAloudSettings.get() : {};
    }

    function langPrefix(tag) { return String(tag || '').split(/[-_]/)[0].toLowerCase(); }

    function pageVoices() {
        var page = langPrefix((document.documentElement && document.documentElement.lang) || 'en');
        var matching = voiceList.filter(function (v) { return langPrefix(v.lang) === page; });
        return matching.length ? matching : voiceList.slice();
    }

    function voiceId() {
        var saved = settings().pcVoice;
        if (saved && voiceList.some(function (v) { return v.id === saved; })) return saved;
        if (voiceList.some(function (v) { return v.id === DEFAULT_VOICE; })) return DEFAULT_VOICE;
        var page = pageVoices();
        return page.length ? page[0].id : '';
    }

    function usable() {
        return !!(status && status.engine_found && status.model_downloaded && voiceId());
    }

    /* 'pc' or 'browser'. The pick wins; with none, the PC voice once it is
     * fully set up on this device. */
    function activeEngine() {
        var pick = settings().engine;
        if (pick === 'pc' || pick === 'browser') return pick;
        return (status && status.ready_here && usable()) ? 'pc' : 'browser';
    }

    /* Why the PC voice cannot read right now, in words for the row; '' when it can. */
    function whyNot() {
        if (broken) return broken;
        if (!usable()) {
            return 'The PC voice is not set up yet, so this device\'s voice is reading. '
                + 'Set it up in Settings > Speech.';
        }
        return '';
    }

    function voiceLabel(v) {
        return v.name + ' -- ' + v.language + (v.gender ? ', ' + v.gender : '');
    }

    /* The voice list's own heading (D3): PC voices first, then the device's. */
    function paintGroups(select) {
        if (!usable()) return null;
        var pcGroup = document.createElement('optgroup');
        pcGroup.setAttribute('label', 'PC voices');
        var chosen = activeEngine() === 'pc' ? voiceId() : '';
        pageVoices().forEach(function (v) {
            var opt = document.createElement('option');
            opt.value = 'pc:' + v.id;
            opt.textContent = voiceLabel(v);
            if (v.id === chosen) opt.selected = true;
            pcGroup.appendChild(opt);
        });
        select.appendChild(pcGroup);
        var deviceGroup = document.createElement('optgroup');
        deviceGroup.setAttribute('label', 'This device\'s voices');
        select.appendChild(deviceGroup);
        return { device: deviceGroup, pcChosen: !!chosen };
    }

    /* ---- asking the server for a part ------------------------------------ */

    function fetchAudio(text, voice, speed) {
        var ctl = typeof AbortController === 'function' ? new AbortController() : null;
        var timer = ctl && typeof setTimeout === 'function'
            ? setTimeout(function () { ctl.abort(); }, FETCH_TIMEOUT_MS) : null;
        var init = {
            method: 'POST',
            credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ text: text, voice: voice, speed: speed })
        };
        if (ctl) init.signal = ctl.signal;
        return window.fetch(STATUS_URL + '/speak', init).then(function (res) {
            if (timer != null) clearTimeout(timer);
            if (res.ok) return res.blob();
            return Promise.resolve(res.json ? res.json() : {}).then(function (body) {
                throw new Error((body && body.error) || 'The PC voice did not answer.');
            }, function () { throw new Error('The PC voice did not answer.'); });
        }, function (err) {
            if (timer != null) clearTimeout(timer);
            throw new Error(err && err.name === 'AbortError'
                ? 'The PC voice took too long to answer.'
                : 'Could not reach HyperRelay for the PC voice.');
        });
    }

    /* ---- pieces: a reply part may be any length (a list with no full stops,
     * a Japanese paragraph); the PC is asked for at most PIECE_MAX at a time,
     * so no ask comes near the server's 120 s limit and the first sound comes
     * quickly. One CJK character counts as 3: it is about that much speech. */
    var PIECE_MAX = 240;
    var WIDE = /[぀-ヿ㐀-鿿가-힯＀-￯]/;
    var CUTS = [/[.!?](?=\s)|[。！？]/g, /[,;:](?=\s)|[，、；：]/g, /\s/g];

    function lastCut(head, re) {
        var at = -1, m;
        re.lastIndex = 0;
        while ((m = re.exec(head)) !== null) at = m.index + m[0].length;
        return at;
    }

    function cutPoint(t) {
        var w = 0, limit = 0;
        while (limit < t.length) {
            w += WIDE.test(t.charAt(limit)) ? 3 : 1;
            if (w > PIECE_MAX) break;
            limit++;
        }
        if (limit >= t.length) return t.length;
        var code = t.charCodeAt(limit - 1);
        if (code >= 0xd800 && code <= 0xdbff) limit--;   // never split a surrogate pair
        var head = t.slice(0, limit);
        for (var i = 0; i < CUTS.length; i++) {
            var at = lastCut(head, CUTS[i]);
            if (at >= limit / 3) return at;   // a clean cut that is not a tiny piece
        }
        return Math.max(1, limit);
    }

    /* [{text, start}] -- start is the piece's place in `text`, so a device-voice
     * stand-in can carry on from exactly where the PC voice stopped. */
    function pieces(text) {
        var t = String(text == null ? '' : text);
        var out = [];
        var at = 0;
        while (at < t.length) {
            while (at < t.length && /\s/.test(t.charAt(at))) at++;
            if (at >= t.length) break;
            var cut = cutPoint(t.slice(at));
            var piece = t.slice(at, at + cut).trim();
            if (piece) out.push({ text: piece, start: at });
            at += cut;
        }
        return out.length ? out : [{ text: t, start: 0 }];
    }

    var made = {};          // key -> promise of a blob; this part's next piece and the next part's first
    var madeOrder = [];

    function keyFor(text, voice, speed) { return voice + '|' + speed + '|' + text; }

    function audioFor(text, voice, speed) {
        var key = keyFor(text, voice, speed);
        var p = made[key];
        if (p) {
            delete made[key];
            madeOrder = madeOrder.filter(function (k) { return k !== key; });
            return p;
        }
        return fetchAudio(text, voice, speed);
    }

    function makeAhead(text, voice, speed) {
        var key = keyFor(text, voice, speed);
        if (made[key]) return;
        var p = fetchAudio(text, voice, speed);
        p.then(null, function () { /* reported when the piece is spoken */ });
        made[key] = p;
        madeOrder.push(key);
        while (madeOrder.length > 3) delete made[madeOrder.shift()];
    }

    /* The read-aloud queue asks for the next part while this one plays: make its first piece. */
    function prefetch(text, speed) {
        if (!text || broken || !usable()) return;
        makeAhead(pieces(text)[0].text, voiceId(), speed || 1);
    }

    function dropMade() { made = {}; madeOrder = []; }

    /* ---- the player: the speechSynthesis shape over one audio element ----- */

    var player = null;
    var notifier = null;

    function audioEl() {
        if (!player && typeof window.Audio === 'function') {
            player = new window.Audio();
            player.addEventListener('ended', function () { synth._ended(); });
            player.addEventListener('error', function () {
                if (synth._u && synth._ready) synth._failed('The PC voice\'s audio would not play.');
            });
        }
        return player;
    }

    function releaseAudio() {
        var a = player;
        if (!a) return;
        try { a.pause(); } catch (_e) { /* */ }
        var src = a.src;
        a.removeAttribute('src');
        if (src && window.URL && typeof window.URL.revokeObjectURL === 'function') window.URL.revokeObjectURL(src);
    }

    /* The PC voice already read this part up to `from`: the device voice reads
     * only the rest, and its word places still count from the part's start. */
    function carryOnFrom(u, from) {
        var own = u.onboundary;
        u.text = String(u.text).slice(from);
        if (typeof own !== 'function') return;
        u.onboundary = function (ev) {
            own({ name: ev && ev.name, charLength: ev && ev.charLength,
                charIndex: (ev && typeof ev.charIndex === 'number') ? ev.charIndex + from : ev && ev.charIndex });
        };
    }

    function deviceSpeak(u) {
        var s = window.speechSynthesis;
        if (!s || typeof s.speak !== 'function') return false;
        if (window.ReadAloudEngine && typeof window.ReadAloudEngine.applyDeviceVoice === 'function') {
            window.ReadAloudEngine.applyDeviceVoice(u);
        }
        s.speak(u);
        return true;
    }

    var synth = {
        speaking: false,
        pending: false,
        paused: false,
        nativePause: true,
        ownVoices: true,
        _u: null,
        _token: 0,
        _ready: false,
        _slow: null,
        getVoices: function () { return []; },
        _pieces: [],
        _piece: 0,
        speak: function (u) {
            releaseAudio();
            synth._u = u;
            synth._pieces = pieces(u.text);
            synth._piece = 0;
            /* Working on it counts as speaking: making a part can take seconds
             * on a busy PC, and the read must not look wedged meanwhile. */
            synth.speaking = true;
            synth.pending = false;
            synth.paused = false;
            if (typeof u.onstart === 'function') u.onstart({});
            synth._play();
        },
        /* Ask for (or take the made-ahead) audio of the current piece and play it. */
        _play: function () {
            var u = synth._u;
            var token = ++synth._token;
            var voice = u.pcVoice || voiceId();
            var speed = u.rate || 1;
            var next = synth._pieces[synth._piece + 1];
            synth._ready = false;
            if (synth._slow != null) clearTimeout(synth._slow);
            if (typeof setTimeout === 'function' && notifier) {
                synth._slow = setTimeout(function () {
                    if (token === synth._token && !synth._ready) notifier('Getting the PC voice ready...');
                }, SLOW_START_MS);
            }
            var asked = audioFor(synth._pieces[synth._piece].text, voice, speed);
            /* Asked second, made second: the next piece is ready when this one ends. */
            if (next) makeAhead(next.text, voice, speed);
            asked.then(function (blob) {
                if (token !== synth._token) return;
                var a = audioEl();
                if (!a || !window.URL || typeof window.URL.createObjectURL !== 'function') {
                    throw new Error('This browser cannot play the PC voice.');
                }
                a.src = window.URL.createObjectURL(blob);
                a.volume = u.volume == null ? 1 : u.volume;
                synth._ready = true;
                if (synth._slow != null) clearTimeout(synth._slow);
                if (notifier) notifier('');
                if (synth.paused) return null;
                return a.play();
            }).then(null, function (err) {
                if (token !== synth._token) return;
                var msg = err && err.name === 'NotAllowedError'
                    ? 'This browser blocked the PC voice until you tap Play.'
                    : ((err && err.message) || 'The PC voice did not answer.');
                synth._failed(msg);
            });
        },
        _ended: function () {
            var u = synth._u;
            if (!u || !synth._ready) return;
            releaseAudio();
            if (synth._piece + 1 < synth._pieces.length) {
                synth._piece++;
                synth._play();
                return;
            }
            synth._token++;
            synth.speaking = false;
            synth._u = null;
            if (typeof u.onend === 'function') u.onend({});
        },
        /* This read carries on in the device voice from the piece that failed;
         * the next read tries the PC voice again (engine.begin clears it). */
        _failed: function (message) {
            var u = synth._u;
            var from = u && synth._pieces[synth._piece] ? synth._pieces[synth._piece].start : 0;
            synth._token++;
            if (synth._slow != null) clearTimeout(synth._slow);
            releaseAudio();
            dropMade();
            synth.speaking = false;
            synth._u = null;
            broken = message + ' This device\'s voice is reading instead.';
            if (notifier) notifier(broken);
            emit();
            if (!u) return;
            if (from > 0) carryOnFrom(u, from);
            if (!deviceSpeak(u) && typeof u.onerror === 'function') u.onerror({ error: 'pc-voice-failed' });
        },
        cancel: function () {
            var u = synth._u;
            synth._token++;
            if (synth._slow != null) clearTimeout(synth._slow);
            releaseAudio();
            dropMade();
            synth.speaking = false;
            synth.pending = false;
            synth.paused = false;
            synth._u = null;
            if (u && typeof u.onerror === 'function') u.onerror({ error: 'canceled' });
        },
        pause: function () {
            if (!synth._u) return;
            synth.paused = true;
            if (player && synth._ready) player.pause();
        },
        resume: function () {
            if (!synth.paused) return;
            synth.paused = false;
            if (player && synth._ready) {
                Promise.resolve(player.play()).then(null, function () {
                    synth._failed('The PC voice would not carry on.');
                });
            }
        }
    };

    /* ---- the setup guide's test sentence ---------------------------------- */

    function playTest() {
        var a = audioEl();
        if (!a) return Promise.resolve({ ok: false, problem: 'This browser cannot play the PC voice.' });
        synth.cancel();
        var speed = Number(settings().rate) || 1;
        return fetchAudio(TEST_SENTENCE, voiceId() || DEFAULT_VOICE, speed).then(function (blob) {
            return new Promise(function (resolve, reject) {
                var done = false;
                var finish = function (ok) {
                    if (done) return;
                    done = true;
                    if (a.removeEventListener) {
                        a.removeEventListener('ended', onEnd);
                        a.removeEventListener('error', onErr);
                    }
                    releaseAudio();
                    if (ok) resolve(); else reject(new Error('The test sentence did not play to the end.'));
                };
                var onEnd = function () { finish(true); };
                var onErr = function () { finish(false); };
                a.addEventListener('ended', onEnd);
                a.addEventListener('error', onErr);
                a.src = window.URL.createObjectURL(blob);
                Promise.resolve(a.play()).then(null, function () { finish(false); });
            });
        }).then(function () {
            return window.fetch(STATUS_URL + '/played', {
                method: 'POST', credentials: 'same-origin',
                headers: { 'Content-Type': 'application/json' }, body: '{}'
            });
        }).then(function (res) {
            if (!res || !res.ok) {
                throw new Error('The sentence played, but HyperRelay could not note it (answer '
                    + (res && res.status) + '). Reload this page and try again.');
            }
            broken = '';
            return refresh();
        }).then(function () { return { ok: true, problem: '' }; }, function (err) {
            return { ok: false, problem: (err && err.message) || 'The test sentence did not play.' };
        });
    }

    window.PcVoice = {
        TEST_SENTENCE: TEST_SENTENCE,
        refresh: refresh,
        status: function () { return status; },
        voices: function () { return voiceList.slice(); },
        voiceId: voiceId,
        usable: usable,
        activeEngine: activeEngine,
        whyNot: whyNot,
        clearBroken: function () { broken = ''; },
        isBroken: function () { return !!broken; },
        paintGroups: paintGroups,
        prefetch: prefetch,
        synth: synth,
        setNotifier: function (fn) { notifier = typeof fn === 'function' ? fn : null; },
        playTest: playTest,
        onChange: onChange,
        notify: emit
    };

    if (typeof window.fetch === 'function') refresh();
})();
