/*
 * Settings descriptors: the `d()` builder and its parts, shared by the
 * registry, its per-section row files (settings-rows-chats.js) and the
 * server-derived rows (settings-derive.js). Split from settings-registry.js by
 * settingslift S6 (review, size) and S7 (review N4); the S7 merge joined the
 * two splits into this one module. A descriptor that is not in
 * SETTINGS_REGISTRY (or derived from the server) does not render.
 */
'use strict';

import {
    COMING_WITH_COMPACTION,
    COMING_LATER_COPY,
    COMING_LATER_GROUP,
    resolveGroup
} from './settings-catalog.js';

// Shelf sub-groups (PF-3c decisions 3 and 8). Parked rows keep id, store and value.
const LEGACY_SUMMARIZER = 'Legacy summarizer';
const LEGACY_SUMMARIZER_NOTE = 'The old compaction system, replaced by the Compaction settings above. '
    + 'Your summarizer settings are kept here until it is retired.';
const PARKED_ROW_COPY = 'Paused. Your value is kept.';
const SUMMARIZER_PARKED = Object.freeze({ comingLater: true, shelfLabel: LEGACY_SUMMARIZER,
    shelfNote: LEGACY_SUMMARIZER_NOTE, comingLaterLabel: PARKED_ROW_COPY });
// settingssave D4: a Routines key no engine reads is not offered as working
// (LA's S8 note). The list is measured in the settingssave handback D1.
const NOT_READ_YET = Object.freeze({ comingSoon: true, comingSoonLabel: 'Coming soon' });
// settingslift S7: a row whose feature is not built yet. Its control is drawn
// switched off beside a Coming soon pill; it is never written and never reset.
const NOT_BUILT_YET = NOT_READ_YET;

function ctrl(type, extra) {
    extra = extra || {};
    return {
        type: type,
        options: extra.options || null,
        min: extra.min != null ? extra.min : null,
        max: extra.max != null ? extra.max : null,
        step: extra.step != null ? extra.step : null,
        unit: extra.unit || null,
        // S7: how a slider prints its value beside it: 'times' (1.0x),
        // 'decimal' (1.0) or 'percent' (0.5 -> 50%).
        format: extra.format || null,
        // S7: an action button's own words ("Download"), when the row label is a sentence.
        button: extra.button || null
    };
}

function save(store, path, debounceMs) {
    return { store: store, path: path || '', debounceMs: debounceMs || 0 };
}

function lazySurface(id) {
    return function settingsSurfaceRender(container) {
        var bag = (typeof window !== 'undefined' && window.SettingsSurfaces) || {};
        var fn = bag[id];
        if (typeof fn === 'function') return fn(container);
    };
}

function d(id, section, groupId, label, description, extra) {
    extra = extra || {};
    var comingLater = !!extra.comingLater;
    var resolvedGroupId = comingLater ? COMING_LATER_GROUP : groupId;
    var rec = {
        id: id,
        section: section,
        group: resolveGroup(section, resolvedGroupId),
        label: label,
        description: description,
        keywords: extra.keywords || [],
        kind: extra.kind || 'row',
        control: extra.control || ctrl('toggle'),
        save: extra.save || save('config', extra.path || '', extra.debounceMs || 0),
        writeAuthority: extra.writeAuthority || 'human-only',
        confirm: extra.confirm || null,
        render: extra.render || (extra.kind === 'surface' ? lazySurface(id) : null),
        searchGroup: extra.searchGroup || null
    };
    if (Object.prototype.hasOwnProperty.call(extra, 'defaultValue')) {
        rec.defaultValue = extra.defaultValue;
    }
    if (extra.comingSoon) {
        rec.comingSoon = true;
        rec.comingSoonLabel = extra.comingSoonLabel || COMING_WITH_COMPACTION;
    }
    if (comingLater) {
        rec.comingLater = true;
        rec.comingLaterLabel = extra.comingLaterLabel || COMING_LATER_COPY;
        // Sub-heading inside the shelf (e.g. "Legacy summarizer").
        if (extra.shelfLabel) rec.shelfLabel = extra.shelfLabel;
        if (extra.shelfNote) rec.shelfNote = extra.shelfNote;
    }
    // A surface that saves nothing (a live guide): no row label, no Save/Revert card.
    if (extra.bare) rec.bare = true;
    // C15 (settingslift S2): folded under its group's "More options".
    if (extra.more) rec.more = true;
    // settingslift S6: a sub-heading painted above this row inside the fold.
    if (extra.foldHeading) rec.foldHeading = extra.foldHeading;
    // Attributes the row element carries (a safety notice deep-links by them).
    if (extra.rowAttrs) rec.rowAttrs = extra.rowAttrs;
    // A time limit row: a "No limit" switch beside the number.
    if (extra.noLimit) rec.noLimit = true;
    // A panel drawn in the row's control slot, like any other control (C4).
    if (extra.inline) rec.inline = true;
    // A panel that saves through its own dialogs: no card Save or Revert.
    if (extra.ownSave) rec.ownSave = true;
    // The card's Save stands for the panel's own Save, which is not shown twice.
    if (extra.cardOwnsSave) rec.cardOwnsSave = true;
    return rec;
}

export {
    SUMMARIZER_PARKED,
    NOT_READ_YET,
    NOT_BUILT_YET,
    ctrl,
    save,
    d
};
