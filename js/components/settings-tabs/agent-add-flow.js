// js/components/settings-tabs/agent-add-flow.js
// Epic B Slice B5-ii-b: the KEY-FIRST add-agent state machine.
//
// B5-iii-b0 (sec-9 decompose-before-touch): this file is now the STATE-MACHINE
// CORE of a 3-file component family. Its static template moved to
// agent-add-flow-shell.js (renderAddFlow) and its model-list plumbing moved to
// agent-add-flow-pick-lists.js (known/verified pick lists). The public surface is
// UNCHANGED -- the same four named exports + window.AgentAddFlow, every DOM id/
// class, and the getAddFlowResolution contract. renderAddFlow is re-exported from
// here so agent-crud.js's import is untouched.
//
// The plug-and-play add path (LA verbatim UX): enter an API key -> the provider
// is auto-detected -> that provider's live models auto-populate a dropdown ->
// pick a model -> ONLY THEN the capability-gated settings render. This REPLACES
// the old preset dropdown (R8: Replace, not an additive toggle) -- one code path,
// two PEER entry branches from IDLE:
//
//   A) DETECTING  (the default / magic path): key + explicit "Detect" button ->
//      POST /api/agents/detect-key -> provider chip + live model <select>.
//   B) MANUAL_ENTRY (the fast lane, peer branch, up-front): pick a provider +
//      free-type the model id, skipping the ~15-30s detect wait. This is also the
//      fallback when a key lists nothing (vertexroster: a Vertex key now lists live).
//
// Both branches converge: -> RESOLVING (GET the record-less capability preview) ->
// READY (mount cognitive-params-add + drive the temp slider from the SAME server
// descriptor the edit view uses). NOTHING adjustable renders before READY.
//
// R9 (BINDING -- the banked B5-ii-a async-mount race): the RESOLVING preview
// fetch carries a monotonic request-GENERATION token captured before the await,
// so a stale resolve (rapid re-pick A then B, out-of-order) is DISCARDED, never
// mounted over the newer selection; a superseded/failed resolve also hides the
// independently-wired temperature slider so it never strands a stale value.
//
// The save endpoint + roster contract are UNCHANGED: this flow FEEDS the add form
// (saveNewAgent in agent-crud.js reads getAddFlowResolution() for provider/model +
// persists the detection metadata). The server re-validates every field on save.

import { mountCognitiveParams } from '../cognitive-params.js';
// B5-iii-b0: the static shell (template + provider-label map) and the model-list
// machinery (known/verified pick lists) are siblings in the component family. They
// resolve transitively through this module's imports -- no index.html change.
import { renderAddFlow, PROVIDER_LABELS } from './agent-add-flow-shell.js';
import {
    CUSTOM_OPTION,
    setGenMapAccessor,
    loadKnownModelsInto,
    loadVerifiedModelsInto,
    populateModelSelect,
    confidenceLabel,
    resetCustom,
} from './agent-add-flow-pick-lists.js';
// B6-a3: the Local branch (fourth sibling). LOCAL_CLASSES is the ONE frontend truth
// (re-exported below for agent-crud's save guard); its flow-touching logic lives in
// the sibling, wired via the accessor seam in initAddFlow (no circular dep).
import {
    LOCAL_CLASSES,
    initLocalBranch,
    enterLocalMode,
    syncKeylessKeySection,
    resetLocalBranch,
} from './agent-add-flow-local.js';

// ---------------------------------------------------------------------------
// Constants
// ---------------------------------------------------------------------------

const STATES = {
    IDLE: 'IDLE',
    DETECTING: 'DETECTING',
    DETECTED: 'DETECTED',
    DETECT_FAILED: 'DETECT_FAILED',
    MANUAL_ENTRY: 'MANUAL_ENTRY',
    RESOLVING: 'RESOLVING',
    READY: 'READY',
};

const PREVIEW_URL = '/api/engine-rebuild/agent-capabilities/preview';
const DETECT_URL = '/api/agents/detect-key';

// ---------------------------------------------------------------------------
// Module state (the single source of truth for the resolved add config)
// ---------------------------------------------------------------------------

