/*
 * What the API keys list, its rows and its dialogs share (settingslift S4):
 * the providers a key is added for and their names, the one way the page
 * posts to a key route, the one timed read of the key list (fetchKeyList),
 * the words for a key another window changed, and the one way the page says a
 * key changed (keysChanged).
 * Split out of api-keys-dialogs.js (review minor 12) so the row and the
 * dialogs each import this instead of one another.
 */
'use strict';

/* The providers a key is added for here. Azure keys need an address and are
 * added with their model (Add a model); local runtimes need no key. The
 * server accepts a provider only if its own registry knows it
 * (api_key_store.known_providers), so a name missing here is never saved. */
var KEY_PROVIDERS = [
    { id: 'anthropic', label: 'Anthropic', where: 'https://console.anthropic.com/settings/keys' },
    { id: 'openai', label: 'OpenAI', where: 'https://platform.openai.com/api-keys' },
    { id: 'google', label: 'Google AI Studio', where: 'https://aistudio.google.com/app/apikey' },
    { id: 'xai', label: 'xAI', where: 'https://console.x.ai' },
    { id: 'deepseek', label: 'DeepSeek', where: 'https://platform.deepseek.com/api_keys' },
    { id: 'vertex', label: 'Google Vertex AI', where: 'https://console.cloud.google.com/apis/credentials' }
];

/* A key that another window (or the phone) removed or replaced: every key
 * action answers 404, the dialog closes, the list reloads and says this. */
var GONE_WORDS = 'That key was changed in another window. The list is up to date now.';

function providerOf(id) {
    return KEY_PROVIDERS.filter(function (p) { return p.id === id; })[0] || null;
}

function labelOf(id) {
    var p = providerOf(id);
    return p ? p.label : (id || 'the provider');
}

/* The server names every provider (provider_label, Azure included); the
 * page's own map is only the fallback for an answer that has no name. */
function labelFor(key) {
    return (key && key.provider_label) || labelOf(key && key.provider);
}

/* "an Anthropic", "an OpenAI", "an xAI" ("ex"), "a Google AI Studio". */
function withArticle(label) {
    return (/^[AEIOUaeiou]|^x[A-Z]/.test(label) ? 'an ' : 'a ') + label;
}

/* Said ONLY when nothing answered (a network failure or a timeout); a
 * server that answered with an error says its own words (fix round 2, CQ 6). */
var NO_ANSWER = 'HyperRelay did not answer. Check that it is still running.';

/* POST JSON; resolve {status, body}; never throws on an HTTP error. */
function post(url, body) {
    return fetch(url, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body)
    }).then(function (res) {
        return res.json().then(function (data) {
            return { status: res.status, body: data || {} };
        }, function () {
            return { status: res.status, body: {} };
        });
    }, function () {
        return { status: 0, body: { error: NO_ANSWER } };
    });
}

/* What a pasted key starts with -> {prefix, provider, also}. The table is the
 * server's own (server/api_key_prefixes.json), handed over with every key
 * list (GET /api/agents/keys -> key_prefixes), so the page and the server's
 * Replace check read one source. Before the first list arrives the table is
 * empty: nothing is guessed, and the server still refuses a wrong key. */
var keyPrefixes = [];

function setKeyPrefixes(rows) {
    if (Array.isArray(rows)) keyPrefixes = rows.filter(function (r) { return r && typeof r.prefix === 'string'; });
}

function prefixOf(value) {
    var v = String(value || '').trim();
    var i;
    for (i = 0; i < keyPrefixes.length; i++) {
        if (keyPrefixes[i].prefix && v.indexOf(keyPrefixes[i].prefix) === 0) return keyPrefixes[i];
    }
    return null;
}

/* The saved-key list (names, providers, who uses each -- never a key), read
 * the ONE way both the key list and Add a model read it (review blocking 2):
 * one request that gives up after keysTiming.loadMs (and aborts where the
 * browser can), so a request that never answers is a failed load, never a
 * page waiting forever. Rejects on a timeout, an HTTP error or no answer; an
 * HTTP error's Error carries `status` and the server's own `words` (its
 * `error`, '' when it sent none). */
var KEYS_URL = '/api/agents/keys';
var keysTiming = { loadMs: 15000 };

