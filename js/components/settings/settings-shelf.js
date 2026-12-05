/*
 * The containers rows sit in, shared by the desktop shell and the phone sheet.
 *
 * settingslift S2 (settingslift/spec.md C3, C10, C15 and "## Revision 2"):
 *  - the group card (C3): the heading and one sentence outside, the rows in
 *    one lifted card;
 *  - More options (C15): rows a descriptor marks `more: true` fold under a
 *    button at the end of their card (aria-expanded; Enter or Space toggles;
 *    search opens it on a hit);
 *  - the Coming-later shelf: collapsed by default, a dashed notice saying
 *    nothing there changes anything yet, rows in a card. Rows that carry a
 *    shelfLabel sit under a sub-heading (for example "Legacy summarizer")
 *    with its one-line note; the rest sit first. Rows keep their ids, stores,
 *    and values (PF-3c 3 and 8);
 *  - S7: a group whose rows do not work yet carries a dashed notice above
 *    its card (group.notice); every group shows exactly one title, so a shelf
 *    holding one labelled bucket puts that label in its own title;
 *  - the empty state (C10) and the card a legacy panel is mounted in: its
 *    Save and Revert press the panel's own buttons and never claim a result
 *    of their own; a panel with no revert or cancel shows no Revert (B3); a
 *    parked panel is not drawn live -- it says it is paused (B4).
 * Styles: settings-groups.css.
 */
'use strict';

import { COMING_LATER_COPY, COMING_LATER_GROUP } from './settings-catalog.js';
import { showToast } from './settings-undo.js';
import { readStore } from './settings-stores.js';

var foldSeq = 0;

function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
}

function icon(name) {
    var node = el('i', name);
    node.setAttribute('aria-hidden', 'true');
    return node;
}

function bucketByShelfLabel(members) {
    var loose = [];
    var order = [];
    var byLabel = Object.create(null);
    members.forEach(function (desc) {
        var label = desc.shelfLabel;
        if (!label) { loose.push(desc); return; }
        if (!byLabel[label]) {
            byLabel[label] = { label: label, note: desc.shelfNote || '', rows: [] };
            order.push(label);
        }
        byLabel[label].rows.push(desc);
    });
    return { loose: loose, groups: order.map(function (l) { return byLabel[l]; }) };
}

// ------------------------------------------------------ C15 More options

/* Open or close a fold. `bySearch` marks an opening the person did not ask
 * for, so clearing the search can put it back. */
function setFoldOpen(toggle, open, bySearch) {
    if (!toggle) return;
    var body = toggle.__foldBody || null;
    toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
    var title = toggle.querySelector ? toggle.querySelector('.hr-settings-more-title') : null;
    if (title) title.textContent = open ? 'Fewer options' : 'More options';
    if (body) body.hidden = !open;
    if (!bySearch) toggle.setAttribute('data-more-chosen', open ? '1' : '0');
}

/* While searching, a fold with a hit inside opens; afterwards it returns to
 * what the person chose. `shown(row)` says whether search kept a row. */
function syncFoldsToSearch(root, searching, shown) {
    if (!root || !root.querySelectorAll) return;
    root.querySelectorAll('[data-more-toggle]').forEach(function (toggle) {
        var body = toggle.__foldBody;
        var hit = false;
        if (searching && body) {
            body.querySelectorAll('[data-setting-id]').forEach(function (row) {
                if (shown(row)) hit = true;
            });
        }
        var chosen = toggle.getAttribute('data-more-chosen') === '1';
        setFoldOpen(toggle, searching ? (hit || chosen) : chosen, true);
    });
}

function paintMoreFold(card, group, rows, paintSetting, open) {
    foldSeq += 1;
    var bodyId = 'set-more-' + group.id + '-' + foldSeq;
    var toggle = el('button', 'hr-settings-more');
    toggle.setAttribute('type', 'button');
    toggle.setAttribute('data-more-toggle', group.id);
    toggle.setAttribute('aria-controls', bodyId);
    toggle.appendChild(icon('ri-arrow-right-s-line hr-settings-more-chev'));
    var text = el('span', 'hr-settings-more-text');
    text.appendChild(el('span', 'hr-settings-more-title', 'More options'));
    if (group.moreHelp) text.appendChild(el('span', 'hr-settings-more-help', group.moreHelp));
    toggle.appendChild(text);
    toggle.appendChild(el('span', 'hr-settings-more-count',
        rows.length + (rows.length === 1 ? ' more setting' : ' more settings')));
    var body = el('div', 'hr-settings-more-body');
    body.setAttribute('id', bodyId);
    body.setAttribute('data-more-body', group.id);
    var heading = null;
    rows.forEach(function (desc) {
        // settingslift S6: a sub-heading where a new kind of row starts.
        if (desc.foldHeading && desc.foldHeading !== heading) {
            heading = desc.foldHeading;
            body.appendChild(el('h5', 'hr-settings-more-sub', heading));
        }
        body.appendChild(paintSetting(desc));
    });
    toggle.__foldBody = body;
    toggle.addEventListener('click', function () {
        setFoldOpen(toggle, toggle.getAttribute('aria-expanded') !== 'true', false);
    });
    card.appendChild(toggle);
    card.appendChild(body);
    setFoldOpen(toggle, false, false);
    if (open) setFoldOpen(toggle, true, true);
    return toggle;
}

