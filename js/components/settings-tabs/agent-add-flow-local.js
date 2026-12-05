// js/components/settings-tabs/agent-add-flow-local.js
// Epic B Slice B6-a3: the LOCAL BRANCH of the add-flow component family.
//
// The FOURTH sibling in the add-flow family (state-machine core + static shell +
// pick-list machinery + THIS Local branch). It owns the "Or connect a local model"
// path: probe the default Ollama / LM Studio ports (or a custom base URL), render
// each found runtime as a live pick list, and hand a picked model back to the core
// as a KEYLESS local resolution. Local runtimes need no API key (the a1 keyless
// wire); the classes here are the ONE frontend truth every keyless client gate
// consults (agent-crud's save guard imports LOCAL_CLASSES from the core re-export).
//
// Layering (no circular dep -- mirrors the pick-lists STATE-SHARING SEAM): the core
// REGISTERS a pick handler via setLocalPickHandler(); this module never imports the
// core. The core drives probeDefaultRuntimes() / resetLocalBranch() /
// initLocalBranch(); this module owns the probe network I/O + the runtime rendering
// + the busy / empty / unreachable UX.

// THE ONE FRONTEND TRUTH: the keyless local provider classes. Defined EXACTLY ONCE
// here, re-exported by the core, consumed by agent-crud's save-path keyless
// predicate. Kept in lockstep with the backend KEYLESS_PROVIDERS frozenset by a
// cross-surface sync tripwire (test_b6_a3_local_branch) -- the two surfaces (client
// writer + server gate) must never drift.
export const LOCAL_CLASSES = new Set(['ollama', 'lmstudio', 'openai_compat']);

// The a2 classification-probe route: POST {base_url?} -> {runtimes: [{provider,
// base_url, models: [{model_id, display_name}]}]}. No body = the concurrent
// default-port sweep (zero typing); a base_url = that single operator endpoint.
const LOCAL_DETECT_URL = '/api/engine-rebuild/local-runtimes/detect';

// Per-runtime provenance label -- names the live source the models were enumerated
// from (original-empirical; spec Sec 3).
const PROVENANCE = {
    ollama: 'Enumerated live from Ollama',
    lmstudio: 'Enumerated live from LM Studio',
    openai_compat: 'Enumerated live from the local endpoint',
};

// Honest empty / unreachable wording (spec Sec 8; original-empirical). Single-line
// literals so the source-introspection tripwires match a contiguous string. The
// default sweep names the well-known ports; an explicit URL is echoed back so the
// operator sees exactly what did not answer.
const SWEEP_EMPTY_MSG = 'No local runtime found on the default ports (Ollama :11434, LM Studio :1234). Start one, or enter its address below.';
const NO_MODELS_MSG = 'This runtime answered but has no models installed yet.';
function unreachableMsg(url) { return `No runtime answered at ${url} — is it running?`; }

// Monotonic probe-generation token (mirrors the pick-lists _knownGen guard shape):
// captured before the fetch await and re-checked after, so a stale probe response
// (a slow default sweep landing after a newer custom probe) never clobbers the
// newer render. A single counter is correct here -- there is one render target (the
// runtimes container); the latest probe always wins.
let _probeGen = 0;

// ACCESSOR SEAM (mirrors the pick-lists setGenMapAccessor): the core wires the
// branch once, handing in a LIVE accessor to the state-machine `flow` plus the two
// core fns the branch needs. The sibling never imports the core (no circular dep);
// it mutates the live flow object the accessor returns -- byte-identically safe
// across a resetAddFlow() flow-swap because getFlow() re-reads the current binding.
let _core = { getFlow: () => ({}), beginResolve: () => {}, renderState: () => {} };

function $(id) { return document.getElementById(id); }