function freshFlow() {
    return {
        mode: 'detect',            // 'detect' | 'manual' | 'local' (peer entry branches)
        state: STATES.IDLE,
        provider: null,            // the RESOLVED provider (detected or manual)
        model: null,               // the RESOLVED model (picked or free-typed)
        base_url: null,            // B6-a3: probed base_url of a picked local runtime
        detection: null,           // detection metadata persisted to the B2 field
        _generation: 0,            // R9: monotonic resolve-generation token
        _knownGen: {},             // B5-ii-c/d: PER-SELECT populate tokens, keyed by
                                   // select id. A populate is superseded ONLY by a
                                   // newer populate of the SAME select -- the shared
                                   // counter let a manual-branch populate discard the
                                   // detect select's in-flight verify, stranding it
                                   // disabled in the busy state (LA live-caught
                                   // 2026-07-12; the CQ #4 coupling realized).
    };
}

let flow = freshFlow();
// B5-iii-b0 STATE-SHARING SEAM: the pick-list module owns the known/verified
// populate loaders but must guard against a stale populate using THIS module's
// per-select token map. Register a LIVE accessor once -- re-reading flow._knownGen
// each call -- so a resetAddFlow() swap of `flow` mid-populate makes the guard
// discard, byte-identically to the old in-file closure. The loaders keep their
// original 2-arg call surface; the import stays one-directional (no circular dep).
// See agent-add-flow-pick-lists.js's seam note.
setGenMapAccessor(() => flow._knownGen);

// Wiring guard lives ON THE DOM NODE (root.dataset.aafWired), NOT a module
// flag: saveNewAgent -> renderSettingsUI() rebuilds settings-content.innerHTML
// (including this component's DOM), destroying every listener while a module
// flag would stay true -- the second add-open then had a dead Detect button +
// dead branch toggle (LA live-caught 2026-07-11). A re-created root lacks the
// dataset mark, so initAddFlow re-wires it.

// ---------------------------------------------------------------------------
// Small helpers
// ---------------------------------------------------------------------------

function $(id) { return document.getElementById(id); }

function debounce(fn, ms) {
    let t = null;
    return function (...args) {
        if (t) clearTimeout(t);
        t = setTimeout(() => { t = null; fn.apply(this, args); }, ms);
    };
}

function toast(msg, kind) {
    if (typeof window.showToast === 'function') window.showToast(msg, kind);
}

// ---------------------------------------------------------------------------
// Render (state -> DOM). CSS gates region visibility off the root data-attrs;
// this fn just stamps them + syncs the branch-tab aria + the detect button.
// ---------------------------------------------------------------------------

function renderState() {
    const root = $('aaf-root');
    if (!root) return;
    root.setAttribute('data-aaf-state', flow.state);
    root.setAttribute('data-aaf-mode', flow.mode);

    const detectTab = $('aaf-branch-detect');
    const manualTab = $('aaf-branch-manual');
    if (detectTab) detectTab.setAttribute('aria-selected', flow.mode === 'detect' ? 'true' : 'false');
    if (manualTab) manualTab.setAttribute('aria-selected', flow.mode === 'manual' ? 'true' : 'false');

    const btn = $('aaf-detect-btn');
    if (btn) {
        const key = ($('agent-apikey') && $('agent-apikey').value.trim()) || '';
        const busy = flow.state === STATES.DETECTING;
        btn.disabled = busy || !key;
        const label = btn.querySelector('.aaf-detect-label');
        if (label) label.textContent = busy ? 'Detecting…' : 'Detect';
        btn.setAttribute('aria-busy', busy ? 'true' : 'false');
    }

    // B5-iii-b0: the Add-Model button (in agent-crud's add view) is enabled IFF a
    // provider + model resolve -- getAddFlowResolution() non-null IS the READY
    // condition (claude_code reaches it keylessly). resetAddFlow re-disables it via
    // its trailing renderState. saveNewAgent's null-resolution toast stays as
    // belt-and-suspenders; the server also re-validates.
    const saveBtn = $('agent-add-save-btn');
    if (saveBtn) saveBtn.disabled = (getAddFlowResolution() === null);
}

// ---------------------------------------------------------------------------
// Gated regions (identity + config) live in agent-crud's add view; the flow
// reveals them only at READY. NOTHING adjustable is visible before then.
// ---------------------------------------------------------------------------

