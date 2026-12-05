// Shared Settings temperature control (S2c-ii). ONE brain for both the edit and add
// views: sets the slider max from cap.temperature_max (the server single-source), honest-
// gates (hides) when temperature_max is null (deepseek-reasoner), and mirrors the hub's
// Anthropic ext-thinking -> 1.0 pin (_temperatureDisabledReason). Caller-side only -- it
// reads/writes the form's own #<context>-temperature slider + the temp wrapper; it does NOT
// touch cognitive-params (the ext-thinking checkbox is read by id, not re-mounted).
(function () {
    'use strict';

    // The cognitive-params component (which owns the ext-thinking checkbox) mounts into a
    // DIFFERENT container per Settings view: the edit view mounts into #edit-cortex-panel
    // (agent-edit.js), the add view into #cognitive-params-add (agent-crud.js). The checkbox
    // carries [data-cog-extended-thinking] in BOTH (cognitive-params.js, UNTOUCHED). We scope
    // by the real mount container so the live re-pin works in both views (the edit view has
    // NO #cognitive-params-edit -- a direct '#cognitive-params-' + context query would no-op).
    function _cogScopeId(context) {
        return (context === 'add') ? 'cognitive-params-add' : 'edit-cortex-panel';
    }

    // SINGLE-SOURCE the pin rule (anti-drift, LA 2026-05-30): delegate to the hub's
    // _temperatureDisabledReason (exposed on window.LlmControlsSection in Task 2) -- do NOT
    // replicate the anthropic+ext-thinking->1.0 rule or its reason string here (the silent-drift
    // class: thinking_config, stub max). The hub fn reads cap.provider + agent.parameters
    // .extended_thinking_enabled, so wrap params as the agent. Safe '' fallback if the hub module
    // is somehow not loaded (degrades to unpinned; both modules load on the page).
    function _pinReason(cap, params) {
        var ls = window.LlmControlsSection;
        return (ls && ls.temperatureDisabledReason)
            ? window.LlmControlsSection.temperatureDisabledReason({ parameters: params }, cap)
            : '';
    }

    // context: 'edit' | 'add'. cap: the capability descriptor (server for edit, stub for add).
    // params: the agent's current parameters (for the pin's ext-thinking state + the stored temp).
    function updateTemperatureControl(context, cap, params) {
        var wrap = document.getElementById('temp-wrap-' + context);     // the temp block container
        var slider = document.getElementById((context === 'add' ? 'agent' : 'edit') + '-temperature');
        if (!wrap || !slider) return;
        var max = cap ? cap.temperature_max : 2.0;
        // honest-gate: temp ignored (deepseek-reasoner) -> hide the whole block.
        if (max == null) { wrap.style.display = 'none'; return; }
        wrap.style.display = '';
        slider.max = max;
        var reason = _pinReason(cap, params);
        var stored = (params && typeof params.temperature === 'number') ? params.temperature : 1.0;
        var shown = reason ? 1.0 : Math.min(stored, max);
        slider.value = shown;
        slider.disabled = !!reason;                          // greyed when pinned
        wrap.title = reason || '';                            // zero-layout tooltip (matches S2c-i)
        slider.setAttribute('aria-label', reason ? ('Temperature (' + reason + ')') : 'Temperature');
        var label = document.getElementById('temp-value-' + context);
        if (label) label.textContent = shown;
    }

    // Live re-pin: when the ext-thinking checkbox (in cognitive-params) changes in THIS modal,
    // re-evaluate the pin WITHOUT re-mounting cognitive-params (read its checkbox by id). We
    // DELEGATE off the stable mount container (not the checkbox itself) for two reasons: the
    // edit view's cognitive-params mounts ASYNCHRONOUSLY (loadAndMountCognitiveParams), so the
    // checkbox may not exist yet when this runs; and the add view RE-MOUNTS on each preset
    // change. Delegation survives both. getCap/getParams are stored on the scope so re-wiring
    // (add-view preset switch) refreshes them while a single delegated listener stays attached.
    function wireTemperatureControl(context, getCap, getParams) {
        var scope = document.getElementById(_cogScopeId(context));
        if (!scope) return;
        scope._tempGetCap = getCap;                          // always refresh the latest getters
        scope._tempGetParams = getParams;
        if (scope._tempWired) return;                        // attach the delegated listener ONCE
        scope._tempWired = true;
        scope.addEventListener('change', function (e) {
            var t = e && e.target;
            if (!t || typeof t.matches !== 'function' || !t.matches('[data-cog-extended-thinking]')) return;
            var getC = scope._tempGetCap, getP = scope._tempGetParams;
            var base = (typeof getP === 'function' && getP()) || {};
            var p = Object.assign({}, base, { extended_thinking_enabled: !!t.checked });
            updateTemperatureControl(context, typeof getC === 'function' ? getC() : null, p);
        });
    }

    window.TemperatureControl = { updateTemperatureControl: updateTemperatureControl, wireTemperatureControl: wireTemperatureControl };
})();
