/*
 * folder-sheet-tools.js -- the folder sheet's toolbar (phonefolder).
 *
 * window.FolderSheetTools, wired by js/components/folder-sheet.js:
 *   - the path box: tap the empty end of the breadcrumb bar or the pencil (or
 *     Ctrl+L / F4) and the bar becomes an editable path; Enter goes there; a
 *     bad path says "Can't open that folder" inline and keeps the box; Escape
 *     puts the breadcrumbs back;
 *   - Search: the search icon opens a field over the list that filters the
 *     folder shown (the server filters, so a 5,000-folder list still narrows);
 *   - View: Show hidden folders and Sort by (Name, Date modified);
 *   - New folder: a row at the top whose name is edited in place; Enter makes
 *     it (POST /api/project/mkdir), Escape cancels, a refusal shows inline.
 * Escape closes the innermost open thing first; only then the sheet.
 */

(function () {
    'use strict';

    var FILTER_WAIT_MS = 200;
    var S = null;              // the sheet's api
    var filterTimer = 0;
    var newRow = null;

    function say(node, text) {
        node.textContent = text || '';
        node.hidden = !text;
    }

    // --- the path box ---

    function editPath() {
        var ui = S.ui;
        if (S.dialog().getAttribute('data-screen') !== 'folder') { return; }
        ui.crumb.hidden = true;
        ui.pathForm.hidden = false;
        ui.pathInput.value = S.currentPath();
        say(ui.pathError, '');
        ui.pathInput.focus();
        ui.pathInput.select();
    }

    function endPathEdit() {
        var ui = S.ui;
        ui.pathForm.hidden = true;
        ui.crumb.hidden = false;
        say(ui.pathError, '');
    }

    function goTyped(e) {
        e.preventDefault();
        var ui = S.ui;
        var typed = ui.pathInput.value.trim().replace(/^"(.*)"$/, '$1');
        if (!typed) { return; }
        ui.pathInput.setAttribute('aria-busy', 'true');
        fetch('/api/project/folders?path=' + encodeURIComponent(typed) + '&hidden=0&filter=').then(function (r) {
            return r.json().catch(function () { return {}; }).then(function (body) { return { ok: r.ok, body: body }; });
        }, function () { return { ok: false, body: {} }; }).then(function (res) {
            ui.pathInput.removeAttribute('aria-busy');
            if (!res.ok) {
                say(ui.pathError, "Can't open that folder. " + ((res.body && res.body.message) || ''));
                ui.pathInput.focus();
                return;
            }
            endPathEdit();
            S.show(res.body.path, true).then(function () { S.focusFirst(); });
        });
    }

    // --- search ---

    function openSearch() {
        var ui = S.ui;
        ui.searchBar.hidden = false;
        ui.searchBtn.setAttribute('aria-expanded', 'true');
        ui.filter.focus();
    }

    function resetSearch() {
        if (!S) { return; }
        clearTimeout(filterTimer);
        S.ui.filter.value = '';
        S.opts.filter = '';
        S.ui.searchBar.hidden = true;
        S.ui.searchBtn.setAttribute('aria-expanded', 'false');
    }

    function closeSearch() {
        var had = !!S.opts.filter;
        resetSearch();
        if (had) { S.show(S.currentPath(), false); }
        S.ui.searchBtn.focus();
    }

    // --- the View menu ---

    function toggleMenu(force) {
        var ui = S.ui;
        var show = force === undefined ? ui.viewMenu.hidden : force;
        ui.viewMenu.hidden = !show;
        ui.viewBtn.setAttribute('aria-expanded', show ? 'true' : 'false');
        if (show) { ui.hidden.focus(); }
    }

    // --- New folder ---

    function startNewFolder() {
        var ui = S.ui;
        if (!S.currentPath() || newRow) { if (newRow) { newRow.input.focus(); } return; }
        var R = S.R;
        var input = R.el('input', { type: 'text', class: 'hr-folder-new-input', value: 'New folder',
            'aria-label': 'New folder name', 'data-folder-new-input': '', autocomplete: 'off', spellcheck: 'false' });
        var err = R.el('p', { class: 'hr-folder-inline-error', 'data-folder-new-error': '', role: 'alert', hidden: true });
        var li = R.el('li', { class: 'hr-folder-item is-new' }, [
            R.el('div', { class: 'hr-folder-new' }, [R.icon('folder'), input]), err]);
        newRow = { li: li, input: input, err: err, busy: false };
        var state = ui.list.querySelector('[data-folder-state="empty"]');
        if (state) { state.remove(); }
        ui.list.insertBefore(li, ui.list.firstChild);
        input.addEventListener('keydown', function (e) {
            if (e.key === 'Enter') { e.preventDefault(); makeFolder(); }
        });
        input.focus();
        input.select();
    }

    function cancelNewFolder() {
        if (!newRow) { return; }
        newRow.li.remove();
        newRow = null;
        if (!S.ui.list.children.length) {
            S.ui.list.appendChild(S.R.statePanel({ kind: 'empty', empty: true, text: S.W.empty }));
        }
        S.ui.newBtn.focus();
    }

    // The list was drawn again (a folder shown): a half-typed new folder goes with it.
    function listRedrawn() {
        newRow = null;
    }

    function makeFolder() {
        if (!newRow || newRow.busy) { return; }
        var row = newRow;
        row.busy = true;
        say(row.err, '');
        var parent = S.shownPath();     // the folder the row is drawn in, never one still loading
        fetch('/api/project/mkdir', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ parent: parent, name: row.input.value })
        }).then(function (r) { return r.json().catch(function () { return {}; }); }, function () {
            return { message: "Couldn't reach the IDE. Check the connection and try again." };
        }).then(function (data) {
            row.busy = false;
            if (!data || data.status !== 'success') {
                say(row.err, (data && data.message) || "Couldn't make that folder.");
                row.input.focus();
                return;
            }
            if (newRow === row) { newRow = null; }
            if (S.currentPath() !== parent) { return; }   // the person went elsewhere meanwhile
            S.show(parent, false).then(function (body) { if (body) { S.selectPath(data.path); } });
        });
    }

    // --- keys: Escape closes the innermost thing first ---

    function onKey(e) {
        var ui = S.ui;
        if (e.key === 'Escape') {
            var handled = true;
            if (!ui.viewMenu.hidden) { toggleMenu(false); ui.viewBtn.focus(); }
            else if (newRow) { cancelNewFolder(); }
            else if (!ui.pathForm.hidden) { endPathEdit(); ui.editPath.focus(); }
            else if (!ui.searchBar.hidden) { closeSearch(); }
            else { handled = false; }
            if (handled) { e.preventDefault(); e.stopPropagation(); }
            return handled;
        }
        if ((e.key === 'l' || e.key === 'L') && (e.ctrlKey || e.metaKey) || e.key === 'F4') {
            e.preventDefault();
            editPath();
            return true;
        }
        if (e.target === ui.pathInput || e.target === ui.filter || (newRow && e.target === newRow.input)) {
            return e.key !== 'Escape' && e.key !== 'Tab' ? (e.stopPropagation(), true) : false;
        }
        return false;
    }

    function reset() {
        if (!S) { return; }
        resetSearch();
        toggleMenu(false);
        endPathEdit();
        newRow = null;
    }

    function wire(api) {
        S = api;
        var ui = api.ui;
        ui.editPath.addEventListener('click', editPath);
        ui.crumbEnd.addEventListener('click', editPath);
        ui.pathForm.addEventListener('submit', goTyped);
        ui.pathInput.addEventListener('blur', function () {
            setTimeout(function () {
                if (!ui.pathForm.hidden && document.activeElement !== ui.pathInput && ui.pathError.hidden) { endPathEdit(); }
            }, 150);
        });
        ui.searchBtn.addEventListener('click', function () { if (ui.searchBar.hidden) { openSearch(); } else { closeSearch(); } });
        ui.searchClose.addEventListener('click', closeSearch);
        ui.filter.addEventListener('input', function () {
            clearTimeout(filterTimer);
            filterTimer = setTimeout(function () {
                S.opts.filter = ui.filter.value || '';
                S.show(S.currentPath(), false);
            }, FILTER_WAIT_MS);
        });
        ui.viewBtn.addEventListener('click', function () { toggleMenu(); });
        ui.hidden.addEventListener('change', function () {
            S.opts.hidden = ui.hidden.checked;
            if (api.dialog().getAttribute('data-screen') === 'folder') { S.show(S.currentPath(), false); }
        });
        ui.sortName.addEventListener('change', function () { if (ui.sortName.checked) { S.setSort('name'); } });
        ui.sortDate.addEventListener('change', function () { if (ui.sortDate.checked) { S.setSort('modified'); } });
        ui.newBtn.addEventListener('click', startNewFolder);
        api.dialog().addEventListener('click', function (e) {
            if (!ui.viewMenu.hidden && !e.target.closest('.hr-folder-menu-wrap')) { toggleMenu(false); }
        });
    }

    window.FolderSheetTools = { wire: wire, onKey: onKey, reset: reset, resetSearch: resetSearch, listRedrawn: listRedrawn };
})();
