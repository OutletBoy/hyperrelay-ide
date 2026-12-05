/*
 * Settings > Model & providers > API keys (settingslift S4; spec C6, C7;
 * mockup-v2 "Model & providers" AFTER frames; plan S4 rulings).
 *
 * One card: "N keys" and "Add a key" on top, then one row per saved key
 * (api-keys-row.js). Every question -- add, rename, replace, remove -- is the
 * Settings dialog (api-keys-dialogs.js). Changes happen as they are made, so
 * the group has no Save button.
 *
 * Routes (server/routes/agent_keys.py): GET /api/agents/keys lists names,
 * providers, previews and who uses each key -- never a key. A key already
 * saved is recognised on the server by its fingerprint; the list then selects
 * the saved row and says "This key is already saved as <name> -- pick it from
 * the list."
 *
 * Every key change -- here, or in Add a model's "Add a new key" -- goes
 * through keysChanged() (api-keys-shared.js): the window event
 * 'hr:keys-changed' (this list re-loads; the models list repaints "Needs a
 * key") and a BroadcastChannel to this browser's other tabs (when the browser
 * has one). This list also re-loads on 'hr:models-changed'.
 *
 * Another window or the phone may change a key too (review blocking 1). The
 * list re-loads, in place, when the page is shown again or the window regains
 * focus. A key action on a key that is already gone (404 "no longer saved")
 * closes its dialog, re-loads the list and says GONE_WORDS in the status line.
 *
 * keypool-b2a: KEY POOLS are rows of the same list, after the single keys
 * (api-key-pool-row.js; their questions in api-key-pool-dialogs.js), read
 * from GET /api/key-pools beside the key list. /api/agents/keys lists each
 * pool too (kind "pool"); those entries are taken out before paintKeyRow, so
 * a pool never draws as a single key with Check / Replace. "Make a key pool"
 * sits beside "Add a key".
 *
 * Re-loads never pile up or get lost: a background re-load asked for while a
 * load is running runs once when it ends, and every load gives up after
 * keysTiming.loadMs, so a request that never answers cannot block the next.
 * Another tab's message, and the re-load queued behind a running one, start
 * without a timer: a browser holds back a hidden tab's timers, so a hidden
 * tab still shows the change before the person comes back to it.
 *
 * persona-d2: all of it -- keys, pools and "Set up a provider" -- sits in ONE
 * fold (api-keys-fold.js), folded by default, whose closed line says what is
 * inside. The fold is made once per container; each paint fills its body and
 * hands the list it shows to the closed line (showList).
 */
'use strict';

import { paintKeyRow, forgetCheck, forgetAnswers, closeMenusIn } from './api-keys-row.js';
import { askAddKey, askRename, askReplace, askRemove } from './api-keys-dialogs.js';
import { GONE_WORDS, keysChanged, onKeysChangedElsewhere, fetchKeyList, fetchPoolList,
    keysTiming, poolReadWords } from './api-keys-shared.js';
import { makeEnv, rememberPools, paintPoolRow, madePool, poolFocusSpot, restorePoolFocus,
    forgetPoolAnswers } from './api-key-pool-row.js';
import { askMakePool } from './api-key-pool-dialogs.js';
import { announce } from './settings-status.js';
import { paintProviderGuides, guideFocusSpot, restoreGuideFocus, openGuideAt } from './provider-guide.js';
import { failureOfCheck } from './provider-guide-data.js';
import { isOpen as settingsDialogOpen } from './settings-dialog.js';
import { foldBody, showList, countText, poolCountText } from './api-keys-fold.js';

var mounted = [];
var soon = null;

function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
}

function empty(node) {
    while (node && node.firstChild) node.removeChild(node.firstChild);
}

function toast(text) {
    if (window.SettingsUndo && typeof window.SettingsUndo.showToast === 'function') {
        // A key change pushes no undo entry, so an Undo would undo another setting.
        window.SettingsUndo.showToast(text, { noUndo: true });
    }
}

