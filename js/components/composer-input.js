// js/components/composer-input.js
// Image Attachments Phase 1 Slice A -- ContentEditable abstraction layer.

'use strict';

let _el = null;
const _attachmentMap = new Map();
const _setAsideMap = new Map();   // pictures undone out of the box, kept for redo
let _attachmentCounter = 0;

export function initComposerInput() {
    _el = document.getElementById('prompt-input');
    if (!_el) {
        console.warn('[composer-input] #prompt-input not found');
        return;
    }

    if (!Object.getOwnPropertyDescriptor(_el, 'value')) {
        Object.defineProperty(_el, 'value', {
            get: function () { return getComposerText(); },
            set: function (v) { setComposerText(v); },
            configurable: true,
        });
    }

    _el.addEventListener('paste', function (e) {
        var items = e.clipboardData ? e.clipboardData.items : null;
        if (!items) return;

        for (var i = 0; i < items.length; i++) {
            if (items[i].type.startsWith('image/')) {
                e.preventDefault();
                var file = items[i].getAsFile();
                if (!file) return;
                if (file.size > 5 * 1024 * 1024) {
                    if (typeof window.showToast === 'function') {
                        window.showToast('Image too large. Maximum size is 5MB.', 'warning');
                    }
                    return;
                }
                insertImageAtCursor(file);
                return;
            }
        }

        e.preventDefault();
        var text = e.clipboardData.getData('text/plain');
        if (!text) return;
        // Rehydrate '@<file>' tokens that name a REAL workspace file into the
        // same atomic .at-mention chip the autocomplete dropdown creates, so a
        // copied @-mention round-trips back to a chip on paste. Text with no
        // matching @file falls back to the undo-compatible plain-text insert
        // (ordinary paste is unchanged).
        if (!_pasteWithAtMentions(text)) insertTextAtCursor(text);
    });

    // Copy/cut fidelity for @-mention chips. Composer chips carry
    // user-select:none (composer.css .at-mention -- atomic-chip UX), so the
    // browser's NATIVE selection copy EXCLUDES their '@filename' text: a mouse
    // select + Ctrl+C (or right-click Copy) drops the mention. We intercept
    // copy/cut and, only when the selection actually contains a chip, serialize
    // it ourselves via _extractText -- the SAME walk getComposerText uses to
    // build the sent message, so a copied @-mention matches what would be sent.
    // Plain-text / image-only selections fall through to the browser untouched,
    // so ordinary copy/cut can never regress.
    _el.addEventListener('copy', function (e) { _handleComposerClipboard(e, false); });
    _el.addEventListener('cut', function (e) { _handleComposerClipboard(e, true); });

    _el.addEventListener('keydown', function (e) {
        if (e.key === 'Enter' && !e.shiftKey) {
            var suggestions = document.getElementById('file-suggestions');
            // Test COMPUTED display, not the inline style (LA-reported 2026-07-24:
            // "after a revert autofill, Enter inserts a line break instead of
            // sending"). #file-suggestions is hidden by the STYLESHEET
            // (styles/components.css:45-46 `display:none`) and carries NO inline
            // style until at-autocomplete's hideSuggestions() first runs -- so
            // `.style.display` reads '' on a fresh page, '' !== 'none' is TRUE,
            // and this guard returned WITHOUT preventDefault, letting Enter fall
            // through to contenteditable's default newline. Typing masks it
            // (the input handler hides the box and stamps the inline style);
            // a revert autofill is programmatic and fires no input event, so the
            // stale '' survives -- hence the revert linkage. getComputedStyle
            // reads the stylesheet default AND the inline 'block' when the
            // dropdown is genuinely open. NOT offsetParent: this box is
            // position:fixed (same CSS rule), so offsetParent is null even when
            // visible, which would break Enter-to-select in the dropdown.
            if (suggestions && getComputedStyle(suggestions).display !== 'none') return;
            var slashMenu = document.getElementById('skill-command-menu');
            if (slashMenu && !slashMenu.classList.contains('hidden')) return;

            e.preventDefault();
            if (typeof window.sendMessage === 'function') {
                window.sendMessage();
            }
        }
    });

    _el.addEventListener('input', function () {
        var liveIds = new Set();
        _el.querySelectorAll('img[data-attachment-id]').forEach(function (img) {
            liveIds.add(img.getAttribute('data-attachment-id'));
        });
        // A picture taken out by Ctrl+Z can come back with Ctrl+Y, so it is
        // set aside rather than released; clearImageAttachments releases both.
        _attachmentMap.forEach(function (entry, id) {
            if (!liveIds.has(id)) {
                _setAsideMap.set(id, entry);
                _attachmentMap.delete(id);
            }
        });
        liveIds.forEach(function (id) {
            if (!_attachmentMap.has(id) && _setAsideMap.has(id)) {
                _attachmentMap.set(id, _setAsideMap.get(id));
                _setAsideMap.delete(id);
            }
        });
    });

    _el.addEventListener('click', function (e) {
        var mention = e.target.closest('.at-mention');
        // A linked file outside the project (droppath D1) has no editor tab to
        // open; its hover shows where it is.
        if (mention && mention.hasAttribute('data-outside')) return;
        if (mention && mention.dataset.file && window.openFileInEditor) {
            e.preventDefault();
            window.openFileInEditor(mention.dataset.file);
        }
    });

    var attachBtn = _el.parentElement ? _el.parentElement.querySelector('.attach') : null;
    if (attachBtn) {
        attachBtn.addEventListener('click', function () {
            var fileInput = document.createElement('input');
            fileInput.type = 'file';
            fileInput.accept = 'image/png,image/jpeg,image/gif,image/webp';
            fileInput.addEventListener('change', function () {
                if (fileInput.files && fileInput.files[0]) {
                    var file = fileInput.files[0];
                    if (file.size > 5 * 1024 * 1024) {
                        if (typeof window.showToast === 'function') {
                            window.showToast('Image too large. Maximum size is 5MB.', 'warning');
                        }
                        return;
                    }
                    insertImageAtCursor(file);
                }
            });
            fileInput.click();
        });
    }
}

