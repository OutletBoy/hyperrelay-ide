/**
 * cognitive-params.js -- Capability-driven cognitive-parameters settings component
 *
 * Wave 3a Task 2 (SB-5.23). Renders the per-agent cognitive-parameter
 * surface (effort dropdown, thinking-budget input, per-provider sub-panels)
 * gated by the capability descriptor returned by
 *   GET /api/engine-rebuild/agent-capabilities/{agent_id}
 *
 * Capability-driven design (vs. heuristic string-match):
 *   The legacy pattern in agent-crud.js / cortex-panel.js used model-name
 *   substring tests (modelLower.includes('gemini-3'), etc.) scattered
 *   across two files. Each new model required updating multiple branches
 *   and bugs of the form "provider X has no UI branch at all" followed
 *   naturally. The route-driven path (this module) makes the backend
 *   model_router the single source of truth: when model_router learns
 *   a new family, the UI gates inherit the change for free. Per ADR-001
 *   (Semantic Quality Mandate), the route-driven path is the canonical
 *   model-based approach; the string-match path was the heuristic.
 *
 * Public API (also exposed on window.CognitiveParams):
 *   mountCognitiveParams(container, capability, currentValues, onChange)
 *     -> mounts the rendered surface inside `container` and returns the
 *        root element. `capability` is the JSON response from the route.
 *        `currentValues` seeds the controls. `onChange` (optional) fires
 *        on every user input with the latest values.
 *   getCognitiveParamsValues(container)
 *     -> reads the current state from the mounted DOM and returns the
 *        flat parameter object suitable for persistence.
 *   mountCognitiveParamsLoading(container)
 *     -> mounts the skeleton loader (call before fetch).
 *   mountCognitiveParamsError(container, errorMessage, onRetry)
 *     -> mounts the error card with a Retry button.
 *   loadAndMountCognitiveParams(container, agentId, currentValues, onChange)
 *     -> handles skeleton -> fetch -> mount/error. Returns a promise that
 *        resolves to the mounted root (or null on failure).
 *
 * Effort dropdown options:
 *   The user-facing dropdown exposes LOW / MEDIUM / HIGH / MAX. The
 *   backend EffortLevel enum (effort_system.py) carries a fifth tier
 *   MINIMAL which is intentionally omitted from the UI per the SB-5.23
 *   specification. MAX is gated to opus-4-family agents via the
 *   capability response's `is_max_effort_capable` flag.
 *
 * Validation:
 *   Thinking budget is clamped to (0, max_output_tokens - 1] with
 *   visible feedback states (success / warning / error).
 *
 * Integration:
 *   Replaces the non-claude_code branches in:
 *     - js/components/settings-tabs/agent-edit.js
 *     - js/components/settings-tabs/agent-crud.js
 *   The claude_code branch retains its dedicated panel (left untouched).
 *
 * Style injection:
 *   ensureCogParamsStyles() (delegated to ./cognitive-params/styles-injector.js)
 *   injects the keyframes + scoped stylesheet idempotently on first mount.
 *   Mirrors the canonical content of js/components/cognitive-params.css;
 *   the .css file is the human authoring source and may be linked directly
 *   by index.html if preferred.
 *
 * Tested in tests/test_cognitive_params.js.
 */

import { ensureCogParamsStyles } from './cognitive-params/styles-injector.js';
import {
    EFFORT_TIERS,
    renderEffortDropdown,
    resolveDefaultEffort,
    resolveOfferedEffortLevels,
    resolveSelectedEffort,
} from './cognitive-params/effort-levels.js';

// ============================================================================
// Constants
// ============================================================================

const PROVIDER_LABELS = {
    anthropic: 'Anthropic Claude',
    openai: 'OpenAI',
    google: 'Google Gemini',
    xai: 'xAI Grok',
    deepseek: 'DeepSeek',
    claude_code: 'Claude Code SDK',
};

// ============================================================================
// HTML escaping (defensive; capability fields originate from a trusted
// internal route but we still encode user-visible text to keep the
// component independent of caller assumptions).
// ============================================================================

