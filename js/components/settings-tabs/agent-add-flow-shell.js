// js/components/settings-tabs/agent-add-flow-shell.js
// Epic B Slice B5-iii-b0: the STATIC SHELL half of the add-flow component family.
//
// This module owns ONLY the record-less static HTML template (renderAddFlow) plus
// the two provider-label constants its manual-provider options builder consumes.
// It has NO state, NO DOM reads, and NO fetch -- it emits markup once at add-view
// render time. The state machine (agent-add-flow.js) imports renderAddFlow +
// PROVIDER_LABELS from here; the CSS gates every region off the root data-attrs
// the machine stamps. Split out of the 994-line core under the sec-9 decompose-
// before-touch rule (B5-iii-b0); ZERO behavior change -- the template is moved
// byte-for-byte.

// Provider labels for the chip + the manual provider <select>. Values are the
// detect-key route's provider strings (anthropic/google/vertex/openai/deepseek/
// xai) plus claude_code (no key, no detect -- chosen directly in the manual branch).
const PROVIDER_LABELS = {
    anthropic: 'Anthropic Claude',
    openai: 'OpenAI',
    google: 'Google AI Studio',
    vertex: 'Google Vertex AI',
    xai: 'xAI Grok',
    deepseek: 'DeepSeek',
    claude_code: 'Claude Code',
};

// The manual-branch provider options (six cloud providers + Vertex + the keyless
// Claude Code SDK). Order = the LA's rough usage frequency.
const MANUAL_PROVIDERS = ['anthropic', 'openai', 'google', 'vertex', 'xai', 'deepseek', 'claude_code'];

// ---------------------------------------------------------------------------
// Shell markup (static literals -> innerHTML is safe; every DYNAMIC value from a
// response is injected later via textContent / createElement, never innerHTML --
// display_name arrives sanitized but rendering stays textContent per R1 + lens-3)
// ---------------------------------------------------------------------------

