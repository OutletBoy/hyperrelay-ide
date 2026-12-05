/**
 * Settings > Roles (persona c2b) -- the role files, the same list as the Persona panel.
 *
 * GET /api/roles ``library`` (server/engine_rebuild/persona/role_catalogue.py) is the list:
 * the built-in roles (read only: Open shows them, Duplicate to edit makes the person's own
 * copy), the person's own (<home>/roles/<id>.md), this project's (.hyperrelay-shared/roles/)
 * and, until the move brings them in, the old store's roles no file has ("Not moved yet").
 * Nothing here reads roles.json's ``roles``. Every write goes to the persona routes
 * (server/routes/persona.py): POST /api/persona/roles {name, text} makes a file,
 * /roles/<id>/duplicate copies one, /roles/<id>/delete moves one to the trash (Undo through
 * /api/persona/undo), /reveal shows one in the file manager. A role is edited as its file,
 * in the editor (window.PersonaFiles.openInEditor). Settings closes before a file opens.
 *
 * persona-c2b fix1 -- nothing the old screen had is gone: every row shows its role's icon in
 * its colour (``icon`` / ``color`` on each library entry), and a role of the person's own has
 * "Icon and colour": the old screen's choices (GET /api/roles ``looks``), a pick saved in the
 * role file's front matter at once (POST /api/persona/roles/<id> {icon, color}) with Undo on
 * the row; a built-in's and the project's are read only. "Change history" shows the old
 * roles store's record (GET /api/roles/audit), closed until asked.
 *
 * persona-c2b fix2 -- a "Not moved yet" row (the old store's, e.g. after the move's Undo) has
 * Open (its words in the row, read only: GET /api/persona/roles/<id>/old), "Move into your roles folder"
 * (POST /api/persona/roles/<id>/bring: that one role, a file now, with Undo) and Delete (asks
 * first; POST .../delete {"source": "old"}, with Undo). A role switched off is listed too
 * (GET /api/roles ``library_off``), Off, with a switch on the person's own and old rows
 * (POST /api/persona/roles/<id>/switch {on}); an off role is left out of every role picker.
 *
 * Guide: docs/Master-Project-Guide/rebuild/frontend/settings-dialog.md (Roles).
 */

