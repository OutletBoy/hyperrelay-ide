/*
 * argonglobal-b: the "Google Cloud project" field of a Vertex model, shared by
 * the Add a model dialog (roster-add-dialog.js) and the edit view
 * (roster-edit.js).
 *
 * Some Gemini models (Gemini 4 Argon) are served only in Google's global
 * region, which needs the Google Cloud project in the request; the project is
 * saved WITH the key it belongs to. This module owns the field, its hint, the
 * in-place message (needs a project / not a project ID / refused for that
 * project) and the free save-time check (POST /api/agents/probe-key, a count
 * call through the server's one Vertex URL builder -- never a paid call).
 *
 * The server is the authority (server/engine_rebuild/vertex_url.py
 * clean_project); the two refusal sentences below are its words, kept equal by
 * tests/test_argonglobal_b_settings.py so the page and the server never say
 * different things.
 *
 * Plan: docs/PLANS/rebuild-engine/2026-10-25-argonglobal-argon-on-vertex-in-the-global-region.md
 */
'use strict';

var PROBE_URL = '/api/agents/probe-key';

/* Equal to server/engine_rebuild/vertex_url.py (parity test). */
var PROJECT_NUMBER_MESSAGE = 'Use your Google Cloud project ID (the name with letters, shown in the '
    + "console's project picker), not the project number.";
var PROJECT_SHAPE_MESSAGE = 'That is not a Google Cloud project ID. A project ID is 6 to 30 '
    + 'lower-case letters, digits and hyphens, starting with a letter; find '
    + "it in the console's project picker.";
/* Google's project-id shape (the server's _PROJECT_ID). */
var PROJECT_ID = /^[a-z][a-z0-9-]{4,28}[a-z0-9]$/;

var HINT = "The project ID from the Google Cloud console's project picker (like my-project-123), "
    + 'not the number. Needed for models Google serves only in its global region.';
var KEY_CHANGE_NOTE = 'The project is saved with the key: a different key clears it '
    + 'unless you enter one here.';
var OFFLINE = 'HyperRelay could not check the key: it did not answer. '
    + 'Check that it is still running, then try again.';
/* The server's reasons for a saved key (or model) that is gone: said in the
 * dialog's error line, not under the project (equal to agent_probe.py's
 * DIALOG_REASONS, parity test). */
var DIALOG_REASONS = ['saved_key_gone', 'model_gone'];
var BUSY = 'Google Cloud is busy or over its limit -- try again in a minute.';

var seq = 0;

function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
}

function show(node, on) {
    if (!node) return;
    node.hidden = !on;
    if (on) node.removeAttribute('hidden');
    else node.setAttribute('hidden', 'true');
}

/* The field: label, input, hint, the in-place message and (edit view) the
 * key-change note. ``opts.value`` prefills it (an old record has none). */
function paintProjectField(host, opts) {
    var o = opts || {};
    seq += 1;
    var id = 'hr-vertex-project-' + seq;
    var wrap = el('div', 'hr-vertex-project');
    wrap.setAttribute('data-vertex-project-field', '1');
    var label = el('label', 'hr-roster-step-label hr-vertex-project-label', 'Google Cloud project');
    label.setAttribute('for', id);
    wrap.appendChild(label);
    var input = el('input', 'hr-roster-input hr-vertex-project-input');
    input.id = id;
    input.setAttribute('type', 'text');
    input.setAttribute('data-vertex-project', '1');
    input.setAttribute('placeholder', 'my-project-123');
    input.setAttribute('autocomplete', 'off');
    input.setAttribute('autocapitalize', 'none');
    input.setAttribute('spellcheck', 'false');
    input.setAttribute('aria-describedby', id + '-hint ' + id + '-msg');
    input.value = o.value || '';
    wrap.appendChild(input);
    var hint = el('p', 'hr-roster-field-help hr-vertex-project-hint', HINT);
    hint.id = id + '-hint';
    hint.setAttribute('data-vertex-project-hint', '1');
    wrap.appendChild(hint);
    var msg = el('p', 'hr-vertex-project-msg');
    msg.id = id + '-msg';
    msg.setAttribute('data-vertex-project-msg', '1');
    msg.setAttribute('role', 'alert');
    show(msg, false);
    wrap.appendChild(msg);
    var note = el('p', 'hr-roster-field-help hr-vertex-project-note', KEY_CHANGE_NOTE);
    note.setAttribute('data-vertex-project-note', '1');
    show(note, false);
    wrap.appendChild(note);
    var parts = { wrap: wrap, input: input, hint: hint, msg: msg, note: note, typed: false,
        saved: o.value || '' };
    input.addEventListener('input', function () {
        parts.typed = true;
        setProjectMessage(parts, '', '');
    });
    // A stray space or capitals are tidied where the person can see it: what
    // the field shows is what is saved.
    input.addEventListener('blur', function () {
        var tidy = String(input.value || '').trim().toLowerCase();
        if (tidy !== input.value) input.value = tidy;
        var read = readProject(parts);
        if (read.error) setProjectMessage(parts, read.error, 'error');
    });
    host.appendChild(wrap);
    return parts;
}

