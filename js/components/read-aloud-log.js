/*
 * readaloud-9 -- the speech device log. It OBSERVES the read and never steers it.
 * A ring of the last CAP entries {t, kind, ...}: every speak() with the
 * utterance's settings, every engine event, every queue decision, the user's
 * actions and the page lifecycle, each with the engine's own {speaking,
 * pending, paused} at that instant; t is ms from the read's start. Persisted
 * under KEY so a read that ends in a reload still leaves its log. dump() is the
 * plain-ASCII text Settings > Speech > Copy speech log hands over (copylog;
 * readaloud-9 had it in the reply row). D4: a throw in here
 * disables the recorder; the read never sees it.
 * Plan: docs/PLANS/done/ide-phone/2026-09-22-readaloud-9-devicelog-the-fix-is-built-from-the-device-not-a-model-of-it.md
 */
(function () {
    'use strict';

    var KEY = 'hr.readAloud.log', CAP = 400, MAX_BYTES = 32768;
    var EVENTS = ['start', 'end', 'pause', 'resume', 'boundary', 'error'];
    var CAUSE = { 'gave-up': 'the part would not play', 'stuck-restart': 'the player was stuck and restarted',
        'wedge-reset': 'the player and the speech engine disagreed, so the player reset',
        'switch-reply': 'you played another reply' };
    var ring = [], listeners = [], disabled = false, flushQueued = false;
    var t0 = 0, uidSeq = 0, readSeq = 0, current = null, lastVals = null;
    var observed = typeof WeakSet === 'function' ? new WeakSet() : null;
    var clock = defaultClock;
    function defaultClock() { var p = window.performance; return (p && p.now) ? p.now() : Date.now(); }
    function guard(fn) {
        if (disabled) return undefined;
        try { return fn(); } catch (_err) { disabled = true; return undefined; }
    }
    function ascii(value) {
        return String(value == null ? '' : value).replace(/[^\x20-\x7e]/g, function (c) {
            return '\\u' + ('000' + c.charCodeAt(0).toString(16)).slice(-4);
        });
    }
    function engineSnap() {
        var s = window.speechSynthesis;
        return s ? { speaking: !!s.speaking, pending: !!s.pending, paused: !!s.paused } : null;
    }
    function stamp() { return Math.round((clock() - t0) * 10) / 10; }
    function copyInto(target, data) {
        for (var k in (data || {})) if (Object.prototype.hasOwnProperty.call(data, k)) target[k] = data[k];
        return target;
    }
    function flush() {
        if (!window.localStorage) return;
        var keep = ring.slice(), text = JSON.stringify(keep);
        while (text.length > MAX_BYTES && keep.length) {
            keep = keep.slice(Math.ceil(keep.length / 4));
            text = JSON.stringify(keep);
        }
        try { window.localStorage.setItem(KEY, text); } catch (_err) { /* quota: the ring stays in memory */ }
    }
    function changed() {
        /* One write per burst, and no timer the read could share with us. */
        if (!flushQueued) {
            flushQueued = true;
            var run = function () { flushQueued = false; guard(flush); };
            if (typeof queueMicrotask === 'function') queueMicrotask(run); else Promise.resolve().then(run);
        }
        for (var i = 0; i < listeners.length; i++) {
            try { listeners[i](); } catch (_err) { /* a listener never disables the log */ }
        }
    }
    function push(kind, data) {
        var e = copyInto({ t: stamp(), kind: kind }, data);
        e.eng = engineSnap();
        ring.push(e);
        if (ring.length > CAP) ring.splice(0, ring.length - CAP);
        changed();
        return e;
    }
    function onEvent(kind, ev, meta) {
        ev = ev || {};
        var last = ring[ring.length - 1], mine = current && meta.read === current.id;
        if (kind === 'boundary' && last && last.kind === 'boundary' && last.uid === meta.uid) {
            last.count += 1; last.lastChar = ev.charIndex; last.t = stamp(); last.eng = engineSnap();
            changed();
            return;
        }
        var d = { uid: meta.uid, index: meta.index };
        if (kind === 'boundary') { d.count = 1; d.lastChar = ev.charIndex; }
        if (kind === 'error') {
            d.error = ev.error === undefined ? null : String(ev.error);
            meta.errored = true;
            if (mine) current.error = d.error;
        }
        if (typeof ev.elapsedTime === 'number') d.elapsed = ev.elapsedTime;
        if (kind === 'end' && mine && !meta.errored && meta.index != null) current.ended[meta.index] = 1;
        push(kind, d);
    }
    function wrap(u, kind, meta) {
        var orig = u['on' + kind];
        u['on' + kind] = function () {
            var ev = arguments[0];
            guard(function () { onEvent(kind, ev, meta); });
            return typeof orig === 'function' ? orig.apply(this, arguments) : undefined;
        };
    }
    function observe(u, info) {
        if (!u || (observed && observed.has(u))) return;
        if (observed) observed.add(u);
        info = info || {};
        var v = u.voice || null, text = String(u.text || '');
        var vals = { rate: u.rate, pitch: u.pitch, volume: u.volume, voice: v ? String(v.name) : '',
            uri: v ? String(v.voiceURI) : '', lang: String(u.lang || '') };
        var meta = { uid: ++uidSeq, index: info.preview ? null : info.index, read: current ? current.id : 0 };
        if (!info.preview) {
            var diff = !lastVals || lastVals.read !== meta.read ? [] : Object.keys(vals)
                .filter(function (k) { return vals[k] !== lastVals.vals[k]; })
                .map(function (k) { return k + ' ' + lastVals.vals[k] + ' -> ' + vals[k]; });
            if (diff.length) push('settings', { changed: diff.join('; ') });
            lastVals = { read: meta.read, vals: vals };
            if (current) current.at = info.index;
        }
        push(info.preview ? 'preview' : 'speak', copyInto({ uid: meta.uid, index: meta.index, total: info.total,
            from: info.from || 0, len: text.length, text: text.slice(0, 40) }, vals));
        EVENTS.forEach(function (kind) { wrap(u, kind, meta); });
    }
    function beginRead(parts) {
        t0 = clock();
        current = { id: ++readSeq, parts: parts || 0, ended: {}, at: 0, error: '', reason: '',
            active: parts > 0, startedAt: t0, endedAt: t0 };
        lastVals = null;
        push('play', { parts: parts || 0, at: new Date().toISOString() });
    }
    function endRead(reason, data) {
        if (!current || !current.active) return;
        current.active = false; current.reason = reason; current.endedAt = clock();
        push('read-end', copyInto({ reason: reason, read: Object.keys(current.ended).length,
            of: current.parts, at: current.at }, data));
    }
    function summary() {
        var r = current;
        if (!r) return '';
        var part = r.at + 1, secs = (((r.active ? clock() : r.endedAt) - r.startedAt) / 1000).toFixed(1) + 's';
        if (r.active) return 'Reading part ' + part + ' of ' + r.parts + '; ' + secs + ' in'
            + (r.error ? '; last error "' + r.error + '"' : '');
        var head = 'Read ' + Object.keys(r.ended).length + ' of ' + r.parts + ' parts; ';
        if (r.reason === 'finished') return head + 'finished after ' + secs;
        if (r.reason === 'user-stop') return head + 'you stopped it at part ' + part + ' after ' + secs;
        return head + 'stopped at part ' + part + ' after ' + secs + ': '
            + (r.error ? 'error "' + r.error + '"' : (CAUSE[r.reason] || r.reason));
    }
    function fmt(v) {
        if (v && typeof v === 'object') return Object.keys(v).map(function (k) { return k + ':' + (v[k] ? 1 : 0); }).join(',');
        return typeof v === 'string' ? JSON.stringify(v) : String(v);
    }
    function line(e) {
        var out = ['+' + (Number(e.t) / 1000).toFixed(3) + 's', e.kind];
        Object.keys(e).forEach(function (k) { if (k !== 't' && k !== 'kind') out.push(k + '=' + fmt(e[k])); });
        return ascii(out.join(' '));
    }
    function dump() {
        var nav = window.navigator || {}, synth = window.speechSynthesis;
        var s = (window.ReadAloudSettings && window.ReadAloudSettings.get) ? window.ReadAloudSettings.get() : {};
        var set = Object.keys(s).sort().filter(function (k) { return typeof s[k] !== 'object'; })
            .map(function (k) { return k + '=' + s[k]; }).join(' ');
        return ['HyperRelay read-aloud log -- ' + ring.length + ' entries, oldest first (cap ' + CAP + ')',
            'copied: ' + new Date().toISOString(),
            'user agent: ' + ascii(nav.userAgent || 'unknown'),
            'platform: ' + ascii(nav.platform || (nav.userAgentData && nav.userAgentData.platform) || 'unknown'),
            'voices: ' + (synth && synth.getVoices ? synth.getVoices().length : 0),
            'settings: ' + ascii(set),
            'last read: ' + ascii(safe(summary)() || 'none yet') + (disabled ? ' (recorder DISABLED after an internal error)' : ''),
            '--'].concat(ring.map(line)).join('\n');
    }
    function lifecycle(kind) {
        return function (ev) {
            guard(function () {
                push(kind, kind === 'pagehide' ? { persisted: !!(ev && ev.persisted) }
                    : { state: String(document.visibilityState || ''), hidden: !!document.hidden });
                flush();
            });
        };
    }

    guard(function () {
        var raw = null, prior = [];
        try { raw = window.localStorage && window.localStorage.getItem(KEY); prior = raw ? JSON.parse(raw) : []; } catch (_e) { prior = []; }
        if (Array.isArray(prior)) ring = prior.slice(-CAP);
        push('page-load', { restored: ring.length, at: new Date().toISOString() });
        ['visibilitychange', 'freeze', 'resume'].forEach(function (k) { document.addEventListener(k, lifecycle(k)); });
        if (typeof window.addEventListener === 'function') window.addEventListener('pagehide', lifecycle('pagehide'));
    });
    function safe(fn) { return function () { try { return fn.apply(null, arguments); } catch (_e) { return ''; } }; }
    function guarded(fn) { return function () { var a = arguments; guard(function () { fn.apply(null, a); }); }; }

    window.ReadAloudLog = {
        KEY: KEY, CAP: CAP, MAX_BYTES: MAX_BYTES,
        record: guarded(function (kind, data) { push(String(kind), data); }),
        observe: guarded(observe), beginRead: guarded(beginRead), endRead: guarded(endRead),
        summary: safe(summary), dump: safe(dump), entries: function () { return ring.slice(); },
        clear: function () { ring = []; current = null; lastVals = null; guard(flush); changed(); },
        flush: function () { guard(flush); },
        subscribe: function (fn) { if (typeof fn === 'function') listeners.push(fn); },
        isDisabled: function () { return disabled; },
        setClock: function (fn) { clock = typeof fn === 'function' ? fn : defaultClock; }
    };
})();
