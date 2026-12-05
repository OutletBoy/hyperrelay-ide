/*
 * sf-1c: one model's edit view -- everything that used to crowd the card
 * (key status, last used, last error, provider, model, endpoint, every knob)
 * lives here, behind the row's "..." > Edit. A <dialog>: centred on desktop,
 * a full-height sheet in the phone shell (roster.css).
 *
 * Save writes the same fields as before through the same route:
 * POST /api/agents/manage {action: 'update', agent: {name, parameters}}.
 * settingslift S4: the API key is chosen from the saved keys of the model's
 * provider, by name; a change is copied on the server
 * (POST /api/agents/share-key {to_agent_id, key_id}) -- the key never
 * reaches the page.
 * argonglobal-b: a Google Vertex AI model also shows its Google Cloud project
 * (roster-vertex-project.js). The project is saved with the key, so a key
 * change goes FIRST, carrying the project, and the other fields after; a
 * key change that fails leaves the model as it was.
 * keypool-b2a: the key list also offers the provider's KEY POOLS, labelled as
 * pools. A pool is chosen through the same share-key route ({key_id: the pool
 * id}, never a project: each pool key carries its own) and skips the Vertex
 * check. The key line names the pool. A pool deleted elsewhere is said
 * ([data-edit-pool-gone]) and the person chooses a key; leaving a pool for no
 * key is refused by the server, and its sentence is shown here.
 */
'use strict';

import { loadKnobPanel, readKnobValues, knobsInvalid } from './roster-knobs.js';
import { paintProjectField, readProject, setProjectMessage, focusProject, followKey,
    probeVertex, inDialog, showProjectField } from './roster-vertex-project.js';
import { isPool, poolLabel, poolChosen } from './roster-add-key.js';
import { populateModelDropdown } from './roster-model-list.js';
import { NAME_CAP } from './settings-dialog-fields.js';

var MANAGE_URL = '/api/agents/manage';
var KEYS_URL = '/api/agents/keys';
var SHARE_URL = '/api/agents/share-key';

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

function statusLine(kind, label, value) {
    var row = el('div', 'hr-roster-status');
    row.setAttribute('data-card-status', kind);
    row.appendChild(el('span', 'hr-roster-status-label', label));
    row.appendChild(el('span', 'hr-roster-status-value', value));
    return row;
}

function azureEndpoint(agent) {
    var az = agent && agent.parameters && agent.parameters.azure_openai;
    return (az && (az.endpoint || az.base_url)) || '';
}

async function loadKnobs(host, agent, line) {
    var manifest = await loadKnobPanel(host, agent.provider || '', agent.model || '',
        agent.parameters || {});
    var d = manifest && manifest.roster_defaults;
    var wired = !!(d && d.effort && d.effort.wired);
    if (line) line.textContent = wired ? DEFAULTS_LINE : DEFAULTS_LINE_NO_EFFORT;
    host.setAttribute('data-knobs-loaded', '1');
}

/* settingslift S5: the panel sets what NEW chats start with. The chat box
 * keeps its own quick controls (model, role); its effort chips write this
 * same saved value (phone-model-sheet.js writeParam), so the line says so
 * instead of implying a second, separate setting. */
var DEFAULTS_LINE = 'New chats with this model start with these. Changing effort from the '
    + 'chat box changes this same setting.';
/* A model whose effort is Coming soon has no chat-box effort to point at. */
var DEFAULTS_LINE_NO_EFFORT = 'New chats with this model start with these.';

var EMPTY_LIST_HINT = 'No models loaded yet -- check the key first.';
var STALE_RELOAD_LINE = 'Updated in another window -- reloaded.';

function savedModelOf(agent) {
    if (!agent) return '';
    if (agent.provider === 'claude_code' && agent.parameters && agent.parameters.claude_code_model) {
        return String(agent.parameters.claude_code_model);
    }
    return String(agent.model || '');
}

function notifyModelChanged(modelId) {
    var text = 'Model changed to ' + modelId;
    if (typeof window !== 'undefined') {
        if (window.SettingsUndo && typeof window.SettingsUndo.showToast === 'function') {
            window.SettingsUndo.showToast(text, { noUndo: true });
            return;
        }
        if (typeof window.showToast === 'function') {
            window.showToast(text, 'success');
        }
    }
}