function escapeText(value) {
    return String(value == null ? '' : value)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

// ============================================================================
// Skeleton + error mounters (used during fetch lifecycle)
// ============================================================================

function mountCognitiveParamsLoading(container) {
    if (!container) return null;
    ensureCogParamsStyles();
    container.innerHTML = `
        <div class="cog-skeleton" role="status" aria-live="polite" aria-label="Loading cognitive parameters">
            <div class="cog-skeleton-bar cog-skeleton-bar--short"></div>
            <div class="cog-skeleton-bar cog-skeleton-bar--long"></div>
            <div class="cog-skeleton-bar cog-skeleton-bar--mid"></div>
            <div class="cog-skeleton-bar cog-skeleton-bar--long"></div>
            <div class="cog-skeleton-bar cog-skeleton-bar--short"></div>
        </div>`;
    return container.firstElementChild || null;
}

function mountCognitiveParamsError(container, errorMessage, onRetry) {
    if (!container) return null;
    ensureCogParamsStyles();
    const safeMsg = escapeText(errorMessage || 'Could not load cognitive parameters.');
    container.innerHTML = `
        <div class="cog-error-card" role="alert" aria-live="assertive">
            <i class="cog-error-icon fa-solid fa-triangle-exclamation" aria-hidden="true"></i>
            <div class="cog-error-body">
                <div class="cog-error-title">Capability Lookup Failed</div>
                <div class="cog-error-msg">${safeMsg}</div>
                <button type="button" class="cog-retry-btn" data-cog-retry>
                    <i class="fa-solid fa-rotate" aria-hidden="true"></i>
                    <span>Retry</span>
                </button>
            </div>
        </div>`;
    const root = container.firstElementChild;
    if (root && typeof onRetry === 'function') {
        const btn = (typeof root.querySelector === 'function')
            ? root.querySelector('[data-cog-retry]')
            : null;
        if (btn && typeof btn.addEventListener === 'function') {
            btn.addEventListener('click', (ev) => {
                if (ev && typeof ev.preventDefault === 'function') ev.preventDefault();
                onRetry();
            });
        }
    }
    return root;
}

// ============================================================================
// HTML composition helpers (effort dropdown lives in ./cognitive-params/effort-levels.js)
// ============================================================================

function renderBudgetInput(currentBudget, maxOutputTokens) {
    const max = Math.max(1, Number(maxOutputTokens) - 1);
    const initial = (currentBudget != null && currentBudget !== '')
        ? Math.max(0, Math.min(Number(currentBudget) || 0, max))
        : 1024;
    return `
        <div class="cog-row cog-budget-row" data-cog-budget-row>
            <label class="cog-label" for="cog-budget-input">
                <span>Thinking Budget</span>
                <span class="cog-help">tokens, max ${max.toLocaleString()}</span>
            </label>
            <div class="cog-budget-input-wrap">
                <input type="number"
                       class="cog-budget-input"
                       id="cog-budget-input"
                       data-cog-budget-input
                       min="0"
                       max="${max}"
                       step="256"
                       value="${initial}"
                       aria-describedby="cog-budget-msg">
                <span class="cog-budget-suffix">tokens</span>
            </div>
            <div class="cog-validation-msg" id="cog-budget-msg" data-cog-validation-msg>
                <i class="cog-validation-icon fa-solid fa-circle-check" aria-hidden="true"></i>
                <span data-cog-validation-text>Within budget</span>
            </div>
        </div>`;
}

function renderProviderPanels(capability, currentValues) {
    const provider = String(capability.provider || '').toLowerCase();
    const anthropicVisible = provider === 'anthropic' || capability.supports_extended_thinking;
    // cap-parity (LA 2026-05-29): honest flag ONLY. The `provider === 'google' ||`
    // fallback was a Q2-shape heuristic that masked the Vertex-Google descriptor gap;
    // now that supports_thinking_config is True for EVERY Google agent (bare + Vertex)
    // via the boundary normalization, the flag alone covers everything the heuristic showed.
    const googleVisible = !!capability.supports_thinking_config;
    const openaiVisible = provider === 'openai';
    const xaiVisible = provider === 'xai';
    const deepseekVisible = provider === 'deepseek';

    const panel = (id, title, visible, body) => `
        <div class="cog-provider-panel" data-cog-panel="${id}" data-visible="${visible ? 'true' : 'false'}">
            <div class="cog-section">
                <h5 class="cog-section-title">
                    <i class="fa-solid fa-circle-nodes" aria-hidden="true"></i>
                    <span>${escapeText(title)}</span>
                </h5>
                ${body}
            </div>
        </div>`;

    // S2c-i hub->Settings sync fix (LA smoke 2026-05-30): bind `checked` to the stored value
    // (mirrors the Google thinking_level select below, which already reads currentValues). The
    // checkbox previously rendered WITHOUT a checked binding -- only `disabled` from capability --
    // so a hub-side Extended-thinking toggle (which persists extended_thinking_enabled + broadcasts
    // roster-updated) never surfaced here: opening Settings after a hub toggle always showed it
    // unchecked. getCognitiveParamsValues already reads the checkbox back on save, so this closes
    // the round-trip. The honest-gate (`disabled` when the model lacks the capability) is preserved.
    const extEnabled = !!(currentValues && currentValues.extended_thinking_enabled);
    const anthropicBody = `
        <div class="cog-row">
            <label class="cog-label">
                <span>Extended thinking</span>
                <input type="checkbox" data-cog-extended-thinking
                       ${extEnabled ? 'checked' : ''}
                       ${capability.supports_extended_thinking ? '' : 'disabled'}>
            </label>
            <p class="cog-help">Surfaces interleaved reasoning blocks. Available on Claude 3.7+ models.</p>
        </div>`;

    // cap-parity (LA 2026-05-29): the Gemini thinking control is a per-model LEVEL
    // select driven by capability.thinking_levels (verified server-side), NOT a fake
    // budget input and NOT a hardcoded dynamic/low/high set. Stored value preselects;
    // a stored value not in the list (e.g. legacy "dynamic") falls back to the per-model
    // default so the control is never blank.
    const gLevels = Array.isArray(capability.thinking_levels) ? capability.thinking_levels : [];
    const gDefault = capability.thinking_level_default || (gLevels[gLevels.length - 1] || '');
    const gStored = currentValues && currentValues.thinking_level;
    const gSelected = (gStored && gLevels.indexOf(gStored) !== -1) ? gStored : gDefault;
    const gLevelOpts = gLevels.map(function (lv) {
        const label = lv.charAt(0).toUpperCase() + lv.slice(1);
        return '<option value="' + lv + '"' + (lv === gSelected ? ' selected' : '') + '>' + label + '</option>';
    }).join('');
    const googleBody = `
        <div class="cog-row">
            <label class="cog-label" for="cog-thinking-config"><span>Thinking level</span></label>
            <select class="cog-budget-input" id="cog-thinking-config" data-cog-thinking-config
                    style="padding-right: 12px;">${gLevelOpts}</select>
            <p class="cog-help">Gemini 3.x reasoning depth (thinkingLevel). Per-model: Pro omits "minimal".</p>
        </div>`;

    // section 14 HONEST CARD GATE (B5-iii-b2): a card may reference the effort
    // dropdown ONLY when that dropdown renders for THIS model. The dropdown gate
    // is capability.supports_reasoning_effort (renderRoot's `supportsEffort`);
    // read the SAME flag here (single-source, ADR-026) so grok-4 (auto-reasons,
    // no dropdown) never reads "the dropdown above". When the knob is absent the
    // card states the honest alternative (reasoning is automatic; no control).
    const supportsEffort = !!capability.supports_reasoning_effort && resolveOfferedEffortLevels(capability).length > 0;

    const openaiBody = supportsEffort
        ? `<p class="cog-help">Reasoning effort applies through the effort dropdown above. GPT-5 family carries native delta.reasoning_content.</p>`
        : `<p class="cog-help">This model reasons automatically; no reasoning-effort control is exposed. GPT-5 family carries native delta.reasoning_content.</p>`;

    const xaiBody = supportsEffort
        ? `<p class="cog-help">Reasoning effort applies through the effort dropdown above. Grok reasoning models honor the low / medium / high tier.</p>`
        : `<p class="cog-help">This Grok model reasons automatically; no reasoning-effort control is exposed.</p>`;

    const deepseekBody = `
        <p class="cog-help">DeepSeek Reasoner emits delta.reasoning_content automatically; no per-agent toggle is needed.</p>`;

    return [
        panel('anthropic', 'Anthropic Extended Thinking', anthropicVisible, anthropicBody),
        panel('google', 'Google Thinking Config', googleVisible, googleBody),
        panel('openai', 'OpenAI Reasoning', openaiVisible, openaiBody),
        panel('xai', 'xAI Reasoning', xaiVisible, xaiBody),
        panel('deepseek', 'DeepSeek Reasoning', deepseekVisible, deepseekBody),
    ].join('');
}

function renderRoot(capability, currentValues) {
    const provider = String(capability.provider || 'unknown').toLowerCase();
    const providerLabel = PROVIDER_LABELS[provider] || provider;
    const isMaxCapable = !!capability.is_max_effort_capable;
    // section 14 HONEST CAPABILITY GATE (Q2 hotfix 2026-05-28): show the effort
    // dropdown IFF the model exposes a reasoning_effort knob (the behavioral
    // capability flag computed in agent_capabilities.py). The prior
    // "any provider except deepseek" heuristic surfaced a FAKE effort control for
    // every non-deepseek provider regardless of support (e.g. google), and
    // agent_manager._validate_parameters silently DROPS reasoning_effort for
    // providers that don't support it -> the control no-op'd on save. Mirrors the
    // Mode Control Hub gate (3f86801); never a provider heuristic.
    const supportsEffort = !!capability.supports_reasoning_effort && resolveOfferedEffortLevels(capability).length > 0;
    // cap-parity (LA 2026-05-29): budget is an ANTHROPIC control only. Gemini 3.x uses
    // thinkingLevel (the Google panel's level select), NOT a numeric budget -- the old
    // `|| supports_thinking_config` term made bare Gemini render a fake Thinking Budget
    // input. Decoupled: Google -> level, Anthropic -> budget, never both.
    // MIGRATION (plug-and-play): a budget-era Gemini (2.5) WOULD need a budget control
    // again -- re-introduce a generation-aware budget gate keyed on a budget-era
    // capability flag at that point. No 2.5 agent exists in the all-3.x roster today,
    // so Anthropic-only is correct now.
    const supportsBudget = !!capability.supports_extended_thinking;
    const effortLevels = supportsEffort ? resolveOfferedEffortLevels(capability) : [];
    const effortDefault = resolveDefaultEffort(effortLevels, capability.effort_default);
    const initialEffort = resolveSelectedEffort(
        effortLevels, currentValues && currentValues.effort, effortDefault,
    );
    const initialBudget = (currentValues && currentValues.thinking_budget != null)
        ? currentValues.thinking_budget
        : 1024;

    const effortSection = supportsEffort ? `
        <div class="cog-section" data-cog-effort-section>
            <h5 class="cog-section-title">
                <i class="fa-solid fa-gauge-high" aria-hidden="true"></i>
                <span>Reasoning Effort</span>
            </h5>
            <div class="cog-row">
                <label class="cog-label">
                    <span>Effort tier</span>
                    <span class="cog-help">${escapeText(providerLabel)}</span>
                </label>
                ${renderEffortDropdown(initialEffort, effortLevels, effortDefault)}
                <p class="cog-help">Higher tiers spend more tokens on reasoning before responding.</p>
            </div>
        </div>` : '';

    const budgetSection = supportsBudget ? `
        <div class="cog-section" data-cog-budget-section>
            <h5 class="cog-section-title">
                <i class="fa-solid fa-coins" aria-hidden="true"></i>
                <span>Thinking Budget</span>
            </h5>
            ${renderBudgetInput(initialBudget, capability.max_output_tokens)}
        </div>` : '';

    const providerPanels = renderProviderPanels(capability, currentValues);

    return `
        <div class="cog-params-root"
             data-cog-root="true"
             data-cog-provider="${escapeText(provider)}"
             data-cog-agent-id="${escapeText(capability.agent_id || '')}"
             data-cog-max-output-tokens="${escapeText(capability.max_output_tokens || 0)}"
             data-cog-is-max-capable="${isMaxCapable ? 'true' : 'false'}">
            ${effortSection}
            ${budgetSection}
            ${providerPanels}
        </div>`;
}

// ============================================================================
// Behavior wiring (event handlers attached after mount)
// ============================================================================

function wireEffortListbox(root, onChange) {
    const trigger = root.querySelector('[data-cog-effort-trigger]');
    const listbox = root.querySelector('.cog-effort-listbox');
    const triggerLabel = root.querySelector('[data-cog-effort-trigger-label]');
    if (!trigger || !listbox) return;

    const close = () => {
        listbox.setAttribute('data-open', 'false');
        trigger.setAttribute('aria-expanded', 'false');
    };
    const open = () => {
        listbox.setAttribute('data-open', 'true');
        trigger.setAttribute('aria-expanded', 'true');
    };

    trigger.addEventListener('click', (ev) => {
        ev.preventDefault();
        const isOpen = listbox.getAttribute('data-open') === 'true';
        if (isOpen) close();
        else open();
    });

    if (typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
        document.addEventListener('click', (ev) => {
            const t = ev && ev.target;
            const insideListbox = listbox.contains && t && listbox.contains(t);
            const insideTrigger = trigger.contains && t && trigger.contains(t);
            if (!insideListbox && !insideTrigger) close();
        });
    }

    const options = root.querySelectorAll('[data-cog-effort-options] .cog-effort-option');
    options.forEach((opt) => {
        opt.addEventListener('click', (ev) => {
            ev.preventDefault();
            ev.stopPropagation();
            if (opt.classList && opt.classList.contains('cog-effort-option--disabled')) {
                return;
            }
            const value = opt.getAttribute('data-value') || 'medium';
            options.forEach((o) => o.setAttribute('aria-selected', 'false'));
            opt.setAttribute('aria-selected', 'true');
            const optLabel = opt.querySelector ? opt.querySelector('.cog-effort-option-label') : null;
            if (triggerLabel) {
                triggerLabel.textContent = (optLabel && optLabel.textContent) ? optLabel.textContent : value;
            }
            close();
            if (typeof onChange === 'function') {
                onChange(getCognitiveParamsValues(root));
            }
        });
    });
}

function wireBudgetInput(root, onChange) {
    const input = root.querySelector('[data-cog-budget-input]');
    const row = root.querySelector('[data-cog-budget-row]');
    const msgText = root.querySelector('[data-cog-validation-text]');
    const msgIcon = row ? row.querySelector('.cog-validation-icon') : null;
    if (!input || !row) return;
    const max = parseInt(input.getAttribute('max') || '0', 10);

    const validate = () => {
        const raw = input.value;
        const num = Number(raw);
        let state = 'success';
        let msg = 'Within budget';
        let iconClass = 'fa-solid fa-circle-check';

        if (raw === '' || isNaN(num)) {
            state = 'warning';
            msg = 'Budget is empty; runtime will fall back to provider default';
            iconClass = 'fa-solid fa-triangle-exclamation';
        } else if (num < 0) {
            state = 'error';
            msg = 'Budget must be non-negative';
            iconClass = 'fa-solid fa-circle-xmark';
        } else if (num > max) {
            state = 'error';
            msg = `Budget cannot exceed ${max.toLocaleString()} (max_output_tokens - 1)`;
            iconClass = 'fa-solid fa-circle-xmark';
        } else if (num > Math.floor(max * 0.9)) {
            state = 'warning';
            msg = 'Approaching the response budget ceiling';
            iconClass = 'fa-solid fa-triangle-exclamation';
        }

        row.setAttribute('data-validation', state);
        if (msgText) msgText.textContent = msg;
        if (msgIcon) {
            msgIcon.className = 'cog-validation-icon ' + iconClass;
            msgIcon.style.animation = 'none';
            // Force reflow to restart the pop animation cleanly.
            // eslint-disable-next-line no-unused-expressions
            msgIcon.offsetWidth;
            msgIcon.style.animation = '';
        }
    };

    input.addEventListener('input', () => {
        validate();
        if (typeof onChange === 'function') {
            onChange(getCognitiveParamsValues(root));
        }
    });
    validate();
}

function wireExtendedThinkingToggle(root, onChange) {
    const toggle = root.querySelector('[data-cog-extended-thinking]');
    if (!toggle) return;
    toggle.addEventListener('change', () => {
        if (typeof onChange === 'function') {
            onChange(getCognitiveParamsValues(root));
        }
    });
}

function wireThinkingConfigSelect(root, onChange) {
    const sel = root.querySelector('[data-cog-thinking-config]');
    if (!sel) return;
    sel.addEventListener('change', () => {
        if (typeof onChange === 'function') {
            onChange(getCognitiveParamsValues(root));
        }
    });
}

// ============================================================================
// Public mount / read
// ============================================================================

function mountCognitiveParams(container, capability, currentValues, onChange) {
    if (!container) return null;
    if (!capability || typeof capability !== 'object') {
        container.innerHTML = '';
        return null;
    }
    ensureCogParamsStyles();
    container.innerHTML = renderRoot(capability, currentValues || {});
    const root = container.firstElementChild;
    if (!root) return null;

    wireEffortListbox(root, onChange);
    wireBudgetInput(root, onChange);
    wireExtendedThinkingToggle(root, onChange);
    wireThinkingConfigSelect(root, onChange);

    return root;
}

function getCognitiveParamsValues(rootOrContainer) {
    if (!rootOrContainer) return {};
    let root = rootOrContainer;
    if (root.getAttribute && root.getAttribute('data-cog-root') === 'true') {
        // already root
    } else if (typeof root.querySelector === 'function') {
        const inner = root.querySelector('[data-cog-root="true"]');
        if (inner) root = inner;
    }

    const out = {};

    const selected = root.querySelector
        ? root.querySelector('[data-cog-effort-options] .cog-effort-option[aria-selected="true"]')
        : null;
    if (selected && typeof selected.getAttribute === 'function') {
        out.effort = selected.getAttribute('data-value') || 'medium';
    }

    const budget = root.querySelector
        ? root.querySelector('[data-cog-budget-input]')
        : null;
    if (budget) {
        const raw = budget.value;
        const num = Number(raw);
        if (raw !== '' && !isNaN(num)) {
            out.thinking_budget = num;
        }
    }

    const ext = root.querySelector
        ? root.querySelector('[data-cog-extended-thinking]')
        : null;
    if (ext && root.getAttribute('data-cog-provider') === 'anthropic') {
        out.extended_thinking_enabled = !!ext.checked;
    }

    const cfg = root.querySelector
        ? root.querySelector('[data-cog-thinking-config]')
        : null;
    if (cfg && ['google', 'vertex'].indexOf(root.getAttribute('data-cog-provider')) !== -1) {
        // vertex serves the same Gemini family: the 'google'-only gate silently
        // dropped a vertex agent's thinking_level at save (LA live-caught
        // 2026-07-12) while the panel rendered fine (capability layer maps the
        // family correctly). Keep collector + validator family-gates in sync.
        // cap-parity (LA 2026-05-29): persist under thinking_level -- the validator's
        // google-branch key (agent_manager.py:551; the Mode Control Hub writes the same
        // key). The legacy param-key write was SILENTLY DROPPED by the validator
        // (no-op-on-save). The select renders capability.thinking_levels, so cfg.value
        // is always a valid level.
        out.thinking_level = cfg.value;
    }

    return out;
}

// ============================================================================
// Convenience -- skeleton -> fetch -> mount/error lifecycle
// ============================================================================

async function loadAndMountCognitiveParams(container, agentId, currentValues, onChange) {
    if (!container || !agentId) return null;
    mountCognitiveParamsLoading(container);
    let capability;
    try {
        const url = `/api/engine-rebuild/agent-capabilities/${encodeURIComponent(agentId)}`;
        const response = await fetch(url);
        if (!response.ok) {
            const text = await response.text().catch(() => '');
            mountCognitiveParamsError(
                container,
                `Server returned ${response.status}. ${text ? text.slice(0, 200) : ''}`.trim(),
                () => loadAndMountCognitiveParams(container, agentId, currentValues, onChange)
            );
            return null;
        }
        capability = await response.json();
    } catch (err) {
        mountCognitiveParamsError(
            container,
            (err && err.message) ? err.message : 'Network error fetching capabilities.',
            () => loadAndMountCognitiveParams(container, agentId, currentValues, onChange)
        );
        return null;
    }
    return mountCognitiveParams(container, capability, currentValues, onChange);
}

// ============================================================================
// Window exposure + ES module exports
// ============================================================================

if (typeof window !== 'undefined') {
    window.CognitiveParams = {
        mountCognitiveParams,
        getCognitiveParamsValues,
        mountCognitiveParamsLoading,
        mountCognitiveParamsError,
        loadAndMountCognitiveParams,
        ensureCogParamsStyles,
        EFFORT_TIERS,
        renderEffortDropdown,   // Sprint 12.7 S1: reused by the Mode Control Hub effort row.
        wireEffortListbox,      // Sprint 12.7 S1: same combobox interaction wiring.
    };
}

export {
    mountCognitiveParams,
    getCognitiveParamsValues,
    mountCognitiveParamsLoading,
    mountCognitiveParamsError,
    loadAndMountCognitiveParams,
    ensureCogParamsStyles,
    EFFORT_TIERS,
    // Sprint 12.7 S1: effort combobox primitives reused by the Mode Control Hub.
    renderEffortDropdown,
    wireEffortListbox,
};
