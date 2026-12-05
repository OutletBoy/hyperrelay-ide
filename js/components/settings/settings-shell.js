/*
 * Desktop settings shell -- frame, navigation, section headers, search.
 * Spec section 6; settingslift S1 (docs/superpowers/audits/2026-09-22/
 * settingslift/spec.md C1, C2, C12, C16 and "Revision 2"). Styles:
 * settings-frame.css on the tokens of settings-tokens.css.
 * Layouts consume SETTINGS_REGISTRY; this file does not type a second list.
 */
'use strict';

import {
    getSections,
    getSettingsForSection,
    getSetting,
    getResettableSettings,
    getGroupsForSection,
    TAB_ALIASES,
    COMING_LATER_GROUP
} from './settings-registry.js';
import { renderRow, mountSurface, paintEmptyState, askToResetSection } from './settings-row.js';
import { filterSettings, summaryText, matchContext } from './settings-search.js';
import { paintGroupCard, syncFoldsToSearch } from './settings-shelf.js';

var ANNOUNCE_MS = 120;
var KEYS_URL = '/api/agents/keys';
var NAV_HELLO = 'Make HyperRelay work your way. Changes save as you go.';
var NAV_FOOT = 'Every section has a Reset button.';
var SEARCH_PLACEHOLDER = 'Search settings, like "voice" or "API key"';
var WELCOME_TEXT = 'Start by adding an API key: it lets HyperRelay talk to an AI model. '
    + 'Everything else already has a sensible setting, so you can change things later, '
    + 'one at a time.';
var WELCOME_STEPS = [
    ['ri-check-line', 'Changes save as you go'],
    ['ri-arrow-go-back-line', 'Every section can be reset'],
    ['ri-search-line', 'Search finds any setting']
];
/* Only chips whose filter is real today ship. "Changed" needs the row's
 * modified state (S2) and "Needs a key" the key state (S4/S5); a chip that
 * filters to nothing would promise what the page cannot do. */
var CHIPS = [
    { id: 'coming-later', label: 'Coming later', icon: 'ri-time-line',
        keep: function (row) { return row.getAttribute('data-parked') === '1'; } }
];

function emptyNode(node) {
    while (node.children && node.children.length) {
        node.removeChild(node.children[0]);
    }
}

function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
}

/* A NodeList has forEach but not indexOf or some; every list here is an Array. */
function all(node, selector) {
    return Array.prototype.slice.call(node.querySelectorAll(selector));
}

function icon(name, extra) {
    var node = el('i', name + (extra ? ' ' + extra : ''));
    node.setAttribute('aria-hidden', 'true');
    return node;
}

/* Loose text goes in a span: every child of a Settings node is an element. */
function withText(node, text) {
    node.appendChild(el('span', null, text));
    return node;
}

function isParked(desc) {
    return !!(desc.comingLater || desc.comingSoon
        || (desc.group && desc.group.id === COMING_LATER_GROUP));
}

function paintSetting(desc) {
    var row = el('div', 'hr-setting-row');
    renderRow(row, desc, {});
    if (desc.kind === 'surface') mountSurface(row, desc);
    if (isParked(desc)) row.setAttribute('data-parked', '1');
    return row;
}

function paintCrumb(section, label) {
    var crumb = el('div', 'hr-settings-search-crumb');
    crumb.appendChild(icon(section.icon || 'ri-settings-3-line'));
    return withText(crumb, section.label + ' > ' + label);
}

/* C3: every group is a heading, one sentence and one card (settings-shelf.js). */
function paintGroupBlock(section, group, members) {
    return paintGroupCard(group, members, paintSetting, { crumb: paintCrumb(section, group.label) });
}

function paintWelcomeSlot() {
    var slot = el('div', 'hr-settings-welcome');
    slot.style.display = 'none';
    return slot;
}

/* C16: only while no API key is saved; it goes once a key exists. */
function fillWelcome(slot) {
    emptyNode(slot);
    slot.setAttribute('data-settings-welcome', '1');
    slot.setAttribute('role', 'note');
    slot.appendChild(icon('ri-sparkling-line', 'hr-settings-welcome-icon'));
    var copy = el('div', 'hr-settings-welcome-copy');
    copy.appendChild(el('h3', 'hr-settings-welcome-title', 'Welcome to Settings'));
    copy.appendChild(el('p', 'hr-settings-welcome-text', WELCOME_TEXT));
    var steps = el('ul', 'hr-settings-welcome-steps');
    WELCOME_STEPS.forEach(function (step) {
        var li = el('li');
        li.appendChild(icon(step[0]));
        steps.appendChild(withText(li, step[1]));
    });
    copy.appendChild(steps);
    slot.appendChild(copy);
    slot.style.display = '';
}