export function getComposerText() {
    if (!_el) return '';
    return _extractText(_el).replace(/​/g, '');
}

function _extractText(node) {
    var result = '';
    for (var i = 0; i < node.childNodes.length; i++) {
        var child = node.childNodes[i];
        if (child.nodeType === Node.TEXT_NODE) {
            result += child.textContent;
        } else if (child.nodeName === 'BR') {
            result += '\n';
        } else if (child.nodeName === 'DIV' || child.nodeName === 'P') {
            if (result.length > 0 && !result.endsWith('\n')) result += '\n';
            result += _extractText(child);
        } else if (child.nodeName === 'SPAN' && child.classList.contains('at-mention')) {
            // The chip may SHOW a short name (a dropped file); what is sent is
            // where it points. For an @-list chip the two are the same text.
            var target = child.getAttribute('data-file');
            // A path with a space in it is quoted, so it reads as one path.
            if (target && /\s/.test(target)) target = '"' + target + '"';
            result += target ? '@' + target : child.textContent;
        } else if (child.nodeName === 'IMG') {
            // Skip images in text extraction
        } else {
            result += _extractText(child);
        }
    }
    return result;
}

// Copy/cut handler shared by the composer's `copy` and `cut` listeners.
// Overrides the browser's native (chip-dropping) copy ONLY when the current
// selection lives in the composer AND contains an @-mention chip; every other
// selection is left to the browser, so plain-text copy/cut is never altered.
function _handleComposerClipboard(e, isCut) {
    var sel = (typeof window !== 'undefined' && window.getSelection)
        ? window.getSelection() : null;
    if (!sel || sel.rangeCount === 0 || sel.isCollapsed) return;   // nothing selected
    if (!e.clipboardData || typeof e.clipboardData.setData !== 'function') return;
    var range = sel.getRangeAt(0);
    if (!_el || !_el.contains(range.commonAncestorContainer)) return;  // selection not in composer
    var fragment = range.cloneContents();
    // The chip is the ONLY case native copy breaks; skip the override otherwise
    // so no whitespace/newline behavior of ordinary copy changes.
    if (!fragment.querySelector || !fragment.querySelector('.at-mention')) return;
    var text = _extractText(fragment).replace(/​/g, '');
    e.clipboardData.setData('text/plain', text);
    e.preventDefault();
    if (isCut) {
        // preventDefault suppressed the native cut, so remove the selection
        // ourselves. execCommand keeps the browser undo stack intact (same
        // rationale as insertTextAtCursor); deleteFromDocument is the fallback.
        if (typeof document !== 'undefined' && document.execCommand) {
            document.execCommand('delete');
        } else if (sel.deleteFromDocument) {
            sel.deleteFromDocument();
        }
        _el.dispatchEvent(new Event('input', { bubbles: true }));
    }
}

