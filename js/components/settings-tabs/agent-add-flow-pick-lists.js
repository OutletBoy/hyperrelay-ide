// js/components/settings-tabs/agent-add-flow-pick-lists.js
// Epic B Slice B5-iii-b0: the MODEL-LIST machinery half of the add-flow family.
//
// This module owns the fallback/verified pick-list plumbing the state machine
// (agent-add-flow.js) drives when the LIVE detect catalog is unavailable:
//   - B5-ii-c KNOWN models (manifest-derived catalog for the manual branch + the
//     detect-branch listing-failed/Vertex fallback), and
//   - B5-ii-d Vertex VERIFIED grid (countTokens-verify the candidate set against
//     the key; verified normal, unverified dimmed-but-present).
// Split out of the 994-line core under the sec-9 decompose-before-touch rule;
// ZERO behavior change -- functions moved byte-for-byte.
//
// STATE-SHARING SEAM (B5-iii-b0): the per-select stale-populate guard needs the
// core's `flow._knownGen` token map. Rather than reach into the core's private
// `flow` (which would couple the modules) or thread the map through every call
// site (which would change the loaders' public call shape), the core REGISTERS a
// live accessor once via setGenMapAccessor(() => flow._knownGen) at module init.
// The guard reads `_genMap()` each time, so it resolves the LIVE map: a
// resetAddFlow() swaps `flow` (and its `_knownGen`) mid-flight, and re-reading the
// live map is exactly what makes a superseded/reset populate discard --
// byte-identical to the old module-global-`flow` closure, with the loaders' 2-arg
// call surface unchanged. The per-select semantics of `_knownGen[selId]` are
// preserved: a populate is superseded ONLY by a newer populate of the SAME select.
// The import stays one-directional (core -> pick-lists); no circular dependency.
let _genMap = () => ({});
function setGenMapAccessor(fn) { _genMap = fn; }

// The manifest-derived KNOWN model catalog endpoint (B5-ii-c) -- the visible
// fallback pick lists' source wherever the LIVE catalog is unavailable. Live wins
// when present; this is fallback.
const KNOWN_MODELS_URL = '/api/engine-rebuild/agent-capabilities/known-models';
// The Vertex verify-models endpoint (B5-ii-d). The DEGRADE path since
// vertexroster: Detect now lists a Vertex key's models live when Google lets the
// key list them; when it cannot (the key is refused by the list call), the
// server countTokens-verifies a candidate set against the key and returns
// {models:[{model_id, display_name, verified}]}. On that path this REPLACES the
// plain known-models populate; it degrades back to known-models on any failure
// so the user always gets a list.
const VERIFY_MODELS_URL = '/api/engine-rebuild/agent-capabilities/verify-models';
// The sentinel <option> value that reveals the free-text input so brand-new /
// unlisted model ids stay first-class (not in the manifest yet).
const CUSTOM_OPTION = '__custom__';
// R14 PINNED settings hint (ship verbatim on the Vertex path's help note area).
// R15 (LA-directed 2026-07-12): + the API-restriction switch guidance -- the
// Google Cloud console's 'Agent Platform API' vs 'Gemini API' key restriction
// is exactly the listing-capability split; telling the user dissolves it.
// vertexroster: shown only on the degrade path (the live list was unavailable),
// so the opening says THIS key could not list -- not that no Vertex key can.
const VERTEX_VERIFY_HINT = "HyperRelay could not list this key's models live, so it verifies "
    + "known Gemini models against your key automatically. Tip: add a free Google "
    + "AI Studio key (aistudio.google.com) once — HyperRelay will also use it to "
    + "keep this list current with new Gemini releases. Or, in Google Cloud console, "
    + "switch this key's API restriction from 'Agent Platform API' to 'Gemini API' — "
    + "that makes the key listing-capable; re-run Detect and models populate live.";

function $(id) { return document.getElementById(id); }

// ---------------------------------------------------------------------------
// Live detected-catalog populate (B5-ii-b) -- the DETECT branch's live model
// <select>. Lives here with the other model-list machinery (B6-a3 relocation from
// the core so the state machine stays under the sec-9 soft limit); the core imports
// it. Live wins when the provider enumerates; the known/verified lists are fallback.
// ---------------------------------------------------------------------------

