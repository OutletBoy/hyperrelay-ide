/*
 * roster-defaults.js -- the two main controls of a model's "Defaults for
 * <model>" panel (settingslift S5): Effort (spec C14) and Longest reply.
 *
 * What each offers comes from the server, never a copy here:
 *   GET /api/engine-rebuild/agent-capabilities/roster-defaults?provider=&model=
 *   -> { display_name, effort: {wired, levels, default, key?, reason?},
 *        longest_reply: {wired, model_max, floor, model_max_known, unknown_cap} }
 * (server/engine_rebuild/roster_defaults.py). The Rebuild request reads the
 * same functions, so the marked default is the level a new chat runs at.
 *
 * Saving writes a value only when the person chose one: an untouched Effort
 * or Longest reply keeps following the model's default, and Reset returns to
 * following it (the keys are written as undefined, which drops them from the
 * saved parameters -- roster-edit merges over the old ones). Each painter sets
 * row._hrRead(out), which roster-knobs.readKnobValues calls.
 */
'use strict';

import { pill } from './settings-status.js';

const DEFAULTS_URL = '/api/engine-rebuild/agent-capabilities/roster-defaults';

const LEVEL_LABEL = Object.freeze({
    minimal: 'Minimal', low: 'Low', medium: 'Medium', high: 'High', xhigh: 'Extra high', max: 'Max'
});

const LEVEL_MEANING = Object.freeze({
    minimal: 'Minimal: the least thinking. Fastest, for simple tasks.',
    low: 'Low: fastest and cheapest. Some loss of quality on hard tasks.',
    medium: 'Medium: balanced. Good answers without spending every token.',
    high: 'High: thinks as much as the task needs.',
    xhigh: 'Extra high: for the hardest work. Slower, and uses more of your plan.',
    max: 'Max: the most thinking. Slowest, and uses the most of your plan.'
});

const PRICE_LINE = 'No price difference is shown: the provider does not publish one.';
/* reasonday-d4: a model with no levels says why, in the server's reason word. */
const EFFORT_NONE = Object.freeze({
    none: 'This model has no thinking setting.',
    budget: 'This model thinks by a token budget, not a level, so there is no level to choose here.',
    refused: 'The provider refused a thinking level for this model, so none is offered.'
});
const EFFORT_UNLOADED = 'The effort choices could not be loaded. Close this and open the model again.';
const WORDS_PER_TOKEN = 0.75;
/* Used only when the server did not say (roster_defaults.LONGEST_REPLY_FLOOR). */
const REPLY_FLOOR_FALLBACK = 256;
// modelsense-floor attempt 4 (fix 5): a failed defaults request is said as
// such -- never a limit guessed from elsewhere -- and the saved choice stays.
const REPLY_UNLOADED = 'The reply limit for this model could not be loaded. Your saved choice is kept as it is.';
const REPLY_MODES = Object.freeze([
    { mode: 'auto', label: 'Automatic' },
    { mode: 'max', label: 'Max' },
    { mode: 'custom', label: 'Custom' }
]);

function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
}

function show(node, on) {
    node.hidden = !on;
    if (on) node.removeAttribute('hidden');
    else node.setAttribute('hidden', 'true');
}

function hasOwn(obj, key) {
    return Object.prototype.hasOwnProperty.call(obj || {}, key);
}

function fmt(n) {
    return Number(n).toLocaleString('en-US');
}

/* 128000 tokens -> "about 96,000 words" (rounded, never falsely exact). */
function wordsFor(tokens) {
    var w = tokens * WORDS_PER_TOKEN;
    var step = w >= 1000 ? 100 : 10;
    return 'about ' + fmt(Math.max(step, Math.round(w / step) * step)) + ' words';
}

async function fetchRosterDefaults(provider, model) {
    if (!provider || !model) return null;
    try {
        var resp = await fetch(DEFAULTS_URL + '?provider=' + encodeURIComponent(provider)
            + '&model=' + encodeURIComponent(model));
        return resp.ok ? await resp.json() : null;
    } catch (err) {
        return null;
    }
}

