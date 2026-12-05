// js/services/engine-mode.js
// Moved out of agent-roster.js (permsafe-B R2, which touched setEngineMode)
// to keep that file under the sec-9 size ceiling. Classic script; index.html
// loads it right after agent-roster.js. bootstrap.js calls
// fetchEngineModeFromServer / loadEngineModeSettings; engine_dispatcher.js
// reads window.engineMode.

// ================================================================
// One engine (oneengine-a). Every send runs on the new engine
// (/api/engine-rebuild/chat); the old engine is removed and the
// header badge that switched to it is gone.
//
// The stored setting (config.json feature_flags.engine_mode) stays
// readable so settings files from any past version load without
// error -- but whatever it says ('stable', 'v1', 'v2', garbage,
// missing), the page is on the new engine. The server rewrites a
// stale stored value once (server/routes/one_engine.py).
// Guide: docs/Master-Project-Guide/rebuild/backend/chat-io.md (One engine)
// ================================================================
const ONE_ENGINE = 'rebuild';

// The words a person reads when something still asks for the old engine.
// The server says the same sentence (server/routes/one_engine.py
// OLD_ENGINE_REMOVED); tests/test_oneengine_routes.py keeps them equal.
window.OLD_ENGINE_REMOVED = 'The old engine is removed; this chat runs on the new engine. ' +
    'Reload the page and send your message again.';

let engineMode = ONE_ENGINE;  // Runtime cache -- never anything else

function loadEngineModeSettings() {
    engineMode = ONE_ENGINE;
}
window.loadEngineModeSettings = loadEngineModeSettings;

async function fetchEngineModeFromServer() {
    // The stored value is not consulted: there is one engine. Kept so
    // bootstrap.js's call order is unchanged.
    engineMode = ONE_ENGINE;
}
window.fetchEngineModeFromServer = fetchEngineModeFromServer;

/**
 * A stale caller (an old settings screen, a script) asking for any engine
 * saves the one engine. The whole aiConfig is posted, as before; a refusal
 * is shown and the stored value is left as it was.
 */
async function setEngineMode(_value) {
    engineMode = ONE_ENGINE;
    if (!window.aiConfig) window.aiConfig = {};
    if (!window.aiConfig.feature_flags) window.aiConfig.feature_flags = {};
    const prevFlags = Object.assign({}, window.aiConfig.feature_flags);
    window.aiConfig.feature_flags.engine_mode = ONE_ENGINE;

    try {
        const resp = await fetch('/api/config', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(window.aiConfig)
        });

        if (resp.ok) {
            if (typeof window.showToast === 'function') window.showToast('Engine: Rebuild', 'info');
        } else {
            // permsafe-B R2: not saved -> the stored copy goes back and the reason is shown.
            window.aiConfig.feature_flags = prevFlags;
            const said = await window.hrSaveRefusal(resp, 'Failed to save engine mode');
            if (typeof window.showToast === 'function') window.showToast(said, 'error');
        }
    } catch (err) {
        console.error('[EngineMode] Failed to save engine mode:', err);
        if (typeof window.showToast === 'function') window.showToast('Failed to save engine mode', 'error');
    }
}
window.setEngineMode = setEngineMode;

Object.defineProperty(window, 'engineMode', {
    get: () => ONE_ENGINE,
    set: () => { /* one engine: an assignment from a stale script changes nothing */ },
    configurable: true
});
