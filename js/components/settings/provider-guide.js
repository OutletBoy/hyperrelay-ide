/*
 * provider-guide.js -- keypool-b2b: the step-by-step setup guide for every
 * provider, folded away on Settings > Model & providers > API keys until it
 * is asked for (brief points 29-30).
 *
 * Plan: docs/PLANS/ide-seats-in-the-loop/2026-10-30-keypool-b2b-the-provider-guide.md
 * Guide: docs/Master-Project-Guide/rebuild/frontend/provider-guide.md
 *
 * ONE FRAME, FILLED PER PROVIDER. Under the key list, "Set up a provider"
 * lists every provider a key is added for (api-keys-shared.js KEY_PROVIDERS)
 * with a highlighted "How to set this up" button: the disclosure pattern
 * (aria-expanded, aria-controls, keyboard reachable). It opens the guide in
 * place: numbered steps, each with a pill read from the page's own lists (a
 * key saved, a key that passed its check, a pool's project, a pool made --
 * provider-guide-data.js), our own drawings where words are not enough
 * (provider-guide-pictures.js), and the provider's own pages linked. The
 * Google Vertex AI guide carries a second tab, "Get the free trial" (the
 * tabs pattern: arrows, Home, End), which never shows until it is chosen.
 *
 * OPEN OR CLOSED. Every guide starts closed. The person's choice is kept in
 * this browser (localStorage STORE_KEY) so a guide closed stays closed and
 * one left open opens again; storage that is blocked or refuses only means
 * the choice is not kept. Opened again, a guide starts on its first tab.
 *
 * WHEN A STEP FAILS -- a key refused, the project box needed, a check that
 * says the key does not work -- openGuideAt() opens that provider's guide AT
 * the step that fixes it, even when it was closed, and marks the step. That
 * opening is not the person's choice, so it is not kept. The "API keys and
 * providers" fold the guides sit in (api-keys-fold.js) opens with it. The mark ("Fix
 * this") clears when a re-read shows the failure fixed: a key or pool key
 * works, or carries its project, that did not when it failed (proofOf). A
 * Check key opening never scrolls (the person stays on the row they used);
 * a dialog's may (how.scroll), since the dialog is in front.
 *
 * RE-READ WHILE OPEN. The pills follow the list: the API keys surface paints
 * this frame again whenever its list changes (a key saved here, in another
 * tab, or on the phone once this window is focused again). While any guide is
 * open and the page is shown, the list is also re-read every WATCH_MS through
 * the surface's own quiet reload, so a change made elsewhere turns its pill
 * green without a click. Not while the section is off screen (Settings
 * closed: the dialog is only hidden, so the section stays attached): the
 * timer stops, and starts again at the next paint or, where the browser can
 * watch a size (ResizeObserver), the moment the section is shown again.
 */
'use strict';

import { KEY_PROVIDERS } from './api-keys-shared.js';
import { PILL_TEXT, guideFor, deriveGuide, stepForFailure, proofOf } from './provider-guide-data.js';
import { picture } from './provider-guide-pictures.js';
import { pill, announce } from './settings-status.js';
import { revealFold } from './api-keys-fold.js';

var STORE_KEY = 'hr-provider-guides-open';
var WATCH_MS = 10000;

var memory = {
    chosen: null,     // Set: the guides the person opened (kept in this browser)
    auto: new Set(),  // the guides a failure opened (never kept)
    tab: {},          // provider -> the tab shown
    target: null,     // {provider, step, failure, proof}: the step that fixes what failed
    timer: false,
    sleeper: null     // the size watch waiting for an off-screen section to show
};
var live = null;      // {section, list, opts}: the frame on screen now

function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
}

/* ---- what this browser remembers ------------------------------------- */

function store() {
    try {
        return typeof window !== 'undefined' ? window.localStorage || null : null;
    } catch (err) {
        return null;   // blocked: the choice is not kept
    }
}

function chosen() {
    if (memory.chosen) return memory.chosen;
    memory.chosen = new Set();
    try {
        var saved = JSON.parse((store() || { getItem: function () { return null; } }).getItem(STORE_KEY) || '[]');
        if (Array.isArray(saved)) saved.forEach(function (id) { if (typeof id === 'string') memory.chosen.add(id); });
    } catch (err) { /* a broken memory: every guide closed */ }
    return memory.chosen;
}

