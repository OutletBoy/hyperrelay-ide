/*
 * argonglobal-b: an in-page fake of the roster routes for the Vertex project
 * browser walk (tests/test_argonglobal_b_browser.py). Same idea as
 * sf1c-fake-roster.js: evaluated into the real page served by the real
 * server, it wraps window.fetch so /api/agents*, the key list, share-key, the
 * save-time probe and the model lists answer from memory. No real key value
 * exists here (every key is "fake***000N"), no roster file is touched, and the
 * probe answers are RECORDED shapes of server/routes/agent_probe.py -- no
 * model or Google call is ever made.
 *
 * Recorded probe answers, by the project the page sends:
 *   ''              -> Gemini 4 Argon needs a project (vertex_project_needed)
 *   a number        -> 400, the server's "use your project ID" words
 *   'wrong-proj-1'  -> Google answers 403 for that project
 *   'studio-proj-1' -> the key answers AI Studio only
 *   anything else   -> reachable (recommended 'vertex')
 * A model with no location (gemini-3.8-flash) is reachable with or without.
 * A saved key id the list no longer has (dropKey) or a model with no key ->
 * 400 with agent_probe.py's plain words and reason. holdLive holds the
 * model-list answer until releaseLive(), as a slow Google does; holdProbe
 * holds the save-time check until releaseProbe(). probeAnswer (with
 * probeStatus) answers the check with a recorded body as set. noModels makes
 * both model lists answer empty (the typed fallback). Fix round 3: holdShare
 * holds the key change until releaseShare() (it lands as sent); holdKeyAdd
 * holds a typed key's save until releaseKeyAdd(); failUpdate makes the
 * update answer 500; failLive makes the live model list answer 500.
 */
