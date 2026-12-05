// js/components/composer-image-drop.js
// dropoverlay (2026-09-22) made the chat box the one place a file can be
// dropped; dropmention (2026-09-22) made the drop land where it is dropped.
//
// Two kinds of drag are answered, and every other drag (the Settings model
// reorder, dragged text, any other in-page drag) passes through untouched:
//
//   a file from the computer   -> an image shows as a picture (the paste path);
//                                 any other file becomes an @-mention: of the
//                                 project's own file when the project already
//                                 holds it (droppath D2), else of a copy saved
//                                 into the project (D3); over 10 MB the drop is
//                                 refused with the advice to paste its path
//   a file from the Explorer   -> an @-mention of its workspace path
//
// While such a drag is over the chat box its outline glows blue (no text, no
// overlay) and a thin caret shows where the drop will land: always in a gap
// between words, never inside one (composer-drop-point.js). A file drag
// anywhere else is refused, so the tab never opens the file.

'use strict';

import { insertDroppedItems, setDroppedMentionPath } from './composer-input.js';
import { dropPointAt, caretBoxAt } from './composer-drop-point.js';

export const EXPLORER_DRAG_TYPE = 'application/x-hyperrelay-path';
const MAX_IMAGE_BYTES = 5 * 1024 * 1024;   // the paste limit (composer-input.js)
const MAX_FILE_BYTES = 10 * 1024 * 1024;   // server/routes/chat_attachments.py
// The hover on a chip whose file had to be copied (droppath D3).
export const COPIED_TITLE = 'Copied into this chat -- to link the original instead, paste its path';
const SAVE_ROUTE = '/api/chat-attachments';
const ACTIVE_ATTR = 'data-drop-active';

function hasType(ev, type) {
    var types = ev && ev.dataTransfer ? ev.dataTransfer.types : null;
    if (!types) return false;
    // A DOMStringList in older engines, an array-like of strings in current ones.
    if (typeof types.contains === 'function') return types.contains(type);
    return Array.prototype.indexOf.call(types, type) !== -1;
}

// True only for a drag that carries files from outside the page.
export function isFileDrag(ev) {
    return hasType(ev, 'Files');
}

// True for a file dragged out of the IDE's own Explorer (file-explorer.js).
export function isExplorerDrag(ev) {
    return hasType(ev, EXPLORER_DRAG_TYPE);
}

function isDropDrag(ev) {
    return isFileDrag(ev) || isExplorerDrag(ev);
}

function toast(message) {
    if (typeof window.showToast === 'function') window.showToast(message, 'warning');
}

function isImage(file) {
    return !!(file.type && file.type.indexOf('image/') === 0);
}

// What each dropped file becomes. Too-large files are refused with the same
// message the paste and paperclip paths give; everything else is kept.
export function itemsForFiles(files) {
    var items = [];
    Array.prototype.forEach.call(files || [], function (file) {
        if (isImage(file)) {
            if (file.size > MAX_IMAGE_BYTES) { toast('Image too large. Maximum size is 5MB.'); return; }
            items.push({ kind: 'image', file: file });
        } else {
            if (file.size > MAX_FILE_BYTES) { toast(tooBigToCopy(file.size)); return; }
            items.push({ kind: 'mention', path: '', label: file.name || 'file', file: file });
        }
    });
    return items;
}

// The same words as server/droppath.py::too_big_to_copy.
export function tooBigToCopy(size) {
    return 'Too big to copy (' + (size / (1024 * 1024)).toFixed(1) + ' MB). Paste its path instead to link it.';
}

// The hover on a chip that links a file the project already had (D2).
export function linkedTitle(path) {
    return 'Linked to ' + path + ' in this project -- no copy made';
}

function readAsDataUrl(file) {
    return new Promise(function (resolve, reject) {
        var reader = new FileReader();
        reader.onload = function () { resolve(reader.result); };
        reader.onerror = function () { reject(new Error('could not read the file')); };
        reader.readAsDataURL(file);
    });
}

// The browser gives the page a dropped file's contents, never its place on
// disk. The server links the project's own copy when it has one, else keeps
// a copy inside the project; either way it answers {path, linked}.
function saveDroppedFile(file, fetchImpl) {
    return readAsDataUrl(file).then(function (dataUrl) {
        return fetchImpl(SAVE_ROUTE, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ filename: file.name || 'file', data: dataUrl }),
        });
    }).then(function (res) {
        return res.json().catch(function () { return {}; }).then(function (body) {
            if (!res.ok || !body.path) throw new Error(body.error || ('HTTP ' + res.status));
            return body;
        });
    });
}

// A chip whose file could not be saved is taken back out, with one of the
// spaces the drop put beside it, so no broken mention is ever sent.
function removeChip(chip) {
    var next = chip.nextSibling;
    if (next && next.nodeType === 3 && next.data.charAt(0) === ' ') next.data = next.data.slice(1);
    if (chip.parentNode) chip.parentNode.removeChild(chip);
}