/* Searchable model picker shared with Add a model via populateModelDropdown. */
function paintModelPicker(body, agent) {
    var box = el('div', 'hr-roster-edit-field');
    box.setAttribute('data-edit-model-field', '1');
    box.appendChild(el('span', 'hr-roster-step-label', 'Model'));
    var search = el('input', 'hr-roster-input hr-roster-search');
    search.setAttribute('type', 'search');
    search.setAttribute('data-edit-model-search', '1');
    search.setAttribute('aria-label', 'Search models');
    search.setAttribute('placeholder', 'Search models');
    box.appendChild(search);
    var host = el('div', 'hr-roster-model-host');
    var select = el('select', 'hr-roster-select');
    select.setAttribute('data-edit-model-select', '1');
    select.setAttribute('aria-label', 'Model');
    var cur = savedModelOf(agent);
    var initOpt = el('option', null, cur || 'Loading models...');
    initOpt.value = cur;
    select.appendChild(initOpt);
    host.appendChild(select);
    box.appendChild(host);
    var hint = el('p', 'hr-roster-step-hint', EMPTY_LIST_HINT);
    hint.setAttribute('data-edit-model-hint', '1');
    show(hint, false);
    box.appendChild(hint);
    search.addEventListener('input', function () {
        var q = String(search.value || '').trim().toLowerCase();
        Array.prototype.forEach.call(select.options, function (o) {
            if (!o.value || o.value === select.value) {
                o.hidden = false;
                return;
            }
            var hay = (o.value + ' ' + (o.textContent || '')).toLowerCase();
            o.hidden = !!q && hay.indexOf(q) === -1;
        });
    });
    body.appendChild(box);
    return { box: box, host: host, search: search, select: select, hint: hint };
}

async function loadModelChoices(view, agent) {
    var picker = view.modelPicker;
    if (!picker) return;
    var gen = (view.state.modelGen = (view.state.modelGen || 0) + 1);
    var isPoolKey = !!(view.keySel && poolChosen(view.keySel));
    var pool = isPoolKey ? view.keySel.value : (!view.keySel && agent.api_key_pool ? agent.api_key_pool : '');
    var extra = {};
    if (!pool && view.keySel && view.keySel.value) extra.api_key_id = view.keySel.value;
    if (!pool && view.project) {
        var pv = String(view.project.input.value || '').trim();
        if (pv) extra.vertex_project = pv;
    }
    var current = savedModelOf(agent);
    await populateModelDropdown(picker.select, agent.provider || '', {
        extra: extra,
        pool: pool,
        isCurrent: function () { return gen === view.state.modelGen; }
    });
    if (gen !== view.state.modelGen) return;
    var listed = {};
    var count = 0;
    Array.prototype.forEach.call(picker.select.options, function (o) {
        if (o.value && !o.getAttribute('data-typed-option')) {
            listed[o.value] = true;
            count += 1;
        }
    });
    view.state.listedModels = listed;
    view.state.listEmpty = count === 0;
    if (count === 0) {
        // Remove Add dialog's unverified free-text fallback; Edit keeps saved model and hints.
        var stale = picker.host.querySelectorAll('[data-model-free-text], [data-typed-not-verified]');
        for (var i = 0; i < stale.length; i++) {
            if (stale[i].parentNode) stale[i].parentNode.removeChild(stale[i]);
        }
        while (picker.select.firstChild) picker.select.removeChild(picker.select.firstChild);
        var keepOpt = el('option', null, current || 'No models available');
        keepOpt.value = current;
        if (current) keepOpt.setAttribute('data-current-saved-model', '1');
        picker.select.appendChild(keepOpt);
        picker.select.value = current;
        picker.select.setAttribute('data-edit-list-empty', '1');
        show(picker.hint, true);
        return;
    }
    picker.select.removeAttribute('data-edit-list-empty');
    show(picker.hint, false);
    if (current && !listed[current]) {
        var curOpt = el('option', null, current + ' (current)');
        curOpt.value = current;
        curOpt.setAttribute('data-current-saved-model', '1');
        picker.select.appendChild(curOpt);
    }
    if (current) picker.select.value = current;
}