// Split pasted plain text into an ordered run of text/chip segments. An '@'
// begins a chip ONLY at a word boundary (start of string or after whitespace),
// and only when the maximal non-whitespace run after it is EXACTLY a known
// workspace file in `fileSet` -- mirroring the autocomplete flow, which offers
// (and chips) real files only. Everything else stays text, so a pasted
// '@notafile', an email 'a@b.com', or a trailing-punctuation '@x.js,' never
// becomes a (broken) chip. Pure function -- unit-tested in isolation.
function _segmentAtMentions(text, fileSet) {
    var segments = [];
    var pending = '';
    var i = 0;
    function flush() {
        if (pending) { segments.push({ type: 'text', value: pending }); pending = ''; }
    }
    while (i < text.length) {
        var ch = text[i];
        var atBoundary = (i === 0) || /\s/.test(text[i - 1]);
        if (ch === '@' && atBoundary) {
            var j = i + 1;
            while (j < text.length && !/\s/.test(text[j])) j++;
            var candidate = text.substring(i + 1, j);
            if (candidate && fileSet.has(candidate)) {
                flush();
                segments.push({ type: 'chip', value: candidate });
                i = j;
                continue;
            }
        }
        pending += ch;
        i++;
    }
    flush();
    return segments;
}

// Paste handler for text carrying '@<file>' tokens. Returns true when it
// inserted the text itself (at least one token matched a real file and became
// a chip); false when the caller should fall back to plain-text insertion.
function _pasteWithAtMentions(text) {
    if (!text || text.indexOf('@') === -1) return false;
    if (typeof window === 'undefined' || !Array.isArray(window.projectFiles) ||
        window.projectFiles.length === 0) {
        return false;   // no file registry yet -> nothing to rehydrate against
    }
    var segments = _segmentAtMentions(text, new Set(window.projectFiles));
    if (!segments.some(function (s) { return s.type === 'chip'; })) return false;

    var frag = document.createDocumentFragment();
    segments.forEach(function (seg) {
        if (seg.type === 'chip') {
            var chip = document.createElement('span');
            chip.className = 'at-mention';
            chip.setAttribute('data-file', seg.value);
            chip.setAttribute('contenteditable', 'false');
            chip.textContent = '@' + seg.value;
            frag.appendChild(chip);
        } else if (seg.value) {
            frag.appendChild(document.createTextNode(seg.value));
        }
    });
    // A trailing chip needs a caret landing spot after it (atomic chips are not
    // editable) -- the autocomplete flow adds the same trailing space.
    if (segments.length && segments[segments.length - 1].type === 'chip') {
        frag.appendChild(document.createTextNode(' '));
    }

    var lastNode = frag.lastChild;
    var sel = (typeof window !== 'undefined' && window.getSelection) ? window.getSelection() : null;
    if (!sel || sel.rangeCount === 0) {
        _el.appendChild(frag);
    } else {
        var range = sel.getRangeAt(0);
        range.deleteContents();
        range.insertNode(frag);   // empties frag; lastNode still points at the inserted tail
    }
    if (lastNode && sel) {
        var after = document.createRange();
        after.setStartAfter(lastNode);
        after.collapse(true);
        sel.removeAllRanges();
        sel.addRange(after);
    }
    _el.dispatchEvent(new Event('input', { bubbles: true }));
    return true;
}

export function setComposerText(text) {
    if (!_el) return;
    _el.innerHTML = '';
    if (text) {
        _el.appendChild(document.createTextNode(text));
    }
}

// Replaces the composer's entire content with `text`, rehydrating any
// '@<file>' token that names a REAL workspace file into the same atomic
// .at-mention chip the autocomplete dropdown creates (via the shared
// _segmentAtMentions matcher paste already uses) -- so callers that need to
// restore a previously-sent message (e.g. revert autofill) reproduce the
// exact send-time representation instead of leaving mentions as inert text.
// Falls back to a plain-text insert when no file registry is loaded yet.
export function setComposerTextWithAtMentions(text) {
    if (!_el) return;
    _el.innerHTML = '';
    if (!text) return;
    _el.appendChild(_mentionFragment(text));
}