// vertexroster: a Google row names the key kind(s) that list it, from the
// backend's served_by [{kind, fingerprint}] -- never a key. Fixed display order;
// an unknown kind string is ignored (no crash, no raw token on screen).
const SERVED_BY_KIND_LABELS = [['vertex', 'Vertex'], ['ai_studio', 'AI Studio']];
const FINGERPRINT_RE = /^[0-9a-f]{12}$/;

function servedByKinds(servedBy) {
    const kinds = new Set((Array.isArray(servedBy) ? servedBy : [])
        .map((s) => (s && typeof s.kind === 'string') ? s.kind : ''));
    return SERVED_BY_KIND_LABELS.filter(([k]) => kinds.has(k)).map(([, label]) => label);
}

// Visible label: "Gemini X (Vertex)" / "(AI Studio)" / "(Vertex + AI Studio)".
function servedByLabel(servedBy) {
    const labels = servedByKinds(servedBy);
    return labels.length ? ' (' + labels.join(' + ') + ')' : '';
}

// Hover text: which saved key lists the row, by its short key id only. A value
// that is not a 12-hex fingerprint is never shown (it could be a leaked key).
function servedByTitle(servedBy) {
    const parts = [];
    (Array.isArray(servedBy) ? servedBy : []).forEach((s) => {
        if (!s) return;
        const label = (SERVED_BY_KIND_LABELS.find(([k]) => k === s.kind) || [])[1];
        if (!label) return;
        const fp = FINGERPRINT_RE.test(String(s.fingerprint || '')) ? ' (key id ' + s.fingerprint + ')' : '';
        parts.push('Listed by your ' + label + ' key' + fp);
    });
    return parts.join('; ');
}

// vertexroster F2: the detect-key provider -> the served_by kind it saves as.
// Closed set: the two Google surfaces detection emits; any other provider has
// no served_by rows and nothing is ever disabled.
const DETECTED_KIND = { vertex: 'vertex', google_ai_studio: 'ai_studio' };

// Which serving kinds a row names that the PASTED key cannot use, as labels --
// [] when the pasted key serves the row (a served_by entry of the detected
// kind, or one carrying the pasted key's own fingerprint: a dual-valid key's
// own AI Studio list), or when the row cannot be judged (no provider, no
// recognisable served_by).
function otherKeyKinds(servedBy, provider, keyFingerprint) {
    const kind = DETECTED_KIND[provider];
    const entries = (Array.isArray(servedBy) ? servedBy : []).filter((s) => s
        && SERVED_BY_KIND_LABELS.some(([k]) => k === s.kind));
    if (!kind || !entries.length) return [];
    const ownFp = FINGERPRINT_RE.test(String(keyFingerprint || '')) ? keyFingerprint : null;
    if (entries.some((s) => s.kind === kind || (ownFp && s.fingerprint === ownFp))) return [];
    return servedByKinds(entries);
}

// Returns how many rows the pasted key can pick (0 -> the caller degrades).
function populateModelSelect(models, provider, keyFingerprint) {
    const sel = $('aaf-model-select');
    if (!sel) return 0;
    sel.textContent = '';
    const placeholder = document.createElement('option');
    placeholder.value = '';
    placeholder.textContent = 'Choose a model…';
    sel.appendChild(placeholder);
    const blocked = [];
    let usable = 0;
    (Array.isArray(models) ? models : []).forEach((m) => {
        if (!m || !m.model_id) return;
        const opt = document.createElement('option');
        opt.value = m.model_id;                                  // value = model_id
        const title = servedByTitle(m.served_by);
        const others = otherKeyKinds(m.served_by, provider, keyFingerprint);
        if (others.length) {
            // Only another saved key lists this row: shown, never a normal choice.
            opt.disabled = true;
            opt.textContent = (m.display_name || m.model_id)
                + ' (needs your ' + others.join(' or ') + ' key)';
            opt.title = (title ? title + '. ' : '')
                + 'Paste that key instead to add this model.';
            blocked.push(opt);
            return;
        }
        opt.textContent = (m.display_name || m.model_id)         // shown = display_name
            + servedByLabel(m.served_by);                        // + serving key kind
        if (title) opt.title = title;
        sel.appendChild(opt);
        usable += 1;
    });
    blocked.forEach((opt) => sel.appendChild(opt));              // greyed rows last
    return usable;
}