/* One load of the list: the shared timed reads (api-keys-shared.js), so a hung
 * request is a failed load here and in Add a model alike. The key list names
 * each pool (kind "pool"); only then are the pools read (GET /api/key-pools,
 * their keys and states), so a page with no pool asks exactly what it asked
 * before pools. Pools that cannot be read are null: the keys still show, and
 * a line says the pools could not be loaded. */
var NO_POOLS = { pools: [], terms: '', maxKeys: 0 };

function loadKeys() {
    return fetchKeyList().then(function (all) {
        var keys = all.filter(function (k) { return !k || k.kind !== 'pool'; });
        if (keys.length === all.length) return { keys: keys, pools: NO_POOLS };
        return fetchPoolList().then(function (pools) {
            return { keys: keys, pools: pools };
        }, function () {
            return { keys: keys, pools: null };
        });
    });
}

/* Make a key pool: the notice is read fresh from the server at the press (its
 * words, never a copy kept here); a read that fails is said on the list -- the
 * server's own words when it answered with an error, "did not answer" only
 * when nothing answered (fix round 2, CQ 6) -- and no dialog opens. While the
 * read is on its way the button is disabled (aria-disabled, so the keyboard's
 * focus stays on it) and a second press starts nothing. */
function makePool(container, env, refresh) {
    if (container.__makeBusy) return;   // a re-read may have drawn a new button meanwhile
    var make = container.querySelector('[data-make-pool]');
    var busy = function (on) {
        container.__makeBusy = on;
        if (!make) return;
        if (on) { make.setAttribute('aria-busy', 'true'); make.setAttribute('aria-disabled', 'true'); return; }
        make.removeAttribute('aria-busy');
        make.removeAttribute('aria-disabled');
    };
    busy(true);
    fetchPoolList().then(function (read) {
        busy(false);
        return askMakePool({ terms: read.terms });
    }, function (err) {
        busy(false);
        if (container.__keysSay) container.__keysSay(poolReadWords(err));
        return null;
    }).then(function (outcome) {
        if (!outcome) { focusOn(container.querySelector('[data-make-pool]')); return; }
        if (outcome.gone !== undefined) { refresh({ gone: outcome.gone }); return; }
        madePool(env, outcome.answer);
        toast('Made the key pool "' + outcome.answer.pool.name + '".');
        keysChanged();
        refresh({ focusPool: outcome.answer.pool.id });
    });
}

/* A Settings dialog is open (Rename, Add a model...): nothing here moves
 * focus out of it. */
function dialogOpen() {
    if (settingsDialogOpen()) return true;   // Rename, Replace, Remove, Add a key
    return typeof document !== 'undefined' && typeof document.querySelector === 'function'
        && !!document.querySelector('dialog[open]');
}

function focusOn(node) {
    if (node && typeof node.focus === 'function' && !dialogOpen()) node.focus();
}

function paintHead(wrap) {
    var bar = el('div', 'hr-keys-toolbar');
    var count = el('p', 'hr-keys-count', 'Loading your keys...');
    count.setAttribute('data-keys-count', '1');
    bar.appendChild(count);
    var add = el('button', 'hr-set-btn hr-set-btn-secondary hr-keys-add');
    add.setAttribute('type', 'button');
    add.setAttribute('data-add-key', '1');
    var plus = el('i', 'ri-add-line');
    plus.setAttribute('aria-hidden', 'true');
    add.appendChild(plus);
    add.appendChild(el('span', null, 'Add a key'));
    var actions = el('div', 'hr-keys-toolbar-actions');
    var make = el('button', 'hr-set-btn hr-set-btn-secondary hr-keys-add hr-keys-make-pool');
    make.setAttribute('type', 'button');
    make.setAttribute('data-make-pool', '1');
    var glyph = el('i', 'ri-stack-line');
    glyph.setAttribute('aria-hidden', 'true');
    make.appendChild(glyph);
    make.appendChild(el('span', null, 'Make a key pool'));
    actions.appendChild(make);
    actions.appendChild(add);
    bar.appendChild(actions);
    wrap.appendChild(bar);
    var note = el('p', 'hr-keys-note');
    note.setAttribute('data-keys-note', '1');
    note.hidden = true;
    wrap.appendChild(note);
    return { count: count, add: add, make: make, note: note };
}