function revealGatedRegions() {
    $('agent-add-identity')?.classList.remove('hidden');
    $('model-config-section-add')?.classList.remove('hidden');
}

function hideGatedRegions() {
    $('agent-add-identity')?.classList.add('hidden');
    $('model-config-section-add')?.classList.add('hidden');
    hideAdjustable();
}

// Hide the two adjustable capability surfaces. Called when entering RESOLVING
// (nothing adjustable mid-resolve) and on a superseded/failed resolve (R9): the
// temperature slider is wired INDEPENDENTLY of #cognitive-params-add, so it must
// be hidden explicitly or it strands a stale value for the wrong model.
function hideAdjustable() {
    $('cognitive-params-add')?.classList.add('hidden');
    const tempWrap = $('temp-wrap-add');
    if (tempWrap) tempWrap.style.display = 'none';
}

function autofillNickname(label) {
    const nick = $('agent-nickname');
    if (nick && !nick.value.trim() && label) {
        nick.value = label;
        if (typeof window.previewSlugFromName === 'function') window.previewSlugFromName();
    }
}

// ---------------------------------------------------------------------------
// DETECT branch
// ---------------------------------------------------------------------------

async function startDetect() {
    const keyEl = $('agent-apikey');
    const apiKey = keyEl ? keyEl.value.trim() : '';
    if (!apiKey) { toast('Enter an API key to detect the provider', 'warning'); return; }

    // A key change invalidates any prior resolution.
    flow.provider = null;
    flow.model = null;
    flow.detection = null;
    hideGatedRegions();
    flow.state = STATES.DETECTING;
    renderState();

    let data;
    try {
        const resp = await fetch(DETECT_URL, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ api_key: apiKey }),
        });
        data = await resp.json().catch(() => ({}));
        if (!resp.ok) {
            // 400 (missing/invalid field) or a server error -> treat as a failed detect.
            data = { provider: null, error: (data && data.error) || `Detection failed (HTTP ${resp.status}).` };
        }
    } catch (err) {
        data = { provider: null, error: 'Network error reaching the detection endpoint — check connectivity and retry.' };
    }
    onDetectResult(data);
}

function onDetectResult(data) {
    if (!data || !data.provider) {
        flow.state = STATES.DETECT_FAILED;
        const body = $('aaf-detect-failed-body');
        if (body) body.textContent = (data && data.error) || 'The key was not recognized by any known provider.';
        renderState();
        return;
    }

    flow.provider = data.provider;
    // Persist a bounded detection blob (provider + provider->status map + a
    // timestamp). The B5-i write-time validator caps this at ~4KB and type-checks
    // statuses as a provider->int map; confidence rides along (small, informative).
    flow.detection = {
        provider: data.provider,
        statuses: (data.statuses && typeof data.statuses === 'object') ? data.statuses : {},
        timestamp: new Date().toISOString(),
    };
    if (data.confidence != null) flow.detection.confidence = data.confidence;

    flow.state = STATES.DETECTED;
    renderProviderChip(data.provider, data.confidence);
    populateKeySharing(data.provider);

    const models = Array.isArray(data.models) ? data.models : [];
    const selectWrap = $('aaf-model-select-wrap');
    const manualWrap = $('aaf-detect-manual-wrap');

    // Live list; a list with no row THIS key can pick degrades like manual_entry.
    if (models.length && !data.manual_entry
            && populateModelSelect(models, data.provider, data.key_fingerprint)) {
        selectWrap?.classList.remove('hidden');
        manualWrap?.classList.add('hidden');
    } else {
        // manual_entry:true (nothing listed) OR a listing failure (the third R1 shape,
        // detected-but-no-models): the LIVE catalog is unavailable, so populate a
        // VISIBLE pick list from the manifest KNOWN models for THIS provider
        // (B5-ii-c -- a Vertex key now POPULATES) with a Custom free-text fallback.
        selectWrap?.classList.add('hidden');
        manualWrap?.classList.remove('hidden');
        resetCustom('aaf-detect-custom-wrap', 'aaf-detect-manual-model');
        if (data.provider === 'vertex') {
            // B5-ii-d: this Vertex key listed nothing -> countTokens-VERIFY the candidate
            // set against the detected key (verified normal, unverified dimmed).
            loadVerifiedModelsInto('aaf-detect-manual-select', 'aaf-detect-manual-note');
        } else {
            loadKnownModelsInto('aaf-detect-manual-select', data.provider);
            const note = $('aaf-detect-manual-note');
            if (note) {
                note.textContent = data.error
                    ? 'Live model listing was unavailable — pick a known model or enter a custom id; capabilities resolve from the manifest.'
                    : "Known models — the live catalog isn't available for this key. Pick one or enter a custom id; capabilities resolve from HyperRelay's manifest.";
            }
        }
    }
    renderState();
}