function timedJson(url) {
    var ctrl = typeof AbortController === 'function' ? new AbortController() : null;
    var timer = null;
    var late = new Promise(function (resolve, reject) {
        timer = setTimeout(function () {
            if (ctrl) { try { ctrl.abort(); } catch (err) { /* already done */ } }
            reject(new Error('timed out'));
        }, keysTiming.loadMs);
    });
    var asked;
    try {
        asked = Promise.resolve(fetch(url, ctrl ? { signal: ctrl.signal } : undefined));
    } catch (err) {
        asked = Promise.reject(err);   // a fetch that throws at once is a failed load too
    }
    var load = asked.then(function (resp) {
        if (resp.ok) return resp.json();
        var failed = function (data) {
            var err = new Error('http ' + resp.status);
            err.status = resp.status;
            err.words = data && typeof data.error === 'string' ? data.error : '';
            throw err;
        };
        if (typeof resp.json !== 'function') return failed(null);
        return resp.json().then(failed, function () { return failed(null); });
    });
    return Promise.race([load, late]).then(function (data) {
        clearTimeout(timer);
        return data;
    }, function (err) {
        clearTimeout(timer);
        throw err;
    });
}

function fetchKeyList() {
    return timedJson(KEYS_URL).then(function (data) {
        if (data) setKeyPrefixes(data.key_prefixes);   // the server's prefix table, one source
        return (data && data.keys) || [];
    });
}

/* keypool-b2a: the key pools (GET /api/key-pools -> {pools, terms, max_keys}),
 * through the same timed read; rejects as fetchKeyList does. */
var POOLS_URL = '/api/key-pools';

function fetchPoolList() {
    return timedJson(POOLS_URL).then(function (data) {
        return { pools: (data && Array.isArray(data.pools)) ? data.pools : [],
            terms: (data && data.terms) || '', maxKeys: (data && data.max_keys) || 0 };
    });
}

/* What a failed read of the pools says: the server's own words when it
 * answered with an error, NO_ANSWER only when nothing answered. */
var POOLS_UNREAD = 'HyperRelay could not read your key pools just now. Try again.';

function poolReadWords(err) {
    if (!err || !err.status) return NO_ANSWER;
    return err.words || POOLS_UNREAD;
}

/* The key routes answer 404 "no longer saved" for a key id that is gone. */
function isGone(answer) {
    return !!answer && answer.status === 404;
}

/* "A key changed" -- the ONE way any part of the page says so (review
 * blocking B): the key list, and Add a model's "Add a new key". It tells
 * this tab (the window event 'hr:keys-changed': the key list re-loads, the
 * model list repaints "Needs a key") and this browser's other tabs (a
 * BroadcastChannel, when the browser has one; the message carries no key
 * data; there the key list AND the model list re-load, each registered
 * through onKeysChangedElsewhere). Hearing either only RE-LOADS, it never
 * says "changed" again, so a
 * change cannot echo between tabs or between the two listeners. */
var CHANNEL = 'hr-api-keys';
var channel = null;   // null: not made yet; false: this browser has none
var elsewhere = [];

function channelOf() {
    if (channel === null) {
        channel = false;
        if (typeof BroadcastChannel === 'function') {
            try {
                channel = new BroadcastChannel(CHANNEL);
                channel.onmessage = function () {
                    elsewhere.forEach(function (fn) { fn(); });
                };
                if (typeof channel.unref === 'function') channel.unref();   // never holds a test process open
            } catch (err) {
                channel = false;
            }
        }
    }
    return channel || null;
}

/* Run fn when another tab of this browser changes a key. */
function onKeysChangedElsewhere(fn) {
    if (elsewhere.indexOf(fn) === -1) elsewhere.push(fn);
    channelOf();
}

function keysChanged() {
    if (typeof window !== 'undefined' && typeof window.dispatchEvent === 'function'
            && typeof CustomEvent === 'function') {
        window.dispatchEvent(new CustomEvent('hr:keys-changed'));
    }
    var ch = channelOf();
    if (ch) {
        try { ch.postMessage({ changed: 'keys' }); } catch (err) { /* a closed channel: focus still reloads */ }
    }
}

export { KEY_PROVIDERS, GONE_WORDS, providerOf, labelOf, labelFor, withArticle, post, isGone,
    keysChanged, onKeysChangedElsewhere, setKeyPrefixes, prefixOf, fetchKeyList, fetchPoolList, keysTiming,
    NO_ANSWER, poolReadWords };
