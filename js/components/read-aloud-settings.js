/*
 * readaloud-2 / readaloud-5 -- persisted speech settings + Speech group UI.
 *
 * Voice, rate, pitch, volume, and the thinking/tools toggles live in one
 * store. Chat & history (desktop settings) and the Model-sheet Speech group
 * (phone, until PF-3) both paint from that store. Preview speaks one fixed
 * sentence with the current values.
 *
 * readaloud-5 + readaloud-6: resolveVoice, page-lang classifier, Language+Voice
 * controls, defaultVoice never crosses languages, foreign-fallback, diagnostics wrap.
 *
 *
 * rasettings-split: this file loads LAST of the read-aloud-settings-*.js
 * family (core, voices, voice-wait, picker, diagnostics load before it;
 * see read-aloud-settings-core.js). It builds the Speech group -- sliders,
 * toggles, Preview, Reset voice -- mounts it, and publishes
 * window.ReadAloudSettings, name for name as before the split.
 *
 * Plan: docs/PLANS/done/ide-phone/2026-09-19-readaloud-6-the-voice-picker-is-a-country-picker-and-it-resolves-the-wrong-language.md
 * Split plan: docs/PLANS/done/ide-phone/2026-09-22-rasettings-split-the-speech-settings-file-is-past-the-ceiling.md
 */
