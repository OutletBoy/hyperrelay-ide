/*
 * rasettings-split -- the lines that explain the voice.
 *
 * The diagnostics line (voice, language, voice count, speed, pitch), the
 * one-voice-per-language advice, the 'no voices for this language' line,
 * and the cross-language warning. recordLastUtterance keeps the line true
 * to what the engine last said. Owns S.lastUtterance. copySpeechLog backs
 * the Settings > Speech "Copy speech log" row (copylog).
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
        el = P.imp('el'),
        maybeId = P.imp('maybeId'),
        voices = P.imp('voices'),
        voiceLangPrefix = P.imp('voiceLangPrefix'),
        pageLanguageVoiceCount = P.imp('pageLanguageVoiceCount'),
        languageLabel = P.imp('languageLabel'),
        voiceDisplayName = P.imp('voiceDisplayName'),
        pageLang = P.imp('pageLang'),
        langPrefix = P.imp('langPrefix'),
        resolveVoice = P.imp('resolveVoice'),
        resolvedIsCrossLanguage = P.imp('resolvedIsCrossLanguage');

    var LANG_LEVEL_NOTE = 'This device offers one voice per language. Use pitch and speed below to change how it sounds, or add voices in your phone\'s text-to-speech settings.';
    S.lastUtterance = { rate: null, pitch: null, voiceURI: '', lang: '' };

    function refreshLangNote(host) {
        if (!host || !host.querySelector) return;
        var note = host.querySelector('.hr-speech-honesty');
        var absent = host.querySelector('.hr-speech-lang-absent');
        var list = voices();
        var pageCount = pageLanguageVoiceCount(list);
        var wantAdvice = pageCount === 1 && list.length > 0;
        var wantAbsent = pageCount === 0 && list.length > 0;

        if (wantAdvice && !note) {
            note = el('p', 'hr-speech-honesty', LANG_LEVEL_NOTE);
            maybeId(note, 'hr-readaloud-honesty');
            var pickerRow = host.querySelector('.hr-speech-row');
            if (pickerRow && pickerRow.nextSibling) host.insertBefore(note, pickerRow.nextSibling);
            else host.appendChild(note);
        } else if (!wantAdvice && note && typeof note.remove === 'function') {
            note.remove();
        } else if (wantAdvice && note) {
            note.textContent = LANG_LEVEL_NOTE;
        }

        if (wantAbsent && !absent) {
            absent = el('p', 'hr-speech-lang-absent',
                'No voices for ' + languageLabel(langPrefix(pageLang()))
                + ' on this device. Pick another language below.');
            maybeId(absent, 'hr-readaloud-lang-absent');
            var firstRow = host.querySelector('.hr-speech-row');
            if (firstRow && firstRow.nextSibling) host.insertBefore(absent, firstRow.nextSibling);
            else host.appendChild(absent);
        } else if (!wantAbsent && absent && typeof absent.remove === 'function') {
            absent.remove();
        }
    }

    function refreshDiagnostics(host) {
        if (!host || !host.querySelector) return;
        var line = host.querySelector('.hr-speech-diagnostics');
        if (!line) {
            line = el('p', 'hr-speech-diagnostics', '');
            maybeId(line, 'hr-readaloud-diagnostics');
            host.appendChild(line);
        }
        var list = voices();
        var cur = get();
        var resolved = resolveVoice(cur.voiceURI, cur.voiceName);
        var name = resolved.voice ? voiceDisplayName(resolved.voice)
            : (list.length ? 'device default' : 'none found');
        var lang = resolved.voice && resolved.voice.lang ? resolved.voice.lang : (pageLang() + ' (page language)');
        var parts = ['Voice: ' + name, lang,
            list.length + ' voice' + (list.length === 1 ? '' : 's') + ' on this ' + deviceNoun()];
        if (resolved.source === 'foreign-fallback' && resolved.voice) {
            parts.push('no ' + plainLanguage(langPrefix(pageLang())) + ' voice, so using '
                + plainLanguage(voiceLangPrefix(resolved.voice)));
        }
        var rateVal = S.lastUtterance.rate != null ? S.lastUtterance.rate : cur.rate;
        var pitchVal = S.lastUtterance.pitch != null ? S.lastUtterance.pitch : cur.pitch;
        parts.push('speed ' + shortNumber(rateVal));
        parts.push('pitch ' + shortNumber(pitchVal));
        line.textContent = parts.join(' | ');
    }

    /* speechdiag D2: the engine hands rate back as float32 (1.7 reads
       1.7000000476837158). Two decimals at most, trailing zeros dropped. */
    function shortNumber(n) {
        var v = Number(n);
        if (!isFinite(v)) return String(n);
        return String(Math.round(v * 100) / 100);
    }

    /* speechdiag D4: "Spanish", not "Spanish (es)"; the code is already in the line. */
    function plainLanguage(prefix) {
        return languageLabel(prefix).replace(/\s*\([^)]*\)$/, '');
    }

    /* speechdiag D4: name the device the person is holding. */
    function deviceNoun() {
        try {
            if (window.PhoneShell && typeof window.PhoneShell.isPhone === 'function') {
                return window.PhoneShell.isPhone() ? 'phone' : 'computer';
            }
            if (document.body && document.body.getAttribute
                && document.body.getAttribute('data-shell') === 'phone') return 'phone';
        } catch (_err) { /* fall through */ }
        return 'computer';
    }

    /* speechdiag D3: every save of voice, speed or pitch repaints every line
       on the page. The Settings rows save through set() and own their own
       change handlers, so the hook lives here rather than in each handler. */
    function refreshAllDiagnostics() {
        if (typeof document === 'undefined' || !document.querySelectorAll) return;
        var lines = document.querySelectorAll('.hr-speech-diagnostics') || [];
        for (var i = 0; i < lines.length; i++) {
            if (lines[i] && lines[i].parentNode) refreshDiagnostics(lines[i].parentNode);
        }
    }

    function recordLastUtterance(info) {
        info = info || {};
        S.lastUtterance = {
            rate: info.rate != null ? Number(info.rate) : S.lastUtterance.rate,
            pitch: info.pitch != null ? Number(info.pitch) : S.lastUtterance.pitch,
            voiceURI: (info.voice && (info.voice.voiceURI || info.voice.name)) || info.voiceURI || S.lastUtterance.voiceURI,
            lang: (info.voice && info.voice.lang) || info.lang || S.lastUtterance.lang
        };
        /* speechdiag D3: the Settings line lives in the voice row, not the group. */
        refreshAllDiagnostics();
        var group = document.getElementById('hr-readaloud-speech');
        if (group && !group.querySelector('.hr-speech-diagnostics')) refreshDiagnostics(group);
        return S.lastUtterance;
    }

    function refreshLangWarning(host) {
        if (!host || !host.querySelector) return;
        var existing = host.querySelector('.hr-speech-lang-warning');
        var cur = get();
        var resolved = resolveVoice(cur.voiceURI, cur.voiceName);
        var cross = resolvedIsCrossLanguage(resolved);
        if (!cross) {
            if (existing && typeof existing.remove === 'function') existing.remove();
            return;
        }
        var msg = 'This voice speaks ' + languageLabel(voiceLangPrefix(resolved.voice))
            + '. Your interface is ' + languageLabel(langPrefix(pageLang())) + '.';
        if (!existing) {
            existing = el('p', 'hr-speech-lang-warning', msg);
            maybeId(existing, 'hr-readaloud-lang-warning');
            var resetBtn = document.getElementById('hr-readaloud-reset-voice');
            if (resetBtn && resetBtn.parentNode === host) host.insertBefore(existing, resetBtn);
            else host.appendChild(existing);
        } else {
            existing.textContent = msg;
        }
    }

    /* copylog D2: Settings > Speech > Copy speech log. The same dump the reply
       row's Copy log used to hand over (readaloud-9); with no clipboard (a phone
       on plain http has none) the log is selected in a box the user copies by
       hand, and a second press closes it. The log never reaches the read.
       Plan: docs/PLANS/done/ide-phone/2026-09-22-copylog-the-speech-log-button-moves-into-settings.md */
    var COPY_LOG_LABEL = 'Copy speech log';
    var LOGBOX_CLASS = 'hr-readaloud-logbox';

    function flashLogLabel(btn, text) {
        btn.textContent = text;
        setTimeout(function () {
            var open = btn.parentNode && btn.parentNode.querySelector('.' + LOGBOX_CLASS);
            btn.textContent = open ? 'Hide speech log' : COPY_LOG_LABEL;
        }, 2000);
    }

    function showLogBox(host, btn, text) {
        var box = el('textarea', LOGBOX_CLASS);
        box.setAttribute('readonly', 'true');
        box.setAttribute('aria-label', 'Speech log. Select all and copy.');
        box.value = text;
        host.appendChild(box);
        if (box.focus) box.focus();
        if (box.select) box.select();
        if (box.setSelectionRange) box.setSelectionRange(0, text.length);
        /* Selecting scrolls to the end; show the header first. */
        box.scrollTop = 0;
        box.scrollLeft = 0;
        var ok = false;
        try { ok = !!(document.execCommand && document.execCommand('copy')); } catch (_err) { ok = false; }
        flashLogLabel(btn, ok ? 'Log copied' : 'Log selected -- copy it');
    }

    function copySpeechLog(btn, host) {
        if (!btn) return;
        host = host || btn.parentNode;
        try {
            var open = host && host.querySelector('.' + LOGBOX_CLASS);
            if (open) {
                open.remove();
                btn.textContent = COPY_LOG_LABEL;
                return;
            }
            var log = window.ReadAloudLog;
            if (!log || typeof log.dump !== 'function') {
                flashLogLabel(btn, 'No speech log on this page');
                return;
            }
            var text = String(log.dump() || '');
            var clip = window.navigator && window.navigator.clipboard;
            if (clip && typeof clip.writeText === 'function') {
                Promise.resolve().then(function () { return clip.writeText(text); }).then(
                    function () { flashLogLabel(btn, 'Log copied'); },
                    function () { if (host) showLogBox(host, btn, text); });
                return;
            }
            if (host) showLogBox(host, btn, text);
        } catch (_err) { /* the log never reaches the page */ }
    }

    P.LANG_LEVEL_NOTE = LANG_LEVEL_NOTE; P.refreshLangNote = refreshLangNote; P.refreshDiagnostics = refreshDiagnostics;
    P.refreshAllDiagnostics = refreshAllDiagnostics; P.recordLastUtterance = recordLastUtterance; P.refreshLangWarning = refreshLangWarning;
    P.copySpeechLog = copySpeechLog;
})();