function showProjectField(parts, on) {
    if (!parts) return;
    show(parts.wrap, on);
    if (!on) setProjectMessage(parts, '', '');
}

/* {value, error}: the project id trimmed and lower-cased, '' when none. */
function readProject(parts) {
    var value = String((parts && parts.input.value) || '').trim().toLowerCase();
    if (!value) return { value: '', error: '' };
    if (/^[0-9]+$/.test(value)) return { value: value, error: PROJECT_NUMBER_MESSAGE };
    if (!PROJECT_ID.test(value)) return { value: value, error: PROJECT_SHAPE_MESSAGE };
    return { value: value, error: '' };
}

/* kind: 'needs' (the save asks for the project), 'error', or '' (clear). */
function setProjectMessage(parts, text, kind) {
    if (!parts) return;
    parts.msg.textContent = text || '';
    show(parts.msg, !!text);
    parts.wrap.setAttribute('data-state', text ? (kind || 'error') : '');
    if (text) parts.input.setAttribute('aria-invalid', 'true');
    else parts.input.removeAttribute('aria-invalid');
}

function focusProject(parts) {
    if (!parts) return;
    if (typeof parts.input.scrollIntoView === 'function') parts.input.scrollIntoView({ block: 'center' });
    if (typeof parts.input.focus === 'function') parts.input.focus();
}

/* The project saved with a key (server/api_key_store.py names it on the key
 * list), '' when none. */
function savedProjectFor(keys, keyId) {
    var k = (keys || []).filter(function (x) { return x && x.id === keyId; })[0];
    return (k && typeof k.vertex_project === 'string') ? k.vertex_project : '';
}

/* A key was chosen: put the project saved with it in the field, unless the
 * person typed one (round 7 minor 5). */
function followKey(parts, keys, keyId, fallback) {
    if (!parts || parts.typed) return;
    parts.input.value = keyId ? (savedProjectFor(keys, keyId) || fallback || '') : (fallback || '');
    setProjectMessage(parts, '', '');
}

function chosenRegion(result) {
    var chosen = result && typeof result.vertex_chosen_location === 'string'
        ? result.vertex_chosen_location.trim() : '';
    if (chosen) return chosen;
    var fallback = result && typeof result.vertex_location === 'string'
        ? result.vertex_location.trim() : '';
    return fallback || 'global';
}