function renderProviderChip(provider, confidence) {
    const chip = $('aaf-provider-chip');
    if (!chip) return;
    chip.textContent = '';
    const icon = document.createElement('i');
    icon.className = 'fa-solid fa-circle-check aaf-chip-icon';
    icon.setAttribute('aria-hidden', 'true');
    chip.appendChild(icon);
    const label = document.createElement('span');
    label.className = 'aaf-chip-label';
    label.textContent = PROVIDER_LABELS[provider] || provider;
    chip.appendChild(label);
    const conf = confidenceLabel(confidence);
    if (conf) {
        const badge = document.createElement('span');
        badge.className = 'aaf-chip-conf';
        badge.textContent = conf;
        chip.appendChild(badge);
    }
}

// ---------------------------------------------------------------------------
// MANUAL branch
// ---------------------------------------------------------------------------

function setMode(mode) {
    if (mode !== 'detect' && mode !== 'manual' && mode !== 'local') return;
    flow.mode = mode;
    // Switching branch un-resolves: a half-picked model from the other branch
    // must not linger. Reset to that branch's entry state.
    flow.provider = null;
    flow.model = null;
    flow.base_url = null;
    flow.detection = null;
    flow.state = (mode === 'manual') ? STATES.MANUAL_ENTRY : STATES.IDLE;
    hideGatedRegions();
    // B6-a3: the keyless Local branch owns its own entry (hide key, reset, sweep).
    if (mode === 'local') { enterLocalMode(); return; }
    // Detect + manual show the key by default (claude_code hides it on select).
    const keySection = $('api-key-section-add');
    if (keySection) keySection.style.display = '';
    renderState();
}

function onManualProviderChange(provider) {
    flow.provider = provider || null;
    flow.model = null;
    flow.detection = {};                                          // no detect for the manual branch
    hideGatedRegions();

    const keySection = $('api-key-section-add');
    const modelWrap = $('aaf-manual-model-wrap');

    if (provider === 'claude_code') {
        // Keyless SDK provider: no key, no model id (the model is chosen inside the
        // Claude Code controls panel). Resolve straight to READY.
        if (keySection) keySection.style.display = 'none';
        modelWrap?.classList.add('hidden');
        flow.model = 'default';
        beginResolve();
        return;
    }

    if (keySection) keySection.style.display = '';
    modelWrap?.classList.remove('hidden');
    populateKeySharing(provider);

    // B5-ii-c: reset the picker for the new provider (hide + clear any Custom
    // free-text) then populate the VISIBLE <select>. B5-ii-d: for Vertex (whose
    // catalog isn't key-enumerable), verify the candidate set against the form
    // key instead of a plain known-models populate; every other provider keeps
    // the manifest KNOWN catalog. The user picks; typing is only for a Custom id.
    resetCustom('aaf-manual-custom-wrap', 'aaf-manual-model');
    const manualNote = $('aaf-manual-model-note');
    if (provider === 'vertex') {
        loadVerifiedModelsInto('aaf-manual-model-select', 'aaf-manual-model-note');
    } else {
        if (manualNote) manualNote.textContent = '';
        loadKnownModelsInto('aaf-manual-model-select', provider);
    }
    renderState();
}

// A known-models <select> changed. On the Custom sentinel: reveal + focus the
// free-text input and resolve from whatever is (already) typed. On a concrete id:
// hide the Custom input and resolve directly.
function onKnownSelect(value, customWrapId, customInputId) {
    const customWrap = $(customWrapId);
    const input = $(customInputId);
    if (value === CUSTOM_OPTION) {
        customWrap?.classList.remove('hidden');
        flow.model = (input && input.value.trim()) || null;
        if (input) input.focus();
    } else {
        customWrap?.classList.add('hidden');
        flow.model = value || null;
    }
    if (flow.provider && flow.model) beginResolve();
    else renderState();
}

