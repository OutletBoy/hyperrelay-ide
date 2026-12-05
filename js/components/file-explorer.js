// js/components/file-explorer.js
// T6.5: File Explorer -- tree rendering, selection, right-click menu, file CRUD.
// explorerpro-1 (2026-09-23): the menu changes with what was clicked
// (explorer-menu.js, from the one action table in explorer-actions.js), names
// are typed in the tree (explorer-inline-edit.js), delete goes to the Recycle
// Bin or asks (explorer-delete.js), cut/copy/paste and Copy Path live in
// explorer-clipboard.js. Rows are built with DOM calls, so a file name is
// always shown as text. Folders that were open stay open when the tree is
// drawn again.
// explorerpro-2 (2026-09-25): several rows can be chosen (click, Ctrl-click,
// Shift-click, Shift+arrows, Ctrl+A -- explorer-selection.js), the keyboard
// moves around the tree and finds names as they are typed (explorer-keys.js),
// and Cut / Copy / Delete / Copy Path / Add to Chat act on every chosen row.
// The tree is an ARIA tree with one roving Tab stop.

import { initExplorerMenu, openExplorerMenu } from './explorer-menu.js';
import { actionForKey } from './explorer-actions.js';
import { startInlineCreate, startInlineRename } from './explorer-inline-edit.js';
import { confirmAndDelete, confirmAndDeleteMany, toastText } from './explorer-delete.js';
import * as clip from './explorer-clipboard.js';
import * as sel from './explorer-selection.js';
import { navigate, resetTypeFind } from './explorer-keys.js';

// ================================================================
// STATE
// ================================================================
let contextMenuTargetPath = '';  // what the open menu was opened on
let selectedExplorerPath = '';   // the folder the header's New File / New Folder create in
let _lastTree = {};              // the nested tree last drawn
const _expanded = new Set();     // folders shown open

// Exposed for the header buttons' onclick="createNewFile(selectedExplorerPath)".
Object.defineProperty(window, 'selectedExplorerPath', {
    get: () => selectedExplorerPath,
    set: (v) => { selectedExplorerPath = v; },
    configurable: true
});

function _tree() {
    return document.getElementById('file-tree');
}

function _clear(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
}

function _parent(path) {
    const at = path.lastIndexOf('/');
    return at === -1 ? '' : path.slice(0, at);
}

function _rowFor(path) {
    return sel.rowFor(path);
}

function _kindOf(path) {
    const row = _rowFor(path);
    return row ? row.dataset.kind : 'empty';
}

function _childrenOf(path) {
    const tree = _tree();
    return tree ? tree.querySelector('[data-children-of="' + CSS.escape(path) + '"]') : null;
}

function _announce(text) {
    const status = document.getElementById('explorer-status');
    if (status) status.textContent = text;
}

// Build nested tree structure from flat file list
function buildFileTree(files) {
    const root = {};
    // Defense-in-depth: a non-array payload (e.g. a 500 error body like
    // {"ok":false,"error":...}) must not crash the build with
    // "files.forEach is not a function".
    if (!Array.isArray(files)) return root;
    files.forEach(path => {
        // Handle empty directories (paths ending with /)
        const isEmptyDir = path.endsWith('/');
        const cleanPath = isEmptyDir ? path.slice(0, -1) : path;
        const parts = cleanPath.split('/').filter(p => p);

        let current = root;
        parts.forEach((part, index) => {
            const isLastPart = index === parts.length - 1;
            if (!current[part]) {
                // If it's a file (last part and not empty dir), set to null; otherwise it's a folder
                current[part] = (isLastPart && !isEmptyDir) ? null : {};
            }
            if (current[part] !== null) {
                current = current[part];
            }
        });
    });
    return root;
}

// Sprint 12.7 S3: dot state class resolver. State is 'dirty' | 'danger' | other.
function _dotClass(state) {
    if (state === 'dirty') return 'dot dirty';
    if (state === 'danger') return 'dot danger';
    return 'dot';
}