function paintEmpty(wrap) {
    var box = el('div', 'hr-settings-empty-state hr-keys-empty');
    box.setAttribute('data-empty-state', '1');
    box.appendChild(el('p', 'hr-settings-empty-reason', 'No API keys yet.'));
    var next = el('p', 'hr-settings-empty-next',
        'Add a key from your provider\'s website to start chatting. It stays on this PC.');
    next.setAttribute('data-empty-next', '1');
    box.appendChild(next);
    wrap.appendChild(box);
}

function paintError(wrap, retry) {
    var box = el('div', 'hr-settings-empty-state hr-keys-empty');
    box.setAttribute('data-keys-error', '1');
    box.appendChild(el('p', 'hr-settings-empty-reason', 'Could not load your keys.'));
    var next = el('p', 'hr-settings-empty-next', 'Check that HyperRelay is still running, then try again.');
    next.setAttribute('data-empty-next', '1');
    box.appendChild(next);
    var b = el('button', 'hr-set-btn hr-set-btn-secondary', 'Try again');
    b.setAttribute('type', 'button');
    b.setAttribute('data-keys-retry', '1');
    b.addEventListener('click', retry);
    box.appendChild(b);
    wrap.appendChild(box);
}

/* The status line under "N keys": shown until the person's next action.
 * Saying something new replaces the old line's "clear on next click". */
function say(wrap, head, words, row) {
    head.note.textContent = words;
    head.note.hidden = false;
    announce(row || head.note, words);
    if (head.clearNote) wrap.removeEventListener('click', head.clearNote, true);
    head.clearNote = function clear(ev) {
        if (!ev.target || !ev.target.closest || !ev.target.closest('button')) return;
        wrap.removeEventListener('click', clear, true);
        head.clearNote = null;
        if (row) row.removeAttribute('data-key-selected');
        head.note.hidden = true;
        head.note.textContent = '';
    };
    wrap.addEventListener('click', head.clearNote, true);
}

/* Point at one row: selected, in view, focused, and the note says why. */
function select(wrap, head, keyId, words) {
    var row = wrap.querySelector('[data-key-row="' + keyId + '"]');
    if (!row) return;
    row.setAttribute('data-key-selected', '1');
    if (row.scrollIntoView) row.scrollIntoView({ block: 'center' });
    focusOn(row);
    if (words) say(wrap, head, words, row);
}

/* After a key leaves the list: focus the key that came after it, else the one
 * before it, else "Add a key" -- found by id in the list as re-loaded (another
 * window may have changed the order or removed those keys too). */
function nearIds(ids, index) {
    return ids.slice(index + 1).concat(ids.slice(0, index).reverse());
}

function idsOf(keys) {
    return keys.map(function (k) { return k.id; });
}

function neighbours(keys, index) {
    return nearIds(idsOf(keys), index);
}

function focusNear(wrap, head, ids) {
    var i;
    for (i = 0; i < ids.length; i++) {
        var row = wrap.querySelector('[data-key-row="' + ids[i] + '"]');
        if (row) { focusOn(row); return; }
    }
    focusOn(head.add);
}

/* Cancel / Esc on a menu's dialog: focus goes back to that key's "..." --
 * looked up again, since the list may have re-loaded while it was open. */
function refocusMenu(container, keyId) {
    var row = container.querySelector('[data-key-row="' + keyId + '"]');
    focusOn(row && row.querySelector('[data-key-menu]'));
}

/* A re-load in place keeps keyboard focus where it was: the same control of
 * the same key (or the same toolbar button). */
var FOCUS_ATTRS = ['data-key-check', 'data-key-menu', 'data-add-key', 'data-make-pool', 'data-keys-retry'];

