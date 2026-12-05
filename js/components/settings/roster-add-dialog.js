/*
 * sf-1c: the Add model dialog for Settings > Model & providers.
 *
 * Why a dialog: the sf-1 form was appended under every model card, so with a
 * real roster it painted thousands of pixels below the visible pane and the
 * click looked dead. A modal <dialog> sits in the browser's top layer: it is
 * on screen at any scroll position, inside any transformed phone sheet, and
 * takes focus. Steps: provider, key (saved keys by NAME, never by value --
 * roster-add-key.js, settingslift S4), model (live list with search),
 * optional display name, then Save.
 *
 * Same routes as sf-1b: POST /api/agents/manage {action: 'add'}; the model
 * names its key by id in the key list ({api_key_id}) and the server copies it.
 * argonglobal-b: a Google Vertex AI model also takes its Google Cloud project
 * (roster-vertex-project.js) and is saved only after the free count check
 * answers from Vertex.
 * keypool-b2a: the key step also offers the provider's KEY POOLS. A model on a
 * pool is saved with {api_key_pool}; it has no project step and no single-key
 * Vertex check (each pool key carries its own project), and its model list is
 * the pool's own (/api/key-pools/models). A pool id never reaches a
 * single-key route.
 */
'use strict';

import { loadKnobPanel, readKnobValues, knobsInvalid } from './roster-knobs.js';
import { NAME_CAP } from './settings-dialog-fields.js';
import { populateModelDropdown } from './roster-model-list.js';
import { AZURE_ID, paintAzureFields, readAzureAgent, scrubKey } from './roster-azure.js';
import { paintKeySelect, paintKeyStep as paintKeyParts, refreshKeyChoices, bindKeyStep, keyChoice,
    ADD_NEW_KEY, poolChosen } from './roster-add-key.js';
import { paintProjectField, showProjectField, readProject, setProjectMessage, focusProject,
    followKey, probeVertex, inDialog, reachableText } from './roster-vertex-project.js';

var MANAGE_URL = '/api/agents/manage';
var VERTEX = 'vertex';
var RELIST_MS = 600;
var KEYLESS = { claude_code: true, ollama: true, lmstudio: true, openai_compat: true };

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

function postManage(body) {
    return fetch(MANAGE_URL, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body)
    });
}

function toast(text) {
    if (window.SettingsUndo && typeof window.SettingsUndo.showToast === 'function') {
        // Nothing here pushes an undo entry, so an Undo would undo another setting.
        window.SettingsUndo.showToast(text, { noUndo: true });
        return;
    }
    if (typeof window.showToast === 'function') window.showToast(text, 'success');
}

function step(n, label, hint) {
    var box = el('section', 'hr-roster-step');
    var head = el('div', 'hr-roster-step-head');
    head.appendChild(el('span', 'hr-roster-step-num', String(n)));
    var lab = el('label', 'hr-roster-step-label', label);
    head.appendChild(lab);
    box.appendChild(head);
    if (hint) {
        var h = el('p', 'hr-roster-step-hint', hint);
        h.setAttribute('data-step-hint', '1');
        box.appendChild(h);
    }
    return box;
}

function setWaiting(box, waiting, hint) {
    box.setAttribute('data-step-state', waiting ? 'waiting' : 'ready');
    var h = box.querySelector('[data-step-hint]');
    if (h && hint != null) h.textContent = hint;
}

async function loadAddKnobs(host, provider, model) {
    if (!provider || !model) {
        empty(host);
        return;
    }
    await loadKnobPanel(host, provider, model, {});
}

/* Filter the model list by a search string; one match selects itself. */
function filterModels(select, query, note) {
    var q = String(query || '').toLowerCase().trim();
    var opts = select.querySelectorAll('option');
    var visible = [];
    var i;
    for (i = 0; i < opts.length; i++) {
        if (!opts[i].value) continue;
        var hay = (opts[i].value + ' ' + (opts[i].textContent || '')).toLowerCase();
        var hit = !q || hay.indexOf(q) !== -1;
        opts[i].hidden = !hit;
        if (hit) visible.push(opts[i]);
    }
    if (note) {
        note.textContent = q && !visible.length ? 'No models match "' + query + '".' : '';
        show(note, !!(q && !visible.length));
    }
    return visible;
}

