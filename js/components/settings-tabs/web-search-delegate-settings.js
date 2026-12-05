// js/components/settings-tabs/web-search-delegate-settings.js
// S2.5-b Slice A: global default-off web-search substitute for incapable models.
// The dropdown is the SOLE control: "Off" + one entry per web-capable, Slice-A-
// implemented (Anthropic/Gemini) roster agent. Capability is gated SERVER-side
// (the GET endpoint applies model_supports_web_search + delegate_provider_supported);
// this control renders ONLY what the server returns -- it NEVER decides capability
// client-side (section 14 honest-capability principle).

const DELEGATE_NOT_SAVED = 'The web search choice was not saved. Try again.';

class WebSearchDelegateSettings {
    async fetch() {
        try {
            const res = await fetch('/api/engine-rebuild/web-search-delegates');
            if (!res.ok) throw new Error('HTTP ' + res.status);
            return await res.json();   // {delegates:[{agent_id,display_name}], current}
        } catch (e) {
            console.error('[WebSearchDelegate] fetch error:', e);
            return { delegates: [], current: '' };
        }
    }

    async save(agentId) {
        try {
            const res = await fetch('/api/engine-rebuild/web-search-delegate', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ agent_id: agentId })
            });
            // permsafe-B R2: a save that did not land answers with the reason.
            const said = await window.hrSaveRefusal(res, DELEGATE_NOT_SAVED);
            if (said) return { status: 'error', error: said };
            return await res.json();
        } catch (e) {
            return { status: 'error', error: e.message };
        }
    }

    // Populates a host <select> via createElement (NO structural innerHTML --
    // dynamic data-driven options into an already-constructed <select>, which is
    // exactly what section 9 permits). Reuses the panel's existing select classes.
    async render(selectEl) {
        if (!selectEl) return;
        const { delegates, current } = await this.fetch();
        selectEl.innerHTML = '';
        const off = document.createElement('option');
        off.value = '';
        off.textContent = 'Off (no web search for incapable models)';
        selectEl.appendChild(off);
        for (const d of delegates) {
            const opt = document.createElement('option');
            opt.value = d.agent_id;
            opt.textContent = 'Search via ' + d.display_name;
            selectEl.appendChild(opt);
        }
        selectEl.value = current || '';
        let stored = selectEl.value;
        selectEl.addEventListener('change', async () => {
            const r = await this.save(selectEl.value);
            if (r && r.status === 'saved') { stored = selectEl.value; return; }
            selectEl.value = stored;          // not saved: show what is really stored
            if (typeof window.showToast === 'function') {
                window.showToast((r && r.error) || DELEGATE_NOT_SAVED, 'error');
            }
        });
    }
}

if (typeof window !== 'undefined') window.WebSearchDelegateSettings = WebSearchDelegateSettings;
