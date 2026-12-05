/**
 * aimakeup b2 -- the make-up panel: one component for every door (the chat's chip,
 * the phone's Model sheet, Settings > Your models > Edit, and a loop seat). The door
 * only picks the scope. It holds the scope line, the tabs (Model | Persona, N on)
 * or the phone's one-open accordion, the Persona part (makeup-panel-persona.js: the
 * persona, its files, personality, role, base instructions, diary), Back to <name>'s profile, and
 * the ask when unsaved words would be left behind. The writes and their Undo toast
 * are makeup-panel-actions.js; this file reads, draws and keeps the drafts.
 *
 * Reads: only a 404 means the model was removed; any other failed read says it could
 * not be read just now, with Try again (the panel's view, or one soul or dreams row).
 *
 * Plan: docs/PLANS/ide-chat-experience/2026-11-27-aimakeup-build-your-ai-from-five-layers.md
 * Guide: docs/Master-Project-Guide/rebuild/frontend/makeup-panel.md
 * Doors: makeup-panel-doors.js. Parts: makeup-panel-layers.js, makeup-panel-prompts.js,
 * makeup-panel-actions.js.
 */
(function () {
    'use strict';
    var M = window.MakeupModel;
    var L = window.MakeupLayers;
    var A = window.MakeupActions;
    var h = L.h;
    var btn = L.btn;
    var DRAFT_STORE = 'hr-makeup-drafts';
    var DRAFTS = readDrafts();
    var SCOPES = {};      // chat file -> 'chat' | 'profile', the person's last pick
    var LIVE = [];        // persona d1: the panels a window focus re-reads from disk
    var seq = 0;

    function readDrafts() {
        try { return JSON.parse(window.sessionStorage.getItem(DRAFT_STORE) || '{}') || {}; } catch (e) { return {}; }
    }
    function writeDrafts() {
        try { window.sessionStorage.setItem(DRAFT_STORE, JSON.stringify(DRAFTS)); } catch (e) { /* kept in memory */ }
    }

    function create(opts) {
        var P = {
            door: opts.door, agentId: opts.agentId, chat: opts.chat || '', name: opts.agentId, provider: '',
            uid: 'mkp' + (++seq), view: null, prompts: { list: [], error: '', loaded: false }, lib: { list: [], error: '' },
            roleId: '', diary: { on: false, folder: '' }, docs: {}, open: null, edit: null, tab: 'model',
            errors: {}, editorErrors: {}, clash: {}, touched: {}, savers: {}, busy: {}, importError: '', reimport: null,
            confirmDel: null, diaryDraft: null, asking: null, ready: false, gone: false, readFail: false, opts: opts
        };
        P.scope = opts.door === 'settings' ? 'profile' : opts.door === 'seat' ? 'profile'
            : (!P.chat ? 'profile' : (SCOPES[P.chat] || 'chat'));
        P.root = h('div', { class: 'mkp', 'data-mkp': '', 'data-door': opts.door, 'data-scope': P.scope, 'data-ready': '0' });
        P.slots = { ask: h('div', { class: 'mkp-ask-slot' }), scope: h('div', { class: 'mkp-scope' }),
            tabs: h('div', { class: 'mkp-tabs-slot' }), who: h('div', { class: 'mkp-pane', 'data-mkp-pane': 'who', role: 'tabpanel' }),
            toast: h('div', { class: 'mkp-toast-slot', 'aria-live': 'polite' }) };
        P.modelRows = h('div', { class: 'mkp-model-rows', 'data-mkp-model-rows': '' });
        P.model = opts.modelPane || h('div', { class: 'mkp-pane' }, [P.modelRows]);
        P.model.setAttribute('data-mkp-pane', 'model');
        P.file = h('input', { type: 'file', hidden: true, 'data-mkp-import-input': '', tabindex: '-1',
            accept: '.md,.markdown,.txt,text/markdown,text/plain', 'aria-hidden': 'true' });
        P.file.addEventListener('change', function () {
            var f = P.file.files && P.file.files[0];
            P.file.value = '';
            if (f) window.MakeupPrompts.onFile(P, f);
        });
        P.file.addEventListener('cancel', function () {
            P.importError = '';
            P.reimport = null;
            P.render();
            P.toast('Nothing was added.');
        });
        if (opts.door === 'phone') {
            P.accModel = h('button', { type: 'button', class: 'mkp-acc', 'data-mkp-acc': 'model', 'aria-expanded': 'true',
                on: { click: function () { P.setTab('model'); } } });
            P.accWho = h('button', { type: 'button', class: 'mkp-acc', 'data-mkp-acc': 'who', 'aria-expanded': 'false',
                on: { click: function () { P.setTab(P.tab === 'who' ? 'model' : 'who'); } } });
            P.root.append(P.slots.ask, P.slots.scope, P.accModel);
            P.lower = h('div', { class: 'mkp mkp-lower', 'data-mkp': '', 'data-mkp-phone-who': '' }, [P.accWho, P.slots.who, P.slots.toast, P.file]);
        } else {
            P.root.append(P.slots.ask, P.slots.scope, P.slots.tabs, P.model, P.slots.who, P.slots.toast, P.file);
        }
        Object.assign(P, methods(P));
        // persona d1: the strip takes space, so the control just used is kept in view
        new MutationObserver(function () { if (P.slots.toast.firstChild) keepFocusSeen(P); })
            .observe(P.slots.toast, { childList: true });
        LIVE.push(P);
        return P;
    }
    function keepFocusSeen(P) {
        var a = document.activeElement;
        if (a && a !== document.body && (P.root.contains(a) || (P.lower && P.lower.contains(a))) && a.scrollIntoView) {
            a.scrollIntoView({ block: 'nearest' });
        }
    }
    /* persona d1: on the phone the strip lives in the sheet's footer, outside the scrolling body,
     * so it never sits over a row; an older panel's strip there is dropped first. */
    function homeToast(P) {
        var foot = document.getElementById('hr-sheet-footer');
        if (!foot || !P.root.isConnected || P.slots.toast.parentNode === foot) return;
        Array.prototype.forEach.call(foot.querySelectorAll('.mkp-toast-slot'), function (n) { n.remove(); });
        foot.appendChild(P.slots.toast);
    }

    /* The panel's methods: the drafts, then every module-level function bound to P. */
    function methods(P) {
        function dk(key) { return key.indexOf('doc:') === 0 ? P.agentId + '|' + key : key; }
        var api = {};
        api.m = function () { return M.editing(P.view, P.scope); };
        api.draft = function (key, text, name) {
            var d = DRAFTS[dk(key)];
            if (!d) { d = DRAFTS[dk(key)] = { text: text, base: text, name: name, nbase: name }; return d; }
            if (!api.dirty(key) && (d.base !== text || d.nbase !== name)) { d.text = d.base = text; d.name = d.nbase = name; }
            return d;
        };
        api.dirty = function (key) {
            var d = DRAFTS[dk(key)];
            return !!d && (d.text !== d.base || (d.name || '') !== (d.nbase || ''));
        };
        api.touch = function (key) { P.touched[key] = true; writeDrafts(); };
        api.keepDrafts = writeDrafts;
        api.dropDraft = function (key) { delete DRAFTS[dk(key)]; delete P.touched[key]; delete P.savers[key]; writeDrafts(); };
        api.dirtyKeys = function () { return Object.keys(P.touched).filter(api.dirty); };
        api.editorFail = function (key, text) { P.editorErrors[key] = text; P.render(); return false; };
        api.say = function (layer, text) {
            P.errors[layer] = text;
            P.render();
            P.reveal('[data-mkp-layer="' + layer + '"] [data-mkp-error]');
            return false;
        };
        var own = { load: load, reloadView: reloadView, reloadPrompts: reloadPrompts, reloadLib: reloadLib, readDoc: readDoc,
            setScope: setScope, whenSaved: whenSaved, answer: answer, render: render, setTab: setTab, openLayer: openLayer,
            find: find, reveal: reveal, focusEditor: focusEditor, keepInView: keepInView, pickFile: pickFile };
        [own, A].forEach(function (set) {
            Object.keys(set).forEach(function (k) {
                api[k] = function () { return set[k].apply(null, [P].concat(Array.prototype.slice.call(arguments))); };
            });
        });
        return api;
    }

    /* ---- loading. Only a 404 means "removed"; any other failure is "not read just now". */
    function load(P) {
        var id = M.enc(P.agentId);
        return Promise.all([
            M.call('/api/agents?include_disabled=true'), P.reloadView(true), P.reloadPrompts(true), P.reloadLib(true),
            P.readDoc('soul', true), P.readDoc('dreams', true), M.call('/api/makeup/diary?agent_id=' + id),
            window.MakeupPersona.load(P)
        ]).then(function (all) {
            var agent = ((all[0].data && all[0].data.agents) || []).filter(function (a) { return a.id === P.agentId; })[0];
            P.gone = (all[0].ok && !agent) || all[1].status === 404;
            P.readFail = !P.gone && (!all[0].ok || !all[1].ok);
            if (agent) {
                P.name = agent.name || agent.id;
                P.provider = agent.provider || '';
                P.roleId = agent.role_id || '';
            }
            if (P.door === 'seat' && P.view && P.view.seat && P.view.seat.on) P.scope = 'seat';
            if (all[6].ok) P.diary = all[6].data;
            P.ready = true;
            P.render();
            P.root.setAttribute('data-ready', '1');
            return P;
        });
    }
    function reloadView(P, quiet) {
        var url = '/api/makeup/' + M.enc(P.agentId) + '/effective' + (P.chat ? '?chat=' + M.enc(P.chat) : '');
        return M.call(url).then(function (r) {
            if (r.ok) P.view = r.data;
            else if (r.status === 404) P.view = null;
            if (!quiet) { P.render(); window.MakeupPanel.refreshChip(); }
            return r;
        });
    }
    function reloadPrompts(P, quiet) {
        return M.call('/api/prompts').then(function (r) {
            P.prompts = r.ok ? { list: r.data.prompts || [], error: '', loaded: true }
                : { list: [], error: r.error || 'Your saved prompts could not be read just now. Try again.', loaded: true };
            if (!quiet) P.render();
        });
    }
    function reloadLib(P, quiet) {
        return M.call('/api/personalities').then(function (r) {
            P.lib = r.ok ? { list: r.data.personalities || [], error: '' }
                : { list: [], error: r.error || 'The personality library could not be read just now. Nothing was changed; try again.' };
            if (!quiet) P.render();
        });
    }
    /* {ok, text, ai_edit}. A good read is kept; with mark, a failed one marks its row
     * "could not be read just now" (never "empty"), keeping the words last read. */
    function readDoc(P, kind, mark) {
        return M.call('/api/makeup/' + M.enc(P.agentId) + '/doc/' + kind).then(function (r) {
            if (!r.ok) {
                if (mark) P.docs[kind] = Object.assign({ text: '', ai_edit: null }, P.docs[kind], { failed: true });
                return { ok: false, error: r.error };
            }
            P.docs[kind] = { text: r.data.text || '', ai_edit: r.data.ai_edit || null, failed: false };
            return { ok: true, text: P.docs[kind].text, ai_edit: P.docs[kind].ai_edit };
        });
    }

    /* ---- the scope */
    function setScope(P, s) {
        if (s === P.scope) return;
        P.whenSaved('scope', function () {
            P.scope = s;
            if (P.chat) SCOPES[P.chat] = s;
            P.errors = {};
            P.render();
            // persona d1: the Model tab's rows re-read for the scope now picked (This chat: the chat's values)
            document.dispatchEvent(new CustomEvent('hr:makeupScopeChanged', { detail: { chat: P.chat, scope: s } }));
        });
    }

    /* ---- unsaved words: asked, and kept whatever the answer */
    function whenSaved(P, why, go) {
        var keys = P.dirtyKeys();
        if (!keys.length) { go(); return true; }
        P.asking = { why: why, go: go, keys: keys };
        P.render();
        P.reveal('[data-mkp-ask]');
        var first = P.root.querySelector('[data-mkp-ask-save]');
        if (first) first.focus();
        return false;
    }
    function answer(P, v) {
        var a = P.asking;
        P.asking = null;
        if (!a || v === 'stay') { P.render(); return; }
        if (v === 'keep') { a.keys.forEach(function (k) { delete P.touched[k]; }); writeDrafts(); a.go(); return; }
        var runs = a.keys.map(function (k) { return P.savers[k] ? P.savers[k]() : Promise.resolve(false); });
        Promise.all(runs).then(function (oks) {
            if (oks.every(Boolean)) a.go();
            else P.render();
        });
    }
    function askBox(P) {
        var a = P.asking;
        if (!a) return null;
        var names = a.keys.map(function (k) {
            var p = k.split(':');
            if (p[0] === 'doc') return L.LABELS[p[1]];
            if (p[1] === 'new') return p[0] === 'yours' ? 'your new prompt' : 'your new personality';
            var list = p[0] === 'yours' ? P.prompts.list : P.lib.list;
            var x = (list || []).filter(function (y) { return y.id === p[1]; })[0];
            return x ? x.name : 'a deleted item';
        }).join(', ');
        var verb = a.why === 'scope' ? 'switch' : 'close';
        return h('div', { class: 'mkp-ask', role: 'alertdialog', 'data-mkp-ask': '', 'aria-labelledby': P.uid + '-ask' }, [
            h('b', { id: P.uid + '-ask', 'data-mkp-ask-title': '', text: 'Unsaved words in ' + names }),
            h('span', { text: 'Save them before you ' + verb + '? Nothing is lost if not: you can keep them as a draft and finish later.' }),
            h('div', { class: 'mkp-acts' }, [
                btn('Save, then ' + verb, { class: 'mkp-btn mkp-yes', 'data-mkp-ask-save': '' }, function () { P.answer('save'); }),
                btn((verb === 'switch' ? 'Switch' : 'Close') + ' and keep them as a draft', { 'data-mkp-ask-keep': '' },
                    function () { P.answer('keep'); }),
                btn('Stay', { class: 'mkp-btn mkp-ghost', 'data-mkp-ask-stay': '' }, function () { P.answer('stay'); })
            ])
        ]);
    }

    /* ---- rendering */
    function render(P) {
        if (!P.ready) return;
        var keep = focusKey(P);
        P.root.setAttribute('data-scope', P.scope);
        P.root.id = P.uid;
        fill(P.slots.ask, [askBox(P)]);
        fill(P.slots.scope, scopeBox(P));
        fill(P.slots.tabs, P.door === 'phone' ? [] : [tabs(P)]);
        if (P.door === 'phone') {
            homeToast(P);
            P.accModel.textContent = 'Model';
            P.accModel.setAttribute('aria-expanded', P.tab === 'model' ? 'true' : 'false');
            P.accWho.textContent = whoWords(P);
            P.accWho.setAttribute('aria-expanded', P.tab === 'who' ? 'true' : 'false');
        }
        P.model.hidden = P.tab !== 'model';
        P.slots.who.hidden = P.tab !== 'who';
        fill(P.slots.who, P.tab === 'who' ? who(P) : []);
        if (P.opts.onTab) P.opts.onTab(P);
        restoreFocus(P, keep);
    }
    function isCc(P) { return P.provider === 'claude_code'; }
    function usable(P) { return !P.gone && !P.readFail && !!P.view; }
    function whoWords(P) {
        if (isCc(P) || !usable(P)) return 'Persona';
        return 'Persona · ' + M.onCount(P.m(), P.diary.on) + ' on';
    }
    function fill(node, kids) {
        node.textContent = '';
        kids.forEach(function (k) { if (k) node.appendChild(k); });
    }
    function tabs(P) {
        var b = function (v, label) {
            return h('button', { type: 'button', role: 'tab', class: 'mkp-tab', 'aria-selected': P.tab === v ? 'true' : 'false',
                'data-mkp-tab': v, text: label, on: { click: function () { P.setTab(v); } } });
        };
        return h('div', { class: 'mkp-tabs', role: 'tablist', 'aria-label': P.name + ': its model, or its persona' },
            [b('model', 'Model'), b('who', whoWords(P))]);
    }
    function setTab(P, v) {
        P.tab = v;
        if (v !== 'who') { P.open = null; P.disk = null; }
        P.render();
        // persona b2: the Persona part is read fresh each time it is shown (a change elsewhere shows)
        if (v === 'who' && P.ready) fromDisk(P);
    }

    /* ---- persona d1: outside edits show. The persona list and the usual persona's soul and
     * dreams are read again when the window gains focus and when the Persona tab opens; what
     * changed on disk is named on its row ("Updated from disk", or deleted outside). Unsaved
     * words in the editor are never touched: the row names the outside change beside them. */
    function personaSig(P) {
        return JSON.stringify(((P.pp || {}).list || []).map(function (x) { return [x.id, x.name]; }));
    }
    function usualParts(P) {
        var pp = P.pp || {};
        var p = (pp.list || []).filter(function (x) { return x.id === pp.bound; })[0];
        return (p && p.parts) || {};
    }
    function fromDisk(P) {
        if (!P.ready) return Promise.resolve(false);
        if (P.diskBusy) { P.diskAgain = true; return P.diskBusy; }   // a focus mid-read reads once more after
        var before = { list: personaSig(P), loaded: !!(P.pp && P.pp.loaded),
            soul: P.docs.soul ? P.docs.soul.text : null, dreams: P.docs.dreams ? P.docs.dreams.text : null };
        P.root.setAttribute('data-mkp-disk-busy', '1');   // a read from disk in flight (tests wait on it)
        P.diskBusy = Promise.all([window.MakeupPersona.load(P), P.readDoc('soul', true), P.readDoc('dreams', true)]).then(function () {
            var note = Object.assign({}, P.disk || {});
            var parts = usualParts(P);
            var gone = ['soul', 'dreams'].filter(function (k) {
                var was = before[k], now = P.docs[k] && !P.docs[k].failed ? P.docs[k].text : was;
                if (was === null || now === was) return false;
                note[k] = 'changed';
                return now === '' && parts[k] && parts[k].path;
            });
            if (before.loaded && personaSig(P) !== before.list) note.list = true;
            return Promise.all(gone.map(function (k) {
                return M.call('/api/persona/file?meta=1&path=' + M.enc(parts[k].path)).then(function (r) {
                    if (r.ok && r.data.exists === false) note[k] = 'deleted';
                });
            })).then(function () {
                P.disk = Object.keys(note).length ? note : null;
                if (P.tab === 'who') P.render();
                return true;
            });
        }, function () { return false; }).then(function (ok) {
            P.diskBusy = null;
            P.root.removeAttribute('data-mkp-disk-busy');
            if (P.diskAgain) { P.diskAgain = false; return fromDisk(P); }
            return ok;
        });
        return P.diskBusy;
    }
    function onFocus() {
        LIVE = LIVE.filter(function (P) { return P.root.isConnected; });
        LIVE.forEach(function (P) { if (P.ready && P.tab === 'who') fromDisk(P); });
    }
    window.addEventListener('focus', onFocus);
    // a file the person saved in the editor is not news to them: read it quietly, no note
    document.addEventListener('hr:personaFileSaved', function (e) {
        var norm = function (s) { return String(s || '').split('\\').join('/').toLowerCase(); };
        var path = norm(e.detail && e.detail.path);
        LIVE.forEach(function (P) {
            var parts = usualParts(P);
            ['soul', 'dreams'].forEach(function (k) {
                if (!parts[k] || norm(parts[k].path) !== path) return;
                if (P.disk) delete P.disk[k];
                P.readDoc(k).then(function () { if (P.tab === 'who') P.render(); });
            });
        });
    });
    document.addEventListener('visibilitychange', function () { if (document.visibilityState === 'visible') onFocus(); });
    function scopeBox(P) {
        if (P.gone) return [L.warn('This model was removed from Your models, so there is nothing to edit here. Nothing else changed.')];
        if (P.readFail) {
            return [h('div', { class: 'mkp-warn', role: 'alert', 'data-mkp-read-error': '' }, [
                h('span', { text: P.name + '\'s make-up could not be read just now, so there is nothing to edit yet. Nothing was changed.' }),
                btn('Try again', { 'data-mkp-read-retry': '' }, function () { P.load(); })])];
        }
        if (isCc(P)) return [];
        var name = P.name;
        if (P.door === 'settings') {
            return [h('p', { class: 'mkp-editing', 'data-mkp-editing': '' }, [h('b', { text: 'Editing this: ' + name + '\'s defaults.' }),
                ' Every chat and seat on ' + name + ' starts from them, except a chat with its own settings and a seat with its own override.'])];
        }
        var kids = [P.door === 'seat' ? seatSwitch(P) : scopePick(P)];
        if (P.door === 'seat' && P.errors.seat) kids.push(L.warn(P.errors.seat, { role: 'alert' }));
        var only = P.scope !== 'profile';
        var seat = P.door === 'seat';
        // persona d1 item 7: what This chat and Model's defaults mean, in the line under the switch
        kids.push(h('p', { class: 'mkp-editing', 'data-mkp-editing': '' }, only
            ? [h('b', { text: 'Editing this ' + (seat ? 'seat' : 'chat') + ' only.' }), seat
                ? ' ' + name + '\'s profile and your other chats stay as they are.'
                : ' A change here stays in this chat. ' + name + '\'s defaults and your other chats stay as they are.']
            : seat ? [h('b', { text: 'Editing ' + name + '\'s profile.' }),
                ' This seat follows it, and so does every chat and seat on ' + name + ' that kept to it.']
            : [h('b', { text: 'Editing ' + name + '\'s defaults.' }), ' Every chat on ' + name + ' starts from them, '
                + 'except a chat with its own settings.' + (P.chat ? '' : ' No chat is open, so a change goes to the defaults.')]));
        var own = ownBox(P);
        if (own) kids.push(own);
        if (P.errors.back) kids.push(h('p', { class: 'mkp-warn', role: 'alert', 'data-mkp-back-error': '' }, [h('span', { text: P.errors.back })]));
        return kids;
    }
    /* persona d1 (design point 6): in This chat, when the chat differs from the defaults, the
     * line says so and names what, with Make these my defaults and Reset to defaults. */
    var OWN_WORDS = { temperature: 'temperature', top_p: 'top-p', effort: 'effort', extended_thinking_enabled: 'extended thinking',
        thinking_level: 'thinking level', persona: 'persona', role: 'role', makeup: 'persona parts' };
    function ownBox(P) {
        var v = P.view;
        if (P.scope !== 'chat' || P.door === 'seat' || !v) return null;
        var own = Array.isArray(v.own) ? v.own : (v.differs && Object.keys(v.chat || {}).length ? ['makeup'] : []);
        if (!own.length) return null;
        var what = own.map(function (k) { return OWN_WORDS[k] || k.replace(/_/g, ' '); }).join(', ');
        return h('div', { class: 'mkp-own', role: 'group', 'aria-label': 'This chat has its own settings', 'data-mkp-own': '' }, [
            h('p', { class: 'mkp-own-line', 'data-mkp-own-line': '' }, [h('b', { text: 'This chat has its own settings' }), ': ' + what + '.']),
            h('div', { class: 'mkp-acts' }, [
                btn('Make these ' + P.name + '\'s defaults', { class: 'mkp-btn mkp-yes', 'data-mkp-make-defaults': '',
                    'aria-label': 'Make this chat\'s ' + what + ' ' + P.name + '\'s defaults' }, function () { P.makeDefaults(); }),
                btn('Reset to defaults', { 'data-mkp-back': '', 'data-mkp-reset': '',
                    'aria-label': 'Reset this chat to ' + P.name + '\'s defaults' }, function () { P.backToProfile(); })])]);
    }
    function seatSwitch(P) {
        var on = !!(P.view && P.view.seat && P.view.seat.on);
        return h('button', { type: 'button', class: 'mkp-sw mkp-sw-wide', role: 'switch', 'aria-checked': on ? 'true' : 'false',
            'data-mkp-seat-switch': '', on: { click: function () { P.whenSaved('scope', function () { P.postSeat(!on); }); } } }, [
            h('span', { class: 'mkp-lt' }, [h('b', { text: 'Override for this seat' }),
                h('small', { text: on ? 'On: this seat keeps its own pick' : 'Off: it follows ' + P.name + '\'s profile in Settings' })]),
            h('span', { class: 'mkp-tog', 'aria-hidden': 'true' })]);
    }
    function scopePick(P) {
        var pick = function (v, label) {
            return h('button', { type: 'button', role: 'radio', 'aria-checked': P.scope === v ? 'true' : 'false',
                'data-mkp-scope-pick': v, text: label, disabled: v === 'chat' && !P.chat,
                on: { click: function () { P.setScope(v); } } });
        };
        return h('div', { class: 'mkp-seg', role: 'radiogroup', 'aria-label': 'Where a change goes' },
            [pick('chat', 'This chat'), pick('profile', 'Model\'s defaults')]);
    }
    function who(P) {
        if (!usable(P)) return [];
        if (isCc(P)) {
            return [L.warn('Claude Code runs its own system prompt and memory, so these layers do not apply in a Claude Code chat. '
                + 'They shape your HyperRelay models in your chats and loop seats: set them there, or under Settings, Your models.')];
        }
        return window.MakeupPersona.render(P);
    }
    function openLayer(P, key) {
        P.open = key;
        P.edit = null;
        P.confirmDel = null;
        P.render();
        if (key) P.reveal('[data-mkp-layer="' + key + '"]');
    }

    /* ---- focus and view */
    function focusKey(P) {
        var a = document.activeElement;
        if (!a || !P.root.ownerDocument.contains(a) || !(P.root.contains(a) || (P.lower && P.lower.contains(a)))) return null;
        var attrs = Array.prototype.filter.call(a.attributes, function (x) { return /^data-mkp-/.test(x.name); });
        if (!attrs.length) return null;
        var ed = a.closest('[data-mkp-editor]');
        var sel = (ed ? '[data-mkp-editor="' + ed.getAttribute('data-mkp-editor') + '"] ' : '')
            + '[' + attrs[0].name + (attrs[0].value ? '="' + attrs[0].value + '"' : '') + ']';
        return { sel: sel, start: a.selectionStart, end: a.selectionEnd };
    }
    function restoreFocus(P, k) {
        if (!k) return;
        var n = P.find(k.sel);
        if (!n) return;
        n.focus({ preventScroll: true });
        if (typeof k.start === 'number' && n.setSelectionRange) { try { n.setSelectionRange(k.start, k.end); } catch (e) { /* not text */ } }
    }
    function find(P, sel) { return P.root.querySelector(sel) || (P.lower ? P.lower.querySelector(sel) : null); }
    function reveal(P, sel) {
        var n = P.find(sel);
        if (n && n.scrollIntoView) n.scrollIntoView({ block: 'nearest' });
    }
    function focusEditor(P, key) {
        var n = P.find('[data-mkp-editor="' + key + '"] ' + (/:new$/.test(key) ? '[data-mkp-name]' : '[data-mkp-text]'));
        if (n) n.focus();
    }
    /* The keyboard up: the editor and its Save stay in view. */
    function keepInView(P, el) {
        var ed = el.closest('[data-mkp-editor]');
        var save = ed ? ed.querySelector('[data-mkp-save]') : null;
        setTimeout(function () { if (save && save.scrollIntoView) save.scrollIntoView({ block: 'nearest' }); }, 60);
    }
    function pickFile(P) { P.file.click(); }

    window.MakeupPanel = Object.assign(window.MakeupPanel || {}, {
        create: create,
        draftsFor: function () { return DRAFTS; },
        refreshChip: function () { }
    });
})();