function paintProviderStep(body, providers) {
    var box = step(1, 'Provider');
    box.setAttribute('data-add-step', 'provider');
    var sel = el('select', 'hr-roster-select');
    sel.setAttribute('data-add-provider', '1');
    sel.setAttribute('aria-label', 'Provider');
    sel.appendChild(option('', 'Choose a provider'));
    providers.forEach(function (p) { sel.appendChild(option(p.id, p.label)); });
    box.appendChild(sel);
    body.appendChild(box);
    return sel;
}

function paintKeyStep(body, keys) {
    var box = step(2, 'API key', 'Choose a provider first.');
    box.setAttribute('data-add-step', 'key');
    box.setAttribute('data-add-key-field', '1');
    var parts = paintKeyParts(box, keys);
    // argonglobal-b: the Google Cloud project travels with the key, so it sits
    // in the key step -- above the model pick, whose list it changes.
    parts.project = paintProjectField(box, {});
    showProjectField(parts.project, false);
    body.appendChild(box);
    return parts;
}

function paintModelStep(body) {
    var box = step(3, 'Model', 'Choose a provider first.');
    box.setAttribute('data-add-step', 'model');
    var search = el('input', 'hr-roster-input hr-roster-search');
    search.setAttribute('type', 'search');
    search.setAttribute('data-add-model-search', '1');
    search.setAttribute('aria-label', 'Search models');
    search.setAttribute('placeholder', 'Search models');
    box.appendChild(search);
    // The list host keeps the select, its typed fallback and its source note together.
    var listHost = el('div', 'hr-roster-model-host');
    var sel = el('select', 'hr-roster-select hr-roster-model-list');
    sel.setAttribute('data-add-model-select', '1');
    sel.setAttribute('aria-label', 'Model');
    sel.setAttribute('size', '6');
    sel.appendChild(option('', 'Choose a provider first'));
    listHost.appendChild(sel);
    box.appendChild(listHost);
    var none = el('p', 'hr-roster-step-hint');
    none.setAttribute('data-add-model-none', '1');
    show(none, false);
    box.appendChild(none);
    body.appendChild(box);
    return { box: box, search: search, select: sel, none: none };
}

function paintNameStep(body) {
    var box = step(4, 'Display name (optional)');
    box.setAttribute('data-add-step', 'name');
    var input = el('input', 'hr-roster-input');
    input.setAttribute('data-add-name', '1');
    input.setAttribute('aria-label', 'Display name');
    input.setAttribute('placeholder', 'Defaults to the model name');
    input.setAttribute('maxlength', String(NAME_CAP));   // modelname-b
    box.appendChild(input);
    body.appendChild(box);
    return input;
}

async function readError(res) {
    try {
        var data = await res.json();
        return (data && (data.error || data.message)) || '';
    } catch (err) {
        return '';
    }
}

