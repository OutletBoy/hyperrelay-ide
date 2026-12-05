/**
 * persona b2 -- the Files panel's persona roots, under the project's own tree:
 *   "Personas <home folder>"  the persona home (~/HyperRelay): personas/, personalities/,
 *                             roles/, prompts/ -- the person's own files, editable
 *   "Built-in roles"          inside the app, locked: opens read only
 * Like a second folder in a multi-root workspace: the rows are read from
 * /api/persona/file (a folder answers its .md pages and its folders), lazily, a
 * folder when it is first opened. A file opens in the editor through PersonaFiles;
 * reveal(path) opens the folders down to a file and selects its row.
 *
 * Rows carry data-persona-path (never data-path: the project's tree owns that).
 * Guide: docs/Master-Project-Guide/rebuild/frontend/file-explorer.md
 */
(function () {
    'use strict';
    var S = { places: null, kids: {}, open: {}, selected: '', box: null, loading: null };

    function key(p) { return String(p || '').replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase(); }
    function base(p) { return String(p || '').replace(/[\\/]+$/, '').split(/[\\/]/).pop(); }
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
    function get(url) {
        return fetch(url, { cache: 'no-store' }).then(function (r) {
            return r.json().catch(function () { return {}; }).then(function (d) { return { ok: r.ok && d.ok !== false, data: d }; });
        }, function () { return { ok: false, data: {} }; });
    }

    function roots() {
        var pl = S.places || {};
        var out = [];
        if (pl.home) out.push({ id: 'home', path: pl.home, label: 'Personas', sub: base(pl.home), locked: false });
        if (pl.builtin_roles) out.push({ id: 'builtin', path: pl.builtin_roles, label: 'Built-in roles', sub: 'read only', locked: true });
        return out;
    }
    function list(path) {
        var k = key(path);
        if (S.kids[k]) return Promise.resolve(S.kids[k]);
        return get('/api/persona/file?path=' + encodeURIComponent(path)).then(function (r) {
            var d = r.data || {};
            var rows = !r.ok ? { error: d.error || 'This folder could not be read just now.', rows: [] }
                : { real: d.path, rows: (d.folders || []).map(function (f) { return { name: f.name, path: f.path, folder: true }; })
                    .concat((d.pages || []).slice().sort(function (a, b) { return a.name.localeCompare(b.name); })
                        .map(function (f) { return { name: f.name, path: f.path, folder: false }; })) };
            S.kids[k] = rows;
            if (rows.real) S.kids[key(rows.real)] = rows;
            return rows;
        });
    }

    function container() {
        if (S.box && document.contains(S.box)) return S.box;
        var tree = document.getElementById('file-tree');
        if (!tree || !tree.parentNode) return null;
        S.box = h('div', { id: 'persona-roots', class: 'pr-roots', role: 'tree', 'aria-label': 'Personas and built-in roles' });
        tree.parentNode.insertBefore(S.box, tree.nextSibling);
        S.box.addEventListener('keydown', onKey);
        return S.box;
    }
    function render() {
        var box = container();
        if (!box) return;
        box.textContent = '';
        roots().forEach(function (r) {
            var open = S.open[key(r.path)] !== false && S.open[key(r.path)] !== undefined;
            var head = h('button', { type: 'button', class: 'pr-head', role: 'treeitem', 'data-persona-root': r.id,
                'data-persona-path': r.path, 'aria-expanded': open ? 'true' : 'false', title: r.path,
                on: { click: function () { toggle(r.path); } } }, [
                h('i', { class: open ? 'ri-arrow-down-s-line' : 'ri-arrow-right-s-line', 'aria-hidden': 'true' }),
                h('span', { class: 'pr-label', text: r.label }),
                h('small', { class: 'pr-sub', text: r.sub }),
                r.locked ? h('i', { class: 'ri-lock-line pr-lock', 'aria-label': 'Read only' }) : null]);
            var group = h('div', { class: 'pr-root', 'data-persona-root-box': r.id }, [head]);
            if (open) group.appendChild(branch(r.path, 1, r.locked));
            box.appendChild(group);
        });
    }
    function branch(path, depth, locked) {
        var kids = S.kids[key(path)];
        var g = h('div', { role: 'group', class: 'pr-group' });
        if (!kids) {
            g.appendChild(h('div', { class: 'pr-note', style: pad(depth), text: 'Reading...' }));
            return g;
        }
        if (kids.error) {
            g.appendChild(h('div', { class: 'pr-note', role: 'alert', style: pad(depth) }, [kids.error + ' ',
                h('button', { type: 'button', class: 'pr-link', text: 'Try again',
                    on: { click: function () { delete S.kids[key(path)]; expand(path); } } })]));
            return g;
        }
        if (!kids.rows.length) g.appendChild(h('div', { class: 'pr-note', style: pad(depth), text: 'Empty' }));
        kids.rows.forEach(function (row) {
            var open = !!S.open[key(row.path)];
            var sel = S.selected && key(row.path) === S.selected;
            g.appendChild(h('button', { type: 'button', role: 'treeitem', class: 'pr-row' + (sel ? ' is-selected' : ''),
                'data-persona-path': row.path, 'data-kind': row.folder ? 'folder' : 'file', style: pad(depth),
                'aria-selected': sel ? 'true' : 'false', 'aria-expanded': row.folder ? (open ? 'true' : 'false') : null,
                title: row.path + (locked ? ' (read only)' : ''),
                on: { click: function () { row.folder ? toggle(row.path) : openFile(row.path); } } }, [
                h('i', { class: row.folder ? (open ? 'ri-folder-open-line' : 'ri-folder-line') : 'ri-markdown-line', 'aria-hidden': 'true' }),
                h('span', { text: row.name })]));
            if (row.folder && open) g.appendChild(branch(row.path, depth + 1, locked));
        });
        return g;
    }
    function pad(depth) { return 'padding-left:' + (8 + depth * 12) + 'px'; }

    function toggle(path) {
        var k = key(path);
        if (S.open[k]) { S.open[k] = false; render(); return Promise.resolve(); }
        return expand(path);
    }
    function expand(path) {
        S.open[key(path)] = true;
        render();
        return list(path).then(function () { render(); });
    }
    function openFile(path) {
        select(path);
        if (window.PersonaFiles) window.PersonaFiles.openInEditor(path);
    }
    function select(path) {
        S.selected = path ? key(path) : '';
        if (!S.box) return;
        Array.prototype.forEach.call(S.box.querySelectorAll('.pr-row'), function (n) {
            var on = !!S.selected && key(n.getAttribute('data-persona-path')) === S.selected;
            n.classList.toggle('is-selected', on);
            n.setAttribute('aria-selected', on ? 'true' : 'false');
        });
    }

    /* Open the folders from its root down to *path*, then select it (a folder too). */
    function reveal(path, o) {
        return ready().then(function () {
            var root = roots().filter(function (r) { var a = key(r.path), b = key(path); return b === a || b.indexOf(a + '/') === 0; })[0];
            if (!root) return false;
            var rest = String(path).slice(String(root.path).replace(/[\\/]+$/, '').length).split(/[\\/]+/).filter(Boolean);
            var chain = [root.path];
            var at = root.path.replace(/[\\/]+$/, '');
            var sep = root.path.indexOf('\\') !== -1 ? '\\' : '/';
            var last = (o && o.expand) ? rest.length : rest.length - 1;
            for (var i = 0; i < last; i++) { at = at + sep + rest[i]; chain.push(at); }
            var step = function (i) {
                if (i >= chain.length) return Promise.resolve();
                S.open[key(chain[i])] = true;
                return list(chain[i]).then(function () { return step(i + 1); });
            };
            return step(0).then(function () {
                S.selected = key(path);
                render();
                var n = find(path);
                if (n && n.scrollIntoView) n.scrollIntoView({ block: 'nearest' });
                return !!n;
            });
        });
    }
    function find(path) {
        if (!S.box) return null;
        var want = key(path);
        return Array.prototype.filter.call(S.box.querySelectorAll('[data-persona-path]'), function (n) {
            return key(n.getAttribute('data-persona-path')) === want;
        })[0] || null;
    }
    function onKey(e) {
        var rows = Array.prototype.slice.call(S.box.querySelectorAll('[role="treeitem"]'));
        var i = rows.indexOf(document.activeElement);
        if (i === -1) return;
        var n = rows[i];
        if (e.key === 'ArrowDown' && rows[i + 1]) { rows[i + 1].focus(); e.preventDefault(); }
        else if (e.key === 'ArrowUp' && rows[i - 1]) { rows[i - 1].focus(); e.preventDefault(); }
        else if ((e.key === 'ArrowRight' && n.getAttribute('aria-expanded') === 'false')
            || (e.key === 'ArrowLeft' && n.getAttribute('aria-expanded') === 'true')) {
            var p = n.getAttribute('data-persona-path');
            toggle(p).then(function () { var m = find(p); if (m) m.focus(); });
            e.preventDefault();
        }
    }

    function ready() {
        if (S.places) return Promise.resolve(S.places);
        if (!S.loading) {
            S.loading = get('/api/persona/places').then(function (r) {
                S.loading = null;
                if (r.ok) S.places = r.data.places;
                render();
                return S.places;
            });
        }
        return S.loading;
    }
    function refresh() {
        S.kids = {};
        S.places = null;
        return ready().then(function () {
            var opened = Object.keys(S.open).filter(function (k) { return S.open[k]; });
            return Promise.all(opened.map(function (k) {
                var row = find(k) || null;
                return row ? list(row.getAttribute('data-persona-path')) : null;
            }));
        }).then(render);
    }

    function boot() { ready(); }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
    else boot();
    document.addEventListener('hr:personaHomeChanged', refresh);
    document.addEventListener('hr:personaLibraryChanged', refresh);
    document.addEventListener('hr:personaChanged', refresh);

    window.PersonaRoots = { reveal: reveal, select: select, refresh: refresh, expand: expand };
})();
