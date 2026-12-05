/*
 * Phone settings sheet -- level A sections, level B rows, pinned search.
 * Spec section 7. Host: #hr-sheet-body when data-sheet="settings".
 * settingslift S1 (spec C1/C2/C12 phone forms, Revision 2): a welcome line,
 * small section tiles (the LA, 2026-09-23: "a bit too big"), the full section
 * sentence on level B with Reset at its foot, and the count of matches.
 */
'use strict';

import {
    getSections,
    getSettingsForSection,
    getGroupsForSection,
    getResettableSettings
} from './settings-registry.js';
import { renderRow, mountSurface, paintEmptyState, askToResetSection } from './settings-row.js';
import { filterSettings, summaryText } from './settings-search.js';
import { paintGroupCard } from './settings-shelf.js';
import { primeStores, isPrimed } from './settings-save.js';

var SEARCH_DEBOUNCE_MS = 120;
var PHONE_HELLO = 'Make HyperRelay work your way. Changes save as you go, and every section can be reset.';
var FLASH_MS = 800;

var mounted = null;
var level = 'a';
var sectionId = null;
var query = '';
var searchTimer = null;
var keyHandler = null;
var opts = {};

function emptyNode(node) {
    while (node && node.children && node.children.length) {
        node.removeChild(node.children[0]);
    }
}

function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
}

function paintSetting(desc) {
    var row = el('div', 'hr-setting-row');
    renderRow(row, desc, {});
    if (desc.kind === 'surface') mountSurface(row, desc);
    return row;
}

function currentHost() {
    return mounted;
}

function bindEscape() {
    unbindEscape();
    keyHandler = function (ev) {
        if (!ev || ev.key !== 'Escape') return;
        if (!mounted) return;
        // An open dialog (Add a model, a model's edit view) owns Escape: it
        // closes that dialog only (argonglobal-b r2 1).
        if (document.querySelector && document.querySelector('dialog[open]')) return;
        if (level === 'b') {
            showLevelA();
            return;
        }
        /* dismissSheet slides the sheet away like every other way out;
         * closeSheet is the instant fallback for an older shell. */
        var shell = window.PhoneShell;
        if (shell && typeof shell.dismissSheet === 'function') {
            shell.dismissSheet();
        } else if (shell && typeof shell.closeSheet === 'function') {
            shell.closeSheet();
        }
    };
    if (typeof document !== 'undefined' && document.addEventListener) {
        document.addEventListener('keydown', keyHandler);
    }
}

function unbindEscape() {
    if (keyHandler && typeof document !== 'undefined' && document.removeEventListener) {
        document.removeEventListener('keydown', keyHandler);
    }
    keyHandler = null;
}

function paintSearch(root) {
    var search = el('input', 'hr-settings-phone-search');
    search.setAttribute('type', 'search');
    search.setAttribute('role', 'searchbox');
    search.setAttribute('aria-label', 'Search settings');
    search.setAttribute('placeholder', 'Search settings');
    search.setAttribute('id', 'hr-settings-phone-search');
    search.value = query || '';
    search.addEventListener('input', function () {
        query = search.value;
        if (searchTimer) clearTimeout(searchTimer);
        searchTimer = setTimeout(function () {
            searchTimer = null;
            applyQuery(search.value, false);
        }, SEARCH_DEBOUNCE_MS);
    });
    search.addEventListener('keydown', function (ev) {
        if (!ev || ev.key !== 'Enter') return;
        if (searchTimer) { clearTimeout(searchTimer); searchTimer = null; }
        query = search.value;
        applyQuery(search.value, true);
    });
    search.addEventListener('paste', function () {
        setTimeout(function () {
            if (searchTimer) { clearTimeout(searchTimer); searchTimer = null; }
            query = search.value;
            applyQuery(search.value, true);
        }, 0);
    });
    root.appendChild(search);
    return search;
}

