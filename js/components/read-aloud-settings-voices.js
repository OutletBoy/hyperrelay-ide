/*
 * rasettings-split -- the device's voice list and voice resolution.
 *
 * Reads speechSynthesis.getVoices(), groups and labels voices by language,
 * and resolves the saved voice (exact URI -> name+lang -> name -> the page
 * language's default -> an honest foreign fallback). No DOM, no state.
 *
 * Split out of read-aloud-settings.js by rasettings-split; code moved
 * verbatim. Plan: docs/PLANS/done/ide-phone/2026-09-22-rasettings-split-the-speech-settings-file-is-past-the-ceiling.md
 */
(function () {
    'use strict';

    var P = window.ReadAloudSettingsParts;
    var S = P.state;

    function voices() {
        try {
            if (window.speechSynthesis && typeof window.speechSynthesis.getVoices === 'function') {
                return window.speechSynthesis.getVoices() || [];
            }
        } catch (_err) { /* no speech */ }
        return [];
    }

    function voicesGrouped() {
        var list = voices();
        var groups = {};
        for (var i = 0; i < list.length; i++) {
            var lang = (list[i] && list[i].lang) || 'other';
            if (!groups[lang]) groups[lang] = [];
            groups[lang].push(list[i]);
        }
        return groups;
    }

    function medianVoicesPerLanguage(list) {
        list = list || voices();
        var countsMap = {};
        for (var i = 0; i < list.length; i++) {
            var lang = (list[i] && list[i].lang) || 'other';
            countsMap[lang] = (countsMap[lang] || 0) + 1;
        }
        var counts = Object.keys(countsMap).map(function (k) { return countsMap[k]; });
        if (!counts.length) return 0;
        counts.sort(function (a, b) { return a - b; });
        var mid = Math.floor(counts.length / 2);
        if (counts.length % 2) return counts[mid];
        return (counts[mid - 1] + counts[mid]) / 2;
    }

    function voiceLangPrefix(v) {
        return langPrefix(v && v.lang);
    }

    function voicesMatchingPrefix(list, prefix) {
        list = list || voices();
        prefix = String(prefix || '');
        var out = [];
        for (var i = 0; i < list.length; i++) {
            var v = list[i];
            if (!v || !v.lang) continue;
            if (voiceLangPrefix(v) === prefix) out.push(v);
        }
        return out;
    }

    function voicesForPageLanguage(list, lang) {
        lang = lang || pageLang();
        return voicesMatchingPrefix(list || voices(), langPrefix(lang));
    }

    function pageLanguageVoiceCount(list, lang) {
        return voicesForPageLanguage(list, lang).length;
    }

    function languagePrefixes(list) {
        list = list || voices();
        var seen = {};
        var out = [];
        for (var i = 0; i < list.length; i++) {
            var p = voiceLangPrefix(list[i]);
            if (!p || seen[p]) continue;
            seen[p] = true;
            out.push(p);
        }
        out.sort();
        return out;
    }

    function languageLabel(prefix) {
        var map = {
            en: 'English', es: 'Spanish', fr: 'French', de: 'German', it: 'Italian',
            pt: 'Portuguese', ja: 'Japanese', zh: 'Chinese', ko: 'Korean', ru: 'Russian',
            ar: 'Arabic', hi: 'Hindi', nl: 'Dutch', pl: 'Polish', tr: 'Turkish',
            sv: 'Swedish', da: 'Danish', fi: 'Finnish', no: 'Norwegian', nb: 'Norwegian',
            cs: 'Czech', el: 'Greek', he: 'Hebrew', th: 'Thai', vi: 'Vietnamese',
            id: 'Indonesian', ro: 'Romanian', hu: 'Hungarian', uk: 'Ukrainian'
        };
        var p = String(prefix || '');
        if (map[p]) return map[p] + ' (' + p + ')';
        return p || 'Other';
    }

    function isLanguageLevelDevice(list) {
        /* readaloud-6: exactly one voice for the PAGE language (advice-line case).
         * Never classify by global median -- 90 locales with one voice each is not
         * "voice-poor", it is locale-organised. */
        return pageLanguageVoiceCount(list) === 1;
    }

    function detectVendor(v) {
        if (!v) return '';
        var hay = String(v.voiceURI || '') + ' ' + String(v.name || '');
        var lower = hay.toLowerCase();
        if (lower.indexOf('google') !== -1) return 'Google';
        if (lower.indexOf('microsoft') !== -1) return 'Microsoft';
        if (lower.indexOf('samsung') !== -1) return 'Samsung';
        if (lower.indexOf('com.apple') !== -1 || lower.indexOf('apple') !== -1) return 'Apple';
        if (v.vendor) return String(v.vendor);
        return '';
    }

    function voiceDisplayName(v) {
        if (!v) return 'Voice';
        var name = v.name || v.voiceURI || 'Voice';
        var vendor = detectVendor(v);
        if (vendor && String(name).toLowerCase().indexOf(vendor.toLowerCase()) === -1) {
            return name + ' -- ' + vendor;
        }
        return name;
    }

    function pageLang() {
        return (document.documentElement && document.documentElement.lang) || 'en';
    }

    function langPrefix(lang) {
        return String(lang || '').split(/[-_]/)[0];
    }

    function defaultVoice() {
        /* Decision 4: never cross languages. Order:
         * exact lang+default; exact lang any; prefix+default; prefix any; null. */
        var lang = pageLang();
        var prefix = langPrefix(lang);
        var list = voices();
        var exactDefault = null;
        var exactAny = null;
        var prefixDefault = null;
        var prefixAny = null;
        for (var i = 0; i < list.length; i++) {
            var v = list[i];
            if (!v || !v.lang) continue;
            var vLang = String(v.lang);
            var exact = vLang === lang;
            var pref = !exact && voiceLangPrefix(v) === prefix;
            if (exact && v.default && !exactDefault) exactDefault = v;
            if (exact && !exactAny) exactAny = v;
            if (pref && v.default && !prefixDefault) prefixDefault = v;
            if (pref && !prefixAny) prefixAny = v;
        }
        return exactDefault || exactAny || prefixDefault || prefixAny || null;
    }

    /**
     * One resolver for every utterance. Match order:
     * exact voiceURI -> name+lang -> name -> language default.
     * Returns { voice, source } where source is saved | saved-by-name |
     * default-for-lang | none.
     */
    function normalizeVoiceName(name) {
        var s = String(name || '');
        return s.replace(/\s*--\s*(Google|Microsoft|Samsung|Apple)\s*$/i, '').trim();
    }

    function namesMatch(a, b) {
        if (!a || !b) return false;
        if (a === b) return true;
        var na = normalizeVoiceName(a);
        var nb = normalizeVoiceName(b);
        return !!na && na === nb;
    }

    function resolveVoice(saved, savedName) {
        var list = voices();
        var savedStr = saved == null ? '' : String(saved);
        var nameStr = savedName == null ? '' : String(savedName);
        var lang = pageLang();
        var prefix = langPrefix(lang);
        var i;
        var v;

        if (savedStr) {
            for (i = 0; i < list.length; i++) {
                v = list[i];
                if (v && v.voiceURI === savedStr) {
                    return { voice: v, source: 'saved' };
                }
            }
        }

        var nameCandidates = [];
        if (nameStr) nameCandidates.push(nameStr);
        if (savedStr && nameCandidates.indexOf(savedStr) === -1) nameCandidates.push(savedStr);

        var c;
        var wantName;
        for (c = 0; c < nameCandidates.length; c++) {
            wantName = nameCandidates[c];
            for (i = 0; i < list.length; i++) {
                v = list[i];
                if (!v || !namesMatch(v.name, wantName)) continue;
                if (v.lang === lang || voiceLangPrefix(v) === prefix) {
                    return { voice: v, source: 'saved-by-name' };
                }
            }
        }
        for (c = 0; c < nameCandidates.length; c++) {
            wantName = nameCandidates[c];
            for (i = 0; i < list.length; i++) {
                v = list[i];
                if (v && namesMatch(v.name, wantName)) {
                    return { voice: v, source: 'saved-by-name' };
                }
            }
        }

        var fallback = defaultVoice();
        if (fallback) return { voice: fallback, source: 'default-for-lang' };

        /* Decision 5: only resolvable voice is foreign -- report honestly. */
        if (list.length) {
            var anyDefault = null;
            for (i = 0; i < list.length; i++) {
                if (list[i] && list[i].default) { anyDefault = list[i]; break; }
            }
            return { voice: anyDefault || list[0], source: 'foreign-fallback' };
        }
        return { voice: null, source: 'none' };
    }

    function findVoice(uri) {
        var r = resolveVoice(uri);
        if (r.source === 'saved' || r.source === 'saved-by-name') return r.voice;
        if (!uri) return null;
        return null;
    }

    function resolvedIsCrossLanguage(resolved) {
        if (!resolved || !resolved.voice || !resolved.voice.lang) return false;
        return voiceLangPrefix(resolved.voice) !== langPrefix(pageLang());
    }

    P.voices = voices; P.voicesGrouped = voicesGrouped; P.medianVoicesPerLanguage = medianVoicesPerLanguage;
    P.voiceLangPrefix = voiceLangPrefix; P.voicesMatchingPrefix = voicesMatchingPrefix; P.voicesForPageLanguage = voicesForPageLanguage;
    P.pageLanguageVoiceCount = pageLanguageVoiceCount; P.languagePrefixes = languagePrefixes; P.languageLabel = languageLabel;
    P.isLanguageLevelDevice = isLanguageLevelDevice; P.voiceDisplayName = voiceDisplayName; P.pageLang = pageLang;
    P.langPrefix = langPrefix; P.defaultVoice = defaultVoice; P.resolveVoice = resolveVoice;
    P.findVoice = findVoice; P.resolvedIsCrossLanguage = resolvedIsCrossLanguage;
})();
