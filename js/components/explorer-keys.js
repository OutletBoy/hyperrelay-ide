// js/components/explorer-keys.js
// explorerpro-2 (D3): moving around the tree with the keyboard.
//
// With a row of the tree focused (never while typing in a box -- the caller
// checks that first):
//   Up / Down        the row above / below (Shift: grow the selection)
//   Home / End       the first / last row on screen (Shift: grow)
//   Right            a closed folder opens; an open folder steps to its first
//                    row; a file does nothing
//   Left             an open folder closes; anything else steps to its folder
//   letters          type-to-find: jump to the next row on screen whose name
//                    starts with what was typed. Typing the same letter again
//                    goes to the next match; a pause of TYPE_RESET_MS, a
//                    click or any other key starts a fresh search.
//
// The actions (Enter, F2, Delete, Ctrl+C ...) are NOT here: they are in the
// one action table, explorer-actions.js, beside the menu that shows them.

'use strict';

import * as sel from './explorer-selection.js';

// How long a pause ends a type-to-find word. VS Code's list uses a similar
// short window; long enough to type "rea", short enough to start over.
export const TYPE_RESET_MS = 750;

let _typed = '';
let _typedAt = 0;

export function resetTypeFind() {
    _typed = '';
}

function _name(row) {
    return row.dataset.path.split('/').pop().toLowerCase();
}

function _go(path, grow) {
    if (!path) return;
    if (grow) sel.rangeTo(path, false);
    else sel.selectOnly(path);
    sel.focusRow();
}

function _step(rows, at, delta) {
    if (rows.length === 0) return null;
    if (at === -1) return rows[delta > 0 ? 0 : rows.length - 1];
    const next = Math.max(0, Math.min(rows.length - 1, at + delta));
    return rows[next];
}

function _typeToFind(ch, rows, at) {
    const now = Date.now();
    if (now - _typedAt > TYPE_RESET_MS) _typed = '';
    _typedAt = now;
    if (!_typed && ch === ' ') return false;
    _typed += ch;
    // "rrr" cycles through names starting with r; "re" narrows from here.
    const same = /^(.)\1*$/.test(_typed);
    const needle = same ? ch : _typed;
    const start = same ? at + 1 : Math.max(at, 0);
    for (let i = 0; i < rows.length; i++) {
        const row = rows[(start + i) % rows.length];
        if (_name(row).indexOf(needle) === 0) {
            _go(row.dataset.path, false);
            return true;
        }
    }
    return true;   // no match: the focus stays, the letter is still eaten
}

/**
 * Handle a navigation key. Returns true when the key was used (the caller
 * then prevents the browser's default).
 * @param {KeyboardEvent} e
 * @param {object} ctx
 * @param {function(string): boolean} ctx.isOpen   is this folder open?
 * @param {function(string, boolean)} ctx.setOpen  open or close a folder
 */
export function navigate(e, ctx) {
    if (e.ctrlKey || e.metaKey || e.altKey) { resetTypeFind(); return false; }
    const rows = sel.visibleRows();
    const focus = sel.focusPath();
    const at = rows.findIndex(r => r.dataset.path === focus);
    const row = at === -1 ? null : rows[at];
    const grow = e.shiftKey;

    if (e.key.length === 1) return _typeToFind(e.key.toLowerCase(), rows, at);
    resetTypeFind();
    switch (e.key) {
        case 'ArrowDown':
        case 'ArrowUp': {
            const next = _step(rows, at, e.key === 'ArrowDown' ? 1 : -1);
            if (next) _go(next.dataset.path, grow);
            return true;
        }
        case 'Home':
        case 'End': {
            const next = rows.length ? rows[e.key === 'Home' ? 0 : rows.length - 1] : null;
            if (next) _go(next.dataset.path, grow);
            return true;
        }
        case 'ArrowRight': {
            if (grow || !row) return !!row;
            if (row.dataset.kind !== 'folder') return true;
            if (!ctx.isOpen(focus)) {
                ctx.setOpen(focus, true);
                return true;
            }
            const first = rows[at + 1];
            if (first && first.dataset.path.indexOf(focus + '/') === 0) _go(first.dataset.path, false);
            return true;
        }
        case 'ArrowLeft': {
            if (grow || !row) return !!row;
            if (row.dataset.kind === 'folder' && ctx.isOpen(focus)) {
                ctx.setOpen(focus, false);
                return true;
            }
            const cut = focus.lastIndexOf('/');
            if (cut !== -1) _go(focus.slice(0, cut), false);
            return true;
        }
        default:
            return false;
    }
}
