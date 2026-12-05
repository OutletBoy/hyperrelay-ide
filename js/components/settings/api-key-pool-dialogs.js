/*
 * api-key-pool-dialogs.js -- keypool-b2a: every question the API keys page
 * asks about a KEY POOL, on the one Settings dialog (settings-dialog.js):
 * Make a key pool, Add a key, Rename (the pool or one key), Remove a key,
 * Delete the pool. Every write goes to the key-pool routes
 * (server/routes/agent_key_pools.py); no key ever comes back.
 *
 * Plan: docs/PLANS/ide-seats-in-the-loop/2026-10-28-keypool-b2a-pools-on-the-keys-page.md (items 2-4)
 * Guide: docs/Master-Project-Guide/rebuild/frontend/api-key-pool.md
 *
 * THE WORDS ARE THE SERVER'S. A refusal is shown where it belongs -- on the
 * field the server names (`field`), else on the dialog's own line -- in the
 * server's own sentence; nothing here keeps a second copy. The dialog stays
 * open with everything typed (the key too) until the write is made; a network
 * failure says HyperRelay did not answer (api-keys-shared.js post()).
 *
 * Every ask resolves:
 *   {answer: <the route's 200 body>}   made / changed (pool, version, note?)
 *   {gone: <the server's sentence>}    the pool or key went on another device
 *                                      (404): the dialog closes, the list re-reads
 *   {inUse: true}                      Delete only: the server says a model uses
 *                                      the pool (409); said, nothing deleted
 *   {failed: <words>}                  Delete only: HyperRelay could not be asked
 *                                      whether a model uses it; nothing sent
 *   null                               cancelled
 */
'use strict';

import { form, confirm as askConfirm, notice as askNotice } from './settings-dialog.js';
import { post, prefixOf, fetchPoolList, poolReadWords, NO_ANSWER } from './api-keys-shared.js';
import { NAME_CAP } from './settings-dialog-fields.js';
import { openGuideAt } from './provider-guide.js';
import { failureOf, newPoolGuide } from './provider-guide-data.js';

var BASE = '/api/key-pools';
var GOOGLE_STORE = { google: true, vertex: true };

function failure(answer) {
    var body = answer.body || {};
    var err = new Error(body.error || 'Something went wrong. Nothing was changed.');
    if (body.field) err.field = body.field;
    if (body.kind !== undefined) err.kind = body.kind;   // why (agent_key_pools.py REFUSAL_KINDS)
    err.status = answer.status;
    return err;
}

/* A refusal a setup step fixes (a key turned down, a project needed): that
 * provider's guide on the page opens at the step, quietly -- this dialog says
 * the words, and the guide is there when it closes. A passing refusal (no
 * answer, a provider HyperRelay cannot check yet: err.kind) opens nothing. */
function openGuideFor(err, provider) {
    var at = err ? failureOf(err.field, err.status, err.kind) : '';
    if (at && provider) openGuideAt(provider, at, { quiet: true, scroll: true });
    return err;
}

function del(url) {
    return fetch(url, { method: 'DELETE' }).then(function (res) {
        return res.json().then(function (data) {
            return { status: res.status, body: data || {} };
        }, function () { return { status: res.status, body: {} }; });
    }, function () {
        return { status: 0, body: { error: NO_ANSWER } };
    });
}

/* One write: 200 -> outcome.answer; 404 -> outcome.gone (the dialog closes);
 * anything else -> thrown, shown in place. */
function settle(outcome) {
    return function (answer) {
        if (answer.status === 200) { outcome.answer = answer.body; return; }
        if (answer.status === 404) { outcome.gone = (answer.body && answer.body.error) || ''; return; }
        throw failure(answer);
    };
}

function finish(outcome) {
    return function (values) {
        if (outcome.gone !== undefined) return { gone: outcome.gone };
        return values && outcome.answer ? { answer: outcome.answer } : null;
    };
}

function dialogRow(name) {
    var root = typeof document !== 'undefined' ? document.getElementById('modal-root') : null;
    return root ? root.querySelector('[data-set-dialog] [data-dialog-field-row="' + name + '"]') : null;
}

function dialogField(name) {
    var row = dialogRow(name);
    return row ? row.querySelector('[data-dialog-field]') : null;
}

function showRow(name, on) {
    var row = dialogRow(name);
    if (row) row.hidden = !on;
}

/* A refusal about the project: its box is shown first, so the dialog can
 * put the server's words there and focus it. */
function revealFor(err) {
    if (err && err.field === 'vertex_project') showRow('vertex_project', true);
    return err;
}

/* Could Google own this key? Then the first key of a new pool may be a Google
 * Cloud key and needs the project box. A key another provider's prefix names
 * (the server's own prefix table) cannot; an unknown shape may. */
