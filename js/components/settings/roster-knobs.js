/*
 * Roster knob catalog -- which per-model settings render, and when.
 * Gated by the model's capability manifest (preview / profile payload).
 *
 * settingslift S5: the panel is a model's DEFAULTS for new chats. Effort and
 * Longest reply lead (roster-defaults.js paints them from the server's
 * roster-defaults route); every other knob folds under More options. A knob
 * the Rebuild request does not read yet is `parked`: it shows Coming soon and
 * its saved value, cannot be changed, and is never written on save -- a live
 * control that does nothing is not shown (the affordance rule).
 */
'use strict';

import { paintEffort, paintLongestReply, parkRow, fetchRosterDefaults } from './roster-defaults.js';
import { nextId } from './settings-status.js';

var PREVIEW_URL = '/api/engine-rebuild/agent-capabilities/preview';
var PARKED_LINE = 'Coming soon. HyperRelay does not use this setting yet.';

function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
}

function empty(node) {
    if (!node) return;
    while (node.children && node.children.length) node.removeChild(node.children[0]);
}

function hasOwn(obj, key) {
    return Object.prototype.hasOwnProperty.call(obj || {}, key);
}

function thinkingAlias(manifest) {
    manifest = manifest || {};
    return !!(manifest.supports_reasoning_effort
        || manifest.supports_thinking_config
        || manifest.supports_extended_thinking
        || manifest.thinking_supported
        || manifest.effort_supported);
}

function temperatureAlias(manifest) {
    manifest = manifest || {};
    if (hasOwn(manifest, 'temperature_max')) {
        return manifest.temperature_max != null;
    }
    return false;
}

function maxTokensAlias(manifest) {
    manifest = manifest || {};
    if (hasOwn(manifest, 'max_output_tokens')) {
        return manifest.max_output_tokens != null;
    }
    return false;
}

const ROSTER_KNOBS = Object.freeze([
    // aimakeup-d: sent with every message (server/engine_rebuild/sampling.py).
    // Empty = the model's own default, and nothing is sent.
    {
        id: 'temperature',
        label: 'Temperature',
        help: 'How random the next token is. Lower is more certain. Leave empty for the model\'s own.',
        flag: 'temperature_supported',
        alias: temperatureAlias,
        type: 'number',
        min: 0,
        max: 2,
        step: 0.1,
        defaultValue: null,
        defaultLabel: 'the model\'s own',
        path: 'temperature'
    },
    {
        id: 'top_p',
        label: 'Top-p',
        help: 'Nucleus sampling. 1 keeps the full distribution. A model that takes only one'
            + ' of the two gets your Temperature.',
        flag: 'top_p_supported',
        alias: temperatureAlias, // no top-p axis: it goes where temperature goes
        type: 'number',
        min: 0,
        max: 1,
        step: 0.01,
        defaultValue: null,
        defaultLabel: 'the model\'s own',
        path: 'top_p'
    },
    {
        id: 'max_tokens',
        label: 'Longest reply',
        help: 'The most the model may write in one answer.',
        flag: 'max_output_tokens_supported',
        alias: maxTokensAlias,
        type: 'number',
        min: 1,
        max: 200000,
        step: 1,
        defaultValue: 8192,
        path: 'max_tokens',
        primary: true,
        paint: 'reply'
    },
    {
        id: 'thinking',
        label: 'Effort',
        help: 'How hard the model thinks before it answers.',
        flag: 'thinking_supported',
        orAlias: true,
        alias: thinkingAlias,
        type: 'select',
        // The levels and the default are the model's own, served by the
        // roster-defaults route (roster-defaults.js); none are copied here.
        path: 'reasoning_effort',
        primary: true,
        paint: 'effort'
    },
    {
        id: 'context_window',
        label: 'Context window',
        help: 'Tokens the model can see. Override only if you know the real window.',
        flag: 'context_window_supported',
        alias: function (m) {
            if (hasOwn(m, 'context_window')) return m.context_window != null;
            return m.context_window_supported !== false;
        },
        type: 'context',
        defaultValue: 128000,
        path: 'context_window_override',
        parked: true
    },
    {
        id: 'streaming',
        label: 'Streaming',
        help: 'Show tokens as they arrive.',
        flag: 'streaming_supported',
        type: 'toggle',
        defaultValue: true,
        path: 'streaming',
        defaultSupported: true,
        parked: true
    },
    {
        id: 'tool_use',
        label: 'Tool use',
        help: 'Let the model call tools.',
        flag: 'tool_calling',
        type: 'toggle',
        defaultValue: true,
        path: 'tool_use',
        defaultSupported: true,
        parked: true
    },
    {
        id: 'request_timeout',
        label: 'Request timeout',
        help: 'Seconds to wait for a response before giving up.',
        flag: 'timeout_supported',
        type: 'number',
        min: 1,
        max: 600,
        step: 1,
        defaultValue: 120,
        path: 'request_timeout',
        unit: 's',
        defaultSupported: true,
        parked: true
    },
    // aimakeup b2: the parked "Custom instructions" knob is retired; its words run as
    // the System prompt layer (makeup-panel, Persona), which shows any saved ones.
    {
        id: 'stop_sequences',
        label: 'Stop sequences',
        help: 'Comma-separated strings that end the response.',
        flag: 'stop_sequences_supported',
        type: 'text',
        defaultValue: '',
        path: 'stop_sequences',
        defaultSupported: true,
        parked: true
    },
    {
        id: 'seed',
        label: 'Seed',
        help: 'Fixes sampling for repeatable runs when the provider allows it.',
        flag: 'seed_supported',
        type: 'number',
        min: 0,
        max: 2147483647,
        step: 1,
        defaultValue: null,
        path: 'seed',
        defaultSupported: true,
        parked: true
    }
]);

