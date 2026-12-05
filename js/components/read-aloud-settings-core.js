/*
 * rasettings-split -- speech settings core: namespace, store, DOM helpers.
 *
 * Loads first of the read-aloud-settings-*.js family. It creates a FRESH
 * window.ReadAloudSettingsParts on every load, so a reload never inherits
 * the previous load's state. P.state holds the only mutable state more than
 * one module reads; each field is set up by the module that owns it:
 *   cached -- core (this file): the in-memory copy of the store
 *   voicePollMs, voicePollMaxMs, voiceSchedule -- read-aloud-settings-voice-wait.js
 *   selectedLangPrefix -- read-aloud-settings-picker.js
 *   lastUtterance -- read-aloud-settings-diagnostics.js
 * P.imp(name) returns a late-bound caller, so a module may name a function
 * defined in a sibling that loads after it. read-aloud-settings.js loads
 * last and publishes window.ReadAloudSettings. The load order is pinned by
 * tests/test_read_aloud_settings_surface.js.
 *
 * Split out of read-aloud-settings.js by rasettings-split; code moved
 * verbatim. Plan: docs/PLANS/done/ide-phone/2026-09-22-rasettings-split-the-speech-settings-file-is-past-the-ceiling.md
 */
(function () {
    'use strict';

    var P = window.ReadAloudSettingsParts = { state: {} };
    var S = P.state;
    P.imp = function (name) {
        return function () { return P[name].apply(null, arguments); };
    };

    /* Late-bound: these live in sibling read-aloud-settings-*.js modules. */
    var refreshAllDiagnostics = P.imp('refreshAllDiagnostics'),
        resolveVoice = P.imp('resolveVoice'),
        resolvedIsCrossLanguage = P.imp('resolvedIsCrossLanguage');

    var KEY = 'hr.readAloud.settings';
    var INCLUDE_KEY = 'hr.readAloud.includeThinking';
    var MIGRATE_KEY = 'hr.readAloud.voiceMigrated';
    var CROSS_LANG_OK_KEY = 'hr.readAloud.crossLangOk';
    var PREVIEW_SENTENCE = 'This is how the current voice will sound.';

    function defaults() {
        return {
            voiceURI: '',
            voiceName: '',
            rate: 1,
            pitch: 1,
            volume: 1,
            includeThinking: false,
            includeTools: false,
            /* localvoice: '' = automatic (the PC voice once it is set up),
             * 'pc' or 'browser' = the person's pick, which always wins. */
            engine: '',
            pcVoice: ''
        };
    }

    function clamp(n, min, max, fallback) {
        n = Number(n);
        if (!isFinite(n)) n = fallback;
        if (n < min) n = min;
        if (n > max) n = max;
        return n;
    }

    function normalize(raw) {
        var d = defaults();
        raw = raw || {};
        d.voiceURI = raw.voiceURI == null ? '' : String(raw.voiceURI);
        d.voiceName = raw.voiceName == null ? '' : String(raw.voiceName);
        d.rate = clamp(raw.rate, 0.5, 2, 1);
        d.pitch = clamp(raw.pitch, 0.5, 2, 1);
        d.volume = clamp(raw.volume, 0, 1, 1);
        d.includeThinking = !!raw.includeThinking;
        d.includeTools = !!raw.includeTools;
        d.engine = (raw.engine === 'pc' || raw.engine === 'browser') ? raw.engine : '';
        d.pcVoice = /^[a-z]{2}_[a-z0-9]{1,40}$/.test(String(raw.pcVoice || '')) ? String(raw.pcVoice) : '';
        return d;
    }

    function readStore() {
        try {
            var raw = window.localStorage && localStorage.getItem(KEY);
            if (raw) return normalize(JSON.parse(raw));
        } catch (_err) { /* private mode / bad JSON */ }
        var d = defaults();
        try {
            var legacy = window.localStorage && localStorage.getItem(INCLUDE_KEY);
            if (legacy === 'true' || legacy === '1') d.includeThinking = true;
        } catch (_err2) { /* private mode */ }
        return d;
    }

    S.cached = null;

    function get() {
        if (!S.cached) S.cached = readStore();
        return normalize(S.cached);
    }

    function save(next) {
        S.cached = normalize(next);
        try {
            if (window.localStorage) {
                localStorage.setItem(KEY, JSON.stringify(S.cached));
                localStorage.setItem(INCLUDE_KEY, S.cached.includeThinking ? 'true' : 'false');
            }
        } catch (_err) { /* private mode */ }
        return S.cached;
    }

    /* localvoice: one voice list holds both kinds. A PC voice ('pc:<id>')
     * is kept apart from the device voice and selects the PC voice; a device
     * voice picked while the PC voice reads selects the device voice. A
     * device pick before the PC voice is set up leaves the automatic default. */
    function routeVoicePick(partial) {
        var uri = partial && partial.voiceURI;
        if (typeof uri !== 'string') return partial;
        var out = {};
        Object.keys(partial).forEach(function (k) { out[k] = partial[k]; });
        if (uri.indexOf('pc:') === 0) {
            delete out.voiceURI;
            delete out.voiceName;
            out.pcVoice = uri.slice(3);
            out.engine = 'pc';
        } else if (window.PcVoice && window.PcVoice.activeEngine() === 'pc') {
            out.engine = 'browser';
        }
        return out;
    }

    function set(partial) {
        var next = get();
        if (!partial) return next;
        partial = routeVoicePick(partial);
        var engineBefore = next.engine + '|' + next.pcVoice;
        Object.keys(partial).forEach(function (k) { next[k] = partial[k]; });
        var saved = save(next);
        if (engineBefore !== saved.engine + '|' + saved.pcVoice && window.PcVoice) window.PcVoice.notify();
        /* speechdiag D3: a new speed or pitch outranks the last read's value. */
        if (Object.prototype.hasOwnProperty.call(partial, 'rate')) S.lastUtterance.rate = null;
        if (Object.prototype.hasOwnProperty.call(partial, 'pitch')) S.lastUtterance.pitch = null;
        if (['voiceURI', 'voiceName', 'rate', 'pitch'].some(function (k) {
            return Object.prototype.hasOwnProperty.call(partial, k);
        })) refreshAllDiagnostics();
        return saved;
    }

    function el(tag, className, text) {
        var node = document.createElement(tag);
        if (className) node.className = className;
        if (text != null) node.textContent = text;
        return node;
    }

    function maybeId(node, id) {
        /* Reclaim ids so a remounted Speech group keeps working; stale nodes
         * must not keep hr-readaloud-* ids forever (readaloud-5). */
        if (!id || !node) return node;
        var prev = document.getElementById(id);
        if (prev && prev !== node) {
            if (prev.removeAttribute) {
                try { prev.removeAttribute('id'); } catch (_err) { /* */ }
            }
            if (document._byId && document._byId[id] === prev) delete document._byId[id];
        }
        node.setAttribute('id', id);
        if (document._byId) document._byId[id] = node;
        return node;
    }

    function isCrossLangOk() {
        try {
            return !!(window.localStorage && localStorage.getItem(CROSS_LANG_OK_KEY) === '1');
        } catch (_e) { return false; }
    }

    function setCrossLangOk(ok) {
        try {
            if (!window.localStorage) return;
            if (ok) localStorage.setItem(CROSS_LANG_OK_KEY, '1');
            else localStorage.removeItem(CROSS_LANG_OK_KEY);
        } catch (_e) { /* */ }
    }

    function wasMigrated() {
        try {
            return !!(window.localStorage && localStorage.getItem(MIGRATE_KEY) === '1');
        } catch (_e) { return false; }
    }

    function markMigrated() {
        try {
            if (window.localStorage) localStorage.setItem(MIGRATE_KEY, '1');
        } catch (_e) { /* */ }
    }

    function migrateStrandedVoice() {
        if (wasMigrated()) return { cleared: false, reason: 'already' };
        var cur = get();
        if (!cur.voiceURI && !cur.voiceName) {
            markMigrated();
            return { cleared: false, reason: 'empty' };
        }
        if (isCrossLangOk()) {
            markMigrated();
            return { cleared: false, reason: 'confirmed' };
        }
        var resolved = resolveVoice(cur.voiceURI, cur.voiceName);
        var unresolvable = !!(cur.voiceURI && resolved.source !== 'saved' && resolved.source !== 'saved-by-name');
        var cross = resolvedIsCrossLanguage(resolved);
        if (!unresolvable && !cross) {
            markMigrated();
            return { cleared: false, reason: 'ok' };
        }
        set({ voiceURI: '', voiceName: '' });
        markMigrated();
        return { cleared: true, reason: unresolvable ? 'unresolvable' : 'cross-language' };
    }

    P.KEY = KEY; P.INCLUDE_KEY = INCLUDE_KEY; P.PREVIEW_SENTENCE = PREVIEW_SENTENCE;
    P.defaults = defaults; P.normalize = normalize; P.get = get;
    P.set = set; P.el = el; P.maybeId = maybeId;
    P.isCrossLangOk = isCrossLangOk; P.setCrossLangOk = setCrossLangOk; P.migrateStrandedVoice = migrateStrandedVoice;
})();