function onManualModelInput(value) {
    // The Custom free-text input in the MANUAL branch.
    flow.model = (value || '').trim() || null;
    if (flow.provider && flow.model) beginResolve();
}

function onDetectManualModelInput(value) {
    // The Custom free-text input in the DETECT-branch fallback (Vertex /
    // listing-failed path); the detected provider is already set.
    flow.model = (value || '').trim() || null;
    if (flow.provider && flow.model) beginResolve();
}

// ---------------------------------------------------------------------------
// RESOLVING -> READY (with the R9 generation guard)
// ---------------------------------------------------------------------------

function beginResolve() {
    if (!flow.provider || !flow.model) return;

    // Entering RESOLVING: hide the adjustable surfaces so nothing stale shows
    // while the fetch is in flight (also the R9 reset of the temp slider).
    hideAdjustable();

    if (flow.provider === 'claude_code') { enterReadyClaudeCode(); return; }

    flow.state = STATES.RESOLVING;
    renderState();

    // R9: capture a monotonic GENERATION token BEFORE the await. Any resolve
    // whose token no longer matches the current generation (the user re-picked
    // meanwhile) is DISCARDED -- it never mounts over the newer selection.
    const generation = ++flow._generation;
    const provider = flow.provider;
    const model = flow.model;
    const url = PREVIEW_URL + '?provider=' + encodeURIComponent(provider) +
        '&model=' + encodeURIComponent(model);

    fetch(url)
        .then((r) => (r.ok ? r.json() : null))
        .then((capability) => {
            if (generation !== flow._generation) return;         // R9: superseded -> discard
            if (capability) mountReady(capability);
            else failResolve();
        })
        .catch(() => {
            if (generation !== flow._generation) return;         // R9: superseded -> discard
            failResolve();
        });
}

function mountReady(capability) {
    flow.state = STATES.READY;
    renderState();

    // Provider/image/key/cognitive visibility (claude_code hides the cognitive
    // mount + key; google shows the image-model selector).
    if (typeof window.updateCapabilitiesUI === 'function') {
        window.updateCapabilitiesUI('add', flow.provider, flow.model);
    }
    syncKeylessKeySection(flow.provider);

    const mount = $('cognitive-params-add');
    if (mount && flow.provider !== 'claude_code') {
        mountCognitiveParams(mount, capability, {});
        mount.classList.remove('hidden');
        // Drive the add temperature slider from the SAME server descriptor the
        // cognitive panel uses (single source). Mirrors the edit-view precedent.
        if (window.TemperatureControl) {
            window.TemperatureControl.updateTemperatureControl('add', capability, {});
            window.TemperatureControl.wireTemperatureControl('add',
                function () { return capability; }, function () { return {}; });
        }
    }

    revealGatedRegions();
    autofillNickname(selectedModelLabel());
}

// A superseded OR failed resolve: the preview was unreachable / discarded. Land
// in a SAFE state -- the adjustable controls stay hidden (R9: incl. the temp
// slider) and the form is still saveable (the server clamps against the real
// provider+model on save). No provenance/retry UI is invented here (that is the
// B5-iii honesty-contract slice).
function failResolve() {
    flow.state = STATES.READY;
    renderState();
    if (typeof window.updateCapabilitiesUI === 'function') {
        window.updateCapabilitiesUI('add', flow.provider, flow.model);
    }
    syncKeylessKeySection(flow.provider);
    hideAdjustable();                                            // wins over updateCapabilitiesUI's un-hide
    revealGatedRegions();
    autofillNickname(selectedModelLabel());
}

function enterReadyClaudeCode() {
    flow.provider = 'claude_code';
    flow.model = 'default';
    flow.detection = {};
    flow.state = STATES.READY;
    renderState();
    if (typeof window.updateCapabilitiesUI === 'function') {
        window.updateCapabilitiesUI('add', 'claude_code', 'default');   // shows the CC controls, hides key + cognitive
    }
    hideAdjustable();                                            // no temp slider for claude_code
    revealGatedRegions();
    autofillNickname('Claude Code');
}