function paintBackSlot(root) {
    var slot = el('div', 'hr-settings-phone-back-slot');
    slot.setAttribute('data-phone-back-slot', '1');
    root.appendChild(slot);
    return slot;
}

function fillBack(slot, section) {
    emptyNode(slot);
    if (!section) {
        slot.style.display = 'none';
        return;
    }
    slot.style.display = '';
    var back = el('button', 'hr-settings-phone-back');
    back.setAttribute('type', 'button');
    back.setAttribute('aria-label', 'All settings');
    var chev = el('i', 'ri-arrow-left-line hr-settings-phone-back-icon');
    chev.setAttribute('aria-hidden', 'true');
    back.appendChild(chev);
    back.appendChild(el('span', 'hr-settings-phone-back-label', section.label));
    back.addEventListener('click', function () { showLevelA(); });
    slot.appendChild(back);
}

/* C2 phone form: Reset sits at the foot of the section, full width. */
function paintReset(scroll, section) {
    var resettable = getResettableSettings(section.id, opts).length;
    if (!resettable) return;
    var reset = el('button', 'hr-settings-reset hr-settings-phone-reset');
    reset.setAttribute('type', 'button');
    reset.setAttribute('data-reset-section', section.id);
    reset.setAttribute('aria-label', 'Reset ' + section.label + ' to shipped defaults');
    var glyph = el('i', 'ri-arrow-go-back-line');
    glyph.setAttribute('aria-hidden', 'true');
    reset.appendChild(glyph);
    reset.appendChild(el('span', null, 'Reset section'));
    reset.addEventListener('click', function () {
        askToResetSection(section, resettable, document);
    });
    scroll.appendChild(reset);
}

function paintScroll(root) {
    var scroll = el('div', 'hr-settings-phone-scroll');
    scroll.setAttribute('data-phone-scroll', '1');
    root.appendChild(scroll);
    return scroll;
}

function paintSectionCell(section) {
    var cell = el('button', 'hr-settings-phone-cell');
    cell.setAttribute('type', 'button');
    cell.setAttribute('data-settings-section', section.id);
    var icon = el('span', 'hr-settings-phone-cell-icon');
    icon.setAttribute('aria-hidden', 'true');
    icon.appendChild(el('i', section.icon || 'ri-settings-3-line'));
    var copy = el('div', 'hr-settings-phone-cell-copy');
    copy.appendChild(el('span', 'hr-settings-phone-cell-label', section.label));
    copy.appendChild(el('span', 'hr-settings-phone-cell-blurb', section.blurb || ''));
    var chevron = el('i', 'ri-arrow-right-s-line hr-settings-phone-chevron');
    chevron.setAttribute('aria-hidden', 'true');
    chevron.setAttribute('data-chevron', '1');
    cell.appendChild(icon);
    cell.appendChild(copy);
    cell.appendChild(chevron);
    cell.addEventListener('click', function () { showLevelB(section.id); });
    return cell;
}

function paintHit(hit) {
    var btn = el('button', 'hr-settings-phone-hit');
    btn.setAttribute('type', 'button');
    btn.setAttribute('data-setting-id', hit.id);
    btn.setAttribute('data-search-hit', hit.id);
    btn.appendChild(el('span', 'hr-settings-phone-hit-label', hit.label));
    if (hit.path) btn.appendChild(el('span', 'hr-settings-phone-hit-path', hit.path));
    btn.addEventListener('click', function () {
        showLevelB(hit.sectionId, { focusId: hit.id, flash: true });
    });
    return btn;
}

function paintEmpty(scroll, q) {
    var emptyEl = el('div', 'hr-settings-empty');
    emptyEl.setAttribute('id', 'hr-settings-phone-empty');
    paintEmptyState(emptyEl, {
        reason: 'No settings match \'' + q + '\'.',
        next: 'Try another word, or clear the search.',
        actionLabel: 'Clear search',
        onAction: function () {
            query = '';
            var search = mounted && mounted.querySelector('#hr-settings-phone-search');
            if (search) search.value = '';
            applyQuery('', true);
            if (search && search.focus) search.focus();
        }
    });
    scroll.appendChild(emptyEl);
}

