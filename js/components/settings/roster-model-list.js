/*
 * Model dropdown for Settings > Model & providers (sf-1b).
 *
 * Two sources, merged, never one replacing the other:
 *   - known models: the keyless catalog (manifest + models seen live before);
 *   - live models: the provider's own list, asked with the keys already saved
 *     (the server holds the keys; the browser only ever sees model ids).
 * Each live entry names where it came from ("from AI Studio",
 * "from Vertex, global"); a model served by both is ONE option naming both.
 * Nothing from either source -> the typed fallback, labelled
 * "typed, not verified".
 */
'use strict';

var KNOWN_MODELS_URL = '/api/engine-rebuild/agent-capabilities/known-models';
var LIVE_MODELS_URL = '/api/engine-rebuild/agent-capabilities/live-models';
var POOL_MODELS_URL = '/api/key-pools/models';
var TYPED_LABEL = 'typed, not verified';
var CHOOSE_AGAIN = 'Choose the model again.';
var NOT_ON_PLAN_LABEL = "Not on this key's plan";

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

/* `failed` marks a request that never produced a usable list -- a non-ok
 * status (a 405 included) or a thrown fetch error -- as distinct from an ok
 * response that simply listed nothing, so a caller can say "could not reach
 * the provider" instead of silently painting an empty list.
 * keypool-b2a fix round 2 (CQ 8): `ownWords` -- a route whose refusal is the
 * server's sentence (the key pool's: 404 "That key pool is no longer saved")
 * gives that sentence as `reason`, said in place of "could not reach". */
async function readList(url, opts, ownWords) {
    try {
        var resp = await fetch(url, opts);
        if (resp && !resp.ok && ownWords) {
            var said = typeof resp.json === 'function' ? await resp.json().catch(function () { return null; }) : null;
            return { ok: false, failed: true, models: [], sources: [],
                reason: said && typeof said.error === 'string' ? said.error : '' };
        }
        if (!resp || !resp.ok) return { ok: false, failed: true, models: [], sources: [] };
        var data = await resp.json();
        var models = data && Array.isArray(data.models) ? data.models : null;
        if (!models) return { ok: false, failed: true, models: [], sources: [] };
        return {
            ok: true,
            failed: false,
            models: models,
            sources: Array.isArray(data.sources) ? data.sources : [],
            // keypool-b2a: a key pool that cannot list says why, in the server's words
            reason: data.ok === false && typeof data.reason === 'string' ? data.reason : ''
        };
    } catch (err) {
        return { ok: false, failed: true, models: [], sources: [] };
    }
}

function fetchCatalog(provider) {
    return readList(KNOWN_MODELS_URL + '?provider=' + encodeURIComponent(provider));
}

/* live-models is a POST (provider in the body): it calls the provider with
 * the roster's saved key and writes the capability cache, so it is not a
 * safe GET (sf-1b / livemodelsget, 2026-09-23). */
function fetchLive(provider, extra, pool) {
    // keypool-b2a: a model on a key pool lists through the pool's own route,
    // with the pool's ready key (never a pool id on a single-key route).
    if (pool) {
        return readList(POOL_MODELS_URL, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ pool_id: pool })
        }, true);
    }
    // argonglobal-b: extra = {api_key_id, vertex_project} -- the key chosen in
    // the Add dialog, checked with the project typed beside it.
    return readList(LIVE_MODELS_URL, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(Object.assign({}, extra || {}, { provider: provider }))
    });
}

/* Union by model id. Catalog entries carry no source; live entries carry
 * theirs. A duplicate id never produces a second option. */
