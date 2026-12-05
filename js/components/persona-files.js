/**
 * persona b2 -- a persona's files in the IDE's own editor tab.
 *
 * Open (the Persona part's rows, the Files panel's Personas root, Settings' places)
 * puts a SOUL.md, a role or a personality in the editor the project's files use: its
 * Ctrl+S, its undo, its dirty dot. Those files live outside the project, so they are
 * read and saved through /api/persona/file, never the project file routes; the
 * editor-pane hooks (openFileInEditor, saveCurrentFile, syncModifiedBadge) hand a
 * persona path here. Each file keeps its own Monaco model, kept out of the project's
 * list so the project's disk poll never sees it; this module polls its own.
 *
 * The bar above the editor (#persona-file-bar, data-k) says, in this order:
 *   refused  "Not saved: ..." with Try again -- the words stay in the editor
 *   changed  changed outside while unsaved: Reload from disk, or Keep these words
 *   gone     deleted outside: Save puts it back; its whole folder gone (kept with a
 *            project, moved home, deleted): where it went, with Open it there
 *   used    "<copy> is <Name>'s role now, in every chat with <Name>." with Undo (fix1 F4)
 *   copy     the person's own copy of a built-in role, with Use it for <Name>
 *   builtin  "Built-in role -- read only" (the editor is read only) with Duplicate to edit
 *   shared   "Shared with <name> -- edits show for both"
 * Unsaved words are kept in this tab's sessionStorage over a reload (fix1 F3).
 *
 * Plan: docs/PLANS/ide-chat-experience/2026-12-02-persona-redesign-the-who-it-is-panel.md (b2)
 * Guide: docs/Master-Project-Guide/rebuild/frontend/persona-files.md
 */
