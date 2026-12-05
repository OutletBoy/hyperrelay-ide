/*
 * Settings > Keyboard shortcuts (settingslift S7): every shortcut the app has
 * registered with window.ShortcutManager, in one searchable list.
 *
 * Search matches the words ("send"), the keys as typed ("ctrl+l", "Ctrl L")
 * and the kind ("chat"). Esc in the search box clears it and stays in
 * Settings; Esc again (empty box) closes Settings as usual. Changing a
 * shortcut is a later step (LA, 2026-09-23), so the list only reads.
 * The same list shows over the work with the ? key (shortcut-manager.js).
 * Styles: settings-row.css (S7 block).
 */
'use strict';

/* The kinds in the order people meet them; unknown kinds go last. */
var KINDS = [
    { key: 'general', label: 'Anywhere' },
    { key: 'chat', label: 'Typing a message' },
    { key: 'streaming', label: 'While a reply is coming' },
    { key: 'tools', label: 'Files and tools' }
];

var KEY_WORDS = {
    Enter: 'Enter', Escape: 'Esc', ArrowUp: 'Up', ArrowDown: 'Down',
    ArrowLeft: 'Left', ArrowRight: 'Right', ' ': 'Space', Backspace: 'Backspace',
    Delete: 'Del', Tab: 'Tab'
};

var MOD_ORDER = { ctrl: 0, meta: 0, shift: 1, alt: 2 };

function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
}

function isMac() {
    var sm = window.ShortcutManager;
    return !!(sm && typeof sm.isMac === 'function' && sm.isMac());
}

/* ['Ctrl', 'L'] -- each key as its own word, in the usual order. */
function keysOf(def, mac) {
    var mods = (def.modifiers || []).slice().sort(function (a, b) {
        var x = MOD_ORDER[String(a).toLowerCase()];
        var y = MOD_ORDER[String(b).toLowerCase()];
        return (x == null ? 3 : x) - (y == null ? 3 : y);
    });
    var words = mods.map(function (m) {
        m = String(m).toLowerCase();
        if (m === 'ctrl' || m === 'meta') return mac ? 'Cmd' : 'Ctrl';
        if (m === 'alt') return mac ? 'Option' : 'Alt';
        if (m === 'shift') return 'Shift';
        return m;
    });
    var key = String(def.key || '');
    words.push(KEY_WORDS[key] || (key.length === 1 ? key.toUpperCase() : key));
    return words;
}

/* Lower case with spaces, plus signs and dashes squeezed out, so "Ctrl L",
 * "ctrl+l" and "Ctrl-L" all read as "ctrll". */
function squeeze(text) {
    return String(text || '').toLowerCase().replace(/[\s+\-]+/g, '');
}

function kindLabel(key) {
    for (var i = 0; i < KINDS.length; i++) {
        if (KINDS[i].key === key) return KINDS[i].label;
    }
    return 'Other';
}

function listShortcuts() {
    var sm = window.ShortcutManager;
    if (!sm || typeof sm.getAll !== 'function') return [];
    var mac = isMac();
    return sm.getAll().filter(function (d) { return d && !d.hidden; }).map(function (d) {
        var keys = keysOf(d, mac);
        var kind = kindLabel(d.category);
        return {
            id: d.id,
            name: d.description || d.id,
            keys: keys,
            kind: d.category || 'other',
            kindLabel: kind,
            words: (d.description + ' ' + d.id + ' ' + d.category + ' ' + kind).toLowerCase(),
            chord: squeeze(keys.join('+'))
        };
    });
}

function matches(item, query) {
    var q = String(query || '').trim().toLowerCase();
    if (!q) return true;
    if (item.words.indexOf(q) !== -1) return true;
    var tight = squeeze(q);
    // Keys match whole: "ctrl+l" finds Ctrl+L, never Ctrl+Shift+L.
    return !!tight && item.chord === tight;
}