// Special files that get unique styling in the explorer
const SPECIAL_FILES = {
    'HEARTBEAT.md': {
        icon: 'ri-heart-pulse-fill',
        iconColor: 'text-red-400',
        nameClass: 'explorer-heartbeat-file',
        displayPrefix: '🫀 ',
    },
};

function getFileIcon(filename) {
    const special = SPECIAL_FILES[filename];
    if (special) {
        return `${special.icon} ${special.iconColor}`;
    }
    const ext = filename.split('.').pop().toLowerCase();
    const icons = {
        'py': 'ri-file-code-line text-blue-400',
        'js': 'ri-javascript-line text-yellow-400',
        'html': 'ri-html5-line text-orange-500',
        'css': 'ri-css3-line text-blue-300',
        'json': 'ri-brackets-line text-yellow-300',
        'md': 'ri-markdown-line text-gray-300',
        'txt': 'ri-file-text-line text-gray-400',
        'bat': 'ri-terminal-line text-green-400'
    };
    return icons[ext] || 'ri-file-line text-gray-400';
}

function _icon(className) {
    const i = document.createElement('i');
    i.className = className;
    i.setAttribute('aria-hidden', 'true');
    return i;
}

function _name(text, extraClass) {
    const span = document.createElement('span');
    span.className = 'exp-file-name' + (extraClass ? ' ' + extraClass : '');
    span.textContent = text;
    return span;
}

// ARIA: every row is a treeitem at its depth (VS Code's flat tree model).
function _treeitem(el, fullPath) {
    el.setAttribute('role', 'treeitem');
    el.setAttribute('aria-level', String(fullPath.split('/').length));
    el.setAttribute('aria-selected', 'false');
    el.setAttribute('tabindex', '-1');
}

function _folderRow(name, fullPath, padding, open) {
    const el = document.createElement('div');
    _treeitem(el, fullPath);
    el.setAttribute('aria-expanded', open ? 'true' : 'false');
    el.className = 'exp-folder flex items-center py-0.5 cursor-pointer hover:bg-[#2a2d2e] text-gray-400 hover:text-gray-100 whitespace-nowrap text-xs';
    el.setAttribute('data-path', fullPath);
    el.setAttribute('data-kind', 'folder');
    el.setAttribute('data-expanded', open ? 'true' : 'false');
    el.style.paddingLeft = `${padding}px`;
    const arrow = _icon('ri-arrow-right-s-line mr-0.5 text-gray-500 transition-transform folder-arrow');
    arrow.style.transform = open ? 'rotate(90deg)' : 'rotate(0deg)';
    el.appendChild(arrow);
    el.appendChild(_icon('ri-folder-3-fill mr-1.5 text-yellow-500'));
    el.appendChild(_name(name));
    return el;
}

function _fileRow(name, fullPath, padding, state) {
    const el = document.createElement('div');
    const special = SPECIAL_FILES[name];
    el.className = 'exp-file' + (state === 'danger' ? ' danger' : '');
    _treeitem(el, fullPath);
    el.setAttribute('data-path', fullPath);
    el.setAttribute('data-kind', 'file');
    el.style.paddingLeft = `${padding}px`;
    const dot = document.createElement('span');
    dot.className = _dotClass(state);
    el.appendChild(dot);
    el.appendChild(_icon(getFileIcon(name)));
    el.appendChild(special ? _name(special.displayPrefix + name, special.nameClass) : _name(name));
    // dropmention D5: a file dragged onto the chat box becomes an @-mention
    // of this path (composer-image-drop.js reads the type).
    el.draggable = true;
    return el;
}