function mergeModelLists(catalog, live) {
    var byId = {};
    var order = [];
    function add(m, withSources) {
        if (!m || typeof m !== 'object' || typeof m.model_id !== 'string' || !m.model_id) return;
        var id = String(m.model_id);
        var entry = byId[id];
        if (!entry) {
            entry = { model_id: id, display_name: '', sources: [] };
            byId[id] = entry;
            order.push(id);
        }
        if (m.display_name && !entry.display_name) entry.display_name = m.display_name;
        if (withSources) {
            (m.sources || []).forEach(function (s) {
                if (entry.sources.indexOf(s) === -1) entry.sources.push(s);
            });
        }
        if (m.not_on_plan === true) {
            entry.not_on_plan = true;
            if (typeof m.not_on_plan_reason === 'string' && m.not_on_plan_reason.trim()) {
                entry.not_on_plan_reason = m.not_on_plan_reason.trim();
            }
        }
    }
    (catalog || []).forEach(function (m) { add(m, false); });
    (live || []).forEach(function (m) { add(m, true); });
    order.sort();
    return order.map(function (id) { return byId[id]; });
}

function optionLabel(m) {
    var name = m.display_name || m.model_id;
    return m.sources && m.sources.length ? name + ' -- ' + m.sources.join(' + ') : name;
}

function clearTyped(parent) {
    if (!parent || !parent.querySelectorAll) return;
    var stale = parent.querySelectorAll(
        '[data-typed-not-verified], [data-model-free-text], [data-model-list-note]');
    var i;
    for (i = 0; i < stale.length; i++) {
        if (stale[i].parentNode) stale[i].parentNode.removeChild(stale[i]);
    }
}

function paintTypedFallback(parent, select) {
    empty(select);
    select.appendChild(option('', 'Type a model id'));
    if (!parent) return;
    clearTyped(parent);
    var input = el('input', 'hr-roster-free-text');
    input.setAttribute('data-model-free-text', '1');
    input.setAttribute('aria-label', 'Model id');
    input.setAttribute('placeholder', 'model id');
    var label = el('span', 'hr-roster-typed', TYPED_LABEL);
    label.setAttribute('data-typed-not-verified', '1');
    parent.appendChild(input);
    parent.appendChild(label);
}

/* One plain sentence under the dropdown saying where the list came from.
 * `live.failed` (a non-ok response, 405 included, or a thrown fetch error)
 * always says "could not reach the provider" -- never the same silent
 * catalog-only sentence a genuinely empty live answer gets, so a picker
 * that only ever fetched the catalog never looks the same as one whose
 * live call broke. */
function noteText(live) {
    if (live.reason) return live.reason;   // a key pool: every key resting, or the pool is gone
    var sources = live.sources || [];
    var answered = sources.filter(function (s) { return s && s.ok; });
    if (answered.length) {
        var labels = [];
        answered.forEach(function (s) {
            if (labels.indexOf(s.label) === -1) labels.push(s.label);
        });
        return 'Includes the newest models, asked just now: ' + labels.join(', ') + '.';
    }
    if (live.failed) {
        return 'Could not reach the provider for the newest models, so this shows '
            + 'the models HyperRelay already knows.';
    }
    if (sources.length) {
        return 'Could not reach the provider with your saved key, so this shows '
            + 'the models HyperRelay already knows.';
    }
    return 'Showing the models HyperRelay already knows. Save a key for this '
        + 'provider to also see its newest models.';
}

function paintNote(parent, live, cleared) {
    if (!parent) return;
    var note = el('p', 'hr-roster-list-note',
        noteText(live) + (cleared ? ' ' + CHOOSE_AGAIN : ''));
    var state = live.reason ? 'pool' : live.failed ? 'failed'
        : (live.sources && live.sources.some(function (s) { return s && s.ok; }) ? 'live' : 'catalog');
    note.setAttribute('data-model-list-note', state);
    parent.appendChild(note);
}

/* opts (argonglobal-b, all optional): extra -- more fields for the live ask;
 * pool -- keypool-b2a: the key pool's id, listed through /api/key-pools/models;
 * refresh -- keep the list on screen while asking again, and keep the chosen
 * model; isCurrent() -- false when a newer ask has started, so an older,
 * slower answer is dropped instead of painted. */
