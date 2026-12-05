/**
 * persona b2 -- the panel's Persona part (renamed in b2 from the old panel name). In order:
 *   Persona            the pick (a search past 8), New (Start blank / Copy from),
 *                      Duplicate, Used by, a settings file that needs repair, and the
 *                      usual setup ("Save as <name>'s usual setup")
 *   Soul, Dreams       the persona's files: the switch, where it comes from (Own /
 *                      Shared with / Copy of), Make it its own with Undo, Open / Show
 *                      in folder / Copy path (the phone has no Show in folder)
 *   Personality        the library pick, its file's Open / Show / Copy path
 *   Role               "the job it does": built-in roles (read only), your roles,
 *                      the project's, and the old store's not moved yet; No role
 * persona c2b: in a chat (or a seat) the persona and role picks are THIS chat's (or
 * seat's): "Using Scout in this chat." with Undo, "Make it <model>'s usual" for every
 * chat, a deleted pick said on its row (resolve.py chat_picks, P.view.picks); in
 * "Save to this profile" they are the model's usual, as before.
 *   Base instructions  the prompt layer (makeup-panel-prompts.js)
 *   Diary              the folder it writes to
 * The panel picks and the editor edits (LA 2026-12-02 19:02): Open puts the file in
 * the IDE's editor tab (persona-files.js); no text editor is drawn in the panel.
 * Writes are makeup-panel-persona-actions.js; data comes from /api/persona.
 *
 * Plan: docs/PLANS/ide-chat-experience/2026-12-02-persona-redesign-the-who-it-is-panel.md (b2)
 * Guide: docs/Master-Project-Guide/rebuild/frontend/makeup-panel.md
 */