/* A segmented control (radiogroup): arrows move, click or Space chooses. */
function segmented(label, items, attr, onPick) {
    var seg = el('div', 'hr-roster-seg');
    seg.setAttribute('role', 'radiogroup');
    seg.setAttribute('aria-label', label);
    var buttons = items.map(function (item) {
        var b = el('button', 'hr-roster-seg-btn', item.label);
        b.setAttribute('type', 'button');
        b.setAttribute('role', 'radio');
        b.setAttribute(attr, item.value);
        b.setAttribute('aria-checked', 'false');
        b.setAttribute('tabindex', '-1');
        b.addEventListener('click', function () { onPick(item.value, true); });
        b.addEventListener('keydown', function (ev) {
            var i = buttons.indexOf(b);
            var next = -1;
            if (ev.key === 'ArrowRight' || ev.key === 'ArrowDown') next = (i + 1) % buttons.length;
            if (ev.key === 'ArrowLeft' || ev.key === 'ArrowUp') next = (i - 1 + buttons.length) % buttons.length;
            if (next < 0) return;
            if (ev.preventDefault) ev.preventDefault();
            onPick(items[next].value, true);
            if (typeof buttons[next].focus === 'function') buttons[next].focus();
        });
        seg.appendChild(b);
        return b;
    });
    return {
        node: seg,
        select: function (value) {
            buttons.forEach(function (b) {
                var on = b.getAttribute(attr) === value;
                b.setAttribute('aria-checked', on ? 'true' : 'false');
                b.setAttribute('tabindex', on ? '0' : '-1');
            });
        }
    };
}

function headFor(row, label, help) {
    var head = el('div', 'hr-roster-knob-head');
    var lab = el('div', 'hr-roster-knob-label', label);
    head.appendChild(lab);
    row.appendChild(head);
    var h = el('p', 'hr-roster-knob-help', help);
    h.setAttribute('data-knob-help', '1');
    row.appendChild(h);
    return lab;
}

function resetButton(label, onReset) {
    var btn = el('button', 'hr-roster-knob-reset', 'Reset');
    btn.setAttribute('type', 'button');
    btn.setAttribute('data-knob-reset', '1');
    btn.setAttribute('aria-label', 'Reset ' + label + ' to the model default');
    btn.addEventListener('click', onReset);
    return btn;
}

function live(row, text) {
    var node = row.querySelector('[data-knob-live]');
    if (!node) {
        node = el('span', 'hr-roster-sr');
        node.setAttribute('data-knob-live', '1');
        node.setAttribute('aria-live', 'polite');
        row.appendChild(node);
    }
    node.textContent = text;
}

/* Mark a row as not in use yet: a Coming soon pill and one plain line. */
function parkRow(row, line) {
    row.setAttribute('data-knob-parked', '1');
    var lab = row.querySelector('.hr-roster-knob-label');
    if (lab) lab.appendChild(pill('later', 'Coming soon', 'hr-roster-knob-pill'));
    var note = el('p', 'hr-roster-knob-parked', line);
    note.setAttribute('data-knob-parked-note', '1');
    row.appendChild(note);
}

/* ---- Effort (C14) ------------------------------------------------------------ */

function paintEffort(row, values, defaults) {
    var lab = headFor(row, 'Effort', 'How hard the model thinks before it answers.');
    var eff = defaults && defaults.effort;
    if (!eff) {
        var miss = el('p', 'hr-roster-knob-parked', EFFORT_UNLOADED);
        miss.setAttribute('data-effort-unloaded', '1');
        row.appendChild(miss);
        return;
    }
    if (!eff.wired || !Array.isArray(eff.levels) || !eff.levels.length) {
        var none = el('p', 'hr-roster-knob-parked', EFFORT_NONE[eff.reason] || EFFORT_NONE.none);
        none.setAttribute('data-effort-none', eff.reason || 'none');
        row.appendChild(none);
        return;
    }
    row.setAttribute('data-effort-wired', '1');
    var def = eff.default;
    var name = defaults.display_name || 'this model';
    lab.appendChild(pill('tag', 'Default for ' + name + ': ' + labelOf(def),
        'hr-roster-knob-pill'));
    var changed = pill('tag', 'Changed', 'hr-roster-knob-pill');
    changed.setAttribute('data-knob-changed', '1');
    lab.appendChild(changed);

    // The saved word the request reads (reasonday-d4): reasoning_effort when
    // the model offers it, else the server-named key (a Gemini's thinking_level,
    // which its chat-box chips write too). A pick saves under that key.
    var key = eff.key || 'reasoning_effort';
    var saved = savedWord(values, eff.levels, key);
    var state = { level: saved || def };
    state.explicit = !!saved;

    var ctrl = el('div', 'hr-roster-knob-ctrl');
    var seg = segmented('Effort', eff.levels.map(function (lv) {
        return { value: lv, label: labelOf(lv) };
    }), 'data-effort-level', pick);
    seg.node.setAttribute('data-effort-seg', '1');
    seg.node.setAttribute('data-knob-input', '1');
    var defBtn = seg.node.querySelector('[data-effort-level="' + def + '"]');
    if (defBtn) {
        defBtn.setAttribute('data-effort-default', '1');
        defBtn.setAttribute('title', 'The default for ' + name);
    }
    ctrl.appendChild(seg.node);
    var reset = resetButton('Effort', function () {
        pick(def, false);
        live(row, 'Effort follows the model default again: ' + labelOf(def) + '.');
    });
    ctrl.appendChild(reset);
    row.appendChild(ctrl);

    var meaning = el('p', 'hr-roster-knob-meaning');
    meaning.setAttribute('data-effort-meaning', '1');
    meaning.setAttribute('aria-live', 'polite');
    row.appendChild(meaning);
    var price = el('p', 'hr-roster-knob-help hr-roster-knob-small', PRICE_LINE);
    price.setAttribute('data-effort-price', '1');
    row.appendChild(price);

    function pick(level, explicit) {
        state.level = level;
        state.explicit = explicit;
        seg.select(level);
        meaning.textContent = LEVEL_MEANING[level] || '';
        var differs = explicit && level !== def;
        show(changed, differs);
        show(reset, differs);
    }
    pick(state.level, state.explicit);
    row._hrRead = function (out) {
        // undefined drops the key from the saved JSON: follow the model.
        out[key] = state.explicit ? state.level : undefined;
        // reasoning_effort would win over the other key, so the panel's own
        // choice replaces it.
        if (key !== 'reasoning_effort') out.reasoning_effort = undefined;
    };
}

