// js/components/composer-drop-point.js
// dropmention (2026-09-22): where in the chat box a dropped item goes.
//
// A drop lands in the GAP BETWEEN WORDS nearest the pointer, never inside a
// word (plan D2): the start of the text, the end, or a space between words.
// The composer is read as a flat run of "atoms" -- one per character, one per
// picture or @-mention chip, one per line break -- so a word split across two
// text nodes, a chip, or a picture all measure the same way.
//
//   dropPointAt(root, x, y)  -> {index, range, spaceBefore, spaceAfter}
//   caretBoxAt(root, point)  -> {x, top, height} on screen, for the drag caret
//
// No position under the pointer (an empty box, the box's padding, the attach
// button) means the end of the text.

'use strict';

var ZWSP = '​';

function isAtomicElement(el) {
    if (el.nodeName === 'IMG') return true;
    return !!(el.classList && el.classList.contains('at-mention'));
}

// word: part of a word (a drop may not split it); space: whitespace, so no
// extra space is needed beside it.
export function linearize(root) {
    var atoms = [];
    function walk(node) {
        for (var i = 0; i < node.childNodes.length; i++) {
            var child = node.childNodes[i];
            if (child.nodeType === 3) {
                var data = child.data;
                for (var k = 0; k < data.length; k++) {
                    var ch = data[k];
                    var space = ch !== ZWSP && /\s/.test(ch);
                    atoms.push({ node: child, off: k, ch: ch, word: ch !== ZWSP && !space, space: space });
                }
            } else if (child.nodeType !== 1) {
                continue;
            } else if (child.nodeName === 'BR') {
                atoms.push({ el: child, word: false, space: true, br: true });
            } else if (isAtomicElement(child)) {
                atoms.push({ el: child, word: false, space: false });
            } else if (child.nodeName === 'DIV' || child.nodeName === 'P') {
                // A new line starts here: a separator with nothing on screen.
                if (atoms.length) atoms.push({ el: child, word: false, space: true, virtual: true });
                walk(child);
            } else {
                walk(child);
            }
        }
    }
    walk(root);
    return atoms;
}

function indexOfChild(el) {
    return Array.prototype.indexOf.call(el.parentNode.childNodes, el);
}

// The DOM point just before an atom.
function pointBefore(atom) {
    if (atom.node) return { node: atom.node, offset: atom.off };
    if (atom.virtual) return { node: atom.el, offset: 0 };
    return { node: atom.el.parentNode, offset: indexOfChild(atom.el) };
}

// How many atoms start before a DOM point.
export function indexAtPoint(atoms, node, offset, doc) {
    var probe = (doc || document).createRange();
    probe.setStart(node, offset);
    probe.collapse(true);
    var count = 0;
    for (var i = 0; i < atoms.length; i++) {
        var p = pointBefore(atoms[i]);
        if (probe.comparePoint(p.node, p.offset) < 0) count = i + 1;
        else break;
    }
    return count;
}

function isGap(atoms, i) {
    return i === 0 || i === atoms.length || !atoms[i - 1].word || !atoms[i].word;
}

// The nearest word gap to atom index i (a tie goes after the word).
export function snapToGap(atoms, i) {
    if (isGap(atoms, i)) return i;
    var left = i - 1, right = i + 1;
    while (left > 0 && !isGap(atoms, left)) left--;
    while (right < atoms.length && !isGap(atoms, right)) right++;
    return (i - left) < (right - i) ? left : right;
}

function pointerPosition(root, x, y, doc) {
    var el = doc.elementFromPoint(x, y);
    if (!el || !root.contains(el)) return null;
    var node = null, offset = 0;
    if (typeof doc.caretPositionFromPoint === 'function') {
        var pos = doc.caretPositionFromPoint(x, y);
        if (pos) { node = pos.offsetNode; offset = pos.offset; }
    } else if (typeof doc.caretRangeFromPoint === 'function') {
        var r = doc.caretRangeFromPoint(x, y);
        if (r) { node = r.startContainer; offset = r.startOffset; }
    }
    if (!node || !root.contains(node)) return null;
    return { node: node, offset: offset };
}

// Where a drop at screen point (x, y) lands, and whether it needs a space on
// either side so nothing runs on (plan D2b).
export function dropPointAt(root, x, y, doc) {
    doc = doc || root.ownerDocument || document;
    var atoms = linearize(root);
    var at = pointerPosition(root, x, y, doc);
    var index = at ? snapToGap(atoms, indexAtPoint(atoms, at.node, at.offset, doc)) : atoms.length;
    var range = doc.createRange();
    if (index < atoms.length) {
        var p = pointBefore(atoms[index]);
        range.setStart(p.node, p.offset);
    } else {
        range.selectNodeContents(root);
        range.collapse(false);
    }
    range.collapse(true);
    return {
        index: index,
        range: range,
        atoms: atoms,
        spaceBefore: index > 0 && !atoms[index - 1].space,
        spaceAfter: index < atoms.length && !atoms[index].space,
    };
}

function boxOf(atom, doc) {
    if (atom.virtual || atom.br || atom.ch === '\n') return null;
    var rect;
    if (atom.node) {
        var r = doc.createRange();
        r.setStart(atom.node, atom.off);
        r.setEnd(atom.node, atom.off + 1);
        rect = r.getBoundingClientRect();
    } else {
        rect = atom.el.getBoundingClientRect();
    }
    return rect && rect.height > 0 ? rect : null;
}

// Where to draw the thin drag caret for a drop point, in screen coordinates.
export function caretBoxAt(root, point, doc) {
    doc = doc || root.ownerDocument || document;
    var atoms = point.atoms, i = point.index;
    var next = i < atoms.length ? boxOf(atoms[i], doc) : null;
    if (next) return { x: next.left, top: next.top, height: next.height };
    var prev = i > 0 ? boxOf(atoms[i - 1], doc) : null;
    if (prev) return { x: prev.right, top: prev.top, height: prev.height };
    var box = root.getBoundingClientRect();
    var style = (doc.defaultView || window).getComputedStyle(root);
    var line = parseFloat(style.lineHeight) || parseFloat(style.fontSize) * 1.5 || 20;
    return {
        x: box.left + (parseFloat(style.paddingLeft) || 0),
        top: box.top + (parseFloat(style.paddingTop) || 0),
        height: line,
    };
}
