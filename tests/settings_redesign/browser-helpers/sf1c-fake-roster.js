/*
 * sf-1c: an in-page fake of the roster routes, for the browser test and the
 * contact sheet. Evaluated into the real page served by the real server; it
 * wraps window.fetch so /api/agents*, the model-list routes and the knob
 * preview answer from a small in-memory store. No real key value exists
 * here: every preview is the literal "fake***000N". No roster file on disk
 * is read or written. Idempotent: a second eval keeps the first store.
 */
(function () {
    if (window.__sf1cFake) return;
    var real = window.fetch.bind(window);
    var agents = [
        { id: 'claude-sonnet', name: 'Claude Sonnet', provider: 'anthropic', model: 'claude-sonnet-5', api_key: 'fake***0001', enabled: true, parameters: {} },
        { id: 'claude-opus', name: 'Claude Opus', provider: 'anthropic', model: 'claude-opus-5-5', api_key: 'fake***0001', enabled: true, parameters: {} },
        { id: 'gpt-main', name: 'GPT main', provider: 'openai', model: 'gpt-5.2', api_key: 'fake***0002', enabled: true, parameters: {} },
        { id: 'gemini-flash', name: 'Gemini Flash', provider: 'google', model: 'gemini-3-flash', api_key: 'fake***0003', enabled: true, parameters: {} },
        { id: 'gemini-pro', name: 'Gemini Pro', provider: 'google', model: 'gemini-3-pro', api_key: 'fake***0003', enabled: false, parameters: {} },
        { id: 'grok', name: 'Grok', provider: 'xai', model: 'grok-4', api_key: '', enabled: true, parameters: {} },
        { id: 'deepseek', name: 'DeepSeek chat', provider: 'deepseek', model: 'deepseek-chat', api_key: 'fake***0004', enabled: true, parameters: {}, last_error: 'The provider said the key was not accepted.' },
        { id: 'local-llama', name: 'Local Llama', provider: 'ollama', model: 'llama3.3', api_key: '', enabled: true, parameters: {} }
    ];
    var MODELS = {
        anthropic: ['claude-fable-5-1', 'claude-opus-5-5', 'claude-sonnet-5'],
        openai: ['gpt-5.2', 'gpt-5.2-mini', 'o5'],
        google: ['gemini-3-flash', 'gemini-3-pro'],
        xai: ['grok-4', 'grok-4-fast'],
        deepseek: ['deepseek-chat', 'deepseek-reasoner']
    };
    var log = [];
    /* settingslift S4's key list, as server/api_key_store.py shapes it: keys
     * saved by name first, then keys only a model holds, each with an id the
     * model's save names ({api_key_id}). The "secret" each stands for is a
     * preview string; a typed value is kept here in memory only, by id, so the
     * test can see it reached the key list and never the page. */
    var LABELS = { anthropic: 'Anthropic', openai: 'OpenAI', google: 'Google AI Studio',
        xai: 'xAI', deepseek: 'DeepSeek' };
    var saved = [];   /* {id, name, provider, preview, typed} */
    function json(body, status) {
        return Promise.resolve(new Response(JSON.stringify(body), {
            status: status || 200, headers: { 'Content-Type': 'application/json' }
        }));
    }
    function keyId(preview) { return 'key-' + preview.replace(/\W+/g, '-'); }
    function keys() {
        var byPreview = {};
        var out = [];
        saved.forEach(function (s) {
            var k = { id: s.id, name: s.name, provider: s.provider, key_preview: s.preview, saved: true,
                agent_ids: [], agent_names: [], agent_models: [] };
            byPreview[s.preview] = k;
            out.push(k);
        });
        agents.forEach(function (a) {
            if (!a.api_key) return;
            var k = byPreview[a.api_key];
            if (!k) {
                k = { id: keyId(a.api_key), name: '', key_preview: a.api_key, provider: a.provider, saved: false,
                    agent_ids: [], agent_names: [], agent_models: [] };
                byPreview[a.api_key] = k;
                out.push(k);
            }
            k.agent_ids.push(a.id); k.agent_names.push(a.name); k.agent_models.push(a.model);
        });
        var taken = {};
        out.forEach(function (k) { if (k.name) taken[k.name.toLowerCase()] = 1; });
        out.forEach(function (k) {   /* a key nobody named reads as "<Provider> key" */
            if (k.name) return;
            var base = (LABELS[k.provider] || k.provider) + ' key', name = base, n = 2;
            while (taken[name.toLowerCase()]) { name = base + ' ' + n; n += 1; }
            k.name = name;
            taken[name.toLowerCase()] = 1;
        });
        return out;
    }
    function previewOf(id) {
        var k = keys().filter(function (x) { return x.id === id; })[0];
        return k ? k.key_preview : '';
    }
    function param(url, name) {
        var m = new RegExp('[?&]' + name + '=([^&]*)').exec(url);
        return m ? decodeURIComponent(m[1]) : '';
    }
    window.fetch = function (url, opts) {
        var u = String(url);
        var body = opts && opts.body ? JSON.parse(opts.body) : null;
        if (u.indexOf('/api/agents/keys/add') === 0) {
            var preview = 'fake***' + ('000' + (agents.length + saved.length + 1)).slice(-4);
            var entry = { id: keyId(preview), name: body.name, provider: body.provider, preview: preview,
                typed: body.api_key };
            saved.push(entry);
            log.push({ action: 'key-add', key: { id: entry.id, name: entry.name, provider: entry.provider } });
            return json({ key: { id: entry.id, name: entry.name, provider: entry.provider } });
        }
        if (u.indexOf('/api/agents/keys') === 0) return json({ keys: keys() });
        if (u.indexOf('/api/agents/reorder') === 0) {
            // As server/agent_roster_order.py: one save, only the order
            // changes (each model's other settings are left alone).
            log.push({ action: 'reorder', order: body.order });
            if (window.__sf1cFake.failReorder) {
                return json({ ok: false, error: window.__sf1cFake.failReorder }, 500);
            }
            var byId = {};
            agents.forEach(function (a) { byId[a.id] = a; });
            var kept = body.order.filter(function (id) { return byId[id]; });
            agents.filter(function (a) { return kept.indexOf(a.id) < 0; })
                .forEach(function (a) { kept.push(a.id); });
            kept.forEach(function (id, n) {
                byId[id].parameters = Object.assign({}, byId[id].parameters || {}, { roster_order: n });
                agents[n] = byId[id];
            });
            window.__sf1cFake.seq += 1;
            return json({ status: 'success', order: kept, seq: window.__sf1cFake.seq });
        }
        if (u.indexOf('/api/agents/manage') === 0) {
            log.push(body);
            var i;
            if (body.action === 'add') {
                var a = Object.assign({}, body.agent);
                if (a.api_key_id) {
                    /* as server/routes/agents.py: the server copies the named key */
                    a.api_key = previewOf(a.api_key_id);
                    delete a.api_key_id;
                } else if (a.api_key_from_agent) {
                    var src = agents.filter(function (x) { return x.id === a.api_key_from_agent; })[0];
                    a.api_key = src ? src.api_key : '';
                    delete a.api_key_from_agent;
                } else if (a.api_key) {
                    a.api_key = 'fake***' + ('000' + (agents.length + 1)).slice(-4);
                }
                agents.push(a);
                return json({ status: 'success', agent_id: a.id });
            }
            for (i = 0; i < agents.length; i++) {
                if (agents[i].id !== body.agent_id) continue;
                if (body.action === 'delete') { agents.splice(i, 1); return json({ status: 'success' }); }
                if (body.action === 'update') {
                    // Parameters are REPLACED, as server/agent_manager.py
                    // update_agent does (settingslift S5: a merging fake hid
                    // the reorder wiping every other saved setting).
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
            var p = param(u, 'provider');
            return json({ models: (MODELS[p] || []).map(function (id) { return { model_id: id }; }), sources: [] });
        }
        if (u.indexOf('/api/engine-rebuild/agent-capabilities/live-models') === 0) {
            // live-models is POST-only (provider in the body) since 2026-09-23
            // (livemodelsget): it reaches saved keys and writes the cache, so
            // it is not a safe GET.
            var lp = body && body.provider;
            var live = lp === 'anthropic' ? [{ model_id: 'claude-fable-5-1', sources: ['saved key'] }] : [];
            return json({ models: live, sources: live.length ? [{ ok: true, label: 'Anthropic' }] : [] });
        }
        return real(url, opts);
    };
    window.__sf1cFake = { agents: agents, log: log, seq: 0, failReorder: null,
        typedKey: function (id) {
            var s = saved.filter(function (x) { return x.id === id; })[0];
            return s ? s.typed : null;
        } };
})();