async function populateModelDropdown(select, provider, opts) {
    var o = opts || {};
    var parent = select && select.parentNode;
    if (!select) return select;
    if (!o.refresh) {
        clearTyped(parent);
        empty(select);
    }
    if (!provider) {
        empty(select);
        select.appendChild(option('', 'Choose a provider first'));
        return select;
    }
    if (!o.refresh) select.appendChild(option('', 'Loading models...'));
    var results = await Promise.all([fetchCatalog(provider), fetchLive(provider, o.extra, o.pool)]);
    if (typeof o.isCurrent === 'function' && !o.isCurrent()) return select;
    // Read the pick only now: one made while the answer was on its way stays.
    // On a refresh a model id typed in the fallback box is the pick (fix
    // round 2 item 5): it is never dropped by the new answer.
    var typedId = o.refresh ? typedModelId(parent, select) : '';
    var keep = o.refresh ? (typedId || select.value) : '';
    var catalog = results[0];
    var live = results[1];
    // A refresh the provider did not answer could not re-list a model picked
    // from the old list for the new key or project: that pick is cleared and
    // the note says to choose again (fix round 3 nit 1). A typed id stays.
    var unlisted = !!keep && !typedId && relistFailed(live);
    if (unlisted) keep = '';
    var merged = mergeModelLists(catalog.models, live.models);
    clearTyped(parent);
    if (!merged.length) {
        paintTypedFallback(parent, select);
        var box = parent && parent.querySelector ? parent.querySelector('[data-model-free-text]') : null;
        if (box && keep) box.value = keep;   // still nothing listed: the id waits in the box
        return select;
    }
    empty(select);
    select.appendChild(option('', 'Choose a model'));
    var unmarked = merged.filter(function (m) { return m.not_on_plan !== true; });
    var marked = merged.filter(function (m) { return m.not_on_plan === true; });
    unmarked.forEach(function (m) {
        var opt = option(m.model_id, optionLabel(m));
        if (m.sources.length) opt.setAttribute('data-sources', m.sources.join('|'));
        select.appendChild(opt);
    });
    if (marked.length) {
        var grp = el('optgroup');
        grp.label = NOT_ON_PLAN_LABEL;
        grp.setAttribute('label', NOT_ON_PLAN_LABEL);
        grp.setAttribute('data-not-on-plan-group', '1');
        marked.forEach(function (m) {
            var opt = option(m.model_id, optionLabel(m) + ' -- ' + NOT_ON_PLAN_LABEL);
            opt.setAttribute('data-not-on-plan', '1');
            if (m.sources.length) opt.setAttribute('data-sources', m.sources.join('|'));
            if (m.not_on_plan_reason) opt.title = m.not_on_plan_reason;
            grp.appendChild(opt);
        });
        select.appendChild(grp);
    }
    if (typedId && !merged.some(function (m) { return m.model_id === typedId; })) {
        // an id the person typed that the list does not have: kept, and said so
        var typed = option(typedId, typedId + ' -- ' + TYPED_LABEL);
        typed.setAttribute('data-typed-option', '1');
        select.appendChild(typed);
    }
    // a listed pick the new answer no longer has is dropped, as before
    if (keep && (typedId || merged.some(function (m) { return m.model_id === keep; }))) {
        select.value = keep;
    }
    paintNote(parent, live, unlisted);
    return select;
}

/* The live ask broke, or every source it asked failed: nothing was re-listed. */
function relistFailed(live) {
    var sources = live.sources || [];
    return !!live.failed || (sources.length > 0 && !sources.some(function (s) { return s && s.ok; }));
}

/* The model id typed in the fallback box, or kept as a typed option by an
 * earlier refresh; '' when none. */
function typedModelId(parent, select) {
    var box = parent && parent.querySelector ? parent.querySelector('[data-model-free-text]') : null;
    var value = box ? String(box.value || '').trim() : '';
    if (value) return value;
    var picked = select.selectedOptions ? select.selectedOptions[0] : null;
    return picked && picked.getAttribute && picked.getAttribute('data-typed-option') ? picked.value : '';
}

export {
    populateModelDropdown,
    mergeModelLists,
    paintTypedFallback,
    TYPED_LABEL
};