// `text` as composer nodes: '@<file>' tokens naming a real workspace file
// become atomic .at-mention chips (plain text when no file registry is
// loaded yet), with a caret landing spot after a trailing chip.
function _mentionFragment(text) {
    var frag = document.createDocumentFragment();
    if (typeof window === 'undefined' || !Array.isArray(window.projectFiles) ||
        window.projectFiles.length === 0) {
        frag.appendChild(document.createTextNode(text));
        return frag;
    }
    var segments = _segmentAtMentions(text, new Set(window.projectFiles));
    segments.forEach(function (seg) {
        if (seg.type === 'chip') {
            var chip = document.createElement('span');
            chip.className = 'at-mention';
            chip.setAttribute('data-file', seg.value);
            chip.setAttribute('contenteditable', 'false');
            chip.textContent = '@' + seg.value;
            frag.appendChild(chip);
        } else if (seg.value) {
            frag.appendChild(document.createTextNode(seg.value));
        }
    });
    // A trailing chip needs a caret landing spot after it (atomic chips are
    // not editable) -- mirrors the autocomplete/paste insertion flows.
    if (segments.length && segments[segments.length - 1].type === 'chip') {
        frag.appendChild(document.createTextNode(' '));
    }
    return frag;
}

// phonesend-3: put words that were taken back (a cancelled or unsent waiting
// message) into the box WITHOUT losing a draft already there. An empty box
// takes them; otherwise they go above the draft (text, pictures, file chips
// all kept) with a blank line between. '@<file>' tokens come back as chips.
// The cursor goes to the end. Returns false when there is no box.
export function prependComposerText(text) {
    if (!_el || !text) return false;
    var empty = !String(getComposerText() || '').trim() && !_el.querySelector('img, .at-mention');
    if (empty) {
        _el.innerHTML = '';
        _el.appendChild(_mentionFragment(text));
    } else {
        var frag = _mentionFragment(text);
        frag.appendChild(document.createTextNode('\n\n'));
        _el.insertBefore(frag, _el.firstChild);
    }
    try {
        _el.focus();
        var range = document.createRange();
        range.selectNodeContents(_el);
        range.collapse(false);
        var sel = window.getSelection && window.getSelection();
        if (sel) { sel.removeAllRanges(); sel.addRange(range); }
    } catch (err) { /* a box that cannot take the cursor still has the words */ }
    _el.dispatchEvent(new Event('input', { bubbles: true }));
    return true;
}

export function clearComposer() {
    if (!_el) return;
    _el.innerHTML = '';
}

// One picture in the box: registered for sending, drawn from a blob URL.
function _registerImage(file) {
    var id = 'att_' + Date.now() + '_' + (++_attachmentCounter);
    var blobUrl = URL.createObjectURL(file);
    _attachmentMap.set(id, { file: file, blobUrl: blobUrl });
    return { id: id, blobUrl: blobUrl };
}

function _buildImage(file, reg) {
    var img = document.createElement('img');
    img.className = 'composer-inline-img';
    img.src = reg.blobUrl;
    img.alt = file.name || 'Pasted image';
    img.draggable = false;
    img.setAttribute('data-attachment-id', reg.id);
    return img;
}

// The same atomic chip the @ autocomplete makes (at-autocomplete.js). Shows
// `label`, points at `path`; the hover says `title` (default: the path).
export function buildMentionChip(path, label, title) {
    var chip = document.createElement('span');
    chip.className = 'at-mention';
    chip.setAttribute('data-file', path || '');
    if (title || path) chip.setAttribute('title', title || path);
    chip.setAttribute('contenteditable', 'false');
    chip.textContent = '@' + (label || path);
    return chip;
}
var _buildMention = buildMentionChip;