function focusSpot(container) {
    var active = typeof document !== 'undefined' ? document.activeElement : null;
    if (!active || typeof container.contains !== 'function' || !container.contains(active)) return null;
    var inPool = poolFocusSpot(active);
    if (inPool) return { pool: inPool };
    var inGuide = guideFocusSpot(active);
    if (inGuide) return { guide: inGuide };
    var row = typeof active.closest === 'function' ? active.closest('[data-key-row]') : null;
    var attr = FOCUS_ATTRS.filter(function (a) {
        return typeof active.hasAttribute === 'function' && active.hasAttribute(a);
    })[0] || '';
    // an item of an open menu: the menu closes with the old rows, so its "..."
    if (!attr && typeof active.closest === 'function' && active.closest('[data-key-menu-list]')) {
        attr = 'data-key-menu';
    }
    return { keyId: row ? row.getAttribute('data-key-row') : '', attr: attr };
}

/* The focused key is gone (another window removed it, or replaced it: a new
 * id): focus the key that came after it in the list as it was shown, else
 * the one before it, else "Add a key" -- never the page body. */
function restoreFocus(wrap, head, spot, before, env) {
    if (!spot) return;
    if (spot.pool) { restorePoolFocus(env, spot.pool); return; }
    if (spot.guide) { restoreGuideFocus(wrap, spot.guide); return; }
    var scope = spot.keyId ? wrap.querySelector('[data-key-row="' + spot.keyId + '"]') : wrap;
    if (!scope && spot.keyId) {
        var at = (before || []).indexOf(spot.keyId);
        focusNear(wrap, head, at === -1 ? [] : nearIds(before, at));
        return;
    }
    var target = scope && spot.attr ? scope.querySelector('[' + spot.attr + ']') : scope;
    if (target && target !== wrap) focusOn(target);
}

/* A background re-load (the page shown again, the window focused, another
 * tab's message) is quiet: it leaves the screen alone when the list is what
 * is already shown -- so an open menu, a reading position or a half-typed
 * dialog is never disturbed for nothing -- and when the list cannot be read
 * just then (the list on screen stays; an error would say less). */
function quietReload(container, keys) {
    if (!container.querySelector('[data-keys-surface]')) return false;
    return keys === null || JSON.stringify([keys.keys, keys.pools]) === container.__keysShown;
}