/* Build the edit view inside the row; it stays closed until Edit is chosen. */
function paintEditView(card, agent, info, onSaved) {
    var dialog = el('dialog', 'hr-roster-dialog hr-roster-edit');
    dialog.setAttribute('data-card-edit-view', agent.id);
    dialog.setAttribute('aria-label', 'Edit ' + (agent.name || agent.id));
    var form = el('form', 'hr-roster-dialog-form');
    form.addEventListener('submit', function (ev) { if (ev && ev.preventDefault) ev.preventDefault(); });

    var head = el('header', 'hr-roster-dialog-head');
    var headTitle = el('h2', 'hr-roster-dialog-title', agent.name || agent.id);
    head.appendChild(headTitle);
    var close = el('button', 'hr-roster-dialog-close', '\u00d7');
    close.setAttribute('type', 'button');
    close.setAttribute('aria-label', 'Close');
    close.setAttribute('data-edit-cancel', '1');
    head.appendChild(close);
    form.appendChild(head);

    var body = el('div', 'hr-roster-dialog-body');
    var staleNote = el('p', 'hr-roster-step-hint', STALE_RELOAD_LINE);
    staleNote.setAttribute('data-edit-stale-note', '1');
    staleNote.setAttribute('role', 'status');
    staleNote.setAttribute('aria-live', 'polite');
    show(staleNote, false);
    body.appendChild(staleNote);

    var nameBox = el('label', 'hr-roster-edit-field');
    nameBox.appendChild(el('span', 'hr-roster-step-label', 'Display name'));
    var name = el('input', 'hr-roster-input');
    name.setAttribute('data-edit-name', '1');
    name.setAttribute('aria-label', 'Display name');
    name.setAttribute('maxlength', String(NAME_CAP));   // modelname-b; an older longer name still shows
    name.value = agent.name || '';
    nameBox.appendChild(name);
    body.appendChild(nameBox);

    var facts = el('div', 'hr-roster-card-meta');
    facts.appendChild(statusLine('provider', 'Provider', info.providerLabel));
    facts.appendChild(statusLine('key', 'Key', keyStatus(info)));
    facts.appendChild(statusLine('last-used', 'Last used',
        agent.last_used || agent.api_key_last_used || 'Never'));
    facts.appendChild(statusLine('last-error', 'Last error', agent.last_error || 'None'));
    var endpoint = azureEndpoint(agent);
    if (endpoint) facts.appendChild(statusLine('endpoint', 'Endpoint', endpoint));
    body.appendChild(facts);
    var keySel = !info.keyless && !endpoint ? paintKeyPicker(body) : null;
    var state = { keys: [], poolGone: paintPoolGone(body, info), listedModels: {}, listEmpty: false, modelGen: 0 };
    var project = agent.provider === 'vertex'
        ? paintProjectField(body, { value: agent.vertex_project || '' }) : null;
    if (project && keySel) followKeyChoice(keySel, project, state);
    var modelPicker = paintModelPicker(body, agent);

    var sub = el('h3', 'hr-roster-edit-sub', 'Defaults for ' + (agent.name || agent.model || agent.id));
    sub.setAttribute('data-defaults-title', '1');
    body.appendChild(sub);
    var line = el('p', 'hr-roster-edit-line', DEFAULTS_LINE);
    line.setAttribute('data-defaults-line', '1');
    body.appendChild(line);
    var knobs = el('div', 'hr-roster-card-knobs');
    knobs.setAttribute('data-card-knobs', agent.id);
    knobs.appendChild(el('p', 'hr-roster-step-hint', 'Loading settings...'));
    body.appendChild(knobs);
    var error = el('p', 'hr-roster-dialog-error');
    error.setAttribute('role', 'alert');
    error.setAttribute('data-edit-error', '1');
    show(error, false);
    body.appendChild(error);
    form.appendChild(body);

    var foot = el('footer', 'hr-roster-dialog-foot');
    var cancel = el('button', 'hr-roster-btn', 'Cancel');
    cancel.setAttribute('type', 'button');
    cancel.setAttribute('data-edit-cancel', '1');
    var save = el('button', 'hr-roster-btn hr-roster-btn-primary', 'Save changes');
    save.setAttribute('type', 'button');
    save.setAttribute('data-edit-save', '1');
    foot.appendChild(cancel);
    foot.appendChild(save);
    form.appendChild(foot);
    dialog.appendChild(form);

    [close, cancel].forEach(function (b) {
        b.addEventListener('click', function () { closeEdit(dialog); });
    });
    var busy = false;
    var flow = null;   // the save in progress; marked closed when the view closes
    var view = { dialog: dialog, knobs: knobs, name: name, line: line, keySel: keySel,
        project: project, state: state, modelPicker: modelPicker, staleNote: staleNote,
        headTitle: headTitle, sub: sub };
    // aimakeup b2: tabs Model | Persona (it was "Who it is"); the make-up panel, the profile's scope
    view.makeup = window.MakeupPanel && window.MakeupPanel.attachSettings ? window.MakeupPanel.attachSettings({
        dialog: dialog, form: form, body: body, foot: foot, save: save, agent: agent }) : null;
    if (keySel) {
        keySel.addEventListener('change', function () { loadModelChoices(view, agent); });
    }
    save.addEventListener('click', function () {
        if (busy) return;   // a second press while saving is ignored
        busy = true;
        var thisSave = { closed: false };
        flow = thisSave;
        saveEdit(agent, { name: name, knobs: knobs, error: error, save: save, keySel: keySel,
            project: project, state: state, flow: thisSave, dialog: dialog,
            modelSel: modelPicker.select }).then(function (ok) {
            if (thisSave !== flow) return;   // closed meanwhile: the view is already reset
            busy = false;
            if (!ok) return;
            closeEdit(dialog);
            if (typeof onSaved === 'function') onSaved();
        }, function () { if (thisSave === flow) busy = false; });
    });
    // Reload open dialog if another window updates this seat (modeldefaults-a).
    if (typeof document !== 'undefined') {
        document.addEventListener('hyperrelay:roster-updated', function () {
            if (!dialog.open || !dialog.isConnected || busy) return;
            var list = (typeof window !== 'undefined' && Array.isArray(window._cachedAgents))
                ? window._cachedAgents : [];
            var fresh = null;
            for (var i = 0; i < list.length; i++) {
                if (list[i] && list[i].id === agent.id) { fresh = list[i]; break; }
            }
            if (!fresh) return;
            var freshModel = savedModelOf(fresh);
            var oldModel = savedModelOf(agent);
            var freshName = fresh.name || '';
            if (freshName === (agent.name || '') && freshModel === oldModel) return;
            agent.name = freshName;
            agent.model = fresh.model || '';
            agent.parameters = Object.assign({}, fresh.parameters || {});
            name.value = freshName;
            headTitle.textContent = freshName || agent.id;
            sub.textContent = 'Defaults for ' + (freshName || agent.model || agent.id);
            if (freshModel) {
                var found = Array.prototype.some.call(modelPicker.select.options,
                    function (o) { return o.value === freshModel; });
                if (!found) {
                    var opt = el('option', null, freshModel);
                    opt.value = freshModel;
                    modelPicker.select.appendChild(opt);
                }
                modelPicker.select.value = freshModel;
            }
            show(staleNote, true);
        });
    }
    // Closed (Cancel, X, Escape) while a save waits: that save stops at its
    // next step and saves nothing, and the view opens again ready to save.
    dialog.addEventListener('close', function () {
        if (flow) flow.closed = true;
        flow = null;
        busy = false;
        save.disabled = false;
        save.textContent = 'Save changes';
    });
    card.appendChild(dialog);
    return view;
}