// ------------------------------------------------------------ C3 group card

/* opts.crumb: a node placed first (the desktop search breadcrumb).
 * opts.openFolds: draw every fold open (the phone paints search hits). */
function paintGroupCard(group, members, paintSetting, opts) {
    opts = opts || {};
    if (group.id === COMING_LATER_GROUP) return paintShelf(group, members, paintSetting);
    var wrap = el('div', 'hr-settings-group');
    wrap.setAttribute('data-settings-group', group.id);
    if (group.order != null) wrap.setAttribute('data-group-order', String(group.order));
    if (opts.crumb) wrap.appendChild(opts.crumb);
    wrap.appendChild(el('h4', 'hr-settings-group-title', group.label));
    if (group.blurb) wrap.appendChild(el('p', 'hr-settings-group-blurb', group.blurb));
    if (group.notice) {
        var notice = el('div', 'hr-settings-notice');
        notice.setAttribute('data-group-notice', group.id);
        notice.appendChild(icon('ri-time-line'));
        notice.appendChild(el('p', 'hr-settings-group-blurb', group.notice));
        wrap.appendChild(notice);
    }
    var card = el('div', 'hr-settings-card');
    card.setAttribute('data-settings-card', group.id);
    var deep = members.filter(function (desc) { return !!desc.more; });
    members.forEach(function (desc) {
        if (!desc.more) card.appendChild(paintSetting(desc));
    });
    if (deep.length) paintMoreFold(card, group, deep, paintSetting, !!opts.openFolds);
    wrap.appendChild(card);
    return wrap;
}

function paintShelf(group, members, paintSetting) {
    var wrap = el('div', 'hr-settings-group hr-settings-coming-later');
    wrap.setAttribute('data-settings-group', group.id);
    if (group.order != null) wrap.setAttribute('data-group-order', String(group.order));
    wrap.setAttribute('data-coming-later', '1');
    var details = el('details', 'hr-settings-coming-later-details');
    var summary = el('summary', 'hr-settings-group-title');
    summary.appendChild(icon('ri-arrow-right-s-line hr-settings-more-chev'));
    var buckets = bucketByShelfLabel(members);
    // One title per group (S7): a lone bucket names itself in the shelf title.
    var lone = !buckets.loose.length && buckets.groups.length === 1 ? buckets.groups[0] : null;
    summary.appendChild(el('span', null, lone ? group.label + ': ' + lone.label : group.label));
    details.appendChild(summary);
    var notice = el('div', 'hr-settings-notice');
    notice.appendChild(icon('ri-time-line'));
    notice.appendChild(el('p', 'hr-settings-group-blurb', COMING_LATER_COPY));
    details.appendChild(notice);
    var card = el('div', 'hr-settings-card');
    card.setAttribute('data-settings-card', group.id);
    buckets.loose.forEach(function (desc) { card.appendChild(paintSetting(desc)); });
    buckets.groups.forEach(function (b) {
        var sub = el('div', 'hr-settings-shelf-group');
        sub.setAttribute('data-shelf-group', b.label);
        if (b !== lone) sub.appendChild(el('h5', 'hr-settings-shelf-group-title', b.label));
        if (b.note) sub.appendChild(el('p', 'hr-settings-shelf-group-note', b.note));
        b.rows.forEach(function (desc) { sub.appendChild(paintSetting(desc)); });
        card.appendChild(sub);
    });
    details.appendChild(card);
    wrap.appendChild(details);
    return wrap;
}

// ------------------------------------------------------------ C10 empty state

/* opts: title (or reason), next (one sentence), actionLabel + onAction, icon,
 * tone 'error' (the lead turns rose and the action reads as a retry). */