function isSupported(knob, manifest) {
    manifest = manifest || {};
    if (knob.orAlias && typeof knob.alias === 'function') {
        return !!knob.alias(manifest);
    }
    if (hasOwn(manifest, knob.flag)) {
        return !!manifest[knob.flag];
    }
    if (typeof knob.alias === 'function') {
        return !!knob.alias(manifest);
    }
    return knob.defaultSupported !== false;
}

function knobsForManifest(manifest) {
    return ROSTER_KNOBS.filter(function (knob) {
        return isSupported(knob, manifest);
    });
}

function knobMax(knob, manifest) {
    if (knob.id === 'temperature' && manifest && manifest.temperature_max != null) {
        return Number(manifest.temperature_max);
    }
    return knob.max;
}

function currentValue(knob, values, manifest) {
    values = values || {};
    if (hasOwn(values, knob.path)) return values[knob.path];
    if (hasOwn(values, knob.id)) return values[knob.id];
    if (knob.id === 'context_window' && manifest && manifest.context_window != null) {
        return manifest.context_window;
    }
    if (knob.id === 'max_tokens' && manifest && manifest.max_output_tokens != null) {
        return manifest.max_output_tokens;
    }
    return knob.defaultValue;
}

function setInvalid(row, on, message) {
    if (on) {
        row.setAttribute('data-invalid', '1');
        var err = row.querySelector('[data-knob-error]');
        if (!err) {
            err = el('div', 'hr-roster-knob-error');
            err.setAttribute('data-knob-error', '1');
            row.appendChild(err);
        }
        err.textContent = message || 'This value is out of range.';
    } else {
        row.removeAttribute('data-invalid');
        var gone = row.querySelector('[data-knob-error]');
        if (gone && gone.parentNode) gone.parentNode.removeChild(gone);
    }
}

function validateNumber(knob, raw, manifest) {
    if (raw == null || raw === '') {
        return { ok: knob.defaultValue == null, message: 'Required.' };
    }
    var n = Number(raw);
    if (!isFinite(n)) return { ok: false, message: 'Enter a number.' };
    var min = knob.min;
    var max = knobMax(knob, manifest);
    if (min != null && n < min) return { ok: false, message: 'Minimum is ' + min + '.' };
    if (max != null && n > max) return { ok: false, message: 'Maximum is ' + max + '.' };
    return { ok: true, value: n };
}

function paintReset(row, knob, applyDefault) {
    var btn = el('button', 'hr-roster-knob-reset', 'Reset');
    btn.setAttribute('type', 'button');
    btn.setAttribute('data-knob-reset', '1');
    btn.setAttribute('aria-label', 'Reset ' + knob.label + ' to default');
    btn.addEventListener('click', function () {
        applyDefault();
        setInvalid(row, false);
        announce(row, knob.label + ' reset to default.');
    });
    return btn;
}

function announce(row, text) {
    var live = row.querySelector('[data-knob-live]');
    if (!live) {
        live = el('span', 'hr-roster-sr');
        live.setAttribute('data-knob-live', '1');
        live.setAttribute('aria-live', 'polite');
        row.appendChild(live);
    }
    live.textContent = text || '';
}