function openAddDialog(host, opts) {
    var existing = host.querySelector('[data-add-dialog]');
    if (existing) {
        openModal(existing);
        return existing;
    }
    var providers = opts.providers || [];
    var keys = opts.keys || [];
    var dialog = el('dialog', 'hr-roster-dialog');
    dialog.setAttribute('data-add-dialog', '1');
    dialog.setAttribute('aria-labelledby', 'hr-roster-add-title');
    var form = el('form', 'hr-roster-dialog-form hr-roster-add-form');
    form.setAttribute('data-add-form', '1');
    form.addEventListener('submit', function (ev) { if (ev && ev.preventDefault) ev.preventDefault(); });

    var head = el('header', 'hr-roster-dialog-head');
    var title = el('h2', 'hr-roster-dialog-title', 'Add a model');
    title.setAttribute('id', 'hr-roster-add-title');
    head.appendChild(title);
    var close = el('button', 'hr-roster-dialog-close', '×');
    close.setAttribute('type', 'button');
    close.setAttribute('data-add-cancel', '1');
    close.setAttribute('aria-label', 'Close');
    head.appendChild(close);
    form.appendChild(head);

    var body = el('div', 'hr-roster-dialog-body');
    var provider = paintProviderStep(body, providers);
    var key = paintKeyStep(body, keys);
    var azure = paintAzureFields(body, keys);
    var model = paintModelStep(body);
    var name = paintNameStep(body);
    var adv = el('details', 'hr-roster-advanced');
    adv.appendChild(el('summary', 'hr-roster-advanced-summary', 'Defaults for this model'));
    adv.appendChild(el('p', 'hr-roster-edit-line',
        'Optional. New chats with this model start with these; you can change them later.'));
    var knobs = el('div', 'hr-roster-add-knobs');
    knobs.setAttribute('data-add-knobs', '1');
    adv.appendChild(knobs);
    body.appendChild(adv);
    var error = el('p', 'hr-roster-dialog-error');
    error.setAttribute('data-add-error', '1');
    error.setAttribute('role', 'alert');
    show(error, false);
    body.appendChild(error);
    form.appendChild(body);

    var foot = el('footer', 'hr-roster-dialog-foot');
    var cancel = el('button', 'hr-roster-btn', 'Cancel');
    cancel.setAttribute('type', 'button');
    cancel.setAttribute('data-add-cancel', '1');
    var save = el('button', 'hr-roster-btn hr-roster-btn-primary', 'Add model');
    save.setAttribute('type', 'button');
    save.setAttribute('data-add-save', '1');
    foot.appendChild(cancel);
    foot.appendChild(save);
    form.appendChild(foot);
    dialog.appendChild(form);

    setWaiting(key.box, true);
    setWaiting(model.box, true);
    var parts = { dialog: dialog, provider: provider, key: key, azure: azure, model: model,
        name: name, knobs: knobs, error: error, save: save };
    bindAdd(parts, opts);
    [close, cancel].forEach(function (b) {
        b.addEventListener('click', function () { closeAddDialog(dialog); });
    });
    dialog.addEventListener('close', function () {
        // Closed (Cancel, X, Escape) while a save waits: the save stops at
        // its next step and saves nothing; a list ask still waiting for the
        // project's pause is dropped (fix round 2 item 4).
        parts.closed = true;
        if (parts.relistTimer) clearTimeout(parts.relistTimer);
        parts.relistTimer = null;
        teardown(dialog, key, azure, opts);
    });
    host.appendChild(dialog);
    openModal(dialog);
    provider.focus();
    return dialog;
}

/* refresh: ask again with the key and project now chosen, keeping the list
 * and the chosen model on screen; only the newest ask paints. */
function loadModels(p, provider, refresh) {
    var ask = (p.listAsk || 0) + 1;
    p.listAsk = ask;
    var pool = poolChosen(p.key.select) ? p.key.select.value : '';
    p.listedPool = !!pool;
    return populateModelDropdown(p.model.select, provider, {
        extra: pool ? null : liveExtra(p, provider),
        pool: pool,
        refresh: !!refresh,
        isCurrent: function () { return p.listAsk === ask; }
    }).then(function () {
        if (p.listAsk !== ask) return;
        p.model.select.setAttribute('size', '6');
        filterModels(p.model.select, p.model.search.value, p.model.none);
    });
}

/* A Vertex model list is asked with the chosen saved key and the project
 * typed beside it, so a model served only in a located region lists as
 * verified once the project is right (round 7 fold 3). */
function liveExtra(p, provider) {
    var keyId = p.key.select.value;
    if (provider !== VERTEX || !keyId || keyId === ADD_NEW_KEY) return null;
    var read = readProject(p.key.project);
    return read.value && !read.error ? { api_key_id: keyId, vertex_project: read.value } : null;
}