function announce(text) {
    var live = mounted && mounted.querySelector('[data-set-live]');
    if (live) live.textContent = text;
}

function paintLevelA(scroll) {
    emptyNode(scroll);
    var q = String(query || '').trim();
    var sections = getSections();
    if (!q) {
        var list = el('div', 'hr-settings-phone-list');
        sections.forEach(function (section) {
            list.appendChild(paintSectionCell(section));
        });
        scroll.appendChild(list);
        return;
    }
    var hits = filterSettings(q);
    var summary = el('p', 'hr-settings-search-summary', summaryText(hits.length, q));
    scroll.appendChild(summary);
    announce(summaryText(hits.length, q));
    var hitSections = Object.create(null);
    hits.forEach(function (h) { hitSections[h.sectionId] = true; });
    var qLower = q.toLowerCase();
    var shown = 0;
    sections.forEach(function (section) {
        var blob = ((section.label || '') + ' ' + (section.blurb || '')).toLowerCase();
        if (hitSections[section.id] || blob.indexOf(qLower) !== -1) {
            scroll.appendChild(paintSectionCell(section));
            shown += 1;
        }
    });
    if (hits.length) {
        var header = el('h3', 'hr-settings-phone-matching', 'Matching settings');
        header.setAttribute('data-matching-settings', '1');
        scroll.appendChild(header);
        hits.forEach(function (h) { scroll.appendChild(paintHit(h)); });
        shown += hits.length;
    }
    if (!shown && !hits.length) paintEmpty(scroll, q);
}

/* C3: a heading, one sentence and one card; search hits draw folds open. */
function paintGroupBlock(group, members, openFolds) {
    return paintGroupCard(group, members, paintSetting, { openFolds: !!openFolds });
}

function paintLevelB(scroll, sid, focus) {
    emptyNode(scroll);
    scroll.className = 'hr-settings-phone-scroll hr-settings-phone-rows';
    var section = findSection(sid);
    if (section) {
        var intro = el('p', 'hr-settings-section-blurb', section.sentence || section.blurb || '');
        intro.setAttribute('data-section-intro', '1');
        scroll.appendChild(intro);
    }
    var settings = getSettingsForSection(sid, opts);
    var q = String(query || '').trim();
    if (q) {
        var hits = filterSettings(q);
        var hitIds = Object.create(null);
        hits.forEach(function (h) { hitIds[h.id] = true; });
        settings = settings.filter(function (desc) { return hitIds[desc.id]; });
    }
    var groups = getGroupsForSection(sid);
    groups.forEach(function (g) {
        var members = settings.filter(function (desc) {
            return desc.group && desc.group.id === g.id;
        });
        if (!members.length) return;
        scroll.appendChild(paintGroupBlock(g, members, !!q));
    });
    var leftover = settings.filter(function (desc) {
        return !desc.group || !groups.some(function (g) { return g.id === desc.group.id; });
    });
    leftover.forEach(function (desc) { scroll.appendChild(paintSetting(desc)); });
    if (section && !q) paintReset(scroll, section);
    if (focus && focus.focusId) {
        var row = scroll.querySelector('[data-setting-id="' + focus.focusId + '"]');
        if (row) {
            if (typeof row.scrollIntoView === 'function') row.scrollIntoView();
            if (focus.flash) {
                row.classList.add('hr-settings-row-flash');
                setTimeout(function () { row.classList.remove('hr-settings-row-flash'); }, FLASH_MS);
            }
        }
    }
}

function findSection(id) {
    var sections = getSections();
    var i;
    for (i = 0; i < sections.length; i++) {
        if (sections[i].id === id) return sections[i];
    }
    return null;
}

function markLevel(host) {
    host.setAttribute('data-phone-level', level);
    var intro = host.querySelector('.hr-settings-phone-intro');
    if (intro) intro.style.display = level === 'a' ? '' : 'none';
}

