// js/components/composer-path-link.js
// droppath (2026-09-23): a full path pasted or typed into the chat box becomes
// the same blue mention chip as a file picked from the @ list -- pointing at
// the real file, any size, nothing copied.
//
//   paste  "D:\notes\plan.md"   -> @plan.md   (hover: the full path)
//   type   D:\notes\plan.md␠    -> the same, once the word is finished
//   a path that is not a file   -> stays text, untouched
//
// The page never decides what may be read. Every path is sent to the server
// (POST /api/chat-attachments/check-path, server/droppath.py), which says
// whether it is a real file. The answer is the same on the phone as at the PC
// (phoneparity, 2026-09-23).

'use strict';

import { buildMentionChip } from './composer-input.js';

const CHECK_ROUTE = '/api/chat-attachments/check-path';
const FULL_PATH = /^(?:[A-Za-z]:[\\/]|\\\\|\/)/;
const TRAILING = /[.,;:!?)\]}>]+$/;

function isFullPath(text) {
    return FULL_PATH.test(text) && text.length >= 3;
}

// What a candidate asks the server about: no quotes, no leading @.
function cleanPath(raw) {
    var text = raw.replace(/^@/, '');
    if (text.length >= 2 && (text[0] === '"' || text[0] === "'") && text[text.length - 1] === text[0]) {
        text = text.slice(1, -1);
    }
    return text.trim();
}

// Every full path in `text`, word by word, in order: {raw, path}. `raw` is the
// exact text to replace (quotes and a leading @ included); `path` is what the
// server checks. In running text a path with spaces must be quoted, as
// Explorer's "Copy as path" does. Pure function.
export function findPathCandidates(text) {
    var out = [];
    var re = /(^|\s)(@?"[^"\r\n]+"|@?'[^'\r\n]+'|@?\S+)/g;
    var m;
    text = String(text || '');
    while ((m = re.exec(text)) !== null) {
        var raw = m[2];
        if (!/^@?["']/.test(raw)) raw = raw.replace(TRAILING, '');
        var path = cleanPath(raw);
        if (raw && isFullPath(path)) out.push({ raw: raw, path: path });
    }
    return out;
}

// A one-line paste that starts with a full path and has spaces in it may be
// ONE path with spaces (a copied path often is). Tried first; when it is not a
// file, the words are tried one by one. Null when there is nothing to try.
export function wholePathOf(text) {
    var whole = String(text || '').trim();
    if (!whole || /[\r\n]/.test(whole) || /^@?["']/.test(whole)) return null;
    var path = whole.replace(/^@/, '');
    return (isFullPath(path) && /\s/.test(path)) ? { raw: whole, path: path } : null;
}

function flat(s) { return s.replace(/\u00a0/g, ' '); }

// The first place `raw` sits in the box's own text (never inside a chip).
function locate(el, raw) {
    var walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT, {
        acceptNode: function (n) {
            return n.parentNode && n.parentNode.closest && n.parentNode.closest('.at-mention')
                ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT;
        },
    });
    var node;
    while ((node = walker.nextNode())) {
        var at = flat(node.data).indexOf(raw);
        if (at !== -1) return { node: node, start: at, end: at + raw.length };
    }
    return null;
}

function chipFor(result) {
    var chip = buildMentionChip(result.link, result.label);
    chip.setAttribute('data-link', 'path');
    if (!result.inside) chip.setAttribute('data-outside', '');
    return chip;
}

function replaceWithChip(el, raw, result) {
    var spot = locate(el, flat(raw));
    if (!spot) return false;
    var range = document.createRange();
    range.setStart(spot.node, spot.start);
    range.setEnd(spot.node, spot.end);
    range.deleteContents();
    var chip = chipFor(result);
    range.insertNode(chip);
    var next = chip.nextSibling;
    if (!next || next.nodeType !== 3 || !/^[\s\u00a0]/.test(next.data)) {
        // The caret needs somewhere to land after an atomic chip.
        var space = document.createTextNode(' ');
        chip.parentNode.insertBefore(space, chip.nextSibling);
        var sel = window.getSelection();
        if (sel && sel.rangeCount && el.contains(sel.anchorNode) && !next) {
            var after = document.createRange();
            after.setStartAfter(space);
            after.collapse(true);
            sel.removeAllRanges();
            sel.addRange(after);
        }
    }
    el.dispatchEvent(new Event('input', { bubbles: true }));
    return true;
}

function checkPath(path, fetchImpl) {
    return fetchImpl(CHECK_ROUTE, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: path }),
    }).then(function (res) {
        return res.json().catch(function () { return {}; }).then(function (body) {
            body.status = res.status;
            return body;
        });
    });
}

// Ask the server about each candidate; a real file becomes a chip, a missing
// one stays text. Resolves to how many were linked.
export function linkCandidates(el, candidates, fetchImpl) {
    return Promise.all(candidates.map(function (c) {
        return checkPath(c.path, fetchImpl).then(function (result) {
            if (result.ok && result.exists && result.link) return replaceWithChip(el, c.raw, result) ? 1 : 0;
            return 0;
        }).catch(function (err) {
            if (window.console) console.warn('[droppath] could not check a path:', err);
            return 0;
        });
    })).then(function (counts) {
        return counts.reduce(function (a, b) { return a + b; }, 0);
    });
}

// The word just finished by a typed space, when it is a full path.
function typedCandidate(el) {
    var sel = window.getSelection();
    if (!sel || !sel.rangeCount || !el.contains(sel.anchorNode) || sel.anchorNode.nodeType !== 3) return null;
    var before = flat(sel.anchorNode.data.slice(0, sel.anchorOffset));
    var m = before.match(/(?:^|\s)(@?"[^"]+"|@?'[^']+'|@?\S+)\s$/);
    if (!m) return null;
    var found = findPathCandidates(m[1]);
    return found.length === 1 ? found[0] : null;
}

// Wires the chat text box. Returns a teardown function.
export function initComposerPathLink(el, opts) {
    if (!el || el.__hrPathLink) return null;
    var win = (opts && opts.win) || window;
    var fetchImpl = (opts && opts.fetch) || function (u, o) { return win.fetch(u, o); };
    el.__hrPathLink = true;

    function onPaste(e) {
        var text = e.clipboardData ? e.clipboardData.getData('text/plain') : '';
        var whole = wholePathOf(text);
        var words = findPathCandidates(text);
        if (!whole && !words.length) return;
        // composer-input.js inserts the text first; link it once it is there.
        setTimeout(function () {
            if (!whole) { linkCandidates(el, words, fetchImpl); return; }
            linkCandidates(el, [whole], fetchImpl).then(function (linked) {
                if (!linked && words.length) linkCandidates(el, words, fetchImpl);
            });
        }, 0);
    }
    function onInput(e) {
        if (!e || e.inputType !== 'insertText' || !e.data || !/\s$/.test(e.data)) return;
        var c = typedCandidate(el);
        if (c) linkCandidates(el, [c], fetchImpl);
    }
    el.addEventListener('paste', onPaste);
    el.addEventListener('input', onInput);
    return function teardown() {
        el.removeEventListener('paste', onPaste);
        el.removeEventListener('input', onInput);
        delete el.__hrPathLink;
    };
}