function paintEmptyState(host, opts) {
    opts = opts || {};
    var wrap = el('div', 'hr-settings-empty-state');
    wrap.setAttribute('data-empty-state', '1');
    if (opts.tone === 'error') wrap.setAttribute('data-tone', 'error');
    var well = el('span', 'hr-settings-empty-icon');
    well.setAttribute('aria-hidden', 'true');
    well.appendChild(el('i', opts.icon || (opts.tone === 'error' ? 'ri-error-warning-line' : 'ri-inbox-line')));
    wrap.appendChild(well);
    wrap.appendChild(el('p', 'hr-settings-empty-reason',
        opts.title || opts.reason || 'Nothing here yet.'));
    var next = el('p', 'hr-settings-empty-next',
        opts.next || 'Add an item, or pick another section.');
    next.setAttribute('data-empty-next', '1');
    wrap.appendChild(next);
    if (opts.actionLabel) {
        var btn = el('button', 'hr-set-btn hr-set-btn-secondary hr-settings-empty-action', opts.actionLabel);
        btn.setAttribute('type', 'button');
        if (typeof opts.onAction === 'function') {
            btn.addEventListener('click', opts.onAction);
        }
        wrap.appendChild(btn);
    }
    host.appendChild(wrap);
    return wrap;
}

// ------------------------------------------- the card a legacy panel sits in

function disable(node) {
    node.disabled = true;
    node.setAttribute('disabled', 'true');
    node.setAttribute('aria-disabled', 'true');
}

/* The panel's own button whose name holds `needle` (never the card's). */
function findMatching(root, needle) {
    if (!root || !root.querySelectorAll) return null;
    var buttons = root.querySelectorAll('button');
    var i;
    var want = String(needle || '').toLowerCase();
    for (i = 0; i < buttons.length; i++) {
        if (buttons[i].getAttribute('data-surface-save')
            || buttons[i].getAttribute('data-surface-revert')) {
            continue;
        }
        var label = ((buttons[i].textContent || '') + ' '
            + (buttons[i].getAttribute('aria-label') || '')).toLowerCase();
        if (label.indexOf(want) !== -1) return buttons[i];
    }
    return null;
}

function clickMatching(root, needle) {
    var btn = findMatching(root, needle);
    if (!btn) return false;
    if (typeof btn.click === 'function') btn.click();
    return true;
}

/* Revert shows only while the panel has a revert or cancel of its own; a
 * panel that draws its buttons later is watched until it does. */
function watchRevert(body, revert) {
    var sync = function () {
        revert.hidden = !(findMatching(body, 'revert') || findMatching(body, 'cancel'));
    };
    sync();
    if (typeof MutationObserver === 'function' && body.nodeType === 1) {
        try {
            new MutationObserver(sync).observe(body, { childList: true, subtree: true });
        } catch (err) { /* a shim without observe keeps the first reading */ }
    }
}

/* settingslift S6 (the S2 gate-read note): one control per action. Where
 * the card's Save stands for the panel's own, the panel's button stays in
 * place for the card to press but is not shown a second time. A panel that
 * repaints (the rules editor does) is watched. */
function hideOwnSave(body) {
    var sync = function () {
        var own = findMatching(body, 'save');
        if (own && !own.hidden) {
            own.hidden = true;
            // A layout class (the panel's `flex`) outranks [hidden]; say it inline too.
            own.style.display = 'none';
            own.setAttribute('data-card-owned', 'save');
        }
    };
    sync();
    if (typeof MutationObserver === 'function' && body.nodeType === 1) {
        try {
            new MutationObserver(sync).observe(body, { childList: true, subtree: true });
        } catch (err) { /* a shim without observe keeps the first pass */ }
    }
}

/* A panel that saves through its own dialogs (roles) sits in a card with no
 * Save or Revert: a card button that could only say "Nothing to save" is a
 * control that does nothing. */
function wrapOwnSaveCard(row, desc, body) {
    var card = el('div', 'hr-settings-surface-card');
    card.setAttribute('data-surface-card', desc.id);
    body.className = ((body.className || '') + ' hr-setting-surface-host').trim();
    card.appendChild(body);
    row.appendChild(card);
    return card;
}