function keep() {
    try {
        var s = store();
        if (s) s.setItem(STORE_KEY, JSON.stringify(Array.from(chosen())));
    } catch (err) { /* storage refused: the guide still works, the choice is not kept */ }
}

function isOpen(id) {
    return chosen().has(id) || memory.auto.has(id);
}

function anyOpen() {
    return chosen().size > 0 || memory.auto.size > 0;
}

/* ---- the providers shown ---------------------------------------------- */

function shown(opts) {
    return (opts && Array.isArray(opts.providers) ? opts.providers : KEY_PROVIDERS).map(function (p) {
        return { id: p.id, guide: guideFor(p.id, p.label, p.where) };
    });
}

function tabOf(entry) {
    var want = memory.tab[entry.id];
    var tabs = entry.guide.tabs;
    return tabs.some(function (t) { return t.id === want; }) ? want : tabs[0].id;
}

/* ---- drawing ------------------------------------------------------------ */

function outLink(href, text, attr) {
    var a = el('a', 'hr-guide-link', text);
    a.setAttribute('href', href);
    a.setAttribute('target', '_blank');
    a.setAttribute('rel', 'noopener noreferrer');
    a.setAttribute('data-guide-link', attr);
    return a;
}

function paintPill(kind) {
    var tone = kind === 'done' ? 'ok' : (kind === 'fix' ? 'err' : 'tag');
    var node = pill(tone, PILL_TEXT[kind] || kind, 'hr-guide-pill');
    node.setAttribute('data-guide-pill', '1');
    node.setAttribute('data-pill', kind);
    return node;
}

function paintStep(entry, tab, spec, index, kind) {
    var t = memory.target;
    var target = !!(t && t.provider === entry.id && t.step === spec.id);
    // the step that fixes what just failed is never "Done" (another key of the
    // provider may work; this one did not)
    if (target) kind = 'fix';
    var li = el('li', 'hr-guide-step');
    li.setAttribute('data-guide-step', spec.id);
    var head = el('div', 'hr-guide-step-head');
    var num = el('span', 'hr-guide-step-num', String(index + 1));
    num.setAttribute('aria-hidden', 'true');
    head.appendChild(num);
    head.appendChild(el('span', 'hr-guide-step-title', spec.title));
    if (kind) head.appendChild(paintPill(kind));
    li.appendChild(head);
    var body = el('div', 'hr-guide-step-body');
    if (target) {
        li.setAttribute('data-guide-target', '1');
        var mark = el('p', 'hr-guide-target-note', 'This step fixes what just failed.');
        mark.setAttribute('data-guide-target-note', '1');
        body.appendChild(mark);
    }
    body.appendChild(el('p', 'hr-guide-help', spec.help));
    if (spec.note) body.appendChild(el('p', 'hr-guide-note', spec.note));
    if (spec.link) body.appendChild(outLink(spec.link.href, spec.link.text, entry.id + ':' + tab.id + ':' + spec.id));
    var pic = spec.picture ? picture(spec.picture) : null;
    if (pic) {
        var fig = el('figure', 'hr-guide-figure');
        fig.appendChild(pic);
        body.appendChild(fig);
    }
    li.appendChild(body);
    return li;
}

function paintTabPanel(entry, tab, pills, many, selected) {
    var box = el('div', 'hr-guide-tabpanel');
    box.setAttribute('data-guide-tabpanel', entry.id + ':' + tab.id);
    box.setAttribute('id', 'hr-guide-' + entry.id + '-' + tab.id);
    if (many) {
        box.setAttribute('role', 'tabpanel');
        box.setAttribute('aria-labelledby', box.getAttribute('id') + '-tab');
    }
    box.hidden = !selected;
    if (tab.intro) box.appendChild(el('p', 'hr-guide-intro', tab.intro));
    var list = el('ol', 'hr-guide-steps');
    tab.steps.forEach(function (spec, i) { list.appendChild(paintStep(entry, tab, spec, i, pills[i])); });
    box.appendChild(list);
    if (tab.footer) box.appendChild(outLink(tab.footer.href, tab.footer.text, entry.id + ':' + tab.id + ':footer'));
    return box;
}

