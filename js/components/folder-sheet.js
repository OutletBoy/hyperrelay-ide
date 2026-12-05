/*
 * folder-sheet.js -- "Open a project" drawn on the device that asked (phonefolder).
 *
 * Plan: docs/PLANS/ide-phone/2026-12-04-phonefolder-opening-a-project-from-the-phone-picks-on-the-phone.md
 *
 * At the PC, "Open project folder" opens the familiar Windows folder dialog.
 * From a phone (or any device that is not the PC) the server answers
 * POST /api/project/switch with {"status": "use-sheet"} -- it never opens a
 * window on an unattended PC -- and switchProject() (js/utils/ui-utilities.js)
 * calls window.FolderSheet.open().
 *
 * It looks and works like a file explorer's folder picker (the Windows
 * "Select Folder" dialog, Files by Google, iOS Files): a breadcrumb path bar
 * with a back arrow, Quick access (Recent projects, Desktop, Documents,
 * Downloads, the drives) in a left pane -- on the phone, the first screen,
 * "Locations" -- and one row per item with an icon, the name and the date
 * modified; files are shown dimmed and cannot be picked. A tap or click
 * SELECTS a folder; a double-click (or the row's chevron on the phone) goes
 * into it. "Open <name>" opens the selected folder, "Open this folder" the
 * one shown. New folder, Search and View (hidden folders, sort) are in the
 * toolbar; the pieces come from js/components/folder-sheet-rows.js and the
 * toolbar's behaviour from js/components/folder-sheet-tools.js.
 *
 * A native <dialog id="hr-folder-sheet">: full screen below 600 px, a centred
 * panel above. Escape and the phone's back gesture close it (a history entry
 * is pushed on open and taken back on close, and before the reload that
 * follows an open). Every name read from disk is set with textContent.
 */