function wrapSurfaceCard(row, desc, body) {
    var card = el('div', 'hr-settings-surface-card');
    card.setAttribute('data-surface-card', desc && desc.id ? desc.id : '');
    var head = el('div', 'hr-settings-surface-card-head');
    head.appendChild(el('h5', 'hr-settings-surface-card-title',
        (desc && desc.label) || 'Panel'));
    card.appendChild(head);
    body.className = ((body.className || '') + ' hr-setting-surface-host').trim();
    card.appendChild(body);
    var actions = el('div', 'hr-settings-surface-card-actions');
    var save = el('button', 'hr-set-btn hr-set-btn-secondary hr-settings-surface-save', 'Save');
    save.setAttribute('type', 'button');
    save.setAttribute('data-surface-save', '1');
    save.setAttribute('aria-label', 'Save ' + ((desc && desc.label) || 'panel'));
    // The panel's own Save is async and reports for itself ("Key saved.", or
    // its own error): the card never claims a result it did not wait for.
    save.addEventListener('click', function () {
        if (!clickMatching(body, 'save')) {
            showToast('Nothing to save on this panel.', { noUndo: true });
        }
    });
    var revert = el('button', 'hr-set-btn hr-set-btn-ghost hr-settings-surface-revert', 'Revert');
    revert.setAttribute('type', 'button');
    revert.setAttribute('data-surface-revert', '1');
    revert.setAttribute('aria-label', 'Revert ' + ((desc && desc.label) || 'panel'));
    // Only the panel's own revert or cancel: the shared Undo stack holds other
    // settings' changes, so it is never reached from here (B3).
    revert.addEventListener('click', function () {
        if (clickMatching(body, 'revert') || clickMatching(body, 'cancel')) return;
        showToast('Nothing to revert on this panel.', { noUndo: true });
    });
    watchRevert(body, revert);
    if (desc && desc.cardOwnsSave) hideOwnSave(body);
    actions.appendChild(save);
    actions.appendChild(revert);
    if (desc && (desc.comingLater || desc.comingSoon)) {
        disable(save);
        disable(revert);
    }
    card.appendChild(actions);
    row.appendChild(card);
    return card;
}

var PAUSED_COPY = 'Paused. Your value is kept.';
var SOON_COPY = 'Coming soon.';

/* A coming soon panel that has never held a value has nothing to keep. */
function neverHeld(desc) {
    if (!desc.comingSoon || desc.comingLater) return false;
    var held = readStore(desc);
    return !(held.known && held.value != null);
}

/* B4: a parked panel keeps its stored value and draws nothing that writes.
 * When the row's own reason line already says it is paused, it is not said
 * twice; the empty host only marks where the panel lives. */
function paintPaused(row, desc) {
    var host = el('div', 'hr-setting-surface-host hr-settings-paused');
    host.setAttribute('data-panel-parked', '1');
    host.setAttribute('data-panel-id', desc.id);
    var copy = neverHeld(desc) ? SOON_COPY : PAUSED_COPY;
    if (String(row.textContent || '').indexOf(copy) === -1) {
        host.appendChild(icon(copy === SOON_COPY ? 'ri-time-line' : 'ri-pause-circle-line'));
        host.appendChild(el('p', 'hr-settings-paused-text', copy));
    } else {
        host.hidden = true;
    }
    row.appendChild(host);
    return host;
}

function mountSurface(row, desc) {
    if (desc && (desc.comingLater || desc.comingSoon)) return paintPaused(row, desc);
    var host = el('div', 'hr-setting-surface-host');
    host.setAttribute('data-panel-mounted', '1');
    host.setAttribute('data-panel-id', desc.id);
    if (desc.inline) {
        // C4 (settingslift S6): the panel IS the row's control, drawn where a
        // switch or a button would be, beside the row's own label and help.
        host.className += ' hr-setting-inline-host';
        var slot = row.querySelector ? row.querySelector('.hr-setting-control') : null;
        (slot || row).appendChild(host);
        if (typeof desc.render === 'function') {
            try { desc.render(host); } catch (err) { /* the module may not be loaded in tests */ }
        }
        return host;
    }
    if (typeof desc.render === 'function') {
        try { desc.render(host); } catch (err) { /* leftover module may not be loaded in tests */ }
    }
    if (desc.bare) {
        // A live guide saves nothing: no card chrome, no Save/Revert to mislead.
        row.appendChild(host);
    } else if (desc.ownSave) {
        wrapOwnSaveCard(row, desc, host);
    } else {
        wrapSurfaceCard(row, desc, host);
    }
    if (!host.children || host.children.length === 0) {
        paintEmptyState(host, {
            reason: 'This panel has nothing to show yet.',
            next: 'Add an item here, or pick another section.'
        });
    }
    return host;
}

export {
    paintShelf, bucketByShelfLabel, paintGroupCard, paintMoreFold, setFoldOpen,
    syncFoldsToSearch, paintEmptyState, wrapSurfaceCard, mountSurface
};
