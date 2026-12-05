/**
 * aimakeup b2 -- the make-up panel's model: the limits, the words b1 and the design
 * fixed, the count in characters (code points, as the server counts), the reading
 * of a prompt layer into what the panel shows and back, the scope's base and diff,
 * the import's checks, and the fetch helpers. No DOM here.
 *
 * Plan: docs/PLANS/ide-chat-experience/2026-11-27-aimakeup-build-your-ai-from-five-layers.md
 * Guide: docs/Master-Project-Guide/rebuild/frontend/makeup-panel.md
 * Server truth: server/engine_rebuild/makeup/model.py (the layer dicts), resolve.py
 * (the read order and effective view), routes/makeup.py and routes/makeup_prompts.py.
 */
(function () {
    'use strict';

    var DOC_MAX = 20000;       // store.py MAX_DOC_CHARS
    var PROMPT_MAX = 50000;    // model.py MAX_PROMPT_CHARS
    var PERS_MAX = 20000;      // store.py MAX_PERSONALITY_TEXT_CHARS
    var IMPORT_MAX_BYTES = PROMPT_MAX * 4;   // UTF-8 is at most 4 bytes a character
    var LAYERS = ['prompt', 'soul', 'dreams', 'personality', 'role'];

    /* Stock: [id, label, line]. 'off' is the panel's own reading (mode replace, off). The
     * five ids are model.py's PROMPT_PRESET_NAMES, in order: the parity test
     * tests/test_makeup_b2_panel.py::test_b2f_preset_parity reads both. */
    var PRESETS = [
        ['off', 'Off', 'None of HyperRelay\'s. Your own prompt runs alone, or the AI gets only the layers below'],
        ['classic', 'Classic', 'The prompt HyperRelay uses today, word for word'],
        ['default', 'Default', 'The new house prompt: every rule at full length'],
        ['safe', 'Default safe mode', 'For a careful start: Default, plus four rules that hold work back until you say yes'],
        ['pro', 'Pro', 'For a hands-off expert: acts more, asks less, reports at the end. Every safety line stays'],
        ['minimum', 'Minimum', 'Only the tools, the IDE and the loop: the safety rules stay, no style or extras']
    ];
    var ALONE_WARN = 'Your prompt replaces HyperRelay\'s. The AI loses HyperRelay\'s instructions on how to use its '
        + 'tools and work safely; the safety checks on what it may do stay on.';
    var OFF_BARE = 'Off, with no prompt of your own: the AI gets no instructions from HyperRelay or from you, only '
        + 'your project rules, its memory and the layers switched on below. The safety checks on what it '
        + 'may do stay on.';
    /* b1's sentence (makeup/prompts.py PROMPT_GONE); the server's own words are shown
     * when it sends them (effective.prompt_missing), this copy only when it has not. */
    var PROMPT_GONE = 'The prompt this make-up picked has been removed, so none of yours is used. '
        + 'Pick another or add one.';

    function presetLabel(id) {
        for (var i = 0; i < PRESETS.length; i++) { if (PRESETS[i][0] === id) return PRESETS[i][1]; }
        return 'Classic';
    }
    function knownPreset(id) {
        return typeof id === 'string' && id !== 'off' && PRESETS.some(function (p) { return p[0] === id; });
    }

    /* Characters as the server counts them: code points, never UTF-16 units. */
    function count(text) {
        var n = 0;
        // eslint-disable-next-line no-unused-vars
        for (var _ of String(text || '')) n++;
        return n;
    }
    function num(n) { return Number(n).toLocaleString('en-US'); }
    function size(bytes) {
        if (bytes < 1024) return bytes + ' bytes';
        if (bytes < 1048576) return Math.round(bytes / 1024) + ' KB';
        return (Math.round(bytes / 104857.6) / 10) + ' MB';
    }
    function countWords(n, max) {
        if (n > max) {
            return num(n) + ' of ' + num(max) + ' characters: over the limit by ' + num(n - max)
                + ', so it cannot be saved yet';
        }
        return n === max ? num(n) + ' of ' + num(max) + ' characters: at the limit, so it takes no more'
            : num(n) + ' of ' + num(max) + ' characters';
    }

    /* ---- the prompt layer, read into the panel's words and written back */
    function fullPrompt(p) {
        var x = p && typeof p === 'object' ? p : {};
        return {
            mode: x.mode === 'add' || x.mode === 'replace' ? x.mode : 'ours',
            text: typeof x.text === 'string' ? x.text : '',
            source_name: typeof x.source_name === 'string' ? x.source_name : '',
            // the stored pick as it is: "" is "no pick" (the server's default applies) and
            // a name this page does not know is kept, so a save carries both through
            preset: typeof x.preset === 'string' ? x.preset : '',
            off: x.off === true,
            prompt_id: typeof x.prompt_id === 'string' ? x.prompt_id : ''
        };
    }

    /* The preset a stored pick reads as: a known name, else Classic. */
    function shownPreset(raw) { return knownPreset(raw) ? raw : 'classic'; }

    /* {stock: preset id or 'off', yours: prompt id or '', how: 'under'|'alone',
     *  legacy: inline words kept from the old knob (no library entry) or '',
     *  raw: the stored preset as it is ("" for no pick)} */
    function readPrompt(layer) {
        var p = fullPrompt(layer);
        var out;
        if (p.mode === 'replace') {
            if (p.prompt_id) out = { stock: 'off', yours: p.prompt_id, how: 'alone', legacy: '' };
            else if (p.text.trim()) out = { stock: 'off', yours: '', how: 'alone', legacy: p.text };
            else out = { stock: 'off', yours: '', how: 'under', legacy: '' };
        } else if (p.mode === 'add') {
            out = { stock: shownPreset(p.preset), yours: p.prompt_id, how: 'under', legacy: p.prompt_id ? '' : p.text };
        } else {
            out = { stock: shownPreset(p.preset), yours: '', how: 'under', legacy: '' };
        }
        out.raw = p.preset;
        return out;
    }

    /* r.picked: the person picked the preset in this change; otherwise the stored pick
     * (r.raw, "" included) is carried through when it still reads as the same preset. */
    function writePrompt(r) {
        var stock = r.stock === 'off' ? 'off' : shownPreset(r.stock);
        var keep = !r.picked && typeof r.raw === 'string' && (stock === 'off' || shownPreset(r.raw) === stock);
        var out = { mode: 'ours', text: '', source_name: '', preset: keep ? r.raw : (stock === 'off' ? 'classic' : stock),
            off: false, prompt_id: '' };
        if (r.yours && r.how === 'alone') {
            out.mode = 'replace';
            out.prompt_id = r.yours;
        } else if (r.yours) {
            out.mode = 'add';
            out.prompt_id = r.yours;
        } else if (r.legacy && r.how === 'alone') {
            out.mode = 'replace';
            out.text = r.legacy;
        } else if (r.legacy) {
            out.mode = 'add';
            out.text = r.legacy;
        } else if (stock === 'off') {
            out.mode = 'replace';
            out.off = true;
        }
        return out;
    }

    /* A layer dict in one canonical shape, for comparing scopes. */
    function canon(key, layer) {
        var x = layer && typeof layer === 'object' ? layer : {};
        if (key === 'prompt') return fullPrompt(x);
        if (key === 'personality') return { on: x.on === true, id: typeof x.id === 'string' ? x.id : '' };
        if (key === 'role') return { on: x.on !== false };
        return { on: x.on === true };
    }
    function same(key, a, b) { return JSON.stringify(canon(key, a)) === JSON.stringify(canon(key, b)); }

    /* What a scope shows: the profile, the seat on top when its override is on, the
     * chat on top of that (resolve.py's read order). */
    function editing(view, scope) {
        var out = {};
        var profile = (view && view.profile) || {};
        var seat = (view && view.seat) || { on: false, makeup: {} };
        LAYERS.forEach(function (k) { out[k] = canon(k, profile[k]); });
        if (scope === 'profile') return out;
        if (scope === 'seat' || seat.on) {
            Object.keys(seat.makeup || {}).forEach(function (k) { if (out[k]) out[k] = canon(k, seat.makeup[k]); });
        }
        if (scope === 'seat') return out;
        var chat = (view && view.chat) || {};
        Object.keys(chat).forEach(function (k) { if (out[k]) out[k] = canon(k, chat[k]); });
        return out;
    }
    /* What a chat or seat change is measured against: for the chat, the profile with
     * the seat's own on top when on; for the seat, the profile. */
    function baseOf(view, scope) {
        if (scope !== 'chat') return editing(view, 'profile');
        return editing({ profile: (view && view.profile) || {}, seat: view && view.seat, chat: {} }, 'chat');
    }
    /* The own partial after one layer changes: only the layers that differ from the base. */
    function ownAfter(own, base, key, layer) {
        var next = {};
        Object.keys(own || {}).forEach(function (k) { next[k] = own[k]; });
        next[key] = canon(key, layer);
        Object.keys(next).forEach(function (k) { if (base[k] && same(k, next[k], base[k])) delete next[k]; });
        return next;
    }

    /* The profile's make-up after one change: the layers the profile set or that are
     * not the default, plus the changed one -- so a profile never "picks" a layer by
     * a save that touched another. Without a key: the profile as it is (the Undo). */
    var DEFAULTS = { prompt: fullPrompt({}), soul: { on: false }, dreams: { on: false },
        personality: { on: false, id: '' }, role: { on: true } };
    function profileAfter(view, key, layer) {
        var prof = editing(view, 'profile');
        var stored = (view && view.profile) || {};
        var from = (view && view.from) || {};
        var out = {};
        LAYERS.forEach(function (k) {
            // a layer this save did not touch goes back as it is stored (its "" preset too)
            if (from[k] === 'profile' || !same(k, prof[k], DEFAULTS[k])) out[k] = stored[k] !== undefined ? stored[k] : prof[k];
        });
        if (key) out[key] = canon(key, layer);
        return out;
    }

    /* The layers on: the prompt unless it is Off with nothing of the person's, then
     * soul, dreams, personality, role and the diary. */
    function onCount(m, diaryOn) {
        var r = readPrompt(m.prompt);
        var prompt = !(r.stock === 'off' && !r.yours && !r.legacy);
        return [prompt, m.soul.on, m.dreams.on, m.personality.on, m.role.on, !!diaryOn]
            .filter(Boolean).length;
    }

    /* ---- the import: checked in the page BEFORE the file is read */
    function isTextName(name) { return /\.(md|markdown|txt)$/i.test(String(name || '')); }
    function notText(name) { return name + ' is not a text file, so nothing was saved. Pick a .md or .txt file.'; }
    /* A type the browser names that is not text (a PDF renamed .md): refused before the read. */
    function isTextType(type) {
        return !type || /^text\//i.test(type) || /^application\/(octet-stream|x-markdown|markdown)$/i.test(type);
    }
    function importFileRefusal(file) {
        var name = file && file.name ? file.name : 'That file';
        if (!isTextName(name) || !isTextType(file && file.type)) return notText(name);
        if (file.size > IMPORT_MAX_BYTES) {
            return name + ' is ' + size(file.size) + ', far more than a prompt can hold, so nothing was saved. '
                + 'A prompt holds up to ' + num(PROMPT_MAX) + ' characters.';
        }
        return '';
    }
    /* UTF-16 (Notepad's "Unicode") read as UTF-8: its byte-order mark becomes two
     * replacement characters, and plain letters each carry a NUL beside them. */
    function looksUtf16(text) {
        if (/^\uFFFD\uFFFD/.test(text)) return true;
        var n = Math.min(text.length, 400);
        var nul = 0;
        for (var i = 0; i < n; i++) { if (text.charCodeAt(i) === 0) nul++; }
        return n >= 4 && nul * 5 >= n * 2;
    }
    /* The file's bytes as UTF-8, the way the server stores a prompt. Never Blob.text():
     * a browser may sniff a UTF-16 byte-order mark and decode it silently (Chrome does,
     * Firefox does not), so the refusal below would differ by browser. */
    function decodeImport(buf) { return new TextDecoder('utf-8').decode(new Uint8Array(buf)); }
    function importTextRefusal(name, text) {
        if (looksUtf16(text)) {
            return name + ' is saved as UTF-16 (Notepad calls it Unicode), so nothing was saved. '
                + 'Save it as UTF-8, then add it again.';
        }
        // binary bytes behind a text name and type: a NUL, or undecodable bytes, means not text
        if (/[\x00\uFFFD]/.test(text)) return notText(name);
        var n = count(text);
        if (n > PROMPT_MAX) {
            return name + ' has ' + num(n) + ' characters and a prompt holds up to ' + num(PROMPT_MAX)
                + ', so nothing was saved. Shorten it, then add it again.';
        }
        return '';
    }
    function baseName(name) { return String(name || '').replace(/\.[^.]+$/, '') || 'Imported prompt'; }

    /* ---- time words */
    function clock(iso) {
        var d = iso ? new Date(iso) : new Date();
        if (isNaN(d.getTime())) return String(iso || '');
        var pad = function (n) { return (n < 10 ? '0' : '') + n; };
        var today = new Date();
        var hm = pad(d.getHours()) + ':' + pad(d.getMinutes());
        if (d.toDateString() === today.toDateString()) return hm;
        return d.toLocaleDateString('en-US', { month: 'short', day: 'numeric' }) + ', ' + hm;
    }

    /* ---- fetch: {ok, status, data, error}; never throws */
    function call(url, method, body) {
        var opts = { method: method || 'GET', headers: { 'Content-Type': 'application/json' } };
        if (body !== undefined) opts.body = JSON.stringify(body);
        return fetch(url, opts).then(function (res) {
            return res.json().catch(function () { return {}; }).then(function (data) {
                var said = data && typeof data.error === 'string' ? data.error : '';
                return { ok: res.ok && !(data && data.ok === false), status: res.status, data: data || {}, error: said };
            });
        }, function () {
            return { ok: false, status: 0, data: {}, error: '' };
        });
    }
    function enc(s) { return encodeURIComponent(String(s || '')); }

    /* The profile's save: a fresh read of the profile, its parameters kept whole, the
     * make-up replaced (the server replaces parameters wholesale on update). */
    function saveProfileMakeup(agentId, makeup) {
        return call('/api/agents?include_disabled=true').then(function (r) {
            var list = (r.data && r.data.agents) || [];
            var fresh = null;
            for (var i = 0; i < list.length; i++) { if (list[i] && list[i].id === agentId) fresh = list[i]; }
            if (!r.ok || !fresh) {
                return { ok: false, error: r.ok ? 'This model is no longer in Your models.' : r.error };
            }
            var params = Object.assign({}, fresh.parameters || {}, { makeup: makeup });
            return call('/api/agents/manage', 'POST', { action: 'update', agent_id: agentId,
                agent: { parameters: params } }).then(function (w) {
                if (w.ok) syncCache(agentId, params);
                return { ok: w.ok, error: w.error, parameters: params };
            });
        });
    }
    /* The page's copy of the roster learns the new parameters, so the next model or
     * effort write (which merges from that copy) never writes the old make-up back. */
    function syncCache(agentId, params) {
        var list = Array.isArray(window._cachedAgents) ? window._cachedAgents : [];
        list.forEach(function (a) { if (a && a.id === agentId) a.parameters = Object.assign({}, params); });
    }

    window.MakeupModel = {
        DOC_MAX: DOC_MAX, PROMPT_MAX: PROMPT_MAX, PERS_MAX: PERS_MAX, IMPORT_MAX_BYTES: IMPORT_MAX_BYTES,
        LAYERS: LAYERS, PRESETS: PRESETS, ALONE_WARN: ALONE_WARN, OFF_BARE: OFF_BARE, PROMPT_GONE: PROMPT_GONE,
        presetLabel: presetLabel, knownPreset: knownPreset, shownPreset: shownPreset, count: count, num: num, size: size,
        countWords: countWords, fullPrompt: fullPrompt, readPrompt: readPrompt, writePrompt: writePrompt,
        canon: canon, same: same, editing: editing, baseOf: baseOf, ownAfter: ownAfter, profileAfter: profileAfter,
        onCount: onCount,
        isTextName: isTextName, importFileRefusal: importFileRefusal, importTextRefusal: importTextRefusal, decodeImport: decodeImport,
        baseName: baseName, clock: clock, call: call, enc: enc, saveProfileMakeup: saveProfileMakeup,
        syncCache: syncCache
    };
})();