(function () {
    if (window.__agbFake) return;
    var real = window.fetch.bind(window);
    var NUMBER_WORDS = 'Use your Google Cloud project ID (the name with letters, shown in the '
        + "console's project picker), not the project number.";
    var agents = [
        { id: 'claude-sonnet', name: 'Claude Sonnet', provider: 'anthropic', model: 'claude-sonnet-5',
          api_key: 'fake***0001', enabled: true, parameters: {} },
        { id: 'vertex-argon', name: 'Vertex Argon', provider: 'vertex',
          model: 'publishers/google/models/gemini-4-argon', api_key: 'fake***0002',
          vertex_project: 'old-proj-1', enabled: true, parameters: {} },
        { id: 'vertex-old', name: 'Vertex Old', provider: 'vertex',
          model: 'publishers/google/models/gemini-3.8-flash', api_key: 'fake***0003',
          enabled: true, parameters: {} }
    ];
    var saved = [
        { id: 'key-team', name: 'Vertex team', provider: 'vertex', preview: 'fake***0002' },
        { id: 'key-work', name: 'Vertex work', provider: 'vertex', preview: 'fake***0004' },
        { id: 'key-spare', name: 'Vertex spare', provider: 'vertex', preview: 'fake***0005' },
        { id: 'key-openai', name: 'OpenAI key', provider: 'openai', preview: 'fake***0006' }
    ];
    var MODELS = {
        anthropic: ['claude-opus-5-5', 'claude-sonnet-5'],
        openai: ['gpt-5.2', 'gpt-5.2-mini'],
        vertex: ['gemini-3.8-flash', 'gemini-4-argon']
    };
    var log = [];
    var fake = { agents: agents, log: log, offline: false, garbage: false, failShare: null,
        probeDelayMs: 0, holdLive: false, held: [], holdProbe: false, heldProbes: [],
        probeStatus: 200, holdShare: false, heldShares: [], holdKeyAdd: false, heldKeyAdds: [],
        failUpdate: false, failLive: false };
    function release(list) { list.splice(0).forEach(function (go) { go(); }); }
    fake.releaseShare = function () { fake.holdShare = false; release(fake.heldShares); };
    fake.releaseKeyAdd = function () { fake.holdKeyAdd = false; release(fake.heldKeyAdds); };
    /* Answered later when held: the work runs only once released, as a slow server's does. */
    function later(held, list, answer) {
        if (!held) return answer();
        return new Promise(function (r) { list.push(function () { r(answer()); }); });
    }
    fake.releaseProbe = function () {
        fake.holdProbe = false;
        fake.heldProbes.splice(0).forEach(function (go) { go(); });
    };
    /* A saved key deleted on another device. */
    fake.dropKey = function (id) {
        saved = saved.filter(function (s) { return s.id !== id; });
    };
    fake.releaseLive = function () {
        fake.holdLive = false;
        fake.held.splice(0).forEach(function (go) { go(); });
    };
    function json(body, status) {
        return Promise.resolve(new Response(JSON.stringify(body), {
            status: status || 200, headers: { 'Content-Type': 'application/json' }
        }));
    }
    function keyOf(id) { return saved.filter(function (s) { return s.id === id; })[0]; }
    function projectFor(preview) {
        var a = agents.filter(function (x) {
            return x.provider === 'vertex' && x.api_key === preview && x.vertex_project;
        })[0];
        return a ? a.vertex_project : '';
    }
    function keys() {   /* as server/api_key_store.py list_keys: never a key value */
        return saved.map(function (s) {
            var k = { id: s.id, name: s.name, provider: s.provider, saved: true, preview: s.preview,
                agent_ids: agents.filter(function (a) { return a.api_key === s.preview; })
                    .map(function (a) { return a.id; }) };
            var p = projectFor(s.preview);
            if (p) k.vertex_project = p;
            return k;
        });
    }
    function probe(body) {
        if (fake.probeAnswer) return json(fake.probeAnswer, fake.probeStatus);   // recorded, as set
        // as agent_probe.py: a saved key or model that is gone is said plainly
        if (body.api_key_id && !keyOf(body.api_key_id)) {
            return json({ ok: false, error: 'That saved key is gone -- choose another key.',
                reason: 'saved_key_gone' }, 400);
        }
        if (!body.api_key_id && body.from_agent_id) {
            var src = agents.filter(function (a) { return a.id === body.from_agent_id; })[0];
            if (!src || !src.api_key) {
                return json({ ok: false, reason: src ? 'saved_key_gone' : 'model_gone',
                    error: src ? 'This model has no saved key -- choose a key, then save again.'
                        : 'This model was removed -- close this and open the list again.' }, 400);
            }
        }
        var project = String(body.vertex_project || '').trim().toLowerCase();
        var bare = String(body.model || '').replace(/^publishers\/google\/models\//, '');
        if (!project && body.use_saved_project !== false) {
            var k = keyOf(body.api_key_id);
            project = k ? projectFor(k.preview) : '';
        }
        if (/^[0-9]+$/.test(project)) return json({ ok: false, error: NUMBER_WORDS }, 400);
        var vertexOk = { ai_studio_status: 403, vertex_status: 200, recommended: 'vertex',
            resolved_model: 'publishers/google/models/' + bare,
            resolved_base_url: 'https://aiplatform.googleapis.com/v1', error: null };
        if (bare !== 'gemini-4-argon') return json(vertexOk);
        if (!project) {
            return json({ ai_studio_status: 403, vertex_status: 0, recommended: 'none',
                resolved_model: null, resolved_base_url: null, vertex_project_needed: true,
                vertex_note: 'Gemini 4 Argon runs in Google\'s global region, which needs your Google Cloud '
                    + 'project -- add it in this agent\'s settings.',
                model_display: 'Gemini 4 Argon', vertex_location: 'global',
                error: 'needs a project' });
        }
        if (project === 'wrong-proj-1') {
            return json({ ai_studio_status: 403, vertex_status: 403, recommended: 'none',
                resolved_model: null, resolved_base_url: null, error: 'refused' });
        }
        if (project === 'studio-proj-1') {
            return json({ ai_studio_status: 200, vertex_status: 404, recommended: 'ai_studio',
                resolved_model: bare, resolved_base_url: 'https://generativelanguage.googleapis.com/v1beta',
                error: null });
        }
        return json(vertexOk);
    }
    function keyAdd(body) {
        var entry = { id: 'key-new-' + (saved.length + 1), name: body.name, provider: body.provider,
            preview: 'fake***00' + (saved.length + 10) };
        saved.push(entry);
        log.push({ action: 'key-add', key: { id: entry.id, name: entry.name, provider: entry.provider } });
        return json({ key: { id: entry.id, name: entry.name, provider: entry.provider } });
    }
    function share(body) {
        if (fake.failShare) return json({ ok: false, error: fake.failShare }, 400);
        var t = agents.filter(function (a) { return a.id === body.to_agent_id; })[0];
        var k = keyOf(body.key_id);
        var changed = t.api_key !== k.preview;
        t.api_key = k.preview;
        if (Object.prototype.hasOwnProperty.call(body, 'vertex_project')) t.vertex_project = body.vertex_project;
        else if (changed && t.vertex_project) t.vertex_project = '';
        return json({ ok: true, message: t.name + ' now uses the ' + k.name + ' key.', key_id: k.id });
    }
    window.fetch = function (url, opts) {
        var u = String(url);
        var body = opts && opts.body ? JSON.parse(opts.body) : null;
        if (u.indexOf('/api/agents/probe-key') === 0) {
            log.push({ action: 'probe', body: body });
            if (fake.offline) return Promise.reject(new TypeError('Failed to fetch'));
            if (fake.garbage) return Promise.resolve(new Response('<html>proxy error</html>', { status: 502 }));
            if (fake.holdProbe) {   // a slow check, answered when releaseProbe() is called
                return new Promise(function (r) { fake.heldProbes.push(function () { r(probe(body)); }); });
            }
            if (fake.probeDelayMs) {
                return new Promise(function (r) { setTimeout(r, fake.probeDelayMs); })
                    .then(function () { return probe(body); });
            }
            return probe(body);
        }
        if (u.indexOf('/api/agents/keys/add') === 0) {
            return later(fake.holdKeyAdd, fake.heldKeyAdds, function () { return keyAdd(body); });
        }
        if (u.indexOf('/api/agents/keys') === 0) return json({ keys: keys() });
        if (u.indexOf('/api/agents/share-key') === 0) {
            log.push({ action: 'share', body: body });
            return later(fake.holdShare, fake.heldShares, function () { return share(body); });
        }
        if (u.indexOf('/api/agents/manage') === 0) {
            log.push(body);
            if (body.action === 'add') {
                var a = Object.assign({}, body.agent);
                if (a.api_key_id) { a.api_key = (keyOf(a.api_key_id) || {}).preview || ''; delete a.api_key_id; }
                agents.push(a);
                return json({ status: 'success', agent_id: a.id });
            }
            for (var i = 0; i < agents.length; i++) {
                if (agents[i].id !== body.agent_id) continue;
                if (body.action === 'update') {
                    if (fake.failUpdate) return json({ error: 'disk full' }, 500);
                    Object.assign(agents[i], JSON.parse(JSON.stringify(body.agent)));
                    return json({ status: 'success' });
                }
            }
            return json({ error: 'unknown agent' }, 404);
        }
        if (u.indexOf('/api/agents') === 0 && (!opts || !opts.method || opts.method === 'GET')) {
            return json({ agents: agents.map(function (a) { return Object.assign({}, a); }) });
        }
        if (u.indexOf('/api/engine-rebuild/agent-capabilities/known-models') === 0) {
            var p = (/[?&]provider=([^&]*)/.exec(u) || [])[1] || '';
            if (fake.noModels) return json({ models: [] });   // nothing known: the typed fallback
            return json({ models: (MODELS[p] || []).map(function (id) { return { model_id: id }; }) });
        }
        if (u.indexOf('/api/engine-rebuild/agent-capabilities/live-models') === 0) {
            log.push({ action: 'live', body: body });
            if (fake.failLive) return json({ error: 'Google did not answer' }, 500);
            var good = body && body.provider === 'vertex' && body.api_key_id && body.vertex_project
                && !/^[0-9]+$/.test(body.vertex_project);
            var live = good && !fake.noModels ? [{ model_id: 'gemini-4-argon', display_name: 'Gemini 4 Argon',
                sources: ['from Vertex, global'] }] : [];
            var answer = { models: live, sources: live.length ? [{ ok: true, label: 'from Vertex, global' }] : [] };
            // holdLive: the answer waits until releaseLive(), as a slow Google does
            if (fake.holdLive) {
                return new Promise(function (r) { fake.held.push(function () { r(json(answer)); }); });
            }
            return json(answer);
        }
        return real(url, opts);
    };
    /* Toasts auto-dismiss: record every one as it appears (browser-driving
     * craft: transient UI is captured by an observer, not a lucky read). */
    fake.toasts = [];
    new MutationObserver(function () {
        var t = document.querySelector('#settings-undo-toast .hr-settings-undo-text');
        if (t && fake.toasts[fake.toasts.length - 1] !== t.textContent) fake.toasts.push(t.textContent);
    }).observe(document.documentElement, { childList: true, subtree: true });
    window.__agbFake = fake;
})();
