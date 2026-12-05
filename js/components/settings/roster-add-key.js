/*
 * Step 2 of "Add a model": which API key (settingslift S4, plan S4 ruling:
 * "a model picks from the saved keys that fit its provider, or Add a new key").
 *
 * The saved keys are read fresh each time a provider is chosen, so a key added
 * a minute ago is offered -- through the shared timed read, so a list that
 * never answers falls back to the keys already known. Options are valued by the key's id in the key list
 * (server/api_key_store.py) and labelled by its NAME; the key itself never
 * reaches the page. One saved key for the provider is chosen for the person.
 *
 * "Add a new key" saves to the same list as Settings > API keys
 * (POST /api/agents/keys/add): it needs a name, and a key already saved is
 * named and selected instead ("This key is already saved as Work -- pick it
 * from the list."). The typed key leaves the page as soon as it is sent.
 *
 * keypool-b2a: the provider's KEY POOLS follow its keys, each labelled
 * "<name> -- key pool, N keys" (data-key-kind="pool"); choosing one saves the
 * model with {api_key_pool} instead of {api_key_id}.
 */
'use strict';

import { keysChanged, fetchKeyList, GONE_WORDS } from './api-keys-shared.js';

var ADD_URL = '/api/agents/keys/add';
var ADD_NEW_KEY = '__new__';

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

function option(value, label) {
    var o = el('option');
    o.value = value;
    o.setAttribute('value', value);
    o.textContent = label;
    return o;
}

function show(node, on) {
    if (!node) return;
    node.hidden = !on;
    if (on) node.removeAttribute('hidden');
    else node.setAttribute('hidden', 'true');
}

function toast(text) {
    if (window.SettingsUndo && typeof window.SettingsUndo.showToast === 'function') {
        // A key save pushes no undo entry, so an Undo would undo another setting.
        window.SettingsUndo.showToast(text, { noUndo: true });
    }
}

function duplicateText(name) {
    return 'This key is already saved as ' + name + ' -- pick it from the list.';
}

/* The shared timed read (api-keys-shared.js): null when it failed or gave up. */
async function fetchKeys() {
    try {
        return await fetchKeyList();
    } catch (err) {
        return null;
    }
}

/* keypool-b2a: a key pool in the list (GET /api/agents/keys, kind "pool"). */
function isPool(k) {
    return !!k && k.kind === 'pool';
}

function poolLabel(k) {
    var n = Number(k.count) || 0;
    return (k.name || 'Key pool') + ' -- key pool, ' + n + (n === 1 ? ' key' : ' keys');
}

/* Is the chosen option a key pool? (the add and edit steps read it) */
function poolChosen(select) {
    if (!select || !select.options || select.selectedIndex < 0) return false;
    var o = select.options[select.selectedIndex];
    return !!o && o.getAttribute('data-key-kind') === 'pool';
}

/* Saved keys for one provider, labelled by name, valued by key id; then that
 * provider's key pools, each labelled as a pool. */
function paintKeySelect(select, keys, provider) {
    if (!select) return select;
    empty(select);
    select.appendChild(option('', 'Choose a key'));
    var fits = (keys || []).filter(function (k) {
        return k && k.id && (!provider || k.provider === provider);
    });
    fits.filter(function (k) { return !isPool(k); }).forEach(function (k) {
        select.appendChild(option(k.id, k.name || 'Saved key'));
    });
    fits.filter(isPool).forEach(function (k) {
        var o = option(k.id, poolLabel(k));
        o.setAttribute('data-key-kind', 'pool');
        select.appendChild(o);
    });
    select.appendChild(option(ADD_NEW_KEY, 'Add a new key'));
    return select;
}

function paintKeyStep(box, keys) {
    var sel = el('select', 'hr-roster-select');
    sel.setAttribute('data-add-key-select', '1');
    sel.setAttribute('aria-label', 'API key');
    paintKeySelect(sel, keys, '');
    box.appendChild(sel);
    var note = el('p', 'hr-roster-field-help hr-roster-key-note');
    note.setAttribute('data-add-key-note', '1');
    note.setAttribute('role', 'status');
    show(note, false);
    box.appendChild(note);
    var inline = el('div', 'hr-roster-new-key');
    show(inline, false);
    var value = el('input', 'hr-roster-input');
    value.setAttribute('type', 'password');
    value.setAttribute('data-add-key-value', '1');
    value.setAttribute('aria-label', 'Key');
    value.setAttribute('placeholder', 'Paste the key');
    value.setAttribute('autocomplete', 'new-password');
    value.setAttribute('spellcheck', 'false');
    value.setAttribute('data-lpignore', 'true');
    var name = el('input', 'hr-roster-input');
    name.setAttribute('data-add-key-name', '1');
    name.setAttribute('aria-label', 'Key name');
    name.setAttribute('placeholder', 'Name, for example Work or Personal');
    var save = el('button', 'hr-roster-btn', 'Save key');
    save.setAttribute('type', 'button');
    save.setAttribute('data-add-key-save', '1');
    inline.appendChild(value);
    inline.appendChild(name);
    inline.appendChild(save);
    box.appendChild(inline);
    return { box: box, select: sel, inline: inline, name: name, value: value, save: save, note: note };
}

function say(parts, text) {
    parts.note.textContent = text || '';
    show(parts.note, !!text);
}

/* Paint the provider's keys and put back what the person chose meanwhile
 * (parts.chosen): "Add a new key", a saved key still in the list, or a key
 * saved in this step (kept even when the list was read before the save).
 * A saved key the list no longer has was removed in another window: it is
 * let go, and the note says so. Nobody chose: one key is chosen for them. */