// The label to auto-suggest as the nickname (the selected option's display name,
// else the model id).
function selectedModelLabel() {
    const sel = $('aaf-model-select');
    if (sel && sel.value && sel.selectedOptions && sel.selectedOptions.length) {
        return sel.selectedOptions[0].textContent || flow.model;
    }
    return flow.model;
}

// ---------------------------------------------------------------------------
// Key sharing (re-pointed to the RESOLVED provider). applyExistingKey (window,
// agent-key-sharing.js) fills #agent-apikey from the chosen same-provider agent.
// ---------------------------------------------------------------------------

async function populateKeySharing(provider) {
    const selector = $('existing-key-selector');
    const dropdown = $('use-existing-key');
    if (!selector || !dropdown || !provider || provider === 'claude_code') {
        selector?.classList.add('hidden');
        return;
    }
    try {
        const resp = await fetch('/api/agents');
        if (!resp.ok) return;
        const data = await resp.json();
        const same = (data.agents || []).filter((a) => a.provider === provider && a.api_key);
        if (!same.length) { selector.classList.add('hidden'); return; }
        dropdown.textContent = '';
        const placeholder = document.createElement('option');
        placeholder.value = '';
        placeholder.textContent = 'Use an existing key from the same provider…';
        dropdown.appendChild(placeholder);
        same.forEach((agent) => {
            const opt = document.createElement('option');
            opt.value = agent.id;
            // B5-iii-b0 (security): the visible label shows only a masked …last-4
            // tail, never the raw key (a key < 8 chars masks entirely). The option
            // VALUE (agent.id) and applyExistingKey are UNCHANGED -- the full key
            // still flows internally; only the LABEL is masked (same leak class as
            // the ii-b console.log redaction).
            const rawKey = agent.api_key || '';
            const masked = rawKey.length >= 8 ? '…' + rawKey.slice(-4) : '…';
            opt.textContent = `${agent.name} (${masked})`;
            dropdown.appendChild(opt);
        });
        selector.classList.remove('hidden');
    } catch (err) {
        console.error('[Add Flow] key-sharing fetch failed:', err);
    }
}

// ---------------------------------------------------------------------------
// Wiring + lifecycle
// ---------------------------------------------------------------------------

function initAddFlow() {
    const root = $('aaf-root');
    if (!root) return;                                            // add view not in the DOM yet
    if (root.dataset.aafWired) { resetAddFlow(); return; }
    root.dataset.aafWired = '1';

    // Branch toggle (two peer entries).
    root.querySelectorAll('[data-aaf-set-mode]').forEach((el) => {
        el.addEventListener('click', () => setMode(el.getAttribute('data-aaf-set-mode')));
    });

    // Key input: enable the Detect button when non-empty; Enter triggers detect.
    // In the MANUAL branch with Vertex selected, a newly-entered key drives the
    // B5-ii-d verify (the user picks Vertex, then pastes the key -> re-verify).
    const keyEl = $('agent-apikey');
    if (keyEl) {
        const debouncedManualVertexVerify = debounce(() => {
            if (flow.mode === 'manual' && flow.provider === 'vertex') {
                loadVerifiedModelsInto('aaf-manual-model-select', 'aaf-manual-model-note');
            }
        }, 500);
        keyEl.addEventListener('input', () => { renderState(); debouncedManualVertexVerify(); });
        keyEl.addEventListener('keydown', (e) => {
            if (e.key === 'Enter' && flow.mode === 'detect') { e.preventDefault(); startDetect(); }
        });
    }

    $('aaf-detect-btn')?.addEventListener('click', startDetect);
    $('aaf-detect-retry')?.addEventListener('click', startDetect);
    $('aaf-detect-to-manual')?.addEventListener('click', () => setMode('manual'));

    $('aaf-model-select')?.addEventListener('change', (e) => {
        flow.model = e.target.value || null;
        if (flow.model) beginResolve();
    });

    // B5-ii-c: the detect-branch fallback pick list + its Custom free-text input.
    $('aaf-detect-manual-select')?.addEventListener('change', (e) =>
        onKnownSelect(e.target.value, 'aaf-detect-custom-wrap', 'aaf-detect-manual-model'));
    const detectManual = $('aaf-detect-manual-model');
    if (detectManual) detectManual.addEventListener('input', debounce((e) => onDetectManualModelInput(e.target.value), 400));

    $('aaf-provider-select')?.addEventListener('change', (e) => onManualProviderChange(e.target.value));

    // B5-ii-c: the manual-branch pick list + its Custom free-text input.
    $('aaf-manual-model-select')?.addEventListener('change', (e) =>
        onKnownSelect(e.target.value, 'aaf-manual-custom-wrap', 'aaf-manual-model'));
    const manualModel = $('aaf-manual-model');
    if (manualModel) manualModel.addEventListener('input', debounce((e) => onManualModelInput(e.target.value), 400));

    // B6-a3: hand the Local branch the accessor seam (live flow + the two core fns);
    // its TRIGGER + back link ride data-aaf-set-mode, wired by the loop above.
    initLocalBranch({ getFlow: () => flow, beginResolve, renderState });

    resetAddFlow();
}

