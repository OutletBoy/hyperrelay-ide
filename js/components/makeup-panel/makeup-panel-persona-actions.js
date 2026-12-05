/**
 * persona b2 -- the Persona part's writes, each through /api/persona and each with
 * its one-line toast and Undo (makeup-panel-actions.js toast): pick a persona (and
 * its usual setup), New, Duplicate, Repair, Save as <name>'s usual setup, a part's
 * source (Own / Shared with / Copy of), Make it its own, New personality or role,
 * Lock / Unlock and Delete a personality of your own (Delete refused while locked;
 * Undo brings it back),
 * and the paths: Open (the IDE's editor, or the Files panel for a folder), Show in
 * folder, Copy path. The rows are makeup-panel-persona.js.
 * persona c2b: in a chat (or seat) scope a persona or role pick is that chat's (or seat's)
 * own (POST /api/chat-model-choice persona / role, seat_persona / seat_role; null clears):
 * "Using Scout in this chat." with Undo; Make it <model>'s usual sets the model's (bind, or
 * its role) and clears the chat's; Back to <model>'s usual clears it. A failed save leaves
 * the row as the server has it, with the words on the row.
 *
 * Guide: docs/Master-Project-Guide/rebuild/frontend/makeup-panel.md
 */
(function () {
    'use strict';
    var M = window.MakeupModel;
    var L = window.MakeupLayers;
    var h = L.h;
    var btn = L.btn;
    var LABEL = { soul: 'Soul', dreams: 'Dreams', diary: 'Diary' };

    function PP() { return window.MakeupPersona; }
    function url(pid, verb) { return '/api/persona/personas/' + M.enc(pid) + (verb ? '/' + verb : ''); }
    function undoToken(token) { return M.call('/api/persona/undo', 'POST', { undo: token }); }
    /* Read again what the persona decides: the list, the soul and dreams it points at. */
    function reread(P) {
        return Promise.all([PP().load(P), P.reloadView(true), P.readDoc('soul', true), P.readDoc('dreams', true),
            M.call('/api/makeup/diary?agent_id=' + M.enc(P.agentId)).then(function (r) { if (r.ok) P.diary = r.data; })])
            .then(function () {
                P.render();
                window.MakeupPanel.refreshChip();
                document.dispatchEvent(new CustomEvent('hr:personaChanged', { detail: { agentId: P.agentId } }));
            });
    }
    function fail(P, key, what, r) {
        return P.say(key, what + ' ' + (r.error || 'Check the connection and try again.'));
    }
    function nameOf(P, pid) {
        var x = (P.pp.list || []).filter(function (p) { return p.id === pid; })[0];
        return x ? x.name : 'no persona';
    }

    /* ---- the persona: pick (bringing its usual setup), New, Duplicate, Repair */
    function bind(P, pid) {
        var was = P.pp.bound || null;
        if (pid === was) return Promise.resolve(null);
        delete P.errors.persona;
        var send = function (id) { return M.call('/api/persona/bind', 'POST', { agent_id: P.agentId, persona: id }); };
        return send(pid).then(function (r) {
            if (!r.ok) return fail(P, 'persona', 'The persona could not be picked, so it stays as it was.', r);
            P.pp.bound = pid;
            var chosen = (P.pp.list || []).filter(function (p) { return p.id === pid; })[0];
            return applyUsual(P, chosen).then(function (undoUsual) {
                return reread(P).then(function () {
                    var words = pid ? nameOf(P, pid) + ' is ' + P.name + '\'s persona now, in every chat.'
                        : P.name + ' uses no persona now.';
                    P.toast(words + (undoUsual.names.length ? ' Its usual setup came with it: ' + undoUsual.names.join(', ') + '.' : ''),
                        function () {
                            return undoUsual.run().then(function () { return send(was); }).then(function (u) {
                                return reread(P).then(function () { return u; });
                            });
                        });
                    return true;
                });
            });
        });
    }
    /* Its usual personality, role and base instructions, written in the panel's scope (or
     * *scope*: c2b fix2, "Make it Claude's usual" writes them to the profile, as a pick in
     * profile scope does); answers {names, run} -- run puts back what was there. */
    function applyUsual(P, p, here, scope) {
        var u = (p && p.usual) || {};
        var steps = [];
        var names = [];
        var sc = scope || P.scope;
        var m = scope ? M.editing(P.view, scope) : P.m();
        if (u.personality && !(m.personality.on && m.personality.id === u.personality)) {
            steps.push(['personality', Object.assign({}, m.personality, { on: true, id: u.personality })]);
            var pe = (P.pp.pers || []).filter(function (x) { return x.id === u.personality; })[0];
            names.push(pe ? pe.name : u.personality);
        }
        if (u.base_instructions) {
            var r = M.readPrompt(m.prompt);
            if (r.yours !== u.base_instructions) {
                steps.push(['prompt', M.writePrompt({ raw: r.raw, stock: r.stock === 'off' ? 'classic' : r.stock,
                    yours: u.base_instructions, how: 'under', legacy: '' })]);
                var pr = (P.prompts.list || []).filter(function (x) { return x.id === u.base_instructions; })[0];
                names.push(pr ? pr.name : u.base_instructions);
            }
        }
        var undos = [];
        var chain = steps.reduce(function (prev, s) {
            return prev.then(function () {
                var w = P.writer(sc, s[0], s[1]);
                return w.run().then(function (res) {
                    if (res.ok) undos.unshift(w.undo);
                    return P.reloadView(true);
                });
            });
        }, Promise.resolve());
        // c2b: picked for this chat (here), its usual role is this chat's too; else the model's
        var roleWas = here ? ownOf(P, 'role') : P.roleId;
        var roleNow = here ? PP().inForce(P, 'role') : P.roleId;
        var putRole = here ? function (id) { return writePick(P, 'role', id); } : function (id) { return setRole(P, id); };
        if (u.role && u.role !== roleNow) {
            chain = chain.then(function () {
                return putRole(u.role).then(function (res) {
                    if (res.ok) {
                        names.push(PP().roleList(P).filter(function (x) { return x.id === u.role; }).map(function (x) { return x.name; })[0] || u.role);
                        undos.unshift(function () { return putRole(roleWas); });
                    }
                });
            });
        }
        return chain.then(function () {
            return { names: names, run: function () {
                return undos.reduce(function (prev, f) { return prev.then(f).then(function () { return P.reloadView(true); }); }, Promise.resolve());
            } };
        });
    }
    function setRole(P, id) {
        return M.call('/api/agents/manage', 'POST', { action: 'update_role', agent_id: P.agentId, role_id: id, origin: 'ide' })
            .then(function (r) {
                if (r.ok) {
                    P.roleId = id;
                    (window._cachedAgents || []).forEach(function (a) { if (a && a.id === P.agentId) a.role_id = id; });
                    document.dispatchEvent(new CustomEvent('hyperrelay:roster-updated', { detail: { agentId: P.agentId, source: 'makeup-panel' } }));
                }
                return r;
            });
    }
    /* ---- c2b: this chat's (or seat's) own pick */
    function where(P) { return P.scope === 'seat' ? 'this seat' : 'this chat'; }
    function ownOf(P, kind) {
        var pk = P.view && P.view.picks;
        var v = pk && (pk[P.scope === 'seat' ? 'seat' : 'chat'] || {})[kind];
        return typeof v === 'string' && v ? v : null;
    }
    function writePick(P, kind, id) {
        var body = {};
        body[(P.scope === 'seat' ? 'seat_' : '') + kind] = id;
        var C = window.ChatModelChoice;
        return Promise.resolve(C && typeof C.postMakeup === 'function' ? C.postMakeup(P.chat, P.agentId, body)
            : M.call('/api/chat-model-choice', 'POST', Object.assign({ chat: P.chat, agent_id: P.agentId }, body)));
    }
    function pickWords(P, kind, id, name) {
        if (!id) return where(P).charAt(0).toUpperCase() + where(P).slice(1) + ' uses ' + P.name + '\'s usual ' + kind + ' again.';
        if (kind === 'role') return id === 'default' ? 'Using no role in ' + where(P) + '.' : 'Using the role ' + name + ' in ' + where(P) + '.';
        return 'Using ' + name + ' in ' + where(P) + '.';
    }
    function pickHere(P, kind, id, name) {
        var was = ownOf(P, kind);
        if (id === was) return Promise.resolve(null);
        delete P.errors[kind];
        name = name || (kind === 'persona' ? nameOf(P, id) : id);
        return writePick(P, kind, id).then(function (r) {
            if (!r.ok) {
                return P.say(kind, 'The ' + kind + ' could not be picked for ' + where(P) + ', so it stays as it was. '
                    + (r.error || 'Check the connection and try again.'));
            }
            var chosen = kind === 'persona' ? (P.pp.list || []).filter(function (p) { return p.id === id; })[0] : null;
            return P.reloadView(true).then(function () { return chosen ? applyUsual(P, chosen, true) : { names: [], run: function () { return Promise.resolve(); } }; })
                .then(function (undoUsual) {
                    return reread(P).then(function () {
                        P.toast(pickWords(P, kind, id, name) + (undoUsual.names.length ? ' Its usual setup came with it: '
                            + undoUsual.names.join(', ') + '.' : ''), function () {
                            return undoUsual.run().then(function () { return writePick(P, kind, was); }).then(function (u) {
                                return reread(P).then(function () { return u; });
                            });
                        });
                        return true;
                    });
                });
        });
    }
    /* the chat's own pick becomes the model's usual (every chat that has not picked its own) */
    function makeUsual(P, kind, id, name) {
        var wasUsual = kind === 'persona' ? (P.pp.bound || null) : (P.roleId || 'default');
        var setUsual = kind === 'persona' ? function (v) { return M.call('/api/persona/bind', 'POST', { agent_id: P.agentId, persona: v }); }
            : function (v) { return setRole(P, v); };
        delete P.errors[kind];
        return setUsual(id).then(function (r) {
            if (!r.ok) {
                return P.say(kind, 'It could not be made ' + P.name + '\'s usual, so nothing was changed. '
                    + (r.error || 'Check the connection and try again.'));
            }
            // c2b fix2: a persona made the usual brings its usual setup to the model, as a pick in profile scope does
            var chosen = kind === 'persona' ? (P.pp.list || []).filter(function (p) { return p.id === id; })[0] : null;
            var none = { names: [], run: function () { return Promise.resolve(); } };
            return writePick(P, kind, null).then(function () { return P.reloadView(true); }).then(function () {
                return chosen ? applyUsual(P, chosen, false, 'profile') : none;
            }).then(function (undoUsual) {
                return reread(P).then(function () {
                    var label = kind === 'role' && id === 'default' ? 'No role' : name;
                    P.toast(label + ' is ' + P.name + '\'s usual ' + kind + ' now, in every chat that has not picked its own.'
                        + (undoUsual.names.length ? ' Its usual setup came with it: ' + undoUsual.names.join(', ') + '.' : ''), function () {
                        return undoUsual.run().then(function () { return setUsual(wasUsual); })
                            .then(function (u) { return u.ok ? writePick(P, kind, id) : u; })
                            .then(function (u) { return reread(P).then(function () { return u; }); });
                    });
                    return true;
                });
            });
        });
    }
    function backToUsual(P, kind, id) {
        delete P.errors[kind];
        return writePick(P, kind, null).then(function (r) {
            if (!r.ok) {
                return P.say(kind, where(P).charAt(0).toUpperCase() + where(P).slice(1) + ' keeps its own ' + kind + ': the change could not be saved. '
                    + (r.error || 'Check the connection and try again.'));
            }
            return reread(P).then(function () {
                P.toast(pickWords(P, kind, null), function () {
                    return writePick(P, kind, id).then(function (u) { return reread(P).then(function () { return u; }); });
                });
                return true;
            });
        });
    }

    function create(P, f) {
        var name = String(f.name || '').trim();
        if (!name) { f.error = 'Give it a name first.'; P.render(); return Promise.resolve(false); }
        return M.call('/api/persona/personas', 'POST', { name: name, copy_from: f.from || null }).then(function (r) {
            if (!r.ok) { f.error = r.error || 'It could not be made just now. Try again.'; P.render(); return false; }
            P.pp.form = null;
            P.pp.list = (P.pp.list || []).concat([r.data.persona]);
            // c2b: the model's first persona is its usual; after that, a new one is for this chat
            return P.scope !== 'profile' && P.pp.bound ? pickHere(P, 'persona', r.data.persona.id, r.data.persona.name)
                : bind(P, r.data.persona.id);
        });
    }
    function duplicate(P, p) {
        return M.call(url(p.id, 'duplicate'), 'POST', {}).then(function (r) {
            if (!r.ok) return fail(P, 'persona', p.name + ' could not be duplicated.', r);
            var made = r.data.persona;
            return reread(P).then(function () {
                P.toast('Made ' + made.name + ', a copy of ' + p.name + '. Pick it above to use it.', function () {
                    return M.call(url(made.id, 'delete'), 'POST', {}).then(function (u) { return reread(P).then(function () { return u; }); });
                });
            });
        });
    }
    function repair(P, p) {
        return M.call(url(p.id, 'repair'), 'POST', {}).then(function (r) {
            if (!r.ok) return fail(P, 'persona', p.name + '\'s settings file could not be repaired.', r);
            return reread(P).then(function () {
                P.toast(p.name + '\'s settings file was made again. The torn one was kept beside it; its files were not touched.');
            });
        });
    }
    function saveUsual(P, p) {
        var m = P.m();
        var r = M.readPrompt(m.prompt);
        var usual = { personality: m.personality.on && m.personality.id ? m.personality.id : '',
            role: P.roleId && P.roleId !== 'default' ? P.roleId : '', base_instructions: r.yours || '' };
        var was = Object.assign({ personality: '', role: '', base_instructions: '' }, p.usual || {});
        var send = function (u) { return M.call(url(p.id, 'usual'), 'POST', { usual: u }); };
        return send(usual).then(function (res) {
            if (!res.ok) return fail(P, 'persona', 'Its usual setup could not be saved.', res);
            return reread(P).then(function () {
                P.toast('Saved as ' + p.name + '\'s usual setup: picking ' + p.name + ' brings it.', function () {
                    return send(was).then(function (u) { return reread(P).then(function () { return u; }); });
                });
            });
        });
    }

    /* ---- a part's source, and Make it its own */
    function setSource(P, p, kind, v) {
        var part = (p.parts || {})[kind] || {};
        var label = LABEL[kind];
        if (v === 'own') return part.source === 'shared' ? makeOwn(P, p, kind) : Promise.resolve(null);
        var bits = v.split(':');
        var other = bits[1];
        var otherName = nameOf(P, other);
        var body = { part: kind, source: bits[0], with: other };
        return M.call(url(p.id, 'part'), 'POST', body).then(function (r) {
            if (!r.ok) return fail(P, kind, label + ' could not be changed, so it stays as it was.', r);
            var undo;
            if (bits[0] === 'copy') undo = function () { return undoToken(r.data.undo); };
            else {
                var back = part.source === 'shared' ? { part: kind, source: 'shared', with: part.with } : { part: kind, source: 'own' };
                undo = function () { return M.call(url(p.id, 'part'), 'POST', back); };
            }
            return reread(P).then(function () {
                P.toast(bits[0] === 'copy' ? (r.data.words || label + ' is a copy of ' + otherName + '\'s now, then its own.')
                    : label + ' is shared with ' + otherName + ' now: edits show for both. ' + p.name + '\'s own file stays on disk.',
                function () { return undo().then(function (u) { return reread(P).then(function () { return u; }); }); });
            });
        });
    }
    function makeOwn(P, p, kind) {
        return M.call(url(p.id, 'own'), 'POST', { part: kind }).then(function (r) {
            if (!r.ok) return fail(P, kind, LABEL[kind] + ' could not be made its own.', r);
            return reread(P).then(function () {
                P.toast(r.data.undo && r.data.undo.words ? r.data.undo.words : LABEL[kind] + ' is ' + p.name + '\'s own now.', function () {
                    return undoToken(r.data.undo).then(function (u) { return reread(P).then(function () { return u; }); });
                });
            });
        });
    }

    /* ---- personality and role */
    function pickPers(P, id, list) {
        if (!id) {
            var m = P.m().personality;
            if (!m.id && !m.on) return Promise.resolve(null);
            return P.saveLayer('personality', { on: false, id: '' }, 'No personality.');
        }
        var y = (list || []).filter(function (x) { return x.id === id; })[0] || { id: id, name: id };
        return P.pickPers(y);
    }
    function pickRole(P, id, name) {   // c2b: the profile's usual role, or this chat's (seat's) own
        return P.scope === 'profile' ? P.pickRole({ id: id, name: name }) : pickHere(P, 'role', id, name);
    }
    function newEntry(P, kind) {
        P.pp.entry = { kind: kind, name: '', error: '' };
        P.render();
        var n = P.find('[data-pp-entry-name]');
        if (n) n.focus();
    }
    function entryForm(P) {
        var f = P.pp.entry;
        var what = f.kind === 'roles' ? 'role' : 'personality';
        var name = h('input', { class: 'mkp-in', 'data-pp-entry-name': '', maxlength: '60', autocomplete: 'off',
            'aria-label': 'Name of the new ' + what });
        name.value = f.name;
        name.addEventListener('input', function () { f.name = name.value; });
        var make = btn('Create and open', { class: 'mkp-btn mkp-yes', 'data-pp-entry-create': '' }, function () { createEntry(P, f); });
        name.addEventListener('keydown', function (e) { if (e.key === 'Enter') { e.preventDefault(); make.click(); } });
        return h('div', { class: 'mkp-ed', 'data-pp-entry-form': f.kind }, [
            h('label', { class: 'mkp-sub', text: 'Name of the new ' + what }), name,
            h('small', { class: 'mkp-info', text: 'It opens in the editor to write; it is picked for ' + P.name + ' at once.' }),
            f.error ? h('p', { class: 'mkp-warn', role: 'alert' }, [h('span', { text: f.error })]) : null,
            h('div', { class: 'mkp-acts' }, [btn('Cancel', { 'data-pp-entry-cancel': '' }, function () { P.pp.entry = null; P.render(); }), make])]);
    }
    function createEntry(P, f) {
        var name = String(f.name || '').trim();
        if (!name) { f.error = 'Give it a name first.'; P.render(); return Promise.resolve(false); }
        return M.call('/api/persona/' + f.kind, 'POST', { name: name, text: '' }).then(function (r) {
            if (!r.ok) { f.error = r.error || 'It could not be made just now. Try again.'; P.render(); return false; }
            var e = r.data.entry;
            P.pp.entry = null;
            return PP().load(P).then(function () {
                var pick = f.kind === 'roles' ? pickRole(P, e.id, e.name) : P.pickPers({ id: e.id, name: e.name });
                return Promise.resolve(pick).then(function () {
                    document.dispatchEvent(new CustomEvent('hr:personaLibraryChanged', { detail: { kind: f.kind, id: e.id } }));
                    return openFile(P, e.path, {});
                });
            });
        });
    }

    /* b2 cont2: Delete (the old panel's): the file goes to the home's trash, Undo brings it
     * back; a locked personality is refused by the server, in its words. */
    function deleteEntry(P, kind, x) {
        P.pp.confirm = null;
        var key = kind === 'roles' ? 'role' : 'personality';
        return M.call('/api/persona/' + kind + '/' + M.enc(x.id) + '/delete', 'POST', {}).then(function (r) {
            if (!r.ok) return fail(P, key, x.name + ' was not deleted.', r);
            delete P.errors[key];
            return PP().load(P).then(function () {
                P.render();
                document.dispatchEvent(new CustomEvent('hr:personaLibraryChanged', { detail: { kind: kind, id: x.id } }));
                P.toast('Deleted ' + x.name + '.', function () {
                    return undoToken(r.data.undo).then(function (u) {
                        return PP().load(P).then(function () { return u; });
                    });
                });
                return true;
            });
        });
    }

    /* fix1 F2: Lock / Unlock in one click -- the file's own `locked` line, through the
     * library save (only that line changes), with Undo. */
    function lockPers(P, x) {
        var to = !x.locked;
        var write = function (locked) {
            return M.call('/api/persona/personalities/' + M.enc(x.id), 'POST', { locked: locked });
        };
        return write(to).then(function (r) {
            if (!r.ok) return fail(P, 'personality', x.name + ' was not ' + (to ? 'locked.' : 'unlocked.'), r);
            delete P.errors.personality;
            return PP().load(P).then(function () {
                P.render();
                document.dispatchEvent(new CustomEvent('hr:personaLibraryChanged', { detail: { kind: 'personalities', id: x.id } }));
                P.toast(to ? x.name + ' locked: it cannot be edited or deleted until you unlock it.' : x.name + ' unlocked.', function () {
                    return write(!to).then(function (u) {
                        return PP().load(P).then(function () { P.render(); return u; });
                    });
                });
                return true;
            });
        });
    }

    /* ---- the paths: Open, Show in folder, Copy path */
    function open(P, path, o) {
        o = o || {};
        if (o.folder) {
            if (!window.PersonaRoots) return Promise.resolve(false);
            return window.PersonaRoots.reveal(path, { expand: true }).then(function (shown) {
                if (!shown) P.toast('That folder could not be shown in the Files panel. Its path is on the row.');
                else window.MakeupPanel.requestClose();
                return shown;
            });
        }
        var p = PP().current(P);
        var kind = p && ['soul', 'dreams'].filter(function (k) { return p.parts[k] && p.parts[k].path === path; })[0];
        if (!kind) return openFile(P, path, {});
        // the part's own route makes an empty file when it has none yet, and says when it is shared
        return M.call('/api/persona/open', 'POST', { kind: 'persona', id: p.id, part: kind }).then(function (r) {
            if (!r.ok) return fail(P, kind, LABEL[kind] + ' could not be opened.', r);
            return openFile(P, r.data.path, { notice: r.data.notice || '', shared: !!r.data.shared });
        });
    }
    function openFile(P, path, o) {
        if (!window.PersonaFiles) return Promise.resolve(false);
        return Promise.resolve(window.PersonaFiles.openInEditor(path, o)).then(function (ok) {
            if (ok !== false) window.MakeupPanel.requestClose();
            return ok;
        });
    }
    function reveal(P, path, what) {
        return M.call('/api/persona/reveal', 'POST', { path: path }).then(function (r) {
            if (!r.ok) P.toast(r.error || ('The file manager could not be opened. ' + what + ' is at ' + path + '.'));
            return r.ok;
        });
    }
    function copyPath(P, path, b, what) {
        var done = function () {
            var was = b.textContent;
            b.textContent = 'Copied';
            b.setAttribute('data-copied', '');
            P.toast('Copied the path of ' + what + '.');
            setTimeout(function () { b.textContent = was; b.removeAttribute('data-copied'); }, 1200);
        };
        var no = function () { P.toast('The path could not be copied. It is on the row: select it and copy it.'); };
        if (navigator.clipboard && navigator.clipboard.writeText) return navigator.clipboard.writeText(path).then(done, no);
        no();
        return Promise.resolve();
    }

    /* ---- persona d1: Rename (persona, personality) and persona Delete; personality Duplicate */
    function libUrl(kind, id, verb) { return '/api/persona/' + kind + '/' + M.enc(id) + '/' + verb; }
    /* The rename form: its name box, Save and Cancel; Enter saves, Escape cancels. */
    function renameForm(P, kind, x) {
        var f = P.pp.rename;
        var input = h('input', { class: 'mkp-in', type: 'text', 'data-mkp-rename-name': '', 'data-pp-rename-name': '',
            autocomplete: 'off',
            'aria-label': 'New name for ' + x.name });
        input.value = f.name;
        input.addEventListener('input', function () { f.name = input.value; });
        input.addEventListener('keydown', function (e) {
            if (e.key === 'Enter') { e.preventDefault(); rename(P, kind, x); }
            if (e.key === 'Escape') { e.preventDefault(); P.pp.rename = null; P.render(); }
        });
        if (f.focus) {   // once, when it opens; a re-render keeps the focus where the person put it
            f.focus = false;
            setTimeout(function () { if (input.isConnected) { input.focus(); input.select(); } }, 0);
        }
        return h('div', { class: 'mkp-ed', 'data-pp-rename': kind }, [
            h('label', { class: 'mkp-sub', text: 'Rename ' + x.name }), input,
            f.error ? h('p', { class: 'mkp-warn', role: 'alert', 'data-pp-rename-error': '' }, [h('span', { text: f.error })]) : null,
            h('div', { class: 'mkp-acts' }, [
                btn('Cancel', { 'data-pp-rename-cancel': '' }, function () { P.pp.rename = null; P.render(); }),
                btn('Rename', { class: 'mkp-btn mkp-yes', 'data-pp-rename-save': '' }, function () { rename(P, kind, x); })])]);
    }
    function startRename(P, kind, x) {
        P.pp.rename = { kind: kind, id: x.id, name: x.name, error: '', focus: true };
        P.pp.confirm = null;
        P.render();
    }
    function rename(P, kind, x) {
        var f = P.pp.rename;
        var name = (f.name || '').trim();
        if (!name) { f.error = 'Give it a name first.'; P.render(); return Promise.resolve(false); }
        if (name === x.name) { P.pp.rename = null; P.render(); return Promise.resolve(true); }
        var to = kind === 'persona' ? url(x.id, 'rename') : libUrl(kind, x.id, 'rename');
        return M.call(to, 'POST', { name: name }).then(function (r) {
            if (!r.ok) { f.error = r.error || 'It could not be renamed just now. Nothing was changed. Try again.'; P.render(); return false; }
            var now = kind === 'persona' ? r.data.persona : r.data.entry;
            P.pp.rename = null;
            return afterLib(P, kind, now.id).then(function () {
                P.toast('Renamed ' + x.name + ' to ' + now.name + '.', function () {
                    var back = kind === 'persona' ? url(now.id, 'rename') : libUrl(kind, now.id, 'rename');
                    return M.call(back, 'POST', { name: x.name }).then(function (u) {
                        return afterLib(P, kind, x.id).then(function () { return u; });
                    });
                });
                return true;
            });
        });
    }
    function afterLib(P, kind, id) {
        if (kind === 'persona') return reread(P);
        return Promise.all([PP().load(P), P.reloadLib(true)]).then(function () {
            P.render();
            document.dispatchEvent(new CustomEvent('hr:personaLibraryChanged', { detail: { kind: kind, id: id } }));
        });
    }
    function dupEntry(P, kind, x) {
        return M.call(libUrl(kind, x.id, 'duplicate'), 'POST', {}).then(function (r) {
            if (!r.ok) return fail(P, 'personality', x.name + ' could not be duplicated.', r);
            var made = r.data.entry;
            return afterLib(P, kind, made.id).then(function () {
                P.toast('Made ' + made.name + ', a copy of ' + x.name + '. Pick it above to use it.', function () {
                    return M.call(libUrl(kind, made.id, 'delete'), 'POST', {}).then(function (u) {
                        return afterLib(P, kind, made.id).then(function () { return u; });
                    });
                });
            });
        });
    }
    /* Delete a persona: its folder goes to the HyperRelay trash, with Undo. One in use by a
     * model or a chat asks first, naming them (the server's 409 says who). */
    function deletePersona(P, p, sure) {
        return M.call(url(p.id, 'delete'), 'POST', sure ? { confirm: true } : {}).then(function (r) {
            if (r.status === 409 && r.data && r.data.in_use) {
                P.pp.confirm = { persona: p.id, words: r.data.error, chats: r.data.in_use.chats || [] };
                P.render();
                P.reveal('[data-pp-del-ask]');
                return false;
            }
            P.pp.confirm = null;
            if (!r.ok) return fail(P, 'persona', p.name + ' was not deleted.', r);
            delete P.errors.persona;
            return reread(P).then(function () {
                P.toast('Moved ' + p.name + ' to the trash.', function () {
                    return undoToken(r.data.undo).then(function (u) { return reread(P).then(function () { return u; }); });
                });
                return true;
            });
        });
    }
    function deleteAsk(P, p) {
        var c = P.pp.confirm;
        var chats = (c.chats || []).map(function (f) { return String(f).replace(/\.json$/i, ''); });
        return h('div', { class: 'mkp-confirm', role: 'alertdialog', 'aria-label': 'Delete ' + p.name, 'data-pp-del-ask': '' }, [
            h('span', { 'data-pp-del-words': '', text: c.words }),
            chats.length ? h('small', { 'data-pp-del-chats': '', text: 'Chats using it: ' + chats.slice(0, 8).join(', ')
                + (chats.length > 8 ? ' and ' + (chats.length - 8) + ' more' : '') + '.' }) : null,
            h('div', { class: 'mkp-acts' }, [
                btn('Delete anyway', { class: 'mkp-btn mkp-danger', 'data-pp-del-yes': '' }, function () { deletePersona(P, p, true); }),
                btn('Keep it', { 'data-pp-del-no': '' }, function () { P.pp.confirm = null; P.render(); })])]);
    }

    window.MakeupPersonaActions = { bind: bind, create: create, duplicate: duplicate, repair: repair, saveUsual: saveUsual,
        setSource: setSource, makeOwn: makeOwn, pickPers: pickPers, pickRole: pickRole, newEntry: newEntry,
        pickHere: pickHere, makeUsual: makeUsual, backToUsual: backToUsual,
        entryForm: entryForm, deleteEntry: deleteEntry, lockPers: lockPers, open: open, reveal: reveal, copyPath: copyPath,
        renameForm: renameForm, startRename: startRename, dupEntry: dupEntry, deletePersona: deletePersona, deleteAsk: deleteAsk };
})();