// Resolve a picked local runtime model: stamp the keyless local class + model +
// probed base_url onto the live flow, then resolve to READY through the SAME
// beginResolve path the cloud picks use.
function resolveLocalPick(provider, model, base_url) {
    const f = _core.getFlow();
    f.provider = provider;
    f.model = model;
    f.base_url = base_url || '';
    f.detection = {};                          // local classes carry no detect metadata
    if (f.provider && f.model) _core.beginResolve();
}

// Local classes are keyless, but updateCapabilitiesUI re-shows the key section for
// any non-claude_code provider; re-hide it for the local classes so a keyless local
// READY never strands an unused key field (the record saves with an empty key).
function syncKeylessKeySection(provider) {
    if (!LOCAL_CLASSES.has(provider)) return;
    const key = $('api-key-section-add');
    if (key) key.style.display = 'none';
}

// Enter the keyless Local branch: hide the key field, reset the branch, repaint,
// then fire the zero-typing default-port sweep. (flow.mode/state are set by the
// core's setMode before it delegates here; the CSS reveals the region off the mode.)
function enterLocalMode() {
    const key = $('api-key-section-add');
    if (key) key.style.display = 'none';
    resetLocalBranch();
    _core.renderState();
    probeDefaultRuntimes();
}

// ---------------------------------------------------------------------------
// Busy / note affordances -- reuse the ii-d loading idiom (.aaf-select-loading +
// .aaf-note-loading), never a parallel loader. The probe is an ASYNC-START write
// affordance (universal-ui-spec-completeness): a PULSE/loading indicator + a
// present-progressive aria-live note, not a completion checkmark.
// ---------------------------------------------------------------------------

function setProbing(on, label) {
    const note = $('aaf-local-note');
    if (note) {
        note.textContent = '';
        note.classList.toggle('aaf-note-loading', !!on);
        if (on) {
            const spin = document.createElement('span');
            spin.className = 'aaf-spinner aaf-spinner-sm';
            spin.setAttribute('aria-hidden', 'true');
            note.appendChild(spin);
            note.appendChild(document.createTextNode(label || 'Probing for local runtimes…'));
        }
    }
    const btn = $('aaf-local-probe-btn');
    if (btn) {
        btn.disabled = !!on;
        btn.classList.toggle('aaf-probing', !!on);
        btn.setAttribute('aria-busy', on ? 'true' : 'false');
        const lab = btn.querySelector('.aaf-local-probe-label');
        if (lab) lab.textContent = on ? 'Probing…' : 'Probe';
    }
    // A disabled placeholder select in the runtimes area so the busy window LOOKS
    // active, not empty (the ii-d "a select must look busy, not dead" rule).
    const list = $('aaf-local-runtimes');
    if (list && on) {
        list.textContent = '';
        const sel = document.createElement('select');
        sel.className = 'aaf-select aaf-select-loading';
        sel.disabled = true;
        const opt = document.createElement('option');
        opt.textContent = 'Probing local runtimes…';
        sel.appendChild(opt);
        list.appendChild(sel);
    }
}

function setMessage(msg) {
    const note = $('aaf-local-note');
    if (note) { note.classList.remove('aaf-note-loading'); note.textContent = msg || ''; }
}

// ---------------------------------------------------------------------------
// Render the found runtimes as live pick lists (B5 verified-grid grammar). Dynamic
// data-driven content via createElement -- never structural innerHTML (sec-9); every
// model string arrives sanitized from the probe and renders as textContent.
// ---------------------------------------------------------------------------