(function () {
    'use strict';
    var M = window.MakeupModel;
    var L = window.MakeupLayers;
    var h = L.h;
    var btn = L.btn;
    var FIND_FROM = 9;
    var ROLE_WORDS = 'The job it does in a chat or a loop.';
    var NO_ROLE = 'No role -- the AI has no set job.';
    var LOCKED_ROLES = ['default', 'raw_mode'];
    var UNSAVED = 'Not saved yet';
    var FIRST = 'A persona gives your AI a name, a character and its own notes. It is a folder of text files you own.';

    function A() { return window.MakeupPersonaActions; }

    /* ---- reading: personas (with this profile's), the role and personality libraries */
    function load(P) {
        P.pp = P.pp || { list: [], lost: [], bound: null, error: '', loaded: false, roles: [], pers: [], form: null,
            find: '', firstNote: false, confirm: null };
        return Promise.all([
            M.call('/api/persona/personas?agent_id=' + M.enc(P.agentId)),
            M.call('/api/persona/roles'), M.call('/api/persona/personalities'), M.call('/api/roles'),
            P.ready ? P.reloadView(true) : null   // c2b: a pick made on another device shows on the next read
        ]).then(function (all) {
            var pp = P.pp;
            pp.error = all[0].ok ? '' : 'Your personas could not be read just now. Nothing was changed.';
            if (all[0].ok) {
                pp.list = all[0].data.personas || [];
                pp.lost = all[0].data.lost || [];
                pp.bound = all[0].data.bound || null;
            }
            pp.roles = all[1].ok ? all[1].data.entries || [] : pp.roles;
            pp.pers = all[2].ok ? all[2].data.entries || [] : pp.pers;
            if (all[3].ok) {   // c2b: the old store's roles not moved yet, and how many chats picked each
                pp.oldRoles = (all[3].data.library || []).filter(function (r) { return r.source === 'old'; });
                pp.chats = all[3].data.chats_using || {};
            }
            // b2 cont2: each library's failure is said on its own row, with Try again
            pp.rolesError = all[1].ok ? '' : (all[1].error || 'Your roles could not be read just now. Nothing was changed; try again.');
            pp.persError = all[2].ok ? '' : (all[2].error || 'Your personalities could not be read just now. Nothing was changed; try again.');
            pp.loaded = true;
            return P;
        });
    }
    /* c2b: this panel's picks -- in a chat (or seat) scope the persona and role in force there
     * (chat, then seat, then the model's usual: P.view.picks); in the profile scope the usual. */
    function picks(P) { return (P.scope !== 'profile' && P.view && P.view.picks) || null; }
    function roleId(id) { return !id || LOCKED_ROLES.indexOf(id) !== -1 ? 'default' : id; }
    function inForce(P, kind) {
        var pk = picks(P);
        if (kind === 'persona') return pk ? (pk.persona || null) : ((P.pp || {}).bound || null);
        return roleId(pk ? pk.role : P.roleId);
    }
    function usualOf(P, kind) { return kind === 'persona' ? ((P.pp || {}).bound || null) : roleId(P.roleId); }
    /* the pick this chat (or seat) made itself and that is in force, or null */
    function ownPick(P, kind) {
        var pk = picks(P);
        var layer = P.scope === 'seat' ? 'seat' : 'chat';
        if (!pk || (pk.from || {})[kind] !== layer) return null;
        var v = (pk[layer] || {})[kind];
        return typeof v === 'string' && v ? v : null;
    }
    function current(P) {
        var pp = P.pp || {};
        var id = inForce(P, 'persona');
        return (pp.list || []).filter(function (x) { return x.id === id; })[0] || null;
    }
    function chatsWords(P, kind, id) {
        var n = ((P.pp.chats || {})[kind] || {})[id] || 0;
        return n ? n + (n === 1 ? ' chat' : ' chats') : '';
    }
    function usedWords(models, chats) {
        var bits = models.concat(chats ? [chats] : []);
        return bits.length ? 'Used by: ' + bits.join(', ') : 'Used by none';
    }
    function lostHere(P) {
        var pp = P.pp || {};
        return pp.bound && !current(P) ? pp.bound : '';
    }
    function isPhone() { return !!(window.PhoneShell && typeof window.PhoneShell.isPhone === 'function' && window.PhoneShell.isPhone()); }
    function agentName(id) {
        var a = (window._cachedAgents || []).filter(function (x) { return x && x.id === id; })[0];
        return a ? (a.name || a.id) : id;
    }

    function render(P) {
        var pp = P.pp || { loaded: false };
        var kids = [];
        if (!pp.loaded) kids.push(h('p', { class: 'mkp-info', text: 'Reading personas...' }));
        else if (pp.error) kids.push(errorBox(P));
        else if (!current(P)) kids.push(firstBox(P));
        else kids.push(personaRow(P, current(P)));
        var pk = picks(P);
        if (pp.loaded && pk && pk.torn) kids.unshift(L.warn(pk.torn, { 'data-pp-pick-torn': '' }));
        if (P.disk && P.disk.list) {   // persona d1: the personas folder changed outside HyperRelay
            kids.unshift(h('p', { class: 'mkp-info', role: 'status', 'data-pp-disk': 'list' },
                [h('span', { text: 'Updated from disk: your personas folder changed.' })]));
        }
        var p = pp.loaded && !pp.error ? current(P) : null;
        var layers = [];
        if (p) layers.push(fileRow(P, p, 'soul'), fileRow(P, p, 'dreams'));
        if (pp.loaded) layers.push(persRow(P), roleRow(P));
        layers.push(window.MakeupPrompts.render(P), diaryRow(P, p));
        kids.push(h('div', { class: 'mkp-layers', role: 'group', 'aria-label': P.name + '\'s persona' }, layers));
        kids.push(h('p', { class: 'mkp-order', text: 'Each part that is on is added to what ' + P.name + ' reads before every '
            + 'reply. Open puts a file in the editor; the safety checks on what it may do are not a part: they always stay on.' }));
        // persona d1 item 7: the AI can make one too
        kids.push(h('p', { class: 'mkp-order', 'data-pp-ask-ai': '', text: 'You can also ask ' + P.name + ' in the chat to make a persona, '
            + 'for example "make a persona called Scout": it makes a new persona folder you can edit here. '
            + 'Edits made outside HyperRelay, in File Explorer or another editor, show here when you come back to this window.' }));
        return [h('div', { class: 'pp', 'data-pp': '', 'data-pp-ready': pp.loaded ? '1' : '0' }, kids)];
    }

    function errorBox(P) {
        return h('div', { class: 'mkp-warn', role: 'alert', 'data-pp-error': '' }, [
            h('span', { text: P.pp.error }),
            btn('Try again', { 'data-pp-retry': '' }, function () { load(P).then(function () { P.render(); }); })]);
    }

    /* ---- no persona yet: what one is, New, a folder of your own, or one you have */
    function firstBox(P) {
        var pp = P.pp;
        var kids = [h('p', { class: 'pp-first-words', text: FIRST })];
        var lost = lostHere(P);
        if (lost) kids.push(L.warn('It used the persona ' + lost + ', which is not in your personas folder now. Pick another, '
            + 'or set the folder back in Settings, Agent identity.', { 'data-pp-lost': '' }));
        var acts = [btn('New persona', { class: 'mkp-btn mkp-yes', 'data-pp-new': '' }, function () { openForm(P); }),
            btn('Use an existing folder', { 'data-pp-use-folder': '', 'aria-expanded': pp.firstNote ? 'true' : 'false' },
                function () { pp.firstNote = !pp.firstNote; P.render(); })];
        kids.push(h('div', { class: 'mkp-acts' }, acts));
        if (pp.list.length) {
            var use = h('select', { class: 'mkp-in', 'data-pp-use': '', 'aria-label': 'Use one you have' },
                [h('option', { value: '', text: 'Use one you have (' + pp.list.length + ')' })].concat(pp.list.map(function (x) {
                    return h('option', { value: x.id, 'data-pp-opt': '', text: x.name });
                })));
            use.addEventListener('change', function () { if (use.value) A().bind(P, use.value); });
            kids.push(use);
        }
        if (pp.firstNote) kids.push(folderNote(P));
        if (pp.form) kids.push(form(P));
        return h('section', { class: 'mkp-l pp-first', 'data-pp-first': '', 'aria-label': 'Persona' }, kids);
    }
    function folderNote(P) {
        var places = window.PersonaFiles && window.PersonaFiles.places();
        var where = (places && places.personas) || '';
        return h('div', { class: 'mkp-info', 'data-pp-folder-note': '' }, [
            h('span', { text: 'Every folder inside your personas folder is a persona: put a folder of your own there '
                + '(its SOUL.md, DREAMS.md and diary), then pick it under Use one you have.' }),
            where ? h('code', { class: 'pp-path', text: where }) : null,
            where ? pathActs(P, where, 'personas', true) : null]);
    }

    /* ---- the persona row */
    function personaRow(P, p) {
        var pp = P.pp;
        var many = pp.list.length >= FIND_FROM;
        var q = (pp.find || '').trim().toLowerCase();
        var shown = 0;
        var pick = h('select', { class: 'mkp-in pp-pick', 'data-pp-pick': '', 'aria-label': 'Persona' },
            pp.list.map(function (x) {
                var hit = !q || x.name.toLowerCase().indexOf(q) !== -1;
                if (hit) shown += 1;
                var o = h('option', { value: x.id, 'data-pp-opt': '', text: x.name, hidden: !hit || null, disabled: !hit || null });
                if (x.id === p.id) o.selected = true;
                return o;
            }).concat(P.scope === 'profile' ? [h('option', { value: '__none__', text: 'No persona' })] : []));
        pick.value = p.id;
        pick.addEventListener('change', function () {
            var v = pick.value === '__none__' ? null : pick.value;
            if (P.scope === 'profile') A().bind(P, v);
            else A().pickHere(P, 'persona', v);   // c2b: this chat's (or seat's) pick
        });
        var line = [pick];
        if (many) {
            var find = h('input', { class: 'mkp-in pp-find', 'data-pp-find': '', type: 'search', autocomplete: 'off',
                placeholder: 'Find a persona', 'aria-label': 'Find a persona' });
            find.value = pp.find || '';
            find.addEventListener('input', function () { pp.find = find.value; P.render(); });
            line.unshift(find);
        }
        var kids = [h('div', { class: 'mkp-lh' }, [h('span', { class: 'mkp-lt' }, [h('b', { text: 'Persona' }),
            h('small', { text: 'Who your AI is: its name, its character and its notes, in a folder you own.' })])]),
        h('div', { class: 'pp-line' }, line)];
        if (many) {
            kids.push(h('small', { class: 'pp-found', 'data-pp-found': '', 'aria-live': 'polite',
                text: q ? shown + ' of ' + pp.list.length + ' personas' : pp.list.length + ' personas' }));
        }
        if (p.state === 'needs_repair') {
            kids.push(h('div', { class: 'mkp-warn', role: 'alert', 'data-pp-problem': '' }, [
                h('span', { text: p.problem || (p.name + '\'s settings file couldn\'t be read. Your files are safe.') }),
                btn('Repair', { 'data-pp-repair': '', 'aria-label': 'Repair ' + p.name + '\'s settings file' },
                    function () { A().repair(P, p); })]));
        }
        kids = kids.concat(pickNote(P, 'persona', p.name));
        var users = (p.used_by || []).map(agentName);
        kids.push(h('small', { class: 'pp-used', 'data-pp-used': '', text: usedWords(users, chatsWords(P, 'persona', p.id)) }));
        if (p.kept_with) kids.push(keptLine(p));
        kids.push(h('code', { class: 'pp-path', title: p.folder, text: p.folder }));
        kids.push(h('div', { class: 'mkp-acts' }, [
            btn('New', { 'data-pp-new': '', 'aria-label': 'New persona' }, function () { openForm(P); }),
            btn('Duplicate', { 'data-pp-dup': '', 'aria-label': 'Duplicate ' + p.name }, function () { A().duplicate(P, p); }),
            // persona d1: Rename and Delete (to the HyperRelay trash, with Undo)
            btn('Rename', { 'data-pp-rename-open': 'persona', 'aria-label': 'Rename ' + p.name }, function () { A().startRename(P, 'persona', p); }),
            btn('Delete', { class: 'mkp-btn mkp-ghost', 'data-pp-delete': '', 'aria-label': 'Delete ' + p.name },
                function () { A().deletePersona(P, p, false); }),
            pathActs(P, p.folder, 'persona', true)]));
        if (pp.rename && pp.rename.kind === 'persona' && pp.rename.id === p.id) kids.push(A().renameForm(P, 'persona', p));
        if (pp.confirm && pp.confirm.persona === p.id) kids.push(A().deleteAsk(P, p));
        kids.push(usualBox(P, p));
        if (P.errors.persona) kids.push(h('p', { class: 'mkp-warn', role: 'alert', 'data-mkp-error': '' }, [h('span', { text: P.errors.persona })]));
        if (pp.form) kids.push(form(P));
        return h('section', { class: 'mkp-l pp-row', 'data-pp-row': 'persona', 'data-mkp-layer': 'persona', 'aria-label': 'Persona' }, kids);
    }
    /* b2 cont: a persona kept with a project (Settings > Agent identity) says where it lives */
    function keptLine(p) {
        var places = (window.PersonaFiles && window.PersonaFiles.places()) || {};
        var root = String(places.project || '').replace(/[\\/]\.hyperrelay-shared$/, '').replace(/[\\/]+$/, '').toLowerCase();
        var here = root && root === String(p.kept_with).replace(/[\\/]+$/, '').toLowerCase();
        var name = String(p.kept_with).replace(/[\\/]+$/, '').split(/[\\/]/).pop();
        return h('small', { class: 'pp-kept', 'data-pp-kept': '' }, [
            here ? h('span', { class: 'mkp-tag', 'data-pp-badge': 'project', text: 'This project' })
                : h('span', { class: 'mkp-tag', text: 'Kept with ' + name }),
            ' Its folder is in ' + name + ' and goes with it. Settings, Agent identity moves it back.']);
    }
    function usualBox(P, p) {
        var u = p.usual || {};
        var names = [];
        var pers = (P.pp.pers || []).filter(function (x) { return x.id === u.personality; })[0];
        if (u.personality) names.push(pers ? pers.name : u.personality);
        if (u.role) names.push(roleName(P, u.role));
        if (u.base_instructions) {
            var pr = (P.prompts.list || []).filter(function (x) { return x.id === u.base_instructions; })[0];
            names.push(pr ? pr.name : u.base_instructions);
        }
        var words = names.length ? 'Picking ' + p.name + ' brings its usual setup: ' + names.join(', ') + '. Model settings stay with the model.'
            : p.name + ' has no usual setup yet. Save what is picked below as its usual setup, and picking ' + p.name + ' brings it.';
        return h('div', { class: 'pp-usual', 'data-pp-usual': '' }, [h('small', { text: words }),
            btn('Save as ' + p.name + '\'s usual setup', { class: 'mkp-btn mkp-ghost', 'data-pp-usual-save': '' },
                function () { A().saveUsual(P, p); })]);
    }

    /* c2b: under a pick in a chat (or seat) -- a deleted pick said; this chat's own pick
     * with "Make it <model>'s usual" and "Back to <model>'s usual"; else what a pick here does */
    function pickNote(P, kind, name) {
        var pk = picks(P);
        if (!pk) return [];
        var out = [];
        var gone = (pk.gone || {})[kind];
        if (gone) out.push(L.warn(gone, { 'data-pp-pick-gone': kind }));
        var where = P.scope === 'seat' ? 'this seat' : 'this chat';
        var usual = usualOf(P, kind);
        var usualName = kind === 'persona' ? (usual ? nameOfPersona(P, usual) : '') : roleName(P, usual);
        var usualWords = kind === 'persona' ? (usual ? P.name + '\'s usual is ' + usualName + '.' : P.name + ' has no usual persona.')
            : P.name + '\'s usual role is ' + usualName + '.';
        var own = ownPick(P, kind);
        if (!own) {
            out.push(h('small', { class: 'pp-pick-note', 'data-pp-pick-note': kind,
                text: 'A pick here is for ' + where + ' only. ' + usualWords }));
            return out;
        }
        out.push(h('div', { class: 'pp-pick-note', 'data-pp-pick-note': kind }, [
            h('small', { text: 'Used in ' + where + ' only. ' + usualWords }),
            h('span', { class: 'mkp-acts' }, [
                btn('Make it ' + P.name + '\'s usual', { 'data-pp-make-usual': kind,
                    'aria-label': 'Make ' + name + ' ' + P.name + '\'s usual ' + kind + ' in every chat' },
                function () { A().makeUsual(P, kind, own, name); }),
                btn('Back to ' + P.name + '\'s usual', { class: 'mkp-btn mkp-ghost', 'data-pp-back-usual': kind },
                    function () { A().backToUsual(P, kind, own); })])]));
        return out;
    }
    function nameOfPersona(P, id) {
        var x = (P.pp.list || []).filter(function (y) { return y.id === id; })[0];
        return x ? x.name : id;
    }

    /* ---- New: Start blank, or Copy from a persona you have */
    function openForm(P) {
        P.pp.form = { name: '', from: '' };
        P.render();
        var n = P.find('[data-pp-name]');
        if (n) n.focus();
    }
    function form(P) {
        var f = P.pp.form;
        var name = h('input', { class: 'mkp-in', 'data-pp-name': '', maxlength: '60', autocomplete: 'off', 'aria-label': 'Name',
            placeholder: 'A name, like Banyan' });
        name.value = f.name;
        name.addEventListener('input', function () { f.name = name.value; });
        var from = h('select', { class: 'mkp-in', 'data-pp-copy-from': '', 'aria-label': 'Start from' },
            [h('option', { value: '', text: 'Start blank' })].concat(P.pp.list.map(function (x) {
                return h('option', { value: x.id, text: 'Copy from ' + x.name });
            })));
        from.value = f.from;
        from.addEventListener('change', function () { f.from = from.value; });
        var create = btn('Create', { class: 'mkp-btn mkp-yes', 'data-pp-create': '' }, function () { A().create(P, f); });
        name.addEventListener('keydown', function (e) { if (e.key === 'Enter') { e.preventDefault(); create.click(); } });
        return h('div', { class: 'mkp-ed', 'data-pp-form': '' }, [
            h('label', { class: 'mkp-sub', text: 'Name' }), name,
            h('label', { class: 'mkp-sub', text: 'Start from' }), from,
            f.error ? h('p', { class: 'mkp-warn', role: 'alert', 'data-pp-form-error': '' }, [h('span', { text: f.error })]) : null,
            h('div', { class: 'mkp-acts' }, [btn('Cancel', { 'data-pp-cancel': '' }, function () { P.pp.form = null; P.render(); }), create])]);
    }

    /* ---- one part's row: the switch, its source, its paths */
    function partRow(P, key, title, sub, sw, kids, attrs) {
        var head = h('div', { class: 'mkp-lh' }, [
            h('span', { class: 'mkp-lt' }, [h('b', { text: title, id: P.uid + '-l-' + key }), h('small', { 'data-mkp-sub': '', text: sub })]),
            sw === null ? null : h('button', { type: 'button', class: 'mkp-sw', role: 'switch', 'aria-checked': sw ? 'true' : 'false',
                'aria-label': title, 'data-mkp-switch': '', on: { click: function () { P.switchLayer(key); } } },
            [h('span', { class: 'mkp-tog', 'aria-hidden': 'true' })])]);
        var err = P.errors[key] ? h('p', { class: 'mkp-warn', role: 'alert', 'data-mkp-error': '' }, [h('span', { text: P.errors[key] })]) : null;
        return h('section', Object.assign({ class: 'mkp-l', 'data-mkp-layer': key, 'data-pp-part': key,
            'aria-labelledby': P.uid + '-l-' + key }, attrs || {}), [head].concat(kids, [err]));
    }
    function pathActs(P, path, what, folder) {
        var acts = [btn('Open', { 'data-pp-open': '', 'aria-label': 'Open ' + what + (folder ? ' in the Files panel' : ' in the editor') },
            function () { A().open(P, path, { folder: folder }); })];
        if (!isPhone()) {
            acts.push(btn('Show in folder', { 'data-pp-reveal': '', 'aria-label': 'Show ' + what + ' in the file manager' },
                function () { A().reveal(P, path, what); }));
        }
        var copy = btn('Copy path', { 'data-pp-copy': '', 'aria-label': 'Copy the path of ' + what }, function () { A().copyPath(P, path, copy, what); });
        acts.push(copy);
        return h('span', { class: 'pp-paths' }, acts);
    }
    function fileRow(P, p, kind) {
        var part = (p.parts || {})[kind] || {};
        var on = P.m()[kind].on;
        var usual = p.id === P.pp.bound;   // c2b: the counts read are the usual persona's
        var doc = usual ? P.docs[kind] || {} : {};
        var title = kind === 'soul' ? 'Soul' : 'Dreams';
        var what = kind === 'soul' ? 'Its character, in its own words' : 'What it hopes to do and get better at';
        var n = M.count(doc.text || '');
        var sub = what + ' · ' + (!usual ? (on ? 'on' : 'off') + ' · ' + p.name + '\'s file'
            : doc.failed ? 'Its ' + kind + ' could not be read just now' : !n ? (on ? 'on, but empty, so it adds nothing yet' : 'off, empty')
            : (on ? 'on' : 'off') + ' · ' + (n >= M.DOC_MAX ? M.countWords(n, M.DOC_MAX) : M.num(n) + ' characters'));
        var src = sourcePick(P, p, kind, part);
        var kids = [h('div', { class: 'pp-line' }, [h('label', { class: 'mkp-sub', text: title + ' comes from' }), src])];
        if (doc.failed) {   // a failed read is never "empty": said, with Try again (Open reads the file afresh)
            kids.push(h('p', { class: 'mkp-warn', role: 'alert', 'data-pp-doc-failed': kind }, [
                h('span', { text: 'Its ' + kind + ' could not be read just now, so its count is not shown. Nothing was changed.' }),
                btn('Try again', { 'data-mkp-doc-retry': kind, 'aria-label': 'Read its ' + kind + ' again' },
                    function () { P.readDoc(kind, true).then(function () { P.render(); }); })]));
        }
        var disk = usual && P.disk ? P.disk[kind] : '';   // persona d1: an outside edit, named on its row
        if (disk) kids.push(diskNote(kind, disk, part.path));
        if (part.state === 'source_gone') {
            kids.push(h('div', { class: 'mkp-warn', role: 'alert' }, [h('span', { 'data-pp-gone': '', text: part.notice }),
                btn('Make it its own', { class: 'mkp-btn mkp-yes', 'data-pp-own': '' }, function () { A().makeOwn(P, p, kind); })]));
        } else {
            if (part.source === 'shared') {
                kids.push(h('p', { class: 'mkp-info pp-shared', 'data-pp-shared': '' }, [h('span', { text: part.notice }),
                    btn('Make it its own', { 'data-pp-own': '' }, function () { A().makeOwn(P, p, kind); })]));
            } else if (part.notice) {
                kids.push(L.warn(part.notice));
            }
            kids.push(h('code', { class: 'pp-path', title: part.path, text: part.path }), pathActs(P, part.path, title));
        }
        var ai = doc.ai_edit;
        if (usual && ai && ai.undoable) {
            kids.push(h('p', { class: 'mkp-ai', 'data-mkp-ai-edit': kind }, [
                h('span', { text: P.name + ' changed its ' + kind + ' at ' + M.clock(ai.at) + '.' }),
                btn('Undo its change', { 'data-mkp-ai-undo': '' }, function () { P.undoAi(kind); })]));
        }
        var row = partRow(P, kind, title, sub, on, kids, part.path ? { 'data-pp-file': part.path } : null);
        markUnsaved(row);
        return row;
    }
    function diskNote(kind, how, path) {
        var file = kind === 'soul' ? 'SOUL.md' : 'DREAMS.md';
        var unsaved = !!(path && window.PersonaFiles && window.PersonaFiles.hasDraft(path));
        var words = how === 'deleted' ? file + ' was deleted from disk, so its ' + kind + ' adds nothing now.'
            : 'Updated from disk: ' + file + ' changed since this panel last read it.'
                + (unsaved ? ' Your unsaved words for it in the editor are kept; open it to see both.' : '');
        return h('p', { class: how === 'deleted' ? 'mkp-warn' : 'mkp-info', role: 'status', 'data-pp-disk': kind,
            'data-pp-disk-how': how }, [h('span', { text: words })]);
    }
    /* fix1 F3: a file with words the editor has not saved (kept over a reload too) */
    function markUnsaved(row) {
        var path = row.getAttribute('data-pp-file');
        var unsaved = !!(path && window.PersonaFiles && window.PersonaFiles.hasDraft(path));
        var tag = row.querySelector('[data-pp-unsaved]');
        if (unsaved && !tag) {
            var head = row.querySelector('.mkp-lt');
            if (head) head.insertBefore(h('span', { class: 'mkp-tag pp-unsaved', 'data-pp-unsaved': '', text: UNSAVED,
                title: 'Its file has words the editor has not saved. Open it to save them.' }), head.children[1] || null);
        } else if (!unsaved && tag) {
            tag.remove();
        }
    }
    document.addEventListener('hr:personaDraftChanged', function () {
        document.querySelectorAll('[data-pp] [data-pp-file]').forEach(markUnsaved);
    });
    function sourcePick(P, p, kind, part) {
        var others = P.pp.list.filter(function (x) { return x.id !== p.id; });
        var file = kind === 'soul' ? 'SOUL.md' : 'DREAMS.md';
        var cur = part.source === 'shared' ? 'shared:' + (part.with || '') : 'own';
        var opts = [h('option', { value: 'own', text: 'Own -- ' + p.name + '\'s ' + file })];
        if (others.length) {
            opts.push(h('optgroup', { label: 'One file, edits show in both' }, others.map(function (x) {
                return h('option', { value: 'shared:' + x.id, text: 'Shared with ' + x.name });
            })));
            opts.push(h('optgroup', { label: 'Copied once, then its own' }, others.map(function (x) {
                return h('option', { value: 'copy:' + x.id, text: 'Copy of ' + x.name });
            })));
        }
        if (part.source === 'shared' && !others.some(function (x) { return x.id === part.with; })) {
            opts.push(h('option', { value: cur, text: 'Shared with ' + (part.with || 'a persona that is gone') }));
        }
        var sel = h('select', { class: 'mkp-in', 'data-pp-src': '', 'aria-label': (kind === 'soul' ? 'Soul' : 'Dreams') + ' comes from' }, opts);
        sel.value = cur;
        sel.addEventListener('change', function () {
            var v = sel.value;
            sel.value = cur;
            A().setSource(P, p, kind, v);
        });
        return sel;
    }

    /* ---- personality: the library pick (the project's wins inside the project) */
    function persList(P) {
        var list = (P.pp.pers || []).slice();
        (P.lib.list || []).forEach(function (y) {   // the old library: kept until its move, never hidden
            if (!list.some(function (x) { return x.id === y.id; })) list.push({ id: y.id, name: y.name, source: 'old', path: '' });
        });
        return list;
    }
    function badge(src) {
        if (src === 'project') return h('span', { class: 'mkp-tag', 'data-pp-badge': 'project', text: 'This project' });
        if (src === 'builtin') return h('span', { class: 'mkp-tag', 'data-pp-badge': 'builtin', text: 'Built in -- read only' });
        return null;
    }
    function persRow(P) {
        var layer = P.m().personality;
        var list = persList(P);
        var x = list.filter(function (y) { return y.id === layer.id; })[0] || null;
        var sel = h('select', { class: 'mkp-in', 'data-pp-pers': '', 'aria-label': 'Personality' },
            [h('option', { value: '', text: 'None -- no personality is added' })].concat(list.map(function (y) {
                return h('option', { value: y.id, text: y.name + (y.source === 'project' ? ' (this project)' : '') });
            })));
        sel.value = x ? x.id : '';
        sel.addEventListener('change', function () { A().pickPers(P, sel.value, list); });
        var kids = [h('div', { class: 'pp-line' }, [sel, x ? badge(x.source) : null])];
        var libErr = P.pp.persError || (P.lib && P.lib.error) || '';
        if (libErr) {   // b2 cont2: the library's own sentence on its row; the rest stays usable
            kids.push(h('div', { class: 'mkp-warn', role: 'alert' }, [h('span', { 'data-mkp-lib-error': '', text: libErr }),
                btn('Try again', { 'data-mkp-lib-retry': '' }, function () {
                    Promise.all([load(P), P.reloadLib(true)]).then(function () { P.render(); });
                })]));
        } else if (layer.id && !x) {
            kids.push(L.warn('The personality it used was deleted, so none is added. Pick another, or switch this off.'));
        }
        if (x && x.locked) {
            kids.push(h('small', { class: 'mkp-src', 'data-pp-locked': '', text: 'Locked: it cannot be edited or deleted until '
                + 'you unlock it.' }));
        }
        if (x && x.path) kids.push(h('code', { class: 'pp-path', title: x.path, text: x.path }), pathActs(P, x.path, x.name));
        var acts = [btn('New personality', { 'data-pp-pers-new': '' }, function () { A().newEntry(P, 'personalities'); })];
        if (x) {   // persona d1: Duplicate any; Rename the person's own unlocked file
            acts.push(btn('Duplicate', { 'data-pp-pers-dup': x.id, 'aria-label': 'Duplicate ' + x.name },
                function () { A().dupEntry(P, 'personalities', x); }));
        }
        if (x && x.source === 'user' && !x.locked) {
            acts.push(btn('Rename', { 'data-pp-rename-open': 'personalities', 'aria-label': 'Rename ' + x.name },
                function () { A().startRename(P, 'personalities', x); }));
        }
        if (x && (x.source === 'user')) {   // the person's own file: Lock / Unlock and Delete (a project's or a built-in: neither)
            acts.push(btn(x.locked ? 'Unlock' : 'Lock', { class: 'mkp-btn mkp-ghost', 'data-pp-pers-lock': x.id,
                'aria-pressed': x.locked ? 'true' : 'false', 'aria-label': (x.locked ? 'Unlock ' : 'Lock ') + x.name },
            function () { A().lockPers(P, x); }));
            acts.push(btn('Delete', { class: 'mkp-btn mkp-ghost', 'data-pp-pers-delete': x.id, 'aria-label': 'Delete ' + x.name },
                function () { P.pp.confirm = 'pers:' + x.id; P.render(); }));
        }
        kids.push(h('div', { class: 'mkp-acts' }, acts));
        if (x && P.pp.confirm === 'pers:' + x.id) {
            kids.push(h('div', { class: 'mkp-confirm', role: 'alertdialog', 'aria-label': 'Delete ' + x.name }, [
                h('span', { text: 'Delete ' + x.name + '? Its file goes to the trash in your HyperRelay folder, and a model '
                    + 'that uses it stops adding it. Undo brings it back.' }),
                btn('Delete', { class: 'mkp-btn mkp-danger', 'data-mkp-confirm-yes': '' }, function () { A().deleteEntry(P, 'personalities', x); }),
                btn('Keep it', { 'data-mkp-confirm-no': '' }, function () { P.pp.confirm = null; P.render(); })]));
        }
        var rn = P.pp.rename;
        if (x && rn && rn.kind === 'personalities' && rn.id === x.id) kids.push(A().renameForm(P, 'personalities', x));
        if (P.pp.entry && P.pp.entry.kind === 'personalities') kids.push(A().entryForm(P));
        var sub = (layer.on ? 'On' : 'Off') + ' · ' + (x ? x.name : 'none picked') + ' · how it talks';
        return partRow(P, 'personality', 'Personality', sub, layer.on, kids);
    }

    /* ---- role: what it does. The role files (role_catalogue.py, the list Settings > Roles
     * shows), then the old store's roles the move has not brought in yet (c2b) */
    function roleList(P) {
        var out = [];
        var seen = {};
        (P.pp.roles || []).concat(P.pp.oldRoles || []).forEach(function (r) {
            if (seen[r.id] || LOCKED_ROLES.indexOf(r.id) !== -1) return;
            seen[r.id] = true;
            out.push({ id: r.id, name: r.name || r.id, source: r.source, path: r.path || '', readOnly: !!r.read_only });
        });
        return out;
    }
    function roleName(P, id) {
        if (!id || LOCKED_ROLES.indexOf(id) !== -1) return 'no role';
        var r = roleList(P).filter(function (x) { return x.id === id; })[0];
        return r ? r.name : id;
    }
    function roleRow(P) {
        var on = P.m().role.on;
        var list = roleList(P);
        var cur = inForce(P, 'role');
        var x = list.filter(function (r) { return r.id === cur; })[0] || null;
        var groups = [['builtin', 'Built in, read only'], ['user', 'Your roles'], ['project', 'This project'], ['old', 'Not moved yet']];
        var opts = [h('option', { value: 'default', text: NO_ROLE })];
        groups.forEach(function (g) {
            var rows = list.filter(function (r) { return r.source === g[0]; });
            if (rows.length) opts.push(h('optgroup', { label: g[1] }, rows.map(function (r) { return h('option', { value: r.id, text: r.name }); })));
        });
        if (cur !== 'default' && !x) opts.push(h('option', { value: cur, text: cur + ' (not found)' }));
        var sel = h('select', { class: 'mkp-in', 'data-pp-role': '', 'aria-label': 'Role' }, opts);
        sel.value = cur;
        sel.addEventListener('change', function () {
            var v = sel.value;
            A().pickRole(P, v, v === 'default' ? 'No role' : roleName(P, v));   // c2b: the scope decides
        });
        var kids = [h('div', { class: 'pp-line' }, [sel, x ? badge(x.source) : null])].concat(pickNote(P, 'role', x ? x.name : 'no role'));
        if (cur !== 'default') {
            var models = (window._cachedAgents || []).filter(function (a) { return a && a.role_id === cur; }).map(function (a) { return a.name || a.id; });
            kids.push(h('small', { class: 'pp-used', 'data-pp-role-used': '', text: usedWords(models, chatsWords(P, 'role', cur)) }));
        }
        if (x && x.path) kids.push(h('code', { class: 'pp-path', title: x.path, text: x.path }), pathActs(P, x.path, x.name));
        if (P.pp.rolesError) {
            kids.push(h('div', { class: 'mkp-warn', role: 'alert' }, [h('span', { 'data-pp-roles-error': '', text: P.pp.rolesError }),
                btn('Try again', { 'data-pp-roles-retry': '' }, function () { load(P).then(function () { P.render(); }); })]));
        }
        // Settings' Roles stay one click away, whichever role is picked (the old row's Manage roles)
        var acts = [btn('New role', { 'data-pp-role-new': '' }, function () { A().newEntry(P, 'roles'); }),
            btn('Manage roles', { 'data-mkp-manage-roles': '' }, function () { P.manageRoles(); })];
        kids.push(h('div', { class: 'mkp-acts' }, acts));
        if (P.pp.entry && P.pp.entry.kind === 'roles') kids.push(A().entryForm(P));
        kids.push(h('p', { class: 'mkp-info', text: (picks(P) ? '' : 'The role is ' + P.name + '\'s in every chat. ')
            + 'A built-in role is kept up to date by HyperRelay: Open it and Duplicate to edit makes your own copy.' }));
        return partRow(P, 'role', 'Role', ROLE_WORDS + ' ' + (on ? 'On' : 'Off') + ' · ' + (x ? x.name : NO_ROLE), on, kids);
    }

    /* ---- diary: the folder it writes to (the persona's diary/ unless another is picked) */
    function diaryRow(P, p) {
        var row = L.diary(P);
        row.setAttribute('data-pp-part', 'diary');
        var folder = (P.diary && P.diary.folder) || (p && p.parts && p.parts.diary ? p.parts.diary.path : '');
        if (folder) {
            var head = row.querySelector('.mkp-lh');
            var extra = h('div', { class: 'pp-diary-paths' }, [h('code', { class: 'pp-path', title: folder, text: folder }),
                pathActs(P, folder, 'the diary', true)]);
            if (head && head.nextSibling) row.insertBefore(extra, head.nextSibling);
            else row.appendChild(extra);
        }
        return row;
    }

    window.MakeupPersona = { load: load, render: render, current: current, roleList: roleList, persList: persList,
        inForce: inForce, ownPick: ownPick, ROLE_WORDS: ROLE_WORDS, NO_ROLE: NO_ROLE, isPhone: isPhone };
})();