// dropmention: put dropped items at `range` in ONE edit, so a single Ctrl+Z
// takes the whole drop back out (plan D6). items, in order:
//   {kind: 'image', file}                -- shown as a picture, as a paste is
//   {kind: 'mention', path, label}       -- an @-mention chip of `path`
// A mention with no path yet (a file still being saved) shows `label` and
// carries data-pending until setDroppedMentionPath fills it in. Items are
// joined by single spaces; spaceBefore/spaceAfter add one at either end so
// the drop never runs into a word (plan D2b). Returns the mention chips.
export function insertDroppedItems(range, items, spacing) {
    if (!_el || !items || items.length === 0) return [];
    spacing = spacing || {};
    var token = 'drop_' + Date.now() + '_' + (++_attachmentCounter);
    var holder = document.createElement('div');
    if (spacing.spaceBefore) holder.appendChild(document.createTextNode(' '));
    items.forEach(function (item, n) {
        if (n > 0) holder.appendChild(document.createTextNode(' '));
        var node;
        if (item.kind === 'image') {
            node = _buildImage(item.file, _registerImage(item.file));
        } else {
            node = _buildMention(item.path, item.label);
            if (!item.path) node.setAttribute('data-pending', '');
            node.setAttribute('data-drop-token', token + '_' + n);
        }
        holder.appendChild(node);
        if (item.kind === 'image') holder.appendChild(document.createTextNode('​'));
    });
    if (spacing.spaceAfter) holder.appendChild(document.createTextNode(' '));

    _el.focus();
    var sel = window.getSelection();
    sel.removeAllRanges();
    sel.addRange(range);
    var done = false;
    if (document.execCommand) {
        try { done = document.execCommand('insertHTML', false, holder.innerHTML); } catch (e) { done = false; }
    }
    if (!done) {
        var frag = document.createDocumentFragment();
        var last = holder.lastChild;
        while (holder.firstChild) frag.appendChild(holder.firstChild);
        range.insertNode(frag);
        var after = document.createRange();
        after.setStartAfter(last);
        after.collapse(true);
        sel.removeAllRanges();
        sel.addRange(after);
        _el.dispatchEvent(new Event('input', { bubbles: true }));
    }
    var chips = [];
    items.forEach(function (item, n) {
        if (item.kind === 'image') return;
        var chip = _el.querySelector('[data-drop-token="' + token + '_' + n + '"]');
        if (chip) { chip.removeAttribute('data-drop-token'); chips.push(chip); }
    });
    return chips;
}

// A dropped file has been saved (or found in the project, droppath D2): its
// chip now points there. The chip keeps showing the file's name; the sent text
// carries the path, and the hover says `title` (default: the path).
export function setDroppedMentionPath(chip, path, title) {
    if (!chip) return;
    chip.setAttribute('data-file', path);
    chip.setAttribute('title', title || path);
    chip.removeAttribute('data-pending');
    if (_el) _el.dispatchEvent(new Event('input', { bubbles: true }));
}

export function insertImageAtCursor(file) {
    if (!_el) return;
    _el.focus();

    var img = _buildImage(file, _registerImage(file));

    var sel = window.getSelection();
    if (!sel.rangeCount) {
        _el.appendChild(img);
    } else {
        var range = sel.getRangeAt(0);
        range.deleteContents();
        range.insertNode(img);
        var zwsp = document.createTextNode('​');
        range.setStartAfter(img);
        range.insertNode(zwsp);
        range.setStartAfter(zwsp);
        range.collapse(true);
        sel.removeAllRanges();
        sel.addRange(range);
    }

    _el.dispatchEvent(new Event('input', { bubbles: true }));
}

export async function getImageAttachments() {
    var results = [];
    for (var [id, entry] of _attachmentMap) {
        var dataUrl = await _fileToDataUrl(entry.file);
        results.push({
            type: 'image',
            data: dataUrl,
            mime: entry.file.type,
            filename: entry.file.name || 'pasted-image.png',
            size: entry.file.size,
        });
    }
    return results;
}

function _fileToDataUrl(file) {
    return new Promise(function (resolve, reject) {
        var reader = new FileReader();
        reader.onload = function (e) { resolve(e.target.result); };
        reader.onerror = function () { reject(new Error('Failed to read file')); };
        reader.readAsDataURL(file);
    });
}

export function clearImageAttachments() {
    _attachmentMap.forEach(function (entry) {
        URL.revokeObjectURL(entry.blobUrl);
    });
    _attachmentMap.clear();
    _setAsideMap.forEach(function (entry) {
        URL.revokeObjectURL(entry.blobUrl);
    });
    _setAsideMap.clear();
}

export function getComposerCursorOffset() {
    if (!_el) return 0;
    var sel = window.getSelection();
    if (!sel.rangeCount) return 0;
    var range = sel.getRangeAt(0);
    var preRange = document.createRange();
    preRange.selectNodeContents(_el);
    preRange.setEnd(range.startContainer, range.startOffset);
    var text = preRange.toString().replace(/​/g, '');
    return text.length;
}

