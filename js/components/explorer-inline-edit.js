// js/components/explorer-inline-edit.js
// explorerpro-1 (D4): a new name or a rename is typed IN the tree.
//
// No pop-up: a name box opens where the item is (a rename) or at the top of
// the folder it will land in (a new file or folder). The name is checked as
// it is typed, and a problem -- a name that already exists here, a character
// Windows does not allow -- is said right under the box. Enter saves, Escape
// cancels, clicking away saves a valid changed name and otherwise cancels.
// Keys typed in the box never reach the explorer's shortcuts.

'use strict';

const WINDOWS_BAD = /[\\:*?"<>|\u0000-\u001f]/;
const RESERVED = /^(con|prn|aux|nul|com[1-9]|lpt[1-9])(\..*)?$/i;

/**
 * The problem with `name`, in words, or '' when it is fine.
 * @param {string} name
 * @param {object} opts
 * @param {Set<string>} opts.siblings  lower-cased names already in the folder
 * @param {string} [opts.original]     the current name, for a rename
 * @param {boolean} [opts.allowSlash]  a new item may be "folder/file.txt"
 */
export function nameProblem(name, opts) {
    if (!name || !name.trim()) return 'A file or folder name must be provided.';
    if (name !== name.trim()) return 'A name cannot start or end with a space.';
    const parts = opts.allowSlash ? name.split('/') : [name];
    if (!opts.allowSlash && name.indexOf('/') !== -1) {
        return 'A name cannot contain "/". To move an item, use Cut and Paste.';
    }
    for (const part of parts) {
        if (!part || part === '.' || part === '..') return "'" + name + "' is not a valid name.";
        if (WINDOWS_BAD.test(part)) {
            return "'" + part + '\' has a character Windows does not allow in a name ( \\ : * ? " < > | ).';
        }
        if (/[. ]$/.test(part)) return "A name cannot end with a dot or a space.";
        if (RESERVED.test(part)) return "'" + part + "' is a name Windows reserves. Choose a different name.";
    }
    const first = parts[0].toLowerCase();
    const original = (opts.original || '').toLowerCase();
    if (opts.siblings && opts.siblings.has(first) && first !== original && parts.length === 1) {
        return "A file or folder named '" + parts[0] + "' already exists here. Choose a different name.";
    }
    return '';
}

function _box(row, value) {
    const input = document.createElement('input');
    input.type = 'text';
    input.className = 'exp-inline-input';
    input.value = value;
    input.spellcheck = false;
    input.setAttribute('autocomplete', 'off');
    return input;
}

function _message() {
    const msg = document.createElement('div');
    msg.className = 'exp-inline-msg';
    msg.setAttribute('role', 'alert');
    msg.id = 'exp-inline-msg';
    return msg;
}

/**
 * Wire a name box. `commit(name)` resolves to '' on success or to the words
 * of the problem (shown in place, editing continues).
 */
function _run({ input, msg, placeMsg, cleanup, check, commit, original }) {
    let done = false;
    let busy = false;

    function show(text) {
        if (text) {
            msg.textContent = text;
            if (!msg.isConnected) placeMsg(msg);
            input.setAttribute('aria-invalid', 'true');
            input.setAttribute('aria-describedby', msg.id);
        } else {
            msg.remove();
            input.removeAttribute('aria-invalid');
            input.removeAttribute('aria-describedby');
        }
    }

    function finish() {
        if (done) return;
        done = true;
        msg.remove();
        cleanup();
    }

    async function save(fromBlur) {
        if (done || busy) return;
        const name = input.value;
        const problem = check(name);
        if (name === original || problem) {
            if (fromBlur || name === original) finish();
            else show(problem);
            return;
        }
        busy = true;
        input.disabled = true;
        const failure = await commit(name);
        busy = false;
        if (!failure) { finish(); return; }
        if (fromBlur) {
            finish();
            if (typeof window.showToast === 'function') window.showToast(failure, 'error');
            return;
        }
        input.disabled = false;
        show(failure);
        input.focus();
    }

    input.addEventListener('keydown', (e) => {
        e.stopPropagation();
        if (e.key === 'Enter') { e.preventDefault(); save(false); }
        else if (e.key === 'Escape') { e.preventDefault(); finish(); }
    });
    input.addEventListener('input', () => show(check(input.value)));
    input.addEventListener('blur', () => { if (!busy) save(true); });
    ['click', 'mousedown', 'contextmenu', 'dblclick'].forEach(type => {
        input.addEventListener(type, (e) => e.stopPropagation());
    });
}

/**
 * A new file or folder, named at the top of `container` (a folder's children
 * box, or the tree itself for the project's top level).
 */
export function startInlineCreate({ container, depth, isFolder, siblings, commit, onEnd }) {
    const row = document.createElement('div');
    row.className = 'exp-inline-row';
    row.style.paddingLeft = (depth * 12 + 8) + 'px';
    const icon = document.createElement('i');
    icon.className = isFolder ? 'ri-folder-3-fill exp-inline-icon exp-folder-icon' : 'ri-file-line exp-inline-icon';
    icon.setAttribute('aria-hidden', 'true');
    const input = _box(row, '');
    input.setAttribute('aria-label', isFolder ? 'New folder name' : 'New file name');
    row.appendChild(icon);
    row.appendChild(input);
    container.insertBefore(row, container.firstChild);
    const msg = _message();
    _run({
        input, msg, original: null,
        placeMsg: (m) => row.after(m),
        cleanup: () => { row.remove(); if (onEnd) onEnd(); },
        check: (name) => nameProblem(name, { siblings, allowSlash: true }),
        commit,
    });
    input.focus();
}

/** Rename `row` in place. */
export function startInlineRename({ row, name, isFolder, siblings, commit, onEnd }) {
    const label = row.querySelector('.exp-file-name');
    const input = _box(row, name);
    input.setAttribute('aria-label', 'New name for ' + name);
    if (label) label.hidden = true;
    row.appendChild(input);
    row.classList.add('is-editing');
    const msg = _message();
    _run({
        input, msg, original: name,
        placeMsg: (m) => row.after(m),
        cleanup: () => {
            input.remove();
            if (label) label.hidden = false;
            row.classList.remove('is-editing');
            if (onEnd) onEnd();
        },
        check: (value) => nameProblem(value, { siblings, original: name }),
        commit,
    });
    input.focus();
    const dot = name.lastIndexOf('.');
    input.setSelectionRange(0, !isFolder && dot > 0 ? dot : name.length);
}
