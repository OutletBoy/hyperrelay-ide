/*
 * rasettings-split -- the voice picker and the language control.
 *
 * Fills the Voice <select> (with a 'not available on this device' row for
 * a saved voice the device lost, and the 'Using ... instead' line), and
 * builds the Language + Voice pair when the page language has more than
 * one voice. Owns S.selectedLangPrefix.
 *
 * Split out of read-aloud-settings.js by rasettings-split; code moved
 * verbatim. Plan: docs/PLANS/done/ide-phone/2026-09-22-rasettings-split-the-speech-settings-file-is-past-the-ceiling.md
 */
(function () {
    'use strict';

    var P = window.ReadAloudSettingsParts;
    var S = P.state;

    /* Late-bound: these live in sibling read-aloud-settings-*.js modules. */
    var get = P.imp('get'),
        set = P.imp('set'),
        el = P.imp('el'),
        maybeId = P.imp('maybeId'),
        setCrossLangOk = P.imp('setCrossLangOk'),
        voices = P.imp('voices'),
        voiceLangPrefix = P.imp('voiceLangPrefix'),
        voicesMatchingPrefix = P.imp('voicesMatchingPrefix'),
        voicesForPageLanguage = P.imp('voicesForPageLanguage'),
        pageLanguageVoiceCount = P.imp('pageLanguageVoiceCount'),
        languagePrefixes = P.imp('languagePrefixes'),
        languageLabel = P.imp('languageLabel'),
        voiceDisplayName = P.imp('voiceDisplayName'),
        pageLang = P.imp('pageLang'),
        langPrefix = P.imp('langPrefix'),
        resolveVoice = P.imp('resolveVoice'),
        subscribeVoices = P.imp('subscribeVoices'),
        setLoadingVoices = P.imp('setLoadingVoices'),
        detachVoicePicker = P.imp('detachVoicePicker'),
        attachVoiceListWait = P.imp('attachVoiceListWait'),
        refreshDiagnostics = P.imp('refreshDiagnostics'),
        refreshLangNote = P.imp('refreshLangNote');

    S.selectedLangPrefix = null;

    function savedLabelFromUri(uri) {
        if (!uri) return 'Saved voice';
        var parts = String(uri).split(/[/\\]/);
        return parts[parts.length - 1] || String(uri);
    }

    function clearSelect(select) {
        if (!select) return;
        if (select.children && select.children.length) select.children.length = 0;
        if (Object.prototype.hasOwnProperty.call(select, '_text')) delete select._text;
        select._text = undefined;
        try { delete select._text; } catch (_e) { /* */ }
    }

    function fillVoiceSelect(select, langPrefixFilter) {
        if (!select) return;
        clearSelect(select);
        var list = voices();
        var settings = get();
        var current = settings.voiceURI;
        var resolved = resolveVoice(current, settings.voiceName);
        var pageCount = pageLanguageVoiceCount(list);
        var singlePage = pageCount === 1;
        var savedMissing = !!(current && resolved.source !== 'saved' && resolved.source !== 'saved-by-name');
        var filter = langPrefixFilter != null ? String(langPrefixFilter)
            : (S.selectedLangPrefix || langPrefix(pageLang()));

        if (!list.length && !(window.PcVoice && window.PcVoice.usable())) {
            var empty = document.createElement('option');
            empty.disabled = true;
            empty.selected = true;
            empty.textContent = 'No voices available on this device';
            select.appendChild(empty);
            select.disabled = true;
            return;
        }

        select.disabled = false;

        /* localvoice D3: the PC voices under their own heading, then the
         * device's under theirs; none of this when the PC voice is not set up. */
        var pcv = window.PcVoice;
        var groups = pcv ? pcv.paintGroups(select) : null;
        var target = groups ? groups.device : select;
        watchPcVoice(select, langPrefixFilter);

        if (savedMissing) {
            var missing = document.createElement('option');
            missing.value = current;
            var missLabel = settings.voiceName || savedLabelFromUri(current);
            missing.textContent = missLabel + ' (not available on this device)';
            missing.disabled = true;
            missing.selected = !(groups && groups.pcChosen);
            target.appendChild(missing);
        }

        var pool;
        if (singlePage) {
            pool = voicesForPageLanguage(list);
        } else {
            pool = voicesMatchingPrefix(list, filter);
            if (!pool.length) pool = list.slice();
        }

        var pick = current;
        if (!pick && resolved.voice) pick = resolved.voice.voiceURI || '';

        for (var i = 0; i < pool.length; i++) {
            var v = pool[i];
            var opt = document.createElement('option');
            opt.value = v.voiceURI || v.name || '';
            opt.textContent = voiceDisplayName(v);
            if (groups && groups.pcChosen) { /* the PC voice is the one in use */ }
            else if (!savedMissing && pick && opt.value === pick) opt.selected = true;
            else if (!savedMissing && !pick && resolved.voice
                && (resolved.voice.voiceURI || resolved.voice.name) === opt.value) {
                opt.selected = true;
            }
            target.appendChild(opt);
        }
        if (groups && !list.length && groups.device.remove) groups.device.remove();

        updateFallbackLine(select, resolved, savedMissing && !(groups && groups.pcChosen));
    }

    /* Repaint when the PC voice's status or pick changes; once per select. */
    function watchPcVoice(select, langPrefixFilter) {
        if (!window.PcVoice || select._hrPcVoiceWatch) return;
        select._hrPcVoiceWatch = window.PcVoice.onChange(function () {
            if (select.isConnected === false) {
                select._hrPcVoiceWatch();
                select._hrPcVoiceWatch = null;
                return;
            }
            if (typeof select.removeChild === 'function') {
                while (select.firstChild) select.removeChild(select.firstChild);
            }
            fillVoiceSelect(select, langPrefixFilter);
        });
    }

    function updateFallbackLine(select, resolved, savedMissing) {
        var row = select && select.parentNode;
        var host = row && row.parentNode;
        if (!host && select) host = select.parentNode;
        if (!host) return;
        function removeFallbackNodes(root) {
            if (!root || !root.querySelectorAll) return;
            var nodes = root.querySelectorAll('.hr-speech-voice-fallback');
            for (var i = 0; i < nodes.length; i++) {
                var n = nodes[i];
                if (n && typeof n.remove === 'function') n.remove();
                else if (n && n.parentNode && n.parentNode.children) {
                    var sibs = n.parentNode.children;
                    var ix = sibs.indexOf(n);
                    if (ix !== -1) sibs.splice(ix, 1);
                    n.parentNode = null;
                }
            }
        }
        removeFallbackNodes(host);
        if (row) removeFallbackNodes(row);
        if (!resolved || !resolved.voice) return;
        if (savedMissing) {
            var line = el('p', 'hr-speech-voice-fallback',
                'Using ' + voiceDisplayName(resolved.voice) + ' instead');
            maybeId(line, 'hr-readaloud-voice-fallback');
            if (row && row.parentNode === host) {
                if (row.nextSibling) host.insertBefore(line, row.nextSibling);
                else host.appendChild(line);
            } else {
                host.appendChild(line);
            }
            return;
        }
        if (resolved.source === 'foreign-fallback') {
            var foreignLine = el('p', 'hr-speech-voice-fallback',
                'Fell back to ' + languageLabel(voiceLangPrefix(resolved.voice))
                + ' -- no ' + languageLabel(langPrefix(pageLang())) + ' voices on this device');
            maybeId(foreignLine, 'hr-readaloud-voice-fallback');
            if (row && row.parentNode === host) {
                if (row.nextSibling) host.insertBefore(foreignLine, row.nextSibling);
                else host.appendChild(foreignLine);
            } else {
                host.appendChild(foreignLine);
            }
        }
    }

    function addVoicePicker(host) {
        var list = voices();
        var pageCount = pageLanguageVoiceCount(list);
        var singlePage = pageCount === 1;

        if (S.selectedLangPrefix == null) {
            S.selectedLangPrefix = pageCount > 0 ? langPrefix(pageLang())
                : (languagePrefixes(list)[0] || langPrefix(pageLang()));
        } else if (pageCount > 0 && voicesMatchingPrefix(list, S.selectedLangPrefix).length === 0) {
            S.selectedLangPrefix = langPrefix(pageLang());
        }

        function onVoiceChange(select) {
            return function () {
                var opt = null;
                var opts = select.querySelectorAll ? select.querySelectorAll('option') : [];
                for (var oi = 0; oi < opts.length; oi++) {
                    if (opts[oi].value === select.value) { opt = opts[oi]; break; }
                }
                if (!opt) {
                    for (oi = 0; oi < opts.length; oi++) {
                        if (opts[oi].selected) { opt = opts[oi]; break; }
                    }
                }
                var label = opt && opt.textContent
                    ? String(opt.textContent).replace(/\s*\(not available on this device\)\s*$/i, '')
                    : '';
                set({ voiceURI: select.value, voiceName: label });
                refreshDiagnostics(host);
                /* B1: never rebuild this <select> from inside its own change
                   handler -- tearing down options while the native dropdown is
                   still open leaves a giant empty grey panel over the IDE.
                   Voice picks do not change the option set; language picks do. */
            };
        }

        if (singlePage) {
            var row = el('label', 'hr-speech-row');
            row.appendChild(el('span', 'hr-speech-label', 'Voice'));
            var select = el('select', 'hr-speech-select');
            select.setAttribute('aria-label', 'Voice');
            maybeId(select, 'hr-readaloud-voice');
            select.addEventListener('change', onVoiceChange(select));
            row.appendChild(select);
            host.appendChild(row);
            attachVoiceListWait(select, host);
            return select;
        }

        /* Decision 3: Language then Voice when not the single-page-voice case. */
        var langRow = el('label', 'hr-speech-row');
        langRow.appendChild(el('span', 'hr-speech-label', 'Language'));
        var langSelect = el('select', 'hr-speech-select hr-speech-lang-select');
        langSelect.setAttribute('aria-label', 'Language');
        maybeId(langSelect, 'hr-readaloud-language');

        var voiceRow = el('label', 'hr-speech-row');
        voiceRow.appendChild(el('span', 'hr-speech-label', 'Voice'));
        var voiceSelect = el('select', 'hr-speech-select');
        voiceSelect.setAttribute('aria-label', 'Voice');
        maybeId(voiceSelect, 'hr-readaloud-voice');

        function fillLanguageSelect() {
            clearSelect(langSelect);
            var prefixes = languagePrefixes(voices());
            if (!prefixes.length) {
                var emptyLang = document.createElement('option');
                emptyLang.disabled = true;
                emptyLang.selected = true;
                emptyLang.textContent = 'No languages available';
                langSelect.appendChild(emptyLang);
                langSelect.disabled = true;
                return;
            }
            langSelect.disabled = false;
            if (S.selectedLangPrefix && prefixes.indexOf(S.selectedLangPrefix) === -1) {
                S.selectedLangPrefix = prefixes[0];
            }
            for (var i = 0; i < prefixes.length; i++) {
                var opt = document.createElement('option');
                opt.value = prefixes[i];
                opt.textContent = languageLabel(prefixes[i]);
                if (prefixes[i] === S.selectedLangPrefix) opt.selected = true;
                langSelect.appendChild(opt);
            }
        }

        langSelect.addEventListener('change', function () {
            S.selectedLangPrefix = langSelect.value || langPrefix(pageLang());
            if (S.selectedLangPrefix !== langPrefix(pageLang())) setCrossLangOk(true);
            else setCrossLangOk(false);
            var inLang = voicesMatchingPrefix(voices(), S.selectedLangPrefix);
            var cur = get();
            var stillValid = false;
            for (var i = 0; i < inLang.length; i++) {
                if ((inLang[i].voiceURI || inLang[i].name) === cur.voiceURI) {
                    stillValid = true;
                    break;
                }
            }
            if (!stillValid && inLang.length) {
                var pick = inLang[0];
                for (i = 0; i < inLang.length; i++) {
                    if (inLang[i].default) { pick = inLang[i]; break; }
                }
                set({ voiceURI: pick.voiceURI || pick.name || '', voiceName: voiceDisplayName(pick) });
            }
            fillVoiceSelect(voiceSelect, S.selectedLangPrefix);
            refreshDiagnostics(host);
            refreshLangNote(host);
        });

        voiceSelect.addEventListener('change', onVoiceChange(voiceSelect));

        langRow.appendChild(langSelect);
        voiceRow.appendChild(voiceSelect);
        host.appendChild(langRow);
        host.appendChild(voiceRow);

        var origPaint = null;
        detachVoicePicker(voiceSelect);
        (function attachBoth() {
            var listNow = voices();
            var done = false;
            var pollToken = null;
            var elapsed = 0;
            var unsub = null;

            function paintReady() {
                fillLanguageSelect();
                fillVoiceSelect(voiceSelect, S.selectedLangPrefix);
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

            if (listNow.length) {
                paintReady();
                voiceSelect._hrVoicesCleanup = function () { finishWait(); };
                return;
            }

            setLoadingVoices(voiceSelect);
            setLoadingVoices(langSelect);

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

            voiceSelect._hrVoicesCleanup = function () { finishWait(); };
        })();

        return voiceSelect;
    }

    P.clearSelect = clearSelect; P.fillVoiceSelect = fillVoiceSelect; P.addVoicePicker = addVoicePicker;
})();