(function () {
    'use strict';
    var POLL_MS = 2000;
    var NOT_SAVED = 'Not saved: the disk refused the write. Your words are still in the editor.';
    var S = { files: {}, claims: {}, active: null, timer: null, inFlight: false, quiet: false, places: null };

    function key(p) { return String(p || '').replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase(); }

    /* ---- fix1 F3: unsaved words survive a reload. Kept in this tab's sessionStorage by
     * path with the stamp the words were written over (a few keystrokes late at most,
     * flushed on pagehide); a torn record is dropped; storage refused keeps the words in
     * the editor only. */
    var DRAFT = 'hr-persona-draft:';
    var DRAFT_MS = 300;
    function draftKey(p) { return DRAFT + key(p); }
    function readDraft(p) {
        var raw = null;
        try { raw = window.sessionStorage.getItem(draftKey(p)); } catch (err) { return null; }
        if (raw === null) return null;
        var d = null;
        try { d = JSON.parse(raw); } catch (err) { d = null; }
        if (!d || typeof d.text !== 'string' || typeof d.stamp !== 'string') { dropDraft(p); return null; }
        return d;
    }
    function dropDraft(p) {
        try { window.sessionStorage.removeItem(draftKey(p)); } catch (err) { /* nothing kept */ }
    }
    function writeDraft(e) {
        clearTimeout(e.draftTimer);
        e.draftTimer = null;
        if (!e.dirty) return dropDraft(e.path);
        try {
            window.sessionStorage.setItem(draftKey(e.path), JSON.stringify({ path: e.path, text: e.model.getValue(), stamp: String(e.mtime || '') }));
        } catch (err) { /* storage refused or full: the words stay in the editor */ }
    }
    function laterDraft(e) {
        clearTimeout(e.draftTimer);
        e.draftTimer = setTimeout(function () { writeDraft(e); }, DRAFT_MS);
    }
    function setDirty(e, dirty) {
        var was = !!e.dirty;
        e.dirty = dirty;
        if (dirty) laterDraft(e); else writeDraft(e);
        if (was !== dirty) document.dispatchEvent(new CustomEvent('hr:personaDraftChanged', { detail: { path: e.path, unsaved: dirty } }));
    }
    function hasDraft(p) {
        var e = S.files[key(p)];
        if (e) return !!e.dirty;
        return !!readDraft(p);
    }
    window.addEventListener('pagehide', function () {
        Object.keys(S.files).forEach(function (k) { if (S.files[k].draftTimer) writeDraft(S.files[k]); });
    });
    function enc(v) { return encodeURIComponent(v); }
    function base(p) { return String(p || '').split(/[\\/]/).pop(); }
    function toast(text, kind) { if (typeof window.showToast === 'function') window.showToast(text, kind || 'info'); }
    function call(url, method, body) {
        var o = { method: method || 'GET', headers: { 'Content-Type': 'application/json' }, cache: 'no-store' };
        if (body !== undefined) o.body = JSON.stringify(body);
        return fetch(url, o).then(function (r) {
            return r.json().catch(function () { return {}; }).then(function (d) {
                return { ok: r.ok && d.ok !== false, status: r.status, data: d, error: d.error || '' };
            });
        }, function () {
            return { ok: false, status: 0, data: {}, error: 'HyperRelay could not be reached. Check the connection and try again.' };
        });
    }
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

    /* ---- which paths are a persona's */
    function loadPlaces() {
        return call('/api/persona/places').then(function (r) { if (r.ok) S.places = r.data.places; return S.places; });
    }
    function under(root, p) { var a = key(root), b = key(p); return !!a && (b === a || b.indexOf(a + '/') === 0); }
    function owns(path) {
        if (!path) return false;
        var k = key(path);
        if (S.files[k] || S.claims[k]) return true;
        var pl = S.places;
        return !!pl && /\.md$/i.test(String(path)) && /^([a-z]:[\\/]|[\\/])/i.test(String(path))
            && [pl.home, pl.builtin_roles, pl.project, pl.legacy_project].concat(pl.kept_folders || [])
                .some(function (root) { return under(root, path); });
    }
    function isBuiltin(path) { return !!S.places && under(S.places.builtin_roles, path); }

    /* ---- open: claimed here, then through the IDE's own open (the phone's wrapper
     * switches to its Files editor), which hands it back to load() */
    function openInEditor(path, opts) {
        if (!path) return Promise.resolve(false);
        S.claims[key(path)] = opts || {};
        var open = window.openFileInEditor;
        return Promise.resolve(typeof open === 'function' ? open(path) : load(path));
    }
    function load(path) {
        var ed = window.editorInstance;
        var opts = S.claims[key(path)] || {};
        delete S.claims[key(path)];
        if (!ed || !window.monaco) return Promise.resolve(false);
        return call('/api/persona/file?path=' + enc(path)).then(function (r) {
            if (!r.ok) {
                toast(r.error || 'The file could not be read just now. Try again.', 'error');
                return false;
            }
            if (r.data.folder) return openFolder(r.data, opts);
            var e = S.files[key(r.data.path)];
            var kept = null;
            if (!e) {
                e = { path: r.data.path, dirty: false, refused: '', outside: 0, gone: false };
                kept = r.data.read_only ? null : readDraft(r.data.path);
                e.model = window.monaco.editor.createModel(kept ? kept.text : (r.data.text || ''), 'markdown');
                e.model.onDidChangeContent(function () {
                    if (S.quiet) return;
                    setDirty(e, true);
                    if (S.active === e) syncBadge();
                });
                S.files[key(r.data.path)] = e;
            } else if (!e.dirty && e.model.getValue() !== (r.data.text || '')) {
                quietly(function () { e.model.setValue(r.data.text || ''); });
            }
            e.mtime = r.data.stamp;
            if (kept) {   // the words kept over a reload; the disk moved on since: the changed bar
                e.dirty = true;
                if (kept.stamp !== String(r.data.stamp)) { e.mtime = kept.stamp; e.outside = String(r.data.stamp); }
            }
            e.readOnly = !!r.data.read_only;
            e.notice = opts.notice !== undefined ? opts.notice : (r.data.notice || e.notice || '');
            e.shared = !!opts.shared || (!!e.shared && opts.shared === undefined);
            if (opts.copy) e.copy = opts.copy;
            e.gone = false;
            e.goneTo = null;
            show(e);
            if (typeof opts.carry === 'string' && opts.carry !== e.model.getValue()) {
                e.model.pushEditOperations([], [{ range: e.model.getFullModelRange(), text: opts.carry }], function () { return null; });
            }
            return true;
        });
    }
    function openFolder(data, opts) {
        if (window.PersonaRoots) window.PersonaRoots.reveal(data.path, { expand: true });
        if (data.pages && data.pages.length) return openInEditor(data.pages[0].path, opts);
        toast('Nothing written here yet. Its pages show in the Files panel, under Personas, as they are made.', 'info');
        return false;
    }
    function quietly(fn) { S.quiet = true; try { fn(); } finally { S.quiet = false; } }

    function show(e) {
        var ed = window.editorInstance;
        if (window.isDiffViewActive && typeof window.exitDiffView === 'function') window.exitDiffView();
        ['image-viewer', 'binary-viewer', 'task-viewer', 'monaco-diff-container'].forEach(function (id) {
            var n = document.getElementById(id);
            if (n) n.classList.add('hidden');
        });
        var mc = document.getElementById('monaco-container');
        if (mc) mc.classList.remove('hidden');
        if (window.welcomeOverlay && typeof window.welcomeOverlay.hide === 'function') window.welcomeOverlay.hide();
        S.active = e;
        window.currentOpenFile = e.path;
        var tab = document.getElementById('active-tab-name');
        if (tab) { tab.textContent = base(e.path); tab.setAttribute('data-full-path', e.path); }
        var crumb = document.getElementById('breadcrumb-path');
        if (crumb) crumb.textContent = crumbOf(e.path);
        var lang = document.getElementById('lang-status');
        if (lang) lang.textContent = 'Markdown';
        ed.setModel(e.model);
        ed.updateOptions({ readOnly: e.readOnly });
        document.dispatchEvent(new CustomEvent('hr:activeFileChanged', { detail: { path: e.path, persona: true } }));
        syncBadge();
        paint();
        if (window.PersonaRoots) window.PersonaRoots.reveal(e.path);
        start();
    }
    function crumbOf(path) {
        var pl = S.places || {};
        var rel = function (root, label) {
            return label + String(path).slice(String(root).length).replace(/[\\/]+/g, ' > ');
        };
        if (pl.builtin_roles && under(pl.builtin_roles, path)) return rel(pl.builtin_roles, 'Built-in roles');
        if (pl.home && under(pl.home, path)) return rel(pl.home, 'Personas ' + base(pl.home));
        return String(path).replace(/[\\/]+/g, ' > ');
    }
    function syncBadge() {
        var b = document.getElementById('file-modified');
        if (b) b.classList.toggle('hidden', !(S.active && S.active.dirty));
    }

    /* ---- the bar above the editor */
    function bar() {
        var n = document.getElementById('persona-file-bar');
        if (n) return n;
        var body = document.querySelector('.editor-body');
        if (!body || !body.parentNode) return null;
        n = h('div', { id: 'persona-file-bar', class: 'pf-bar', role: 'status', 'aria-live': 'polite', hidden: true });
        n.hidden = true;
        body.parentNode.insertBefore(n, body);
        return n;
    }
    function act(text, attr, fn, strong) {
        var a = { type: 'button', class: 'pf-btn' + (strong ? ' pf-yes' : ''), text: text, on: { click: fn } };
        a[attr] = '';
        return h('button', a);
    }
    function agentName() {
        var id = window.activeAgentId;
        var a = (window._cachedAgents || []).filter(function (x) { return x && x.id === id; })[0];
        return a ? (a.name || a.id) : '';
    }
    function paint() {
        var n = bar();
        if (!n) return;
        var e = S.active;
        n.textContent = '';
        var k = !e ? '' : e.refused ? 'refused' : e.outside ? 'changed' : e.gone ? 'gone'
            : e.used ? 'used' : e.copy ? 'copy' : e.readOnly ? 'builtin' : e.notice ? 'shared' : '';
        n.hidden = !k;
        n.setAttribute('data-k', k);
        if (!k) return;
        var words;
        var acts = [];
        if (k === 'refused') {
            words = /^Not saved/.test(e.refused) ? e.refused : 'Not saved: ' + e.refused;
            acts.push(act('Try again', 'data-pf-retry', function () { save(); }, true));
        } else if (k === 'changed') {
            words = 'This file changed outside the editor since it was opened. Your unsaved words are still here.';
            acts.push(act('Reload from disk', 'data-pf-reload', reload, true),
                act('Keep these words', 'data-pf-keep', keep));
        } else if (k === 'gone' && e.goneTo && e.goneTo.folder_gone) {   // fix1 F5: its folder went too
            words = e.goneTo.words;
            if (e.goneTo.moved_to) acts.push(act('Open it there', 'data-pf-there', function () { openThere(e); }, true));
        } else if (k === 'gone') {
            words = 'This file was deleted outside the editor. Save puts it back with the words shown here.';
        } else if (k === 'copy') {
            words = 'Your own copy: ' + e.copy.name + '. Edit it as you like; the built-in role stays as it was.';
            var who = agentName();
            if (who && e.copy.kind === 'roles') acts.push(act('Use it for ' + who, 'data-pf-use', function () { useCopy(e); }, true));
        } else if (k === 'used') {   // fix1 F4: what it did, and its Undo
            words = e.used.name + ' is ' + e.used.who + '\'s role now, in every chat with ' + e.used.who + '.';
            acts.push(act('Undo', 'data-pf-undo-use', function () { undoUse(e); }));
        } else if (k === 'builtin') {
            words = e.notice || 'Built-in role -- read only. Duplicate to edit.';
            acts.push(act('Duplicate to edit', 'data-pf-dup', function () { duplicate(e); }, true));
        } else {
            words = e.notice;
        }
        n.appendChild(h('span', { class: 'pf-words', 'data-pf-words': '', text: words }));
        if (acts.length) n.appendChild(h('span', { class: 'pf-acts' }, acts));
    }

    /* ---- save: the editor's Ctrl+S and Save hand a persona file here */
    function save() {
        var e = S.active;
        if (!e) return Promise.resolve(false);
        if (e.readOnly) {
            toast('Built-in role -- read only. Duplicate to edit, then save your copy.', 'warning');
            return Promise.resolve(false);
        }
        if (e.gone && e.goneTo && e.goneTo.folder_gone) {   // nothing to save into: the bar says where it went
            paint();
            toast(e.goneTo.words, 'warning');
            return Promise.resolve(false);
        }
        var text = e.model.getValue();
        var version = e.model.getAlternativeVersionId();
        return call('/api/persona/file', 'POST', { path: e.path, text: text, base_mtime_ns: e.mtime }).then(function (r) {
            if (r.ok) {
                e.mtime = r.data.stamp;
                e.refused = '';
                e.outside = 0;
                e.gone = false;
                if (e.model.getAlternativeVersionId() === version) setDirty(e, false);
                else laterDraft(e);   // typed during the save: the kept words carry the new stamp
                if (S.active === e) { syncBadge(); paint(); }
                toast('Saved ' + base(e.path) + '.', 'success');
                document.dispatchEvent(new CustomEvent('hr:personaFileSaved', { detail: { path: e.path } }));
                return true;
            }
            if (r.data && r.data.changed) { e.outside = r.data.stamp || '-1'; e.refused = ''; }
            else e.refused = r.error || NOT_SAVED;
            if (S.active === e) paint();
            return false;
        });
    }
    function reload() {
        var e = S.active;
        if (!e) return Promise.resolve(false);
        return call('/api/persona/file?path=' + enc(e.path)).then(function (r) {
            if (!r.ok) { e.refused = r.error || 'The file could not be read just now. Try again.'; paint(); return false; }
            quietly(function () { e.model.setValue(r.data.text || ''); });
            e.mtime = r.data.stamp;
            setDirty(e, false);
            e.outside = 0;
            e.refused = '';
            syncBadge();
            paint();
            return true;
        });
    }
    /* Keep these words: the next Save replaces the file's new version (the person chose it). */
    function keep() {
        var e = S.active;
        if (!e) return;
        if (e.outside && e.outside !== '-1') e.mtime = e.outside;
        e.outside = 0;
        if (e.dirty) laterDraft(e);
        paint();
        if (window.editorInstance) window.editorInstance.focus();
    }

    /* ---- Duplicate to edit, and Use it for <Name> */
    function libOf(path) {
        var folder = base(String(path).replace(/[\\/][^\\/]*$/, ''));
        return { kind: folder === 'personalities' ? 'personalities' : 'roles', id: base(path).replace(/\.md$/i, '') };
    }
    function duplicate(e) {
        var lib = libOf(e.path);
        return call('/api/persona/' + lib.kind + '/' + enc(lib.id) + '/duplicate', 'POST', {}).then(function (r) {
            if (!r.ok) { toast(r.error || 'It could not be duplicated just now. Try again.', 'error'); return false; }
            var made = r.data.entry;
            document.dispatchEvent(new CustomEvent('hr:personaLibraryChanged', { detail: { kind: lib.kind, id: made.id } }));
            if (window.PersonaRoots) window.PersonaRoots.refresh();
            return openInEditor(made.path, { notice: '', copy: { name: made.name, id: made.id, kind: lib.kind } });
        });
    }
    /* The role is the model's (every chat with it); a role per chat is part c's. */
    function setRole(id, roleId) {
        return call('/api/agents/manage', 'POST', { action: 'update_role', agent_id: id, role_id: roleId, origin: 'ide' })
            .then(function (r) {
                if (!r.ok) { toast('The role could not be set just now. ' + (r.error || 'Try again.'), 'error'); return false; }
                (window._cachedAgents || []).forEach(function (a) { if (a && a.id === id) a.role_id = roleId; });
                document.dispatchEvent(new CustomEvent('hyperrelay:roster-updated', { detail: { agentId: id, source: 'persona-files' } }));
                return true;
            });
    }
    function useCopy(e) {
        var id = window.activeAgentId;
        var a = (window._cachedAgents || []).filter(function (x) { return x && x.id === id; })[0];
        var used = { agentId: id, who: agentName(), was: (a && a.role_id) || 'default', name: e.copy.name, copy: e.copy };
        return setRole(id, e.copy.id).then(function (ok) {
            if (!ok) return false;
            e.used = used;
            e.copy = null;
            if (S.active === e) paint();
            return true;
        });
    }
    function undoUse(e) {
        var u = e.used;
        if (!u) return Promise.resolve(false);
        return setRole(u.agentId, u.was).then(function (ok) {
            if (!ok) return false;
            e.used = null;
            e.copy = u.copy;
            if (S.active === e) paint();
            toast(u.who + '\'s role is back as it was.', 'info');
            return true;
        });
    }

    /* fix1 F5: Open it there -- the file at its new place, carrying the unsaved words
     * (one undoable edit, so the editor shows them as not saved yet). */
    function openThere(e) {
        var to = e.goneTo && e.goneTo.moved_to;
        if (!to) return Promise.resolve(false);
        var carry = e.dirty ? e.model.getValue() : null;
        return Promise.resolve(openInEditor(to, { carry: carry })).then(function (ok) {
            if (ok) setDirty(e, false);   // the words live on in the file's new place
            return ok;
        });
    }

    /* ---- the outside-change poll (only this module's files) */
    function start() {
        if (S.timer) return;
        S.timer = setInterval(poll, POLL_MS);
        window.addEventListener('focus', poll);
    }
    function poll() {
        var e = S.active;
        if (S.inFlight || !e || window.currentOpenFile !== e.path) return;
        S.inFlight = true;
        call('/api/persona/file?meta=1&path=' + enc(e.path)).then(function (r) {
            S.inFlight = false;
            if (!r.ok || S.active !== e) return;
            if (!r.data.exists) {
                var to = r.data.folder_gone ? { folder_gone: true, moved_to: r.data.moved_to || '', words: r.data.words || '' } : null;
                if (!e.gone || JSON.stringify(to) !== JSON.stringify(e.goneTo || null)) { e.gone = true; e.goneTo = to; paint(); }
                return;
            }
            if (e.gone) { e.gone = false; e.goneTo = null; paint(); }
            var now = r.data.stamp;
            if (now === e.mtime || now === e.outside) return;
            if (e.dirty) { e.outside = now; paint(); return; }
            reload().then(function (ok) { if (ok) toast('Updated from disk: ' + base(e.path) + '.', 'info'); });
        });
    }

    /* A project file opened: the editor is editable again and the bar goes. */
    document.addEventListener('hr:activeFileChanged', function (ev) {
        var p = ev.detail && ev.detail.path;
        if (ev.detail && ev.detail.persona) return;
        if (p && owns(p)) return;
        S.active = null;
        var ed = window.editorInstance;
        if (ed && ed.getRawOptions && ed.getRawOptions().readOnly) ed.updateOptions({ readOnly: false });
        paint();
        if (window.PersonaRoots) window.PersonaRoots.select('');
    });
    document.addEventListener('hr:personaHomeChanged', loadPlaces);
    document.addEventListener('hr:personaChanged', loadPlaces);   // a persona kept or moved back
    loadPlaces();

    window.PersonaFiles = { owns: owns, isBuiltin: isBuiltin, openInEditor: openInEditor, load: load, save: save,
        syncBadge: syncBadge, reload: reload, places: function () { return S.places; }, loadPlaces: loadPlaces,
        hasDraft: hasDraft, draftKey: draftKey,
        active: function () { return S.active ? S.active.path : ''; } };
})();