// Render file tree recursively
function renderTree(node, container, prefix = '', stateFor = null) {
    const entries = Object.entries(node).sort((a, b) => {
        const aIsFolder = a[1] !== null;
        const bIsFolder = b[1] !== null;
        if (aIsFolder && !bIsFolder) return -1;
        if (!aIsFolder && bIsFolder) return 1;
        return a[0].localeCompare(b[0]);
    });

    entries.forEach(([name, content], index) => {
        const fullPath = prefix ? `${prefix}/${name}` : name;
        const padding = fullPath.split('/').length * 12 + 8;
        const place = (el) => {
            el.setAttribute('aria-setsize', String(entries.length));
            el.setAttribute('aria-posinset', String(index + 1));
            return el;
        };
        if (content !== null) {
            const open = _expanded.has(fullPath);
            container.appendChild(place(_folderRow(name, fullPath, padding, open)));
            const childrenBox = document.createElement('div');
            // The id is file-references.js highlightInExplorer's contract.
            childrenBox.id = `folder-${fullPath.replace(/\//g, '-')}`;
            childrenBox.setAttribute('data-children-of', fullPath);
            if (!open) childrenBox.classList.add('hidden');
            container.appendChild(childrenBox);
            renderTree(content, childrenBox, fullPath, stateFor);
        } else {
            const state = stateFor ? stateFor(fullPath) : 'none';
            container.appendChild(place(_fileRow(name, fullPath, padding, state)));
        }
    });
}

// ================================================================
// OPEN / CLOSED FOLDERS AND THE SELECTION
// ================================================================
function _setExpanded(path, open) {
    const row = _rowFor(path);
    const box = _childrenOf(path);
    if (!row || !box) return;
    box.classList.toggle('hidden', !open);
    row.setAttribute('data-expanded', open ? 'true' : 'false');
    row.setAttribute('aria-expanded', open ? 'true' : 'false');
    const arrow = row.querySelector('.folder-arrow');
    if (arrow) arrow.style.transform = open ? 'rotate(90deg)' : 'rotate(0deg)';
    if (open) _expanded.add(path); else _expanded.delete(path);
    // Rows that went out of sight stop being chosen; a hidden focus moves up.
    if (!open) { sel.prune(); _syncFolder(); }
}

function _toggle(path) {
    const box = _childrenOf(path);
    if (box) _setExpanded(path, box.classList.contains('hidden'));
}

function _reveal(path) {
    const parts = path.split('/');
    for (let i = 1; i < parts.length; i++) _setExpanded(parts.slice(0, i).join('/'), true);
}

// Folders opened by other code (highlightInExplorer) count as open too.
function _captureExpanded() {
    const tree = _tree();
    if (!tree) return;
    tree.querySelectorAll('[data-children-of]').forEach(box => {
        const path = box.getAttribute('data-children-of');
        if (box.classList.contains('hidden')) _expanded.delete(path); else _expanded.add(path);
    });
}

function _collapseAll() {
    const tree = _tree();
    tree.querySelectorAll('[data-kind="folder"]').forEach(row => _setExpanded(row.dataset.path, false));
    _expanded.clear();
    _announce('All folders collapsed');
}

// The header's New File / New Folder create beside what the keys act on.
function _syncFolder() {
    const path = sel.keyPath();
    selectedExplorerPath = !path ? '' : (_kindOf(path) === 'folder' ? path : _parent(path));
}

function _select(path) {
    if (path) sel.selectOnly(path); else sel.clear();
    _syncFolder();
}

function _selectAfterDraw(paths) {
    const list = Array.isArray(paths) ? paths : [paths];
    list.forEach(_reveal);
    sel.selectOnly(list[0]);
    list.slice(1).forEach(p => { if (!sel.isChosen(p)) sel.toggle(p); });
    if (list.length > 1) sel.setFocus(list[0]);
    _syncFolder();
    const row = _rowFor(list[0]);
    if (row) row.scrollIntoView({ block: 'nearest' });
}

function _focusTree() {
    sel.focusRow();
}

// clickopen: a file opened from the chat is shown and chosen in the tree,
// VS Code's "reveal in explorer". The keyboard focus stays where it was.
// A row the tree does not have yet (a file made since) gets one fresh draw.
async function revealInExplorer(path) {
    if (!path) return false;
    if (!_rowFor(path)) await loadFileTree();
    const row = _rowFor(path);
    if (!row) return false;
    _reveal(path);
    _select(path);
    row.scrollIntoView({ block: 'nearest' });
    return true;
}

function _siblings(folder) {
    let node = _lastTree;
    if (folder) {
        for (const part of folder.split('/')) {
            node = node && node[part];
            if (!node) return new Set();
        }
    }
    return new Set(Object.keys(node || {}).map(n => n.toLowerCase()));
}

