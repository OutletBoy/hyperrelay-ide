/**
 * aimakeup b2 -- the make-up panel's writes: one change, one toast with its Undo.
 * Each function takes the panel (P) first; makeup-panel.js binds them onto P, so the
 * parts call P.saveLayer(...), P.toast(...) and the rest as before.
 *
 * Writes: a chat's own -> POST /api/chat-model-choice {makeup}; a seat's own ->
 * {seat_override} / {seat_makeup} (never makeup); the profile -> /api/agents/manage
 * with the profile's parameters kept whole. The effective view is read, never saved.
 *
 * Every Undo resolves to {ok, error}: a failed one says so in the toast and re-reads
 * what the panel shows, so the panel never shows a value the server does not hold.
 * An Undo of soul or dreams re-reads first, and offers both versions when the AI
 * changed the words meanwhile, as Save does (never writes over its edit).
 *
 * Plan: docs/PLANS/ide-chat-experience/2026-11-27-aimakeup-build-your-ai-from-five-layers.md
 * ("Part b2 fix-1"). Guide: docs/Master-Project-Guide/rebuild/frontend/makeup-panel.md
 */
(function () {
    'use strict';
    var M = window.MakeupModel;
    var L = window.MakeupLayers;
    var h = L.h;
    var btn = L.btn;

    function after(promise, reread) {
        return promise.then(function (u) { return Promise.resolve(reread()).then(function () { return u; }); });
    }

    /* ---- the toast: one change, one line, its Undo */
    function toast(P, text, undo) {
        clearTimeout(P.toastTimer);
        var slot = P.slots.toast;
        slot.textContent = '';
        var kids = [h('span', { 'data-mkp-toast-text': '', text: text })];
        if (undo) {
            kids.push(btn('Undo', { class: 'mkp-btn mkp-ghost', 'data-mkp-undo': '', 'aria-label': 'Undo: ' + text }, function () {
                slot.textContent = '';
                Promise.resolve().then(undo).then(function (res) {
                    if (res && res.ok === false) return undoFailed(P, res.error);
                    P.render();
                }, function () { return undoFailed(P, ''); });
            }));
        }
        slot.appendChild(h('div', { class: 'mkp-toast', role: 'status', 'data-mkp-toast': '' }, kids));
        P.toastTimer = setTimeout(function () { slot.textContent = ''; }, undo ? 10000 : 6000);
    }
    function undoFailed(P, error) {
        return refreshShown(P).then(function () {
            toast(P, 'That could not be undone just now, so it stays as it is now. '
                + (error || 'Check the connection and try again.'));
        });
    }
    /* What the panel shows, read again from the server. */
    function refreshShown(P) {
        return Promise.all([P.reloadView(true), P.reloadPrompts(true), P.reloadLib(true),
            P.readDoc('soul', true), P.readDoc('dreams', true)]).then(function () {
            P.render();
            window.MakeupPanel.refreshChip();
        });
    }

    /* ---- the layers */
    function saveLayer(P, key, layer, words) {
        delete P.errors[key];
        var scope = P.scope;
        var write = writer(P, scope, key, layer);
        return write.run().then(function (r) {
            if (!r.ok) {
                return P.say(key, L.LABELS[key] + ' could not be saved, so it stays as it was. '
                    + (r.error || 'Check the connection and try again.'));
            }
            return P.reloadView().then(function () {
                toast(P, words + (scope === 'profile' ? ' Saved to ' + P.name + '\'s defaults.'
                    : ' In this ' + scope + ' only.'), function () {
                    return after(write.undo(), function () { return P.reloadView(); });
                });
                return true;
            });
        });
    }
    function writer(P, scope, key, layer) {
        var view = P.view || {};
        if (scope === 'profile') {
            var was = M.profileAfter(view);
            var next = M.profileAfter(view, key, layer);
            return { run: function () { return saveProfile(P, next); }, undo: function () { return saveProfile(P, was); } };
        }
        var own = scope === 'seat' ? ((view.seat && view.seat.makeup) || {}) : (view.chat || {});
        var after2 = M.ownAfter(own, M.baseOf(view, scope), key, layer);
        var field = scope === 'seat' ? 'seat_makeup' : 'makeup';
        return {
            run: function () { return postChat(P, field, after2); },
            undo: function () { return postChat(P, field, own); }
        };
    }
    function postChat(P, field, own) {
        var patch = {};
        patch[field] = own && Object.keys(own).length ? own : null;
        var cmc = window.ChatModelChoice;
        if (cmc && typeof cmc.postMakeup === 'function') return cmc.postMakeup(P.chat, P.agentId, patch);
        return M.call('/api/chat-model-choice', 'POST', Object.assign({ chat: P.chat, agent_id: P.agentId }, patch));
    }
    function saveProfile(P, makeup) {
        return M.saveProfileMakeup(P.agentId, makeup).then(function (r) {
            if (r.ok) {
                if (P.opts.agent) P.opts.agent.parameters = Object.assign({}, r.parameters);
                document.dispatchEvent(new CustomEvent('hyperrelay:roster-updated', { detail: { agentId: P.agentId,
                    source: P.door === 'settings' ? 'settings' : 'makeup-panel' } }));
            }
            return r;
        });
    }
    /* A second tap while the first one's save runs is ignored: one tap, one write. */
    function switchLayer(P, key) {
        if (P.busy[key]) return null;
        P.busy[key] = true;
        var done = function (v) { delete P.busy[key]; return v; };
        var run;
        if (key === 'diary') run = toggleDiary(P);
        else {
            var m = P.m();
            var on = m[key].on;
            run = saveLayer(P, key, Object.assign({}, m[key], { on: !on }), L.LABELS[key] + (on ? ' off.' : ' on.'));
        }
        return Promise.resolve(run).then(done, function (e) { done(); throw e; });
    }

    /* ---- soul and dreams */
    function docUrl(P, kind) { return '/api/makeup/' + M.enc(P.agentId) + '/doc/' + kind; }
    function writeDoc(P, kind, text, prev) {
        return M.call(docUrl(P, kind), 'POST', { text: text }).then(function (r) {
            if (!r.ok) return { ok: false, error: r.error };
            P.docs[kind] = Object.assign({}, P.docs[kind], { text: text, failed: false });
            return P.readDoc(kind, true).then(function () {
                toast(P, L.LABELS[kind] + ' saved. The words are the same in every chat on ' + P.name + '.', function () {
                    return undoDoc(P, kind, prev, text);
                });
                return { ok: true };
            });
        });
    }
    function undoDoc(P, kind, prev, saved) {
        return P.readDoc(kind).then(function (now) {
            if (!now.ok) return { ok: false, error: 'Its ' + kind + ' could not be read just now, so nothing was changed.' };
            if (now.text !== saved) return offerBoth(P, kind, prev, now);
            return M.call(docUrl(P, kind), 'POST', { text: prev }).then(function (w) {
                return P.readDoc(kind, true).then(function () { return w.ok ? { ok: true } : { ok: false, error: w.error }; });
            });
        });
    }
    /* The AI changed the words after the save: its version and the words before the
     * save are both shown in the editor, and the person picks, as Save does. */
    function offerBoth(P, kind, prev, now) {
        var key = 'doc:' + kind;
        P.docs[kind] = { text: now.text, ai_edit: now.ai_edit, failed: false };
        var d = P.draft(key, now.text, '');
        d.text = prev;
        d.base = now.text;
        P.touch(key);
        P.clash[key] = now.text;
        P.tab = 'who';
        P.open = kind;
        P.render();
        P.reveal('[data-mkp-layer="' + kind + '"] [data-mkp-clash]');
        toast(P, P.name + ' changed its ' + kind + ' after your save, so nothing was undone yet. Both versions are shown: pick which to keep.');
        return { ok: true };
    }
    function undoAi(P, kind) {
        return M.call(docUrl(P, kind) + '/undo-ai', 'POST', {}).then(function (r) {
            if (!r.ok) return P.say(kind, r.error || 'Its change could not be undone just now. Try again.');
            return P.readDoc(kind, true).then(function () { P.render(); toast(P, r.data.message || 'Its change was undone.'); });
        });
    }

    /* ---- personality */
    function libUrl(id) { return '/api/personalities' + (id ? '/' + M.enc(id) : ''); }
    function reLib(P, u) { return P.reloadLib().then(function () { return u; }); }
    function pickPers(P, y) {
        var p = P.m().personality;
        if (p.id === y.id && p.on) return null;
        return saveLayer(P, 'personality', { on: true, id: y.id }, y.name + ' picked.');
    }
    function lockPers(P, y) {
        return M.call(libUrl(y.id), 'POST', { personality: { locked: !y.locked } }).then(function (r) {
            if (!r.ok) return P.say('personality', r.error || 'It could not be changed just now. Try again.');
            return P.reloadLib().then(function () {
                toast(P, y.locked ? y.name + ' unlocked.' : y.name + ' locked: it cannot be edited or deleted until you unlock it.',
                    function () { return after(M.call(libUrl(y.id), 'POST', { personality: { locked: !!y.locked } }), function () { return P.reloadLib(); }); });
            });
        });
    }
    function deletePers(P, y) {
        P.confirmDel = null;
        return M.call(libUrl(y.id), 'DELETE').then(function (r) {
            if (!r.ok) return P.say('personality', r.error || y.name + ' could not be deleted just now. Try again.');
            return P.reloadLib().then(function () {
                toast(P, 'Deleted ' + y.name + '.', function () {
                    var back = { id: y.id, name: y.name, description: y.description || '', text: y.text || '',
                        enabled: y.enabled !== false, locked: !!y.locked };
                    return M.call(libUrl(''), 'POST', { personality: back }).then(function (u) { return reLib(P, u); });
                });
            });
        });
    }
    /* A new entry's id, from its name: the server's rule (lowercase letters, digits,
     * hyphens, underscores; starts with a letter or digit), never one in use. */
    function newPersId(P, name) {
        var base = String(name || '').toLowerCase().replace(/[^a-z0-9_-]+/g, '-').replace(/^[-_]+|-+$/g, '').slice(0, 56);
        if (!base) base = 'personality';
        var used = (P.lib.list || []).map(function (y) { return y.id; });
        var id = base;
        for (var n = 2; used.indexOf(id) !== -1; n++) id = base + '-' + n;
        return id;
    }
    function savePers(P, y, d) {
        var fields = { name: String(d.name).trim(), text: d.text };
        if (!y) fields.id = newPersId(P, fields.name);
        return M.call(libUrl(y ? y.id : ''), 'POST', { personality: fields }).then(function (r) {
            if (!r.ok) return r;
            var made = (r.data && r.data.personality) || fields;
            return P.reloadLib().then(function () {
                toast(P, (y ? 'Saved ' : 'Added ') + fields.name + '.', function () {
                    var undo = y ? M.call(libUrl(y.id), 'POST', { personality: { name: y.name, text: y.text || '' } })
                        : M.call(libUrl(made.id), 'DELETE');
                    return undo.then(function (u) { return reLib(P, u); });
                });
                return r;
            });
        });
    }

    /* ---- the person's own prompts (the editor's Save) */
    function savePrompt(P, y, d) {
        var fields = { name: String(d.name).trim(), text: d.text };
        var url = '/api/prompts' + (y ? '/' + M.enc(y.id) : '');
        return M.call(url, 'POST', { prompt: fields }).then(function (res) {
            if (!res.ok) return res;
            var made = (res.data && res.data.prompt) || {};
            return P.reloadPrompts().then(function () {
                toast(P, (y ? 'Saved ' : 'Added ') + fields.name + '.', function () {
                    var undo = y ? M.call(url, 'POST', { prompt: { name: y.name, text: y.text } })
                        : M.call('/api/prompts/' + M.enc(made.id), 'DELETE');
                    return after(undo, function () { return P.reloadPrompts().then(function () { return P.reloadView(); }); });
                });
                return res;
            });
        });
    }

    /* ---- role and diary */
    function pickRole(P, x) {
        var was = P.roleId;
        if (x.id === was) return null;
        var write = function (id) {
            return M.call('/api/agents/manage', 'POST', { action: 'update_role', agent_id: P.agentId, role_id: id, origin: 'ide' })
                .then(function (r) { if (r.ok) setRole(P, id); return r; });
        };
        return write(x.id).then(function (r) {
            if (!r.ok) return P.say('role', 'Role could not be saved, so it stays as it was. ' + (r.error || 'Try again.'));
            P.render();
            toast(P, 'Role: ' + (x.name || x.id) + '. It is ' + P.name + '\'s role in every chat.', function () { return write(was); });
        });
    }
    function setRole(P, id) {
        P.roleId = id;
        (window._cachedAgents || []).forEach(function (a) { if (a && a.id === P.agentId) a.role_id = id; });
        document.dispatchEvent(new CustomEvent('hyperrelay:roster-updated', { detail: { agentId: P.agentId, source: 'makeup-panel' } }));
    }
    function manageRoles() {
        window.MakeupPanel.close();
        if (window.settingsModal && typeof window.settingsModal.open === 'function') {
            window.settingsModal.open({ section: 'behaviour', settingId: 'behaviour.roles' });
        }
    }
    function saveDiary(P, on, folder) {
        delete P.errors.diary;
        var was = { on: !!P.diary.on, folder: P.diary.folder || '' };
        var body = { on: on, folder: String(folder || '').trim(), agent_id: P.agentId };
        return M.call('/api/makeup/diary', 'POST', body).then(function (r) {
            if (!r.ok) return P.say('diary', r.error || 'The diary could not be saved just now. Try again.');
            P.diary = Object.assign({}, P.diary, { on: r.data.on, folder: r.data.folder, problem: '' });
            P.diaryDraft = null;
            P.render();
            toast(P, r.data.on ? 'Diary on: it writes to ' + r.data.folder + '.' : 'Diary off. What it wrote stays in the folder.',
                function () {
                    return M.call('/api/makeup/diary', 'POST', { on: was.on, folder: was.folder, agent_id: P.agentId })
                        .then(function (u) { if (u.ok) P.diary = Object.assign({}, P.diary, u.data); return u; });
                });
            return true;
        });
    }
    function toggleDiary(P) {
        if (!P.diary.on && !P.diary.folder) {
            P.open = 'diary';
            P.say('diary', 'Pick a folder first: the diary is written there, then it switches on.');
            var input = P.find('[data-mkp-diary-folder]');
            if (input) input.focus();
            return null;
        }
        return saveDiary(P, !P.diary.on, P.diary.folder);
    }

    /* ---- the scope */
    function postSeat(P, on) {
        var send = postChatRaw(P, { seat_override: on });
        return send.then(function (r) {
            if (!r.ok) {
                P.errors.seat = 'The seat\'s override could not be saved, so it stays as it was. ' + (r.error || 'Try again.');
                P.render();
                return r;
            }
            P.scope = on ? 'seat' : 'profile';
            return P.reloadView().then(function () {
                toast(P, on ? 'Override on: this seat keeps its own picks.' : 'Override off: this seat follows ' + P.name + '\'s profile.',
                    function () { return postSeat(P, !on); });
                return r;
            });
        });
    }
    function postChatRaw(P, patch) {
        var cmc = window.ChatModelChoice;
        return cmc && cmc.postMakeup ? cmc.postMakeup(P.chat, P.agentId, patch)
            : M.call('/api/chat-model-choice', 'POST', Object.assign({ chat: P.chat, agent_id: P.agentId }, patch));
    }
    /* persona d1 -- Reset to defaults: every setting this chat has of its own goes, in one
     * write (layers, model settings, effort, persona and role picks); Undo puts them back.
     * A failure is said beside the button, on whichever tab it was pressed. */
    var PARAMS = ['temperature', 'top_p', 'extended_thinking_enabled', 'thinking_level'];
    function ownBack(P) {
        var v = (P.view && P.view.own_values) || {};
        var back = {};
        var params = {};
        PARAMS.forEach(function (k) { if (k in v) params[k] = v[k]; });
        if (Object.keys(params).length) back.params = params;
        if (v.effort) back.effort = v.effort;
        var layers = (P.view && P.view.chat) || {};
        if (Object.keys(layers).length) back.makeup = layers;
        if (v.persona) back.persona = v.persona;
        if (v.role) back.role = v.role;
        return back;
    }
    function settled(P, body) {
        var cmc = window.ChatModelChoice;
        if ('effort' in body && cmc && typeof cmc.setEffort === 'function') {
            cmc.setEffort(P.chat, P.agentId, body.effort, { localOnly: true });   // the send path's effort
        }
        document.dispatchEvent(new CustomEvent('hr:makeupScopeChanged', { detail: { chat: P.chat, scope: P.scope } }));
        return Promise.all([P.reloadView(), window.MakeupPersona.load(P)]).then(function () { P.render(); });
    }
    function backToProfile(P) {
        var back = ownBack(P);
        var clear = { makeup: null, params: null, effort: '', persona: null, role: null };
        delete P.errors.back;
        return postChatRaw(P, clear).then(function (r) {
            if (!r.ok) {
                P.errors.back = 'This chat could not go back to the defaults just now, so its own settings stay. ' + (r.error || 'Try again.');
                P.render();
                P.reveal('[data-mkp-back-error]');
                return false;
            }
            return settled(P, clear).then(function () {
                toast(P, 'Back to ' + P.name + '\'s defaults: this chat\'s own settings are off.', function () {
                    return postChatRaw(P, back).then(function (u) {
                        return settled(P, back).then(function () { return u; });
                    });
                });
            });
        });
    }
    /* persona d1 -- Make these my defaults: this chat's own settings become the model's, all
     * or nothing (the server keeps the before and puts it back if any part fails); Undo. */
    function makeDefaults(P) {
        delete P.errors.back;
        return M.call('/api/chat-model-choice/defaults', 'POST', { chat: P.chat, agent_id: P.agentId }).then(function (r) {
            if (!r.ok) {
                P.errors.back = r.error || 'These could not be saved as the defaults just now. Nothing was changed. Try again.';
                P.render();
                P.reveal('[data-mkp-back-error]');
                return false;
            }
            var told = function () {
                document.dispatchEvent(new CustomEvent('hyperrelay:roster-updated', { detail: { agentId: P.agentId, source: 'makeup-defaults' } }));
                return settled(P, {});
            };
            return told().then(function () {
                toast(P, r.data.words + (r.data.detail ? ' ' + r.data.detail : ''), function () {
                    return M.call('/api/chat-model-choice/defaults/undo', 'POST', { undo: r.data.undo }).then(function (u) {
                        return told().then(function () { return u.ok ? u : { ok: false, error: u.error }; });
                    });
                });
            });
        });
    }

    window.MakeupActions = {
        toast: toast, refreshShown: refreshShown, saveLayer: saveLayer, writer: writer, postChat: postChat,
        saveProfile: saveProfile, switchLayer: switchLayer, writeDoc: writeDoc, undoAi: undoAi,
        pickPers: pickPers, lockPers: lockPers, deletePers: deletePers, savePers: savePers, savePrompt: savePrompt,
        pickRole: pickRole, manageRoles: manageRoles, saveDiary: saveDiary, toggleDiary: toggleDiary,
        postSeat: postSeat, backToProfile: backToProfile, makeDefaults: makeDefaults
    };
})();
