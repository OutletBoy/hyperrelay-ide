/*
 * The control a settings row draws, one painter per control kind (settingslift
 * S2 B5, split out of settings-row.js with no change in what a person sees).
 * Spec: docs/superpowers/audits/2026-09-22/settingslift/spec.md C4, C9, C13.
 *
 * A painter never saves on its own: it hands the row's save flow (`flow`,
 * from settings-row.js) the value and a small control handle --
 *   show(v)     put the control to v (Retry re-sends the row's latest choice);
 *   onFail()    put the control back to its last SAVED value;
 *   onSaved(v)  v is now the saved value.
 * Fable condition 1: a secret never renders its value.
 */
'use strict';

import { applySetting, optionsFor } from './settings-save.js';
import { showToast } from './settings-undo.js';
import { paintLocation, exportChats, cleanUpChats } from './settings-chats.js';
import { NO_LIMIT } from './settings-stores.js';

function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
}

function empty(node) {
    while (node.children && node.children.length) node.removeChild(node.children[0]);
}

function disableControl(node) {
    node.disabled = true;
    node.setAttribute('disabled', 'true');
    node.setAttribute('aria-disabled', 'true');
}

function isParked(desc) {
    return !!desc.comingSoon || !!desc.comingLater;
}

/* The page never holds a saved key; the server only says whether one is set. */
function fingerprintSecret(value) {
    if (value == null || String(value) === '') return 'Not set';
    if (typeof value === 'object') return value.isSet ? 'Key saved' : 'Not set';
    var s = String(value);
    var h = 2166136261;
    for (var i = 0; i < s.length; i++) {
        h ^= s.charCodeAt(i);
        h = Math.imul(h, 16777619);
    }
    return 'Fingerprint ' + (h >>> 0).toString(16).padStart(8, '0');
}

/* C9: "Enter a whole number from 1 to 240." -- or null when it is fine. */
function numberProblem(raw, c) {
    var text = String(raw == null ? '' : raw).trim();
    var n = Number(text);
    var whole = c.step == null || Number(c.step) % 1 === 0;
    var range = (c.min != null && c.max != null) ? ' from ' + c.min + ' to ' + c.max
        : (c.min != null ? ' of ' + c.min + ' or more' : (c.max != null ? ' up to ' + c.max : ''));
    var ask = 'Enter a ' + (whole ? 'whole number' : 'number') + range + '.';
    if (!text || !isFinite(n)) return ask;
    if (whole && n % 1 !== 0) return ask;
    if (c.min != null && n < Number(c.min)) return ask;
    if (c.max != null && n > Number(c.max)) return ask;
    return null;
}

/* A dropdown shows its choices, and the stored value is always one of them. */
function paintOptions(sel, choices, value) {
    var want = value == null ? null : String(value);
    var found = false;
    choices.forEach(function (c) {
        var opt = el('option', null, c.label);
        opt.value = String(c.value);
        if (want !== null && opt.value === want) found = true;
        sel.appendChild(opt);
    });
    if (want !== null && want !== '' && choices.length && !found) {
        var extra = el('option', null, want);
        extra.value = want;
        sel.appendChild(extra);
    }
    if (want !== null) sel.value = want;
}

// ---------------------------------------------------------------- secret

function paintSecretRest(control, desc, value, flow) {
    empty(control);
    var fp = el('span', 'hr-setting-fingerprint', fingerprintSecret(value));
    fp.setAttribute('data-secret-fingerprint', '1');
    var replace = el('button', 'hr-setting-replace', 'Replace');
    replace.setAttribute('type', 'button');
    replace.setAttribute('data-secret-replace', '1');
    replace.setAttribute('aria-label', 'Replace ' + (desc.label || 'secret'));
    replace.addEventListener('click', function () {
        paintSecretReplace(control, desc, value, flow);
    });
    control.appendChild(fp);
    control.appendChild(replace);
}