function labelOf(level) {
    return LEVEL_LABEL[level] || String(level || '');
}

/* The saved level the request runs at: reasoning_effort first, then the
 * server-named key; only a level this model offers counts. */
function savedWord(values, levels, key) {
    var names = key === 'reasoning_effort' ? [key] : ['reasoning_effort', key];
    for (var i = 0; i < names.length; i++) {
        var raw = values && values[names[i]];
        var word = typeof raw === 'string' ? raw.trim().toLowerCase() : '';
        if (word && levels.indexOf(word) >= 0) return word;
    }
    return '';
}

/* ---- Longest reply --------------------------------------------------------- */

/* No answer from the defaults route: say so, write nothing (no _hrRead, no
 * input: the saved value is kept), and offer Try again when the panel knows
 * how to ask again (manifest.reload_roster_defaults, set by loadKnobPanel). */
function paintReplyUnloaded(row, values, manifest) {
    var miss = el('p', 'hr-roster-knob-parked', REPLY_UNLOADED);
    miss.setAttribute('data-reply-unloaded', '1');
    miss.setAttribute('aria-live', 'polite');
    row.appendChild(miss);
    var reload = manifest && manifest.reload_roster_defaults;
    if (typeof reload !== 'function') return;
    var retry = el('button', 'hr-roster-knob-reset', 'Try again');
    retry.setAttribute('type', 'button');
    retry.setAttribute('data-reply-retry', '1');
    retry.setAttribute('aria-label', 'Try loading the reply limit again');
    retry.addEventListener('click', async function () {
        retry.disabled = true;
        miss.textContent = 'Loading the reply limit...';
        var got = await reload();
        if (got && got.longest_reply) {
            manifest.roster_defaults = got;
            while (row.firstChild) row.removeChild(row.firstChild);
            paintLongestReply(row, values, manifest, got);
            return;
        }
        miss.textContent = REPLY_UNLOADED;
        retry.disabled = false;
    });
    row.appendChild(retry);
}

