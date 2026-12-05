// js/components/stale-page-bar.js -- phonefolder (fix round 3)
//
// A page opened under one project, after another device switched the project:
// its next file write is refused (hrProjectFetch, js/utils/ui-utilities.js) and
// this bar says so. The bar never takes focus -- a Space or Enter typed after a
// refused Ctrl+S goes on into the editor and never reloads -- and is announced
// politely instead.
//
// Nothing the person typed is lost. Reload keeps every unsaved editor buffer in
// THIS TAB's sessionStorage (two tabs never share it), under the project it
// belongs to; the next page under that project restores each one as unsaved --
// never written to disk, whether the file changed or went meanwhile. A page under
// another project offers to open the project the text belongs to. When the tab
// cannot keep the text (storage full or refused), Reload asks first, in the bar,
// naming how many files would be lost.
(function () {
    'use strict';

    var PREFIX = 'hr-unsaved-kept:';
    var SHOW_FILES = 5;
    var EDITOR_WAIT_MS = 60000;
    var W = {
        changed: 'This project was changed on another device. Reload to keep working.',
        reload: 'Reload', reloadAnyway: 'Reload anyway', keepEditing: 'Keep editing',
        ask: function (n) {
            return 'Reloading now would lose unsaved changes in ' + n + (n === 1 ? ' file' : ' files') +
                ". This browser couldn't keep them.";
        },
        keptElsewhere: function (n, name) {
            return n + (n === 1 ? ' unsaved file from ' : ' unsaved files from ') + name +
                (n === 1 ? ' is' : ' are') + ' kept in this tab.';
        },
        open: function (name) { return 'Open ' + name; }, notNow: 'Not now', openAnyway: 'Open anyway',
        restored: function (n) {
            return n === 1 ? 'Restored 1 unsaved file. It is not saved yet:'
                : 'Restored ' + n + ' unsaved files. They are not saved yet:';
        },
        more: function (n) { return 'and ' + n + ' more'; }, ok: 'OK',
        openFailed: function (m) { return "Couldn't open that folder: " + m; }
    };

    var pageRoot = '';
    var rootPromise = null;
    // Read when first needed, so this file's place among the script tags does not matter.
    // An empty root is asked again: ui-utilities.js re-reads one that failed at load.
    function rootReady() {
        if (!rootPromise || !pageRoot) {
            rootPromise = Promise.resolve(window.hrPageRoot || '').then(function (r) { pageRoot = r || ''; return pageRoot; });
        }
        return rootPromise;
    }

    // --- small DOM helpers (text only, never markup) ---

    function el(tag, attrs, text) {
        var n = document.createElement(tag);
        Object.keys(attrs || {}).forEach(function (k) { n.setAttribute(k, attrs[k]); });
        if (text !== undefined) { n.textContent = text; }
        return n;
    }
    function button(text, attrs, onClick) {
        var b = el('button', Object.assign({ type: 'button' }, attrs), text);
        b.addEventListener('click', onClick);
        return b;
    }
    function holder() {
        var box = document.getElementById('hr-page-bars');
        if (!box) {
            box = el('div', { id: 'hr-page-bars', class: 'hr-page-bars' });
            document.body.appendChild(box);
        }
        return box;
    }
    function rootKey(root) { return String(root || '').replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase(); }
    function fileKey(path) { return String(path || '').replace(/\\/g, '/').replace(/^\.\//, '').toLowerCase(); }
    function baseName(root) {
        var parts = String(root || '').replace(/[\\/]+$/, '').split(/[\\/]/);
        return parts[parts.length - 1] || String(root || '');
    }

    // --- keeping ---

    function dirtyBuffers() {
        var out = [];
        var models = window.hrEditorModels;
        if (!models || typeof models.forEach !== 'function') { return out; }
        models.forEach(function (e) {
            if (e && e.dirty && e.model && typeof e.path === 'string') { out.push({ path: e.path, text: e.model.getValue() }); }
        });
        return out;
    }
    function drop(key) { try { window.sessionStorage.removeItem(key); } catch (e) { /* nothing kept */ } }
    function read(key) {
        var raw = null;
        try { raw = window.sessionStorage.getItem(key); } catch (e) { return null; }
        if (raw === null) { return null; }
        var rec = null;
        try { rec = JSON.parse(raw); } catch (e) { rec = null; }
        var files = rec && typeof rec.root === 'string' && Array.isArray(rec.files)
            ? rec.files.filter(function (f) { return f && typeof f.path === 'string' && typeof f.text === 'string'; }) : [];
        if (!files.length) { drop(key); return null; }          // a torn record holds nothing to give back
        rec.files = files;
        return rec;
    }
    function keptRecords() {
        var keys = [];
        try {
            for (var i = 0; i < window.sessionStorage.length; i++) {
                var k = window.sessionStorage.key(i);
                if (k && k.indexOf(PREFIX) === 0) { keys.push(k); }
            }
        } catch (e) { return []; }
        return keys.map(function (k) { return { key: k, rec: read(k) }; }).filter(function (x) { return x.rec; });
    }

    // Keep every unsaved buffer under `root`, merged with what this tab kept for it
    // before. {ok, count}: ok false means nothing new was kept (setItem is all or none).
    function keep(root) {
        var files = dirtyBuffers();
        if (!files.length) { return { ok: true, count: 0 }; }
        if (!root) { return { ok: false, count: files.length }; }   // whose text it is is unknown
        var key = PREFIX + rootKey(root);
        var byPath = {};
        var order = [];
        var add = function (f) {
            var k = fileKey(f.path);
            if (!(k in byPath)) { order.push(k); }
            byPath[k] = f;
        };
        var prior = read(key);
        if (prior) { prior.files.forEach(add); }
        files.forEach(add);
        var rec = { v: 1, root: String(root), active: window.currentOpenFile || '', at: Date.now(),
            files: order.map(function (k) { return byPath[k]; }) };
        try {
            window.sessionStorage.setItem(key, JSON.stringify(rec));
        } catch (e) {
            return { ok: false, count: files.length };
        }
        return { ok: true, count: files.length };
    }

    // Every other reload that switches the project (the folder sheet's Open, the
    // PC's own folder dialog, "Open <project>" below) keeps the text first.
    // -> {ok, count, undo}: undo puts back what this tab kept before, for an open
    // that did not happen after all.
    var keeps = 0;                  // counts every keep, so an earlier one's undo can tell it is stale
    function keepUnsaved() {
        return rootReady().then(function (root) {
            var key = root ? PREFIX + rootKey(root) : '';
            var before = null;
            try { before = key ? window.sessionStorage.getItem(key) : null; } catch (e) { before = null; }
            var res = keep(root);
            var mine = ++keeps;
            res.undo = function () {
                // a later open kept the text again: its copy is the one that counts
                if (!res.ok || !res.count || !key || mine !== keeps) { return; }
                try {
                    if (before === null) { window.sessionStorage.removeItem(key); } else { window.sessionStorage.setItem(key, before); }
                } catch (e) { /* nothing to put back */ }
            };
            return res;
        }, function () {
            var n = dirtyBuffers().length;
            return { ok: n === 0, count: n, undo: function () {} };
        });
    }

    // --- the "changed on another device" bar ---

    var bar = null;
    var ui = {};
    var lastWords = W.changed;
    var leaving = false;            // set when one of the bar's own buttons reloads

    function buildBar() {
        ui.text = el('p', { class: 'hr-project-changed-text' });
        ui.reload = button(W.reload, { class: 'hr-project-changed-reload' }, onReload);
        ui.anyway = button(W.reloadAnyway, { class: 'hr-project-changed-reload', 'data-stale-reload-anyway': '' }, function () {
            leaving = true;
            window.location.reload();
        });
        ui.keepEditing = button(W.keepEditing, { class: 'hr-project-changed-btn', 'data-stale-keep-editing': '' }, function () {
            showChanged(lastWords);
        });
        bar = el('div', { id: 'hr-project-changed', class: 'hr-project-changed', role: 'status', 'aria-live': 'polite' });
        [ui.text, ui.reload, ui.keepEditing, ui.anyway].forEach(function (n) { bar.appendChild(n); });
        holder().insertBefore(bar, holder().firstChild);
    }

    // Shown, never focused: the person's next keys go where they were typing.
    function showChanged(words) {
        if (!bar) { buildBar(); }
        lastWords = words || W.changed;
        ui.text.textContent = lastWords;
        ui.reload.hidden = false;
        ui.keepEditing.hidden = true;
        ui.anyway.hidden = true;
        bar.hidden = false;
    }

    function onReload() {
        return rootReady().then(function (root) {
            var res = keep(root);
            if (res.ok) { leaving = true; window.location.reload(); return; }
            ui.text.textContent = W.ask(res.count);
            ui.reload.hidden = true;
            ui.keepEditing.hidden = false;
            ui.anyway.hidden = false;
            ui.keepEditing.focus();         // the reload button it replaced had focus; the safe choice takes it
        });
    }

    // A browser reload (F5) or Back while the bar shows keeps the text too, when it can.
    window.addEventListener('pagehide', function () {
        if (bar && !bar.hidden && !leaving && pageRoot) { keep(pageRoot); }
    });

    // --- giving it back on the next page ---

    var notice = null;

    function showNotice(words, kids) {
        if (!notice) {
            notice = el('div', { id: 'hr-unsaved-kept', class: 'hr-project-changed hr-unsaved-kept', role: 'status', 'aria-live': 'polite' });
            holder().appendChild(notice);
        }
        notice.replaceChildren(el('p', { class: 'hr-project-changed-text' }, words));
        kids.forEach(function (k) { notice.appendChild(k); });
        notice.hidden = false;
    }
    function hideNotice() { if (notice) { notice.hidden = true; } }

    function showKeptElsewhere(x) {
        var name = baseName(x.rec.root);
        var count = x.rec.files.length;
        var anyway = false;              // the person chose to open though this page's text can't be kept
        var undo = function () {};
        var openBtn = button(W.open(name), { class: 'hr-project-changed-reload', 'data-kept-open': '' }, function () {
            openBtn.disabled = true;
            (anyway ? Promise.resolve({ ok: true, undo: undo }) : keepUnsaved()).then(function (kept) {
                undo = kept.undo || undo;
                if (!kept.ok) {          // this page's own unsaved text would go: ask first
                    anyway = true;
                    openBtn.disabled = false;
                    openBtn.textContent = W.openAnyway;
                    notice.querySelector('.hr-project-changed-text').textContent = W.ask(kept.count);
                    return null;
                }
                return fetch('/api/project/open', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ path: x.rec.root }) })
                    .then(function (r) { return r.json().catch(function () { return {}; }); })
                    .then(function (data) {
                        if (data && data.status === 'success') { window.location.reload(); return; }
                        throw new Error((data && data.message) || 'Unknown error');
                    });
            }).catch(function (e) {
                undo();
                openBtn.disabled = false;
                notice.querySelector('.hr-project-changed-text').textContent = W.openFailed(e.message);
            });
        });
        showNotice(W.keptElsewhere(count, name), [openBtn,
            button(W.notNow, { class: 'hr-project-changed-btn', 'data-kept-later': '' }, hideNotice)]);
    }

    function showRestored(files) {
        var kids = files.slice(0, SHOW_FILES).map(function (f) {
            return button(f.path, { class: 'hr-unsaved-kept-file', 'data-kept-file': f.path, title: f.path }, function () {
                window.openFileInEditor(f.path);
            });
        });
        if (files.length > SHOW_FILES) { kids.push(el('span', { class: 'hr-unsaved-kept-more' }, W.more(files.length - SHOW_FILES))); }
        kids.push(button(W.ok, { class: 'hr-project-changed-btn', 'data-kept-ok': '' }, hideNotice));
        showNotice(W.restored(files.length), kids);
    }

    function whenEditor() {
        var until = Date.now() + EDITOR_WAIT_MS;
        return new Promise(function (resolve) {
            (function look() {
                if (window.editorInstance && window.monaco && window.hrEditorModels && window.openFileInEditor) { return resolve(true); }
                if (Date.now() > until) { return resolve(false); }   // no editor: the text stays kept for a later page
                setTimeout(look, 100);
            })();
        });
    }

    async function readInfo(path) {
        try {
            var r = await fetch('/api/files/read?path=' + encodeURIComponent(path) + '&t=' + Date.now());
            return r.ok ? await r.json() : null;
        } catch (e) { return null; }
    }

    // Each kept file becomes an unsaved buffer again. Disk is only read, never written.
    async function restore(list) {
        var files = [];
        var active = '';
        list.forEach(function (x) { files = files.concat(x.rec.files); active = active || x.rec.active || ''; });
        var models = window.hrEditorModels;
        for (var i = 0; i < files.length; i++) {
            var f = files[i];
            var key = window.normalizeEditorPath(f.path);
            var info = models.get(key) ? null : await readInfo(f.path);
            var entry = models.get(key);              // looked up again: the page may have opened it meanwhile
            if (entry) {
                window.withProgrammaticEditorUpdate(function () { entry.model.setValue(f.text); });
                entry.dirty = true;
            } else {
                models.set(key, { path: f.path, model: window.monaco.editor.createModel(f.text), dirty: true,
                    exists: !!info, mtimeNs: info ? Number(info.mtime_ns || 0) : 0,
                    size: info ? Number(info.size || 0) : 0, pendingExternalSig: '' });
            }
        }
        list.forEach(function (x) { drop(x.key); });
        var first = files.filter(function (f) { return active && fileKey(f.path) === fileKey(active); })[0] || files[0];
        await window.openFileInEditor(first.path, { restore: true });
        if (typeof window.syncModifiedBadge === 'function') { window.syncModifiedBadge(); }
        showRestored(files);
    }

    function restoreOnLoad() {
        rootReady();                                  // the F5 keep needs the root at hand
        if (!keptRecords().length) { return; }
        rootReady().then(function (root) {
            if (!root) { return; }                    // where this page is, is unknown: keep everything
            var here = rootKey(root);
            var all = keptRecords();
            var mine = all.filter(function (x) { return rootKey(x.rec.root) === here; });
            if (mine.length) {
                return whenEditor().then(function (ready) { if (ready) { return restore(mine); } });
            }
            var others = all.sort(function (a, b) { return (b.rec.at || 0) - (a.rec.at || 0); });
            if (others.length) { showKeptElsewhere(others[0]); }
        }).catch(function (e) { console.warn('[stale-page] restore failed; the text stays kept', e); });
    }

    window.hrShowProjectChanged = showChanged;
    window.hrKeepUnsaved = keepUnsaved;
    window.HrStalePage = { keep: keep, keepUnsaved: keepUnsaved, words: W };
    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', restoreOnLoad);
    } else {
        restoreOnLoad();
    }
})();