function mayBeGoogle(value) {
    var v = String(value || '').trim();
    if (!v) return false;
    var hit = prefixOf(v);
    return !hit || !!GOOGLE_STORE[hit.provider];
}

var PROJECT_FIELD = {
    name: 'vertex_project', label: 'Google Cloud project', placeholder: 'my-project-123',
    hint: 'Google Vertex AI keys only: the project the key belongs to.'
};

var KEY_NAME_FIELD = {
    name: 'key_name', maxLength: NAME_CAP, label: 'Key name (optional)',
    placeholder: 'For example Laptop or Second account',
    hint: 'Tells the keys of this pool apart.'
};

/* Not `required`: an empty key is refused by the server, in its words ("Paste the key."). */
function keyField(label) {
    return { name: 'api_key', label: label || 'Key', type: 'password', reveal: true,
        placeholder: 'Paste the key' };
}

/* Make a key pool: a name, the first key (its project when it is a Google
 * Cloud key), an optional key name, and the notice with a box the person
 * ticks. The box starts unticked; the server refuses an unticked box in its
 * own words, on the box. */
function askMakePool(opts) {
    opts = opts || {};
    var outcome = {};
    var dialog = form({
        kind: 'keys',
        title: 'Make a key pool',
        message: 'A pool holds several keys from one provider. A model on the pool uses one key at a '
            + 'time and moves to the next only when a key hits a limit.',
        confirmLabel: 'Make the pool',
        busyLabel: 'Checking the key...',
        hint: 'Esc cancels, Enter makes the pool',
        fields: [
            { name: 'name', label: 'Pool name', placeholder: 'For example Work Google', maxLength: NAME_CAP },
            Object.assign(keyField('First key'), {
                onInput: function (value) { showRow('vertex_project', mayBeGoogle(value)); }
            }),
            PROJECT_FIELD,
            KEY_NAME_FIELD,
            { name: 'terms_accepted', label: 'You have read this and accept it', type: 'checkbox',
                hint: opts.terms || '' }
        ],
        action: function (values) {
            var box = dialogField('terms_accepted');
            var body = { name: values.name, api_key: values.api_key, terms_accepted: !!(box && box.checked) };
            var project = dialogRow('vertex_project');
            if (values.vertex_project && project && !project.hidden) body.vertex_project = values.vertex_project;
            if (values.key_name) body.key_name = values.key_name;
            // A key whose start names ONE provider (the server's prefix table) is
            // checked with that provider, so a refusal names it; any other shape
            // is left to the server's detector (an AIza key fits two Google APIs).
            var shape = prefixOf(values.api_key);
            if (shape && !(shape.also || []).length) body.provider = shape.provider;
            return post(BASE + '/create', body).then(settle(outcome)).catch(function (err) {
                throw openGuideFor(revealFor(err), newPoolGuide(err && err.field, shape ? shape.provider : ''));
            });
        }
    }).then(finish(outcome));
    showRow('vertex_project', false);
    return dialog;
}

function askAddPoolKey(pool) {
    var outcome = {};
    var vertex = pool.provider === 'vertex';
    var fields = [keyField('Key')];
    if (vertex) fields.push(PROJECT_FIELD);
    fields.push(KEY_NAME_FIELD);
    return form({
        kind: 'keys',
        title: 'Add a key to ' + pool.name,
        message: 'Paste another ' + (pool.provider_label || 'provider') + ' key. HyperRelay checks it with '
            + (pool.provider_label || 'the provider') + ' only, then adds it at the end of the pool.',
        confirmLabel: 'Add key',
        busyLabel: 'Checking the key...',
        hint: 'Esc cancels, Enter adds',
        fields: fields,
        action: function (values) {
            var body = { pool_id: pool.id, api_key: values.api_key };
            if (vertex && values.vertex_project) body.vertex_project = values.vertex_project;
            if (values.key_name) body.key_name = values.key_name;
            return post(BASE + '/add-key', body).then(settle(outcome)).catch(function (err) {
                throw openGuideFor(err, pool.provider);
            });
        }
    }).then(finish(outcome));
}

/* Rename the pool (member omitted) or one of its keys. */
function askRenamePool(pool, member) {
    var outcome = {};
    return form({
        kind: 'keys',
        title: member ? 'Rename the key ' + member.name : 'Rename ' + pool.name,
        confirmLabel: 'Rename',
        busyLabel: 'Renaming...',
        fields: [{ name: 'name', label: 'Name', value: member ? member.name : pool.name, maxLength: NAME_CAP }],
        action: function (values) {
            var body = { pool_id: pool.id, name: values.name };
            if (member) body.member_id = member.id;
            return post(BASE + '/rename', body).then(settle(outcome));
        }
    }).then(finish(outcome));
}