function makeRuntimeBlock(runtime) {
    const wrap = document.createElement('div');
    wrap.className = 'aaf-local-runtime aaf-field';

    const label = document.createElement('label');
    label.className = 'aaf-label';
    label.textContent = 'Model';
    wrap.appendChild(label);

    const models = Array.isArray(runtime.models) ? runtime.models : [];
    const sel = document.createElement('select');
    sel.className = 'aaf-select aaf-local-model-select';
    const placeholder = document.createElement('option');
    placeholder.value = '';
    placeholder.textContent = models.length ? 'Choose a model…' : 'No models installed…';
    sel.appendChild(placeholder);
    models.forEach((m) => {
        if (!m || !m.model_id) return;
        const opt = document.createElement('option');
        opt.value = m.model_id;                            // value = model_id (raw routing id)
        opt.textContent = m.display_name || m.model_id;    // shown = display_name else id
        sel.appendChild(opt);
    });
    sel.addEventListener('change', (e) => {
        const model = e.target.value;
        if (model) resolveLocalPick(runtime.provider, model, runtime.base_url || '');
    });
    wrap.appendChild(sel);

    const prov = document.createElement('p');
    prov.className = 'aaf-help aaf-local-provenance';
    prov.textContent = PROVENANCE[runtime.provider] || PROVENANCE.openai_compat;
    wrap.appendChild(prov);

    if (!models.length) {
        const empty = document.createElement('p');
        empty.className = 'aaf-help aaf-help-note';
        empty.textContent = NO_MODELS_MSG;
        wrap.appendChild(empty);
    }
    return wrap;
}

function renderRuntimes(runtimes, probedUrl, isSweep) {
    const list = $('aaf-local-runtimes');
    if (!list) return;
    list.textContent = '';
    if (!runtimes.length) {
        // Honest absence (spec Sec 8): the sweep names the default ports; an
        // explicit probe names the url that did not answer.
        setMessage(isSweep ? SWEEP_EMPTY_MSG : unreachableMsg(probedUrl));
        return;
    }
    setMessage('');
    runtimes.forEach((rt) => list.appendChild(makeRuntimeBlock(rt)));
}

// ---------------------------------------------------------------------------
// The probe itself (async-start; token-guarded). Consumes the a2 route; never
// echoes response bodies (the route already sanitizes to model ids only).
// ---------------------------------------------------------------------------

async function runProbe(baseUrl) {
    const isSweep = !baseUrl;
    const gen = ++_probeGen;
    setProbing(true, isSweep ? 'Probing the default local ports…' : `Probing ${baseUrl}…`);
    let data = null;
    try {
        const resp = await fetch(LOCAL_DETECT_URL, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(isSweep ? {} : { base_url: baseUrl }),
        });
        data = resp.ok ? await resp.json().catch(() => null) : null;
    } catch (err) {
        data = null;                                       // unreachable -> honest empty, never a throw
    }
    if (gen !== _probeGen) return;                         // superseded by a newer probe -> discard
    setProbing(false);
    const runtimes = (data && Array.isArray(data.runtimes)) ? data.runtimes : [];
    renderRuntimes(runtimes, baseUrl || '', isSweep);
}

// The zero-typing default-port sweep, fired when the branch is entered.
function probeDefaultRuntimes() { runProbe(null); }

function probeCustom() {
    const input = $('aaf-local-url');
    const url = input ? input.value.trim() : '';
    if (!url) { setMessage('Enter a runtime address to probe.'); return; }
    runProbe(url);
}

// ---------------------------------------------------------------------------
// Lifecycle
// ---------------------------------------------------------------------------

function initLocalBranch(coreApi) {
    if (coreApi) _core = coreApi;              // the accessor seam (getFlow/beginResolve/renderState)
    $('aaf-local-probe-btn')?.addEventListener('click', probeCustom);
    const input = $('aaf-local-url');
    if (input) {
        input.addEventListener('keydown', (e) => {
            if (e.key === 'Enter') { e.preventDefault(); probeCustom(); }
        });
    }
}

function resetLocalBranch() {
    _probeGen++;                                           // invalidate any in-flight probe render
    const list = $('aaf-local-runtimes');
    if (list) list.textContent = '';
    const input = $('aaf-local-url');
    if (input) input.value = '';
    setProbing(false);
    setMessage('');
}

export {
    initLocalBranch,
    enterLocalMode,
    syncKeylessKeySection,
    resetLocalBranch,
};