function bindProject(p, opts) {
    var project = p.key.project;
    // On p, so closing the dialog clears it (no ask after the dialog is gone).
    p.relistTimer = null;
    project.input.addEventListener('input', function () {
        if (p.relistTimer) clearTimeout(p.relistTimer);
        if (gone(p)) return;
        p.relistTimer = setTimeout(function () {
            p.relistTimer = null;
            if (gone(p)) return;
            // The project rides the list ask only with a saved key (liveExtra);
            // with none, or a new key not saved yet, asking again asks the same.
            var keyId = p.key.select.value;
            if (p.provider.value !== VERTEX || !keyId || keyId === ADD_NEW_KEY) return;
            if (poolChosen(p.key.select)) return;   // a pool's keys carry their own projects
            if (!readProject(project).error) loadModels(p, VERTEX, true);
        }, RELIST_MS);
    });
    p.key.select.addEventListener('change', function () { followChosenKey(p, opts); });
}

/* A key or pool chosen: a Vertex model's project follows a single key, and is
 * not asked for a pool; the model list is asked again for a pool, and for the
 * first key chosen after one. */
function followChosenKey(p, opts) {
    var onPool = poolChosen(p.key.select);
    if (p.provider.value === VERTEX) {
        showProjectField(p.key.project, !onPool);
        if (!onPool) followKey(p.key.project, p.key.knownKeys || opts.keys, p.key.select.value, '');
        loadModels(p, VERTEX, true);
        return;
    }
    if (onPool || p.listedPool) loadModels(p, p.provider.value, true);
}

function bindAdd(p, opts) {
    var depSel = p.azure.querySelector('[data-azure-deployment]');
    depSel.addEventListener('change', function () {
        var opt = depSel.querySelector('option[value="' + depSel.value + '"]');
        var m = opt && opt.getAttribute('data-deployment-model');
        loadAddKnobs(p.knobs, 'openai', m || depSel.value || 'azure-deployment');
    });
    p.provider.addEventListener('change', function () {
        var v = p.provider.value;
        var isAzure = v === AZURE_ID;
        show(p.azure, isAzure);
        show(p.model.box, !isAzure);
        show(p.key.box, !isAzure && !KEYLESS[v]);
        setWaiting(p.key.box, !v, v ? '' : 'Choose a provider first.');
        setWaiting(p.model.box, !v, v ? '' : 'Choose a provider first.');
        p.model.search.value = '';
        show(p.error, false);
        // A new provider starts the project afresh; any other provider never sends one.
        p.key.project.input.value = '';
        p.key.project.typed = false;
        showProjectField(p.key.project, v === VERTEX);
        if (isAzure) {
            loadAddKnobs(p.knobs, 'openai', 'azure-deployment');
            return;
        }
        if (!KEYLESS[v]) {
            refreshKeyChoices(p.key, v, opts.keys).then(function () {
                if (p.provider.value !== v) return;
                // the one choice was picked for the person: a pool lists as a pool
                if (poolChosen(p.key.select)) followChosenKey(p, opts);
                else if (v === VERTEX) {
                    followKey(p.key.project, p.key.knownKeys || opts.keys, p.key.select.value, '');
                }
            });
        }
        loadModels(p, v);
        loadAddKnobs(p.knobs, v, p.model.select.value);
    });
    p.key.box.addEventListener('hr:key-saved', function () {
        if (!p.model.select.value || p.provider.value === VERTEX) {
            loadModels(p, p.provider.value, !!p.model.select.value);
        }
    });
    bindProject(p, opts);
    p.model.search.addEventListener('input', function () {
        var vis = filterModels(p.model.select, p.model.search.value, p.model.none);
        if (vis.length === 1) {
            p.model.select.value = vis[0].value;
            loadAddKnobs(p.knobs, p.provider.value, vis[0].value);
        }
    });
    p.model.select.addEventListener('change', function () {
        loadAddKnobs(p.knobs, p.provider.value, p.model.select.value);
    });
    bindKeyStep(p.key, p.provider);
    p.save.addEventListener('click', function () {
        // A second press while the first is still checking or saving is ignored.
        if (p.busy) return;
        p.busy = true;
        saveNewModel(p, opts).finally(function () { p.busy = false; });
    });
}