/* The API key list: the provider's saved keys and key pools (loadKeyChoices
 * fills it when the view opens). */
function paintKeyPicker(body) {
    var keyBox = el('label', 'hr-roster-edit-field');
    keyBox.appendChild(el('span', 'hr-roster-step-label', 'API key'));
    var keySel = el('select', 'hr-roster-select');
    keySel.setAttribute('data-edit-key-select', '1');
    keySel.setAttribute('aria-label', 'API key');
    keySel.appendChild(el('option', null, 'Loading your keys...'));
    keyBox.appendChild(keySel);
    body.appendChild(keyBox);
    return keySel;
}

/* keypool-b2a: a model on a pool names the pool; one whose pool went says so. */
var POOL_GONE_LINE = 'The key pool this model used is no longer saved. Choose a key or another pool.';

/* The "no key" hint, and the pool-gone line (hidden until the key list
 * shows the pool is no longer saved). Returns the pool-gone line. */
function paintPoolGone(body, info) {
    if (!info.keyless && !info.hasKey && !info.poolGone) {
        body.appendChild(el('p', 'hr-roster-step-hint',
            'This model has no key. Choose a saved key, or add one under API keys above.'));
    }
    var poolGone = el('p', 'hr-roster-step-hint', POOL_GONE_LINE);
    poolGone.setAttribute('data-edit-pool-gone', '1');
    show(poolGone, false);
    body.appendChild(poolGone);
    return poolGone;
}