function checkWelcome(slot) {
    var fetchFn = typeof window !== 'undefined' && typeof window.fetch === 'function'
        ? window.fetch : null;
    if (!fetchFn || !slot) return;
    fetchFn.call(window, KEYS_URL).then(function (resp) {
        return resp && resp.ok ? resp.json() : null;
    }).then(function (data) {
        if (data && Array.isArray(data.keys) && data.keys.length === 0) fillWelcome(slot);
    }).catch(function () { /* no welcome is the quiet failure */ });
}

function paintSectionHeader(section, opts) {
    var header = el('div', 'hr-settings-section-header');
    var tile = el('div', 'hr-settings-section-icon');
    tile.appendChild(icon(section.icon || 'ri-settings-3-line'));
    header.appendChild(tile);
    var text = el('div', 'hr-settings-section-text');
    text.appendChild(el('h3', 'hr-settings-section-title', section.label));
    var intro = el('p', 'hr-settings-section-blurb', section.sentence || section.blurb || '');
    intro.setAttribute('data-section-intro', '1');
    text.appendChild(intro);
    header.appendChild(text);
    var resettable = getResettableSettings(section.id, opts).length;
    if (resettable) {
        var reset = el('button', 'hr-settings-reset');
        reset.setAttribute('type', 'button');
        reset.setAttribute('data-reset-section', section.id);
        reset.setAttribute('aria-label', 'Reset ' + section.label + ' to shipped defaults');
        reset.appendChild(icon('ri-arrow-go-back-line'));
        withText(reset, 'Reset section');
        reset.addEventListener('click', function () {
            askToResetSection(section, resettable, document);
        });
        header.appendChild(reset);
    }
    return header;
}

function paintSectionGroup(section, opts, welcome) {
    var group = el('section', 'hr-settings-section');
    group.setAttribute('data-settings-section', section.id);
    group.setAttribute('aria-label', section.label);
    if (welcome) group.appendChild(welcome);
    group.appendChild(paintSectionHeader(section, opts));
    var settings = getSettingsForSection(section.id, opts);
    getGroupsForSection(section.id).forEach(function (g) {
        var members = settings.filter(function (desc) {
            return desc.group && desc.group.id === g.id;
        });
        if (!members.length) return;
        group.appendChild(paintGroupBlock(section, g, members));
    });
    return group;
}

function paintNavTab(section, index) {
    var tab = el('button', 'hr-settings-rail-tab');
    tab.setAttribute('type', 'button');
    tab.setAttribute('role', 'tab');
    tab.setAttribute('id', 'settings-tab-' + section.id);
    tab.setAttribute('data-section-id', section.id);
    tab.setAttribute('aria-controls', 'settings-pane');
    tab.setAttribute('aria-selected', index === 0 ? 'true' : 'false');
    tab.setAttribute('tabindex', index === 0 ? '0' : '-1');
    tab.appendChild(icon(section.icon || 'ri-settings-3-line'));
    tab.appendChild(el('span', 'hr-settings-rail-label', section.label));
    return tab;
}

function paintSearchField() {
    var wrap = el('div', 'hr-settings-search-wrap');
    wrap.appendChild(icon('ri-search-line', 'hr-settings-search-icon'));
    var search = el('input', 'hr-settings-search');
    search.setAttribute('type', 'search');
    search.setAttribute('role', 'searchbox');
    search.setAttribute('aria-label', 'Search settings');
    search.setAttribute('placeholder', SEARCH_PLACEHOLDER);
    search.setAttribute('id', 'settings-search');
    search.setAttribute('autocomplete', 'off');
    search.setAttribute('aria-describedby', 'settings-search-summary');
    wrap.appendChild(search);
    var kbd = el('kbd', 'hr-settings-search-kbd', 'Ctrl K');
    kbd.setAttribute('aria-hidden', 'true');
    wrap.appendChild(kbd);
    return { wrap: wrap, input: search, kbd: kbd };
}