(function () {
    'use strict';

    var GROUPS = [
        ['builtin', 'Built in -- read only', 'Inside the app. Open one to read it; Duplicate to edit makes your own copy.'],
        ['user', 'Your roles', 'Files in your roles folder, for every project.'],
        ['project', "This project's", 'Kept with this project in .hyperrelay-shared/roles, shared through its git.'],
        ['old', 'Not moved yet', 'Made in the old roles screen; read from there until they move to files.']
    ];
    var BADGE = { builtin: 'Built in', user: 'Yours', project: "This project's", old: 'Not moved yet' };
    var NOT_MOVED = 'Not in your roles folder yet: it moves there the next time HyperRelay starts.';
    var UNDONE = 'You undid the move, so this role stays in the old roles store until you move it into your roles folder.';
    var UNREACHABLE = 'HyperRelay could not be reached. Check the connection and try again.';
    var USUAL_ICON = 'fa-robot';
    var HISTORY_WORDS = 'Roles made, changed and deleted in the old roles screen, newest first. '
        + 'Edits inside a role file are not recorded here.';
    var DID = { create: 'Made', update: 'Changed', delete: 'Deleted', prompt_update: 'Changed the words of' };
    var OFF_WORDS = 'Off: left out of the role pickers until you switch it on.';

    function h(tag, attrs, kids) {
        var n = document.createElement(tag);
        Object.keys(attrs || {}).forEach(function (k) {
            var v = attrs[k];
            if (v === null || v === undefined || v === false) return;
            if (k === 'text') n.textContent = v;
            else if (k === 'class') n.className = v;
            else if (k === 'on') Object.keys(v).forEach(function (e) { n.addEventListener(e, v[e]); });
            else n.setAttribute(k, v === true ? '' : String(v));
        });
        (kids || []).forEach(function (c) { if (c) n.appendChild(typeof c === 'string' ? document.createTextNode(c) : c); });
        return n;
    }
    function call(url, method, body) {
        var o = { method: method || 'GET', headers: { 'Content-Type': 'application/json' }, cache: 'no-store' };
        if (body !== undefined) o.body = JSON.stringify(body);
        return fetch(url, o).then(function (r) {
            return r.json().catch(function () { return {}; }).then(function (d) {
                return { ok: r.ok && d.ok !== false && !d.error, data: d, error: d.error || '' };
            });
        }, function () { return { ok: false, data: {}, error: UNREACHABLE }; });
    }
    function phone() { return !!(window.PhoneShell && typeof window.PhoneShell.isPhone === 'function' && window.PhoneShell.isPhone()); }
    function btn(text, attrs, fn) {
        var a = Object.assign({ type: 'button', class: 'pl-btn', text: text }, attrs || {});
        a.on = { click: function (e) { e.preventDefault(); fn(e); } };
        return h('button', a);
    }
    function enc(s) { return encodeURIComponent(s); }
    function closeSettings() {
        if (window.settingsModal && typeof window.settingsModal.close === 'function') window.settingsModal.close();
    }
    function changed(id) {
        document.dispatchEvent(new CustomEvent('hr:personaLibraryChanged', { detail: { kind: 'roles', id: id } }));
        if (window.PersonaRoots && typeof window.PersonaRoots.refresh === 'function') window.PersonaRoots.refresh();
    }
    function open(path, opts) {
        if (!path || !window.PersonaFiles) return Promise.resolve(false);
        closeSettings();
        return window.PersonaFiles.openInEditor(path, opts || {});
    }
    function plural(n, one) { return n + ' ' + one + (n === 1 ? '' : 's'); }

    /* ---- fix1: a role's icon in its colour; the pickers; the change history ---- */
    function colourOf(st, color) {
        var c = ((st.looks && st.looks.colors) || []).filter(function (x) { return x.color === color; })[0];
        return c || null;
    }
    function iconOf(st, e) {
        var icon = e.icon || USUAL_ICON;
        var n = h('i', { class: 'fa-solid ' + icon + ' rl-icon', 'aria-hidden': 'true', 'data-rl-icon': icon });
        var c = colourOf(st, e.color);
        if (c) n.style.color = c.hex;
        return n;
    }
    function labelOf(list, key, value) {
        var x = (list || []).filter(function (y) { return y[key] === value; })[0];
        return x ? x.label : value;
    }

    /* The pickers of one role of the person's own: a pick sends only the line it changes (two
     * quick picks, or another device's pick of the other line, are never overwritten), is said
     * on the row with Undo (the line's value before), and a refusal is said there. */
    function saveLooks(st, e, key, value, done, say, repaint) {
        var was = e[key] || '';
        var want = {};
        want[key] = value;
        say('');
        call('/api/persona/roles/' + enc(e.id), 'POST', want).then(function (r) {
            if (!r.ok || !r.data.entry) { say(r.error || 'It could not be saved just now. Try again.'); return; }
            e[key] = r.data.entry[key] || '';
            st.lookDone = done ? { id: e.id, text: done, key: key, was: was } : null;
            changed(e.id);
            repaint();
        });
    }

    function lookPanel(st, e, say, repaint) {
        var who = e.name || e.id;
        function pick(key, value, words) { saveLooks(st, e, key, value, words, say, repaint); }
        var icon = e.icon || USUAL_ICON;
        var icons = st.looks.icons.map(function (it) {
            var on = it.icon === icon;
            return btn('', { class: 'pl-btn rl-pick', 'data-rl-pick-icon': it.icon, 'aria-label': it.label,
                title: it.label, 'aria-pressed': on ? 'true' : 'false' }, function () {
                if (!on) pick('icon', it.icon, who + "'s icon is now " + it.label + '.');
            });
        });
        icons.forEach(function (b, i) { b.appendChild(h('i', { class: 'fa-solid ' + st.looks.icons[i].icon, 'aria-hidden': 'true' })); });
        var colors = st.looks.colors.map(function (c) {
            var on = c.color === e.color;
            var b = btn('', { class: 'pl-btn rl-pick', 'data-rl-pick-color': c.color, 'aria-label': c.label,
                title: c.label, 'aria-pressed': on ? 'true' : 'false' }, function () {
                if (!on) pick('color', c.color, who + "'s colour is now " + c.label + '.');
            });
            var dot = h('span', { class: 'rl-swatch', 'aria-hidden': 'true' });
            dot.style.background = c.hex;
            b.appendChild(dot);
            if (on) b.appendChild(h('i', { class: 'fa-solid fa-check rl-on', 'aria-hidden': 'true' }));
            return b;
        });
        return h('div', { class: 'rl-looks', id: 'rl-looks-' + e.id, 'data-rl-looks': '' }, [
            h('p', { class: 'pl-sub', text: 'Icon' }),
            h('div', { class: 'rl-picks', role: 'group', 'aria-label': 'Icon for ' + who }, icons),
            h('p', { class: 'pl-sub', text: 'Colour' }),
            h('div', { class: 'rl-picks', role: 'group', 'aria-label': 'Colour for ' + who }, colors),
            h('p', { class: 'pl-words', text: 'A pick is saved in the role file at once.' })]);
    }

    function lookDone(st, e, say, repaint) {
        var d = st.lookDone;
        return h('p', { class: 'pl-done', role: 'status', 'data-rl-look-done': '' }, [
            h('span', { text: d.text }),
            btn('Undo', { 'data-rl-look-undo': '', 'aria-label': 'Undo: ' + d.text }, function () {
                saveLooks(st, e, d.key, d.was, '', say, repaint);
            })]);
    }

    /* "Change history": the old roles store's record, read each time it is opened. */
    function history(st, repaint) {
        function read() {
            st.audit = { state: 'loading' };
            repaint();
            call('/api/roles/audit').then(function (r) {
                if (!st.audit) return;   // closed while it was read
                st.audit = r.ok ? { state: 'ok', entries: (Array.isArray(r.data.entries) ? r.data.entries : [])
                    .filter(function (x) { return x && typeof x === 'object'; }) }
                    : { state: 'error', error: r.error };
                repaint();
            });
        }
        var open = !!st.audit;
        var kids = [h('h4', { class: 'pl-sub', text: 'Change history' }), h('p', { class: 'pl-words', text: HISTORY_WORDS }),
            h('div', { class: 'pl-acts' }, [btn(open ? 'Hide change history' : 'Show change history',
                { 'data-rl-audit-toggle': '', 'aria-expanded': open ? 'true' : 'false', 'aria-controls': 'rl-audit' },
                function () { if (st.audit) { st.audit = null; repaint(); } else read(); })])];
        var a = st.audit;
        if (a && a.state === 'loading') kids.push(h('p', { class: 'pl-words', id: 'rl-audit', text: 'Reading the history...' }));
        if (a && a.state === 'error') kids.push(h('p', { class: 'pl-warn', role: 'alert', id: 'rl-audit', 'data-rl-audit-error': '' }, [
            'The history could not be read. ' + (a.error || '') + ' ', btn('Try again', { 'data-rl-audit-retry': '' }, read)]));
        if (a && a.state === 'ok' && !a.entries.length) kids.push(h('p', { class: 'pl-words', id: 'rl-audit',
            'data-rl-audit-empty': '', text: 'No role changes recorded yet.' }));
        if (a && a.state === 'ok' && a.entries.length) kids.push(h('ol', { class: 'rl-audit', id: 'rl-audit',
            'data-rl-audit': '' }, a.entries.map(historyRow)));
        return h('section', { class: 'rl-group rl-history', 'aria-label': 'Change history' }, kids);
    }

    function historyRow(x) {
        var when = x && x.ts ? new Date(x.ts) : null;
        var said = when && !isNaN(when.getTime()) ? when.toLocaleString() : 'At a time not recorded';
        var who = x.actor === 'ai' ? 'by the AI' : (!x.actor || x.actor === 'user' ? 'by you' : 'by ' + x.actor);
        var what = (DID[x.action] || 'Changed') + ' ' + (x.role_id || 'a role') + ' ' + who + (x.reason ? ' -- ' + x.reason : '');
        return h('li', { class: 'rl-audit-row', 'data-rl-audit-row': '' }, [
            h('time', { class: 'rl-when', datetime: x.ts || null, text: said }), h('span', { text: what })]);
    }

    /* "Used by: Claude, 2 chats" -- the models whose usual role it is (the roster) and the
     * chats that picked it (GET /api/roles chats_using); the Persona panel says it the same way. */
    function usedBy(id, chats) {
        var bits = (window._cachedAgents || []).filter(function (a) { return a && a.role_id === id; })
            .map(function (a) { return a.name || a.id; });
        var n = (chats && chats.role && chats.role[id]) || 0;
        if (n) bits.push(plural(n, 'chat'));
        return bits.length ? 'Used by: ' + bits.join(', ') : '';
    }

    function render(container) {
        if (!container) return;
        var st = { list: null, error: '', done: null, newOpen: false, confirm: '', says: {},
            looks: null, look: '', lookDone: null, audit: null, oldWords: {}, busy: {} };
        var root = h('div', { class: 'pl rl', 'data-rl': '', 'data-rl-ready': '0' });
        container.textContent = '';
        container.appendChild(root);

        function load() {
            return call('/api/roles').then(function (r) {
                st.error = r.ok ? '' : (r.error || 'Try again.');
                if (r.ok) {
                    // fix2: the roles switched off are listed too, Off, in their place by name
                    st.list = (Array.isArray(r.data.library) ? r.data.library : [])
                        .concat(Array.isArray(r.data.library_off) ? r.data.library_off : [])
                        .filter(function (e) { return e && typeof e === 'object' && e.id; })
                        .sort(function (a, b) {
                            var x = String(a.name || a.id).toLowerCase(), y = String(b.name || b.id).toLowerCase();
                            return x < y ? -1 : x > y ? 1 : (a.id < b.id ? -1 : a.id > b.id ? 1 : 0);
                        });
                    st.words = r.data.builtin_words || 'Built-in role -- read only. Duplicate to edit.';
                    st.move = r.data.move_state || '';
                    st.chats = r.data.chats_using || {};
                    st.looks = r.data.looks && Array.isArray(r.data.looks.icons) ? r.data.looks : null;
                }
                paint();
            });
        }

        /* A redraw keeps the keyboard where it was: the focused control's row and its
         * data-rl-* attribute name it again once the row is drawn anew. */
        function focusKey() {
            var n = document.activeElement;
            if (!n || !root.contains(n)) return '';
            var a = Array.prototype.filter.call(n.attributes, function (x) { return x.name.indexOf('data-rl-') === 0; })[0];
            if (!a) return '';
            var r = n.closest('[data-rl-row]');
            return (r ? '[data-rl-row="' + r.getAttribute('data-rl-row') + '"] ' : '') + '[' + a.name + (a.value ? '="' + a.value + '"' : '') + ']';
        }

        function paint() {
            var key = focusKey();
            draw();
            var n = key ? root.querySelector(key) : null;
            if (n) n.focus({ preventScroll: true });
        }

        function draw() {
            root.textContent = '';
            root.appendChild(h('h3', { class: 'pl-title', text: 'Roles' }));
            root.appendChild(h('p', { class: 'pl-lead', text: 'A role is the job a model does in a chat -- reviewer, '
                + 'worker, your own. Each one is a text file; open it to read or edit it. Pick a role for a '
                + 'model or a chat in the Persona part of the model panel.' }));
            if (st.error) {
                root.appendChild(h('p', { class: 'pl-warn', role: 'alert', 'data-rl-error': '' }, [
                    'The roles could not be read. ' + st.error + ' ',
                    btn('Try again', { 'data-rl-retry': '' }, load)]));
                root.setAttribute('data-rl-ready', '1');
                return;
            }
            if (!st.list) { root.appendChild(h('p', { class: 'pl-words', text: 'Reading the roles...' })); return; }
            if (st.done) root.appendChild(doneLine());
            root.appendChild(newRole());
            GROUPS.forEach(function (g) {
                var rows = st.list.filter(function (e) { return e.source === g[0]; });
                if (!rows.length) return;
                root.appendChild(h('section', { class: 'rl-group', 'data-rl-group': g[0], 'aria-label': g[1] }, [
                    h('h4', { class: 'pl-sub', text: g[1] }),
                    h('p', { class: 'pl-words', text: g[2] }),
                    h('div', { class: 'pl-rows' }, rows.map(row))]));
            });
            root.appendChild(history(st, paint));
            root.setAttribute('data-rl-ready', '1');
        }

        function doneLine() {
            return h('p', { class: 'pl-done', role: 'status', 'data-rl-done': '' }, [
                h('span', { text: st.done.text }),
                st.done.undo ? btn('Undo', { 'data-rl-undo': '', 'aria-label': 'Undo: ' + st.done.text }, function () {
                    var token = st.done.undo;
                    st.done = null;
                    call('/api/persona/undo', 'POST', { undo: token }).then(function (r) {
                        st.done = r.ok ? null : { text: r.error || 'It could not be undone just now.' };
                        if (r.ok) changed(r.data.entry && r.data.entry.id);
                        load();
                    });
                }) : null]);
        }

        function newRole() {
            if (!st.newOpen) return h('div', { class: 'pl-acts' }, [btn('New role', { 'data-rl-new': '' }, function () {
                st.newOpen = true; paint();
                var input = root.querySelector('[data-rl-new-name]');
                if (input) input.focus();
            })]);
            var err = h('p', { class: 'pl-error', role: 'alert', 'data-rl-new-error': '', hidden: true });
            var input = h('input', { class: 'pl-in', type: 'text', maxlength: '80', 'data-rl-new-name': '',
                'aria-label': 'New role name', placeholder: 'Name, e.g. Test writer' });
            function create() {
                var name = input.value.trim();
                if (!name) { err.textContent = 'Give the role a name first.'; err.hidden = false; input.focus(); return; }
                err.hidden = true;
                call('/api/persona/roles', 'POST', { name: name, text: '' }).then(function (r) {
                    if (!r.ok || !r.data.entry) {
                        err.textContent = r.error || 'The role could not be made just now. Try again.';
                        err.hidden = false;
                        return;
                    }
                    st.newOpen = false;
                    changed(r.data.entry.id);
                    open(r.data.entry.path, { notice: '' });
                });
            }
            input.addEventListener('keydown', function (e) { if (e.key === 'Enter') { e.preventDefault(); create(); } });
            return h('div', { class: 'pl-form', 'data-rl-new-form': '' }, [
                h('label', { class: 'pl-sub', text: 'New role' }), input,
                h('div', { class: 'pl-acts' }, [
                    btn('Create and open', { class: 'pl-btn pl-yes', 'data-rl-create': '' }, create),
                    btn('Cancel', { 'data-rl-new-cancel': '' }, function () { st.newOpen = false; paint(); })]),
                err]);
        }

        function row(e) {
            var said = h('p', { class: 'pl-error', role: 'alert', 'data-rl-say': '', hidden: !st.says[e.id] },
                [st.says[e.id] || '']);
            function say(text) { st.says[e.id] = text; said.textContent = text; said.hidden = !text; }
            var off = e.enabled === false;
            var head = h('div', { class: 'pl-head' }, [iconOf(st, e), h('strong', { text: e.name || e.id }),
                h('span', { class: 'pl-badge', text: BADGE[e.source] || e.source }),
                off ? h('span', { class: 'pl-badge rl-off', 'data-rl-off': '', text: 'Off' }) : null,
                e.torn ? h('span', { class: 'pl-badge rl-torn', 'data-rl-torn': '', text: 'Needs repair' }) : null,
                canSwitch(e) ? switchOf(e, say) : null]);
            var kids = [head];
            if (e.description) kids.push(h('p', { class: 'pl-words', 'data-rl-desc': '', text: e.description }));
            if (e.source === 'builtin') kids.push(h('p', { class: 'pl-words', 'data-rl-words': '', text: st.words }));
            if (e.source === 'old') kids.push(h('p', { class: 'pl-words', 'data-rl-words': '', text: st.move === 'undone' ? UNDONE : NOT_MOVED }));
            if (off) kids.push(h('p', { class: 'pl-words', 'data-rl-off-words': '', text: OFF_WORDS }));
            if (e.torn) kids.push(h('p', { class: 'pl-words', text: "Its header (---) never closes. Open it and add the closing --- line." }));
            var used = usedBy(e.id, st.chats);
            if (used) kids.push(h('p', { class: 'pl-words', 'data-rl-used': '', text: used }));
            if (st.confirm === e.id) kids.push(confirmRow(e, say));
            else kids.push(h('div', { class: 'pl-acts' }, e.source === 'old' ? oldActions(e, say) : actions(e, say)));
            if (e.source === 'old' && st.oldWords[e.id]) kids.push(oldWords(e));
            if (st.look === e.id && canLook(e)) kids.push(lookPanel(st, e, say, paint));
            if (st.lookDone && st.lookDone.id === e.id) kids.push(lookDone(st, e, say, paint));
            kids.push(said);
            return h('div', { class: 'pl-row rl-row', 'data-rl-row': e.id, 'data-rl-source': e.source }, kids);
        }

        function actions(e, say) {
            var acts = [btn(e.source === 'builtin' ? 'Open (read only)' : 'Open', { 'data-rl-open': '' }, function () { open(e.path); })];
            acts.push(btn(e.source === 'builtin' ? 'Duplicate to edit' : 'Duplicate', { 'data-rl-dup': '' }, function () {
                say('');
                call('/api/persona/roles/' + enc(e.id) + '/duplicate', 'POST', {}).then(function (r) {
                    if (!r.ok || !r.data.entry) { say(r.error || 'It could not be duplicated just now. Try again.'); return; }
                    var made = r.data.entry;
                    changed(made.id);
                    open(made.path, { notice: '', copy: { name: made.name, id: made.id, kind: 'roles' } });
                });
            }));
            if (e.source !== 'builtin' && !phone()) acts.push(btn('Show in folder', { 'data-rl-reveal': '' }, function () {
                say('');
                call('/api/persona/reveal', 'POST', { path: e.path }).then(function (r) {
                    if (!r.ok) say(r.error || 'The file manager could not be opened. The file is at ' + e.path + '.');
                });
            }));
            if (canLook(e)) acts.push(btn('Icon and colour', { 'data-rl-look': '', 'aria-expanded': st.look === e.id ? 'true' : 'false',
                'aria-controls': 'rl-looks-' + e.id }, function () { st.look = st.look === e.id ? '' : e.id; paint(); }));
            if (e.source === 'user') acts.push(btn('Delete', { 'data-rl-delete': '' }, function () { st.confirm = e.id; paint(); }));
            return acts;
        }

        /* Only a role of the person's own, whole, has the pickers: a built-in is read only, the
         * project's is the team's file (Open it to change it), a torn one is mended first. */
        function canLook(e) { return !!st.looks && e.source === 'user' && !e.torn; }

        /* fix2: a "Not moved yet" row -- the old roles store's role, read from there. */
        function oldActions(e, say) {
            var shown = !!st.oldWords[e.id];
            return [
                btn(shown ? 'Hide its words' : 'Open (read only)', { 'data-rl-open': '', 'aria-expanded': shown ? 'true' : 'false',
                    'aria-controls': 'rl-old-words-' + e.id }, function () { readOld(e, say); }),
                btn('Move into your roles folder', { 'data-rl-bring': '' }, function () { bring(e, say); }),
                btn('Delete', { 'data-rl-delete': '' }, function () { st.confirm = e.id; paint(); })];
        }
        function readOld(e, say) {
            if (st.oldWords[e.id]) { delete st.oldWords[e.id]; paint(); return; }
            say('');
            st.oldWords[e.id] = { state: 'loading' };
            paint();
            call('/api/persona/roles/' + enc(e.id) + '/old').then(function (r) {
                if (!st.oldWords[e.id]) return;   // closed while it was read
                var text = r.data.entry && r.data.entry.text;
                st.oldWords[e.id] = r.ok ? { state: 'ok', text: typeof text === 'string' ? text : '' }
                    : { state: 'error', error: r.error || 'Its words could not be read just now. Try again.' };
                paint();
            });
        }
        function oldWords(e) {
            var w = st.oldWords[e.id];
            var id = 'rl-old-words-' + e.id;
            if (w.state === 'loading') return h('p', { class: 'pl-words', id: id, text: 'Reading its words...' });
            if (w.state === 'error') return h('p', { class: 'pl-warn', role: 'alert', id: id }, [w.error]);
            if (!w.text.trim()) return h('p', { class: 'pl-words', id: id, 'data-rl-old-words': '', text: 'This role has no words yet.' });
            return h('pre', { class: 'rl-old-words', id: id, 'data-rl-old-words': '', tabindex: '0',
                'aria-label': 'The words of ' + (e.name || e.id) + ', read only', text: w.text });
        }
        function bring(e, say) {
            if (st.busy[e.id]) return;
            st.busy[e.id] = true;
            say('');
            call('/api/persona/roles/' + enc(e.id) + '/bring', 'POST', {}).then(function (r) {
                delete st.busy[e.id];
                if (!r.ok || !r.data.entry) { say(r.error || 'It could not be moved just now. Try again.'); return; }
                delete st.oldWords[e.id];
                st.done = { text: (e.name || e.id) + ' is in your roles folder now, as ' + (r.data.entry.name || r.data.entry.id) + '.',
                    undo: r.data.undo };
                changed(r.data.entry.id);
                load();
            });
        }

        /* fix2: the Off switch -- the person's own roles and the old store's. A built-in is
         * read only; a project role's file is the team's (Open it to change it). */
        function canSwitch(e) { return (e.source === 'user' || e.source === 'old') && !e.torn; }
        function switchOf(e, say) {
            var on = e.enabled !== false;
            var who = e.name || e.id;
            var b = btn('', { class: 'pl-btn rl-switch', role: 'switch', 'aria-checked': on ? 'true' : 'false',
                'data-rl-switch': '', 'aria-label': 'Offer ' + who + ' in the role pickers',
                title: on ? 'On: offered in the role pickers' : 'Off: left out of the role pickers' }, function () {
                if (st.busy[e.id]) return;
                st.busy[e.id] = true;
                say('');
                call('/api/persona/roles/' + enc(e.id) + '/switch', 'POST', { on: !on }).then(function (r) {
                    delete st.busy[e.id];
                    if (!r.ok) { say(r.error || 'It could not be switched just now. Try again.'); return; }
                    e.enabled = !on;
                    changed(e.id);
                    paint();
                });
            });
            b.appendChild(h('span', { class: 'rl-track', 'aria-hidden': 'true' }, [h('span', { class: 'rl-knob' })]));
            b.appendChild(h('span', { class: 'rl-switch-text', 'aria-hidden': 'true', text: on ? 'On' : 'Off' }));
            return b;
        }

        function confirmRow(e, say) {
            var users = (window._cachedAgents || []).filter(function (a) { return a && a.role_id === e.id; })
                .map(function (a) { return a.name || a.id; });
            var old = e.source === 'old';   // fix2: out of the old roles store, kept for Undo
            var text = (old ? 'Delete ' + (e.name || e.id) + ' from the old roles store? You can undo this.'
                : 'Move ' + (e.name || e.id) + ' to the trash? You can undo this.')
                + (users.length ? ' ' + users.join(', ') + ' answer with no role until you pick another.' : '');
            return h('div', { class: 'pl-acts rl-confirm', role: 'group', 'data-rl-confirm': '' }, [
                h('span', { class: 'pl-words', text: text }),
                btn(old ? 'Delete' : 'Move to trash', { class: 'pl-btn pl-yes', 'data-rl-confirm-yes': '' }, function () {
                    st.confirm = '';
                    call('/api/persona/roles/' + enc(e.id) + '/delete', 'POST', old ? { source: 'old' } : {}).then(function (r) {
                        if (!r.ok) { st.says[e.id] = r.error || 'It could not be deleted just now. Try again.'; paint(); return; }
                        delete st.oldWords[e.id];
                        st.done = { text: (e.name || e.id) + (old ? ' is deleted.' : ' is in the trash.'), undo: r.data.undo };
                        changed(e.id);
                        load();
                    });
                }),
                btn('Cancel', { 'data-rl-confirm-no': '' }, function () { st.confirm = ''; paint(); })]);
        }

        paint();
        load();
    }

    window.renderRolesViewer = render;
    window.renderRolesEditor = render;
})();

export const renderRolesViewer = window.renderRolesViewer;
export const renderRolesEditor = window.renderRolesEditor;
