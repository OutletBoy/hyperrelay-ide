// js/components/explorer-selection.js
// explorerpro-2 (D3): which rows are chosen, and which one has the focus.
//
// The model VS Code's lists use: ONE focused row (where the keys act, drawn
// with an outline) and ANY number of chosen rows (drawn filled). A click
// chooses one row, Ctrl-click adds or removes a row, Shift-click chooses the
// run of rows ON SCREEN between the last plain or Ctrl click (the anchor) and
// the clicked row -- a closed folder's hidden files are never part of a run.
//
// Accessibility: the tree is role=tree, aria-multiselectable; each row is a
// treeitem carrying aria-selected, and exactly ONE row is in the Tab order
// (tabindex 0, "roving"); the others are -1. With no rows at all the tree box
// itself takes the Tab stop so the explorer can still be reached.
//
// A row that goes out of sight (its folder closed) stops being chosen, so an
// action on "the selection" can never reach a file the person cannot see.

'use strict';

let _getTree = () => null;
const _chosen = new Set();
let _focus = '';      // the focused row's path ('' = none yet)
let _anchor = '';     // where a Shift range starts

export function initSelection(getTree) {
    _getTree = getTree;
}

function _allRows() {
    const tree = _getTree();
    return tree ? Array.from(tree.querySelectorAll('[data-path]')) : [];
}

export function rowFor(path) {
    const tree = _getTree();
    return tree && path ? tree.querySelector('[data-path="' + CSS.escape(path) + '"]') : null;
}

/** A row is on screen when no folder above it is closed. */
export function isShown(row) {
    return !!row && !(row.parentElement && row.parentElement.closest('[data-children-of].hidden'));
}

/** The rows a person can see, top to bottom. */
export function visibleRows() {
    return _allRows().filter(isShown);
}

export function focusPath() {
    return _focus;
}

export function hasSelection() {
    return _chosen.size > 0;
}

export function isChosen(path) {
    return _chosen.has(path);
}

/** Chosen paths in screen order. */
export function chosenPaths() {
    return _allRows().map(r => r.dataset.path).filter(p => _chosen.has(p));
}

function _under(path, folder) {
    return path.indexOf(folder + '/') === 0;
}

/** Drop any path whose folder is also in the list: the folder covers it. */
export function topmost(paths) {
    return paths.filter(p => !paths.some(q => q !== p && _under(p, q)));
}

/**
 * What an action started from `path` acts on: the whole selection when
 * `path` is one of the chosen rows, otherwise `path` alone.
 */
export function targets(path) {
    if (!path) return [];
    return _chosen.has(path) ? topmost(chosenPaths()) : [path];
}

/**
 * Where a key acts: the focused row when it is chosen, else the first chosen
 * row; '' when nothing is chosen (the keys then act on the empty space).
 */
export function keyPath() {
    if (_chosen.size === 0) return '';
    if (_chosen.has(_focus)) return _focus;
    return chosenPaths()[0] || '';
}

export function selectOnly(path) {
    _chosen.clear();
    if (path) _chosen.add(path);
    _focus = path || _focus;
    _anchor = path || '';
    apply();
}

export function toggle(path) {
    if (_chosen.has(path)) _chosen.delete(path); else _chosen.add(path);
    _focus = path;
    _anchor = path;
    apply();
}

/** Choose the run from the anchor to `path` (added to the selection with Ctrl). */
export function rangeTo(path, additive) {
    const rows = visibleRows().map(r => r.dataset.path);
    const from = rows.indexOf(_anchor);
    const to = rows.indexOf(path);
    if (from === -1 || to === -1) { selectOnly(path); return; }
    if (!additive) _chosen.clear();
    const lo = Math.min(from, to);
    const hi = Math.max(from, to);
    for (let i = lo; i <= hi; i++) _chosen.add(rows[i]);
    _focus = path;
    apply();
}

export function selectAll() {
    _chosen.clear();
    visibleRows().forEach(r => _chosen.add(r.dataset.path));
    if (!_focus && _chosen.size) _focus = chosenPaths()[0];
    apply();
}

/** Nothing chosen (the focus stays where it is, as the Tab stop). */
export function clear() {
    _chosen.clear();
    apply();
}

/** Back to just the focused row. */
export function collapseToFocus() {
    selectOnly(_focus);
}

/** Move the focus without changing what is chosen. */
export function setFocus(path) {
    _focus = path;
    apply();
}

/**
 * After a folder closed or the tree was drawn again: forget rows that are
 * gone, un-choose rows that are out of sight, and move a hidden focus up to
 * the nearest folder still on screen.
 */
export function prune() {
    for (const path of Array.from(_chosen)) {
        if (!isShown(rowFor(path))) _chosen.delete(path);
    }
    if (_anchor && !isShown(rowFor(_anchor))) _anchor = '';
    let f = _focus;
    while (f && !isShown(rowFor(f))) {
        const at = f.lastIndexOf('/');
        f = at === -1 ? '' : f.slice(0, at);
    }
    _focus = f;
    apply();
}

/** Draw the state onto the rows: classes, aria-selected, the one Tab stop. */
export function apply() {
    const tree = _getTree();
    if (!tree) return;
    const rows = _allRows();
    let stop = rowFor(_focus);
    if (!isShown(stop)) stop = rows.find(isShown) || null;
    for (const row of rows) {
        const chosen = _chosen.has(row.dataset.path);
        row.classList.toggle('is-selected', chosen);
        row.setAttribute('aria-selected', chosen ? 'true' : 'false');
        row.classList.toggle('is-focused', row === stop && !!_focus);
        row.setAttribute('tabindex', row === stop ? '0' : '-1');
    }
    tree.setAttribute('tabindex', stop ? '-1' : '0');
}

/** Give the keyboard focus to the focused row (or the tree when it is empty). */
export function focusRow() {
    const tree = _getTree();
    if (!tree) return;
    const row = rowFor(_focus);
    const target = isShown(row) ? row : (tree.querySelector('[tabindex="0"]') || tree);
    target.focus({ preventScroll: true });
    if (target !== tree) target.scrollIntoView({ block: 'nearest' });
}