function paintItem(item) {
    var li = el('li', 'hr-shortcut');
    li.setAttribute('data-shortcut', item.id);
    li.appendChild(el('span', 'hr-shortcut-name', item.name)).setAttribute('data-shortcut-name', '1');
    var keys = el('span', 'hr-shortcut-keys');
    keys.setAttribute('data-shortcut-keys', '1');
    keys.setAttribute('aria-label', item.keys.join(' plus '));
    item.keys.forEach(function (k, i) {
        if (i > 0) keys.appendChild(el('span', 'hr-shortcut-plus', '+')).setAttribute('aria-hidden', 'true');
        keys.appendChild(el('kbd', 'hr-shortcut-key', k));
    });
    li.appendChild(keys);
    return li;
}

/* Draw the list into `host`. Returns {filter(query)} for tests and search. */
function renderShortcuts(host) {
    if (!host) return null;
    var items = listShortcuts();
    var wrap = el('div', 'hr-shortcuts');
    wrap.setAttribute('data-shortcuts', '1');

    var field = el('div', 'hr-shortcuts-search');
    var glyph = el('i', 'ri-search-line');
    glyph.setAttribute('aria-hidden', 'true');
    field.appendChild(glyph);
    var box = el('input', 'hr-shortcuts-search-input');
    box.setAttribute('type', 'search');
    box.setAttribute('data-shortcut-search', '1');
    box.setAttribute('placeholder', 'Search shortcuts, like "send" or "Ctrl+L"');
    box.setAttribute('aria-label', 'Search keyboard shortcuts');
    box.setAttribute('autocomplete', 'off');
    box.setAttribute('spellcheck', 'false');
    field.appendChild(box);
    wrap.appendChild(field);

    var count = el('p', 'hr-shortcuts-count');
    count.setAttribute('aria-live', 'polite');
    wrap.appendChild(count);

    var lists = [];
    var order = KINDS.map(function (k) { return k.key; });
    items.forEach(function (it) { if (order.indexOf(it.kind) === -1) order.push(it.kind); });
    order.forEach(function (kind) {
        var ofKind = items.filter(function (it) { return it.kind === kind; });
        if (!ofKind.length) return;
        var block = el('div', 'hr-shortcuts-kind');
        block.setAttribute('data-shortcut-kind', kind);
        var caption = el('p', 'hr-shortcuts-kind-label', ofKind[0].kindLabel);
        caption.setAttribute('id', 'hr-shortcuts-kind-' + kind);
        block.appendChild(caption);
        var ul = el('ul', 'hr-shortcuts-list');
        ul.setAttribute('aria-labelledby', caption.getAttribute('id'));
        ofKind.forEach(function (it) {
            var li = paintItem(it);
            li.__item = it;
            ul.appendChild(li);
        });
        block.appendChild(ul);
        wrap.appendChild(block);
        lists.push(block);
    });

    var none = el('p', 'hr-shortcuts-empty');
    none.setAttribute('data-shortcut-empty', '1');
    none.hidden = true;
    wrap.appendChild(none);

    if (!items.length) {
        none.hidden = false;
        none.textContent = 'No shortcuts are loaded yet. Reopen Settings in a moment.';
    }

    function filter(query) {
        var shown = 0;
        lists.forEach(function (block) {
            var any = false;
            block.querySelectorAll('[data-shortcut]').forEach(function (li) {
                var ok = matches(li.__item, query);
                li.hidden = !ok;
                if (ok) { any = true; shown += 1; }
            });
            block.hidden = !any;
        });
        var q = String(query || '').trim();
        if (items.length) {
            none.hidden = shown > 0;
            none.textContent = shown ? '' : 'No shortcut matches "' + q + '". Try a word like "chat" or keys like "Ctrl+F".';
        }
        count.textContent = q ? (shown + (shown === 1 ? ' shortcut' : ' shortcuts') + ' found')
            : (items.length + ' shortcuts');
        return shown;
    }

    box.addEventListener('input', function () { filter(box.value); });
    box.addEventListener('keydown', function (ev) {
        if (ev.key !== 'Escape' || !box.value) return;
        // Esc clears the search first; Settings stays open.
        box.value = '';
        filter('');
        ev.preventDefault();
        ev.stopPropagation();
    });

    filter('');
    host.appendChild(wrap);
    return { filter: filter };
}

var api = { renderShortcuts: renderShortcuts, listShortcuts: listShortcuts, matches: matches };

if (typeof window !== 'undefined') {
    window.SettingsShortcuts = api;
}

export { renderShortcuts, listShortcuts, matches, keysOf, squeeze };