function listNames(names) {
    if (names.length <= 1) return names.join('');
    return names.slice(0, -1).join(', ') + ' and ' + names[names.length - 1];
}

function removeConsequence(pool, member) {
    var users = (pool.used_by || []).map(function (u) { return u.name; });
    if ((pool.members || []).length <= 1) {
        return 'The pool has no keys left until you add one'
            + (users.length ? ', so ' + listNames(users) + (users.length === 1 ? ' stops' : ' stop')
                + ' working until then.' : '.');
    }
    return (member.name || 'This key') + ' leaves the pool and is deleted from this PC. The other keys stay.';
}

function askRemovePoolKey(pool, member) {
    var outcome = {};
    return askConfirm({
        kind: 'keys',
        danger: true,
        title: 'Remove ' + (member.name || 'this key') + ' from ' + pool.name + '?',
        consequence: removeConsequence(pool, member),
        confirmLabel: 'Remove key',
        busyLabel: 'Removing...',
        action: function () {
            return del(BASE + '/' + encodeURIComponent(pool.id) + '/keys/' + encodeURIComponent(member.id))
                .then(settle(outcome));
        }
    }).then(function (ok) { return finish(outcome)(ok ? {} : null); });
}

/* What the confirm says: it opens only for a pool no model uses. */
function deleteConsequence(pool) {
    var n = (pool.members || []).length;
    return 'No model uses this pool. ' + (n === 1 ? 'Its key is' : 'Its ' + n + ' keys are')
        + ' deleted from this PC.';
}

/* fix round 1 (design check): a pool a model uses cannot be deleted, so it
 * is never offered as a red "Delete pool" that can only be refused: a
 * one-button notice says so, in the server's own sentence (its 409). */
function inUseNotice(pool, sentence) {
    return askNotice({
        kind: 'keys',
        title: pool.name + ' is in use',
        consequence: sentence,
        confirmLabel: 'OK'
    });
}

/* A 409 with `used_by` -> {inUse: <the server's sentence>}; else settle(). */
function deleteAnswer(outcome) {
    return function (answer) {
        if (answer.status === 409 && answer.body && answer.body.used_by) {
            outcome.inUse = answer.body.error || '';
            return;
        }
        return settle(outcome)(answer);
    };
}

function confirmDelete(pool) {
    var outcome = {};
    return askConfirm({
        kind: 'keys',
        danger: true,
        title: 'Delete the pool ' + pool.name + '?',
        consequence: deleteConsequence(pool),
        confirmLabel: 'Delete pool',
        busyLabel: 'Deleting...',
        action: function () {
            return del(BASE + '/' + encodeURIComponent(pool.id)).then(deleteAnswer(outcome));
        }
    }).then(function (ok) {
        if (outcome.inUse === undefined) return finish(outcome)(ok ? {} : null);
        return inUseNotice(pool, outcome.inUse).then(function () { return { inUse: true }; });
    });
}

/* fix round 2 (CQ 1): whether a pool is in use is the SERVER's to say, never
 * an old list's. The page's list says no model uses it: the confirm runs (and
 * a 409 from a model taken on another device becomes the notice). The list
 * says a model uses it: that may be old (moved off on another device), so the
 * pools are read again first -- free now: the confirm; still in use (or gone):
 * the DELETE goes and the server's 409 sentence is the notice's only words.
 * (Freed in the moment between that read and the DELETE, the pool is deleted:
 * what the person asked for, said by the toast.) Not answered: {failed}. */
function askDeletePool(pool) {
    if (!(pool.used_by || []).length) return confirmDelete(pool);
    return fetchPoolList().then(function (read) {
        var now = read.pools.filter(function (p) { return p && p.id === pool.id; })[0];
        if (now && !(now.used_by || []).length) return confirmDelete(now);
        var outcome = {};
        return del(BASE + '/' + encodeURIComponent(pool.id)).then(deleteAnswer(outcome)).then(function () {
            if (outcome.inUse === undefined) return finish(outcome)({});
            return inUseNotice(pool, outcome.inUse).then(function () { return { inUse: true }; });
        }, function (err) {
            return { failed: err.message };
        });
    }, function (err) {
        return { failed: poolReadWords(err) };
    });
}

/* Check now and the new order: no dialog, the same three ends. */
function checkPoolKey(pool, member) {
    return post(BASE + '/check', { pool_id: pool.id, member_id: member.id });
}

function reorderPool(pool, memberIds) {
    return post(BASE + '/reorder', { pool_id: pool.id, member_ids: memberIds });
}

export { askMakePool, askAddPoolKey, askRenamePool, askRemovePoolKey, askDeletePool, checkPoolKey,
    reorderPool, mayBeGoogle, removeConsequence, deleteConsequence };
