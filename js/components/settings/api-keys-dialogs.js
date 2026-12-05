/*
 * The questions the API keys list asks (settingslift S4, spec C6 + C8):
 * Add a key, Rename, Replace key, Remove -- all on the one Settings dialog
 * (settings-dialog.js), never a browser box and never an inline form.
 *
 * Add a key, the beginner's first form (plan S4 ruling): the key first,
 * hidden while typed with a Show button; the provider picked from what was
 * pasted (and said so); a NAME, required, because a key is saved to the list
 * under it; "Where to get a key" for the chosen provider. The key goes to
 * the server once and is never shown again -- the list shows at most its
 * last four, after the provider's label when the key has one (preview()).
 */
'use strict';

import { form, confirm as askConfirm } from './settings-dialog.js';
import { NAME_CAP } from './settings-dialog-fields.js';
import { KEY_PROVIDERS, providerOf, labelOf, labelFor, withArticle, post, isGone, prefixOf } from './api-keys-shared.js';
import { openGuideAt } from './provider-guide.js';
import { failureOf } from './provider-guide-data.js';

var ADD_URL = '/api/agents/keys/add';
var RENAME_URL = '/api/agents/keys/rename';
var REPLACE_URL = '/api/agents/keys/replace';
var REMOVE_URL = '/api/agents/keys/remove';

/* What a pasted key starts with -> its provider: the server's table
 * (server/api_key_prefixes.json, handed over with the key list -- see
 * prefixOf in api-keys-shared.js). An unknown shape picks nothing, never a
 * guess. */
function guessProvider(value) {
    var hit = prefixOf(value);
    return hit ? hit.provider : '';
}

/* Replace (minor 5): a pasted key whose prefix belongs to ANOTHER provider is
 * refused on the field; an unrecognised prefix is allowed. */
function wrongProvider(value, key) {
    var hit = prefixOf(value);
    if (!hit || !key.provider || hit.provider === key.provider
            || (hit.also || []).indexOf(key.provider) !== -1) return null;   // no provider: nothing to compare
    return 'This looks like ' + withArticle(labelOf(hit.provider)) + ' key; this entry is for ' + labelFor(key) + '.';
}

function failure(answer) {
    var err = new Error((answer.body && answer.body.error) || 'Something went wrong. Nothing was changed.');
    if (answer.body && answer.body.field) err.field = answer.body.field;
    if (answer.body && answer.body.kind !== undefined) err.kind = answer.body.kind;
    return err;
}

function whereLine(id) {
    var p = providerOf(id);
    return p ? { href: p.where, text: 'Where to get a key from ' + p.label } : null;
}

/* Resolves {saved: key} | {duplicate: {id, name}} | null (cancelled). */
function askAddKey(opts) {
    opts = opts || {};
    var outcome = null;
    var start = opts.provider || '';
    var link = whereLine(start) || { href: KEY_PROVIDERS[0].where, text: 'Where to get a key' };
    return form({
        kind: 'keys',
        title: 'Add an API key',
        message: 'Paste a key from your provider\'s website. It stays on this PC. Afterwards at most '
            + 'its last four characters are shown, after the provider\'s label if the key starts with one.',
        confirmLabel: 'Add key',
        busyLabel: 'Adding...',
        hint: 'Esc cancels, Enter adds',
        fields: [
            {
                name: 'api_key', label: 'Key', type: 'password', required: true, reveal: true,
                placeholder: 'Paste the key',
                onInput: function (value, ctx) {
                    var guess = guessProvider(value);
                    if (!guess) return;
                    ctx.set('provider', guess);
                    ctx.hint('provider', 'Looks like ' + withArticle(labelOf(guess))
                        + ' key, so the provider is picked for you.');
                    ctx.link('provider', whereLine(guess));
                }
            },
            {
                name: 'provider', label: 'Provider', type: 'select', required: true, value: start,
                options: [{ value: '', label: 'Choose a provider' }].concat(KEY_PROVIDERS.map(function (p) {
                    return { value: p.id, label: p.label };
                })),
                link: link,
                onInput: function (value, ctx) {
                    ctx.link('provider', whereLine(value) || link);
                },
                validate: function (v) { return v ? null : 'Choose the provider this key is from.'; }
            },
            {
                name: 'name', label: 'Name', required: true, maxLength: NAME_CAP,
                placeholder: 'For example Work or Personal',
                hint: 'A name tells your keys apart when a model asks which one to use.',
                validate: function (v) { return v ? null : 'Give the key a name, like Work or Personal.'; }
            }
        ],
        action: function (values) {
            return post(ADD_URL, { provider: values.provider, name: values.name, api_key: values.api_key })
                .then(function (answer) {
                    if (answer.status === 200) { outcome = { saved: answer.body.key }; return; }
                    if (answer.status === 409 && answer.body.duplicate) {
                        outcome = { duplicate: answer.body.duplicate };
                        return;   // the dialog closes; the list selects the saved key
                    }
                    var err = failure(answer);
                    // a key the provider's shape turns down: its setup guide on the
                    // page opens at the step that fixes it (quietly: this dialog
                    // says the words, and the guide is there when it closes)
                    var at = failureOf(err.field, answer.status, err.kind);
                    if (at) openGuideAt(values.provider, at, { quiet: true, scroll: true });
                    throw err;
                });
        }
    }).then(function (values) {
        return values ? outcome : null;
    });
}