// Load file tree from server
async function loadFileTree() {
    const tree = _tree();
    try {
        const response = await fetch('/api/files/list');
        if (!response.ok) throw new Error('HTTP ' + response.status);
        const files = await response.json();
        if (!Array.isArray(files)) throw new Error('Unexpected file-list payload');
        _captureExpanded();
        _lastTree = buildFileTree(files);
        // A redraw replaces every row; the keyboard focus must not fall out
        // of the tree to the page when it was in it.
        const hadFocus = tree.contains(document.activeElement);
        _clear(tree);
        renderTree(_lastTree, tree);
        sel.prune();           // rows that are gone are forgotten
        _syncFolder();
        if (hadFocus) _focusTree();
        clip.refreshCutMark();
        clip.forgetRoot();
        // Also refresh @ mentions list
        if (typeof loadProjectFiles === 'function') loadProjectFiles();
    } catch (e) {
        console.error('Failed to load file tree:', e);
        _clear(tree);
        const msg = document.createElement('div');
        msg.className = 'text-center mt-4 text-xs text-red-400';
        msg.textContent = 'Failed to load files';
        tree.appendChild(msg);
    }
}

// ================================================================
// ACTIONS -- one entry point for the menu, the keys and window.contextAction
// ================================================================
function _folderFor(path, kind) {
    if (kind === 'folder') return path;
    if (kind === 'file') return _parent(path);
    return '';
}

async function _reveal_in_os(path) {
    try {
        const response = await (window.hrProjectFetch || fetch)('/api/files/reveal', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ path })
        });
        if (response.ok) {
            toastText('Revealed in File Explorer', 'success');
        } else {
            const data = await response.json();
            toastText(`Failed to reveal: ${data.error}`, 'error');
        }
    } catch (e) {
        toastText(`Error: ${e.message}`, 'error');
    }
}

// `path` is the row the action started from (the right-clicked row, or where
// the keys act). Cut, Copy, Delete, Copy Path and Add to Chat take every
// chosen row when `path` is one of them (sel.targets).
async function _run(action, path, kind) {
    const noPathNeeded = ['new_file', 'new_folder', 'paste', 'refresh', 'collapse_all', 'select_all'];
    if (!path && noPathNeeded.indexOf(action) === -1) return;
    const many = () => sel.targets(path);
    switch (action) {
        case 'open': return openFileInEditor(path);
        case 'add_to_chat': return clip.addToChat(many().filter(p => _kindOf(p) === 'file'));
        case 'reveal': return _reveal_in_os(path);
        case 'cut':
        case 'copy': return clip.remember(action, many());
        case 'paste': {
            const made = await clip.pasteInto(_folderFor(path, kind));
            if (made.length) {
                await loadFileTree();
                _selectAfterDraw(made);
                _focusTree();
            }
            return made;
        }
        case 'copy_path': return clip.copyPath(many(), false);
        case 'copy_rel_path': return clip.copyPath(many(), true);
        case 'select_all':
            sel.selectAll();
            _syncFolder();
            return _focusTree();
        case 'refresh': return loadFileTree();
        case 'collapse_all': return _collapseAll();
        case 'rename': return renameItem(path);
        case 'delete': return _deleteMany(many());
        case 'delete_permanent': return _deleteMany(many(), { permanent: true });
        case 'new_file': return createNewFile(_folderFor(path, kind));
        case 'new_folder': return createNewFolder(_folderFor(path, kind));
        default:
            console.warn(`[Explorer] Unknown action: ${action}`);
    }
}

// Kept for older callers: runs an action on whatever the menu was opened on.
async function contextAction(actionType) {
    const row = contextMenuTargetPath ? _rowFor(contextMenuTargetPath) : null;
    return _run(actionType, contextMenuTargetPath, row ? row.dataset.kind : 'empty');
}

// ================================================================
// NEW / RENAME / DELETE
// ================================================================
async function _json(response) {
    try { return await response.json(); } catch (e) { return {}; }
}

