/**
 * persona b2 -- Settings > Agent identity > "Where your personas live".
 *
 * One row per place, each with Open, Show in folder and Copy path (the phone has no
 * Show in folder):
 *   Your HyperRelay folder (the home, with Change)  Personas  Personalities
 *   Your roles  Prompts  This project (.hyperrelay-shared)  Built-in roles (inside the app,
 *   read only)
 * A home that is missing is named, with Choose another and Try again; nothing is made
 * in its place. Change sets the folder only: the files in the old one stay there.
 * Open reveals a folder in the Files panel's Personas root (PersonaRoots).
 *
 * Reads GET /api/persona/places; writes POST /api/persona/home; Show in folder is
 * POST /api/persona/reveal (persona places only).
 * Guide: docs/Master-Project-Guide/rebuild/frontend/persona-places.md
 */
(function () {
    'use strict';
    var ROWS = [
        ['home', 'Your HyperRelay folder', 'Everything below lives here: folders of text files you own.'],
        ['personas', 'Personas', 'One folder per persona: its SOUL.md, DREAMS.md and diary.'],
        ['personalities', 'Personalities', 'How it talks. One .md file each.'],
        ['roles', 'Your roles', 'The jobs you wrote or copied. One .md file each.'],
        ['prompts', 'Prompts', 'Your saved base instructions.'],
        ['project', 'This project', 'Roles, personalities and personas kept with this project, shared through its git.'],
        ['builtin', 'Built-in roles', 'Inside the app, read only. Duplicate one to make your own copy.']
    ];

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
                return { ok: r.ok && d.ok !== false, data: d, error: d.error || '' };
            });
        }, function () { return { ok: false, data: {}, error: 'HyperRelay could not be reached. Check the connection and try again.' }; });
    }
    function phone() { return !!(window.PhoneShell && typeof window.PhoneShell.isPhone === 'function' && window.PhoneShell.isPhone()); }
    function btn(text, attrs, fn) {
        var a = Object.assign({ type: 'button', class: 'pl-btn', text: text }, attrs || {});
        a.on = { click: function (e) { e.preventDefault(); fn(e); } };
        return h('button', a);
    }

    function render(container) {
        var st = { places: null, error: '', changing: false, draft: '', personas: [], keep: { pick: '', asking: false } };
        var root = h('div', { class: 'pl', 'data-pl': '', 'data-pl-ready': '0' });
        container.textContent = '';
        container.appendChild(root);
        function load() {
            return Promise.all([call('/api/persona/places'), call('/api/persona/personas')]).then(function (all) {
                var r = all[0];
                st.places = r.ok ? r.data.places : null;
                st.error = r.ok ? '' : (r.error || 'Where your personas live could not be read just now.');
                st.personas = all[1].ok ? all[1].data.personas || [] : [];
                paint();
                root.setAttribute('data-pl-ready', '1');
            });
        }
        st.reload = load;
        function pathOf(id) {
            var p = st.places || {};
            return id === 'builtin' ? p.builtin_roles : p[id] || '';
        }
        function paint() {
            root.textContent = '';
            root.appendChild(h('h3', { class: 'pl-title', text: 'Where your personas live' }));
            root.appendChild(h('p', { class: 'pl-lead', text: 'Your personas, personalities and roles are text files in '
                + 'folders you own. Open one to edit it in the editor, or copy its path to use it anywhere.' }));
            if (st.error) {
                root.appendChild(h('p', { class: 'pl-warn', role: 'alert', 'data-pl-load-error': '' }, [st.error + ' ',
                    btn('Try again', { 'data-pl-retry': '' }, load)]));
                return;
            }
            var p = st.places;
            if (!p.home_exists) {
                root.appendChild(h('div', { class: 'pl-warn', role: 'alert', 'data-pl-gone': '' }, [
                    h('span', { text: 'HyperRelay cannot find ' + p.home + '. It may have been moved or renamed, or be on '
                        + 'a drive that is not connected. Nothing was made in its place.' }),
                    h('span', { class: 'pl-acts' }, [btn('Choose another', { class: 'pl-btn pl-yes', 'data-pl-choose': '' }, openChange),
                        btn('Try again', { 'data-pl-gone-retry': '' }, load)])]));
            } else if (p.home_problem) {
                root.appendChild(h('p', { class: 'pl-warn', role: 'alert', 'data-pl-problem': '', text: p.home_problem }));
            }
            var list = h('div', { class: 'pl-rows', role: 'list' });
            ROWS.forEach(function (r) { list.appendChild(row(r[0], r[1], r[2])); });
            root.appendChild(list);
            if (st.changing) root.appendChild(changeForm());
            if (window.PersonaKeep) root.appendChild(window.PersonaKeep.render(st, paint));
        }
        function row(id, name, words) {
            var path = pathOf(id);
            var missing = id === 'project' && !path;
            var err = h('p', { class: 'pl-error', role: 'alert', 'data-pl-error': '', hidden: true });
            err.hidden = true;
            var say = function (text) { err.textContent = text; err.hidden = !text; };
            var acts = [btn('Open', { 'data-pl-open': '', disabled: missing || null,
                'aria-label': 'Open ' + name + ' in the Files panel' }, function () { openPlace(id, path, say); })];
            if (!phone()) {
                acts.push(btn('Show in folder', { 'data-pl-reveal': '', disabled: missing || null,
                    'aria-label': 'Show ' + name + ' in the file manager' }, function () { reveal(path, say); }));
            }
            var copy = btn('Copy path', { 'data-pl-copy': '', disabled: missing || null, 'aria-label': 'Copy the path of ' + name },
                function () { copyPath(path, copy, say); });
            acts.push(copy);
            if (id === 'home') acts.push(btn('Change', { 'data-pl-change': '', 'aria-expanded': st.changing ? 'true' : 'false' }, openChange));
            var badge = id === 'project' ? h('span', { class: 'pl-badge', 'data-pl-badge': 'project', text: 'This project' })
                : id === 'builtin' ? h('span', { class: 'pl-badge', text: 'Inside the app -- read only' }) : null;
            return h('div', { class: 'pl-row', role: 'listitem', 'data-pl-row': id }, [
                h('div', { class: 'pl-head' }, [h('b', { text: name }), badge]),
                h('small', { class: 'pl-words', text: missing ? 'No project is open, so there is no project folder.' : words }),
                h('code', { class: 'pl-path', title: path, text: path || '--' }),
                h('div', { class: 'pl-acts' }, acts), err]);
        }
        function openChange() {
            st.changing = true;
            st.draft = (st.places && st.places.home) || '';
            paint();
            var input = root.querySelector('[data-pl-path]');
            if (input) { input.focus(); input.select(); }
        }
        function changeForm() {
            var input = h('input', { class: 'pl-in', 'data-pl-path': '', autocomplete: 'off', spellcheck: 'false',
                'aria-label': 'The folder for your personas', placeholder: 'A folder on this computer' });
            input.value = st.draft;
            input.addEventListener('input', function () { st.draft = input.value; });
            var err = h('p', { class: 'pl-error', role: 'alert', 'data-pl-change-error': '', hidden: true });
            err.hidden = true;
            var use = btn('Use this folder', { class: 'pl-btn pl-yes', 'data-pl-use': '' }, function () {
                use.disabled = true;
                call('/api/persona/home', 'POST', { folder: input.value.trim() }).then(function (r) {
                    use.disabled = false;
                    if (!r.ok) { err.textContent = r.error || 'That folder could not be used. Pick another.'; err.hidden = false; return; }
                    st.changing = false;
                    document.dispatchEvent(new CustomEvent('hr:personaHomeChanged', { detail: { home: r.data.home } }));
                    return load();
                });
            });
            input.addEventListener('keydown', function (e) { if (e.key === 'Enter') { e.preventDefault(); use.click(); } });
            return h('div', { class: 'pl-form', 'data-pl-form': '' }, [
                h('label', { class: 'pl-sub', text: 'The folder for your personas' }), input,
                h('small', { class: 'pl-words', text: 'The files in the folder you use now stay where they are: nothing is '
                    + 'moved or deleted. A folder that does not exist yet is made.' }),
                err,
                h('div', { class: 'pl-acts' }, [use, btn('Cancel', { 'data-pl-cancel': '' }, function () { st.changing = false; paint(); })])]);
        }
        load();
        return root;
    }

    function openPlace(id, path, say) {
        say('');
        if (id === 'project') {
            var row = document.querySelector('.file-explorer [data-path=".hyperrelay-shared"]');
            if (!row) {
                say('This project has no .hyperrelay-shared folder in the Files panel yet. Keep a persona with it below, '
                    + 'or make the folder with a roles or personalities folder inside, then refresh the Files panel.');
                return;
            }
            closeSettings();
            row.scrollIntoView({ block: 'nearest' });
            row.click();
            return;
        }
        if (!window.PersonaRoots) { say('The Files panel is not ready yet. Try again in a moment.'); return; }
        window.PersonaRoots.reveal(path, { expand: true }).then(function (shown) {
            if (!shown) { say('This folder could not be shown in the Files panel. Its path is above.'); return; }
            closeSettings();
        });
    }
    function closeSettings() {
        if (window.settingsModal && typeof window.settingsModal.close === 'function') window.settingsModal.close();
    }
    function reveal(path, say) {
        say('');
        return call('/api/persona/reveal', 'POST', { path: path }).then(function (r) {
            if (!r.ok) say(r.error || 'The file manager could not be opened. The folder is at ' + path + '.');
        });
    }
    function copyPath(path, b, say) {
        say('');
        var done = function () {
            var was = b.textContent;
            b.textContent = 'Copied';
            b.setAttribute('data-copied', '');
            if (typeof window.showToast === 'function') window.showToast('Path copied.', 'success');
            setTimeout(function () { b.textContent = was; b.removeAttribute('data-copied'); }, 1200);
        };
        var fail = function () { say('The path could not be copied. Select it above and copy it.'); };
        if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(path).then(done, fail);
        else fail();
    }

    window.renderPersonaPlaces = render;
    window.PersonaPlaces = { render: render, copyPath: copyPath, reveal: reveal, h: h, btn: btn, call: call };
})();