function paintSearchBar(onChip) {
    var bar = el('div', 'hr-settings-search-bar');
    bar.style.display = 'none';
    var summary = el('p', 'hr-settings-search-summary');
    summary.setAttribute('id', 'settings-search-summary');
    summary.style.display = 'none';
    bar.appendChild(summary);
    var chips = el('div', 'hr-settings-chips');
    chips.setAttribute('role', 'group');
    chips.setAttribute('aria-label', 'Filter results');
    CHIPS.forEach(function (chip) {
        var btn = el('button', 'hr-settings-chip');
        btn.setAttribute('type', 'button');
        btn.setAttribute('data-search-chip', chip.id);
        btn.setAttribute('aria-pressed', 'false');
        btn.appendChild(icon(chip.icon));
        withText(btn, chip.label);
        btn.addEventListener('click', function () { onChip(chip.id, btn); });
        chips.appendChild(btn);
    });
    bar.appendChild(chips);
    return { bar: bar, summary: summary };
}

function setSummary(node, n, q) {
    emptyNode(node);
    node.textContent = '';
    if (!n) return;
    node.appendChild(el('b', null, n === 1 ? '1 setting' : String(n) + ' settings'));
    withText(node, (n === 1 ? ' matches' : ' match') + ' \'' + q + '\'.');
}

/* A hit inside the collapsed Coming-later shelf must be seen: search opens
 * the shelf, and closes again only the shelves it opened itself. */
function revealShelf(details, open) {
    if (open && !details.open) {
        details.open = true;
        details.setAttribute('data-search-opened', '1');
    } else if (!open && details.getAttribute('data-search-opened') === '1') {
        details.open = false;
        details.removeAttribute('data-search-opened');
    }
}

function paintFoundBy(row, ctx) {
    var copy = row.querySelector('.hr-setting-copy');
    var line = row.querySelector('.hr-setting-found-by');
    if (!ctx || !copy) {
        if (line && line.parentNode) line.parentNode.removeChild(line);
        return;
    }
    if (!line) {
        line = el('div', 'hr-setting-found-by');
        copy.appendChild(line);
    }
    emptyNode(line);
    line.textContent = '';
    withText(line, 'Found by: ' + ctx.before);
    line.appendChild(el('mark', null, ctx.match));
    if (ctx.after) withText(line, ctx.after);
}

function resolveAlias(opts) {
    opts = opts || {};
    if (opts.section) return { section: opts.section, settingId: opts.settingId || null };
    if (opts.tab && TAB_ALIASES[opts.tab]) {
        var alias = TAB_ALIASES[opts.tab];
        return { section: alias.section, settingId: opts.settingId || alias.settingId || null };
    }
    return { section: 'model-providers', settingId: null };
}

