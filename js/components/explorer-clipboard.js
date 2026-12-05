// js/components/explorer-clipboard.js
// explorerpro-1 (D1): Cut / Copy / Paste of files and folders, Copy Path,
// Copy Relative Path, and Add to Chat.
//
// Cut and Copy remember the chosen items inside the explorer (explorerpro-2:
// one or many; a cut item is dimmed until it is pasted or Escape cancels the
// cut). Paste into a folder:
//   * a copy gets VS Code's names -- "a copy.txt", "a copy 2.txt" -- so a
//     paste never lands on an existing name (the server picks the name);
//   * a cut moves the item, and when the folder already has that name the
//     move is REFUSED and said, never written over.
// Copy Path is the full path on this computer; Copy Relative Path is the path
// inside the project; both use this computer's separator, like VS Code.
// Several items: one path per line. A cut item that could not be moved (its
// name was taken) stays cut, so it can be pasted somewhere else.

'use strict';

import { toastText } from './explorer-delete.js';

let _clip = null;        // {mode: 'cut'|'copy', items: [{path, name}]}
let _root = null;        // {root, sep} from /api/files/root

function _base(path) {
    return path.split('/').pop();
}

function _plural(n, word) {
    return n + ' ' + word + (n === 1 ? '' : 's');
}

// "'a', 'b' and 3 more": short enough for one toast line.
function _names(names) {
    const shown = names.slice(0, 3).map(n => "'" + n + "'");
    const rest = names.length - shown.length;
    return shown.join(', ') + (rest > 0 ? ' and ' + rest + ' more' : '');
}

function _list(paths) {
    return (Array.isArray(paths) ? paths : [paths]).filter(Boolean);
}

function _markCut() {
    document.querySelectorAll('#file-tree .is-cut').forEach(el => el.classList.remove('is-cut'));
    if (!_clip || _clip.mode !== 'cut') return;
    for (const item of _clip.items) {
        const row = document.querySelector('#file-tree [data-path="' + CSS.escape(item.path) + '"]');
        if (row) row.classList.add('is-cut');
    }
}

export function hasClip() {
    return !!_clip;
}

export function remember(mode, paths) {
    const items = _list(paths).map(path => ({ path, name: _base(path) }));
    if (!items.length) return;
    _clip = { mode, items };
    _markCut();
    const what = items.length === 1 ? "'" + items[0].name + "' -- paste it" : _plural(items.length, 'item') + ' -- paste them';
    toastText((mode === 'cut' ? 'Cut ' : 'Copied ') + what + ' into a folder', 'info');
}

// Escape in the tree: a cut is cancelled; a copy stays ready to paste again.
export function cancelCut() {
    if (_clip && _clip.mode === 'cut') {
        _clip = null;
        _markCut();
        return true;
    }
    return false;
}

// After the tree is drawn again, the dimmed row has to be found again.
export function refreshCutMark() {
    _markCut();
}

async function _json(response) {
    try { return await response.json(); } catch (e) { return {}; }
}

// A request that never reaches the server is a failure with words, so the
// paste still says what moved and keeps the rest cut.
async function _pasteOne(clip, item, folder) {
    try {
        return await _pasteRequest(clip, item, folder);
    } catch (e) {
        return { error: 'could not reach the server' };
    }
}

async function _pasteRequest(clip, item, folder) {
    if (clip.mode === 'copy') {
        const response = await (window.hrProjectFetch || fetch)('/api/files/copy', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ src: item.path, dest_dir: folder }),
        });
        const data = await _json(response);
        if (!response.ok) return { error: data.error || ('HTTP ' + response.status) };
        return { made: data.path };
    }
    const target = folder ? folder + '/' + item.name : item.name;
    if (target === item.path) return { same: true };
    const response = await (window.hrProjectFetch || fetch)('/api/files/rename', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ old_path: item.path, new_path: target }),
    });
    const data = await _json(response);
    if (response.status === 409) return { clash: true };
    if (!response.ok) return { error: data.error || ('HTTP ' + response.status) };
    return { made: target };
}