function paintHead(row, knob, manifest) {
    var head = el('div', 'hr-roster-knob-head');
    head.appendChild(el('div', 'hr-roster-knob-label', knob.label));
    var def = el('div', 'hr-roster-knob-default', 'Default: ' + (knob.defaultLabel
        || (knob.defaultValue == null ? 'unset' : String(knob.defaultValue))));
    def.setAttribute('data-knob-default', '1');
    head.appendChild(def);
    var help = el('p', 'hr-roster-knob-help', knob.help);
    help.setAttribute('data-knob-help', '1');
    row.appendChild(head);
    row.appendChild(help);
}

function paintNumber(row, knob, values, manifest) {
    var input = el('input', 'hr-roster-knob-input');
    input.setAttribute('type', 'number');
    input.setAttribute('data-knob-input', '1');
    input.setAttribute('aria-label', knob.label);
    if (knob.min != null) input.setAttribute('min', String(knob.min));
    var max = knobMax(knob, manifest);
    if (max != null) input.setAttribute('max', String(max));
    if (knob.step != null) input.setAttribute('step', String(knob.step));
    if (knob.defaultLabel) input.setAttribute('placeholder', 'Model default');
    var cur = currentValue(knob, values, manifest);
    if (cur != null) input.value = String(cur);
    input.addEventListener('change', function () {
        var result = validateNumber(knob, input.value, manifest);
        setInvalid(row, !result.ok, result.message);
    });
    var rowCtrl = el('div', 'hr-roster-knob-ctrl');
    rowCtrl.appendChild(input);
    if (knob.unit) rowCtrl.appendChild(el('span', 'hr-roster-knob-unit', knob.unit));
    rowCtrl.appendChild(paintReset(row, knob, function () {
        input.value = knob.defaultValue == null ? '' : String(knob.defaultValue);
        fireChange(input);
    }));
    row.appendChild(rowCtrl);
}

function fireChange(node) {
    node.dispatchEvent({
        type: 'change',
        target: node,
        preventDefault: function () {},
        stopPropagation: function () {}
    });
}

function paintToggle(row, knob, values) {
    var cur = currentValue(knob, values, {});
    var sw = el('button', 'hr-roster-knob-switch');
    sw.setAttribute('type', 'button');
    sw.setAttribute('role', 'switch');
    sw.setAttribute('data-knob-input', '1');
    sw.setAttribute('aria-label', knob.label);
    sw.setAttribute('aria-checked', cur ? 'true' : 'false');
    sw.addEventListener('click', function () {
        var next = sw.getAttribute('aria-checked') !== 'true';
        sw.setAttribute('aria-checked', next ? 'true' : 'false');
    });
    var rowCtrl = el('div', 'hr-roster-knob-ctrl');
    rowCtrl.appendChild(sw);
    rowCtrl.appendChild(paintReset(row, knob, function () {
        sw.setAttribute('aria-checked', knob.defaultValue ? 'true' : 'false');
    }));
    row.appendChild(rowCtrl);
}

function paintSelect(row, knob, values) {
    var sel = el('select', 'hr-roster-knob-select');
    sel.setAttribute('data-knob-input', '1');
    sel.setAttribute('aria-label', knob.label);
    (knob.options || []).forEach(function (opt) {
        var o = el('option');
        o.value = opt.value;
        o.setAttribute('value', opt.value);
        o.textContent = opt.label;
        sel.appendChild(o);
    });
    var cur = currentValue(knob, values, {});
    if (cur != null) sel.value = String(cur);
    var rowCtrl = el('div', 'hr-roster-knob-ctrl');
    rowCtrl.appendChild(sel);
    rowCtrl.appendChild(paintReset(row, knob, function () {
        sel.value = String(knob.defaultValue);
        fireChange(sel);
    }));
    row.appendChild(rowCtrl);
}

function paintText(row, knob, values) {
    var input = el('textarea', 'hr-roster-knob-text');
    input.setAttribute('data-knob-input', '1');
    input.setAttribute('aria-label', knob.label);
    var cur = currentValue(knob, values, {});
    input.value = cur == null ? '' : String(cur);
    var rowCtrl = el('div', 'hr-roster-knob-ctrl');
    rowCtrl.appendChild(input);
    rowCtrl.appendChild(paintReset(row, knob, function () {
        input.value = knob.defaultValue == null ? '' : String(knob.defaultValue);
        fireChange(input);
    }));
    row.appendChild(rowCtrl);
}