/* A Vertex model's project field follows the key chosen: a key pool hides it
 * (each pool key carries its own project); leaving the pool, or choosing a
 * different single key, shows it again with that key's project. */
function followKeyChoice(keySel, project, state) {
    keySel.addEventListener('change', function () {
        showProjectField(project, !poolChosen(keySel));
        if (poolChosen(keySel)) return;
        var current = keySel.getAttribute('data-current-key') || '';
        var changed = !!keySel.value && keySel.value !== current;
        // concern 5: the form says that a different key clears the project
        show(project.note, changed);
        followKey(project, state.keys, keySel.value, changed ? '' : project.saved);
    });
}

function keyStatus(info) {
    if (info.keyless) return 'Not needed';
    if (info.poolName) return 'Key pool ' + info.poolName;
    if (info.poolGone) return 'Key pool gone';
    return info.hasKey ? 'Saved' : 'Missing';
}

/* The saved keys of this model's provider, by name, then its key pools; the
 * one it uses chosen. goneLine: shown when its pool is no longer saved. */
async function loadKeyChoices(select, agent, goneLine) {
    var keys = [];
    try {
        var resp = await fetch(KEYS_URL);
        if (resp.ok) {
            keys = (await resp.json()).keys || [];
            keys.loaded = true;   // an answer, as roster-cards.js loadKeys marks it: a pool missing from it is gone
        }
    } catch (err) {
        keys = [];
    }
    while (select.firstChild) select.removeChild(select.firstChild);
    var none = el('option', null, 'No key');
    none.value = '';
    select.appendChild(none);
    var current = '';
    var fits = keys.filter(function (k) { return k && k.provider === agent.provider; });
    fits.filter(function (k) { return !isPool(k); }).concat(fits.filter(isPool)).forEach(function (k) {
        var o = el('option', null, isPool(k) ? poolLabel(k) : k.name);
        o.value = k.id;
        if (isPool(k)) o.setAttribute('data-key-kind', 'pool');
        select.appendChild(o);
        if (isPool(k) ? k.id === agent.api_key_pool : (k.agent_ids || []).indexOf(agent.id) !== -1) current = k.id;
    });
    select.value = current;
    select.setAttribute('data-current-key', current);
    select.setAttribute('data-current-kind', current && poolChosen(select) ? 'pool' : '');
    // only a list that answered can say the pool went -- an empty answer too (fix round 2, CQ 7)
    if (goneLine) show(goneLine, !!keys.loaded && !!agent.api_key_pool && current !== agent.api_key_pool);
    return keys;
}

/* A key change carries the project when there is one (round 7 fold 2); with
 * none named the server clears the old key's project. */
async function shareKey(agent, keyId, project) {
    var body = { to_agent_id: agent.id, key_id: keyId };
    if (project) body.vertex_project = project;
    try {
        var res = await fetch(SHARE_URL, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body)
        });
        var data = await res.json().catch(function () { return {}; });
        return res.ok ? '' : (data.error || 'The key was not changed.');
    } catch (err) {
        return 'HyperRelay did not answer. The key was not changed.';
    }
}

/* The key list shows who uses each key: tell it a key changed. */
function announceKeyChange() {
    if (typeof window.dispatchEvent === 'function' && typeof CustomEvent === 'function') {
        window.dispatchEvent(new CustomEvent('hr:models-changed'));
    }
}