/* The tabs pattern: one Tab stop (the chosen tab), arrows move and choose. */
function paintTabs(entry, row, current) {
    var bar = el('div', 'hr-guide-tabs');
    bar.setAttribute('role', 'tablist');
    bar.setAttribute('aria-label', entry.guide.label + ' setup guide');
    entry.guide.tabs.forEach(function (tab) {
        var b = el('button', 'hr-guide-tab', tab.label);
        b.setAttribute('type', 'button');
        b.setAttribute('role', 'tab');
        b.setAttribute('id', 'hr-guide-' + entry.id + '-' + tab.id + '-tab');
        b.setAttribute('aria-controls', 'hr-guide-' + entry.id + '-' + tab.id);
        b.setAttribute('data-guide-tab', entry.id + ':' + tab.id);
        b.addEventListener('click', function () { chooseTab(row, entry, tab.id, false); });
        b.addEventListener('keydown', function (ev) { tabKey(ev, row, entry, tab.id); });
        bar.appendChild(b);
    });
    markTabs(row, entry, current, bar);
    return bar;
}

function markTabs(row, entry, current, bar) {
    (bar || row.querySelector('[role="tablist"]')).querySelectorAll('[data-guide-tab]').forEach(function (b) {
        var on = b.getAttribute('data-guide-tab') === entry.id + ':' + current;
        b.setAttribute('aria-selected', on ? 'true' : 'false');
        b.setAttribute('tabindex', on ? '0' : '-1');
    });
}

function chooseTab(row, entry, tabId, focus) {
    memory.tab[entry.id] = tabId;
    if (row.querySelector('[role="tablist"]')) markTabs(row, entry, tabId);
    row.querySelectorAll('[data-guide-tabpanel]').forEach(function (p) {
        p.hidden = p.getAttribute('data-guide-tabpanel') !== entry.id + ':' + tabId;
    });
    if (focus) {
        var b = row.querySelector('[data-guide-tab="' + entry.id + ':' + tabId + '"]');
        if (b) b.focus();
    }
}

function tabKey(ev, row, entry, tabId) {
    var ids = entry.guide.tabs.map(function (t) { return t.id; });
    var at = ids.indexOf(tabId);
    var to = { ArrowRight: at + 1, ArrowLeft: at - 1, Home: 0, End: ids.length - 1 }[ev.key];
    if (to === undefined) return;
    ev.preventDefault();
    chooseTab(row, entry, ids[(to + ids.length) % ids.length], true);
}

function paintPanel(entry, row, derived) {
    var panel = el('div', 'hr-guide-panel');
    panel.setAttribute('id', 'hr-guide-panel-' + entry.id);
    panel.setAttribute('data-guide-panel', entry.id);
    var many = entry.guide.tabs.length > 1;
    var current = tabOf(entry);
    if (many) panel.appendChild(paintTabs(entry, row, current));
    entry.guide.tabs.forEach(function (tab, i) {
        panel.appendChild(paintTabPanel(entry, tab, derived.tabs[i].steps, many, tab.id === current));
    });
    var foot = el('div', 'hr-guide-foot');
    if (entry.guide.plain) {
        var plain = el('p', 'hr-guide-note', 'HyperRelay has no detailed guide for ' + entry.guide.label
            + ' yet: these are the steps every provider shares.');
        plain.setAttribute('data-guide-plain', '1');
        foot.appendChild(plain);
    }
    if (entry.guide.docs) foot.appendChild(outLink(entry.guide.docs.href, 'Read ' + entry.guide.docs.text,
        entry.id + ':docs'));
    var close = el('button', 'hr-set-btn hr-set-btn-ghost hr-guide-close', 'Hide these steps');
    close.setAttribute('type', 'button');
    close.setAttribute('data-guide-close', entry.id);
    close.addEventListener('click', function () { setOpen(row, entry, false, true); });
    foot.appendChild(close);
    panel.appendChild(foot);
    panel.hidden = !isOpen(entry.id);
    return panel;
}