// Render a detect confidence defensively (used by the core's provider chip): a
// 0-1 fraction -> percent; an integer -> as-is; a string -> verbatim. The detection
// layer's exact shape is not assumed (sec-25).
function confidenceLabel(confidence) {
    if (confidence == null) return '';
    if (typeof confidence === 'number') {
        if (confidence > 0 && confidence <= 1) return Math.round(confidence * 100) + '% match';
        return String(confidence) + ' match';
    }
    return String(confidence);
}

// ---------------------------------------------------------------------------
// Known-models pick lists (B5-ii-c) -- the manifest-derived fallback catalog for
// the manual branch and the detect-branch listing-failed/Vertex fallback.
// ---------------------------------------------------------------------------

// Fetch the manifest KNOWN model catalog for a provider. Never throws; an
// unreachable / empty catalog yields [] (the Custom option still lets the user
// free-type an id, so the path is never a dead end).
async function fetchKnownModels(provider) {
    if (!provider) return [];
    try {
        const resp = await fetch(KNOWN_MODELS_URL + '?provider=' + encodeURIComponent(provider));
        if (!resp.ok) return [];
        const data = await resp.json().catch(() => ({}));
        return Array.isArray(data.models) ? data.models : [];
    } catch (err) {
        return [];
    }
}

// Populate a known-models <select>: a placeholder, one option per known model
// (display_name shown, model_id value), then a trailing "Custom model id…" option
// that reveals the free-text input so brand-new / unlisted ids stay first-class.
function populateKnownSelect(sel, models) {
    if (!sel) return;
    sel.disabled = false;                    // lift the verify busy-state (degrade path)
    sel.classList.remove('aaf-select-loading');
    sel.textContent = '';
    const placeholder = document.createElement('option');
    placeholder.value = '';
    placeholder.textContent = models.length ? 'Choose a model…' : 'No known models — enter a custom id…';
    sel.appendChild(placeholder);
    models.forEach((m) => {
        if (!m || !m.model_id) return;
        const opt = document.createElement('option');
        opt.value = m.model_id;                                  // value = model_id
        opt.textContent = m.display_name || m.model_id;          // shown = display_name else id
        sel.appendChild(opt);
    });
    const custom = document.createElement('option');
    custom.value = CUSTOM_OPTION;
    custom.textContent = 'Custom model id…';
    sel.appendChild(custom);
}

// Fetch + populate under a monotonic generation guard: a stale populate from a
// rapid provider switch (out-of-order response) is DISCARDED, never applied over
// the newer provider's <select> (mirrors the R9 resolve-guard pattern). _genMap()
// resolves the core's LIVE flow._knownGen (see the STATE-SHARING SEAM note above).
async function loadKnownModelsInto(selId, provider) {
    const sel = $(selId);
    if (!sel || !provider) return;
    const gen = (_genMap()[selId] = (_genMap()[selId] || 0) + 1);
    const models = await fetchKnownModels(provider);
    if (gen !== _genMap()[selId]) return;                        // superseded (same select) -> discard
    populateKnownSelect(sel, models);
}

// ---------------------------------------------------------------------------
// Vertex verified-model grid (B5-ii-d) -- the Vertex path replaces the plain
// known-models populate with a countTokens-verified grid: verified models
// render normal, unverified (known but not confirmed for THIS key) render
// DIMMED but PRESENT + pickable (never hidden -- a transient 404 must not
// disappear a model; Sec-15 absence-is-signal). Custom stays last (expert-only).
// ---------------------------------------------------------------------------

function currentApiKey() {
    const el = $('agent-apikey');
    return el ? el.value.trim() : '';
}

// POST the form key to verify-models. Returns the models array, or null to
// signal a degrade (network / non-ok / malformed) -- the caller then falls back
// to the ii-c known-models populate so the path is never a dead end.
async function fetchVerifiedModels(apiKey) {
    try {
        const resp = await fetch(VERIFY_MODELS_URL, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ api_key: apiKey, provider: 'vertex' }),
        });
        if (!resp.ok) return null;
        const data = await resp.json().catch(() => null);
        return (data && Array.isArray(data.models)) ? data.models : null;
    } catch (err) {
        return null;
    }
}

function makeVerifiedOption(m, dim) {
    const opt = document.createElement('option');
    opt.value = m.model_id;                                      // value = model_id
    opt.textContent = m.display_name || m.model_id;              // shown = display_name else id
    if (dim) opt.classList.add('aaf-opt-dim');                  // unverified -> dimmed, still pickable
    return opt;
}