(function () {
    'use strict';

    var R = window.FolderSheetRows;
    var RECENT_CAP = 20;
    var SKELETON_WAIT_MS = 120;
    var W = {
        title: 'Open a project', locations: 'Locations', recent: 'Recent projects', quick: 'Quick access',
        pc: 'This PC', open: 'Open this folder', openNamed: 'Open ', cancel: 'Cancel', up: 'Up one level',
        link: 'Link', goInto: 'Go into ', empty: 'This folder is empty',
        noAccess: "You don't have permission to open this folder", notReady: "This drive isn't ready",
        truncated: 'Showing the first 500 folders. Type to filter.',
        filesTruncated: "Some files aren't shown. Search to find one.",
        recentFailed: "Couldn't load recent projects.", openFailed: "Couldn't open that folder: ",
        listFailed: "Couldn't list that folder.", retry: 'Try again',
        keepEditing: 'Keep editing', openAnyway: 'Open anyway',
        colName: 'Name', colDate: 'Date modified', colType: 'Type'
    };

    var dlg = null;
    var ui = {};
    var view = { path: '', parent: null, atTop: true, rows: [], refused: false };
    var selected = null;                 // {path, name} -- what "Open" opens
    var going = null;                    // the folder being loaded, until its list arrives
    var opts = { hidden: false, sort: 'name', filter: '' };
    var seq = 0;
    var openBusy = false;
    var askPath = '';                    // the folder whose Open is waiting on the "lose unsaved text?" ask
    var closingByBack = false;
    var reloadAfterBack = false;
    var backDone = null;
    var backPending = null;        // resolves when the entry open() pushed has been taken back
    var entryId = '';              // names the history entry this page's last open() pushed
    var settled = true;            // this open's close bookkeeping has run

    function isPhone() { return window.matchMedia('(max-width: 599px)').matches; }

    function say(node, text) {
        node.textContent = text || '';
        node.hidden = !text;
    }

    function build() {
        var el = R.el;
        ui.up = R.iconButton('back', W.up, { 'data-folder-up': '', class: 'hr-folder-tool hr-folder-up' });
        ui.crumbList = el('ol', { class: 'hr-folder-crumb-list' });
        ui.editPath = R.iconButton('pencil', 'Type a path', { 'data-folder-edit-path': '', class: 'hr-folder-tool hr-folder-pencil' });
        ui.crumbEnd = el('button', { type: 'button', class: 'hr-folder-crumb-end', tabindex: '-1', 'aria-hidden': 'true',
            'data-folder-crumb-end': '' });
        ui.crumb = el('nav', { class: 'hr-folder-crumbs', 'aria-label': 'Folder path', 'data-folder-crumb': '' },
            [ui.crumbList, ui.crumbEnd]);
        ui.pathInput = el('input', { type: 'text', class: 'hr-folder-path-input', 'aria-label': 'Folder path',
            'data-folder-path-input': '', autocomplete: 'off', spellcheck: 'false', autocapitalize: 'off' });
        ui.pathForm = el('form', { class: 'hr-folder-path-form', 'data-folder-path-form': '', hidden: true }, [ui.pathInput]);
        ui.pathError = el('p', { class: 'hr-folder-inline-error', 'data-folder-path-error': '', role: 'alert', hidden: true });
        ui.searchBtn = R.iconButton('search', 'Search this folder', { 'data-folder-search-btn': '' });
        ui.newBtn = R.iconButton('newFolder', 'New folder', { 'data-folder-new': '' });
        ui.viewBtn = R.iconButton('view', 'View', { 'data-folder-view': '', 'aria-haspopup': 'true', 'aria-expanded': 'false' });
        ui.hidden = el('input', { type: 'checkbox', 'data-folder-hidden': '' });
        ui.sortName = el('input', { type: 'radio', name: 'hr-folder-sort', value: 'name', 'data-folder-sort': 'name', checked: true });
        ui.sortDate = el('input', { type: 'radio', name: 'hr-folder-sort', value: 'modified', 'data-folder-sort': 'modified' });
        ui.viewMenu = el('div', { class: 'hr-folder-menu', 'data-folder-view-menu': '', hidden: true, role: 'group', 'aria-label': 'View' }, [
            el('label', { class: 'hr-folder-menu-item' }, [ui.hidden, el('span', { text: 'Show hidden folders' })]),
            el('p', { class: 'hr-folder-menu-head', text: 'Sort by' }),
            el('label', { class: 'hr-folder-menu-item' }, [ui.sortName, el('span', { text: W.colName })]),
            el('label', { class: 'hr-folder-menu-item' }, [ui.sortDate, el('span', { text: W.colDate })])]);
        ui.filter = el('input', { type: 'search', class: 'hr-folder-filter', placeholder: 'Search this folder',
            'aria-label': 'Search this folder', 'data-folder-filter': '', autocomplete: 'off', spellcheck: 'false' });
        ui.searchClose = R.iconButton('close', 'Close search', { 'data-folder-search-close': '' });
        ui.searchBar = el('div', { class: 'hr-folder-searchbar', 'data-folder-searchbar': '', hidden: true }, [ui.filter, ui.searchClose]);
        ui.toolbar = el('div', { class: 'hr-folder-toolbar', 'data-folder-toolbar': '' }, [
            ui.up, el('div', { class: 'hr-folder-pathbox' }, [ui.crumb, ui.pathForm]), ui.editPath,
            ui.searchBtn, ui.newBtn, el('div', { class: 'hr-folder-menu-wrap' }, [ui.viewBtn, ui.viewMenu])]);

        ui.recentList = el('ul', { class: 'hr-folder-places-list', 'data-folder-recent-list': '' });
        ui.recentNote = el('p', { class: 'hr-folder-note', 'data-folder-recent-note': '', role: 'status', hidden: true });
        ui.recent = el('section', { class: 'hr-folder-group', 'data-folder-recent': '' }, [
            el('h3', { class: 'hr-folder-heading', text: W.recent }), ui.recentNote, ui.recentList]);
        ui.quickList = el('ul', { class: 'hr-folder-places-list', 'data-folder-quick-list': '' });
        ui.drivesList = el('ul', { class: 'hr-folder-places-list', 'data-folder-drives-list': '' });
        ui.places = el('nav', { class: 'hr-folder-places', 'data-folder-places': '', 'aria-label': W.locations }, [
            ui.recent,
            el('section', { class: 'hr-folder-group', 'data-folder-quick': '' }, [el('h3', { class: 'hr-folder-heading', text: W.quick }), ui.quickList]),
            el('section', { class: 'hr-folder-group', 'data-folder-drives': '' }, [el('h3', { class: 'hr-folder-heading', text: W.pc }), ui.drivesList])]);

        ui.colName = el('button', { type: 'button', class: 'hr-folder-col', 'data-sort-col': 'name', text: W.colName });
        ui.colDate = el('button', { type: 'button', class: 'hr-folder-col', 'data-sort-col': 'modified', text: W.colDate });
        ui.cols = el('div', { class: 'hr-folder-cols' }, [el('span', { class: 'hr-folder-col-icon', 'aria-hidden': 'true' }),
            ui.colName, ui.colDate, el('span', { class: 'hr-folder-col hr-folder-col-type', text: W.colType })]);
        ui.list = el('ul', { class: 'hr-folder-list', 'data-folder-list': '', 'aria-label': 'Folders and files' });
        ui.note = el('p', { class: 'hr-folder-note', 'data-folder-note': '', role: 'status', hidden: true });
        ui.main = el('section', { class: 'hr-folder-main', 'data-folder-browse': '' }, [ui.cols, ui.searchBar, ui.list, ui.note]);

        ui.error = el('p', { class: 'hr-folder-error', 'data-folder-error': '', role: 'alert', hidden: true });
        ui.askText = el('p', { class: 'hr-folder-ask-text', 'data-folder-ask-text': '' });
        ui.askKeep = el('button', { type: 'button', class: 'hr-folder-btn', 'data-folder-ask-keep': '', text: W.keepEditing });
        ui.askAnyway = el('button', { type: 'button', class: 'hr-folder-btn', 'data-folder-ask-anyway': '', text: W.openAnyway });
        ui.ask = el('div', { class: 'hr-folder-ask', 'data-folder-ask': '', role: 'alert', hidden: true },
            [ui.askText, el('div', { class: 'hr-folder-ask-btns' }, [ui.askKeep, ui.askAnyway])]);
        ui.open = el('button', { type: 'button', class: 'hr-folder-btn hr-folder-primary', 'data-folder-open': '', text: W.open });
        ui.cancel = el('button', { type: 'button', class: 'hr-folder-btn', 'data-folder-cancel': '', text: W.cancel });
        ui.title = el('h2', { id: 'hr-folder-title', class: 'hr-folder-title', text: W.title });
        dlg = el('dialog', { id: 'hr-folder-sheet', class: 'hr-folder-sheet', 'aria-labelledby': 'hr-folder-title',
            'data-screen': 'folder' }, [
            el('div', { class: 'hr-folder-head' }, [ui.title]), ui.toolbar, ui.pathError,
            el('div', { class: 'hr-folder-body' }, [ui.places, ui.main]),
            ui.error, ui.ask,
            el('div', { class: 'hr-folder-foot' }, [ui.cancel, ui.open])]);

        ui.cancel.addEventListener('click', close);
        ui.askKeep.addEventListener('click', function () { hideAsk(); close(); });
        ui.askAnyway.addEventListener('click', function () { var p = askPath; hideAsk(); openPath(p, true); });
        ui.up.addEventListener('click', up);
        ui.open.addEventListener('click', function () { openPath(selected ? selected.path : view.path); });
        ui.colName.addEventListener('click', function () { setSort('name'); });
        ui.colDate.addEventListener('click', function () { setSort('modified'); });
        dlg.addEventListener('close', onClosed);
        dlg.addEventListener('keydown', onKey);
        document.body.appendChild(dlg);
        window.FolderSheetTools.wire(api);
    }

    // --- loading and drawing the folder view ---

    function url(path) {
        return '/api/project/folders?path=' + encodeURIComponent(path || '') +
            '&hidden=' + (opts.hidden ? '1' : '0') + '&sort=' + opts.sort +
            '&filter=' + encodeURIComponent(opts.filter || '');
    }

    function fetchList(path) {
        return fetch(url(path)).then(function (r) {
            return r.json().catch(function () { return {}; }).then(function (body) {
                return { ok: r.ok, status: r.status, body: body };
            });
        }, function () { return { ok: false, status: 0, body: {} }; });
    }

    // Show `path` in the folder view. -> the body, or null (refused or overtaken).
    // Until the list arrives, Open and New folder wait: the folder on screen is
    // the one being left, never the one the person asked for.
    function show(path, fresh) {
        if (fresh) { window.FolderSheetTools.resetSearch(); selected = null; hideAsk(); }
        var mine = ++seq;
        setScreen('folder');
        going = path || '';
        dlg.setAttribute('aria-busy', 'true');
        refreshOpen();
        var shimmer = setTimeout(function () {
            if (mine === seq) { window.FolderSheetTools.listRedrawn(); ui.list.replaceChildren.apply(ui.list, R.skeleton(6)); say(ui.note, ''); }
        }, SKELETON_WAIT_MS);
        return fetchList(path).then(function (res) {
            clearTimeout(shimmer);
            if (mine !== seq) { return null; }
            going = null;
            dlg.removeAttribute('aria-busy');
            if (!res.ok) { renderRefused(path, res); return null; }
            render(res.body);
            return res.body;
        });
    }

    function drawCrumbs(path) {
        var parts = R.segments(path, W.pc);
        ui.crumbList.replaceChildren.apply(ui.crumbList, parts.map(function (part, i) {
            var last = i === parts.length - 1;
            var btn = R.el('button', { type: 'button', class: 'hr-folder-crumb' + (last ? ' is-here' : ''),
                'data-crumb-path': part.path, 'aria-current': last ? 'location' : null, title: part.path || W.pc,
                text: part.label });
            btn.addEventListener('click', function () {
                if (!part.path && isPhone()) { setScreen('locations'); return; }
                show(part.path, true);
            });
            return R.el('li', {}, [btn]);
        }));
        ui.crumb.setAttribute('data-path', path || '');
        ui.crumb.scrollLeft = ui.crumb.scrollWidth;
    }

    // `refused`: the listing of this folder was refused (no access, not ready,
    // gone, too slow), so it is not offered to Open or to New folder.
    function setView(path, parent, atTop, refused) {
        view = { path: path || '', parent: parent, atTop: !!atTop, rows: view.rows, refused: !!refused };
        drawCrumbs(view.path);
        refreshOpen();
    }

    function render(body) {
        setView(body.path || '', body.parent === undefined ? null : body.parent, body.at_top, false);
        var on = { select: select, go: function (row) { show(row.path, true); } };
        var folderKind = body.at_top && !body.path ? 'drive' : 'folder';
        var rows = (body.folders || []).map(function (row) { return R.listRow(row, folderKind, on, W); })
            .concat((body.files || []).map(function (row) { return R.listRow(row, 'file', on, W); }));
        view.rows = (body.folders || []).map(function (row) { return row.path; });
        if (!rows.length) {
            rows = [R.statePanel({ kind: 'empty', empty: true, text: W.empty })];
        }
        window.FolderSheetTools.listRedrawn();
        ui.list.replaceChildren.apply(ui.list, rows);
        say(ui.note, body.truncated ? W.truncated : (body.files_truncated ? W.filesTruncated : ''));
        markSelected();
        ui.colName.setAttribute('aria-sort', opts.sort === 'name' ? 'ascending' : 'none');
        ui.colDate.setAttribute('aria-sort', opts.sort === 'modified' ? 'descending' : 'none');
    }

    function renderRefused(path, res) {
        var status = res.status;
        var words = (res.body && res.body.message) || W.listFailed;
        setView(path, R.parentOf(path), !path, true);
        view.rows = [];
        var title = status === 403 ? W.noAccess : (status === 503 ? W.notReady : words);
        var detail = status === 403 || status === 503 ? words : '';
        var retry = status === 503 || status === 504 || status === 0 ? function () { show(path, false); } : null;
        var kind = { 403: 'no-access', 404: 'gone', 503: 'not-ready', 504: 'slow' }[status] || 'error';
        window.FolderSheetTools.listRedrawn();
        ui.list.replaceChildren(R.statePanel({ kind: kind, text: title }, detail, retry, W.retry));
        say(ui.note, '');
    }

    // --- picking ---

    // A folder is loading: the rows on screen belong to the folder being left.
    function moving() { return going !== null && going !== view.path; }
    // The folder a re-list (sort, filter, hidden) is for: the one loading, else the one shown.
    function target() { return going !== null ? going : view.path; }

    function select(row) {
        if (moving()) { return; }
        selected = selected && selected.path === row.path ? null : { path: row.path, name: R.baseName(row.path) || row.name };
        hideAsk();              // the ask was about the folder picked before
        markSelected();
        refreshOpen();
        focusRow(row.path);   // the picked row holds focus, so the ring never sits on another row
    }

    function markSelected() {
        Array.prototype.forEach.call(ui.list.querySelectorAll('.hr-folder-row[aria-pressed]'), function (btn) {
            var on = !!selected && btn.getAttribute('data-folder-path') === selected.path;
            btn.setAttribute('aria-pressed', on ? 'true' : 'false');
            btn.classList.toggle('is-selected', on);
        });
        var rows = ui.list.querySelectorAll('.hr-folder-row[aria-pressed]');
        var current = ui.list.querySelector('.hr-folder-row.is-selected') || rows[0];
        Array.prototype.forEach.call(rows, function (btn) { btn.tabIndex = btn === current ? 0 : -1; });
    }

    function refreshOpen() {
        var label = selected ? W.openNamed + selected.name : W.open;
        ui.open.textContent = label;
        ui.open.title = selected ? selected.path : (view.path || '');
        ui.open.disabled = openBusy || !!askPath || moving() || (!selected && (!view.path || view.refused));
        ui.newBtn.disabled = moving() || !view.path || view.refused;
    }

    function up() {
        if (dlg.getAttribute('data-screen') === 'locations') { return; }
        var parent = view.parent;
        if (parent === null || parent === undefined) { parent = view.atTop ? null : R.parentOf(view.path); }
        if (isPhone() && (view.atTop || !parent)) { setScreen('locations'); return; }
        if (parent === null) { return; }
        var from = view.path;
        show(parent, true).then(function (body) {
            if (body && from) { focusRow(from); }
        });
    }

    function focusRow(path) {
        var btn = ui.list.querySelector('.hr-folder-row[data-folder-path="' + (window.CSS && CSS.escape ? CSS.escape(path) : path) + '"]');
        if (btn) { btn.focus(); }
    }

    function setSort(by) {
        opts.sort = by === 'modified' ? 'modified' : 'name';
        ui.sortName.checked = opts.sort === 'name';
        ui.sortDate.checked = opts.sort === 'modified';
        if (dlg.getAttribute('data-screen') === 'folder') { show(target(), false); }
    }

    function setScreen(name) {
        dlg.setAttribute('data-screen', name);
        if (name === 'locations') {
            seq++;
            going = null;
            dlg.removeAttribute('aria-busy');
            selected = null;
            view = { path: '', parent: null, atTop: true, rows: [], refused: false };
            refreshOpen();
        }
    }

    // --- keyboard ---

    function onKey(e) {
        if (window.FolderSheetTools.onKey(e)) { return; }
        var inField = e.target && /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName);
        if ((e.key === 'Backspace' && !inField) || (e.key === 'ArrowUp' && e.altKey)) {
            e.preventDefault();
            up();
            return;
        }
        if (inField || !e.target.closest || !e.target.closest('[data-folder-list]')) { return; }
        var rows = Array.prototype.slice.call(ui.list.querySelectorAll('.hr-folder-row[aria-pressed]'));
        if (!rows.length) { return; }
        var at = rows.indexOf(e.target.closest('.hr-folder-row'));
        var next = null;
        if (e.key === 'ArrowDown') { next = rows[Math.min(rows.length - 1, at + 1)]; }
        if (e.key === 'ArrowUp') { next = rows[Math.max(0, at - 1)]; }
        if (e.key === 'Home') { next = rows[0]; }
        if (e.key === 'End') { next = rows[rows.length - 1]; }
        if (next) {
            e.preventDefault();
            if (moving()) { return; }
            selected = { path: next.getAttribute('data-folder-path'), name: R.baseName(next.getAttribute('data-folder-path')) };
            hideAsk();
            markSelected();
            refreshOpen();
            next.focus();
            return;
        }
        if (e.key === 'Enter' && at >= 0) {
            e.preventDefault();
            show(rows[at].getAttribute('data-folder-path'), true).then(function () { focusFirst(); });
        }
    }

    function focusFirst() {
        var target = dlg.getAttribute('data-screen') === 'locations' ? ui.places.querySelector('button')
            : (ui.list.querySelector('.hr-folder-row[tabindex="0"]') || ui.up);
        if (target) { target.focus(); }
    }

    // --- Quick access: recent projects, places, drives ---

    function pickLocation(entry) {
        var start = entry.select ? R.parentOf(entry.path) : entry.path;
        if (entry.select && entry.exists !== false && start !== null) {
            show(start, true).then(function (body) {
                if (!body) { return; }
                selected = { path: entry.path, name: entry.name || R.baseName(entry.path) };
                markSelected();
                refreshOpen();
                focusRow(entry.path);
            });
            return;
        }
        show(entry.path, true).then(function () { focusFirst(); });
    }

    function drawPlaces(body) {
        var places = (body && body.places) || [];
        ui.quickList.replaceChildren.apply(ui.quickList, places.map(function (p) {
            return R.placeRow(p, R.PLACE_ICON[p.place] || 'folder', '', pickLocation, { 'data-place-path': p.path });
        }));
        var drives = body && body.at_top && !body.path ? (body.folders || []) : [];
        ui.drivesList.replaceChildren.apply(ui.drivesList, drives.map(function (d) {
            var name = (d.label || 'Local Disk') + ' (' + d.name.replace(/[\\/]+$/, '') + ')';
            return R.placeRow({ name: name, path: d.path, state: d.state }, 'drive', '', pickLocation, { 'data-drive-path': d.path });
        }));
        if (body && body.path === '/') {
            ui.drivesList.replaceChildren(R.placeRow({ name: '/', path: '/' }, 'drive', '', pickLocation, { 'data-drive-path': '/' }));
        }
    }

    // The places and drives, or -- when the top-level list failed -- the words and
    // Try again, so the phone's first screen never shows empty headings.
    function drawTop(res) {
        drawPlaces(res.ok ? res.body : null);
        if (!res.ok) {
            ui.drivesList.replaceChildren(R.statePanel({ kind: 'error', text: W.listFailed }, '', function () {
                fetchList('').then(drawTop);
            }, W.retry));
        }
    }

    // Re-read on every open: what the PC opened meanwhile shows up.
    function loadRecent() {
        say(ui.recentNote, '');
        ui.recentList.replaceChildren();
        ui.recent.hidden = true;
        return fetch('/api/project/recent').then(function (r) {
            if (!r.ok) { throw new Error('status ' + r.status); }
            return r.json();
        }).then(function (data) {
            var seen = {};
            var rows = (data && Array.isArray(data.recent_projects) ? data.recent_projects : [])
                .filter(function (e) {
                    if (!e || typeof e.path !== 'string') { return false; }
                    var key = e.path.toLowerCase().replace(/[\\/]+$/, '');
                    if (seen[key]) { return false; }     // one row per folder, the newest
                    seen[key] = true;
                    return true;
                }).slice(0, RECENT_CAP);
            ui.recentList.replaceChildren.apply(ui.recentList, rows.map(function (e) {
                var entry = { path: e.path, name: e.name || R.baseName(e.path), exists: e.exists, select: true,
                    state: e.state || (e.exists === false ? 'gone' : 'ok') };
                var sub = R.midCut(e.path, 44);
                return R.placeRow(entry, 'clock', sub, pickLocation, { 'data-recent-path': e.path,
                    class: 'hr-folder-place' + (e.exists === false ? ' is-gone' : '') });
            }));
            ui.recent.hidden = rows.length === 0;
        }).catch(function () {
            ui.recent.hidden = false;
            say(ui.recentNote, W.recentFailed);
        });
    }

    // --- opening ---

    // Opening reloads the page under the new project, so unsaved editor text is
    // kept in this tab first (js/components/stale-page-bar.js) and offered back
    // on the next page. When this browser can't keep it, the sheet asks before
    // anything is opened; `anyway` is the person's answer to that ask.
    function keepUnsaved(anyway) {
        var none = { ok: true, count: 0, undo: function () {} };
        if (anyway || typeof window.hrKeepUnsaved !== 'function') { return Promise.resolve(none); }
        return Promise.resolve().then(window.hrKeepUnsaved).catch(function () {
            return { ok: false, count: 1, undo: function () {} };
        });
    }

    function askFirst(path, count) {
        askPath = path;
        ui.askText.textContent = window.HrStalePage.words.ask(Math.max(1, count || 0));
        ui.ask.hidden = false;
        ui.askKeep.focus();             // the safe choice takes focus
    }

    // While the ask shows, its two buttons are the only way on (Cancel still closes).
    function hideAsk() {
        askPath = '';
        if (ui.ask) { ui.ask.hidden = true; refreshOpen(); }
    }

    function openPath(path, anyway) {
        if (!path || openBusy || moving()) { return Promise.resolve(false); }
        openBusy = true;
        refreshOpen();
        say(ui.error, '');
        hideAsk();
        return keepUnsaved(anyway).then(function (kept) {
            if (!kept.ok) { askFirst(path, kept.count); return false; }
            return postOpen(path).then(function (done) {
                if (!done) { kept.undo(); }      // nothing opened: what was kept before stays as it was
                return done;
            });
        }).then(function (done) {
            if (!done) { openBusy = false; refreshOpen(); }
            return done;
        });
    }

    function postOpen(path) {
        return fetch('/api/project/open', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ path: path })
        }).then(function (r) {
            return r.json().catch(function () { return {}; });
        }).then(function (data) {
            if (data && data.status === 'success') {
                reloadPage();
                return true;
            }
            say(ui.error, W.openFailed + ((data && (data.message || data.error)) || 'Unknown error'));
            return false;
        }).catch(function (e) {
            say(ui.error, W.openFailed + (e && e.message ? e.message : 'Unknown error'));
            return false;
        });
    }

    // The entry open() pushed is taken back first, so the reloaded page's first
    // Back press leaves the page instead of doing nothing.
    function reloadPage() {
        if (ownEntry()) {
            reloadAfterBack = true;
            history.back();
            setTimeout(function () { if (reloadAfterBack) { window.location.reload(); } }, 800);
            return;
        }
        window.location.reload();
    }

    // --- open and close ---

    // True only on the entry this page's open() pushed. A reload keeps an
    // entry's state, so a marker alone may belong to a sheet that is long gone.
    function ownEntry() {
        var st = history.state;
        return !!(st && st.folderSheet && entryId && st.sheetEntry === entryId);
    }

    // The sheet is not open here, so a marker on this entry (from before a
    // reload, or reached by Forward) makes it a plain page entry again.
    function dropStaleMark() {
        var st = history.state;
        if (!st || !st.folderSheet) { return; }
        var rest = {};
        Object.keys(st).forEach(function (k) { if (k !== 'folderSheet' && k !== 'sheetEntry') { rest[k] = st[k]; } });
        try { history.replaceState(Object.keys(rest).length ? rest : null, ''); } catch (e) { /* a sandboxed page */ }
    }

    function onPopState() {
        if (reloadAfterBack) { reloadAfterBack = false; window.location.reload(); return; }
        if (backDone) { backDone(); return; }
        if (dlg && dlg.open) {
            closingByBack = true;
            dlg.close();
            return;
        }
        dropStaleMark();
    }

    // The dialog's 'close' event is queued, so a close followed at once by an
    // open() would see the old entry still marked: open() settles the close
    // first, once per open, and the late event then finds nothing to do.
    function onClosed() {
        if (!dlg.open) { settleClose(); }
    }

    function settleClose() {
        if (settled) { return; }
        settled = true;
        window.FolderSheetTools.reset();
        seq++;
        going = null;
        hideAsk();
        dlg.removeAttribute('aria-busy');
        if (!closingByBack && !reloadAfterBack && ownEntry()) {
            // Cancel or Escape: take back the entry open() pushed. A re-open waits
            // for it, so the late popstate cannot close the new sheet.
            backPending = new Promise(function (resolve) {
                var finish = function () { backDone = null; backPending = null; resolve(); };
                backDone = finish;
                setTimeout(function () { if (backDone === finish) { finish(); } }, 1000);
            });
            history.back();
        }
        closingByBack = false;
    }

    function open() {
        if (dlg && !dlg.open) { settleClose(); }       // closed natively, its event not yet run
        if (backPending) { return backPending.then(open); }
        if (!dlg) { build(); }
        if (dlg.open) { return Promise.resolve(); }
        say(ui.error, '');
        say(ui.note, '');
        hideAsk();
        selected = null;
        openBusy = false;
        opts.filter = '';
        ui.list.replaceChildren();
        entryId = Date.now().toString(36) + '-' + Math.random().toString(36).slice(2);
        try { history.pushState({ folderSheet: 1, sheetEntry: entryId }, ''); } catch (e) { /* a sandboxed page */ }
        dlg.showModal();
        settled = false;
        var phone = isPhone();
        setScreen(phone ? 'locations' : 'folder');
        var recent = loadRecent();
        var mine = seq;
        var top = fetchList('').then(function (res) {
            drawTop(res);
            if (phone) { return res.body; }
            var start = res.ok && res.body.active_parent;
            if (!start) {
                if (mine === seq) { if (res.ok) { render(res.body); } else { renderRefused('', res); } }
                return res.body;
            }
            // The open project's own folder, when it can be listed; else This PC,
            // unless the person has already gone somewhere else meanwhile.
            return show(start, true).then(function (inner) {
                if (!inner && seq === mine + 1 && res.ok && view.path === start) { render(res.body); }
                return inner || res.body;
            });
        });
        return Promise.all([recent, top]).then(function () { focusFirst(); });
    }

    function close() {
        if (dlg && dlg.open) { dlg.close(); }
    }

    var api = {
        ui: ui, W: W, R: R, opts: opts, show: show, setSort: setSort, select: select, focusFirst: focusFirst,
        isPhone: isPhone, currentPath: target, shownPath: function () { return view.path; },
        isAtTop: function () { return view.atTop; }, dialog: function () { return dlg; },
        selectPath: function (path) {
            selected = { path: path, name: R.baseName(path) };
            markSelected();
            refreshOpen();
            focusRow(path);
        }
    };

    dropStaleMark();               // no sheet is open as the page loads
    window.addEventListener('popstate', onPopState);
    window.FolderSheet = { open: open, close: close, _midCut: R.midCut };
})();