async function renderApiKeys(container, opts) {
    opts = opts || {};
    // a background re-load never cuts across a paint already on its way: it
    // runs once, after that paint (never dropped, never stacked)
    if (opts.background && container.__keysLoading) {
        container.__keysAgain = true;
        return null;
    }
    var state = { container: container, opts: opts };
    /* Each paint is numbered and only the newest reaches the screen. The first
     * paint shows "Loading your keys..."; a reload keeps the list on screen
     * until the new one is ready, so a change never blanks or jumps the list. */
    var paint = (container.__keysPaint || 0) + 1;
    container.__keysPaint = paint;
    var shown = null;
    var order = null;   // this paint's key ids, in the order shown
    var listed;         // what the closed line says: undefined while loading, null unread
    var body = foldBody(container);
    var wrap = el('div', 'hr-keys');
    wrap.setAttribute('data-keys-surface', '1');
    var mount = function () {
        if (container.__keysPaint !== paint) return false;
        if (wrap.parentNode !== body) {
            var spot = focusSpot(container);
            closeMenusIn(container);   // an open menu's key listeners go with its rows
            empty(body);
            body.appendChild(wrap);
            restoreFocus(wrap, head, spot, container.__keysOrder, env);
        }
        container.__keysShown = shown;
        container.__keysSay = function (words) { say(wrap, head, words); };
        if (order) container.__keysOrder = order;
        if (listed !== undefined) showList(container, listed);
        return true;
    };
    var head = paintHead(wrap);
    var refresh = function (next) { return renderApiKeys(container, next || {}); };
    var env = poolEnv(container, refresh);
    if (!container.querySelector('[data-keys-surface]')) {
        forgetAnswers();   // a list opened fresh
        forgetPoolAnswers();
        mount();
    }
    remember(state, refresh);
    // listen for the other tabs from the first paint -- straight from the
    // message, never through a timer: a hidden tab's timers are held back by
    // the browser, and the message is often all a hidden tab gets
    onKeysChangedElsewhere(refreshAll);

    head.add.addEventListener('click', function () {
        askAddKey().then(function (outcome) {
            if (!outcome) return;
            if (outcome.duplicate) {
                refresh({ select: outcome.duplicate.id,
                    note: 'This key is already saved as ' + outcome.duplicate.name + ' -- pick it from the list.' });
                return;
            }
            toast('Saved the key "' + outcome.saved.name + '".');
            keysChanged();
            refresh({ select: outcome.saved.id });
        });
    });
    head.make.addEventListener('click', function () { makePool(container, env, refresh); });

    var keys = null;
    container.__keysLoading = (container.__keysLoading || 0) + 1;
    try {
        keys = await loadKeys();
    } catch (err) {
        keys = null;
    }
    container.__keysLoading -= 1;
    if (!container.__keysLoading && container.__keysAgain) {
        container.__keysAgain = false;
        // after this paint lands (the rest of this call paints without waiting);
        // a microtask, not a timer, so a hidden tab runs it too; a list no
        // longer on screen loads nothing
        Promise.resolve().then(function () {
            if (container.isConnected !== false) refresh({ background: true });
        });
    }
    if (opts.background && quietReload(container, keys)) return null;
    if (keys === null) {
        head.count.textContent = '';
        paintError(wrap, function () { refresh(opts); });
        listed = null;
        mount();
        return wrap;
    }
    var pools = keys.pools;
    keys = keys.keys;
    shown = JSON.stringify([keys, pools]);
    order = idsOf(keys);
    var poolList = pools ? rememberPools(env, pools.pools) : [];
    listed = { keys: keys, pools: poolList, poolsKnown: !!pools };
    head.count.textContent = countText(keys.length) + poolCountText(poolList.length);
    if (!keys.length && !poolList.length) {
        paintEmpty(wrap);
        if (!pools) paintPoolsError(wrap, function () { refresh(opts); });
        paintGuides(container, paint, wrap, keys, poolList, refresh);
        if (mount()) {
            if (opts.focusNear) focusOn(head.add);   // the last key left
            if (opts.gone) say(wrap, head, goneWords(opts.gone));
        }
        return wrap;
    }
    var list = el('div', 'hr-keys-list');
    list.setAttribute('role', 'list');
    list.setAttribute('aria-label', 'Saved API keys');
    list.setAttribute('data-keys-list', '1');
    keys.forEach(function (key, index) {
        list.appendChild(paintKeyRow(key, rowActions(container, refresh, key, neighbours(keys, index))));
    });
    poolList.forEach(function (pool) { list.appendChild(paintPoolRow(pool, env)); });
    wrap.appendChild(list);
    if (!pools) paintPoolsError(wrap, function () { refresh(opts); });
    paintGuides(container, paint, wrap, keys, poolList, refresh);
    if (!mount()) return wrap;
    if (opts.select) select(wrap, head, opts.select, opts.note);
    else if (opts.focusNear) focusNear(wrap, head, opts.focusNear);
    else if (opts.focusPool) focusOn(wrap.querySelector('[data-pool-row="' + opts.focusPool + '"] [data-pool-open]'));
    else if (opts.focusMake) focusOn(head.make);
    if (opts.gone) say(wrap, head, goneWords(opts.gone));
    return wrap;
}

/* "Set up a provider" (provider-guide.js) under the list, from the lists this
 * paint shows -- only for the paint that reaches the screen, so the guide's
 * own "open at the step that failed" always works on the page shown. While a
 * guide is open it re-reads through the quiet background reload. */
function paintGuides(container, paint, wrap, keys, poolList, refresh) {
    if (container.__keysPaint !== paint) return;
    paintProviderGuides(wrap, { keys: keys, pools: poolList }, {
        reload: function () { return refresh({ background: true }); }
    });
}