/* True once the dialog was closed (Cancel, X, Escape) or taken off the page
 * while a save waited: that save stops and saves nothing (fix round 2 1). */
function gone(p) {
    return !!p.closed || p.dialog.isConnected === false;
}

function fail(p, text) {
    p.error.textContent = text;
    show(p.error, true);
    toast(text);
}

async function saveNewModel(p, opts) {
    show(p.error, false);
    if (knobsInvalid(p.knobs)) {
        fail(p, 'One of the defaults needs a fix before saving. It is marked above.');
        return;
    }
    // The provider is read once, at the press: the dropdown stays usable while
    // a typed key saves, and every later decision in this save follows the
    // model being saved, never what the dropdown says by then (fix round 3 2).
    var provider = p.provider.value;
    if (provider === AZURE_ID) return saveAzureModel(p, opts);
    var free = p.dialog.querySelector('[data-model-free-text]');
    var modelId = (free && free.value) || p.model.select.value || '';
    if (!provider || !modelId) {
        fail(p, 'Choose a provider and a model first.');
        return;
    }
    var agent = {
        id: (provider + '-' + modelId).replace(/[^a-z0-9-]+/gi, '-').toLowerCase()
            + '-' + Date.now().toString(36),
        name: (p.name.value || '').trim() || modelId,
        provider: provider,
        model: modelId,
        enabled: true,
        parameters: readKnobValues(p.knobs)
    };
    var vertex = agent.provider === VERTEX;
    // The project typed for this model, read at the press too (a provider
    // change clears the field); a wrong one is fixed before any key is saved.
    var project = vertex && !poolChosen(p.key.select) ? readTypedProject(p) : null;
    if (project && project.error) return;
    // A key typed here and not saved yet is saved to the key list first.
    var key = KEYLESS[agent.provider] ? {} : await keyChoice(p.key, agent.provider, true);
    if (gone(p)) return;   // closed while the key was saved: nothing more is saved
    if (key.error) {
        fail(p, key.error);
        return;
    }
    if (key.api_key_id) agent.api_key_id = key.api_key_id;
    if (key.api_key_pool) agent.api_key_pool = key.api_key_pool;   // no project, no single-key check
    if (vertex && !agent.api_key_pool && !(await checkVertex(p, agent, project ? project.value : '', opts))) return;
    if (gone(p)) return;   // closed during the check: the model is not added
    p.save.disabled = true;
    p.save.textContent = 'Adding...';
    var res = null;
    try {
        res = await postManage({ action: 'add', agent: agent });
    } catch (err) {
        res = null;
    }
    p.key.value.value = '';
    p.save.disabled = false;
    p.save.textContent = 'Add model';
    if (!res || !res.ok) {
        var why = res ? await readError(res) : 'HyperRelay did not answer.';
        fail(p, 'Could not add the model.' + (why ? ' ' + why : ''));
        return;
    }
    toast(vertex && !agent.api_key_pool ? reachableText('Added', agent.name) : 'Added ' + agent.name + '.');
    announceModels();
    closeAddDialog(p.dialog);
    if (typeof opts.onSaved === 'function') opts.onSaved(agent);
}

/* The project typed beside the key, checked for shape; a wrong one is said
 * beside the field, which takes focus. */
function readTypedProject(p) {
    var field = p.key.project;
    var read = readProject(field);
    if (read.error) {
        setProjectMessage(field, read.error, 'error');
        focusProject(field);
    } else {
        field.input.value = read.value;   // shown as it is saved: trimmed, lower case
    }
    return read;
}

