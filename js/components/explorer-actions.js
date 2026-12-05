// js/components/explorer-actions.js
// explorerpro-1 (D1): the ONE table of explorer actions.
//
// >>> A SHORTCUT SHOWN IN THE MENU IS A SHORTCUT THAT WORKS. <<<
// The right-click menu draws its items AND their shortcut labels from this
// table, and the explorer's key handler matches keys against the same table.
// There is no second list to drift: a label with no key, or a key with no
// label, cannot be written without editing this one table.
//
// kinds: which right-click targets show the item -- 'file', 'folder', or
// 'empty' (the space below the tree). An action with no kinds is key-only.
// group: items in different groups are separated by a line.
// pcOnly: left out on the phone -- it opens a window on the PC, which the
// server refuses for another device (phonefolder).
// keys: {key} matches KeyboardEvent.key, {code} matches KeyboardEvent.code
// (letters use code, so Shift and Alt do not change what matches). ctrl means
// Ctrl on Windows/Linux and Cmd on a Mac; unlisted modifiers must be up.

'use strict';

export const EXPLORER_ACTIONS = [
    { id: 'new_file', label: 'New File...', kinds: ['folder', 'empty'], group: 'new' },
    { id: 'new_folder', label: 'New Folder...', kinds: ['folder', 'empty'], group: 'new' },
    { id: 'open', label: 'Open', kinds: ['file'], group: 'open', keys: { key: 'Enter' } },
    { id: 'add_to_chat', label: 'Add to Chat', kinds: ['file'], group: 'open' },
    { id: 'reveal', label: 'Reveal in File Explorer', kinds: ['file', 'folder'], group: 'reveal', pcOnly: true,
        keys: { code: 'KeyR', shift: true, alt: true } },
    { id: 'cut', label: 'Cut', kinds: ['file', 'folder'], group: 'clip', keys: { code: 'KeyX', ctrl: true } },
    { id: 'copy', label: 'Copy', kinds: ['file', 'folder'], group: 'clip', keys: { code: 'KeyC', ctrl: true } },
    { id: 'paste', label: 'Paste', kinds: ['folder', 'empty'], group: 'clip', needsClipboard: true,
        keys: { code: 'KeyV', ctrl: true } },
    { id: 'copy_path', label: 'Copy Path', kinds: ['file', 'folder'], group: 'path',
        keys: { code: 'KeyC', shift: true, alt: true } },
    { id: 'copy_rel_path', label: 'Copy Relative Path', kinds: ['file', 'folder'], group: 'path',
        keys: { code: 'KeyC', ctrl: true, shift: true, alt: true } },
    { id: 'refresh', label: 'Refresh', kinds: ['empty'], group: 'view' },
    { id: 'collapse_all', label: 'Collapse All', kinds: ['empty'], group: 'view' },
    { id: 'rename', label: 'Rename...', kinds: ['file', 'folder'], group: 'edit', keys: { key: 'F2' } },
    { id: 'delete', label: 'Delete', kinds: ['file', 'folder'], group: 'edit', keys: { key: 'Delete' } },
    // Key-only: Shift+Delete, like VS Code's Delete Permanently.
    { id: 'delete_permanent', label: 'Delete Permanently', kinds: [], keys: { key: 'Delete', shift: true } },
    // Key-only (explorerpro-2): choose every row on screen.
    { id: 'select_all', label: 'Select All', kinds: [], keys: { code: 'KeyA', ctrl: true } },
];

function _letter(code) {
    return code && code.indexOf('Key') === 0 ? code.slice(3) : code;
}

// "Ctrl+Shift+Alt+C": what the menu shows beside an item.
export function keyLabel(keys) {
    if (!keys) return '';
    const parts = [];
    if (keys.ctrl) parts.push('Ctrl');
    if (keys.shift) parts.push('Shift');
    if (keys.alt) parts.push('Alt');
    parts.push(keys.key || _letter(keys.code));
    return parts.join('+');
}

// The same chord in aria-keyshortcuts form ("Control+Shift+Alt+C").
export function ariaKeys(keys) {
    return keyLabel(keys).replace(/^Ctrl\b/, 'Control');
}

function onPhone() {
    return typeof window !== 'undefined' && !!(window.PhoneShell && typeof window.PhoneShell.isPhone === 'function' && window.PhoneShell.isPhone());
}

export function actionsFor(kind) {
    return EXPLORER_ACTIONS.filter(a => a.kinds.indexOf(kind) !== -1 && !(a.pcOnly && onPhone()));
}

export function matches(keys, e) {
    if (!keys) return false;
    const ctrl = !!(e.ctrlKey || e.metaKey);
    if (ctrl !== !!keys.ctrl || !!e.shiftKey !== !!keys.shift || !!e.altKey !== !!keys.alt) return false;
    return keys.code ? e.code === keys.code : e.key === keys.key;
}

// The action a key press means, or null. Only actions that apply to `kind`
// (the selected row's kind, or 'empty' when nothing is selected) answer.
export function actionForKey(e, kind) {
    for (const action of EXPLORER_ACTIONS) {
        if (!matches(action.keys, e) || (action.pcOnly && onPhone())) continue;
        if (action.kinds.length === 0 || action.kinds.indexOf(kind) !== -1) return action;
    }
    return null;
}