/* Rename, Replace and Remove resolve {done: true} (Replace: {saved: key}),
 * {gone: true} when another window already removed or replaced the key (the
 * dialog closes; the list reloads and says so), or null when cancelled. */
function outcomeOf(gone, extra) {
    return function (values) {
        if (gone.yes) return { gone: true };
        return values ? extra() : null;
    };
}

function askRename(key) {
    var gone = { yes: false };
    return form({
        kind: 'keys',
        title: 'Rename the ' + key.name + ' key',
        confirmLabel: 'Rename',
        busyLabel: 'Renaming...',
        fields: [{ name: 'name', label: 'Name', required: true, maxLength: NAME_CAP, value: key.name,
            validate: function (v) { return v ? null : 'Give the key a name.'; } }],
        action: function (values) {
            return post(RENAME_URL, { id: key.id, name: values.name }).then(function (answer) {
                if (isGone(answer)) { gone.yes = true; return; }
                if (answer.status !== 200) throw failure(answer);
            });
        }
    }).then(outcomeOf(gone, function () { return { done: true }; }));
}

function askReplace(key) {
    var saved = null;
    var gone = { yes: false };
    return form({
        kind: 'keys',
        title: 'Replace the ' + key.name + ' key',
        message: 'Paste the new key. Every model that used the old one uses the new one, and the '
            + 'name stays ' + key.name + '.',
        confirmLabel: 'Replace key',
        busyLabel: 'Replacing...',
        fields: [{ name: 'api_key', label: 'New key', type: 'password', required: true, reveal: true,
            placeholder: 'Paste the new key', link: whereLine(key.provider),
            validate: function (v) { return wrongProvider(v, key); } }],
        action: function (values) {
            return post(REPLACE_URL, { id: key.id, api_key: values.api_key }).then(function (answer) {
                if (isGone(answer)) { gone.yes = true; return; }
                if (answer.status !== 200) {
                    var err = failure(answer);
                    // about the key only when the server says so: a named field, or a
                    // refusal of what was pasted (400 / 409); anything else is Retry
                    if (!err.field && (answer.status === 400 || answer.status === 409)) err.field = 'api_key';
                    throw err;
                }
                saved = answer.body.key;
            });
        }
    }).then(outcomeOf(gone, function () { return { saved: saved }; }));
}

function listNames(names) {
    if (names.length <= 1) return names.join('');
    return names.slice(0, -1).join(', ') + ' and ' + names[names.length - 1];
}

function removeConsequence(key) {
    var names = key.agent_names || [];
    var who = labelFor(key);
    if (!names.length) return 'No model uses this key. It is deleted from this PC.';
    return listNames(names) + (names.length === 1 ? ' uses' : ' use') + ' this key. '
        + (names.length === 1 ? 'It stops' : 'They stop') + ' working until you add a new ' + who + ' key.';
}

function askRemove(key) {
    var gone = { yes: false };
    return askConfirm({
        kind: 'keys',
        danger: true,
        title: 'Remove the ' + key.name + ' key?',
        consequence: removeConsequence(key),
        confirmLabel: 'Remove key',
        busyLabel: 'Removing...',
        action: function () {
            return post(REMOVE_URL, { id: key.id }).then(function (answer) {
                if (isGone(answer)) { gone.yes = true; return; }
                if (answer.status !== 200) throw failure(answer);
            });
        }
    }).then(outcomeOf(gone, function () { return { done: true }; }));
}

export {
    askAddKey, askRename, askReplace, askRemove, guessProvider, wrongProvider, removeConsequence, ADD_URL
};