/* opts.gone: true for a single key another window changed (GONE_WORDS), or
 * the server's own sentence for a pool or a pool's key that went. */
function goneWords(gone) {
    return typeof gone === 'string' && gone ? gone : GONE_WORDS;
}

function paintPoolsError(wrap, retry) {
    var box = el('p', 'hr-keys-note hr-pools-error', 'Could not load your key pools. ');
    box.setAttribute('data-pools-error', '1');
    var b = el('button', 'hr-set-btn hr-set-btn-ghost', 'Try again');
    b.setAttribute('type', 'button');
    b.setAttribute('data-keys-retry', '1');
    b.addEventListener('click', retry);
    box.appendChild(b);
    wrap.appendChild(box);
}

/* One pool memory per list on screen (api-key-pool-row.js makeEnv). */
function poolEnv(container, refresh) {
    if (!container.__poolEnv) {
        container.__poolEnv = makeEnv({
            root: function () { return container; },
            say: function (words) { if (container.__keysSay) container.__keysSay(words); },
            toast: toast,
            changed: keysChanged
        });
    }
    container.__poolEnv.refresh = refresh;
    return container.__poolEnv;
}

/* What a row's menu and Check key do. Every menu dialog ends one of three
 * ways: cancelled (focus back on that key's "..."), gone (another window
 * already changed the key: re-load and say so), or done. */
function rowActions(container, refresh, key, near) {
    var gone = function () { refresh({ gone: true, focusNear: near }); };
    var after = function (outcome, done) {
        if (!outcome) { refocusMenu(container, key.id); return; }
        if (outcome.gone) { forgetCheck(key.id); gone(); return; }
        done(outcome);
    };
    return {
        rename: function () {
            askRename(key).then(function (outcome) {
                after(outcome, function () {
                    toast('Renamed the key.');
                    keysChanged();
                    refresh({ select: key.id });
                });
            });
        },
        replace: function () {
            askReplace(key).then(function (outcome) {
                after(outcome, function (o) {
                    forgetCheck(key.id);   // the old key's answer says nothing about the new one
                    toast('Replaced the key "' + key.name + '".');
                    keysChanged();
                    refresh({ select: o.saved.id });
                });
            });
        },
        remove: function () {
            askRemove(key).then(function (outcome) {
                after(outcome, function () {
                    forgetCheck(key.id);
                    toast('Removed the key "' + key.name + '".');
                    keysChanged();
                    refresh({ focusNear: near });
                });
            });
        },
        checked: function () { keysChanged(); },
        // Check key says the key does not work: its guide opens at the fix
        failed: function (k, check, words) {
            var failure = failureOfCheck(check);
            return !!failure && openGuideAt(k.provider, failure, { lead: words, failedKey: k.id });
        },
        gone: gone
    };
}

/* One live copy per container; a change elsewhere repaints the ones still on screen. */
function remember(state, refresh) {
    mounted = mounted.filter(function (m) { return m.container !== state.container && m.container.isConnected; });
    mounted.push({ container: state.container, refresh: refresh });
}

/* Re-load every list still on screen, in place; a burst (focus and
 * visibility arrive together) becomes one re-load. */
function refreshAll() {
    mounted.forEach(function (m) { if (m.container.isConnected) m.refresh({ background: true }); });
}

function refreshSoon() {
    clearTimeout(soon);
    soon = setTimeout(refreshAll, 100);
}

if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
    window.addEventListener('hr:models-changed', refreshAll);
    window.addEventListener('hr:keys-changed', refreshSoon);   // Add a model's new key too
    window.addEventListener('focus', refreshSoon);
}
if (typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
    document.addEventListener('visibilitychange', function () {
        if (document.visibilityState !== 'hidden') refreshSoon();
    });
}

const api = { renderApiKeys: renderApiKeys, countText: countText, keysTiming: keysTiming };

if (typeof window !== 'undefined') {
    window.ApiKeysSurface = api;
    window.renderApiKeyManagement = renderApiKeys;
}

export { renderApiKeys, countText, keysTiming };
