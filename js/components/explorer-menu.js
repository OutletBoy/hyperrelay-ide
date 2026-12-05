// js/components/explorer-menu.js
// explorerpro-1 (D1): the explorer's right-click menu, by what was clicked.
//
// A file, a folder and the empty space below the tree each get their own
// items (explorer-actions.js), with the shortcut shown beside each one. The
// menu is built with DOM calls only -- no markup strings -- into the
// #context-menu container in index.html.
//
// Keyboard: the menu takes focus when it opens; Up/Down move between the
// items that can be used, Home/End jump, Enter or Space runs the item, Escape
// (or Tab) closes it and gives the focus back to the tree. A click anywhere
// else, a scroll, or the window losing focus also closes it.

'use strict';

import { actionsFor, keyLabel, ariaKeys } from './explorer-actions.js';

let _menu = null;
let _onChoose = null;
let _returnFocus = null;

function _el() {
    if (!_menu) _menu = document.getElementById('context-menu');
    return _menu;
}

function _clear(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
}

function _items() {
    return Array.from(_el().querySelectorAll('[role=menuitem]:not([aria-disabled="true"])'));
}

function _buildItem(action, disabled) {
    const item = document.createElement('div');
    item.className = 'exp-menu-item';
    item.setAttribute('role', 'menuitem');
    item.setAttribute('tabindex', '-1');
    item.dataset.action = action.id;
    if (disabled) item.setAttribute('aria-disabled', 'true');
    const label = document.createElement('span');
    label.className = 'exp-menu-label';
    label.textContent = action.label;
    item.appendChild(label);
    if (action.keys) {
        item.setAttribute('aria-keyshortcuts', ariaKeys(action.keys));
        const key = document.createElement('span');
        key.className = 'exp-menu-key';
        key.setAttribute('aria-hidden', 'true');
        key.textContent = keyLabel(action.keys);
        item.appendChild(key);
    }
    return item;
}

function _place(menu, x, y) {
    menu.style.left = '0px';
    menu.style.top = '0px';
    const w = menu.offsetWidth;
    const h = menu.offsetHeight;
    const maxX = window.innerWidth - w - 4;
    const maxY = window.innerHeight - h - 4;
    menu.style.left = Math.max(4, Math.min(x, maxX)) + 'px';
    menu.style.top = Math.max(4, Math.min(y, maxY)) + 'px';
}

/**
 * Open the menu for a target.
 * @param {object} opts
 * @param {'file'|'folder'|'empty'} opts.kind
 * @param {number} opts.x  viewport x of the click
 * @param {number} opts.y  viewport y of the click
 * @param {boolean} opts.canPaste  whether something is cut or copied
 * @param {function(string)} opts.onChoose  called with the action id
 * @param {HTMLElement} [opts.returnFocus]  focused again when the menu closes
 */
export function openExplorerMenu(opts) {
    const menu = _el();
    if (!menu) return;
    _onChoose = opts.onChoose;
    _returnFocus = opts.returnFocus || null;
    _clear(menu);
    menu.dataset.targetKind = opts.kind;
    let group = null;
    for (const action of actionsFor(opts.kind)) {
        if (group !== null && action.group !== group) {
            const sep = document.createElement('div');
            sep.className = 'exp-menu-sep';
            sep.setAttribute('role', 'separator');
            menu.appendChild(sep);
        }
        group = action.group;
        menu.appendChild(_buildItem(action, action.needsClipboard && !opts.canPaste));
    }
    menu.classList.remove('hidden');
    _place(menu, opts.x, opts.y);
    menu.focus({ preventScroll: true });
}

export function closeExplorerMenu(restoreFocus) {
    const menu = _el();
    if (!menu || menu.classList.contains('hidden')) return;
    menu.classList.add('hidden');
    _clear(menu);
    if (restoreFocus && _returnFocus) _returnFocus.focus({ preventScroll: true });
}

export function isMenuOpen() {
    const menu = _el();
    return !!menu && !menu.classList.contains('hidden');
}

function _choose(item) {
    if (!item || item.getAttribute('aria-disabled') === 'true') return;
    const id = item.dataset.action;
    const run = _onChoose;
    closeExplorerMenu(true);
    if (run) run(id);
}

function _move(step) {
    const items = _items();
    if (items.length === 0) return;
    const at = items.indexOf(document.activeElement);
    let next;
    if (step === 'first') next = 0;
    else if (step === 'last') next = items.length - 1;
    else next = at === -1 ? (step > 0 ? 0 : items.length - 1) : (at + step + items.length) % items.length;
    items[next].focus();
}

function _onKeydown(e) {
    if (!isMenuOpen()) return;
    const keys = { ArrowDown: 1, ArrowUp: -1, Home: 'first', End: 'last' };
    if (e.key in keys) {
        e.preventDefault();
        _move(keys[e.key]);
    } else if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        _choose(document.activeElement.closest('[role=menuitem]'));
    } else if (e.key === 'Escape' || e.key === 'Tab') {
        e.preventDefault();
        e.stopPropagation();
        closeExplorerMenu(true);
    }
}

export function initExplorerMenu() {
    const menu = _el();
    if (!menu) return;
    menu.setAttribute('tabindex', '-1');
    menu.addEventListener('click', (e) => {
        const item = e.target.closest('[role=menuitem]');
        if (item) _choose(item);
    });
    menu.addEventListener('mousemove', (e) => {
        const item = e.target.closest('[role=menuitem]:not([aria-disabled="true"])');
        if (item && document.activeElement !== item) item.focus({ preventScroll: true });
    });
    menu.addEventListener('keydown', _onKeydown);
    document.addEventListener('mousedown', (e) => {
        if (isMenuOpen() && !menu.contains(e.target)) closeExplorerMenu(false);
    }, true);
    window.addEventListener('blur', () => closeExplorerMenu(false));
    window.addEventListener('resize', () => closeExplorerMenu(false));
    const tree = document.getElementById('file-tree');
    if (tree) tree.addEventListener('scroll', () => closeExplorerMenu(false));
}
