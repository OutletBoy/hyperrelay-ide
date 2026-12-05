// js/services/model-pick-source.js
// Epic B Slice B5-iii-b1: the SHARED model-list resolution + provenance surface.
//
// Both model switchers read their selectable list from HERE:
//   - the in-chat per-(chat, agent) dropdown (agent-roster.js), and
//   - the durable settings-card switcher that writes default_model (settings-ui.js).
// Roster stays the single source of an agent's record; this module resolves WHICH
// models are pickable for it, with provenance, so the two tiers stay honest and
// consistent (spec Sec 8, LOCKED Option 2).
//
// Loaded as a CLASSIC <script> (window.ModelPickSource) BEFORE agent-roster.js so
// the classic roster AND the ES-module settings-ui can both consume it without an
// import edge. Extracted from agent-roster.js under the sec-9 EXTRACTION MANDATE
// (Task 1 = behavior-preserving move; the catalog fallback + provenance land in
// Task 2/Task 4).
(function () {
    'use strict';

    // The refresh-capabilities call (B5-iii-a) -- the SAME discovery the capability
    // refresh already runs. Returns BOTH the discovered `models` list AND the
    // Sec-15 absence signal `absent_model_ids` (rostered same-provider models
    // missing from the fresh listing). Never throws (a failed / non-ok fetch
    // yields empty arrays so a switcher never strands on a transient error).
    async function _fetchRefresh(agentId) {
        if (!agentId) return { models: [], absent_model_ids: [] };
        try {
            const res = await fetch('/api/agents/refresh-capabilities', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ agent_id: agentId }),
            });
            const data = res.ok ? await res.json() : {};
            return {
                models: Array.isArray(data.models) ? data.models : [],
                absent_model_ids: Array.isArray(data.absent_model_ids) ? data.absent_model_ids : [],
            };
        } catch (err) {
            console.warn('[ModelPickSource] refresh fetch failed:', err);
            return { models: [], absent_model_ids: [] };
        }
    }

    // The manifest KNOWN-model catalog endpoint (B5-ii-c) -- the INSTANT, keyless
    // GET used as the fallback wherever LIVE enumeration is unavailable (gemini
    // AI-Studio keys, Vertex keys that can't list, any provider a refresh returns
    // empty for). Deliberately NOT the ~30s countTokens verify endpoint -- that is
    // the wrong latency class for a composer control. Read from the add-flow's
    // fetchKnownModels shape (agent-add-flow-pick-lists.js), not imported.
    const KNOWN_MODELS_URL = '/api/engine-rebuild/agent-capabilities/known-models';

    async function fetchCatalogModels(provider) {
        if (!provider) return [];
        try {
            const resp = await fetch(KNOWN_MODELS_URL + '?provider=' + encodeURIComponent(provider));
            if (!resp.ok) return [];
            const data = await resp.json().catch(function () { return {}; });
            return Array.isArray(data.models) ? data.models : [];
        } catch (err) {
            return [];
        }
    }

    // Vertex routes by MODEL SHAPE (mirror agent-add-flow.js getAddFlowResolution):
    // a BARE gemini id detects GOOGLE (the generativelanguage host, which a
    // Vertex-class key is BLOCKED on -- 403 API_KEY_SERVICE_BLOCKED), so a Vertex
    // agent's catalog picks must carry the publishers/ prefix to stay Vertex-
    // routable. An id already carrying the prefix passes through untouched.
    function _toVertexForm(modelId) {
        return (modelId && !modelId.startsWith('publishers/'))
            ? 'publishers/google/models/' + modelId
            : modelId;
    }

    // Resolve the selectable model list for an agent, WITH provenance, as:
    //   1. LIVE    -- the refresh-capabilities `models` list when non-empty ('live');
    //   2. CATALOG -- else the keyless known-models GET, keyed by the agent's
    //                 provider ('catalog') -- this is what makes gemini/vertex (and
    //                 every provider with a catalog) show the switcher at all;
    //   3. CURRENT -- the agent's CURRENT model is ALWAYS present ('current' if it
    //                 was in neither list) so a switcher NEVER hides or drops the
    //                 active model (Sec-15: absence is a signal, never a silent swap).
    // A vertex agent's catalog picks resolve to the publishers/ form; its current
    // model keeps its stored form. Returns
    //   { models: [{model_id, display_name, provenance}], provenance }
    // where the top-level provenance names the LIST source ('live'|'catalog'|'current').
    async function resolveModels(agent) {
        agent = agent || {};
        const provider = agent.provider || '';
        const currentModel = agent.model || '';
        const isVertex = provider === 'vertex' || currentModel.startsWith('publishers/');

        let list;
        let listProvenance;
        const refresh = await _fetchRefresh(agent.id);
        const live = refresh.models;
        if (Array.isArray(live) && live.length) {
            // vertexroster: a Vertex agent's live list arrives as BARE ids (the
            // publisher catalogue), so it gets the same publishers/ form as the
            // catalog branch -- a bare pick would route to the blocked AI Studio
            // host. served_by (which saved key lists the row) passes through.
            list = live.reduce(function (acc, m) {
                if (!m || typeof m !== 'object' || typeof m.model_id !== 'string' || !m.model_id) return acc;
                const id = isVertex ? _toVertexForm(m.model_id) : m.model_id;
                const row = { model_id: id, display_name: m.display_name || m.model_id, provenance: 'live' };
                if (Array.isArray(m.served_by)) row.served_by = m.served_by;
                if (m.not_on_plan === true) {
                    row.not_on_plan = true;
                    if (typeof m.not_on_plan_reason === 'string' && m.not_on_plan_reason.trim()) {
                        row.not_on_plan_reason = m.not_on_plan_reason.trim();
                    }
                }
                acc.push(row);
                return acc;
            }, []);
            listProvenance = 'live';
        } else {
            const catalog = await fetchCatalogModels(isVertex ? 'vertex' : provider);
            list = (catalog || []).map(function (m) {
                const id = isVertex ? _toVertexForm(m.model_id) : m.model_id;
                return { model_id: id, display_name: m.display_name || id, provenance: 'catalog' };
            });
            listProvenance = list.length ? 'catalog' : 'current';
        }

        // The CURRENT model is always selectable -- prepend it if the resolved
        // list does not already carry it (kept in its stored form for vertex).
        if (currentModel && !list.some(function (m) { return m.model_id === currentModel; })) {
            list.unshift({ model_id: currentModel, display_name: currentModel, provenance: 'current' });
        }

        // Sec-15: the current model is POSSIBLY RETIRED when the live refresh flagged
        // it absent (rostered but missing from the fresh listing). Absence is a
        // SIGNAL, not proof -- WARN, never swap. No live listing => no absence => false.
        const possiblyRetired = !!currentModel
            && (refresh.absent_model_ids || []).indexOf(currentModel) !== -1;

        return { models: list, provenance: listProvenance, possiblyRetired: possiblyRetired };
    }

    // Visibility gate: a switcher is shown only when the provider exposes >1
    // selectable model (a single-model agent needs no switch).
    function warrantsSwitcher(models) {
        return Array.isArray(models) && models.length > 1;
    }

    // Toggle a Sec-15 "possibly retired" badge element (Tailwind hidden class) --
    // shared by the in-chat dropdown and the settings card so both signal identically.
    function toggleRetiredBadge(badgeEl, on) {
        if (badgeEl) badgeEl.classList.toggle('hidden', !on);
    }

    const NOT_ON_PLAN_LABEL = "Not on this key's plan";

    function _appendOneOption(parent, m, notOnPlan) {
        if (!m || !m.model_id) return;
        const opt = document.createElement('option');
        opt.value = m.model_id;                          // value = model_id
        const base = m.display_name || m.model_id;       // shown = display_name else id
        opt.textContent = notOnPlan ? (base + ' -- ' + NOT_ON_PLAN_LABEL) : base;
        if (notOnPlan) {
            opt.setAttribute('data-not-on-plan', '1');
            if (typeof m.not_on_plan_reason === 'string' && m.not_on_plan_reason.trim()) {
                opt.title = m.not_on_plan_reason.trim();
            }
        }
        parent.appendChild(opt);
    }

    // Provenance grouping labels -- visible but quiet (native <optgroup> only, no
    // new colors/tokens), consistent register with the add-flow verified grid
    // ("Verified available for your key" / "Not verified for this key").
    const PROVENANCE_GROUPS = [
        { key: 'live', label: 'Verified live for this key' },
        { key: 'catalog', label: 'Known models (not verified live)' },
        { key: 'current', label: 'Current model' },
    ];

    // Option builder: append one <option> per model (value = model_id, shown =
    // display_name else the id). When entries carry provenance, they are grouped
    // into native <optgroup>s distinguishing live-verified from catalog entries;
    // without provenance it appends a flat list. Rows marked `not_on_plan: true`
    // are grouped into a selectable "Not on this key's plan" <optgroup>.
    function appendModelOptions(sel, models) {
        if (!sel) return;
        const list = (models || []).filter(function (m) {
            return m && typeof m === 'object' && typeof m.model_id === 'string' && m.model_id;
        });
        const unmarked = list.filter(function (m) { return m.not_on_plan !== true; });
        const marked = list.filter(function (m) { return m.not_on_plan === true; });
        const grouped = list.some(function (m) { return m && m.provenance; });
        if (!grouped) {
            unmarked.forEach(function (m) { _appendOneOption(sel, m, false); });
        } else {
            PROVENANCE_GROUPS.forEach(function (g) {
                const members = unmarked.filter(function (m) {
                    return (m.provenance || 'catalog') === g.key;
                });
                if (!members.length) return;
                const grp = document.createElement('optgroup');
                grp.label = g.label;
                members.forEach(function (m) { _appendOneOption(grp, m, false); });
                sel.appendChild(grp);
            });
        }
        if (marked.length) {
            const grp = document.createElement('optgroup');
            grp.label = NOT_ON_PLAN_LABEL;
            grp.setAttribute('data-not-on-plan-group', '1');
            marked.forEach(function (m) { _appendOneOption(grp, m, true); });
            sel.appendChild(grp);
        }
    }

    window.ModelPickSource = {
        fetchCatalogModels: fetchCatalogModels,
        resolveModels: resolveModels,
        warrantsSwitcher: warrantsSwitcher,
        appendModelOptions: appendModelOptions,
        toggleRetiredBadge: toggleRetiredBadge,
    };
})();