function paintLongestReply(row, values, manifest, defaults) {
    var name = (defaults && defaults.display_name) || 'this model';
    headFor(row, 'Longest reply', 'The most ' + name + ' may write in one answer.');
    var lr = defaults && defaults.longest_reply;
    if (!lr) {
        paintReplyUnloaded(row, values, manifest);
        return;
    }
    var modelMax = Number(lr.model_max || 0);
    // An unknown reply limit (modelsense-floor attempt 3): modelMax is only the
    // Custom box's bound, never a limit to quote; unknownCap is what the request
    // carries without a Custom choice (null = no cap, the provider's own default).
    var limitKnown = !(lr && lr.model_max_known === false);
    var unknownCap = lr && typeof lr.unknown_cap === 'number' ? lr.unknown_cap : null;
    if (!modelMax) {
        parkRow(row, 'The reply limit for this model is not known yet.');
        return;
    }
    var savedMode = values.max_tokens_mode;
    var state = {
        mode: savedMode === 'max' || savedMode === 'custom' ? savedMode : 'auto',
        explicit: savedMode === 'auto' || savedMode === 'max' || savedMode === 'custom'
    };
    var floor = Math.min(Number((lr && lr.floor) || REPLY_FLOOR_FALLBACK), modelMax);
    var savedNum = Number(values.max_tokens);
    var startNum = state.mode === 'custom' && savedNum >= floor ? savedNum : Math.min(8192, modelMax);

    var ctrl = el('div', 'hr-roster-knob-ctrl');
    var seg = segmented('Longest reply', REPLY_MODES.map(function (m) {
        return { value: m.mode, label: m.label };
    }), 'data-reply-mode', pick);
    seg.node.setAttribute('data-reply-seg', '1');
    ctrl.appendChild(seg.node);
    var numBox = el('label', 'hr-roster-reply-num');
    var input = el('input', 'hr-roster-knob-input');
    input.setAttribute('type', 'number');
    input.setAttribute('min', String(floor));
    input.setAttribute('max', String(modelMax));
    input.setAttribute('step', '1');
    input.setAttribute('data-reply-custom', '1');
    input.setAttribute('data-knob-input', '1');
    input.setAttribute('aria-label', 'Longest reply in tokens');
    input.value = String(startNum);
    numBox.appendChild(input);
    numBox.appendChild(el('span', 'hr-roster-knob-unit', 'tokens'));
    ctrl.appendChild(numBox);
    var reset = resetButton('Longest reply', function () {
        pick('auto', false);
        live(row, 'Longest reply is Automatic again.');
    });
    ctrl.appendChild(reset);
    row.appendChild(ctrl);
    var help = el('p', 'hr-roster-knob-meaning');
    help.setAttribute('data-reply-help', '1');
    help.setAttribute('aria-live', 'polite');
    row.appendChild(help);

    function customValue() {
        var n = Number(input.value);
        return isFinite(n) && Math.floor(n) === n && n >= floor && n <= modelMax ? n : null;
    }
    function unknownLine(label) {
        if (unknownCap == null) {
            return label + ': ' + name + ' has no published reply limit, so HyperRelay sends no limit'
                + ' and the provider\'s own default applies.';
        }
        return label + ': ' + name + ' has no published reply limit. This provider needs one, so HyperRelay'
            + ' asks for up to ' + fmt(unknownCap) + ' tokens, ' + wordsFor(unknownCap) + '.';
    }
    function describe() {
        var limit = fmt(modelMax) + ' tokens, ' + wordsFor(modelMax);
        row.removeAttribute('data-invalid');
        if (!limitKnown && state.mode !== 'custom') {
            help.textContent = unknownLine(state.mode === 'max' ? 'Max' : 'Automatic');
        } else if (state.mode === 'auto') {
            help.textContent = 'Automatic: HyperRelay picks the length. Today that is the model\'s own limit, up to '
                + limit + '.';
        } else if (state.mode === 'max') {
            help.textContent = 'Max: up to ' + limit + ', the model\'s own limit.';
        } else if (customValue() == null) {
            row.setAttribute('data-invalid', '1');
            help.textContent = 'Enter a whole number from ' + fmt(floor) + ' to ' + fmt(modelMax)
                + '. Fewer than ' + fmt(floor) + ' tokens is too short for a useful answer.';
        } else {
            help.textContent = 'Up to ' + fmt(customValue()) + ' tokens, ' + wordsFor(customValue()) + '.';
        }
    }
    function pick(mode, explicit) {
        state.mode = mode;
        state.explicit = explicit;
        seg.select(mode);
        show(numBox, mode === 'custom');
        show(reset, explicit && mode !== 'auto');
        describe();
    }
    input.addEventListener('input', describe);
    input.addEventListener('change', describe);
    pick(state.mode, state.explicit);
    row._hrRead = function (out) {
        // undefined drops both keys from the saved JSON: Automatic again.
        if (!state.explicit) {
            out.max_tokens_mode = undefined;
            out.max_tokens = undefined;
            return;
        }
        out.max_tokens_mode = state.mode;
        if (state.mode === 'custom') {
            var n = customValue();
            out.max_tokens = n == null ? modelMax : n;
        } else {
            out.max_tokens = undefined;
        }
    };
    row._hrInvalid = function () { return state.mode === 'custom' && customValue() == null; };
}

export {
    fetchRosterDefaults,
    paintEffort,
    paintLongestReply,
    parkRow,
    wordsFor,
    LEVEL_LABEL,
    PRICE_LINE,
    DEFAULTS_URL
};