function _startCreate(folder, isFolder) {
    const tree = _tree();
    if (folder) { _reveal(folder + '/x'); _setExpanded(folder, true); }
    const container = folder ? _childrenOf(folder) : tree;
    if (!container) return;
    startInlineCreate({
        container,
        depth: (folder ? folder.split('/').length : 0) + 1,
        isFolder,
        siblings: _siblings(folder),
        commit: async (name) => {
            const rel = folder ? `${folder}/${name}` : name;
            const response = await (window.hrProjectFetch || fetch)('/api/files/create', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ path: rel, is_folder: isFolder })
            });
            const data = await _json(response);
            if (!response.ok) return data.error || ('Could not create it (HTTP ' + response.status + ').');
            await loadFileTree();
            _selectAfterDraw(rel);
            _announce('Created ' + name);
            if (!isFolder) openFileInEditor(rel);
            else _focusTree();
            return '';
        },
        onEnd: () => { if (!document.activeElement || document.activeElement === document.body) _focusTree(); },
    });
}

async function createNewFile(basePath = '') {
    _startCreate(basePath || '', false);
}

async function createNewFolder(basePath = '') {
    _startCreate(basePath || '', true);
}

async function renameItem(oldPath) {
    const row = oldPath ? _rowFor(oldPath) : null;
    if (!row) {
        toastText('Select a file or folder to rename', 'warning');
        return;
    }
    _reveal(oldPath);
    const parent = _parent(oldPath);
    const kind = row.dataset.kind;
    startInlineRename({
        row,
        name: oldPath.split('/').pop(),
        isFolder: kind === 'folder',
        siblings: _siblings(parent),
        commit: async (newName) => {
            const newPath = parent ? `${parent}/${newName}` : newName;
            const response = await (window.hrProjectFetch || fetch)('/api/files/rename', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ old_path: oldPath, new_path: newPath })
            });
            const data = await _json(response);
            if (!response.ok) return data.error || ('Could not rename it (HTTP ' + response.status + ').');
            if (kind === 'folder' && _expanded.has(oldPath)) _expanded.add(newPath);
            await loadFileTree();
            _selectAfterDraw(newPath);
            _focusTree();
            _announce('Renamed to ' + newName);
            return '';
        },
        onEnd: () => { if (!document.activeElement || document.activeElement === document.body) _focusTree(); },
    });
}

async function deleteItem(path, opts) {
    if (!path) {
        toastText('Select a file or folder to delete', 'warning');
        return false;
    }
    return (await _deleteMany([path], opts)) > 0;
}

// The row after the last one going away (or before, at the bottom): where
// the focus goes once they are gone, as in VS Code.
function _nextAfter(paths) {
    const rows = sel.visibleRows().map(r => r.dataset.path);
    const gone = (p) => paths.some(d => p === d || p.indexOf(d + '/') === 0);
    const last = Math.max.apply(null, paths.map(p => rows.indexOf(p)));
    for (let i = last + 1; i < rows.length; i++) if (!gone(rows[i])) return rows[i];
    for (let i = last - 1; i >= 0; i--) if (!gone(rows[i])) return rows[i];
    return '';
}

async function _deleteMany(paths, opts) {
    const permanent = !!(opts && opts.permanent);
    const next = _nextAfter(paths);
    const deleted = paths.length === 1
        ? ((await confirmAndDelete(paths[0], { permanent, announce: _announce })) ? 1 : 0)
        : await confirmAndDeleteMany(paths, { permanent, announce: _announce });
    if (deleted) {
        await loadFileTree();
        if (next && _rowFor(next)) _select(next);
    }
    _focusTree();
    return deleted;
}

// ================================================================
// WIRING: clicks, right-clicks, keys, drag to chat
// ================================================================
function _rowFromEvent(e) {
    const tree = _tree();
    const row = e.target.closest ? e.target.closest('[data-path]') : null;
    return row && tree.contains(row) ? row : null;
}

