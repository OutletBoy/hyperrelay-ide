/*
 * chat-model-choice.js -- Single client store for per-chat model and effort
 * choices (modeldefaults part b + b2, B2 + E1).
 *
 * Plan: docs/PLANS/ide-product/2026-11-22-modeldefaults-settings-hold-each-seats-defaults-the-chat-overrides.md
 *
 * Keeps window._chatActiveModels[chat][agentId] and
 * window._chatActiveEfforts[chat][agentId] in memory backed by
 * GET/POST /api/chat-model-choice on the server. Migrates the old browser-only
 * localStorage key 'hyperrelay_chat_active_models' once per chat. Tracks each
 * seat's resolved offered effort levels so the send path only emits an
 * effort_level that the resolved model genuinely offers (never while loading,
 * failed, or on Claude Code seats).
 *
 * Classic script; loads after model-pick-source.js and before agent-roster.js,
 * chat-model-menu.js, chat-effort-menu.js, and app.js in index.html.
 */
(function () {
    'use strict';

    var ROUTE = '/api/chat-model-choice';
    var LEGACY_KEY = 'hyperrelay_chat_active_models';
    var WRITE_FAIL_TEXT = "Could not save this chat's model choice; it holds in this window only.";

    window._chatActiveModels = window._chatActiveModels || {};
    window._chatActiveEfforts = window._chatActiveEfforts || {};

    var inFlightLoads = {};     // chat -> Promise
    var pendingWrites = {};     // chat -> { agentId: { model?: string, effort?: string } }
    var postQueues = {};        // chat -> Promise chain (keeps writes ordered)
    var writeGen = {};          // chat|agentId -> monotonic counter
    var capStates = {};         // agentId -> { model, status: 'loading'|'ready'|'failed', levels: string[] }
    var warnedWriteFail = false;
    var writeFailNotices = 0;
    var migrationPromise = null;

    function currentChatName() {
        return window.currentChat || 'default.json';
    }

    function emit(name, detail) {
        if (typeof document === 'undefined' || typeof CustomEvent !== 'function') return;
        try {
            document.dispatchEvent(new CustomEvent(name, { detail: detail || {} }));
        } catch (_) { }
    }

    function reflectUi() {
        if (typeof window._reflectChatModelForActiveAgent === 'function') {
            try { window._reflectChatModelForActiveAgent(); } catch (_) { }
        }
    }

    function cleanEffort(val) {
        return (typeof val === 'string') ? val.trim().toLowerCase() : '';
    }

    function applyServerChoices(chat, serverChoices) {
        var mMap = window._chatActiveModels || (window._chatActiveModels = {});
        var eMap = window._chatActiveEfforts || (window._chatActiveEfforts = {});
        var nextModels = {};
        var nextEfforts = {};

        if (serverChoices && typeof serverChoices === 'object') {
            Object.keys(serverChoices).forEach(function (aid) {
                var entry = serverChoices[aid];
                if (entry && typeof entry === 'object') {
                    if (typeof entry.model === 'string' && entry.model.trim()) {
                        nextModels[aid] = entry.model.trim();
                    }
                    var eff = cleanEffort(entry.effort);
                    if (eff) nextEfforts[aid] = eff;
                } else if (typeof entry === 'string' && entry.trim()) {
                    nextModels[aid] = entry.trim();
                }
            });
        }

        // Keep any unsaved local pending writes for this window intact until retried.
        var pending = pendingWrites[chat];
        if (pending) {
            Object.keys(pending).forEach(function (aid) {
                var p = pending[aid];
                if (!p) return;
                if ('model' in p) {
                    if (p.model) nextModels[aid] = p.model;
                    else delete nextModels[aid];
                }
                if ('effort' in p) {
                    if (p.effort) nextEfforts[aid] = p.effort;
                    else delete nextEfforts[aid];
                }
            });
        }

        if (Object.keys(nextModels).length > 0) mMap[chat] = nextModels;
        else delete mMap[chat];

        if (Object.keys(nextEfforts).length > 0) eMap[chat] = nextEfforts;
        else delete eMap[chat];

        return { models: nextModels, efforts: nextEfforts };
    }

    function recordWriteFailure(chat, agentId, patch) {
        if (!pendingWrites[chat]) pendingWrites[chat] = {};
        pendingWrites[chat][agentId] = Object.assign({}, pendingWrites[chat][agentId] || {}, patch);
        if (!warnedWriteFail) {
            warnedWriteFail = true;
            writeFailNotices += 1;
            emit('hyperrelay:chat-model-choice-notice', {
                kind: 'warn',
                text: WRITE_FAIL_TEXT
            });
        }
    }

    function clearPending(chat, agentId) {
        if (pendingWrites[chat]) {
            delete pendingWrites[chat][agentId];
            if (Object.keys(pendingWrites[chat]).length === 0) {
                delete pendingWrites[chat];
            }
        }
        if (Object.keys(pendingWrites).length === 0) {
            warnedWriteFail = false;
        }
    }

    function postPatch(chat, agentId, patch) {
        var key = chat + '|' + agentId;
        var myGen = (writeGen[key] = (writeGen[key] || 0) + 1);
        var body = Object.assign({ chat: chat, agent_id: agentId }, patch);
        var prev = postQueues[chat] || Promise.resolve();
        var next = prev.catch(function () { }).then(function () {
            return fetch(ROUTE, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(body)
            });
        }).then(function (res) {
            if (!res || !res.ok) throw new Error('HTTP ' + (res ? res.status : 'network'));
            return res.json();
        }).then(function (data) {
            clearPending(chat, agentId);
            if (myGen === writeGen[key] && data && data.choices) {
                applyServerChoices(chat, data.choices);
            }
            return true;
        }).catch(function () {
            recordWriteFailure(chat, agentId, patch);
            return false;
        });
        postQueues[chat] = next;
        return next;
    }

    /* aimakeup b2: the make-up panel's write (makeup, seat_override, seat_makeup), in
     * this chat's own queue so it never races a model or effort write. It answers
     * {ok, error} and is never retried behind the person: the panel shows a failure
     * where the change was made and keeps the old value. */
    function postMakeup(chat, agentId, patch) {
        var body = Object.assign({ chat: chat, agent_id: agentId }, patch);
        var prev = postQueues[chat] || Promise.resolve();
        var next = prev.catch(function () { }).then(function () {
            return fetch(ROUTE, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(body)
            });
        }).then(function (res) {
            return res.json().catch(function () { return {}; }).then(function (data) {
                if (!res.ok) return { ok: false, error: (data && data.error) || '' };
                return { ok: true, error: '', choices: (data && data.choices) || {} };
            });
        }).catch(function () {
            return { ok: false, error: '' };
        });
        postQueues[chat] = next;
        return next;
    }

    function flushPendingExcept(skipChat, skipAgentId) {
        Object.keys(pendingWrites).forEach(function (c) {
            var entries = pendingWrites[c] || {};
            Object.keys(entries).forEach(function (aid) {
                if (c === skipChat && aid === skipAgentId) return;
                postPatch(c, aid, entries[aid]);
            });
        });
    }

    function setChoice(chat, agentId, modelId, opts) {
        if (!chat || !agentId) return Promise.resolve(false);
        var o = opts || {};
        var cleanModel = (typeof modelId === 'string') ? modelId.trim() : '';
        var map = window._chatActiveModels || (window._chatActiveModels = {});
        if (!map[chat]) map[chat] = {};
        if (cleanModel) map[chat][agentId] = cleanModel;
        else {
            delete map[chat][agentId];
            if (Object.keys(map[chat]).length === 0) delete map[chat];
        }
        emit('hyperrelay:chat-model-choice-changed', {
            chat: chat,
            agentId: agentId,
            modelId: cleanModel
        });
        if (o.localOnly) return Promise.resolve(true);
        flushPendingExcept(chat, agentId);
        return postPatch(chat, agentId, { model: cleanModel });
    }

    function getChoice(chat, agentId) {
        if (!chat || !agentId) return undefined;
        var map = window._chatActiveModels || {};
        return map[chat] ? map[chat][agentId] : undefined;
    }

    function setEffort(chat, agentId, level, opts) {
        if (!chat || !agentId) return Promise.resolve(false);
        var o = opts || {};
        var clean = cleanEffort(level);
        var map = window._chatActiveEfforts || (window._chatActiveEfforts = {});
        if (!map[chat]) map[chat] = {};
        if (clean) map[chat][agentId] = clean;
        else {
            delete map[chat][agentId];
            if (Object.keys(map[chat]).length === 0) delete map[chat];
        }
        emit('hyperrelay:chat-model-choice-changed', {
            chat: chat,
            agentId: agentId,
            effort: clean
        });
        if (o.localOnly) return Promise.resolve(true);
        flushPendingExcept(chat, agentId);
        return postPatch(chat, agentId, { effort: clean });
    }

    function getEffort(chat, agentId) {
        if (!chat || !agentId) return undefined;
        var map = window._chatActiveEfforts || {};
        return map[chat] ? map[chat][agentId] : undefined;
    }

    function clearOverrides(chat, agentId, opts) {
        if (!chat || !agentId) return Promise.resolve(false);
        var o = opts || {};
        var mMap = window._chatActiveModels || (window._chatActiveModels = {});
        if (mMap[chat]) {
            delete mMap[chat][agentId];
            if (Object.keys(mMap[chat]).length === 0) delete mMap[chat];
        }
        var eMap = window._chatActiveEfforts || (window._chatActiveEfforts = {});
        if (eMap[chat]) {
            delete eMap[chat][agentId];
            if (Object.keys(eMap[chat]).length === 0) delete eMap[chat];
        }
        emit('hyperrelay:chat-model-choice-changed', {
            chat: chat,
            agentId: agentId,
            modelId: '',
            effort: ''
        });
        if (o.localOnly) return Promise.resolve(true);
        flushPendingExcept(chat, agentId);
        return postPatch(chat, agentId, { model: '', effort: '' });
    }

    function setCapabilityState(agentId, modelId, status, levels) {
        if (!agentId) return;
        capStates[agentId] = {
            model: String(modelId || ''),
            status: status || 'ready',
            levels: Array.isArray(levels) ? levels.slice() : []
        };
    }

    function getCapabilityState(agentId) {
        return agentId ? (capStates[agentId] || null) : null;
    }

    function _agentProvider(agentId) {
        var list = Array.isArray(window._cachedAgents) ? window._cachedAgents : [];
        for (var i = 0; i < list.length; i++) {
            if (list[i] && list[i].id === agentId) return String(list[i].provider || '');
        }
        return '';
    }

    function resolveSendEffort(chat, agentId) {
        if (!chat || !agentId) return undefined;
        if (_agentProvider(agentId) === 'claude_code') return undefined;
        var eff = getEffort(chat, agentId);
        if (!eff) return undefined;
        var st = capStates[agentId];
        if (st) {
            if (st.status === 'loading' || st.status === 'failed') return undefined;
            if (!Array.isArray(st.levels) || st.levels.indexOf(eff) === -1) return undefined;
        }
        return eff;
    }

    function loadChat(chat) {
        var target = chat || currentChatName();
        if (!target) return Promise.resolve({});
        if (inFlightLoads[target]) return inFlightLoads[target];

        var wait = migrationPromise || Promise.resolve();
        var req = wait.then(function () {
            return fetch(ROUTE + '?chat=' + encodeURIComponent(target));
        }).then(function (res) {
            if (!res || !res.ok) throw new Error('HTTP ' + (res ? res.status : 'network'));
            return res.json();
        }).then(function (data) {
            var applied = applyServerChoices(target, data && data.choices ? data.choices : {});
            reflectUi();
            emit('hyperrelay:chat-model-choice-loaded', {
                chat: target,
                choices: applied.models,
                efforts: applied.efforts
            });
            return applied.models;
        }).catch(function (err) {
            console.warn('[ChatModelChoice] failed to load chat choices:', err);
            return (window._chatActiveModels && window._chatActiveModels[target]) || {};
        }).then(function (result) {
            delete inFlightLoads[target];
            return result;
        });

        inFlightLoads[target] = req;
        return req;
    }

    function migrateOldMap() {
        if (migrationPromise) return migrationPromise;
        migrationPromise = (async function () {
            var raw = null;
            try { raw = localStorage.getItem(LEGACY_KEY); } catch (_) { return; }
            if (!raw) return;

            var parsed = null;
            try { parsed = JSON.parse(raw); } catch (_) {
                try { localStorage.removeItem(LEGACY_KEY); } catch (_e) { }
                return;
            }
            if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
                try { localStorage.removeItem(LEGACY_KEY); } catch (_e) { }
                return;
            }

            var chatNames = Object.keys(parsed);
            var tasks = [];
            for (var i = 0; i < chatNames.length; i++) {
                var cname = chatNames[i];
                var sub = parsed[cname];
                if (!sub || typeof sub !== 'object' || Array.isArray(sub)) continue;
                var cleanSub = {};
                var aids = Object.keys(sub);
                for (var j = 0; j < aids.length; j++) {
                    var aid = aids[j];
                    var mv = sub[aid];
                    if (typeof mv === 'string' && mv.trim()) cleanSub[aid] = mv.trim();
                }
                if (Object.keys(cleanSub).length > 0) {
                    tasks.push({ chat: cname, choices: cleanSub });
                }
            }

            if (tasks.length === 0) {
                try { localStorage.removeItem(LEGACY_KEY); } catch (_e) { }
                return;
            }

            var allOk = true;
            for (var k = 0; k < tasks.length; k++) {
                var item = tasks[k];
                try {
                    var res = await fetch(ROUTE, {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({
                            chat: item.chat,
                            choices: item.choices,
                            if_missing: true
                        })
                    });
                    if (!res || !res.ok) { allOk = false; continue; }
                    var data = await res.json().catch(function () { return null; });
                    if (data && data.status === 'ok' && data.choices) {
                        applyServerChoices(item.chat, data.choices);
                    }
                } catch (_) {
                    allOk = false;
                }
            }

            if (allOk) {
                try { localStorage.removeItem(LEGACY_KEY); } catch (_e) { }
            }
        })();
        return migrationPromise;
    }

    function loadChatActiveModels() {
        loadChat(currentChatName());
        return window._chatActiveModels;
    }

    function saveChatActiveModels() { }

    var api = {
        getChoice: getChoice,
        setChoice: setChoice,
        getEffort: getEffort,
        setEffort: setEffort,
        clearOverrides: clearOverrides,
        setCapabilityState: setCapabilityState,
        getCapabilityState: getCapabilityState,
        resolveSendEffort: resolveSendEffort,
        loadChat: loadChat,
        postMakeup: postMakeup,
        migrateOldMap: migrateOldMap,
        writeFailNoticeCount: function () { return writeFailNotices; },
        WRITE_FAIL_TEXT: WRITE_FAIL_TEXT
    };

    window.ChatModelChoice = api;
    window.setChatActiveModel = setChoice;
    window.getChatActiveModel = getChoice;
    window.setChatActiveEffort = setEffort;
    window.getChatActiveEffort = getEffort;
    window.loadChatActiveModels = loadChatActiveModels;
    window.saveChatActiveModels = saveChatActiveModels;

    if (typeof document !== 'undefined') {
        document.addEventListener('hyperrelay:chat-changed', function (ev) {
            var chat = (ev && ev.detail && ev.detail.chat) || currentChatName();
            loadChat(chat);
        });
    }
    if (typeof window !== 'undefined') {
        window.addEventListener('focus', function () {
            loadChat(currentChatName());
        });
    }

    migrateOldMap().then(function () {
        return loadChat(currentChatName());
    });
})();