(function () {
    'use strict';

    var P = window.ReadAloudSettingsParts;
    var S = P.state;

    /* Late-bound: these live in sibling read-aloud-settings-*.js modules. */
    var get = P.imp('get'),
        set = P.imp('set'),
        normalize = P.imp('normalize'),
        el = P.imp('el'),
        maybeId = P.imp('maybeId'),
        setCrossLangOk = P.imp('setCrossLangOk'),
        migrateStrandedVoice = P.imp('migrateStrandedVoice'),
        voices = P.imp('voices'),
        languagePrefixes = P.imp('languagePrefixes'),
        languageLabel = P.imp('languageLabel'),
        pageLang = P.imp('pageLang'),
        langPrefix = P.imp('langPrefix'),
        defaultVoice = P.imp('defaultVoice'),
        resolveVoice = P.imp('resolveVoice'),
        resolvedIsCrossLanguage = P.imp('resolvedIsCrossLanguage'),
        detachVoicePicker = P.imp('detachVoicePicker'),
        attachVoiceListWait = P.imp('attachVoiceListWait'),
        clearSelect = P.imp('clearSelect'),
        fillVoiceSelect = P.imp('fillVoiceSelect'),
        addVoicePicker = P.imp('addVoicePicker'),
        refreshDiagnostics = P.imp('refreshDiagnostics'),
        refreshLangNote = P.imp('refreshLangNote'),
        refreshLangWarning = P.imp('refreshLangWarning');

    function addSlider(host, opts) {
        var row = el('label', 'hr-speech-row');
        var name = el('span', 'hr-speech-label', opts.label);
        var value = el('span', 'hr-speech-value', String(opts.value));
        var input = el('input', 'hr-speech-range');
        input.type = 'range';
        input.min = String(opts.min);
        input.max = String(opts.max);
        input.step = String(opts.step);
        input.value = String(opts.value);
        input.setAttribute('aria-label', opts.label);
        maybeId(input, opts.id);
        input.addEventListener('input', function () {
            var n = Number(input.value);
            value.textContent = String(n);
            var patch = {};
            patch[opts.key] = n;
            set(patch);
            refreshDiagnostics(host);
        });
        row.appendChild(name);
        row.appendChild(value);
        row.appendChild(input);
        host.appendChild(row);
        return input;
    }

    function addToggle(host, opts) {
        var row = el('label', 'hr-speech-row hr-speech-toggle');
        var input = el('input');
        input.type = 'checkbox';
        input.checked = !!opts.checked;
        maybeId(input, opts.id);
        input.addEventListener('change', function () {
            var patch = {};
            patch[opts.key] = !!input.checked;
            set(patch);
        });
        row.appendChild(input);
        row.appendChild(el('span', 'hr-speech-label', opts.label));
        host.appendChild(row);
        return input;
    }

    function addPreview(host) {
        var btn = el('button', 'hr-speech-preview', 'Preview');
        btn.type = 'button';
        maybeId(btn, 'hr-readaloud-preview');
        btn.addEventListener('click', function (event) {
            if (event && event.stopPropagation) event.stopPropagation();
            if (window.ReadAloud && typeof window.ReadAloud.preview === 'function') {
                window.ReadAloud.preview();
            }
        });
        host.appendChild(btn);
        return btn;
    }

    function addResetVoice(host) {
        var btn = el('button', 'hr-speech-reset', 'Reset voice to default');
        btn.type = 'button';
        maybeId(btn, 'hr-readaloud-reset-voice');
        function syncEnabled() {
            var cur = get();
            var resolved = resolveVoice(cur.voiceURI, cur.voiceName);
            var pageDef = defaultVoice();
            if (resolvedIsCrossLanguage(resolved) || resolved.source === 'foreign-fallback') {
                btn.disabled = false;
                return;
            }
            if (cur.voiceURI || cur.voiceName) {
                var atPageDefault = !!(pageDef && resolved.voice
                    && (resolved.voice.voiceURI || resolved.voice.name) === (pageDef.voiceURI || pageDef.name));
                btn.disabled = atPageDefault && (!cur.voiceURI || cur.voiceURI === (pageDef.voiceURI || pageDef.name || ''));
                if (!atPageDefault) btn.disabled = false;
            } else {
                btn.disabled = true;
            }
        }
        btn.addEventListener('click', function (event) {
            if (event && event.stopPropagation) event.stopPropagation();
            set({ voiceURI: '', voiceName: '' });
            setCrossLangOk(false);
            S.selectedLangPrefix = langPrefix(pageLang());
            var voiceSel = document.getElementById('hr-readaloud-voice');
            var langSel = document.getElementById('hr-readaloud-language');
            if (langSel) {
                clearSelect(langSel);
                var prefixes = languagePrefixes(voices());
                for (var pi = 0; pi < prefixes.length; pi++) {
                    var opt = document.createElement('option');
                    opt.value = prefixes[pi];
                    opt.textContent = languageLabel(prefixes[pi]);
                    if (prefixes[pi] === S.selectedLangPrefix) opt.selected = true;
                    langSel.appendChild(opt);
                }
                langSel.value = S.selectedLangPrefix;
            }
            if (voiceSel) fillVoiceSelect(voiceSel, S.selectedLangPrefix);
            refreshDiagnostics(host);
            refreshLangNote(host);
            refreshLangWarning(host);
            syncEnabled();
        });
        host.appendChild(btn);
        syncEnabled();
        return btn;
    }

    function fillControls(host) {
        if (!host) return;
        migrateStrandedVoice();
        S.selectedLangPrefix = null;
        var prior = host.querySelectorAll ? host.querySelectorAll('select.hr-speech-select') : [];
        for (var i = 0; i < prior.length; i++) detachVoicePicker(prior[i]);
        var stale = host.querySelectorAll
            ? host.querySelectorAll('.hr-speech-row, .hr-speech-honesty, .hr-speech-lang-absent, .hr-speech-lang-warning, .hr-speech-reset, .hr-speech-preview, .hr-speech-diagnostics, .hr-speech-voice-fallback, .hr-speech-toggle')
            : [];
        for (var si = 0; si < stale.length; si++) {
            if (stale[si] && typeof stale[si].remove === 'function') stale[si].remove();
        }
        var settingsNow = get();
        addVoicePicker(host);
        refreshLangNote(host);
        refreshLangWarning(host);
        addResetVoice(host);
        addSlider(host, { id: 'hr-readaloud-rate', key: 'rate', label: 'Speed', min: 0.5, max: 2, step: 0.1, value: settingsNow.rate });
        addSlider(host, { id: 'hr-readaloud-pitch', key: 'pitch', label: 'Pitch', min: 0.5, max: 2, step: 0.1, value: settingsNow.pitch });
        addSlider(host, { id: 'hr-readaloud-volume', key: 'volume', label: 'Volume', min: 0, max: 1, step: 0.05, value: settingsNow.volume });
        addToggle(host, { id: 'hr-readaloud-include-thinking', key: 'includeThinking', label: 'Read thinking aloud', checked: settingsNow.includeThinking });
        addToggle(host, { id: 'hr-readaloud-include-tools', key: 'includeTools', label: 'Read tool cards aloud', checked: settingsNow.includeTools });
        addPreview(host);
        refreshDiagnostics(host);
        refreshLangWarning(host);
    }

    function populateVoiceSelect(select, currentValue) {
        if (!select) return;
        var prev = get().voiceURI;
        if (currentValue != null) {
            var tmp = get();
            tmp.voiceURI = String(currentValue);
            S.cached = normalize(tmp);
        }
        // b1-fix: never host on document.body. body.ide is a CSS grid;
        // a line appended there takes a grid row and collapses the IDE. A select with
        // no parent yet paints into a detached wrapper that never enters the page.
        attachVoiceListWait(select, select.parentNode || el('div', 'hr-speech-detached-host'));
        if (currentValue == null) return;
        var restore = get();
        restore.voiceURI = prev;
        S.cached = normalize(restore);
    }

    function mountSettings() {
        /* PF-3b: speech rows live in SETTINGS_REGISTRY. Desktop no longer
         * injects a Chat & history block into #settings-content. */
        return;
    }

    function watchSettings() {
        return;
    }

    function unmountModelSheet() {
        var group = document.getElementById('hr-readaloud-speech');
        if (!group) return;
        var selects = group.querySelectorAll ? group.querySelectorAll('select.hr-speech-select') : [];
        for (var i = 0; i < selects.length; i++) detachVoicePicker(selects[i]);
        if (group && typeof group.remove === 'function') group.remove();
    }

    function mountModelSheet() {
        var body = document.getElementById('hr-sheet-body');
        if (!body) return;
        if (document.getElementById('hr-readaloud-speech')) return;
        var group = el('section', 'hr-speech-group');
        group.setAttribute('id', 'hr-readaloud-speech');
        group.appendChild(el('h3', 'hr-speech-heading', 'Speech'));
        fillControls(group);
        var llm = document.getElementById('hr-sheet-llm');
        if (llm && llm.parentNode) {
            if (llm.nextSibling) llm.parentNode.insertBefore(group, llm.nextSibling);
            else llm.parentNode.appendChild(group);
        } else {
            body.appendChild(group);
        }
    }

    function watchModelSheet() {
        var body = document.getElementById('hr-sheet-body');
        if (!body || typeof MutationObserver !== 'function') return;
        new MutationObserver(function () { mountModelSheet(); }).observe(body, { childList: true });
        mountModelSheet();
    }

    window.ReadAloudSettings = {
        KEY: P.KEY,
        INCLUDE_KEY: P.INCLUDE_KEY,
        PREVIEW_SENTENCE: P.PREVIEW_SENTENCE,
        LANG_LEVEL_NOTE: P.LANG_LEVEL_NOTE,
        get: P.get,
        set: P.set,
        voices: P.voices,
        voicesGrouped: P.voicesGrouped,
        medianVoicesPerLanguage: P.medianVoicesPerLanguage,
        pageLanguageVoiceCount: P.pageLanguageVoiceCount,
        voicesForPageLanguage: P.voicesForPageLanguage,
        languagePrefixes: P.languagePrefixes,
        isLanguageLevelDevice: P.isLanguageLevelDevice,
        voiceDisplayName: P.voiceDisplayName,
        displayVoiceName: P.voiceDisplayName,
        defaultVoice: P.defaultVoice,
        findVoice: P.findVoice,
        resolveVoice: P.resolveVoice,
        setVoiceWaitConfig: P.setVoiceWaitConfig,
        fillVoiceSelect: P.fillVoiceSelect,
        populateVoiceSelect: populateVoiceSelect,
        detachVoicePicker: P.detachVoicePicker,
        mountSettings: mountSettings,
        mountModelSheet: mountModelSheet,
        unmountModelSheet: unmountModelSheet,
        watchSettings: watchSettings,
        watchModelSheet: watchModelSheet,
        fillControls: fillControls,
        migrateStrandedVoice: P.migrateStrandedVoice,
        recordLastUtterance: P.recordLastUtterance,
        refreshLangWarning: P.refreshLangWarning,
        copySpeechLog: P.copySpeechLog
    };
})();