function paintSecretReplace(control, desc, value, flow) {
    empty(control);
    var input = el('input', 'hr-setting-secret-input');
    input.setAttribute('type', 'password');
    input.setAttribute('autocomplete', 'off');
    input.setAttribute('aria-label', 'New ' + (desc.label || 'secret'));
    input.value = '';
    var saveBtn = el('button', 'hr-setting-replace', 'Save');
    saveBtn.setAttribute('type', 'button');
    saveBtn.setAttribute('data-secret-save', '1');
    saveBtn.setAttribute('aria-label', 'Save ' + (desc.label || 'secret'));
    var cancel = el('button', 'hr-setting-cancel', 'Cancel');
    cancel.setAttribute('type', 'button');
    cancel.setAttribute('data-secret-cancel', '1');
    cancel.addEventListener('click', function () {
        paintSecretRest(control, desc, value, flow);
    });
    saveBtn.addEventListener('click', function () {
        var typed = String(input.value || '').trim();
        var row = control.parentNode;
        if (!typed) {
            flow.markOutcome(row, { ok: false, error: 'Type or paste the key first.' }, desc);
            return;
        }
        saveBtn.disabled = true;
        applySetting(desc.id, typed).then(function (result) {
            input.value = '';
            typed = '';
            flow.markOutcome(row, result, desc);
            if (result && result.ok) {
                paintSecretRest(control, desc, { isSet: true }, flow);
                // A key gets no undo entry, so its toast offers no Undo (B2).
                showToast(desc.label + ' saved.', { noUndo: true });
                return;
            }
            saveBtn.disabled = false;
        });
    });
    control.appendChild(input);
    control.appendChild(saveBtn);
    control.appendChild(cancel);
}

function paintSecret(row, control, desc, value, flow) {
    paintSecretRest(control, desc, value, flow);
    if (isParked(desc)) {
        control.querySelectorAll('button').forEach(disableControl);
    }
}

// ---------------------------------------------------------------- the rest

function paintLocked(row, control) {
    var lock = el('i', 'ri-lock-line');
    lock.setAttribute('aria-hidden', 'true');
    control.appendChild(lock);
    control.appendChild(el('span', 'hr-setting-pill', 'Always on'));
}

function paintToggle(row, control, desc, value, flow) {
    var parked = isParked(desc);
    var saved = !!value;
    var sw = el('button', 'hr-setting-switch');
    sw.setAttribute('type', 'button');
    sw.setAttribute('role', 'switch');
    sw.setAttribute('aria-checked', saved ? 'true' : 'false');
    sw.setAttribute('aria-label', desc.label);
    if (parked) disableControl(sw);
    var show = function (v) { sw.setAttribute('aria-checked', v ? 'true' : 'false'); };
    sw.addEventListener('click', function () {
        if (parked || sw.disabled) return;
        var next = sw.getAttribute('aria-checked') !== 'true';
        show(next);
        flow.commit(row, desc, next, {
            show: show,
            onFail: function () { show(saved); },
            onSaved: function (v) { saved = !!v; }
        });
    });
    control.appendChild(sw);
}

var ACTIONS = {
    'speech.preview': function () {
        if (window.ReadAloud && typeof window.ReadAloud.preview === 'function') {
            window.ReadAloud.preview();
        }
    },
    'speech.copy-log': function (btn, control) {
        if (window.ReadAloudSettings && typeof window.ReadAloudSettings.copySpeechLog === 'function') {
            window.ReadAloudSettings.copySpeechLog(btn, control);
        }
    },
    // settingslift S7: Chats (settings-chats.js).
    'chat-history.export': exportChats,
    'chat-history.storage-cleanup': cleanUpChats
};

/* The button says its own short words ("Download") when the registry gives
 * them; its accessible name stays the row's full label. */
function paintAction(row, control, desc) {
    var parked = isParked(desc);
    var words = (desc.control && desc.control.button) || desc.label;
    var btn = el('button', 'hr-setting-action', words);
    btn.setAttribute('type', 'button');
    btn.setAttribute('aria-label', desc.label);
    if (parked) disableControl(btn);
    btn.addEventListener('click', function () {
        if (parked || btn.disabled) return;
        if (ACTIONS[desc.id]) ACTIONS[desc.id](btn, control, row, desc);
    });
    control.appendChild(btn);
}

/* A read-only fact with its own button (S7: where chats are saved). */
var READOUTS = { 'chat-history.location': paintLocation };

function paintReadout(row, control, desc) {
    if (READOUTS[desc.id]) READOUTS[desc.id](row, control, desc);
}