function paintRow(entry, list) {
    var derived = deriveGuide(entry.guide, list);
    var row = el('div', 'hr-guide');
    row.setAttribute('role', 'listitem');
    row.setAttribute('data-guide-provider', entry.id);
    var head = el('div', 'hr-guide-head');
    var name = el('div', 'hr-guide-name');
    name.appendChild(el('span', 'hr-guide-label', entry.guide.label));
    if (entry.guide.blurb) name.appendChild(el('span', 'hr-guide-blurb', entry.guide.blurb));
    head.appendChild(name);
    if (derived.ready) {
        var ready = pill('ok', 'Set up', 'hr-guide-ready');
        ready.setAttribute('data-guide-ready', '1');
        head.appendChild(ready);
    }
    var button = el('button', 'hr-guide-toggle');
    button.setAttribute('type', 'button');
    button.setAttribute('data-guide-toggle', entry.id);
    button.setAttribute('aria-controls', 'hr-guide-panel-' + entry.id);
    var chevron = el('i', 'ri-arrow-right-s-line hr-guide-chevron');
    chevron.setAttribute('aria-hidden', 'true');
    button.appendChild(chevron);
    button.appendChild(el('span', null, 'How to set this up'));
    button.appendChild(el('span', 'hr-settings-sr', ': ' + entry.guide.label));
    button.addEventListener('click', function () { setOpen(row, entry, !isOpen(entry.id), false); });
    head.appendChild(button);
    row.appendChild(head);
    row.appendChild(paintPanel(entry, row, derived));
    markOpen(row, entry.id);
    return row;
}

function markOpen(row, id) {
    var open = isOpen(id);
    row.querySelector('[data-guide-toggle]').setAttribute('aria-expanded', open ? 'true' : 'false');
    if (open) row.setAttribute('data-guide-open', '1');
    else row.removeAttribute('data-guide-open');
}

/* The person opens or closes one guide: kept, drawn in place, never repainted. */
function setOpen(row, entry, open, refocus) {
    memory.auto.delete(entry.id);
    if (open) chosen().add(entry.id);
    else chosen().delete(entry.id);
    keep();
    if (!open) {
        delete memory.tab[entry.id];
        if (memory.target && memory.target.provider === entry.id) {
            // the mark goes with the guide: drawn again, its pills are the
            // list's own once more ("Fix this" was the failure's)
            memory.target = null;
            repaintLive();
            if (refocus) focusToggle(entry.id);
            watch();
            return;
        }
        chooseTab(row, entry, entry.guide.tabs[0].id, false);
    }
    row.querySelector('[data-guide-panel]').hidden = !open;
    markOpen(row, entry.id);
    if (refocus) row.querySelector('[data-guide-toggle]').focus();
    watch();
}

function focusToggle(id) {
    var b = live && live.section.querySelector('[data-guide-toggle="' + id + '"]');
    if (b) b.focus();
}

function buildSection(list, opts) {
    var section = el('section', 'hr-guides');
    section.setAttribute('data-provider-guides', '1');
    section.setAttribute('aria-labelledby', 'hr-guides-title');
    var title = el('h3', 'hr-guides-title', 'Set up a provider');
    title.setAttribute('id', 'hr-guides-title');
    section.appendChild(title);
    section.appendChild(el('p', 'hr-guides-sub',
        'Step-by-step help for each provider. Open one when you need it; the checks follow your keys.'));
    var rows = el('div', 'hr-guides-list');
    rows.setAttribute('role', 'list');
    shown(opts).forEach(function (entry) { rows.appendChild(paintRow(entry, list)); });
    section.appendChild(rows);
    return section;
}

/* ---- the surface's side ------------------------------------------------ */

/* Draw the frame at the end of the keys surface `wrap`, from the lists the
 * surface just loaded ({keys, pools}). opts.reload: the surface's quiet
 * re-read; opts.schedule stands in for setTimeout (tests); opts.providers
 * stands in for KEY_PROVIDERS (tests). */
function paintProviderGuides(wrap, list, opts) {
    opts = opts || {};
    settleTarget(list || {});
    wake(false);
    var section = buildSection(list || {}, opts);
    wrap.appendChild(section);
    live = { section: section, list: list || {}, opts: opts };
    watch();
    return section;
}

/* Where keyboard focus is inside the frame, so a repaint can put it back. */
var FOCUS_ATTRS = ['data-guide-toggle', 'data-guide-tab', 'data-guide-close', 'data-guide-link'];

function guideFocusSpot(active) {
    if (!active || typeof active.closest !== 'function' || !active.closest('[data-provider-guides]')) return null;
    for (var i = 0; i < FOCUS_ATTRS.length; i++) {
        if (active.hasAttribute(FOCUS_ATTRS[i])) return { attr: FOCUS_ATTRS[i], value: active.getAttribute(FOCUS_ATTRS[i]) };
    }
    var row = active.closest('[data-guide-provider]');
    return row ? { attr: 'data-guide-toggle', value: row.getAttribute('data-guide-provider') } : null;
}

function restoreGuideFocus(root, spot) {
    if (!root || !spot) return;
    var target = root.querySelector('[' + spot.attr + '="' + spot.value + '"]');
    if (target && typeof target.focus === 'function') target.focus();
}