/* Search (C12): filters rows in place, marks the nav, says the count. */
function createSearch(root, state, ui, showSection) {
    function tabs() { return all(root, '[data-section-id]'); }

    function announce(text) {
        if (state.announceTimer) clearTimeout(state.announceTimer);
        state.announceTimer = setTimeout(function () {
            state.announceTimer = null;
            ui.live.textContent = text;
        }, ANNOUNCE_MS);
    }

    function markNav(counts, searching) {
        tabs().forEach(function (tab) {
            var sid = tab.getAttribute('data-section-id');
            var countEl = tab.querySelector('.hr-settings-hit-count');
            if (searching && !counts[sid]) tab.setAttribute('data-search-miss', '1');
            else tab.removeAttribute('data-search-miss');
            if (searching && counts[sid]) {
                if (!countEl) {
                    countEl = el('span', 'hr-settings-hit-count');
                    tab.appendChild(countEl);
                }
                countEl.textContent = String(counts[sid]);
            } else if (countEl) {
                tab.removeChild(countEl);
            }
        });
    }

    function filterRows(q, chip) {
        var hitIds = Object.create(null);
        if (q) filterSettings(q).forEach(function (h) { hitIds[h.id] = true; });
        var counts = Object.create(null);
        var total = 0;
        root.querySelectorAll('[data-setting-id]').forEach(function (row) {
            var id = row.getAttribute('data-setting-id');
            var keep = (!q || !!hitIds[id]) && (!chip || chip.keep(row));
            row.style.display = keep ? '' : 'none';
            paintFoundBy(row, keep && q ? matchContext(id, q) : null);
            if (!keep) return;
            var sec = row.closest('[data-settings-section]');
            var sid = sec ? sec.getAttribute('data-settings-section') : '';
            counts[sid] = (counts[sid] || 0) + 1;
            total += 1;
        });
        var searching = !!(q || chip);
        all(root, '[data-settings-group]').forEach(function (group) {
            var shown = all(group, '[data-setting-id]').some(function (r) {
                return r.style.display !== 'none';
            });
            group.style.display = shown ? '' : 'none';
            all(group, 'details').forEach(function (d) { revealShelf(d, searching && shown); });
        });
        syncFoldsToSearch(root, searching, function (row) { return row.style.display !== 'none'; });
        return { counts: counts, total: total };
    }

    function applySearch() {
        var q = state.query;
        var chip = null;
        CHIPS.forEach(function (c) { if (c.id === state.chip) chip = c; });
        var searching = !!(q || chip);
        root.classList[searching ? 'add' : 'remove']('is-searching');
        ui.kbd.textContent = ui.input.value ? 'Esc' : 'Ctrl K';
        ui.summary.style.display = searching ? '' : 'none';
        if (!searching) {
            filterRows('', null);
            markNav({}, false);
            ui.bar.style.display = 'none';
            ui.empty.style.display = 'none';
            setSummary(ui.summary, 0, '');
            showSection(state.section || 'model-providers');
            return;
        }
        var result = filterRows(q, chip);
        root.querySelectorAll('[data-settings-section]').forEach(function (node) {
            var sid = node.getAttribute('data-settings-section');
            node.style.display = result.counts[sid] ? '' : 'none';
        });
        markNav(result.counts, true);
        ui.bar.style.display = '';
        setSummary(ui.summary, result.total, q || (chip ? chip.label : ''));
        ui.empty.style.display = result.total ? 'none' : '';
        var reason = ui.empty.querySelector('.hr-settings-empty-reason') || ui.empty.querySelector('p');
        if (reason) reason.textContent = summaryText(0, q);
        announce(summaryText(result.total, q || (chip ? chip.label : '')));
    }

    function setQuery(value) {
        state.query = String(value || '').trim();
        applySearch();
    }

    function clearSearch() {
        ui.input.value = '';
        state.chip = null;
        root.querySelectorAll('[data-search-chip]').forEach(function (b) {
            b.setAttribute('aria-pressed', 'false');
        });
        setQuery('');
    }

    function onChip(id, btn) {
        state.chip = state.chip === id ? null : id;
        btn.setAttribute('aria-pressed', state.chip === id ? 'true' : 'false');
        applySearch();
    }

    return { setQuery: setQuery, clearSearch: clearSearch, onChip: onChip };
}

/* One mounted frame: everything that moves while it is open lives here. */
function createFrame(root, opts) {
    var state = { section: null, query: '', chip: null, announceTimer: null };
    var ui = {};

    function tabs() { return all(root, '[data-section-id]'); }

    function showSection(sectionId) {
        state.section = sectionId;
        root.querySelectorAll('[data-settings-section]').forEach(function (node) {
            node.style.display = node.getAttribute('data-settings-section') === sectionId ? '' : 'none';
        });
        tabs().forEach(function (tab) {
            var on = tab.getAttribute('data-section-id') === sectionId;
            tab.setAttribute('aria-selected', on ? 'true' : 'false');
            tab.setAttribute('tabindex', on ? '0' : '-1');
        });
        if (ui.pane) ui.pane.scrollTop = 0;
    }

    var search = createSearch(root, state, ui, showSection);
    var clearSearch = search.clearSearch;

    function close() {
        if (window.settingsModal && typeof window.settingsModal.close === 'function') {
            window.settingsModal.close();
        } else {
            var modal = document.getElementById('settings-modal');
            if (modal) modal.classList.add('hidden');
        }
        var opener = root.__hrSettingsOpener;
        root.__hrSettingsOpener = null;
        if (opener && opener.isConnected !== false && typeof opener.focus === 'function') opener.focus();
    }

    function selectTab(tab) {
        if (!tab) return;
        if (state.query || state.chip) clearSearch();
        showSection(tab.getAttribute('data-section-id'));
        tab.focus();
    }

    function onNavKey(ev, tab) {
        var list = tabs();
        var at = list.indexOf(tab);
        var next = null;
        if (ev.key === 'ArrowDown') next = list[(at + 1) % list.length];
        else if (ev.key === 'ArrowUp') next = list[(at - 1 + list.length) % list.length];
        else if (ev.key === 'Home') next = list[0];
        else if (ev.key === 'End') next = list[list.length - 1];
        else if (ev.key === 'ArrowRight' || ev.key === 'Enter') {
            if (ev.preventDefault) ev.preventDefault();
            if (ev.key === 'Enter') selectTab(tab);
            ui.pane.focus();
            return;
        } else {
            return;
        }
        if (ev.preventDefault) ev.preventDefault();
        selectTab(next);
    }

    function onPanelKey(ev) {
        if (!ev || ev.defaultPrevented) return;
        var target = ev.target;
        var inner = target && target.closest ? target.closest('[role="dialog"], dialog') : null;
        if (inner && inner !== ui.panel) return;   /* a dialog inside Settings owns its keys */
        /* ...even when focus fell to the page behind it (a button it disabled):
         * Escape then closes that dialog, never Settings (argonglobal-b r2 1). */
        var open = typeof document !== 'undefined' && document.querySelector
            ? document.querySelector('dialog[open]') : null;
        if (open && open !== ui.panel) return;
        var k = String(ev.key || '');
        if ((ev.ctrlKey || ev.metaKey) && k.toLowerCase() === 'k') {
            if (ev.preventDefault) ev.preventDefault();
            if (ev.stopPropagation) ev.stopPropagation();
            ui.input.focus();
            if (typeof ui.input.select === 'function') ui.input.select();
            return;
        }
        if (k !== 'Escape' && k !== 'Esc') return;
        if (ev.preventDefault) ev.preventDefault();
        if (ev.stopPropagation) ev.stopPropagation();   /* the global Escape stops a stream */
        if (ui.input.value || state.chip) {
            clearSearch();
            ui.input.focus();
            return;
        }
        close();
    }

    return {
        state: state,
        ui: ui,
        showSection: showSection,
        setQuery: search.setQuery,
        clearSearch: clearSearch,
        onChip: search.onChip,
        close: close,
        selectTab: selectTab,
        onNavKey: onNavKey,
        onPanelKey: onPanelKey
    };
}