function showLevelA() {
    level = 'a';
    sectionId = null;
    var host = currentHost();
    if (!host) return;
    markLevel(host);
    var slot = host.querySelector('[data-phone-back-slot]');
    var scroll = host.querySelector('[data-phone-scroll]');
    fillBack(slot, null);
    if (scroll) {
        scroll.className = 'hr-settings-phone-scroll';
        paintLevelA(scroll);
    }
}

function showLevelB(sid, focus) {
    level = 'b';
    sectionId = sid;
    var host = currentHost();
    if (!host) return;
    markLevel(host);
    var section = findSection(sid);
    fillBack(host.querySelector('[data-phone-back-slot]'), section);
    paintLevelB(host.querySelector('[data-phone-scroll]'), sid, focus || {});
    redrawWhenPrimed(sid);
}

/* settingslift S6: the sheet draws at once, before the server's lists load.
 * Rows that come FROM those lists (every time limit, every review reason)
 * appear only after, so the open section is drawn again then -- once, and
 * only if it gained rows, so nothing a person is typing into is redrawn. */
function redrawWhenPrimed(sid) {
    if (isPrimed()) return;
    var before = getSettingsForSection(sid, opts).length;
    primeStores().then(function () {
        if (level !== 'b' || sectionId !== sid || String(query || '').trim()) return;
        if (getSettingsForSection(sid, opts).length === before) return;
        var host = currentHost();
        var scroll = host && host.querySelector('[data-phone-scroll]');
        if (scroll) paintLevelB(scroll, sid, {});
    });
}

function applyQuery(next, immediate) {
    query = next;
    if (!immediate && searchTimer) return;
    var host = currentHost();
    if (!host) return;
    var scroll = host.querySelector('[data-phone-scroll]');
    if (!scroll) return;
    if (level === 'b' && sectionId) paintLevelB(scroll, sectionId, {});
    else paintLevelA(scroll);
}

function mount(root, mountOpts) {
    unmount();
    opts = mountOpts || {};
    emptyNode(root);
    mounted = root;
    level = 'a';
    sectionId = null;
    query = '';
    root.className = ((root.className || '') + ' hr-settings-phone').trim();
    root.setAttribute('data-phone-level', 'a');
    root.appendChild(el('p', 'hr-settings-phone-intro', PHONE_HELLO));
    var live = el('div', 'hr-settings-sr');
    live.setAttribute('data-set-live', '1');
    live.setAttribute('aria-live', 'polite');
    live.setAttribute('role', 'status');
    root.appendChild(live);
    paintBackSlot(root);
    paintSearch(root);
    var scroll = paintScroll(root);
    fillBack(root.querySelector('[data-phone-back-slot]'), null);
    paintLevelA(scroll);
    bindEscape();
    return root;
}

function unmount() {
    if (searchTimer) { clearTimeout(searchTimer); searchTimer = null; }
    unbindEscape();
    mounted = null;
    level = 'a';
    sectionId = null;
    query = '';
    opts = {};
}

function collectRenderedIds(fixture) {
    fixture = fixture || {};
    var host = fixture.root || document.createElement('div');
    mount(host, fixture);
    var ids = [];
    var seen = Object.create(null);
    var sections = getSections();
    var i;
    for (i = 0; i < sections.length; i++) {
        showLevelB(sections[i].id);
        var nodes = host.querySelectorAll('[data-setting-id]');
        var j;
        for (j = 0; j < nodes.length; j++) {
            var id = nodes[j].getAttribute('data-setting-id');
            if (id && !seen[id]) {
                seen[id] = true;
                ids.push(id);
            }
        }
    }
    return ids;
}

const api = {
    mount: mount,
    unmount: unmount,
    collectRenderedIds: collectRenderedIds,
    showLevelA: showLevelA,
    showLevelB: showLevelB
};

if (typeof window !== 'undefined') {
    window.SettingsPhoneSheet = api;
}

export { mount, unmount, collectRenderedIds };