function renderAddFlow() {
    const manualOptions = MANUAL_PROVIDERS.map((p) => {
        const label = p === 'claude_code'
            ? 'Claude Code (SDK — no key)'
            : PROVIDER_LABELS[p];
        return `<option value="${p}">${label}</option>`;
    }).join('');

    return `
    <div class="aaf" id="aaf-root" data-aaf-state="IDLE" data-aaf-mode="detect">
        <div class="aaf-intro">
            <h4 class="aaf-title"><i class="fa-solid fa-plug-circle-bolt" aria-hidden="true"></i> Connect a provider</h4>
            <p class="aaf-subtitle">Enter a key and HyperRelay detects the provider and lists its live models — or enter the provider and model manually.</p>
        </div>

        <div class="aaf-branch" role="tablist" aria-label="How to add a model">
            <button type="button" class="aaf-branch-btn" id="aaf-branch-detect" role="tab" aria-selected="true" data-aaf-set-mode="detect">
                <i class="fa-solid fa-wand-magic-sparkles" aria-hidden="true"></i><span>Detect from key</span>
            </button>
            <button type="button" class="aaf-branch-btn" id="aaf-branch-manual" role="tab" aria-selected="false" data-aaf-set-mode="manual">
                <i class="fa-solid fa-keyboard" aria-hidden="true"></i><span>Enter manually</span>
            </button>
        </div>

        <div id="api-key-section-add" class="aaf-field aaf-key-section">
            <label class="aaf-label" for="agent-apikey">API Key</label>
            <div id="existing-key-selector" class="aaf-existing-key hidden">
                <select id="use-existing-key" onchange="applyExistingKey()" class="aaf-select">
                    <option value="">Use an existing key from the same provider…</option>
                </select>
            </div>
            <div class="aaf-key-row">
                <input type="password" id="agent-apikey" class="aaf-input aaf-key-input" placeholder="sk-…" autocomplete="off" spellcheck="false">
                <button type="button" class="aaf-detect-btn" id="aaf-detect-btn" data-aaf-detect disabled aria-label="Detect provider from this key">
                    <span class="aaf-spinner aaf-spinner-btn" aria-hidden="true"></span>
                    <span class="aaf-detect-label">Detect</span>
                </button>
            </div>
            <p class="aaf-help"><i class="fa-solid fa-lock" aria-hidden="true"></i> Stored locally; only ever sent to the provider's own endpoint.</p>
        </div>

        <button type="button" class="aaf-local-trigger" id="aaf-to-local" data-aaf-set-mode="local">
            <i class="fa-solid fa-server" aria-hidden="true"></i> Or connect a local model
        </button>

        <div class="aaf-detect-region" id="aaf-detect-region">
            <div class="aaf-detecting" id="aaf-detecting" role="status" aria-live="polite">
                <span class="aaf-spinner" aria-hidden="true"></span>
                <span class="aaf-detecting-text">Validating against the provider endpoint — this can take up to ~30s.</span>
            </div>

            <div class="aaf-detected" id="aaf-detected">
                <div class="aaf-chip" id="aaf-provider-chip" aria-live="polite"></div>
                <div class="aaf-field" id="aaf-model-select-wrap">
                    <label class="aaf-label" for="aaf-model-select">Model</label>
                    <select id="aaf-model-select" class="aaf-select">
                        <option value="">Choose a model…</option>
                    </select>
                </div>
                <div class="aaf-field hidden" id="aaf-detect-manual-wrap">
                    <label class="aaf-label" for="aaf-detect-manual-select">Model</label>
                    <select id="aaf-detect-manual-select" class="aaf-select">
                        <option value="">Choose a model…</option>
                    </select>
                    <p class="aaf-help aaf-help-note" id="aaf-detect-manual-note"></p>
                    <div class="aaf-field aaf-custom-wrap hidden" id="aaf-detect-custom-wrap">
                        <label class="aaf-label" for="aaf-detect-manual-model">Custom model ID</label>
                        <input type="text" id="aaf-detect-manual-model" class="aaf-input" placeholder="enter the model id" autocomplete="off" spellcheck="false">
                    </div>
                </div>
            </div>

            <div class="aaf-failed" id="aaf-detect-failed" role="alert" aria-live="assertive">
                <div class="aaf-failed-head"><i class="fa-solid fa-circle-exclamation" aria-hidden="true"></i><span>Could not detect a provider</span></div>
                <p class="aaf-failed-body" id="aaf-detect-failed-body"></p>
                <div class="aaf-failed-actions">
                    <button type="button" class="aaf-btn-secondary" id="aaf-detect-retry"><i class="fa-solid fa-rotate" aria-hidden="true"></i> Retry</button>
                    <button type="button" class="aaf-btn-link" id="aaf-detect-to-manual">Enter the provider and model manually</button>
                </div>
            </div>
        </div>

        <div class="aaf-manual-region" id="aaf-manual-region">
            <div class="aaf-field">
                <label class="aaf-label" for="aaf-provider-select">Provider</label>
                <select id="aaf-provider-select" class="aaf-select">
                    <option value="">Choose a provider…</option>
                    ${manualOptions}
                </select>
            </div>
            <div class="aaf-field" id="aaf-manual-model-wrap">
                <label class="aaf-label" for="aaf-manual-model-select">Model</label>
                <select id="aaf-manual-model-select" class="aaf-select">
                    <option value="">Choose a model…</option>
                </select>
                <p class="aaf-help aaf-help-note" id="aaf-manual-model-note"></p>
                <div class="aaf-field aaf-custom-wrap hidden" id="aaf-manual-custom-wrap">
                    <label class="aaf-label" for="aaf-manual-model">Custom model ID</label>
                    <input type="text" id="aaf-manual-model" class="aaf-input" placeholder="e.g. gpt-5.1" autocomplete="off" spellcheck="false">
                    <p class="aaf-help">Capabilities resolve from HyperRelay's manifest — conservative, unverified defaults until first use.</p>
                </div>
            </div>
        </div>

        <div class="aaf-local-region" id="aaf-local-region">
            <div class="aaf-local-head">
                <h4 class="aaf-local-title"><i class="fa-solid fa-server" aria-hidden="true"></i> Connect a local model</h4>
                <button type="button" class="aaf-btn-link" id="aaf-local-back" data-aaf-set-mode="detect">Use an API key instead</button>
            </div>
            <p class="aaf-subtitle">No key needed — HyperRelay probes the default Ollama and LM Studio ports and lists whatever is running. Pick a model, or enter a custom address.</p>
            <p class="aaf-local-note" id="aaf-local-note" role="status" aria-live="polite"></p>
            <div class="aaf-local-runtimes" id="aaf-local-runtimes"></div>
            <div class="aaf-field aaf-local-custom">
                <label class="aaf-label" for="aaf-local-url">Custom address</label>
                <div class="aaf-key-row">
                    <input type="text" id="aaf-local-url" class="aaf-input" placeholder="http://localhost:11434" autocomplete="off" spellcheck="false">
                    <button type="button" class="aaf-detect-btn" id="aaf-local-probe-btn" aria-label="Probe this address for a local runtime">
                        <span class="aaf-spinner aaf-spinner-btn" aria-hidden="true"></span>
                        <span class="aaf-local-probe-label">Probe</span>
                    </button>
                </div>
                <p class="aaf-help"><i class="fa-solid fa-lock" aria-hidden="true"></i> Probed from the server over your local network — never sent to any provider.</p>
            </div>
        </div>

        <div class="aaf-resolving" id="aaf-resolving" role="status" aria-live="polite">
            <span class="aaf-spinner aaf-spinner-sm" aria-hidden="true"></span>
            <span>Resolving capabilities…</span>
        </div>
    </div>`;
}

export { renderAddFlow, PROVIDER_LABELS, MANUAL_PROVIDERS };