function paintNav(frame, sections) {
    var rail = el('nav', 'hr-settings-rail');
    rail.setAttribute('role', 'tablist');
    rail.setAttribute('aria-label', 'Settings sections');
    rail.setAttribute('aria-orientation', 'vertical');
    var hello = el('div', 'hr-settings-nav-hello');
    var title = el('h2', 'hr-settings-title', 'Settings');
    title.setAttribute('id', 'settings-title');
    hello.appendChild(title);
    hello.appendChild(el('p', 'hr-settings-nav-hello-text', NAV_HELLO));
    rail.appendChild(hello);
    var list = el('div', 'hr-settings-rail-list');
    sections.forEach(function (section, index) {
        var tab = paintNavTab(section, index);
        tab.addEventListener('click', function () { frame.selectTab(tab); });
        tab.addEventListener('keydown', function (ev) { frame.onNavKey(ev, tab); });
        list.appendChild(tab);
    });
    rail.appendChild(list);
    rail.appendChild(el('p', 'hr-settings-nav-foot', NAV_FOOT));
    return rail;
}

function paintHead(frame) {
    var header = el('div', 'hr-settings-header');
    var field = paintSearchField();
    frame.ui.input = field.input;
    frame.ui.kbd = field.kbd;
    header.appendChild(field.wrap);
    var close = el('button', 'hr-settings-close');
    close.setAttribute('type', 'button');
    close.setAttribute('aria-label', 'Close settings');
    close.setAttribute('title', 'Close settings (Esc)');
    close.appendChild(icon('ri-close-line'));
    close.addEventListener('click', function () { frame.close(); });
    header.appendChild(close);
    field.input.addEventListener('input', function () { frame.setQuery(field.input.value); });
    return header;
}

function paintPane(frame, sections, opts) {
    var pane = el('div', 'hr-settings-pane');
    pane.setAttribute('role', 'tabpanel');
    pane.setAttribute('id', 'settings-pane');
    pane.setAttribute('tabindex', '-1');
    pane.setAttribute('aria-label', 'Settings');
    frame.ui.pane = pane;
    var bar = paintSearchBar(frame.onChip);
    frame.ui.bar = bar.bar;
    frame.ui.summary = bar.summary;
    pane.appendChild(bar.bar);
    var welcome = paintWelcomeSlot();
    sections.forEach(function (section) {
        pane.appendChild(paintSectionGroup(section, opts,
            section.id === 'model-providers' ? welcome : null));
    });
    var emptyEl = el('div', 'hr-settings-empty');
    emptyEl.setAttribute('id', 'settings-search-empty');
    emptyEl.style.display = 'none';
    paintEmptyState(emptyEl, {
        reason: 'No settings match.',
        next: 'Try another word, or clear the search.',
        actionLabel: 'Clear search',
        onAction: function () {
            frame.clearSearch();
            frame.ui.input.focus();
        }
    });
    frame.ui.empty = emptyEl;
    pane.appendChild(emptyEl);
    return { pane: pane, welcome: welcome };
}

