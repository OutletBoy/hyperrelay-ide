// js/components/settings-tabs/tool-ceiling.js
// Tool Ceiling Toggle -- load/save to config.json feature_flags
// (agentic_max_ticks_enabled / agentic_max_ticks). Moved out of settings-ui.js
// (permsafe-B R2, which touched the save) because that file is over the sec-9
// size ceiling; settings-ui.js imports it, and the switch and slider it renders
// call window._saveToolCeiling. A save that did not land says why
// (window.hrSaveRefusal, js/utils/save-refusal.js) and reloads what is stored.

window._loadToolCeiling = async function () {
    try {
        var resp = await fetch('/api/config');
        if (!resp.ok) return;
        var cfg = await resp.json();
        var ff = cfg.feature_flags || {};
        var enabled = !!ff.agentic_max_ticks_enabled;
        var value = parseInt(ff.agentic_max_ticks, 10) || 50;
        var toggle = document.getElementById('tool-ceiling-enabled');
        var slider = document.getElementById('tool-ceiling-value');
        var display = document.getElementById('tool-ceiling-display');
        var wrap = document.getElementById('tool-ceiling-slider-wrap');
        if (toggle) toggle.checked = enabled;
        if (slider) slider.value = value;
        if (display) display.textContent = value;
        if (wrap) wrap.style.display = enabled ? 'flex' : 'none';
    } catch (e) {}
};

window._saveToolCeiling = async function () {
    var toggle = document.getElementById('tool-ceiling-enabled');
    var slider = document.getElementById('tool-ceiling-value');
    var wrap = document.getElementById('tool-ceiling-slider-wrap');
    var enabled = toggle ? toggle.checked : false;
    var value = slider ? parseInt(slider.value, 10) : 50;
    if (wrap) wrap.style.display = enabled ? 'flex' : 'none';

    try {
        var resp = await fetch('/api/config');
        if (!resp.ok) return;
        var cfg = await resp.json();
        if (!cfg.feature_flags) cfg.feature_flags = {};
        cfg.feature_flags.agentic_max_ticks_enabled = enabled;
        cfg.feature_flags.agentic_max_ticks = value;
        var saved = await fetch('/api/config', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(cfg),
        });
        // permsafe-B R2: never "set" for a save that did not land; say why and
        // put the controls back to what is stored.
        var said = await window.hrSaveRefusal(saved, 'Failed to save tool ceiling');
        if (said) {
            if (typeof showToast === 'function') showToast(said, 'error');
            if (typeof window._loadToolCeiling === 'function') window._loadToolCeiling();
            return;
        }
        if (typeof showToast === 'function') {
            showToast(enabled ? 'Tool ceiling set to ' + value : 'Tool ceiling disabled (unlimited)', 'success');
        }
    } catch (e) {
        if (typeof showToast === 'function') showToast('Failed to save tool ceiling', 'error');
    }
};