/* True once the view was closed while this save waited (paintEditView). */
function closed(f) {
    return !!(f.flow && f.flow.closed) || (!!f.dialog && f.dialog.isConnected === false);
}

function say(error, text) {
    error.textContent = text;
    show(error, true);
}

/* A Vertex model whose key or project changed is checked first (the free
 * count check, never borrowing the old project). Resolves {ok, project,
 * changed}; a refusal is said beside the field and nothing is saved. */
async function checkProject(agent, f, newKey) {
    var project = f.project;
    if (!project) return { ok: true };
    var read = readProject(project);
    if (read.error) {
        setProjectMessage(project, read.error, 'error');
        focusProject(project);
        return { ok: false };
    }
    project.input.value = read.value;
    var changed = read.value !== String(project.saved || '').trim().toLowerCase();
    if (!newKey && !changed) return { ok: true, project: read.value, changed: false };
    var current = f.keySel ? f.keySel.getAttribute('data-current-key') || '' : '';
    f.save.disabled = true;
    f.save.textContent = 'Checking...';
    var r = await probeVertex({ keyId: newKey || current, fromAgentId: agent.id, model: agent.model,
        project: read.value, again: 'Save changes', useSaved: false });
    if (closed(f)) return { ok: false };   // the view was closed: say nothing, save nothing
    f.save.disabled = false;
    f.save.textContent = 'Save changes';
    if (inDialog(r)) {
        say(f.error, r.text);
        // a saved key deleted elsewhere leaves the list, so it is not chosen again
        if (r.kind === 'key' && f.keySel) {
            loadKeyChoices(f.keySel, agent, f.state.poolGone).then(function (keys) { f.state.keys = keys; });
        }
        return { ok: false };
    }
    if (!r.ok) {
        setProjectMessage(project, r.text, r.kind);
        focusProject(project);
        return { ok: false };
    }
    return { ok: true, project: read.value, changed: changed };
}

async function saveEdit(agent, f) {
    if (knobsInvalid(f.knobs)) {
        say(f.error, 'One setting needs a fix before saving. It is marked above.');
        return false;
    }
    show(f.error, false);
    var keySel = f.keySel;
    var newKey = keySel && keySel.value && keySel.value !== keySel.getAttribute('data-current-key')
        ? keySel.value : '';
    // a key pool skips the Vertex check: its keys carry their own projects
    var check = keySel && poolChosen(keySel) ? { ok: true } : await checkProject(agent, f, newKey);
    if (!check.ok || closed(f)) return false;
    // The key change and the update: Save says so and cannot be pressed.
    f.save.disabled = true;
    f.save.textContent = 'Saving...';
    var ok = await writeEdit(agent, f, newKey, check);
    if (!closed(f)) {   // a closed view was already reset by its close
        f.save.disabled = false;
        f.save.textContent = 'Save changes';
    }
    return ok;
}

/* The server accepted the key change: it now holds the new key and the
 * project sent with it, or none (fix round 3 item 1). The view holds the
 * same, so opening it again shows that project, a different one typed then
 * is a change, and the same key is not changed twice. */
function keyChanged(f, newKey, check) {
    if (f.keySel) {
        f.keySel.setAttribute('data-current-key', newKey);
        f.keySel.setAttribute('data-current-kind', poolChosen(f.keySel) ? 'pool' : '');
    }
    if (f.project) {
        f.project.saved = check.project || '';
        show(f.project.note, false);   // the key now chosen is the current one
    }
}