function paintChoices(parts, keys, provider) {
    paintKeySelect(parts.select, keys, provider);
    var chosen = parts.chosen;
    var has = chosen && parts.select.querySelector('option[value="' + chosen.id + '"]');
    if (chosen && !has && chosen.saved) {
        parts.select.insertBefore(option(chosen.id, chosen.label),
            parts.select.querySelector('option[value="' + ADD_NEW_KEY + '"]'));
        has = true;
    }
    if (chosen && has) {
        parts.select.value = chosen.id;
        return;
    }
    if (chosen) {
        parts.chosen = null;
        say(parts, GONE_WORDS);
    }
    var opts = parts.select.querySelectorAll('option');
    parts.select.value = opts.length === 3 ? opts[1].value : '';
}

/* Choose a provider: offer at once the keys already known for it -- never
 * another provider's -- marked aria-busy while the saved keys are read again;
 * then the fresh list, keeping what the person chose meanwhile. Only the
 * NEWEST ask paints: switching provider twice, an older, slower answer is
 * dropped, so the picker never offers another provider's keys. */
async function refreshKeyChoices(parts, provider, fallback) {
    var ask = (parts.keysAsk || 0) + 1;
    parts.keysAsk = ask;
    parts.chosen = null;   // a new provider: nothing chosen for it yet
    say(parts, '');
    show(parts.inline, false);
    paintChoices(parts, parts.knownKeys || fallback || [], provider);
    parts.select.setAttribute('aria-busy', 'true');
    var keys = await fetchKeys();
    if (parts.keysAsk !== ask) return;   // the person chose again since this asked
    parts.select.removeAttribute('aria-busy');
    if (keys) parts.knownKeys = keys;
    paintChoices(parts, keys || parts.knownKeys || fallback || [], provider);
}

function pick(parts, key) {
    if (!parts.select.querySelector('option[value="' + key.id + '"]')) {
        var tail = parts.select.querySelector('option[value="' + ADD_NEW_KEY + '"]');
        parts.select.insertBefore(option(key.id, key.name), tail);
    }
    parts.select.value = key.id;
    parts.chosen = { id: key.id, label: key.name, saved: true };
    show(parts.inline, false);
    parts.name.value = '';
}

/* Save the typed key to the list. Resolves the chosen key id, or '' when it
 * was refused (the note says why and the typed key stays for a retry). */
async function saveInlineKey(parts, provider) {
    var secret = parts.value.value.trim();
    var keyName = (parts.name.value || '').trim();
    if (!secret) {
        say(parts, 'Paste the key first.');
        return '';
    }
    if (!keyName) {
        say(parts, 'Give the key a name, like Work or Personal.');
        parts.name.focus();
        return '';
    }
    parts.save.disabled = true;
    var answer;
    try {
        var res = await fetch(ADD_URL, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ provider: provider, name: keyName, api_key: secret })
        });
        answer = { status: res.status, body: await res.json().catch(function () { return {}; }) };
    } catch (err) {
        answer = { status: 0, body: { error: 'HyperRelay did not answer. Check that it is still running.' } };
    }
    parts.save.disabled = false;
    if (answer.status === 200 && answer.body.key) {
        parts.value.value = '';
        pick(parts, answer.body.key);
        say(parts, '');
        toast('Saved the key "' + answer.body.key.name + '".');
        keysChanged();   // this tab's key list and model list, and the other tabs
        // a new key may list models the saved ones did not: the model step asks again
        parts.box.dispatchEvent(new CustomEvent('hr:key-saved'));
        return answer.body.key.id;
    }
    if (answer.status === 409 && answer.body.duplicate) {
        parts.value.value = '';
        pick(parts, answer.body.duplicate);
        say(parts, duplicateText(answer.body.duplicate.name));
        return answer.body.duplicate.id;
    }
    say(parts, answer.body.error || 'The key was not saved. Try again.');
    return '';
}

/* For the model's save: {api_key_id}, {api_key_pool} (a key pool),
 * {} (no key needed), or {error}. */
async function keyChoice(parts, provider, needsKey) {
    var v = parts.select.value;
    if (v && poolChosen(parts.select)) return { api_key_pool: v };
    if (v === ADD_NEW_KEY) {
        if (!parts.value.value.trim()) {
            return needsKey ? { error: 'Paste the key and give it a name, or choose a saved one.' } : {};
        }
        var id = await saveInlineKey(parts, provider);
        return id ? { api_key_id: id } : { error: 'Save the new key first -- it is marked above.' };
    }
    if (v) return { api_key_id: v };
    return needsKey ? { error: 'Choose a key for this provider, or add a new one.' } : {};
}

function bindKeyStep(parts, providerSel) {
    parts.select.addEventListener('change', function () {
        var fresh = parts.select.value === ADD_NEW_KEY;
        var at = parts.select.selectedIndex;
        var shown = at >= 0 && parts.select.options ? parts.select.options[at] : null;
        parts.chosen = parts.select.value
            ? { id: parts.select.value, label: shown ? shown.textContent : '', saved: false } : null;
        say(parts, '');
        show(parts.inline, fresh);
        if (fresh && typeof parts.value.focus === 'function') parts.value.focus();
    });
    parts.save.addEventListener('click', function () {
        saveInlineKey(parts, providerSel.value);
    });
}

export { paintKeySelect, paintKeyStep, refreshKeyChoices, bindKeyStep, keyChoice, saveInlineKey, ADD_NEW_KEY,
    poolChosen, isPool, poolLabel };