function _initExplorer() {
    const tree = _tree();
    if (!tree) return;
    sel.initSelection(_tree);
    tree.setAttribute('tabindex', '0');
    tree.setAttribute('role', 'tree');
    tree.setAttribute('aria-multiselectable', 'true');
    tree.setAttribute('aria-label', 'Project files');
    const status = document.createElement('div');
    status.id = 'explorer-status';
    status.className = 'exp-sr-only';
    status.setAttribute('role', 'status');
    status.setAttribute('aria-live', 'polite');
    tree.parentElement.appendChild(status);
    initExplorerMenu();

    tree.addEventListener('click', (e) => {
        const row = _rowFromEvent(e);
        if (!row) return;
        const path = row.dataset.path;
        resetTypeFind();
        // Ctrl-click adds or removes a row; Shift-click takes the run on
        // screen. Either only chooses: nothing opens, no folder toggles.
        if (e.ctrlKey || e.metaKey || e.shiftKey) {
            if (e.shiftKey) sel.rangeTo(path, e.ctrlKey || e.metaKey);
            else sel.toggle(path);
            _syncFolder();
            _focusTree();
            return;
        }
        _select(path);
        _focusTree();
        if (row.dataset.kind === 'folder') {
            e.stopPropagation();
            _toggle(path);
        } else {
            openFileInEditor(path);
        }
    });

    tree.addEventListener('contextmenu', (e) => {
        e.preventDefault();
        const row = _rowFromEvent(e);
        const path = row ? row.dataset.path : '';
        const kind = row ? row.dataset.kind : 'empty';
        // Inside the selection the selection stays (the menu acts on all of
        // it); anywhere else the clicked row becomes the selection.
        if (!row || !sel.isChosen(path)) _select(path);
        contextMenuTargetPath = path;
        _focusTree();
        openExplorerMenu({
            kind,
            x: e.clientX,
            y: e.clientY,
            canPaste: clip.hasClip(),
            // Back to the focused ROW (the roving Tab stop), not the tree box.
            returnFocus: { focus: () => _focusTree() },
            onChoose: (id) => _run(id, path, kind),
        });
    });

    tree.addEventListener('keydown', (e) => {
        if (e.target.closest && e.target.closest('input, textarea, [contenteditable="true"]')) return;
        if (navigate(e, { isOpen: (p) => _expanded.has(p), setOpen: _setExpanded })) {
            e.preventDefault();
            _syncFolder();
            return;
        }
        const path = sel.keyPath();
        const kind = path ? _kindOf(path) : 'empty';
        const bare = !e.ctrlKey && !e.metaKey && !e.altKey && !e.shiftKey;
        if (e.key === 'Escape' && bare) {
            if (clip.cancelCut()) { e.preventDefault(); _announce('Cut cancelled'); }
            else if (sel.chosenPaths().length > 1) { e.preventDefault(); sel.collapseToFocus(); _syncFolder(); }
            return;
        }
        if (e.key === 'Enter' && bare && kind === 'folder') {
            e.preventDefault();
            _toggle(path);
            return;
        }
        const action = actionForKey(e, kind);
        if (!action) return;
        e.preventDefault();
        _run(action.id, path, kind);
    });

    tree.addEventListener('dragstart', (e) => {
        const row = _rowFromEvent(e);
        if (!row || row.dataset.kind !== 'file') return;
        e.dataTransfer.setData('application/x-hyperrelay-path', row.dataset.path);
        e.dataTransfer.setData('text/plain', row.dataset.path);
        e.dataTransfer.effectAllowed = 'copy';
    });
}

// The tree loads at page start, never behind Monaco (tests/test_phone_shell.js).
document.addEventListener('DOMContentLoaded', () => {
    _initExplorer();
    loadFileTree();
});

// ================================================================
// WINDOW EXPOSURE -- required for HTML onclick handlers and init calls
// ================================================================
window.buildFileTree = buildFileTree;
window.renderTree = renderTree;
window.getFileIcon = getFileIcon;
window.loadFileTree = loadFileTree;
window.contextAction = contextAction;
window.createNewFile = createNewFile;
window.createNewFolder = createNewFolder;
window.renameItem = renameItem;
window.deleteItem = deleteItem;
window.revealInExplorer = revealInExplorer;

// ================================================================
// EXPORTS
// ================================================================
export {
    buildFileTree, renderTree, getFileIcon, loadFileTree,
    contextAction, createNewFile, createNewFolder,
    renameItem, deleteItem, revealInExplorer
};