function paintContext(row, knob, values, manifest) {
    var input = el('input', 'hr-roster-knob-input');
    input.setAttribute('type', 'number');
    input.setAttribute('data-knob-input', '1');
    input.setAttribute('aria-label', knob.label);
    input.disabled = true;
    input.setAttribute('disabled', 'true');
    var cur = currentValue(knob, values, manifest);
    if (cur != null) input.value = String(cur);
    var toggle = el('button', 'hr-roster-knob-override', 'Override');
    toggle.setAttribute('type', 'button');
    toggle.setAttribute('data-knob-override', '1');
    toggle.setAttribute('aria-pressed', 'false');
    toggle.addEventListener('click', function () {
        input.disabled = false;
        input.removeAttribute('disabled');
        toggle.setAttribute('aria-pressed', 'true');
        var warn = row.querySelector('[data-knob-warn]');
        if (!warn) {
            warn = el('p', 'hr-roster-knob-warn',
                'Override with care. A wrong window can truncate context or waste tokens.');
            warn.setAttribute('data-knob-warn', '1');
            row.appendChild(warn);
        }
        announce(row, 'Context window override enabled.');
    });
    var rowCtrl = el('div', 'hr-roster-knob-ctrl');
    rowCtrl.appendChild(input);
    rowCtrl.appendChild(toggle);
    rowCtrl.appendChild(paintReset(row, knob, function () {
        var manifestVal = manifest && manifest.context_window != null
            ? manifest.context_window
            : knob.defaultValue;
        input.value = String(manifestVal);
        input.disabled = true;
        input.setAttribute('disabled', 'true');
        toggle.setAttribute('aria-pressed', 'false');
        var warn = row.querySelector('[data-knob-warn]');
        if (warn && warn.parentNode) warn.parentNode.removeChild(warn);
    }));
    row.appendChild(rowCtrl);
}

/* A parked knob: its saved value stays visible, nothing can change it. */
function parkKnob(row, knob) {
    ['[data-knob-reset]', '[data-knob-override]', '[data-knob-default]'].forEach(function (sel) {
        var n = row.querySelector(sel);
        while (n) {
            if (n.parentNode) n.parentNode.removeChild(n);
            var again = row.querySelector(sel);
            n = again === n ? null : again;
        }
    });
    var input = row.querySelector('[data-knob-input]');
    if (input) {
        input.disabled = true;
        input.setAttribute('disabled', 'true');
    }
    // A parked switch is drawn grey (CSS); its saved state is said as a word.
    if (input && input.getAttribute('role') === 'switch' && input.parentNode) {
        var on = input.getAttribute('aria-checked') === 'true';
        var word = el('span', 'hr-roster-knob-state', on ? 'On' : 'Off');
        word.setAttribute('data-knob-state', on ? 'on' : 'off');
        input.parentNode.appendChild(word); // Reset is gone: it lands beside the switch
    }
    parkRow(row, knob.parkedLine || PARKED_LINE);
}

function paintKnob(host, knob, values, manifest) {
    var row = el('div', 'hr-roster-knob');
    row.setAttribute('data-knob', knob.id);
    if (knob.paint === 'effort') {
        paintEffort(row, values, manifest.roster_defaults);
    } else if (knob.paint === 'reply') {
        paintLongestReply(row, values, manifest, manifest.roster_defaults);
    } else {
        paintHead(row, knob, manifest);
        if (knob.type === 'toggle') paintToggle(row, knob, values);
        else if (knob.type === 'select') paintSelect(row, knob, values);
        else if (knob.type === 'text') paintText(row, knob, values);
        else if (knob.type === 'context') paintContext(row, knob, values, manifest);
        else paintNumber(row, knob, values, manifest);
        if (knob.parked) parkKnob(row, knob);
    }
    host.appendChild(row);
    return row;
}

/* C15: the rare knobs behind one "More options" button, closed at first. */
function paintMoreFold(host, knobs, values, manifest) {
    var bodyId = nextId('hr-knob-more');
    var btn = el('button', 'hr-settings-more hr-roster-knob-more');
    btn.setAttribute('type', 'button');
    btn.setAttribute('data-knob-more', '1');
    btn.setAttribute('aria-expanded', 'false');
    btn.setAttribute('aria-controls', bodyId);
    var chev = el('i', 'ri-arrow-right-s-line hr-settings-more-chev');
    chev.setAttribute('aria-hidden', 'true');
    btn.appendChild(chev);
    var text = el('span', 'hr-settings-more-text');
    var title = el('span', 'hr-settings-more-title', 'More options');
    text.appendChild(title);
    var allParked = knobs.every(function (k) { return k.parked; });
    text.appendChild(el('span', 'hr-settings-more-help',
        allParked ? 'Rarely needed. These are coming soon.' : 'Rarely needed settings.'));
    btn.appendChild(text);
    btn.appendChild(el('span', 'hr-settings-more-count',
        knobs.length + ' more setting' + (knobs.length === 1 ? '' : 's')));
    var body = el('div', 'hr-settings-more-body hr-roster-knob-more-body');
    body.setAttribute('id', bodyId);
    body.setAttribute('data-knob-more-body', '1');
    body.hidden = true;
    body.setAttribute('hidden', 'true');
    knobs.forEach(function (knob) { paintKnob(body, knob, values, manifest); });
    btn.addEventListener('click', function () {
        var open = btn.getAttribute('aria-expanded') !== 'true';
        btn.setAttribute('aria-expanded', open ? 'true' : 'false');
        title.textContent = open ? 'Fewer options' : 'More options';
        body.hidden = !open;
        if (open) body.removeAttribute('hidden');
        else body.setAttribute('hidden', 'true');
    });
    host.appendChild(btn);
    host.appendChild(body);
}