/* The device voice list, grouped by language, for speech.voice. */
function paintVoices(sel, value) {
    var ras = window.ReadAloudSettings;
    if (!ras) return;
    if (ras.isLanguageLevelDevice && ras.isLanguageLevelDevice()) {
        sel.setAttribute('aria-label', 'Language and voice');
    }
    if (typeof ras.populateVoiceSelect === 'function') {
        ras.populateVoiceSelect(sel, value);
        return;
    }
    if (typeof ras.voicesGrouped !== 'function') return;
    var grouped = ras.voicesGrouped();
    Object.keys(grouped).sort().forEach(function (lang) {
        var og = el('optgroup');
        og.setAttribute('label', lang);
        grouped[lang].forEach(function (voice) {
            var opt = el('option');
            opt.value = voice.voiceURI || voice.name || '';
            opt.textContent = ras.voiceDisplayName
                ? ras.voiceDisplayName(voice) : (voice.name || voice.voiceURI || 'Voice');
            if (opt.value === String(value || '')) opt.selected = true;
            og.appendChild(opt);
        });
        sel.appendChild(og);
    });
}

function paintSelect(row, control, desc, value, flow, info) {
    var parked = isParked(desc);
    var sel = el('select', 'hr-setting-select');
    sel.setAttribute('aria-label', desc.label);
    var choices = (desc.control && Array.isArray(desc.control.options) && desc.control.options.length)
        ? desc.control.options : (optionsFor(desc) || []);
    // S7: nothing stored yet means the default is in force, so show it (not
    // the first option: Text size read "Small" while "Default" applied).
    if (value == null && desc.defaultValue != null) value = desc.defaultValue;
    paintOptions(sel, choices, value);
    control.appendChild(sel);
    if (!choices.length && desc.id !== 'speech.voice' && !parked) {
        // No list to choose from: say so instead of offering an empty box.
        disableControl(sel);
        info.disabled = 'There is nothing to pick from here yet.';
    }
    if (desc.id === 'speech.voice') paintVoices(sel, value);
    if (parked) disableControl(sel);
    var saved = sel.value;
    var show = function (v) { sel.value = v; };
    sel.addEventListener('change', function () {
        if (parked || sel.disabled) return;
        flow.commit(row, desc, sel.value, {
            show: show,
            onFail: function () { show(saved); },
            onSaved: function (v) { saved = v; }
        });
    });
}

/* What a slider prints beside itself and says to a screen reader (S7). */
function sliderText(value, format) {
    var n = Number(value);
    if (!isFinite(n)) return String(value == null ? '' : value);
    if (format === 'times') return n.toFixed(1) + 'x';
    if (format === 'decimal') return n.toFixed(1);
    if (format === 'percent') return Math.round(n * 100) + '%';
    return String(n);
}

/* A number saves when the field is left; a slider saves on release (B1), so
 * a drag sends one write, not one per tick. Phone WebViews can drop the
 * release `change`, so pointerup / touchend send it too -- once per value.
 * settingslift S6: a row with `noLimit` (the time limits) adds its own
 * "No limit" switch; on, the number is emptied and off, and turning it
 * back off puts the shipped default back. */