async function writeEdit(agent, f, newKey, check) {
    // Round 7 fold 2: the key first, with its project; a failed change saves nothing else.
    if (newKey) {
        var why = await shareKey(agent, newKey, check.project);
        if (!why) keyChanged(f, newKey, check);   // on every path, closed or not
        // Closed while the key changed: the key change stands (it was sent), the
        // other fields are not saved behind the person's back.
        if (closed(f)) {
            if (!why) announceKeyChange();
            return false;
        }
        if (why) {
            say(f.error, why);
            return false;
        }
    }
    var patch = {
        name: (f.name.value || '').trim() || agent.name || agent.id,
        // A key read back as undefined is dropped by JSON.stringify: the model's
        // default again (the server replaces parameters wholesale on update).
        parameters: Object.assign({}, agent.parameters || {}, readKnobValues(f.knobs))
    };
    var chosenModel = f.modelSel ? String(f.modelSel.value || '').trim() : '';
    var savedModel = savedModelOf(agent);
    var selectedOpt = f.modelSel && f.modelSel.selectedOptions ? f.modelSel.selectedOptions[0] : null;
    var typedChoice = !!(selectedOpt && selectedOpt.getAttribute && selectedOpt.getAttribute('data-typed-option'));
    var modelChanged = !!chosenModel && chosenModel !== savedModel;
    if (chosenModel && (typedChoice || (modelChanged && !(f.state.listedModels && f.state.listedModels[chosenModel])))) {
        say(f.error, 'That model is not in this key\'s list. Choose a model from the list.');
        return false;
    }
    if (modelChanged) {
        patch.model = chosenModel;
        if (agent.provider === 'claude_code') {
            patch.parameters.claude_code_model = chosenModel;
        }
    }
    // Same key, new project: saved with the other fields. An old record whose
    // project was never touched sends none, so nothing about it changes.
    if (!newKey && check.changed) patch.vertex_project = check.project;
    // keypool-b2a: "No key" chosen for a model on a pool: the server answers
    // what to do instead, and that sentence is shown
    var leaving = !!f.keySel && !f.keySel.value && f.keySel.getAttribute('data-current-kind') === 'pool';
    if (leaving) patch.api_key_pool = '';
    var res = null;
    try {
        res = await fetch(MANAGE_URL, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ action: 'update', agent_id: agent.id, agent: patch })
        });
    } catch (err) {
        res = null;
    }
    if (newKey) announceKeyChange();
    if (closed(f)) return false;
    if (!res || !res.ok) {
        // Show the server's own error sentence while keeping the dialog open.
        var said = res ? await res.json().then(function (d) {
            return d && typeof d.error === 'string' && d.error.trim() ? d.error : '';
        }, function () { return ''; }) : '';
        if (newKey) {
            say(f.error, said
                ? 'The key was changed, but the other changes were not saved (' + said + '). Try again.'
                : 'The key was changed, but the other changes were not saved. Try again.');
        } else {
            say(f.error, said || 'Could not save the changes. Try again.');
        }
        return false;
    }
    agent.name = patch.name;
    if (modelChanged) {
        agent.model = chosenModel;
        if (agent.provider === 'claude_code') {
            agent.parameters = Object.assign({}, agent.parameters || {}, { claude_code_model: chosenModel });
        }
        notifyModelChanged(chosenModel);
    }
    return true;
}

function openEdit(view, agent) {
    var d = view.dialog;
    if (typeof d.showModal === 'function') {
        if (!d.open) d.showModal();
    } else {
        d.setAttribute('open', '');
        d.open = true;
    }
    if (view.staleNote) show(view.staleNote, false);
    if (view.makeup) view.makeup.opened();
    if (view.knobs.getAttribute('data-knobs-loaded') !== '1') loadKnobs(view.knobs, agent, view.line);
    if (view.keySel) {
        loadKeyChoices(view.keySel, agent, view.state.poolGone).then(function (keys) {
            view.state.keys = keys;
            if (view.project) showProjectField(view.project, !poolChosen(view.keySel));
            loadModelChoices(view, agent);
        });
    } else {
        loadModelChoices(view, agent);
    }
    if (view.project) {
        // Opened again: the saved project, as the key list is re-read as saved.
        view.project.input.value = view.project.saved;
        view.project.typed = false;
        setProjectMessage(view.project, '', '');
        show(view.project.note, false);
    }
    if (typeof view.name.focus === 'function') view.name.focus();
}

function closeEdit(dialog) {
    if (dialog.__mkpHold && dialog.__mkpHold()) return;   // unsaved words in Persona: asked first
    if (typeof dialog.close === 'function' && dialog.open) {
        dialog.close();
        return;
    }
    dialog.open = false;
    dialog.removeAttribute('open');
    if (typeof dialog.close !== 'function' && typeof dialog.dispatchEvent === 'function') {
        dialog.dispatchEvent({ type: 'close', target: dialog });   // no native dialog: say so
    }
}

export { paintEditView, openEdit, closeEdit };