function resetAddFlow() {
    flow = freshFlow();
    ['agent-apikey', 'aaf-model-select', 'aaf-detect-manual-select', 'aaf-detect-manual-model',
     'aaf-provider-select', 'aaf-manual-model-select', 'aaf-manual-model'].forEach((id) => {
        const el = $(id);
        if (el) el.value = '';
    });
    const chip = $('aaf-provider-chip');
    if (chip) chip.textContent = '';
    ['aaf-detect-manual-note', 'aaf-manual-model-note'].forEach((id) => {
        const el = $(id);
        if (el) el.textContent = '';
    });
    $('existing-key-selector')?.classList.add('hidden');
    $('aaf-model-select-wrap')?.classList.remove('hidden');
    $('aaf-detect-manual-wrap')?.classList.add('hidden');
    $('aaf-manual-custom-wrap')?.classList.add('hidden');
    $('aaf-detect-custom-wrap')?.classList.add('hidden');
    resetLocalBranch();                     // B6-a3: clear the Local branch (list, custom field, busy)
    const keySection = $('api-key-section-add');
    if (keySection) keySection.style.display = '';
    hideGatedRegions();
    renderState();
}

// ---------------------------------------------------------------------------
// Resolution accessor (read by saveNewAgent in agent-crud.js)
// ---------------------------------------------------------------------------

function getAddFlowResolution() {
    if (!flow.provider || !flow.model) return null;
    let model = flow.model;
    // VERTEX routes by MODEL SHAPE: detect_provider('publishers/...') -> VERTEX ->
    // the aiplatform stream, while a BARE gemini id detects GOOGLE -> the
    // generativelanguage host, which a Vertex-class key is BLOCKED on (LA
    // live-caught 403 API_KEY_SERVICE_BLOCKED, 2026-07-12). The pick lists offer
    // bare ids for readability, so the SAVED record gets the Vertex-routable form
    // here -- the single seam saveNewAgent reads. A custom id already carrying
    // the prefix passes through untouched.
    if (flow.provider === 'vertex' && !model.startsWith('publishers/')) {
        model = 'publishers/google/models/' + model;
    }
    const resolution = {
        provider: flow.provider,
        model,
        detection: flow.detection || {},
    };
    // B6-a3: local classes are keyless + carry the probed base_url (added ONLY here;
    // cloud resolutions stay byte-identical -- {provider, model, detection}).
    if (LOCAL_CLASSES.has(flow.provider)) {
        resolution.base_url = flow.base_url || '';
        resolution.api_key = '';
    }
    return resolution;
}

// ---------------------------------------------------------------------------
// Window exposure (onchange="applyExistingKey()" stays window-routed) + exports
// ---------------------------------------------------------------------------

if (typeof window !== 'undefined') {
    window.AgentAddFlow = {
        renderAddFlow,
        initAddFlow,
        resetAddFlow,
        getResolution: getAddFlowResolution,
        STATES,
        LOCAL_CLASSES,
    };
}

// B6-a3: LOCAL_CLASSES re-exported (the ONE frontend truth) for agent-crud's guard.
export { renderAddFlow, initAddFlow, resetAddFlow, getAddFlowResolution, STATES, LOCAL_CLASSES };