function words(result, project, again) {
    var status = result.vertex_status;
    if (result.vertex_project_needed) {
        var name = result.model_display || 'This model';
        var where = chosenRegion(result);
        return { kind: 'needs', text: name + " runs only in Google's " + where + ' region, so it needs '
            + 'your Google Cloud project. Enter the project ID, then press ' + again + ' again.' };
    }
    // A region HyperRelay cannot reach: Google Cloud was never asked (status
    // 0), and the server's note says why -- not a connection or AI Studio fault.
    if (status === 0 && typeof result.vertex_note === 'string' && result.vertex_note) {
        return { kind: 'error', text: result.vertex_note };
    }
    // Over a per-minute limit (429) or an outage (5xx): Google's state, never
    // the key's fault; said in the dialog's line (nothing to fix in the field).
    if (status === 429 || status >= 500) return { kind: 'busy', text: BUSY };
    // Round 7 fold 1: an AI Studio answer is never saved onto a Vertex model.
    if (result.recommended === 'ai_studio') {
        return { kind: 'error', text: 'This key answers Google AI Studio, not Google Cloud (Vertex AI). '
            + 'Check the project, or add the key as a Google AI Studio model instead.' };
    }
    if (status === 403 && project) {
        return { kind: 'error', text: 'Google Cloud refused this key for the project "' + project
            + '". Check that the key was made in that project (the console\'s project picker shows it), '
            + 'or choose another key.' };
    }
    if (status === 404 && project) {
        return { kind: 'error', text: 'Google Cloud could not find this model in the project "' + project
            + '". Check that the Vertex AI API is turned on in that project, or pick another model.' };
    }
    if (status === 0) {
        return { kind: 'error', text: 'Google Cloud did not answer the check. '
            + 'Check your connection, then try again.' };
    }
    return { kind: 'error', text: 'Google Cloud did not accept this key (it answered ' + status
        + '). Check the key and the project, then try again.' };
}

/* The free save-time check. req: {keyId | fromAgentId, model, project, again,
 * useSaved}.
 * Resolves {ok, kind, text, result}: ok -> the model is reachable (never a
 * claim about billing or quota); kind 'needs' / 'error' -> show beside the
 * field; kind 'offline' -> HyperRelay itself did not answer; 'unread' -> it
 * answered with nothing the page can read; kind 'key' -> the saved key (or
 * model) is gone; kind 'busy' -> Google is over its limit or down. All but
 * 'needs' / 'error' go in the dialog's line (inDialog). */
async function probeVertex(req) {
    var body = { model: req.model, vertex_project: req.project || '' };
    if (req.keyId) body.api_key_id = req.keyId;
    else body.from_agent_id = req.fromAgentId || '';
    if (req.useSaved === false) body.use_saved_project = false;
    var res;
    try {
        res = await fetch(PROBE_URL, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body)
        });
    } catch (err) {
        return { ok: false, kind: 'offline', text: OFFLINE };
    }
    var data = null;
    try {
        data = await res.json();
    } catch (err) {
        data = null;
    }
    // HyperRelay answered, but not with words the page can read (a proxy's
    // page, a body that is not an answer, a refusal with no error): said
    // with its status, never as "did not answer" (fix round 2 item 3).
    var unread = { ok: false, kind: 'unread',
        text: 'HyperRelay could not read the answer to the check (status ' + res.status + '). Try again.' };
    if (!data || typeof data !== 'object' || Array.isArray(data)) return unread;
    if (!res.ok) {
        var said = typeof data.error === 'string' && data.error ? data.error : '';
        if (!said) return unread;
        // a gone saved key or model is the dialog's to say, not the field's
        if (DIALOG_REASONS.indexOf(data.reason) !== -1) return { ok: false, kind: 'key', text: said };
        // a 400 is read, not thrown: the project-ID words go beside the field
        return { ok: false, kind: 'error', text: said };
    }
    if (data.recommended === 'vertex' && !data.vertex_project_needed) {
        return { ok: true, kind: 'ok', text: '', result: data };
    }
    var w = words(data, req.project || '', req.again || 'Save');
    return { ok: false, kind: w.kind, text: w.text, result: data };
}

/* True when a check's answer belongs in the dialog's error line, not beside
 * the project field. */
function inDialog(r) {
    return !!r && ['offline', 'unread', 'key', 'busy'].indexOf(r.kind) !== -1;
}

/* B2: what a successful Vertex save says -- reachable, nothing more. */
var REACHABLE_TAIL = 'Google Cloud answered for this model with your key;'
    + ' billing and quota are not checked until you chat.';

function reachableText(verb, name) {
    return verb + ' ' + name + '. ' + REACHABLE_TAIL;
}

export {
    PROJECT_NUMBER_MESSAGE,
    PROJECT_SHAPE_MESSAGE,
    HINT,
    KEY_CHANGE_NOTE,
    paintProjectField,
    showProjectField,
    readProject,
    setProjectMessage,
    focusProject,
    savedProjectFor,
    followKey,
    words,
    probeVertex,
    inDialog,
    reachableText
};