function paintNumber(row, control, desc, value, flow) {
    var parked = isParked(desc);
    var type = desc.control.type;
    var slider = type === 'slider';
    var num = el('input', 'hr-setting-number');
    num.setAttribute('type', slider ? 'range' : 'number');
    num.setAttribute('aria-label', desc.label);
    /* Registry ctrl() carries min/max/step (speech rate 0.5-2, etc).
       Without these, <input type="range"> defaults to 0-100 and the
       spoken knobs look live while the utterance barely changes. */
    var c = desc.control || {};
    if (c.min != null) num.min = String(c.min);
    if (c.max != null) num.max = String(c.max);
    if (c.step != null) num.step = String(c.step);
    var limitless = !slider && !!desc.noLimit;
    var sw = null;
    var savedValue = value;
    if (value != null && value !== NO_LIMIT) num.value = String(value);
    if (parked) disableControl(num);
    var saved = num.value;
    var sent = saved;
    var printed = null;
    function print() {
        if (!printed) return;
        var words = sliderText(num.value, c.format);
        printed.textContent = words;
        num.setAttribute('aria-valuetext', words);
    }
    function setBounded(bounded) {
        if (!sw) return;
        sw.setAttribute('aria-checked', bounded ? 'false' : 'true');
        if (bounded && !parked) {
            num.disabled = false;
            num.removeAttribute('disabled');
            num.removeAttribute('aria-disabled');
        } else if (!bounded) {
            // An unbounded row shows no number: a greyed default would read as in force.
            num.value = '';
            disableControl(num);
        }
    }
    var show = function (v) {
        if (v === NO_LIMIT) { setBounded(false); return; }
        setBounded(true);
        num.value = v == null ? '' : String(v);
        print();
    };
    function commitValue() {
        if (parked || num.disabled) return;
        var typed = num.value;
        if (slider && typed === sent) return;
        var bad = slider ? null : numberProblem(typed, c);
        if (bad) {
            // C9: keep what was typed, save nothing, say what to type.
            num.setAttribute('aria-invalid', 'true');
            flow.markOutcome(row, { ok: false, error: bad }, desc);
            return;
        }
        num.removeAttribute('aria-invalid');
        sent = typed;
        var n = Number(typed);
        flow.commit(row, desc, isFinite(n) ? n : typed, {
            show: show,
            onFail: function () { show(saved); sent = saved; },
            onSaved: function (v) { saved = typed; savedValue = v; }
        });
    }
    num.addEventListener('change', commitValue);
    if (slider) {
        num.addEventListener('pointerup', commitValue);
        num.addEventListener('touchend', commitValue);
        num.addEventListener('input', print);
    }
    num.addEventListener('keydown', function (ev) {
        if (ev.key !== 'Escape' || num.value === saved) return;
        num.value = saved;
        print();
        num.removeAttribute('aria-invalid');
        if (ev.preventDefault) ev.preventDefault();
        if (ev.stopPropagation) ev.stopPropagation();
    });
    control.appendChild(num);
    if (slider) {
        // S7: a slider prints its value, and the printed value follows it.
        printed = el('output', 'hr-setting-slider-value');
        printed.setAttribute('data-slider-value', '1');
        printed.setAttribute('aria-hidden', 'true');
        control.appendChild(printed);
        print();
    }
    if (c.unit) control.appendChild(el('span', 'hr-setting-unit', c.unit));
    if (!limitless) return;
    sw = paintNoLimitSwitch(control, desc, parked, function (next) {
        num.removeAttribute('aria-invalid');
        show(next);
        flow.commit(row, desc, next, {
            show: show,
            onFail: function () { show(savedValue); },
            onSaved: function (v) {
                savedValue = v;
                if (v !== NO_LIMIT) { saved = v == null ? '' : String(v); sent = saved; }
            }
        });
    });
    setBounded(value !== NO_LIMIT);
}

/* settingslift S6: the "No limit" switch beside a time limit's number. On
 * means no limit; `onPick` gets what to save next (the shipped default when
 * the switch goes off, NO_LIMIT when it goes on). */
function paintNoLimitSwitch(control, desc, parked, onPick) {
    var wrap = el('span', 'hr-setting-nolimit');
    var said = el('span', 'hr-setting-nolimit-text', 'No limit');
    said.setAttribute('aria-hidden', 'true');
    var sw = el('button', 'hr-setting-switch');
    sw.setAttribute('type', 'button');
    sw.setAttribute('role', 'switch');
    sw.setAttribute('data-timeout-nolimit', '1');
    sw.setAttribute('aria-label', 'No limit for ' + desc.label);
    if (parked) disableControl(sw);
    sw.addEventListener('click', function () {
        if (parked || sw.disabled) return;
        onPick(sw.getAttribute('aria-checked') === 'true'
            ? (desc.defaultValue != null ? desc.defaultValue : null) : NO_LIMIT);
    });
    wrap.appendChild(said);
    wrap.appendChild(sw);
    control.appendChild(wrap);
    return sw;
}

/* A parked panel (or an unknown kind) shows its name on a switched-off button. */
/* settingslift S6: a choice of two or three short words is a row of buttons
 * (mockup v2 "How strict"), not a dropdown. A radio group by the ARIA pattern:
 * one tab stop on the chosen button; a click or an arrow key picks and saves. */