// Render the verified/unverified grid: verified in one optgroup, unverified
// (dimmed) in another, then the trailing Custom option. textContent only.
function populateVerifiedSelect(sel, models) {
    if (!sel) return;
    sel.disabled = false;                    // lift the verify busy-state
    sel.classList.remove('aaf-select-loading');
    sel.textContent = '';
    const placeholder = document.createElement('option');
    placeholder.value = '';
    placeholder.textContent = models.length ? 'Choose a model…' : 'No candidates — enter a custom id…';
    sel.appendChild(placeholder);

    const verified = models.filter((m) => m && m.model_id && m.verified);
    const unverified = models.filter((m) => m && m.model_id && !m.verified);

    if (verified.length) {
        const grp = document.createElement('optgroup');
        grp.label = 'Verified available for your key';
        verified.forEach((m) => grp.appendChild(makeVerifiedOption(m, false)));
        sel.appendChild(grp);
    }
    if (unverified.length) {
        const grp = document.createElement('optgroup');
        grp.label = 'Not verified for this key';
        unverified.forEach((m) => grp.appendChild(makeVerifiedOption(m, true)));
        sel.appendChild(grp);
    }

    const custom = document.createElement('option');
    custom.value = CUSTOM_OPTION;
    custom.textContent = 'Custom model id…';
    sel.appendChild(custom);
}

// The Vertex path: verify the candidate set against the form key, then render
// the grid. Honest progress (R1) while it runs; an OWN-token stale guard
// (extends the _knownGen pattern per the ii-c checkpoint -- NOT R9's
// flow._generation) discards a superseded verify. Degrades to the ii-c
// known-models populate on any failure. Always leaves the pinned R14 hint.
// _genMap() resolves the core's LIVE flow._knownGen (see the seam note above).
async function loadVerifiedModelsInto(selId, noteId) {
    const sel = $(selId);
    const note = noteId ? $(noteId) : null;
    if (!sel) return;
    const apiKey = currentApiKey();
    if (!apiKey) {
        // No key yet -> can't verify; show the known list + the hint so the user
        // knows adding the key (or an AI-Studio key) drives verification.
        loadKnownModelsInto(selId, 'vertex');
        if (note) note.textContent = VERTEX_VERIFY_HINT;
        return;
    }
    const gen = (_genMap()[selId] = (_genMap()[selId] || 0) + 1);
    // BUSY state must LOOK loading, not dead (LA-trapped 3x, then asked for the
    // explicit indicator, 2026-07-12): while the verify runs the select is
    // disabled + pulsing (.aaf-select-loading), says what's happening inside
    // itself, and the note carries a live SPINNER. The populate functions lift
    // the select treatment when real content lands; setting the note's
    // textContent afterwards clears the spinner.
    if (note) {
        note.classList.add('aaf-note-loading');
        note.textContent = '';
        const spin = document.createElement('span');
        spin.className = 'aaf-spinner aaf-spinner-sm';
        spin.setAttribute('aria-hidden', 'true');
        note.appendChild(spin);
        note.appendChild(document.createTextNode(
            'Verifying available models — up to ~30s.'));
    }
    sel.disabled = true;
    sel.classList.add('aaf-select-loading');
    sel.textContent = '';
    const busy = document.createElement('option');
    busy.value = '';
    busy.textContent = 'Verifying available models…';
    sel.appendChild(busy);
    const models = await fetchVerifiedModels(apiKey);
    if (gen !== _genMap()[selId]) return;                        // superseded by a newer populate of THIS select -> discard
                                                                 // (per-select keying: the newer same-select call set its own
                                                                 // busy state and WILL land -- a stuck disable is impossible)
    if (note) note.classList.remove('aaf-note-loading');
    if (models === null) {                                       // graceful degrade
        loadKnownModelsInto(selId, 'vertex');
        if (note) note.textContent = VERTEX_VERIFY_HINT;
        return;
    }
    populateVerifiedSelect(sel, models);
    if (note) note.textContent = VERTEX_VERIFY_HINT;
}

// Reset a Custom free-text sub-input: hide its wrap + clear its value.
function resetCustom(wrapId, inputId) {
    $(wrapId)?.classList.add('hidden');
    const input = $(inputId);
    if (input) input.value = '';
}

export {
    CUSTOM_OPTION,
    setGenMapAccessor,
    loadKnownModelsInto,
    loadVerifiedModelsInto,
    populateModelSelect,
    servedByLabel,
    servedByTitle,
    confidenceLabel,
    resetCustom,
};