/* B1: before a Vertex model is saved, the free count check asks Google Cloud
 * with the key and the project read at the press. Saved only on a Vertex
 * answer; anything else is said beside the project field (or, when
 * HyperRelay itself did not answer, the saved key is gone, or the field is
 * hidden now, in the dialog), and nothing is saved. */
async function checkVertex(p, agent, projectId, opts) {
    var field = p.key.project;
    p.save.disabled = true;
    p.save.textContent = 'Checking...';
    var r = await probeVertex({ keyId: agent.api_key_id, model: agent.model, project: projectId,
        again: 'Add model' });
    if (gone(p)) return false;   // the dialog is gone: say nothing, save nothing
    p.save.disabled = false;
    p.save.textContent = 'Add model';
    // Switched away from Vertex meanwhile: the project field is hidden, so
    // the answer is said in the dialog line and the key step is left alone.
    var shown = p.provider.value === VERTEX;
    if (inDialog(r) || (!r.ok && !shown)) {
        fail(p, r.text);
        // a saved key deleted elsewhere leaves the list, so it is not chosen again
        // (then the project and the list follow the key now chosen, as on a pick)
        if (r.kind === 'key' && shown) {
            refreshKeyChoices(p.key, VERTEX, opts.keys).then(function () {
                followKey(field, p.key.knownKeys || opts.keys, p.key.select.value, '');
                loadModels(p, VERTEX, true);
            });
        }
        return false;
    }
    if (!r.ok) {
        setProjectMessage(field, r.text, r.kind);
        focusProject(field);
        return false;
    }
    agent.model = r.result.resolved_model || agent.model;
    if (projectId) agent.vertex_project = projectId;
    return true;
}

async function saveAzureModel(p, opts) {
    var read = readAzureAgent(p.azure);
    if (read.error) {
        fail(p, read.error);
        return;
    }
    var agent = read.agent;
    var params = readKnobValues(p.knobs);
    params.azure_openai = agent.azure;
    delete agent.azure;
    agent.id = ('azure-' + agent.model).replace(/[^a-z0-9-]+/gi, '-').toLowerCase()
        + '-' + Date.now().toString(36);
    if ((p.name.value || '').trim()) agent.name = p.name.value.trim();
    agent.enabled = true;
    agent.parameters = params;
    var res = await postManage({ action: 'add', agent: agent });
    scrubKey(p.azure);
    if (!res || !res.ok) {
        fail(p, 'Could not add the model.');
        return;
    }
    toast('Added ' + (agent.name || agent.model) + '.');
    announceModels();
    closeAddDialog(p.dialog);
    if (typeof opts.onSaved === 'function') opts.onSaved(agent);
}

/* The key list shows who uses each key: tell it a model was added. */
function announceModels() {
    if (typeof window.dispatchEvent === 'function' && typeof CustomEvent === 'function') {
        window.dispatchEvent(new CustomEvent('hr:models-changed'));
    }
}

function openModal(dialog) {
    if (typeof dialog.showModal === 'function') {
        if (!dialog.open) dialog.showModal();
    } else {
        dialog.setAttribute('open', '');
        dialog.open = true;
    }
}

function closeAddDialog(dialog) {
    if (typeof dialog.close === 'function' && dialog.open) {
        dialog.close();
        return;
    }
    dialog.open = false;
    dialog.removeAttribute('open');
    dialog.dispatchEvent({ type: 'close', target: dialog });
}

function teardown(dialog, key, azure, opts) {
    if (key.value) key.value.value = '';
    scrubKey(azure);
    if (dialog.parentNode) dialog.parentNode.removeChild(dialog);
    if (opts.returnFocus && typeof opts.returnFocus.focus === 'function'
        && opts.returnFocus.isConnected !== false) {
        opts.returnFocus.focus();
    }
}

export { openAddDialog, paintKeySelect, ADD_NEW_KEY };
