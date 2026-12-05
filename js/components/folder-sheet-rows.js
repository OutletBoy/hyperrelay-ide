/*
 * folder-sheet-rows.js -- the pieces the folder sheet draws (phonefolder).
 *
 * window.FolderSheetRows: el() (no innerHTML anywhere), real inline-SVG icons
 * (never an icon-font glyph, so an icon never draws as an empty box when a
 * font fails to load), the breadcrumb segments of a path, the list rows
 * (folders, dimmed files, drives), the Quick access rows, the skeleton rows
 * and the state panel. Every name read from disk is set with textContent.
 * The behaviour lives in js/components/folder-sheet.js.
 */

(function () {
    'use strict';

    var SVG = 'http://www.w3.org/2000/svg';
    // Simple stroke drawings on a 24 x 24 grid, drawn for this sheet.
    var PATHS = {
        folder: 'M3 6.5A1.5 1.5 0 0 1 4.5 5h4.2l2 2h8.8A1.5 1.5 0 0 1 21 8.5v9a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 17.5z',
        file: 'M6.5 3h7.5l4 4v13.5a.5.5 0 0 1-.5.5h-11a.5.5 0 0 1-.5-.5v-17a.5.5 0 0 1 .5-.5z M14 3v4h4',
        drive: 'M4 14h16v5H4z M6 14l2-8h8l2 8 M16.5 16.5h.01',
        back: 'M15 5l-7 7 7 7',
        pencil: 'M4 20h4L19.5 8.5a2.1 2.1 0 0 0-3-3L5 17z M14.5 7.5l3 3',
        search: 'M10.5 4a6.5 6.5 0 1 0 0 13 6.5 6.5 0 0 0 0-13z M15.5 15.5L20 20',
        newFolder: 'M3 6.5A1.5 1.5 0 0 1 4.5 5h4.2l2 2h8.8A1.5 1.5 0 0 1 21 8.5v9a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 17.5z M12 10v6 M9 13h6',
        view: 'M4 7h9 M17 7h3 M4 17h3 M11 17h9 M15 5v4 M9 15v4',
        chevron: 'M9 5l7 7-7 7',
        clock: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z M12 7.5V12l3 2',
        desktop: 'M3.5 4.5h17v11h-17z M8 20h8 M12 15.5V20',
        documents: 'M6.5 3h7.5l4 4v13.5a.5.5 0 0 1-.5.5h-11a.5.5 0 0 1-.5-.5v-17a.5.5 0 0 1 .5-.5z M9 12h6 M9 16h6',
        downloads: 'M12 4v11 M7.5 10.5L12 15l4.5-4.5 M5 20h14',
        close: 'M6 6l12 12 M18 6L6 18',
        alert: 'M12 3l9.5 17h-19z M12 10v4 M12 17h.01'
    };
    var PLACE_ICON = { desktop: 'desktop', documents: 'documents', downloads: 'downloads' };

    function el(tag, props, kids) {
        var node = document.createElement(tag);
        Object.keys(props || {}).forEach(function (key) {
            var value = props[key];
            if (value === null || value === undefined || value === false) { return; }
            if (key === 'class') { node.className = value; return; }
            if (key === 'text') { node.textContent = value; return; }
            node.setAttribute(key, value === true ? '' : value);
        });
        (kids || []).forEach(function (kid) { if (kid) { node.appendChild(kid); } });
        return node;
    }

    function icon(name, extra) {
        var svg = document.createElementNS(SVG, 'svg');
        svg.setAttribute('viewBox', '0 0 24 24');
        svg.setAttribute('aria-hidden', 'true');
        svg.setAttribute('focusable', 'false');
        svg.setAttribute('class', 'hr-folder-icon hr-folder-icon-' + name + (extra ? ' ' + extra : ''));
        var path = document.createElementNS(SVG, 'path');
        path.setAttribute('d', PATHS[name] || PATHS.file);
        svg.appendChild(path);
        return svg;
    }

    function iconButton(name, label, attrs) {
        var props = Object.assign({ type: 'button', class: 'hr-folder-tool', 'aria-label': label, title: label }, attrs || {});
        return el('button', props, [icon(name)]);
    }

    function isWindowsPath(path) {
        return /^[A-Za-z]:/.test(path) || path.indexOf('\\') !== -1;
    }

    // [{label, path}] from This PC down to the folder shown.
    function segments(path, top) {
        var out = [{ label: top, path: '' }];
        if (!path) { return out; }
        if (/^[\\/]{2}/.test(path)) {                          // a network path, at the PC only
            var share = path.slice(2).split(/[\\/]+/).filter(Boolean);
            var head = '\\\\' + share.slice(0, 2).join('\\');
            out.push({ label: head, path: head });
            share.slice(2).forEach(function (part) { head += '\\' + part; out.push({ label: part, path: head }); });
            return out;
        }
        if (isWindowsPath(path)) {
            var parts = path.split(/[\\/]+/).filter(Boolean);
            var acc = '';
            parts.forEach(function (part, i) {
                acc = i === 0 ? part + '\\' : (acc.replace(/\\$/, '') + '\\' + part);
                out.push({ label: i === 0 ? part.replace(/\\$/, '') : part, path: acc });
            });
            return out;
        }
        var bits = path.split('/').filter(Boolean);
        var run = '';
        bits.forEach(function (part) { run += '/' + part; out.push({ label: part, path: run }); });
        return out;
    }

    function parentOf(path) {
        if (!path) { return null; }
        if (isWindowsPath(path)) {
            var trimmed = path.replace(/[\\/]+$/, '');
            if (/^[A-Za-z]:$/.test(trimmed)) { return ''; }        // a drive root: up is This PC
            var cut = trimmed.lastIndexOf('\\');
            if (cut < 0) { return ''; }
            var up = trimmed.slice(0, cut);
            return /^[A-Za-z]:$/.test(up) ? up + '\\' : up;
        }
        if (path === '/') { return ''; }
        var at = path.replace(/\/+$/, '').lastIndexOf('/');
        return at <= 0 ? '/' : path.slice(0, at);
    }

    function baseName(path) {
        var parts = String(path || '').split(/[\\/]+/).filter(Boolean);
        return parts.length ? parts[parts.length - 1] : String(path || '');
    }

    function when(seconds) {
        if (typeof seconds !== 'number' || !isFinite(seconds)) { return ''; }
        try {
            return new Date(seconds * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });
        } catch (e) {
            return new Date(seconds * 1000).toLocaleString();
        }
    }

    function typeOf(row, kind) {
        if (kind === 'drive') { return 'Drive'; }
        if (kind === 'folder') { return 'File folder'; }
        var dot = row.name.lastIndexOf('.');
        return dot > 0 && dot < row.name.length - 1 ? row.name.slice(dot + 1).toUpperCase() + ' file' : 'File';
    }

    function driveName(row) {
        var letter = row.name.replace(/[\\/]+$/, '');
        return (row.label || 'Local Disk') + ' (' + letter + ')';
    }

    var STATE_WORDS = { 'not-ready': 'Not ready', 'not-responding': 'Not responding', gone: 'Not found',
        network: 'Network folder' };

    // kind: 'folder' | 'file' | 'drive'. on: {select(row), go(row)}.
    function listRow(row, kind, on, words) {
        var shown = kind === 'drive' ? driveName(row) : row.name;
        var nameKids = [el('span', { class: 'hr-folder-name', text: shown })];
        if (row.link) { nameKids.push(el('span', { class: 'hr-folder-tag', text: words.link })); }
        if (row.state && row.state !== 'ok') {
            nameKids.push(el('span', { class: 'hr-folder-tag', text: STATE_WORDS[row.state] || row.state }));
        }
        var main = el('button', {
            type: 'button', class: 'hr-folder-row', title: row.path,
            'data-folder-path': row.path, 'data-kind': kind,
            'aria-pressed': kind === 'file' ? null : 'false',
            'aria-disabled': kind === 'file' ? 'true' : null, tabindex: '-1'
        }, [icon(kind === 'drive' ? 'drive' : kind), el('span', { class: 'hr-folder-cell-name' }, nameKids),
            el('span', { class: 'hr-folder-cell-date', text: when(row.modified) }),
            el('span', { class: 'hr-folder-cell-type', text: typeOf(row, kind) })]);
        var kids = [main];
        if (kind !== 'file') {
            main.addEventListener('click', function () { on.select(row, kind); });
            main.addEventListener('dblclick', function () { on.go(row); });
            var go = el('button', { type: 'button', class: 'hr-folder-go', 'data-folder-go': row.path,
                'aria-label': words.goInto + shown, title: words.goInto + shown }, [icon('chevron')]);
            go.addEventListener('click', function () { on.go(row); });
            kids.push(go);
        }
        return el('li', { class: 'hr-folder-item is-' + kind }, kids);
    }

    function placeRow(entry, iconName, sub, onPick, attrs) {
        var kids = [icon(iconName), el('span', { class: 'hr-folder-place-text' }, [
            el('span', { class: 'hr-folder-name', text: entry.name }),
            sub ? el('span', { class: 'hr-folder-sub', text: sub }) : null])];
        if (entry.state && entry.state !== 'ok') {
            kids.push(el('span', { class: 'hr-folder-tag', text: STATE_WORDS[entry.state] || entry.state }));
        }
        var btn = el('button', Object.assign({ type: 'button', class: 'hr-folder-place', title: entry.path },
            attrs || {}), kids);
        btn.addEventListener('click', function () { onPick(entry); });
        return el('li', {}, [btn]);
    }

    function skeleton(count) {
        var rows = [];
        for (var i = 0; i < count; i++) {
            rows.push(el('li', { class: 'hr-folder-skel', 'aria-hidden': 'true' }, [el('span'), el('span')]));
        }
        return rows;
    }

    // A whole-list state: empty, no access, not ready, too slow, gone.
    function statePanel(title, detail, retry, retryWords) {
        var kids = [icon(title.empty ? 'folder' : 'alert'), el('p', { class: 'hr-folder-state-title', text: title.text })];
        if (detail) { kids.push(el('p', { class: 'hr-folder-state-detail', text: detail })); }
        if (retry) {
            var btn = el('button', { type: 'button', class: 'hr-folder-btn', 'data-folder-retry': '', text: retryWords });
            btn.addEventListener('click', retry);
            kids.push(btn);
        }
        return el('li', { class: 'hr-folder-state', 'data-folder-state': title.kind, role: 'status' }, kids);
    }

    // A long path keeps its start and its end; the middle gives way.
    function midCut(text, max) {
        text = String(text || '');
        if (text.length <= max) { return text; }
        var keep = Math.max(4, max - 3);
        var head = Math.ceil(keep * 0.4);
        return text.slice(0, head) + '...' + text.slice(text.length - (keep - head));
    }

    window.FolderSheetRows = {
        el: el, icon: icon, iconButton: iconButton, segments: segments, parentOf: parentOf,
        baseName: baseName, when: when, listRow: listRow, placeRow: placeRow, skeleton: skeleton,
        statePanel: statePanel, midCut: midCut, PLACE_ICON: PLACE_ICON
    };
})();