/**
 * Paste into `folder` ('' = the project's top level).
 * Resolves to the new project-relative paths (empty when nothing landed).
 */
export async function pasteInto(folder) {
    if (!_clip) return [];
    const clip = _clip;
    const where = folder || 'the project';
    const made = [];
    const clashes = [];
    const errors = [];
    const kept = [];
    for (const item of clip.items) {
        const result = await _pasteOne(clip, item, folder);
        if (result.made) made.push(result.made);
        else if (result.clash) { clashes.push(item.name); kept.push(item); }
        else if (result.error) { errors.push("'" + item.name + "': " + result.error); kept.push(item); }
    }
    // ONE toast per paste: toasts share one corner, so a second would cover
    // the first and its news (a clash, a failure) would go unread.
    const said = [];
    if (made.length) {
        const what = made.length === 1 ? "'" + _base(made[0]) + "'" : _plural(made.length, 'item');
        said.push(clip.mode === 'copy' ? 'Pasted ' + what + '.' : 'Moved ' + what + " to '" + where + "'.");
    }
    if (clashes.length === 1) {
        said.push("A file or folder named '" + clashes[0] + "' already exists in '" + where + "'. " +
            (made.length ? 'It was not moved.' : 'Nothing was moved.'));
    } else if (clashes.length > 1) {
        said.push(_names(clashes) + " already exist in '" + where + "' and were not moved.");
    }
    if (errors.length) {
        said.push('Could not ' + (clip.mode === 'copy' ? 'paste ' : 'move ') + errors.slice(0, 3).join('; ') +
            (errors.length > 3 ? ' and ' + (errors.length - 3) + ' more' : '') + '.');
    }
    const kind = errors.length ? 'error' : (clashes.length ? 'warning' : 'success');
    if (said.length) toastText(said.join(' '), kind);
    if (clip.mode === 'cut') {
        _clip = kept.length ? { mode: 'cut', items: kept } : null;
        _markCut();
    }
    return made;
}

async function _projectRoot() {
    if (_root) return _root;
    const response = await fetch('/api/files/root');
    if (!response.ok) throw new Error('HTTP ' + response.status);
    _root = await response.json();
    return _root;
}

// The open project can change; the next Copy Path asks again.
export function forgetRoot() {
    _root = null;
}

export async function copyPath(paths, relative) {
    const list = _list(paths);
    if (!list.length) return null;
    try {
        const info = await _projectRoot();
        const text = list.map((path) => {
            const native = path.split('/').join(info.sep);
            return relative ? native : info.root.replace(/[\\/]+$/, '') + info.sep + native;
        }).join('\n');
        await navigator.clipboard.writeText(text);
        const whose = list.length === 1 ? "'" + _base(list[0]) + "'" : _plural(list.length, 'item');
        toastText((relative ? 'Copied the relative path of ' : 'Copied the path of ') + whose, 'success');
        return text;
    } catch (e) {
        toastText('Could not copy the path: ' + e.message, 'error');
        return null;
    }
}

// Add to Chat: an @-mention of the file at the end of the message box, the
// same chip a file dragged onto the chat becomes (dropmention).
export function addToChat(paths) {
    const list = _list(paths);
    if (!list.length) {
        toastText('Add to Chat takes files. Choose one or more files.', 'warning');
        return false;
    }
    const box = document.getElementById('prompt-input');
    if (!box || typeof window.insertDroppedItems !== 'function') {
        toastText('The chat box is not ready yet.', 'warning');
        return false;
    }
    const range = document.createRange();
    range.selectNodeContents(box);
    range.collapse(false);
    const text = box.textContent || '';
    const spaceBefore = text.length > 0 && !/\s$/.test(text);
    window.insertDroppedItems(range, list.map(path => ({ kind: 'mention', path })), { spaceBefore, spaceAfter: true });
    toastText('Added ' + (list.length === 1 ? "'" + _base(list[0]) + "'" : _plural(list.length, 'file')) + ' to the chat',
        'success');
    return true;
}