export function setComposerCursorOffset(offset) {
    if (!_el) return;
    var walker = document.createTreeWalker(_el, NodeFilter.SHOW_TEXT, null, false);
    var count = 0;
    var node;
    while ((node = walker.nextNode())) {
        var clean = node.textContent.replace(/​/g, '');
        if (count + clean.length >= offset) {
            var localOffset = offset - count;
            var rawOffset = 0;
            var cleanCount = 0;
            for (var i = 0; i < node.textContent.length; i++) {
                if (node.textContent[i] !== '​') {
                    if (cleanCount === localOffset) break;
                    cleanCount++;
                }
                rawOffset++;
            }
            var sel = window.getSelection();
            var range = document.createRange();
            range.setStart(node, rawOffset);
            range.collapse(true);
            sel.removeAllRanges();
            sel.addRange(range);
            return;
        }
        count += clean.length;
    }
}

export function insertTextAtCursor(text) {
    if (!_el) return;
    _el.focus();
    // Use execCommand('insertText') for browser-native undo (Ctrl+Z) support.
    // Range API insertions bypass the browser's undo stack. execCommand is
    // deprecated but has no replacement for undo-compatible contenteditable
    // insertion — every major chat app (ChatGPT, Claude.ai) uses it.
    if (document.execCommand) {
        document.execCommand('insertText', false, text);
        return;
    }
    // Fallback for environments without execCommand
    var sel = window.getSelection();
    if (!sel.rangeCount) {
        _el.appendChild(document.createTextNode(text));
        return;
    }
    var range = sel.getRangeAt(0);
    range.deleteContents();
    var textNode = document.createTextNode(text);
    range.insertNode(textNode);
    range.setStartAfter(textNode);
    range.setEndAfter(textNode);
    sel.removeAllRanges();
    sel.addRange(range);
}

export async function getComposerContentParts() {
    if (!_el) return [];
    var raw = [];
    function walk(node) {
        for (var i = 0; i < node.childNodes.length; i++) {
            var child = node.childNodes[i];
            if (child.nodeType === Node.TEXT_NODE) {
                var t = child.textContent.replace(/​/g, '');
                if (t) raw.push({ type: 'text', text: t });
            } else if (child.nodeName === 'BR') {
                raw.push({ type: 'text', text: '\n' });
            } else if (child.nodeName === 'IMG' && child.hasAttribute('data-attachment-id')) {
                var attId = child.getAttribute('data-attachment-id');
                var entry = _attachmentMap.get(attId);
                if (entry) raw.push({ type: 'image', file: entry.file });
            } else if (child.nodeName === 'DIV' || child.nodeName === 'P') {
                if (raw.length > 0) raw.push({ type: 'text', text: '\n' });
                walk(child);
            } else {
                walk(child);
            }
        }
    }
    walk(_el);
    var parts = [];
    for (var r of raw) {
        if (r.type === 'image') {
            var dataUrl = await _fileToDataUrl(r.file);
            parts.push({ type: 'image', data: dataUrl, mime: r.file.type, filename: r.file.name || 'pasted-image.png', size: r.file.size });
        } else if (parts.length > 0 && parts[parts.length - 1].type === 'text') {
            parts[parts.length - 1].text += r.text;
        } else {
            parts.push({ type: 'text', text: r.text });
        }
    }
    return parts;
}

export function getComposerElement() {
    return _el;
}

// Window exports for non-module scripts (at-autocomplete, skill-commands, bootstrap)
if (typeof window !== 'undefined') {
    window.getComposerText = getComposerText;
    window.setComposerText = setComposerText;
    window.setComposerTextWithAtMentions = setComposerTextWithAtMentions;
    window.prependComposerText = prependComposerText;
    window.clearComposer = clearComposer;
    window.getComposerCursorOffset = getComposerCursorOffset;
    window.setComposerCursorOffset = setComposerCursorOffset;
    window.insertTextAtCursor = insertTextAtCursor;
    window.insertImageAtCursor = insertImageAtCursor;
    window.insertDroppedItems = insertDroppedItems;
    window.getImageAttachments = getImageAttachments;
    window.clearImageAttachments = clearImageAttachments;
    window.getComposerContentParts = getComposerContentParts;
}