/* The mark goes once the list shows the failure fixed: something of the
 * provider works (or, for the project box, carries its project) that did
 * not when it failed. Nothing new -- the same list, a saved key that does
 * not work -- keeps it. */
function settleTarget(list) {
    var t = memory.target;
    if (!t) return;
    var before = new Set(t.proof);
    if (proofOf(t.provider, list, t.failure).some(function (id) { return !before.has(id); })) memory.target = null;
}

/* A setup step failed: open `provider`'s guide at the step that fixes
 * `failure` ('key', 'project', 'credit'), even when it was closed. True when
 * the provider has a guide on the page (it shows now, or at the next paint).
 * how.lead: the words that said what failed, read out first (one message, so
 * neither cuts the other off); how.quiet: say nothing (a dialog in front says
 * its own words, and the guide is there when it closes); how.scroll: bring
 * the step into view (a dialog's refusal; a Check key never scrolls away
 * from its row); how.failedKey: the key that failed, whose old answer on
 * the list is no proof of a fix. */
function openGuideAt(provider, failure, how) {
    how = how || {};
    var entry = live ? shown(live.opts).filter(function (e) { return e.id === provider; })[0] : null;
    if (!entry) return false;
    var at = stepForFailure(entry.guide, failure);
    memory.auto.add(provider);
    memory.tab[provider] = at.tab;
    memory.target = { provider: provider, step: at.step, failure: failure,
        proof: proofOf(provider, live.list, failure, how.failedKey) };
    repaintLive();
    revealFold(live.section);   // persona-d2: closed meanwhile, the fold opens too (not kept)
    var step = live.section.querySelector('[data-guide-target]');
    if (step) {
        if (how.scroll && typeof step.scrollIntoView === 'function') step.scrollIntoView({ block: 'nearest' });
        if (!how.quiet) announce(step, (how.lead ? how.lead + ' ' : '') + 'The ' + entry.guide.label + ' guide is open at step ' + (at.index + 1) + ': '
            + step.querySelector('.hr-guide-step-title').textContent + '.');
    }
    watch();
    return true;
}

function repaintLive() {
    wake(false);
    var old = live.section;
    var spot = typeof document !== 'undefined' ? guideFocusSpot(document.activeElement) : null;
    var next = buildSection(live.list, live.opts);
    if (old.parentNode) {
        old.parentNode.insertBefore(next, old);
        old.parentNode.removeChild(old);
    }
    live.section = next;
    if (spot) restoreGuideFocus(next, spot);
}

/* ---- re-read while open ------------------------------------------------- */

function schedule(fn) {
    var custom = live && live.opts && live.opts.schedule;
    if (typeof custom === 'function') return custom(fn, WATCH_MS);
    var t = setTimeout(fn, WATCH_MS);
    if (t && typeof t.unref === 'function') t.unref();
    return t;
}

function watch() {
    if (memory.timer || !live || !anyOpen()) return;
    memory.timer = true;
    schedule(tick);
}

/* Drawn on screen: false while Settings is closed (a hidden dialog draws no
 * box). A page that cannot say counts as shown. */
function onScreen(section) {
    return typeof section.getClientRects !== 'function' || section.getClientRects().length > 0;
}

function tick() {
    memory.timer = false;
    if (!live || !anyOpen() || live.section.isConnected === false) return;
    if (!onScreen(live.section)) {   // nobody is looking: no re-read, no timer
        sleepUntilShown(live.section);
        return;
    }
    var hidden = typeof document !== 'undefined' && document.hidden;
    if (!hidden && typeof live.opts.reload === 'function') live.opts.reload();
    watch();
}

function sleepUntilShown(section) {
    var RO = typeof ResizeObserver === 'function' ? ResizeObserver : null;
    if (memory.sleeper || !RO) return;   // no size watch: the next paint starts the timer
    memory.sleeper = new RO(function () {
        if (live && live.section === section && onScreen(section)) wake(true);
    });
    memory.sleeper.observe(section);
}

/* Stop watching for the section to show; `rearm`: and start the timer. */
function wake(rearm) {
    if (memory.sleeper) {
        memory.sleeper.disconnect();
        memory.sleeper = null;
    }
    if (rearm) watch();
}

export { STORE_KEY, WATCH_MS, paintProviderGuides, openGuideAt, guideFocusSpot, restoreGuideFocus };