function buildCaret(doc) {
    var caret = doc.createElement('span');
    caret.className = 'composer-drop-caret';
    caret.setAttribute('aria-hidden', 'true');
    return caret;
}

// Wires the chat box as the drop target. Returns a teardown function.
export function initComposerImageDrop(zone, opts) {
    if (!zone || zone.__hrImageDrop) return null;
    var doc = zone.ownerDocument || document;
    var win = (opts && opts.win) || window;
    var fetchImpl = (opts && opts.fetch) || function (u, o) { return win.fetch(u, o); };
    var text = zone.querySelector('#prompt-input') || zone.querySelector('[contenteditable]');
    var depth = 0; // dragenter/dragleave pairs across the box's children
    var caret = buildCaret(doc);

    zone.__hrImageDrop = true;
    zone.appendChild(caret);

    function hideCaret() { caret.style.display = 'none'; }
    function setActive(on) {
        if (on) { zone.setAttribute(ACTIVE_ATTR, ''); return; }
        depth = 0;
        zone.removeAttribute(ACTIVE_ATTR);
        hideCaret();
    }
    function showCaretAt(x, y) {
        if (!text) return;
        var box = caretBoxAt(text, dropPointAt(text, x, y, doc), doc);
        var frame = zone.getBoundingClientRect();
        caret.style.left = (box.x - frame.left - 1) + 'px';
        caret.style.top = (box.top - frame.top) + 'px';
        caret.style.height = box.height + 'px';
        caret.style.display = 'block';
    }

    function onEnter(ev) {
        if (!isDropDrag(ev)) return;
        ev.preventDefault();
        depth += 1;
        setActive(true);
    }
    function onOver(ev) {
        if (!isDropDrag(ev)) return;
        ev.preventDefault();
        ev.dataTransfer.dropEffect = 'copy';
        if (!zone.hasAttribute(ACTIVE_ATTR)) setActive(true);
        showCaretAt(ev.clientX, ev.clientY);
    }
    function onLeave(ev) {
        if (!isDropDrag(ev)) return;
        depth = Math.max(0, depth - 1);
        if (depth === 0) setActive(false);
    }
    function onDrop(ev) {
        if (!isDropDrag(ev)) return;
        ev.preventDefault();
        setActive(false);
        if (!text) return;
        var items;
        if (isFileDrag(ev)) {
            items = itemsForFiles(ev.dataTransfer.files);
        } else {
            var path = ev.dataTransfer.getData(EXPLORER_DRAG_TYPE);
            items = path ? [{ kind: 'mention', path: path }] : [];
        }
        if (items.length === 0) return;
        var point = dropPointAt(text, ev.clientX, ev.clientY, doc);
        var chips = insertDroppedItems(point.range, items, point);
        // chips[] follows the mention items in drop order.
        items.filter(function (it) { return it.kind === 'mention'; }).forEach(function (item, n) {
            var chip = chips[n];
            if (!item.file || !chip) return;
            saveDroppedFile(item.file, fetchImpl).then(function (saved) {
                setDroppedMentionPath(chip, saved.path, saved.linked ? linkedTitle(saved.path) : COPIED_TITLE);
            }).catch(function (err) {
                removeChip(chip);
                toast('Could not attach ' + (item.file.name || 'the file') + ': ' + err.message);
            });
        });
    }

    // Outside the chat box a file drag is refused, so the browser neither
    // offers a drop nor opens the file in this tab.
    function outside(ev) {
        return !(ev.target && ev.target.nodeType === 1 && zone.contains(ev.target));
    }
    function onWindowOver(ev) {
        if (!isDropDrag(ev) || !outside(ev)) return;
        if (zone.hasAttribute(ACTIVE_ATTR)) setActive(false);
        if (!isFileDrag(ev)) return;
        ev.preventDefault();
        ev.dataTransfer.dropEffect = 'none';
    }
    function onWindowDrop(ev) {
        if (!isDropDrag(ev) || !outside(ev)) return;
        setActive(false);
        if (isFileDrag(ev)) ev.preventDefault();
    }
    function onWindowEnd() { setActive(false); }

    zone.addEventListener('dragenter', onEnter);
    zone.addEventListener('dragover', onOver);
    zone.addEventListener('dragleave', onLeave);
    zone.addEventListener('drop', onDrop);
    win.addEventListener('dragover', onWindowOver);
    win.addEventListener('drop', onWindowDrop);
    win.addEventListener('dragend', onWindowEnd);

    return function teardown() {
        zone.removeEventListener('dragenter', onEnter);
        zone.removeEventListener('dragover', onOver);
        zone.removeEventListener('dragleave', onLeave);
        zone.removeEventListener('drop', onDrop);
        win.removeEventListener('dragover', onWindowOver);
        win.removeEventListener('drop', onWindowDrop);
        win.removeEventListener('dragend', onWindowEnd);
        if (caret.parentNode) caret.parentNode.removeChild(caret);
        zone.removeAttribute(ACTIVE_ATTR);
        delete zone.__hrImageDrop;
    };
}