/* localvoice D1 amended: with no pick saved, "Read aloud with" shows what
 * reads now -- the PC voice once it is set up on this device -- and follows
 * the PC voice's status while the row is on screen. */
function engineShown(v) {
    if (v) return v;
    var pc = window.PcVoice;
    return pc && typeof pc.activeEngine === 'function' ? pc.activeEngine() : 'browser';
}

function followEngine(group, saved, show, view) {
    var pc = window.PcVoice;
    if (!pc || typeof pc.onChange !== 'function') return;
    var seen = false;
    var misses = 0;
    var off = pc.onChange(function () {
        if (group.isConnected === false && (seen || ++misses > 3)) { off(); return; }
        if (group.isConnected) seen = true;
        show(view(saved()));
    });
}

function paintSegmented(row, control, desc, value, flow) {
    var parked = isParked(desc);
    var choices = (desc.control && desc.control.options) || [];
    var group = el('div', 'hr-setting-segmented');
    group.setAttribute('role', 'radiogroup');
    group.setAttribute('aria-label', desc.label);
    var saved = value == null ? desc.defaultValue : value;
    var view = function (v) { return desc.id === 'speech.engine' ? engineShown(v) : v; };
    var buttons = choices.map(function (c) {
        var b = el('button', 'hr-setting-segment', c.label);
        b.setAttribute('type', 'button');
        b.setAttribute('role', 'radio');
        b.setAttribute('data-value', c.value);
        if (parked) disableControl(b);
        group.appendChild(b);
        return b;
    });
    var show = function (v) {
        buttons.forEach(function (b) {
            var on = b.getAttribute('data-value') === String(v);
            b.setAttribute('aria-checked', on ? 'true' : 'false');
            b.setAttribute('tabindex', on ? '0' : '-1');
        });
        if (!buttons.some(function (b) { return b.getAttribute('tabindex') === '0'; }) && buttons[0]) {
            buttons[0].setAttribute('tabindex', '0');
        }
    };
    show(view(saved));
    if (desc.id === 'speech.engine') followEngine(group, function () { return saved; }, show, view);
    var pick = function (b) {
        if (parked || b.disabled) return;
        var next = b.getAttribute('data-value');
        if (next === String(saved) && b.getAttribute('aria-checked') === 'true') return;
        show(next);
        flow.commit(row, desc, next, {
            show: show,
            onFail: function () { show(view(saved)); },
            onSaved: function (v) { saved = v; show(view(v)); }
        });
    };
    buttons.forEach(function (b, i) {
        b.addEventListener('click', function () { pick(b); });
        b.addEventListener('keydown', function (e) {
            var step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
            if (!step) return;
            e.preventDefault();
            var to = buttons[(i + step + buttons.length) % buttons.length];
            to.focus();
            pick(to);
        });
    });
    control.appendChild(group);
}

function paintParkedButton(row, control, desc) {
    if (!isParked(desc)) return;
    var btn = el('button', 'hr-setting-action', desc.label);
    btn.setAttribute('type', 'button');
    btn.setAttribute('aria-label', desc.label);
    disableControl(btn);
    control.appendChild(btn);
}

var PAINTERS = {
    locked: paintLocked,
    secret: paintSecret,
    toggle: paintToggle,
    action: paintAction,
    select: paintSelect,
    segmented: paintSegmented,
    number: paintNumber,
    slider: paintNumber,
    readout: paintReadout
};

/* Draw the row's control. Returns info ({disabled: reason} when the control
 * cannot be used here); the row paints that reason. */
function paintControl(row, desc, opts, flow) {
    var control = el('div', 'hr-setting-control');
    control.appendChild(el('span', 'hr-setting-reset-slot'));
    var info = {};
    var type = (desc.control && desc.control.type) || 'toggle';
    if (desc.kind === 'locked') type = 'locked';
    var value = opts && Object.prototype.hasOwnProperty.call(opts, 'value') ? opts.value : null;
    var painter = PAINTERS[type] || paintParkedButton;
    painter(row, control, desc, value, flow, info);
    row.appendChild(control);
    return info;
}

export { paintControl, fingerprintSecret, numberProblem, sliderText };