/* Esc and Ctrl+K still reach Settings when focus has fallen to the page: a
 * legacy panel that redraws itself (Memories Add; settingssave ruling 4)
 * drops focus to <body>, where the panel's own keydown never hears it. */
var liveFrame = null;
var strayBound = false;

function onStrayKey(ev) {
    var t = ev && ev.target;
    if (!liveFrame || (t !== document.body && t !== document.documentElement)) return;
    var modal = document.getElementById('settings-modal');
    var panel = liveFrame.ui.panel;
    if (!modal || modal.classList.contains('hidden') || !panel || !panel.isConnected) return;
    liveFrame.onPanelKey(ev);
}

function mount(root, opts) {
    opts = opts || {};
    var active = typeof document !== 'undefined' ? document.activeElement : null;
    if (active && !root.contains(active)) root.__hrSettingsOpener = active;
    emptyNode(root);
    root.setAttribute('id', root.getAttribute('id') || 'settings-shell-root');
    root.className = ((root.className || '') + ' hr-settings-shell').trim();
    root.classList.remove('is-searching');

    var frame = createFrame(root, opts);
    var panel = el('div', 'hr-settings-panel');
    panel.setAttribute('role', 'dialog');
    panel.setAttribute('aria-modal', 'true');
    panel.setAttribute('aria-labelledby', 'settings-title');
    frame.ui.panel = panel;
    var live = el('div', 'hr-settings-sr');
    live.setAttribute('id', 'set-live');
    live.setAttribute('aria-live', 'polite');
    live.setAttribute('role', 'status');
    frame.ui.live = live;

    var sections = getSections();
    var body = el('div', 'hr-settings-body');
    body.appendChild(paintNav(frame, sections));
    var main = el('div', 'hr-settings-main');
    main.appendChild(paintHead(frame));
    var painted = paintPane(frame, sections, opts);
    main.appendChild(painted.pane);
    body.appendChild(main);
    panel.appendChild(live);
    panel.appendChild(body);
    panel.addEventListener('keydown', frame.onPanelKey);
    root.appendChild(panel);
    liveFrame = frame;
    if (!strayBound && typeof document !== 'undefined' && document.addEventListener) {
        document.addEventListener('keydown', onStrayKey);
        strayBound = true;
    }

    frame.showSection(resolveAlias(opts).section);
    checkWelcome(painted.welcome);
    if (opts.focus !== 'none' && frame.ui.input.focus) frame.ui.input.focus();
    return root;
}

function collectRenderedIds(fixture) {
    fixture = fixture || {};
    var host = fixture.root || document.createElement('div');
    mount(host, Object.assign({ focus: 'none' }, fixture));
    var nodes = host.querySelectorAll('[data-setting-id]');
    var ids = [];
    for (var i = 0; i < nodes.length; i++) {
        ids.push(nodes[i].getAttribute('data-setting-id'));
    }
    return ids;
}

function collectMountedPanelIds(fixture) {
    fixture = fixture || {};
    var host = fixture.root || document.createElement('div');
    mount(host, Object.assign({ focus: 'none' }, fixture));
    // A parked panel is housed too: shown paused in its place, its value kept
    // (settingslift S2 B4), so the inventory still finds its home.
    var ids = [];
    ['[data-panel-mounted="1"]', '[data-panel-parked="1"]'].forEach(function (sel) {
        var nodes = host.querySelectorAll(sel);
        for (var i = 0; i < nodes.length; i++) ids.push(nodes[i].getAttribute('data-panel-id'));
    });
    return ids;
}

const api = {
    mount: mount,
    collectRenderedIds: collectRenderedIds,
    collectMountedPanelIds: collectMountedPanelIds,
    resolveAlias: resolveAlias,
    getSetting: getSetting,
    getResettableSettings: getResettableSettings
};

if (typeof window !== 'undefined') {
    window.SettingsShell = api;
}

export { mount, collectRenderedIds, collectMountedPanelIds, resolveAlias };
