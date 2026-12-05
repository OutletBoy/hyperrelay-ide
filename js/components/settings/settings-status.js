/*
 * settings-status.js -- what a Settings row is doing, said in words.
 *
 * settingslift S2 (docs/superpowers/audits/2026-09-22/settingslift/spec.md C4
 * states, C5 pills, "## Revision 2"). One place for the states every row
 * shares: saving, saved, not saved (a save's outcome, `data-save-state`), not
 * available and coming later (why a control is off, `data-row-state`), and
 * changed (the value differs from its default, `data-modified`).
 *
 * Each state is shown as a sentence-case pill with a glyph, never by colour
 * alone, and is given to a screen reader: an outcome through the shared live
 * region (`#set-live` on the computer, `[data-set-live]` on the phone), a
 * reason for a switched-off control through the control's
 * `aria-describedby`. Styles: settings-row.css.
 */
'use strict';

var SAVED_MS = 1200;
var GLYPH = Object.freeze({
    ok: 'ri-check-line',
    err: 'ri-close-line',
    off: 'ri-forbid-line',
    later: 'ri-time-line'
});
var seq = 0;

function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
}

function nextId(prefix) {
    seq += 1;
    return prefix + '-' + seq;
}

/* "coming with compaction" -> "Coming with compaction" */
function sentence(text) {
    var s = String(text || '').trim();
    return s ? s.charAt(0).toUpperCase() + s.slice(1) : s;
}

/* tone: ok | err | busy | off | later | tag (spec C5: five tones plus tags). */
function pill(tone, text, className) {
    var node = el('span', 'hr-set-pill' + (className ? ' ' + className : ''));
    node.setAttribute('data-tone', tone);
    if (tone === 'busy') {
        var dot = el('span', 'hr-set-pill-dot');
        dot.setAttribute('aria-hidden', 'true');
        node.appendChild(dot);
    } else if (GLYPH[tone]) {
        var glyph = el('i', GLYPH[tone]);
        glyph.setAttribute('aria-hidden', 'true');
        node.appendChild(glyph);
    }
    node.appendChild(el('span', 'hr-set-pill-text', sentence(text)));
    return node;
}

function slotOf(row) {
    return row && row.querySelector ? row.querySelector('[data-setting-status]') : null;
}

function labelOf(row) {
    var label = row && row.querySelector ? row.querySelector('.hr-setting-label') : null;
    return label ? String(label.textContent || '').trim() : 'This setting';
}

/* The live region of the surface the row is drawn in; a row drawn outside
 * Settings (a test host) gets one on the page, so nothing is ever silent. */
function liveFor(row) {
    var phone = row && row.closest ? row.closest('.hr-settings-phone') : null;
    if (phone && phone.querySelector) {
        var mine = phone.querySelector('[data-set-live]');
        if (mine) return mine;
    }
    var shared = document.getElementById('set-live') || document.getElementById('set-live-page');
    if (shared) return shared;
    var made = el('div', 'hr-settings-sr');
    made.setAttribute('id', 'set-live-page');
    made.setAttribute('aria-live', 'polite');
    made.setAttribute('role', 'status');
    var host = document.body || document.documentElement;
    if (host && host.appendChild) host.appendChild(made);
    return made;
}

function announce(row, text) {
    var live = liveFor(row);
    if (!live) return;
    // Each message outdates the ones before it: a deferred repeat that lands
    // after a newer message is dropped (two quick saves, S2 addendum 4 B1).
    live.__announceSeq = (live.__announceSeq || 0) + 1;
    var seq = live.__announceSeq;
    if (live.textContent === text) {
        // The same words twice are not re-read unless the region changes first.
        live.textContent = '';
        setTimeout(function () {
            if (live.__announceSeq === seq) live.textContent = text;
        }, 30);
        return;
    }
    live.textContent = text;
}

function dropTransient(slot) {
    if (!slot || !slot.children) return;
    var keep = [];
    var i;
    for (i = 0; i < slot.children.length; i++) {
        if (slot.children[i].getAttribute('data-transient') !== '1') keep.push(slot.children[i]);
    }
    while (slot.children.length) slot.removeChild(slot.children[0]);
    keep.forEach(function (node) { slot.appendChild(node); });
}

/* A save's outcome: saving -> saved (the pill clears after 1200 ms; the
 * attribute keeps the last outcome) or error (stays until the next change). */
function setSaveState(row, state, opts) {
    if (!row || !row.setAttribute) return;
    opts = opts || {};
    var label = opts.label || labelOf(row);
    var slot = slotOf(row);
    row.setAttribute('data-save-state', state);
    if (row.__setSavedTimer) {
        clearTimeout(row.__setSavedTimer);
        row.__setSavedTimer = null;
    }
    dropTransient(slot);
    var node = null;
    var said = opts.announce;
    if (state === 'saving') {
        node = pill('busy', 'Saving');
        if (!said) said = 'Saving ' + label + '.';
    } else if (state === 'saved') {
        node = pill('ok', 'Saved');
        if (!said) said = 'Saved: ' + label + '.';
        row.__setSavedTimer = setTimeout(function () {
            row.__setSavedTimer = null;
            dropTransient(slotOf(row));
        }, SAVED_MS);
    } else if (state === 'error') {
        node = pill('err', 'Not saved');
        if (!said) said = 'Not saved: ' + label + '. ' + (opts.reason || '');
    }
    if (node && slot) {
        node.setAttribute('data-transient', '1');
        slot.appendChild(node);
    }
    if (said) announce(row, said.trim());
}

/* Why a control is switched off: 'disabled' (it cannot be used here yet) or
 * 'later' (it is parked until a later update). Returns the pill's id so the
 * control can name it in aria-describedby. */
function setRowState(row, kind, text, className) {
    if (!row || !row.setAttribute) return null;
    row.setAttribute('data-row-state', kind);
    var slot = slotOf(row);
    var node = pill(kind === 'later' ? 'later' : 'off', text, className);
    var id = nextId('set-why');
    node.setAttribute('id', id);
    node.setAttribute('data-row-why', kind);
    if (slot) slot.appendChild(node);
    return id;
}

/* The value differs from its default: a "Changed" tag beside the label. */
function setChanged(row, on) {
    if (!row || !row.setAttribute) return;
    var slot = slotOf(row);
    var tag = slot ? slot.querySelector('[data-setting-changed]') : null;
    if (on) {
        row.setAttribute('data-modified', '1');
        if (!tag && slot) {
            tag = pill('tag', 'Changed');
            tag.setAttribute('data-setting-changed', '1');
            slot.appendChild(tag);
        }
        return;
    }
    row.removeAttribute('data-modified');
    if (tag && tag.parentNode) tag.parentNode.removeChild(tag);
}

const api = {
    sentence: sentence,
    pill: pill,
    announce: announce,
    setSaveState: setSaveState,
    setRowState: setRowState,
    setChanged: setChanged,
    nextId: nextId,
    SAVED_MS: SAVED_MS
};

if (typeof window !== 'undefined') {
    window.SettingsStatus = api;
}

export { sentence, pill, announce, setSaveState, setRowState, setChanged, nextId, SAVED_MS };