function renderKnobPanel(host, manifest, values) {
    empty(host);
    manifest = manifest || {};
    values = values || {};
    var shown = knobsForManifest(manifest);
    // Effort first, then Longest reply (mockup-v2's order), whatever the catalog order.
    shown.filter(function (k) { return k.primary; }).sort(function (a, b) {
        return (a.paint === 'effort' ? 0 : 1) - (b.paint === 'effort' ? 0 : 1);
    }).forEach(function (knob) {
        paintKnob(host, knob, values, manifest);
    });
    var rest = shown.filter(function (k) { return !k.primary; });
    if (rest.length) paintMoreFold(host, rest, values, manifest);
    return host;
}

/* Fetch what the panel needs for one model, then paint it. */
async function loadKnobPanel(host, provider, model, values) {
    var fallback = { max_output_tokens: 8192 };
    var got = await Promise.all([
        fetch(PREVIEW_URL + '?provider=' + encodeURIComponent(provider || '')
            + '&model=' + encodeURIComponent(model || ''))
            .then(function (r) { return r.ok ? r.json() : fallback; })
            .catch(function () { return fallback; }),
        fetchRosterDefaults(provider, model)
    ]);
    var manifest = Object.assign({}, got[0] || fallback, {
        roster_defaults: got[1],
        reload_roster_defaults: function () { return fetchRosterDefaults(provider, model); }
    });
    renderKnobPanel(host, manifest, values || {});
    return manifest;
}

function knobRows(host) {
    if (!host || !host.querySelectorAll) return [];
    return ROSTER_KNOBS.map(function (knob) {
        return { knob: knob, row: host.querySelector('[data-knob="' + knob.id + '"]') };
    }).filter(function (x) { return !!x.row; });
}

/* True when a shown value cannot be saved (the row says why). */
function knobsInvalid(host) {
    return knobRows(host).some(function (x) {
        if (x.row.getAttribute('data-knob-parked') === '1') return false;
        return typeof x.row._hrInvalid === 'function' ? x.row._hrInvalid()
            : x.row.getAttribute('data-invalid') === '1';
    });
}

/* The values to save. A key set to undefined is dropped from the saved JSON:
 * "follow the model's default". Parked knobs are never written. */
function readKnobValues(host) {
    var out = {};
    knobRows(host).forEach(function (x) {
        var knob = x.knob;
        var row = x.row;
        if (row.getAttribute('data-knob-parked') === '1') return;
        if (typeof row._hrRead === 'function') {
            row._hrRead(out);
            return;
        }
        var input = row.querySelector('[data-knob-input]');
        if (!input) return;
        if (knob.type === 'toggle') {
            out[knob.path] = input.getAttribute('aria-checked') === 'true';
        } else if (knob.type === 'number' && knob.defaultValue == null
            && String(input.value == null ? '' : input.value).trim() === '') {
            out[knob.path] = undefined; // empty: the model's own default, nothing sent
        } else if (knob.type === 'number' || knob.type === 'context') {
            var n = Number(input.value);
            out[knob.path] = isFinite(n) ? n : input.value;
        } else {
            out[knob.path] = input.value;
        }
    });
    return out;
}

const api = {
    ROSTER_KNOBS: ROSTER_KNOBS,
    knobsForManifest: knobsForManifest,
    isSupported: isSupported,
    renderKnobPanel: renderKnobPanel,
    loadKnobPanel: loadKnobPanel,
    readKnobValues: readKnobValues,
    knobsInvalid: knobsInvalid
};

if (typeof window !== 'undefined') {
    window.RosterKnobs = api;
}

export {
    ROSTER_KNOBS,
    knobsForManifest,
    isSupported,
    renderKnobPanel,
    loadKnobPanel,
    readKnobValues,
    knobsInvalid
};
